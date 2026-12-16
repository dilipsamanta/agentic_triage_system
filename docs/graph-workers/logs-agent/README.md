# Logs agent

The Logs agent is one of the five specialists the supervisor sends out in each evidence round. It looks at the affected pods' logs in the window: new error patterns, stack traces, and the last lines a container wrote before it exited. It returns one typed finding with evidence, never raw data.

It is an LLM agent service with read-only tools, scoped to the incident. It never changes anything, never calls another agent, and never writes to the incident record. The supervisor validates its finding and the critic weighs it against the others.

An example of its work is in [08. Worked example](../../08-example-crash-looping-pod.md#2-each-specialist-pulls-its-own-evidence). This folder covers **what the Logs agent talks to** and how.

| Document | What it covers |
|---|---|
| [interactions.md](interactions.md) | Each component the Logs agent talks to: direction, what is exchanged, and what happens when it fails |

## Where the Logs agent sits

```mermaid
flowchart LR
  S["Supervisor (graph worker)"] <-->|"1. A2A: task; typed finding"| AI{{"agentgateway internal"}}
  AI <--> A["Logs agent"]
  A <-->|"2. MCP, read-only"| AI
  AI <--> T["Log store"]
  A -->|"5. LLM"| AE{{"agentgateway egress"}}
  AE --> L["LLM provider"]
  A -->|"7. OTLP, direct"| OT["OTel Collector"]
```

## Summary of interactions

| # | Component | Direction | Why the agent needs it | Detail |
|---|---|---|---|---|
| 1 | Supervisor, through agentgateway internal | Inbound A2A | The task and snapshot in, one typed finding out | [Supervisor](interactions.md#1-supervisor-through-agentgateway-internal) |
| 2 | Log store, through agentgateway internal | Outbound MCP, read-only | The evidence itself, scoped to the incident | [Tools](interactions.md#2-tools-through-agentgateway-internal) |
| 3 | What it looks for | Its own checks | The signals it is responsible for, and what it reports as gaps | [What it looks for](interactions.md#3-what-it-looks-for) |
| 4 | Loop and caps | Enforced in the agent and the gateway | About 6 tool calls or 2 minutes, then answer | [Caps](interactions.md#4-investigation-loop-and-caps) |
| 5 | LLM provider, through agentgateway egress | Outbound | Choose queries, read results, write the finding | [LLM](interactions.md#5-llm-provider-through-agentgateway-egress) |
| 6 | Kubernetes | Platform | Its own Deployment and identity | [Kubernetes](interactions.md#6-kubernetes) |
| 7 | OTel Collector | Outbound, direct | Investigations, caps, gaps | [OTel](interactions.md#7-otel-collector) |

## What the Logs agent does not do

- **Change anything.** Read-only tools only.
- **Look outside its scope.** agentgateway lets only this agent call its tools; its MCP server checks the scope of every call, and the backend's own permissions back it up ([doc 04](../../04-tool-gateway-and-permissions.md#how-tool-calls-are-scoped)).
- **Call other agents.** Only the supervisor calls agents. Its finding reaches the critic through the supervisor.
- **Treat missing data as healthy.** What it could not check is listed in the finding.
- **Write anything.** No route to Postgres or Redis.

## Open questions

1. ~~**Log store and its MCP server.**~~ Decided: Loki, read through a small read-only MCP server of our own ([decisions 19 and 22](../../09-decisions-and-tradeoffs.md)). Still open: persistent storage and retention for production.
2. **Redaction rules** in the OTel Collector ([doc 10](../../10-assumptions-and-open-questions.md), question 10). Built first: `password=`, `secret=`, `token=` and `api_key=` values, bearer tokens and e-mail addresses, redacted by the collector and again by the MCP server. Other personal data is not covered yet.
3. ~~**Row limit and pattern grouping.**~~ Decided: the MCP server groups lines into patterns itself, from a sample of up to 1000 lines per window, with exact totals from Loki beside; searches return at most 200 lines.
