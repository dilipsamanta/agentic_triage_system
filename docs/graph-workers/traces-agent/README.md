# Traces agent

The Traces agent is one of the five specialists the supervisor sends out in each evidence round. It looks at distributed traces to and from the affected service: which calls fail or slow down, where in the call chain the problem starts, and whether it starts in this service or in something it depends on. It returns one typed finding with evidence, never raw data.

It is an LLM agent service with read-only tools, scoped to the incident. It never changes anything, never calls another agent, and never writes to the incident record. The supervisor validates its finding and the critic weighs it against the others.

An example of its work is in [08. Worked example](../../08-example-crash-looping-pod.md#2-each-specialist-pulls-its-own-evidence). This folder covers **what the Traces agent talks to** and how.

| Document | What it covers |
|---|---|
| [interactions.md](interactions.md) | Each component the Traces agent talks to: direction, what is exchanged, and what happens when it fails |

## Where the Traces agent sits

```mermaid
flowchart LR
  S["Supervisor (graph worker)"] <-->|"1. A2A: task; typed finding"| AI{{"agentgateway internal"}}
  AI <--> A["Traces agent"]
  A <-->|"2. MCP, read-only"| AI
  AI <--> T["Trace store"]
  A -->|"5. LLM"| AE{{"agentgateway egress"}}
  AE --> L["LLM provider"]
  A -->|"7. OTLP, direct"| OT["OTel Collector"]
```

## Summary of interactions

| # | Component | Direction | Why the agent needs it | Detail |
|---|---|---|---|---|
| 1 | Supervisor, through agentgateway internal | Inbound A2A | The task and snapshot in, one typed finding out | [Supervisor](interactions.md#1-supervisor-through-agentgateway-internal) |
| 2 | Trace store, through agentgateway internal | Outbound MCP, read-only | The evidence itself, scoped to the incident | [Tools](interactions.md#2-tools-through-agentgateway-internal) |
| 3 | What it looks for | Its own checks | The signals it is responsible for, and what it reports as gaps | [What it looks for](interactions.md#3-what-it-looks-for) |
| 4 | Loop and caps | Enforced in the agent and the gateway | About 6 tool calls or 2 minutes, then answer | [Caps](interactions.md#4-investigation-loop-and-caps) |
| 5 | LLM provider, through agentgateway egress | Outbound | Choose queries, read results, write the finding | [LLM](interactions.md#5-llm-provider-through-agentgateway-egress) |
| 6 | Kubernetes | Platform | Its own Deployment and identity | [Kubernetes](interactions.md#6-kubernetes) |
| 7 | OTel Collector | Outbound, direct | Investigations, caps, gaps | [OTel](interactions.md#7-otel-collector) |

## What the Traces agent does not do

- **Change anything.** Read-only tools only.
- **Look outside its scope.** agentgateway lets only this agent call its tools; its MCP server checks the scope of every call, and the backend's own permissions back it up ([doc 04](../../04-tool-gateway-and-permissions.md#how-tool-calls-are-scoped)).
- **Call other agents.** Only the supervisor calls agents. Its finding reaches the critic through the supervisor.
- **Treat missing data as healthy.** What it could not check is listed in the finding.
- **Write anything.** No route to Postgres or Redis.

## Open questions

1. ~~**Trace store and its MCP server.**~~ Decided: Jaeger, read through a small read-only MCP server of our own ([decisions 19 and 21](../../09-decisions-and-tradeoffs.md)). Still open: the production setup (persistent storage), and the OTel Collector in front of it ([doc 10](../../10-assumptions-and-open-questions.md), question 14).
2. **One hop or more.** The proposal is the service plus its direct callers and callees. Wider scope finds more but costs more and widens what the agent can see. Built first: every service in the incident's namespace, with spans from any other namespace removed, so a call into another namespace shows only as the caller's client span.
3. **Sampling.** Whether error traces are always kept (tail sampling), which makes "no error traces" a real signal.
