# Intake interactions

Each section covers one component Intake talks to: the direction, what is exchanged, and what Intake does when that component fails. Items marked **Proposed** are design suggestions that the other docs do not settle yet.

For what Intake decides (dedupe rules, incident ID, guards against wrong merges), see [07. Intake and deduplication](../07-intake-and-deduplication.md).

## One alert, end to end

```mermaid
sequenceDiagram
  participant AM as Alertmanager
  participant IN as Intake
  participant EM as Embedding model
  participant SC as Redis semantic cache
  participant DB as Incident record DB
  participant Q as Run queue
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
    IN->>DB: create incident (unique key) and "incident opened"
    IN->>SC: store vector for this incident (TTL)
    IN->>Q: start run (incident ID)
    Q->>GW: run graph, thread_id = incident ID
  end
  IN-->>AM: 2xx
```

Intake replies only after the event is safely in the database. A repeat alert attaches to the open incident and does not start a second run.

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
| Direction | Outbound, request and response. |
| What is sent | Short alert text: alert name, summary and key labels. No logs or telemetry. |
| What comes back | One vector. |
| Model | Not chosen yet ([open questions](../10-assumptions-and-open-questions.md)). |

**When it goes wrong**

- **Proposed:** a short timeout. If the model is slow or down, skip the semantic match and rely on the exact grouping key and the database unique key. Record that the fallback was used in the event.

## 3. Redis semantic cache

| | |
|---|---|
| Direction | Outbound, read and write. |
| Reads | Vector search for similar alerts, filtered to open incidents of the same service and namespace. |
| Writes | The vector of a new incident, with a TTL (assumed 30 minutes). The entry is removed when the incident closes. |
| Separation | Separate database or key prefix from the graph checkpoints. |

**When it goes wrong**

- Redis down: Intake falls back to the database unique key ([doc 05](../05-failure-handling-and-loops.md)). Duplicates worded differently can slip through and open a second incident, which a human can merge.

## 4. Incident record database

| | |
|---|---|
| Direction | Outbound, read and write. |
| Reads | Whether an open incident exists for the grouping key. |
| Writes | A new incident with its ID (a ULID or UUID), then the first event: "incident opened", or "alert attached" with the similarity score and matched incident. |
| Safety net | A unique key on the open-incident grouping key. If two webhooks race, the second create fails and that alert attaches to the existing incident. |

Intake writes only these first events. After that, the Supervisor is the only writer to the record.

**When it goes wrong**

- Database down: Intake cannot store the alert, so it returns 5xx and Alertmanager retries. It never starts a run for an incident that is not recorded.

## 5. Run queue and graph workers

| | |
|---|---|
| Direction | Outbound. Intake puts a "start run" message on a queue. The graph workers take it. |
| What is sent | Only the incident ID and a pointer to the alert. The graph uses the incident ID as its `thread_id`. |
| Why a queue | A graph run can take minutes. Alertmanager should get a fast reply, and workers can restart without losing work. |
| When | Only for a new incident. An attached alert is added to the record, and the running graph sees it in its next snapshot. |

**When it goes wrong**

- **Proposed:** write a "run requested" event in the same database transaction as "incident opened", and have a small relay publish it to the queue (the outbox pattern). If Intake crashes between the database and the queue, the relay still starts the run. A run that never starts would otherwise be silent.
- Queue technology is an open question (see the [README](README.md#open-questions)).

## 6. Notifier and Slack (indirect)

Intake does not call either one. The Notifier reads new events from the incident record. When it sees "incident opened", it creates the Slack incident channel and posts the first summary. When it sees "alert attached", it posts an update ([doc 06](../06-slack-and-human-in-the-loop.md)).

This keeps Intake fast and means one Slack outage cannot block alert intake.

## 7. Kubernetes

| Piece | Use |
|---|---|
| Deployment and Service | Small Deployment behind a Service. More than one replica is safe because the database unique key handles races. |
| Secret | Holds the webhook shared secret (or mTLS certificates). |
| Network policy | **Proposed:** allow ingress only from Alertmanager, and egress only to the embedding model, Redis, the database, the queue and the OTel Collector. |

## 8. OTel Collector (Intake's own telemetry)

Intake runs on the same platform it protects, so it emits its own OTLP metrics, logs and traces.

**Proposed** signals to watch:

- Alerts received, and the split between new incidents and attached alerts.
- Similarity scores of attached alerts, to tune the score limit.
- How often each fallback is used: embedding skipped, Redis down, unique-key conflict.
- Webhook latency and error rate.
- Runs requested but not started after a time limit.

If Intake itself is down, its alerts must reach a human through the existing paging path, not through this system.
