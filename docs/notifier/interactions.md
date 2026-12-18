# Notifier interactions

Each section covers one component the Notifier talks to: the direction, what is exchanged, and what happens when it fails. Items marked **Proposed** are design suggestions that the other docs do not settle yet.

The Notifier reads Postgres directly over mutual TLS. Every call it makes to Slack leaves through the **agentgateway egress** deployment, which holds the Slack token ([doc 04](../04-tool-gateway-and-permissions.md#one-gateway-product-three-deployments)). Nothing calls the Notifier: it pulls its work from the incident record.

**Scope for now: the Notifier only pushes messages to Slack.** It does not page. Who pages, and when, is an open question (section 5).

## One event, from the Notifier's point of view

```mermaid
sequenceDiagram
  participant W as Event writer (Intake, supervisor, approval endpoint)
  participant PG as Postgres
  participant N as Notifier
  participant AE as agentgateway egress
  participant S as Slack

  W->>PG: append event (one transaction)
  PG->>PG: trigger adds a pending delivery row
  PG-->>N: NOTIFY (wake-up, optional)
  N->>PG: claim the oldest pending delivery for one incident (SKIP LOCKED)
  N->>PG: read the event and the incident's channel state
  N->>AE: chat.postMessage or chat.update
  AE->>S: request, with the bot token added
  S-->>N: message ts
  N->>PG: mark delivered, store channel ID and message ts
```

## 1. Postgres: incident record (read)

| | |
|---|---|
| Direction | Read only, direct over mutual TLS with the Notifier's own database user. |
| What it reads | New events and the incident fields needed to render them: severity, service, summary, status, links to the queries behind each finding. |
| What it never does | Append, edit or delete events. The Notifier is a reader of the record, not a writer ([doc 06](../06-slack-and-human-in-the-loop.md#why-the-on-call-can-trust-it)). |
| Why it reads only the record | Slack shows exactly the facts the critic and supervisor used. An agent cannot send a message of its own, skip an update or soften one. |

Events come from three writers: Intake ("incident opened", "alert attached"), the supervisor (findings, hypotheses, steps, "approval requested", "escalated", "incident closed") and the approval endpoint ("approved", "rejected", "hint", "paused").

## 2. Postgres: delivery tables (read and write)

The record is append-only, so the Notifier cannot mark events as sent in it. It keeps its own state in two tables.

**Proposed:**

| Table | Columns (sketch) | Use |
|---|---|---|
| `notifications` | `event_id` (unique), `incident_id`, `kind` (post, update), `status` (pending, sent, dead), `attempts`, `next_attempt_at`, `slack_ts`, `sent_at` | One row per thing to deliver. The unique `event_id` makes a retry harmless: a row that is already `sent` is never sent again. |
| `incident_channels` | `incident_id` (primary key), `slack_channel_id`, `summary_ts`, `last_post_at`, `last_event_at` | Where the incident lives in Slack, which message to edit for status changes, and the times the heartbeat needs. |

How pending rows are created:

- **Proposed:** a trigger on the events table inserts the `notifications` row in the same transaction as the event. No writer has to remember to do it, and an event can never be committed without a delivery row.
- Not proposed: tailing the events table by sequence number. Transactions can commit out of sequence order, so a reader that keeps a "last seen" number can skip an event for good.

How work is claimed:

- The Notifier claims pending rows with `SELECT ... FOR UPDATE SKIP LOCKED`, the same pattern as `run_jobs` ([intake-service/interactions.md](../intake-service/interactions.md#5-graph-workers-through-the-postgres-job-table)).
- **Order within an incident matters** (the summary must exist before a thread reply). A replica takes a per-incident advisory lock and delivers that incident's events oldest first. Different incidents are delivered in parallel.
- `LISTEN/NOTIFY` on new rows wakes the Notifier at once. A short poll (a few seconds) covers a missed notification.

**When it goes wrong**

- **Postgres down:** there is nothing to read, and Intake cannot record alerts either ([doc 05](../05-failure-handling-and-loops.md)). Alertmanager's own rules page directly.
- **A delivery keeps failing:** retry with backoff, then mark the row `dead` after a set number of attempts (**Proposed:** 10). Dead deliveries are counted in the Notifier's metrics, and the alert in section 8 catches them.

## 3. agentgateway egress

| | |
|---|---|
| Direction | Outbound only. The Notifier's only network path to Slack. |
| Routes used | HTTPS to the Slack Web API only. No LLM routes: the Notifier uses no model. |
| Credentials | The Slack bot token is held by the egress gateway and added to each request, so the Notifier never sees it. |
| What the gateway checks | The Notifier's identity, that it calls only the Slack route, rate limits, and an audit entry per call. |

**When it goes wrong**

- **Egress down:** Slack posts stop. Events wait as `pending` and are delivered in order when egress returns ([doc 05](../05-failure-handling-and-loops.md)). The delivery-lag alert in section 8 pages a human through Alertmanager, not through this path.

## 4. Slack Web API

**Built:** one shared incidents channel with a thread per incident ([decision 30](../09-decisions-and-tradeoffs.md)). The first event opens the thread with `chat.postMessage` and its `ts` is kept in `incident_channels`; every event after it is a reply in that thread. After "approved" or "rejected", `chat.update` edits the card. Text from the record is escaped. Quiet events (tool calls, budget) are not posted. Events already older than 30 minutes when first seen are skipped, so a first start does not flood the channel. The table below is the full design, with a channel per incident:

| Call | When |
|---|---|
| `conversations.create`, `conversations.invite` | "Incident opened": create `#inc-<id>` and invite the on-call group |
| `chat.postMessage` (top level) | The first summary message |
| `pins.add` | Pin the summary, which then shows the live status |
| `chat.update` | Status changes edit the pinned summary, so the channel stays readable. Approval cards are edited to show who approved or rejected, and when. |
| `chat.postMessage` (thread reply) | Findings, hypotheses, steps and human input, each with links to the query behind it |
| `chat.postMessage` with Block Kit buttons | "Approval requested": the approval card ([doc 06](../06-slack-and-human-in-the-loop.md#approval-back-in)) |
| `conversations.archive` | "Incident closed": after the final summary, following the retention policy |

What the Notifier does **not** do with Slack:

- **Receive clicks.** Button clicks go from Slack over Socket Mode to the approval endpoint. The Notifier only renders the card.
- **Create approval IDs.** The supervisor writes the action ID and its expiry into the "approval requested" event. The Notifier puts them on the buttons as they are.

**Rate limits:** Slack allows about one message per second per channel. The per-incident order of delivery keeps the Notifier within that, and on HTTP 429 it waits for the `Retry-After` time before trying again.

**When it goes wrong**

- **Slack down or rate-limited:** events wait and are delivered in order later. If the oldest pending update is older than a set time (**Proposed:** 5 minutes), the delivery-lag alert in section 8 fires.
- **Channel creation fails** (name taken, missing scope): fall back to a thread in a shared incidents channel and record the fallback.

## 5. Paging (open question)

The Notifier does not page for now. Its only outside call is to Slack.

Several docs say a cap or failure ends in a page, and that no progress for 10 minutes pages the on-call again ([doc 05](../05-failure-handling-and-loops.md), [doc 06](../06-slack-and-human-in-the-loop.md#why-the-on-call-can-trust-it)). None of them names who sends that page. Until that is decided:

- Escalations, caps reached and failures are posted to the incident's Slack channel like any other event.
- The first page for a critical alert still comes from Alertmanager directly, outside this system ([doc 04](../04-tool-gateway-and-permissions.md#what-does-not-go-through-agentgateway)).
- A failing Notifier is caught by the Alertmanager rule in section 8.

What a decision needs to cover: which component pages, on which events (escalation, no progress, approval waiting, updates not reaching Slack), and which paging tool ([doc 10](../10-assumptions-and-open-questions.md), question 3).

## 6. Timer: heartbeat

The heartbeat is the only thing the Notifier does without a new event. It runs from `incident_channels`.

- **Heartbeat.** For each open incident with no post in the last 10 minutes (assumed), post a short "still working: step N, waiting on X" message, so silence is never ambiguous ([doc 06](../06-slack-and-human-in-the-loop.md#channel-layout)).
- **No progress.** Doc 05 re-pages after 10 minutes with no new event. The Notifier only shows this in Slack (the heartbeat says nothing has changed). Who pages is open (section 5).

Only one replica should run the timer at a time, or every heartbeat is posted twice. **Proposed:** take a Postgres advisory lock for the timer loop, so if the replica that holds it dies, another takes over.

## 7. Kubernetes

| Piece | Use |
|---|---|
| Deployment | **Proposed:** 2 replicas. They share delivery work through `SKIP LOCKED` and per-incident locks, and one runs the timers. |
| ServiceAccount | The Notifier's identity toward the egress gateway, and the mTLS identity Postgres admits. No Kubernetes RBAC. |
| Secrets | Its own Postgres credentials only. The Slack tokens live in the egress gateway. |
| Network policy | Egress only to the agentgateway egress deployment, Postgres and the OTel Collector. No ingress: nothing calls the Notifier. |

## 8. OTel Collector

The Notifier sends its own telemetry over OTLP, directly to the Collector.

**Proposed** signals:

- **Delivery lag:** age of the oldest `pending` delivery. This is the main health signal.
- Deliveries sent, retried and marked dead, by kind (post, update).
- Slack 429 responses and the time spent waiting on them.
- Open incidents with no post in the last heartbeat interval.

**Proposed:** an Alertmanager rule on delivery lag (for example, over 5 minutes) and on dead deliveries pages a human directly. The Notifier is the only path for triage updates, so its own failure must be caught by something that does not depend on it.
