# Intake service

Intake is the front door of the triage system. It is a small web service in plain code, with no LLM. It receives alert webhooks from Alertmanager and turns each one into either a new incident or an update to an open one. Then it starts the triage graph.

Its responsibilities, the incident ID and duplicate detection are described in [07. Intake and deduplication](../07-intake-and-deduplication.md). This folder covers **what Intake talks to** and how.

| Document | What it covers |
|---|---|
| [interactions.md](interactions.md) | Each component Intake talks to: direction, what is exchanged, and what happens when that component fails |

## Where Intake sits

```mermaid
flowchart LR
  AM["Alertmanager"] -->|"1. alert webhook (shared secret or mTLS)"| IN["Intake service"]
  IN -->|"2. embed alert text"| EMB["Embedding model"]
  IN <-->|"3. similar open incidents?"| SC[("Redis semantic cache")]
  IN -->|"4. create or find incident, write first event"| DB[("Incident record database")]
  IN -->|"5. start run (incident ID)"| Q["Run queue"]
  Q --> GW["Graph workers (LangGraph)"]
  DB -.->|"new event (read by Notifier, not Intake)"| NT["Notifier"] -.-> SL["Slack"]
  SEC["Kubernetes Secret"] -.->|"webhook secret"| IN
  IN -.->|"own metrics, logs, traces"| OT["OTel Collector"]
```

Solid arrows are calls Intake makes or receives. Dotted arrows are indirect: Intake never calls the Notifier or Slack. They react to the event Intake writes.

## Summary of interactions

| # | Component | Direction | Why Intake needs it | Detail |
|---|---|---|---|---|
| 1 | Alertmanager | Inbound | The only source of alerts | [Alertmanager](interactions.md#1-alertmanager) |
| 2 | Embedding model | Outbound | Turns alert text into a vector for similarity search | [Embedding model](interactions.md#2-embedding-model) |
| 3 | Redis semantic cache | Outbound, read and write | Finds an open incident that the alert repeats | [Redis semantic cache](interactions.md#3-redis-semantic-cache) |
| 4 | Incident record database | Outbound, read and write | Creates or finds the incident and writes the first event. Its unique key is the safety net against duplicates. | [Incident record database](interactions.md#4-incident-record-database) |
| 5 | Run queue and graph workers | Outbound | Starts the LangGraph run without making Alertmanager wait | [Run queue and graph workers](interactions.md#5-run-queue-and-graph-workers) |
| 6 | Notifier and Slack | Indirect | They react to the event Intake writes | [Notifier and Slack](interactions.md#6-notifier-and-slack-indirect) |
| 7 | Kubernetes (Secret, Service, network policy) | Platform | Holds the webhook secret and limits who can reach Intake | [Kubernetes](interactions.md#7-kubernetes) |
| 8 | OTel Collector | Outbound | Intake's own telemetry, so the front door can be watched | [OTel Collector](interactions.md#8-otel-collector-intakes-own-telemetry) |

## What Intake does not talk to

These boundaries are deliberate. They keep Intake small and keep it from becoming a second supervisor.

- **Specialist agents, critic, supervisor.** Intake only starts a run. It never routes work inside the graph.
- **Tool gateway and tool backends.** Intake reads no telemetry, logs or Kubernetes state. The alert is only a pointer, and the specialists pull their own evidence.
- **Slack.** All Slack messages come from the Notifier.
- **Checkpointer.** The graph workers own checkpoints. Intake only passes the incident ID, which becomes the `thread_id`.
- **Any LLM for reasoning.** The embedding model is used only for similarity, not to make decisions.

## Open questions

1. **Resolved alerts.** Alertmanager also sends "resolved" notifications. Should Intake record them as events on the open incident, and should a resolve stop or shorten a run in progress?
2. **Run queue technology.** Which queue starts graph runs (for example a Redis stream or a database-backed job table), and how is a lost hand-off detected? See [interactions.md](interactions.md#5-run-queue-and-graph-workers).
3. **Embedding model.** Which model, and whether it runs in the cluster or as an external API (already listed in [doc 10](../10-assumptions-and-open-questions.md)).
4. **Alert sources other than Alertmanager.** None are planned. If more are added, each needs its own verification and normalisation.
