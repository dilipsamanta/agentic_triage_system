# Intake interactions

Each section covers one component Intake talks to: the direction, what is exchanged, and what Intake does when that component fails. The Alertmanager webhook comes in through the agentgateway edge deployment and the OpenAI call goes out through the egress deployment, which add identity checks, allow rules and audit. Redis, Postgres and the OTel Collector are reached directly over mutual TLS, with network policy and a per-service user ([doc 04](../04-tool-gateway-and-permissions.md#one-gateway-product-three-deployments)). Items marked **Proposed** are design suggestions that the other docs do not settle yet.

For what Intake decides (dedupe rules, incident ID, guards against wrong merges), see [07. Intake and deduplication](../07-intake-and-deduplication.md).

## One alert, end to end

```mermaid
sequenceDiagram
  participant AM as Alertmanager
  participant IN as Intake
  participant EM as OpenAI embeddings
  participant SC as Redis semantic cache
  participant DB as Postgres
  participant GW as Graph workers

  AM->>IN: POST webhook (alert group)
  IN->>IN: verify sender, normalise payload
  IN->>EM: embed alert text
  EM-->>IN: vector
  IN->>SC: search open incidents (same service)
  alt similar open incident found
    SC-->>IN: incident ID and score
    IN->>DB: append "alert attached" (with score)
  else no match
    SC-->>IN: no match
    IN->>DB: one transaction: create incident (unique key), "incident opened", start-run job
    IN->>SC: store vector for this incident (TTL)
  end
  IN-->>AM: 2xx
  Note over GW,DB: independently, a moment later
  GW->>DB: claim next job (FOR UPDATE SKIP LOCKED)
  GW->>GW: run graph, thread_id = incident ID
```

Intake replies only after the transaction commits. A repeat alert attaches to the open incident and does not start a second run.

## 1. Alertmanager

| | |
|---|---|
| Direction | Inbound. Alertmanager calls Intake through its webhook receiver. |
| What arrives | A JSON alert group: group labels, common labels and annotations, and a list of alerts, each with status (firing or resolved), labels, annotations, start time and fingerprint. |
| Authentication | Shared secret (bearer token in the webhook config) or mTLS. Reject anything else. |
| Reply | 2xx once the event is stored. Alertmanager retries failed calls, so every step must be safe to repeat. |

Example of the parts Intake uses (values are made up):

```json
{
  "status": "firing",
  "groupLabels": { "alertname": "KubePodCrashLooping" },
  "commonLabels": { "namespace": "payments", "service": "checkout", "severity": "high" },
  "alerts": [
    {
      "status": "firing",
      "labels": { "pod": "checkout-7d9f" },
      "annotations": { "summary": "Pod restarted 6 times in 15 minutes" },
      "startsAt": "2026-12-14T09:12:00Z",
      "fingerprint": "a1b2c3d4"
    }
  ]
}
```

**When it goes wrong**

- Bad or missing secret: reject with 401 and log the attempt.
- Malformed payload: reject with a 4xx and log it, so a broken alert rule is visible.
- Intake slow or down: Alertmanager retries. Because Intake replies only after storing the event, a retry never loses an alert, and the dedupe step turns a retried alert into "alert attached".

## 2. Embedding model

| | |
|---|---|
| Model | OpenAI `text-embedding-3-small`, default 1536 dimensions. |
| Direction | Outbound call to the OpenAI embeddings API through the agentgateway egress deployment's OpenAI-compatible LLM route, request and response. |
| What is sent | Short alert text: alert name, summary and key labels. No logs or telemetry. |
| What comes back | One vector of 1536 numbers. |
| Credentials | The OpenAI API key is in a Kubernetes Secret in the egress gateway's namespace, mounted only by the gateway pods, so Intake never sees it ([doc 04](../04-tool-gateway-and-permissions.md#what-agentgateway-egress-allows-and-where-its-credentials-live)). |
| Who may call | Intake identifies itself with its own token for the egress gateway. The embeddings route allows only Intake, and the gateway always sends `text-embedding-3-small`. Intake may not use the chat or Slack routes. |

**Why this model**

- Alert text is short and structured, and Intake only compares against open incidents of the same service, so the small model is precise enough.
- It is on the webhook path, so the faster, cheaper call matters more than the last bit of quality.
- Cache entries live about 30 minutes, so only a few hundred vectors exist at once. Shortening the vectors is not needed.
- Switch to `text-embedding-3-large` only if tests on past incidents show wrong merges or missed repeats that a stricter score limit cannot fix.

**Rules that follow from the choice**

- **Pin the model name in config.** Vectors from different models cannot be compared. To change models, let the cache expire (about 30 minutes) while Intake falls back to the exact key.
- **Tune the score limit on this model.** The similarity limit in [doc 07](../07-intake-and-deduplication.md) is set on past alerts embedded with `text-embedding-3-small`. A limit tuned on another model does not carry over.
- **Data leaves the cluster.** Alert text is sent to OpenAI, so labels and annotations must not carry secrets or customer data (see the [README](README.md#open-questions)).

**When it goes wrong**

- **Proposed:** a short timeout. If OpenAI is slow, down or rate-limiting, skip the semantic match and rely on the exact grouping key and the database unique key. Record that the fallback was used in the event.

## 3. Redis semantic cache

| | |
|---|---|
| Direction | Outbound, read and write. |
| Reads | Vector search for similar alerts, filtered to open incidents of the same service and namespace. |
| Writes | The vector of a new incident, with a TTL (assumed 30 minutes). The entry is removed when the incident closes. |
| Separation | Separate database or key prefix from the graph checkpoints. |

**When it goes wrong**

- Redis down: Intake falls back to the database unique key ([doc 05](../05-failure-handling-and-loops.md)). Duplicates worded differently can slip through and open a second incident, which a human can merge.

## 4. Incident record database (Postgres)

| | |
|---|---|
| Direction | Outbound, read and write. |
| Reads | Whether an open incident exists for the grouping key. |
| Writes | A new incident with its ID (a ULID or UUID), then the first event: "incident opened", or "alert attached" with the similarity score and matched incident. For a new incident, the same transaction also inserts a start-run job into `run_jobs` (see section 5). |
| Safety net | A unique key on the open-incident grouping key. If two webhooks race, the second create fails and that alert attaches to the existing incident. |

Intake writes only these first events. After that, the Supervisor is the only writer to the record.

**When it goes wrong**

- Postgres down: Intake cannot store the alert, so it returns 5xx and Alertmanager retries. Because the incident and its start-run job are written together, there is never an incident without a job, or a job without an incident.

## 5. Graph workers, through the Postgres job table

Intake does not call the graph workers. It leaves a start-run job in a `run_jobs` table in the same Postgres database, and a worker claims it. Everything else the workers talk to is in [graph-workers/](../graph-workers/README.md).

| | |
|---|---|
| Direction | Indirect. Intake inserts a job. Graph workers claim it. |
| What is in a job | The incident ID and a pointer to the alert. The graph uses the incident ID as its `thread_id`. |
| When | Only for a new incident. An attached alert is added to the record, and the running graph sees it in its next snapshot. |
| Why a table, not a broker | The job is written in the same transaction as "incident opened", so a crash can never leave an incident with no run. There is no relay and no extra system to run. Volume is a few jobs a minute, which Postgres handles easily. |

### Table sketch

Illustrative, not a final schema.

| Column | Purpose |
|---|---|
| `id` | Job ID |
| `incident_id` | The incident to triage. Unique, so a retried webhook cannot create a second job. |
| `status` | `queued`, `running`, `done`, `failed` or `dead` |
| `attempts` | How many times a worker has claimed it |
| `available_at` | Earliest time a worker may claim it (used for retry backoff) |
| `locked_by`, `locked_until` | Which worker holds it, and until when (the lease) |
| `last_error` | Why the last attempt failed |
| `created_at`, `updated_at` | Timing |

### How workers use it

1. **Claim.** A worker takes the oldest `queued` job whose `available_at` has passed, using `SELECT ... FOR UPDATE SKIP LOCKED`. Two workers never get the same job, and neither blocks the other.
2. **Lease.** The worker sets `status = running` and `locked_until` a short time ahead (assumed 2 minutes). It extends the lease while the graph runs.
3. **Finish.** When the run ends or pauses for approval, the worker marks the job `done`. Resuming after approval is a separate path ([doc 06](../06-slack-and-human-in-the-loop.md)). A `resume` job in this same table is one option, not decided yet.
4. **Wake-up.** Workers poll about once a second. Optionally, Intake sends a Postgres `NOTIFY` after the commit so a waiting worker starts at once.

The `run_jobs` table is work bookkeeping, not part of the incident record. Workers update job rows. The append-only incident record is still written only by Intake (first events), the Supervisor (the graph's events) and the approval endpoint (human decisions), each with its own event types.

**When it goes wrong**

- **Worker dies mid-run.** Its lease expires and another worker claims the job. The graph resumes from the last Redis checkpoint for that `thread_id`, so no work is repeated.
- **Run keeps failing.** Each failure sets `available_at` later (backoff). After the attempt limit (3, `WORKER_MAX_ATTEMPTS`), the job is marked `dead` and the on-call is paged with the record attached.
- **Redis down.** Workers cannot load or save checkpoints, so jobs wait as `queued` in Postgres. Nothing is lost. If Redis stays down, the on-call is paged ([doc 05](../05-failure-handling-and-loops.md)).
- **Job sits queued too long.** A "queued for more than N minutes" alert shows that no worker is taking jobs.

## 6. Notifier and Slack (indirect)

Intake does not call either one. The Notifier reads new events from the incident record. When it sees "incident opened", it creates the Slack incident channel and posts the first summary. When it sees "alert attached", it posts an update ([doc 06](../06-slack-and-human-in-the-loop.md), [notifier/](../notifier/README.md)).

This keeps Intake fast and means one Slack outage cannot block alert intake.

## 7. Kubernetes

| Piece | Use |
|---|---|
| Deployment and Service | Small Deployment behind a Service. More than one replica is safe because the database unique key handles races. |
| Secret | Holds the webhook shared secret (or mTLS certificates). Postgres and Redis credentials for Intake's own users. The OpenAI API key is not here: it is a Secret in the egress gateway's namespace. |
| ServiceAccount | Its identity at the egress gateway. No Kubernetes rights, and no API token mounted; its only token is one for the egress gateway. |
| Network policy | Ingress only from the agentgateway edge deployment. Egress only to the agentgateway egress deployment (for OpenAI), Postgres, Redis and the OTel Collector ([doc 04](../04-tool-gateway-and-permissions.md#one-gateway-product-three-deployments)). |

## 8. OTel Collector (Intake's own telemetry)

Intake runs on the same platform it protects, so it emits its own OTLP metrics, logs and traces.

**Proposed** signals to watch:

- Alerts received, and the split between new incidents and attached alerts.
- Similarity scores of attached alerts, to tune the score limit.
- How often each fallback is used: embedding skipped, Redis down, unique-key conflict.
- Webhook latency and error rate.
- Start-run jobs still `queued` after a time limit, and jobs marked `dead`.

If Intake itself is down, its alerts must reach a human through the existing paging path, not through this system.
