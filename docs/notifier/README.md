# Notifier

The Notifier turns events in the incident record into Slack messages: a thread per incident in the incidents channel, its updates and approval cards. It is a small service in plain code, with no LLM, so no agent can skip, delay or soften an update.

It reads the record and nothing else. It never writes events, never receives Slack clicks and never decides anything about the incident. If an event is in the record, the on-call sees it. If it is not, no message is sent.

**Scope for now: Slack only.** The Notifier does not page. Who pages is an open question below.

**Built** in the code repo's `services/slack`, with the approval endpoint: a thread per incident in one shared channel, every event in order, approval cards edited after the decision. Not built yet: a channel per incident, the pinned summary and the heartbeat.

How the on-call uses Slack is described in [06. Slack and the human in the loop](../06-slack-and-human-in-the-loop.md). This folder covers **what the Notifier talks to** and how.

| Document | What it covers |
|---|---|
| [interactions.md](interactions.md) | Each component the Notifier talks to: direction, what is exchanged, and what happens when it fails |

## Where the Notifier sits

```mermaid
flowchart LR
  WR["Event writers: Intake, supervisor, approval endpoint"] -.->|"append events"| PG[("Postgres: incident record")]
  PG -->|"1. read events (direct, mTLS)"| N["Notifier"]
  N <-->|"2. delivery state (direct, mTLS)"| DT[("Postgres: notifications, incident_channels")]
  N -->|"3. Slack calls"| AE{{"agentgateway egress"}}
  AE -->|"4. posts, edits, approval cards"| SL["Slack Web API"]
  N -->|"8. OTLP, direct"| OT["OTel Collector"]
  SL -.->|"button clicks, over Socket Mode (not the Notifier)"| AP["Approval endpoint"]
  AM["Alertmanager"] -.->|"first page for critical alerts, and Notifier lag alert, direct"| PT["Paging tool"]
```

Solid arrows are the Notifier's own calls. Dotted arrows are paths it is not part of: events are written by others, clicks go to the approval endpoint, and paging happens without it.

## Summary of interactions

| # | Component | Direction | Why the Notifier needs it | Detail |
|---|---|---|---|---|
| 1 | Postgres incident record | Read only, direct over mTLS | The only source of what to say | [Incident record](interactions.md#1-postgres-incident-record-read) |
| 2 | Postgres delivery tables | Read and write, direct over mTLS | Which events are delivered, where each incident lives in Slack, and the timers | [Delivery tables](interactions.md#2-postgres-delivery-tables-read-and-write) |
| 3 | agentgateway egress | Outbound | The only way out to Slack. Holds the Slack token. | [agentgateway egress](interactions.md#3-agentgateway-egress) |
| 4 | Slack Web API | Outbound, through egress | The incident's thread, its updates and approval cards (later: a channel per incident and a pinned summary) | [Slack](interactions.md#4-slack-web-api) |
| 5 | Paging tool | None for now | Not in scope. Who pages is open. | [Paging](interactions.md#5-paging-open-question) |
| 6 | Timer | Internal | Heartbeat for open incidents, so silence is never ambiguous | [Heartbeat](interactions.md#6-timer-heartbeat) |
| 7 | Kubernetes | Platform | Runs the Notifier, gives it an identity, limits its network | [Kubernetes](interactions.md#7-kubernetes) |
| 8 | OTel Collector | Outbound, direct | Delivery lag and failures, so a silent Notifier is caught | [OTel Collector](interactions.md#8-otel-collector) |

## What the Notifier does not talk to

- **Agents, the supervisor and the graph workers.** It learns everything from events. Nothing calls it, and it calls none of them.
- **Redis.** It never reads checkpoints or the semantic cache.
- **Any LLM.** Messages are built from templates over event fields, so the same event always produces the same message.
- **Slack interactivity.** Button clicks go to the approval endpoint. The Notifier holds no Slack token and makes no approval decision.
- **The paging tool and Alertmanager.** The Notifier sends no pages for now. The first page for a critical alert comes from Alertmanager directly.

## Open questions

1. **Who pages, and when.** The docs say every cap or failure, and no progress for 10 minutes, ends in a page, but name no sender. Left open: for now the Notifier only posts to Slack ([interactions.md](interactions.md#5-paging-open-question)).
2. **Paging on an approval request.** An approval waits up to 15 minutes. Whether the on-call should also be paged, or whether the Slack notification is enough, depends on question 1.
3. **Channel per incident or shared channel with threads** ([doc 10](../10-assumptions-and-open-questions.md), question 11). The delivery tables work for both.
4. **Paging tool** (PagerDuty, Opsgenie or other) and how its incident links to the Slack channel ([doc 10](../10-assumptions-and-open-questions.md), question 3).
5. **Message templates.** Where they live, and who may change them, since a template change changes what the on-call sees for every incident.
6. **Retention.** How long incident channels stay before archiving, and whether delivery rows are kept with the incident record or cleaned up.
