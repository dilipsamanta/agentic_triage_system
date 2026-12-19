# Supervisor

The supervisor is the first node of the triage graph and the hub of the [supervisor pattern](../supervisor-pattern.md). Every run starts with it: it plans each round, sends tasks to the specialists, checks what comes back, asks the critic to review, and decides what happens next. It is also the only part of the graph that writes to the incident record.

**The incident record** is the permanent, append-only history of each incident: one event per step, finding, decision and action, never edited or deleted. It is stored in **Postgres**, in an events table keyed by incident ID, and it is what Slack shows, what the agents get their snapshot from, and what the postmortem reads ([doc 03](../../03-state-and-checkpointing.md#incident-record)). It is separate from the LangGraph checkpoint in Redis, which is only the graph's save file and expires after the incident closes. Three components write to the record, each only its own event types: Intake (incident opened, alert attached), the approval endpoint (human decisions) and the supervisor (everything the graph does).

It runs as a node inside the graph worker pod, not as a separate service. It uses a model only to plan rounds. Everything that enforces a rule (validation, caps, budget, the fixed path to the human gate, closing and escalating) is plain code.

This folder covers **what the supervisor talks to** and how.

| Document | What it covers |
|---|---|
| [interactions.md](interactions.md) | Each component the supervisor talks to: direction, what is exchanged, and what happens when it fails |

## Where the supervisor sits

```mermaid
flowchart LR
  J[("run_jobs: start, resume, verify")] -->|"1. worker claims a job"| S["Supervisor node"]
  S <-->|"2. snapshot, events (direct, mTLS)"| PG[("Postgres: incident record")]
  S <-->|"3. checkpoints (LangGraph, direct)"| R[("Redis")]
  S -->|"4. plan the round"| AE{{"agentgateway egress"}}
  AE --> L["LLM provider"]
  S <-->|"5, 6, 8. A2A"| AI{{"agentgateway internal"}}
  AI <--> SP["Specialists"]
  AI <--> C["Critic"]
  AI <--> V["Verify"]
  S -->|"7. fixed path"| HG["Human gate, then Executor"]
  S -->|"8. delayed verify job"| J
  S -->|"10. OTLP, direct"| OT["OTel Collector"]
```

## Summary of interactions

| # | Component | Direction | Why the supervisor needs it | Detail |
|---|---|---|---|---|
| 1 | Graph worker runtime and `run_jobs` | Started by a claimed job | Every run, resume and verify starts here | [Runtime](interactions.md#1-graph-worker-runtime-and-run_jobs) |
| 2 | Postgres incident record | Read and write, direct | Snapshot and human input in. The only writer of graph events. | [Incident record](interactions.md#2-postgres-incident-record) |
| 3 | Redis | Through LangGraph | Counters and state survive any crash | [Checkpoints](interactions.md#3-redis-checkpoints) |
| 4 | LLM provider, through egress | Outbound | Plan round 1 (3 specialists, built), validated, with a fixed plan as the fallback | [LLM](interactions.md#4-llm-provider-through-agentgateway-egress) |
| 5 | Specialists, through internal | Outbound A2A, in parallel | Gather evidence as typed findings | [Specialists](interactions.md#5-specialists-through-agentgateway-internal) |
| 6 | Critic, through internal | Outbound A2A | Review findings and propose an action | [Critic](interactions.md#6-critic-through-agentgateway-internal) |
| 7 | Human gate and Executor | Next nodes in the pod | Pause for approval, then run one step | [Fixed path](interactions.md#7-human-gate-and-executor-inside-the-pod) |
| 8 | Verify, through internal | Outbound A2A, after a delay | Judge recovery, then close, reopen or escalate | [Verify](interactions.md#8-verify-through-agentgateway-internal) |
| 9 | Caps and budget | Plain code | Every loop ends. Escalation is the default exit. | [Caps](interactions.md#9-caps-budget-and-escalation) |
| 10 | OTel Collector | Outbound, direct | Plans, rejections, rounds, caps, budget | [OTel](interactions.md#10-otel-collector) |
| 11 | KEDA | Platform | Scales the graph worker pods, and so the supervisor, on ready rows in `run_jobs` | [Scaling](interactions.md#11-scaling-with-keda) |

## How the supervisor scales

The supervisor runs inside the graph worker pod, so it scales with the graph worker Deployment. **Decided:** KEDA counts the rows in `run_jobs` that are ready to run and keeps one graph worker pod per ready row, between a minimum of 2 and a capped maximum. Incidents waiting for approval, and verify jobs that are not due yet, have no ready row, so they hold no pod. Details: [interactions.md](interactions.md#11-scaling-with-keda).

## What the supervisor does not do

- **Investigate.** It never calls a telemetry or Kubernetes tool. The specialists do.
- **Judge causes.** Ranking is the critic's job. The supervisor checks the review and acts on it.
- **Approve or run actions.** The human approves, the Executor runs.
- **Talk to Slack.** Every event it writes becomes a Slack message through the Notifier.
- **Let the model skip a rule.** A plan outside the allowed set is replaced, and caps are counted in code.

## Open questions

1. **Default plan per alert type.** Decided and built: a fixed 3 per alert type, used when the model is down or its plan is rejected ([interactions.md](interactions.md#4-llm-provider-through-agentgateway-egress)). Still open: whether some alerts should ask more than 3.
2. **How human input reaches a running round.** The proposal is to read new human events before each plan, so a pause can take up to one round to apply.
3. **Job kinds.** Built: `resume` and `verify` jobs next to `start`, each unique per incident, kind and the event that caused it.
4. **Where runbooks live,** since the supervisor looks them up for the critic ([doc 10](../../10-assumptions-and-open-questions.md), question 8).
5. **Budgets per severity** ([doc 10](../../10-assumptions-and-open-questions.md), question 7).
