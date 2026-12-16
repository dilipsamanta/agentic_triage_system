# Kubernetes agent

The Kubernetes agent is one of the five specialists the supervisor sends out in each evidence round. It looks at the state of the affected workload in Kubernetes: pod and container status, why containers exited, restarts, events, scheduling and rollouts. It returns one typed finding with evidence, never raw data.

It is an LLM agent service with read-only tools, scoped to the incident. It never changes anything, never calls another agent, and never writes to the incident record. The supervisor validates its finding and the critic weighs it against the others.

An example of its work is in [08. Worked example](../../08-example-crash-looping-pod.md#2-each-specialist-pulls-its-own-evidence). This folder covers **what the Kubernetes agent talks to** and how.

| Document | What it covers |
|---|---|
| [interactions.md](interactions.md) | Each component the Kubernetes agent talks to: direction, what is exchanged, and what happens when it fails |

## Where the Kubernetes agent sits

```mermaid
flowchart LR
  S["Supervisor (graph worker)"] <-->|"1. A2A: task; typed finding"| AI{{"agentgateway internal"}}
  AI <--> A["Kubernetes agent"]
  A <-->|"2. MCP, read-only"| AI
  AI <--> T["Kubernetes API (read-only)"]
  A -->|"5. LLM"| AE{{"agentgateway egress"}}
  AE --> L["LLM provider"]
  A -->|"7. OTLP, direct"| OT["OTel Collector"]
```

## Summary of interactions

| # | Component | Direction | Why the agent needs it | Detail |
|---|---|---|---|---|
| 1 | Supervisor, through agentgateway internal | Inbound A2A | The task and snapshot in, one typed finding out | [Supervisor](interactions.md#1-supervisor-through-agentgateway-internal) |
| 2 | Kubernetes API (read-only), through agentgateway internal | Outbound MCP, read-only | The evidence itself, scoped to the incident | [Tools](interactions.md#2-tools-through-agentgateway-internal) |
| 3 | What it looks for | Its own checks | The signals it is responsible for, and what it reports as gaps | [What it looks for](interactions.md#3-what-it-looks-for) |
| 4 | Loop and caps | Enforced in the agent and the gateway | About 6 tool calls or 2 minutes, then answer | [Caps](interactions.md#4-investigation-loop-and-caps) |
| 5 | LLM provider, through agentgateway egress | Outbound | Choose queries, read results, write the finding | [LLM](interactions.md#5-llm-provider-through-agentgateway-egress) |
| 6 | Kubernetes | Platform | Its own Deployment and identity | [Kubernetes](interactions.md#6-kubernetes) |
| 7 | OTel Collector | Outbound, direct | Investigations, caps, gaps | [OTel](interactions.md#7-otel-collector) |

## What the Kubernetes agent does not do

- **Change anything.** Read-only tools only.
- **Look outside its scope.** agentgateway lets only this agent call its tools, and only those tools by name. Its MCP server refuses any namespace outside the allowed ones, and the MCP server's RBAC grants read rights only there ([how](interactions.md#2-tools-through-agentgateway-internal)).
- **Call other agents.** Only the supervisor calls agents. Its finding reaches the critic through the supervisor.
- **Treat missing data as healthy.** What it could not check is listed in the finding.
- **Write anything.** No route to Postgres or Redis.

## Open questions

1. ~~**Kubernetes MCP server.**~~ Decided: a small read-only one of our own ([decision 19](../../09-decisions-and-tradeoffs.md)). Still open: binding its namespace to the incident's own namespace instead of the allowed list ([doc 10](../../10-assumptions-and-open-questions.md), question 13).
2. **Node access.** The proposal is read-only access to the pod's own node. That is cluster-scoped, so it needs its own rule.
3. **Event retention.** Whether events are exported to the log store so they outlive the default hour.
