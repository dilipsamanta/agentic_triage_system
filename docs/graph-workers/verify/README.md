# Verify

Verify answers one question after the Executor has run an approved step: did the symptom actually recover? Its verdict decides whether the incident closes, goes back for another round of evidence, or goes to the on-call.

It is an agent service, called by the supervisor over A2A. It reads metrics and other telemetry with read-only tools and uses a model to explain the result. The decision to close rests on plain-code checks: an incident closes only when the condition of the alert that opened it is clear and stays clear.

**Built and tested on a local cluster** ([decision 26](../../09-decisions-and-tradeoffs.md)): the checks decide and the model only explains, the supervisor waits for it with a delayed job, and it can call two read-only tools, the metrics `query` tool and the Kubernetes `list_pods` tool.

How it fits into the graph is described in [02. Architecture](../../02-architecture.md) and [05. Failure handling and loops](../../05-failure-handling-and-loops.md). This folder covers **what Verify talks to** and how.

| Document | What it covers |
|---|---|
| [interactions.md](interactions.md) | Each component Verify talks to: direction, what is exchanged, and what happens when it fails |

## Where Verify sits

```mermaid
flowchart LR
  X["Executor: action executed"] --> S["Supervisor (graph worker)"]
  S -.->|"wait for settle time: verify job in run_jobs"| S
  S <-->|"1. A2A: task, typed verdict"| AI{{"agentgateway internal"}}
  AI <--> V["Verify service"]
  V <-->|"4. MCP, read-only"| AI
  AI <--> T["Metric query and Kubernetes list_pods tools<br/>(trace and log tools: not needed yet)"]
  V -->|"5. LLM"| AE{{"agentgateway egress"}}
  AE --> L["LLM provider"]
  V -.->|"7. OTLP, direct (not built)"| OT["OTel Collector"]
  S -->|"recovered"| C["Close incident"]
  S -->|"not recovered (max 2)"| R["Reopen: new evidence round"]
  S -->|"worse, inconclusive, no verdict,<br/>or a dry run not recovered"| E["Escalate to on-call"]
```

Verify only returns a verdict. The supervisor acts on it: closing, reopening and escalating are graph decisions, recorded by the supervisor.

## Summary of interactions

| # | Component | Direction | Why Verify needs it | Detail |
|---|---|---|---|---|
| 1 | Supervisor, through agentgateway internal | Inbound A2A | Gets the alert, the executed step and the findings. Returns the verdict. | [Supervisor](interactions.md#1-supervisor-through-agentgateway-internal) |
| 2 | The verdict | Returned to the supervisor | Recovered, not recovered, worse or inconclusive, each with evidence | [Verdict](interactions.md#2-the-verdict) |
| 3 | Recovery rule | Plain code, then the model | The alert's own condition decides. The model explains, and can only make a verdict more cautious. | [How recovery is decided](interactions.md#3-how-recovery-is-decided) |
| 4 | Read-only tools, through agentgateway internal | Outbound MCP | The alert's query and step-specific checks, scoped to the incident | [Tools](interactions.md#4-read-only-tools-through-agentgateway-internal) |
| 5 | LLM provider, through agentgateway egress | Outbound | Supporting signals and the written explanation | [LLM provider](interactions.md#5-llm-provider-through-agentgateway-egress) |
| 6 | Kubernetes | Platform | Runs it with its own read-only identity | [Kubernetes](interactions.md#6-kubernetes) |
| 7 | OTel Collector | Outbound, direct | Verdicts, inconclusive rate, disagreements with the on-call | [OTel Collector](interactions.md#7-otel-collector) |

## What Verify does not do

- **Change anything.** No write tools. It cannot undo a step: it can only report "worse", and the undo goes through the human gate.
- **Close or reopen the incident.** It returns a verdict. The supervisor decides and records.
- **Keep state.** The retry count lives in the graph state, so restarting Verify cannot reset the cap.
- **Read Postgres or Redis.** Everything it needs arrives in the A2A task.
- **Treat missing data as healthy.** No data means "inconclusive", which goes to a human.

## Open questions

1. **Where the alert's rule comes from.** Built: Verify keeps its own recovery rule per alert name, written to match the standard rule, and an alert without one is always inconclusive ([interactions.md](interactions.md#3-how-recovery-is-decided)). Still open: reading the rule (its query and threshold) from the Alertmanager payload or a rule store, so the two cannot drift apart.
2. **Settle time and observation window.** Built: 5 and 10 minutes for every step, set on the graph worker. They may need to differ per step and per service.
3. **Restarts from something else.** "Not worse" compares restarts with the 10 minutes before the step, so a spike with another cause (a node restart) reads as "worse". A baseline over a longer time, or a second signal, would make it fairer.
4. **Alertmanager "resolved" notifications.** Should Intake's handling of a resolved alert ([intake-service/README.md](../../intake-service/README.md#open-questions)) feed into Verify as a supporting signal?
5. **Close automatically, or ask the on-call?** Today "recovered" closes the incident. Early on, the on-call might confirm closes, as in the shadow and assist stages of [doc 10](../../10-assumptions-and-open-questions.md#suggested-rollout).
