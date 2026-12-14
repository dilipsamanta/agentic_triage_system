# Graph workers

Graph workers are the pods that run the LangGraph triage graph: the supervisor, the human gate and the Executor. The LLM agents (the five specialists, the critic and Verify) run as separate **agent services**, and the supervisor calls them over A2A. Every call a worker makes, to an agent, a tool, a model or a data store, passes through agentgateway, the only gateway in the system ([doc 04](../04-tool-gateway-and-permissions.md#one-gateway-for-all-communication)).

Workers are stateless: each run's state is in a Redis checkpoint and its history is in the Postgres incident record, so any worker can pick up any incident and a worker can be killed at any time.

The graph itself (nodes, edges, caps) is described in [02. Architecture](../02-architecture.md) and [05. Failure handling and loops](../05-failure-handling-and-loops.md). This folder covers **what the workers talk to** and how.

| Document | What it covers |
|---|---|
| [supervisor-pattern.md](supervisor-pattern.md) | The supervisor design pattern the graph follows, with an expanded diagram across the worker pods and agent services |
| [interactions.md](interactions.md) | Each component the workers talk to: direction, what is exchanged, and what happens when it fails |

## Who the workers talk to

```mermaid
flowchart LR
  subgraph W["Graph worker pod"]
    G["Supervisor graph: supervisor, human gate, Executor"]
  end
  G <-->|"every call"| AG{{"agentgateway"}}
  AG <-->|"1, 2. TCP: claim jobs, read snapshot, append events"| PG[("Postgres: run_jobs, incident record")]
  AG <-->|"3. TCP: checkpoints"| R[("Redis")]
  AG <-->|"4. LLM route"| LLM["LLM provider"]
  AG <-->|"5. A2A: task + snapshot, typed finding"| AGT["Agent services: 5 specialists, critic, Verify"]
  AG <-->|"5. MCP: scoped tool calls"| T["Tools: telemetry stores, Kubernetes API, deploy history, runbook steps"]
  AGT <-->|"their own LLM and MCP calls"| AG
  AG -->|"9. OTLP"| OT["OTel Collector"]
  AP["Approval endpoint (from Slack)"] -.->|"6. approval or hint, as a resume job in Postgres"| PG
  PG -.->|"7. new events (read by Notifier, not workers)"| N["Notifier: Slack, paging"]
```

Solid arrows are calls, all through agentgateway. Dotted arrows are indirect: workers never call Slack, the paging tool or the approval endpoint. They meet through events and jobs in Postgres.

## Summary of interactions

| # | Component | Direction | Why workers need it | Detail |
|---|---|---|---|---|
| 1 | Postgres `run_jobs` table | Read and write, TCP through agentgateway | Get work: claim a start-run job, hold its lease, mark it done | [Run jobs](interactions.md#1-postgres-job-table) |
| 2 | Postgres incident record | Read and write, TCP through agentgateway | Read the snapshot for the agents. Only the supervisor node appends events. | [Incident record](interactions.md#2-postgres-incident-record) |
| 3 | Redis | Read and write, TCP through agentgateway | Save and load checkpoints. Remove cache entries at close. | [Redis](interactions.md#3-redis-checkpoints-and-close-cleanup) |
| 4 | LLM provider | Outbound, LLM route through agentgateway | Supervisor routing (the agents make their own model calls) | [LLM provider](interactions.md#4-llm-provider) |
| 5 | Agent services and tools | A2A and MCP through agentgateway | Ask the agents for findings. The Executor's one approved write. | [Agents and tools](interactions.md#5-agentgateway-agents-and-tools) |
| 6 | Approval endpoint | Indirect, through Postgres | Brings the on-call's approval, rejection or hint back into a paused graph | [Approvals and human input](interactions.md#6-approvals-and-human-input-indirect) |
| 7 | Notifier and paging | Indirect, through the incident record | Every event the supervisor writes becomes a Slack update or a page | [Notifier and paging](interactions.md#7-notifier-and-paging-indirect) |
| 8 | Kubernetes | Platform | Runs the workers and agent services, gives each its own identity, limits the network to agentgateway | [Kubernetes](interactions.md#8-kubernetes) |
| 9 | OTel Collector | Outbound, through agentgateway | Worker health and a trace of every graph run | [OTel Collector](interactions.md#9-otel-collector) |

## What the workers do not talk to

- **Anything directly.** A worker pod's only network path is agentgateway. The network policy enforces this.
- **Slack and the paging tool.** All messages and pages come from the Notifier, so an agent cannot skip or soften an update.
- **Intake and Alertmanager.** Workers only see the job Intake left and the events in the record.
- **Redis semantic cache search.** Workers only delete an incident's cache entries at close. Matching alerts is Intake's job.

## Open questions

1. **How a resume reaches a worker.** Doc 06 says the approval reaches the approval endpoint and the graph resumes, but not how. The proposal is a `resume` job in `run_jobs` ([interactions.md](interactions.md#6-approvals-and-human-input-indirect)).
2. **Who calls the paging tool.** The docs say every cap or failure ends in a page, but name no component that pages. The proposal is the Notifier, reading an "escalated" event ([interactions.md](interactions.md#7-notifier-and-paging-indirect)).
3. **LLM provider and models per agent.** Not chosen yet ([doc 10](../10-assumptions-and-open-questions.md)).
4. **Where runbooks live** and how the critic, which has no tools, gets them ([doc 10](../10-assumptions-and-open-questions.md)).
5. **Where the kill switch flag is stored.** [Doc 05](../05-failure-handling-and-loops.md#kill-switch) says agentgateway and the Executor check it, but not where it lives.

Agent identity at the gateway is no longer open: each agent is its own service with its own identity ([interactions.md](interactions.md#how-the-calling-agent-is-identified)).
