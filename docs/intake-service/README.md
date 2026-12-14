# Intake service

Intake is the front door of the triage system. It is a small web service in plain code, with no LLM. It receives alert webhooks from Alertmanager and turns each one into either a new incident or an update to an open one. Then it starts the triage graph.

Its responsibilities, the incident ID and duplicate detection are described in [07. Intake and deduplication](../07-intake-and-deduplication.md). This folder covers **what Intake talks to** and how.

| Document | What it covers |
|---|---|
| [interactions.md](interactions.md) | Each component Intake talks to: direction, what is exchanged, and what happens when that component fails |

## Where Intake sits

```mermaid
flowchart LR
  AM["Alertmanager"] -->|"1. alert webhook (HTTPS)"| EDGE{{"agentgateway edge"}}
  EDGE -->|"1. webhook (shared secret or mTLS)"| IN["Intake service"]
  IN -->|"2. embeddings"| EG{{"agentgateway egress"}}
  EG <-->|"2. LLM route"| EMB["OpenAI text-embedding-3-small"]
  IN <-->|"3. direct, mTLS"| SC[("Redis semantic cache")]
  IN <-->|"4. direct, mTLS: one transaction"| DB[("Postgres: incident record and run_jobs table")]
  IN -->|"8. OTLP, direct"| OT["OTel Collector"]
  GW["Graph workers (LangGraph)"] -.->|"5. claim start-run job"| DB
  DB -.->|"new event (read by Notifier, not Intake)"| NT["Notifier"]
  SEC["Kubernetes Secret"] -.->|"webhook secret"| IN
```

Alerts reach Intake only through the agentgateway edge deployment, and its only outside call, to OpenAI, leaves through the egress deployment. Redis, Postgres and the OTel Collector are reached directly over mutual TLS, so a gateway fault never stops Intake from recording an alert ([doc 04](../04-tool-gateway-and-permissions.md#one-gateway-product-three-deployments)). Solid arrows are calls. Dotted arrows are indirect: Intake never calls the Notifier or Slack. They react to the event Intake writes. Intake also never calls the graph workers. They pick up the job Intake writes to Postgres.

## Summary of interactions

| # | Component | Direction | Why Intake needs it | Detail |
|---|---|---|---|---|
| 0 | agentgateway (edge and egress) | Inbound alerts, outbound embedding calls | The only way in from Alertmanager and the only way out to OpenAI | [doc 04](../04-tool-gateway-and-permissions.md#one-gateway-product-three-deployments) |
| 1 | Alertmanager | Inbound, through the agentgateway edge | The only source of alerts | [Alertmanager](interactions.md#1-alertmanager) |
| 2 | Embedding model: OpenAI `text-embedding-3-small` | Outbound, through the agentgateway egress | Turns alert text into a vector for similarity search | [Embedding model](interactions.md#2-embedding-model) |
| 3 | Redis semantic cache | Direct, mTLS, read and write | Finds an open incident that the alert repeats | [Redis semantic cache](interactions.md#3-redis-semantic-cache) |
| 4 | Incident record database (Postgres) | Direct, mTLS, read and write | Creates or finds the incident, writes the first event and, for a new incident, a start-run job, all in one transaction. Its unique key is the safety net against duplicates. | [Incident record database](interactions.md#4-incident-record-database-postgres) |
| 5 | Graph workers | Indirect, through the `run_jobs` table | Workers claim the start-run job, so Alertmanager never waits for a graph run | [Graph workers](interactions.md#5-graph-workers-through-the-postgres-job-table) |
| 6 | Notifier and Slack | Indirect | They react to the event Intake writes | [Notifier and Slack](interactions.md#6-notifier-and-slack-indirect) |
| 7 | Kubernetes (Secret, Service, network policy) | Platform | Holds the webhook secret and limits who can reach Intake | [Kubernetes](interactions.md#7-kubernetes) |
| 8 | OTel Collector | Outbound, direct | Intake's own telemetry, so the front door can be watched | [OTel Collector](interactions.md#8-otel-collector-intakes-own-telemetry) |

## What Intake does not talk to

These boundaries are deliberate. They keep Intake small and keep it from becoming a second supervisor.

- **Specialist agents, critic, supervisor.** Intake only starts a run. It never routes work inside the graph.
- **Tool backends.** Intake makes no MCP tool calls. It reads no telemetry, logs or Kubernetes state. The alert is only a pointer, and the specialists pull their own evidence.
- **Slack.** All Slack messages come from the Notifier.
- **Checkpointer.** The graph workers own checkpoints. Intake only passes the incident ID, which becomes the `thread_id`.
- **Any LLM for reasoning.** The embedding model is used only for similarity, not to make decisions.

## Open questions

1. **Resolved alerts.** Alertmanager also sends "resolved" notifications. Should Intake record them as events on the open incident, and should a resolve stop or shorten a run in progress?
2. **Job lease and retry limits.** How long a worker may hold a job before another can take it over, and how many attempts before a job is marked dead. Starting values are in [interactions.md](interactions.md#5-graph-workers-through-the-postgres-job-table).
3. **Alert text sent to OpenAI.** Confirm that alert labels and annotations never carry secrets or customer data, since they leave the cluster for embedding.
4. **Alert sources other than Alertmanager.** None are planned. If more are added, each needs its own verification and normalisation.
