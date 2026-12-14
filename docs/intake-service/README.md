# Intake service

Intake is the front door of the triage system. It is a small web service in plain code, with no LLM. It receives alert webhooks from Alertmanager and turns each one into either a new incident or an update to an open one. Then it starts the triage graph.

Its responsibilities, the incident ID and duplicate detection are described in [07. Intake and deduplication](../07-intake-and-deduplication.md). This folder covers **what Intake talks to** and how.

| Document | What it covers |
|---|---|
| [interactions.md](interactions.md) | Each component Intake talks to: direction, what is exchanged, and what happens when that component fails |

## Where Intake sits

```mermaid
flowchart LR
  AM["Alertmanager"] -->|"1. alert webhook (HTTPS)"| AG{{"agentgateway"}}
  AG -->|"1. webhook (shared secret or mTLS)"| IN["Intake service"]
  IN <-->|"2 to 4, 8: every outbound call"| AG
  AG <-->|"2. embeddings (LLM route)"| EMB["OpenAI text-embedding-3-small"]
  AG <-->|"3. TCP"| SC[("Redis semantic cache")]
  AG <-->|"4. TCP: one transaction"| DB[("Postgres: incident record and run_jobs table")]
  AG -->|"8. OTLP"| OT["OTel Collector"]
  GW["Graph workers (LangGraph)"] -.->|"5. claim start-run job, also via agentgateway"| AG
  DB -.->|"new event (read by Notifier, not Intake)"| NT["Notifier"]
  SEC["Kubernetes Secret"] -.->|"webhook secret"| IN
```

Every connection in and out of Intake passes through agentgateway, the only gateway in the system ([doc 04](../04-tool-gateway-and-permissions.md#one-gateway-for-all-communication)). Intake has no direct path to Alertmanager, OpenAI, Redis, Postgres or the OTel Collector. Solid arrows are calls. Dotted arrows are indirect: Intake never calls the Notifier or Slack. They react to the event Intake writes. Intake also never calls the graph workers. They pick up the job Intake writes to Postgres.

## Summary of interactions

| # | Component | Direction | Why Intake needs it | Detail |
|---|---|---|---|---|
| 0 | agentgateway | Every call, in and out | The only path to and from every other component |  [doc 04](../04-tool-gateway-and-permissions.md#one-gateway-for-all-communication) |
| 1 | Alertmanager | Inbound, through agentgateway | The only source of alerts | [Alertmanager](interactions.md#1-alertmanager) |
| 2 | Embedding model: OpenAI `text-embedding-3-small` | Outbound, external API | Turns alert text into a vector for similarity search | [Embedding model](interactions.md#2-embedding-model) |
| 3 | Redis semantic cache | Outbound, read and write | Finds an open incident that the alert repeats | [Redis semantic cache](interactions.md#3-redis-semantic-cache) |
| 4 | Incident record database (Postgres) | Outbound, read and write | Creates or finds the incident, writes the first event and, for a new incident, a start-run job, all in one transaction. Its unique key is the safety net against duplicates. | [Incident record database](interactions.md#4-incident-record-database-postgres) |
| 5 | Graph workers | Indirect, through the `run_jobs` table | Workers claim the start-run job, so Alertmanager never waits for a graph run | [Graph workers](interactions.md#5-graph-workers-through-the-postgres-job-table) |
| 6 | Notifier and Slack | Indirect | They react to the event Intake writes | [Notifier and Slack](interactions.md#6-notifier-and-slack-indirect) |
| 7 | Kubernetes (Secret, Service, network policy) | Platform | Holds the webhook secret and limits who can reach Intake | [Kubernetes](interactions.md#7-kubernetes) |
| 8 | OTel Collector | Outbound | Intake's own telemetry, so the front door can be watched | [OTel Collector](interactions.md#8-otel-collector-intakes-own-telemetry) |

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
