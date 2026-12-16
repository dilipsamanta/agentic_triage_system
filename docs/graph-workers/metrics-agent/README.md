# Metrics agent

The Metrics agent is one of the five specialists the supervisor sends out in each evidence round. It looks at the affected service's metrics around the first symptom: traffic, errors, latency, saturation (memory, CPU) and SLO burn, compared with the time before. It returns one typed finding with evidence, never raw data.

It is an LLM agent service with read-only tools, scoped to the incident. It never changes anything, never calls another agent, and never writes to the incident record. The supervisor validates its finding and the critic weighs it against the others.

An example of its work is in [08. Worked example](../../08-example-crash-looping-pod.md#2-each-specialist-pulls-its-own-evidence). This folder covers **what the Metrics agent talks to** and how.

| Document | What it covers |
|---|---|
| [interactions.md](interactions.md) | Each component the Metrics agent talks to: direction, what is exchanged, and what happens when it fails |

## Where the Metrics agent sits

```mermaid
flowchart LR
  S["Supervisor (graph worker)"] <-->|"1. A2A: task; typed finding"| AI{{"agentgateway internal"}}
  AI <--> A["Metrics agent"]
  A <-->|"2. MCP, read-only"| AI
  AI <--> T["Metrics store"]
  A -->|"5. LLM"| AE{{"agentgateway egress"}}
  AE --> L["LLM provider"]
  A -->|"7. OTLP, direct"| OT["OTel Collector"]
```

## Summary of interactions

| # | Component | Direction | Why the agent needs it | Detail |
|---|---|---|---|---|
| 1 | Supervisor, through agentgateway internal | Inbound A2A | The task and snapshot in, one typed finding out | [Supervisor](interactions.md#1-supervisor-through-agentgateway-internal) |
| 2 | Metrics store, through agentgateway internal | Outbound MCP, read-only | The evidence itself, scoped to the incident | [Tools](interactions.md#2-tools-through-agentgateway-internal) |
| 3 | What it looks for | Its own checks | The signals it is responsible for, and what it reports as gaps | [What it looks for](interactions.md#3-what-it-looks-for) |
| 4 | Loop and caps | Enforced in the agent and the gateway | About 6 tool calls or 2 minutes, then answer | [Caps](interactions.md#4-investigation-loop-and-caps) |
| 5 | LLM provider, through agentgateway egress | Outbound | Choose queries, read results, write the finding | [LLM](interactions.md#5-llm-provider-through-agentgateway-egress) |
| 6 | Kubernetes | Platform | Its own Deployment and identity | [Kubernetes](interactions.md#6-kubernetes) |
| 7 | OTel Collector | Outbound, direct | Investigations, caps, gaps | [OTel](interactions.md#7-otel-collector) |

## What the Metrics agent does not do

- **Change anything.** Read-only tools only.
- **Look outside its scope.** agentgateway lets only this agent call its tools. Its MCP server runs a query only if every series selector names the allowed namespace exactly and it looks back at most 26 hours, and the metrics store keeps only the allowed namespaces ([how](interactions.md#2-tools-through-agentgateway-internal)).
- **Call other agents.** Only the supervisor calls agents. Its finding reaches the critic through the supervisor.
- **Treat missing data as healthy.** What it could not check is listed in the finding.
- **Write anything.** No route to Postgres or Redis.

## Open questions

1. ~~**Metrics store and its MCP server.**~~ Decided: Prometheus with kube-state-metrics, read through a small read-only MCP server of our own ([decisions 19 and 20](../../09-decisions-and-tradeoffs.md)). Still open: the production store (long-term storage, high availability), and application metrics from the OTel Collector.
2. **Baseline windows.** The proposal is the hour before plus the same hour a day earlier. Weekly patterns may need a week-ago baseline.
3. **Query limits.** Starting values, to tune on real incidents: 26 hours back at most, 6 hours per range query, 60 points and 10 series per range result, 20 series per instant result, and Prometheus's own 20 second timeout and 2 million samples per query. To tune on real incidents.
