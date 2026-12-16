# Graph workers

Graph workers are the pods that run the LangGraph triage graph: the supervisor, the human gate and the Executor. The LLM agents (the five specialists, the critic and Verify) run as separate **agent services**, and the supervisor calls them over A2A. Every agent, tool and model call a worker makes passes through agentgateway (internal deployment for A2A and MCP, egress for models). Postgres, Redis and the OTel Collector are reached directly over mutual TLS ([doc 04](../04-tool-gateway-and-permissions.md#one-gateway-product-three-deployments)).

Workers are stateless: each run's state is in a Redis checkpoint and its history is in the Postgres incident record, so any worker can pick up any incident and a worker can be killed at any time.

The graph itself (nodes, edges, caps) is described in [02. Architecture](../02-architecture.md) and [05. Failure handling and loops](../05-failure-handling-and-loops.md). This folder covers **what the workers talk to** and how.

| Document | What it covers |
|---|---|
| [supervisor-pattern.md](supervisor-pattern.md) | The supervisor design pattern the graph follows, with an expanded diagram across the worker pods and agent services |
| [interactions.md](interactions.md) | Each component the workers talk to: direction, what is exchanged, and what happens when it fails |
| [supervisor/](supervisor/README.md) | The supervisor node: the start of every run, plans rounds, validates and records, enforces caps |
| [traces-agent/](traces-agent/README.md) | The Traces agent: one of the five specialists |
| [metrics-agent/](metrics-agent/README.md) | The Metrics agent: one of the five specialists |
| [logs-agent/](logs-agent/README.md) | The Logs agent: one of the five specialists |
| [kubernetes-agent/](kubernetes-agent/README.md) | The Kubernetes agent: one of the five specialists |
| [change-agent/](change-agent/README.md) | The Change agent: one of the five specialists |
| [critic/](critic/README.md) | The critic agent: reviews findings, ranks causes, matches runbooks, or asks for another round |
| [verify/](verify/README.md) | The Verify agent: checks whether the symptom recovered after an approved step |

## Who the workers talk to

```mermaid
flowchart LR
  subgraph W["Graph worker pod"]
    G["Supervisor graph: supervisor, human gate, Executor"]
  end
  G <-->|"1, 2. direct, mTLS: claim jobs, read snapshot, append events"| PG[("Postgres: run_jobs, incident record")]
  G <-->|"3. direct, mTLS: checkpoints"| R[("Redis")]
  G -->|"9. OTLP, direct"| OT["OTel Collector"]
  G <-->|"5. A2A and MCP"| AI{{"agentgateway internal"}}
  AI <-->|"5. A2A: task + snapshot, typed finding"| AGT["Agent services: 5 specialists, critic, Verify"]
  AGT <-->|"5. MCP"| AI
  AI <-->|"5. MCP: scoped tool calls"| T["Tools: telemetry stores, Kubernetes API, deploy history, runbook steps"]
  G -->|"4. model calls"| AE{{"agentgateway egress"}}
  AGT -->|"model calls"| AE
  AE <-->|"4. LLM route"| LLM["LLM provider"]
  AP["Approval endpoint (from Slack)"] -.->|"6. approval or hint, as a resume job in Postgres"| PG
  PG -.->|"7. new events (read by Notifier, not workers)"| N["Notifier: Slack"]
```

Solid arrows are calls. Agent, tool and model calls go through agentgateway; data stores and telemetry are direct. Dotted arrows are indirect: workers never call Slack, the paging tool or the approval endpoint. They meet through events and jobs in Postgres.

## Summary of interactions

| # | Component | Direction | Why workers need it | Detail |
|---|---|---|---|---|
| 1 | Postgres `run_jobs` table | Read and write, direct over mTLS | Get work: claim a start-run job, hold its lease, mark it done | [Run jobs](interactions.md#1-postgres-job-table) |
| 2 | Postgres incident record | Read and write, direct over mTLS | Read the snapshot for the agents. Only the supervisor node appends events. | [Incident record](interactions.md#2-postgres-incident-record) |
| 3 | Redis | Read and write, direct over mTLS | Save and load checkpoints. Remove cache entries at close. | [Redis](interactions.md#3-redis-checkpoints-and-close-cleanup) |
| 4 | LLM provider | Outbound, LLM route through agentgateway egress | Supervisor routing (the agents make their own model calls) | [LLM provider](interactions.md#4-llm-provider) |
| 5 | Agent services and tools | A2A and MCP through agentgateway internal | Ask the agents for findings. The Executor's one approved write. | [Agents and tools](interactions.md#5-agentgateway-agents-and-tools) |
| 6 | Approval endpoint | Indirect, through Postgres | Brings the on-call's approval, rejection or hint back into a paused graph | [Approvals and human input](interactions.md#6-approvals-and-human-input-indirect) |
| 7 | Notifier | Indirect, through the incident record | Every event the supervisor writes becomes a Slack update | [Notifier](interactions.md#7-notifier-indirect) |
| 8 | Kubernetes | Platform | Runs the workers and agent services, gives each its own identity, limits each pod's network paths | [Kubernetes](interactions.md#8-kubernetes) |
| 9 | OTel Collector | Outbound, direct | Worker health and a trace of every graph run | [OTel Collector](interactions.md#9-otel-collector) |

## What the workers do not talk to

- **Agents, tools or outside services directly.** Those are reached only through agentgateway. The network policy enforces this.
- **Slack and the paging tool.** All Slack messages come from the Notifier, so an agent cannot skip or soften an update. Who pages is open.
- **Intake and Alertmanager.** Workers only see the job Intake left and the events in the record.
- **Redis semantic cache search.** Workers only delete an incident's cache entries at close. Matching alerts is Intake's job.

## Open questions

1. **How a resume reaches a worker.** Doc 06 says the approval reaches the approval endpoint and the graph resumes, but not how. The proposal is a `resume` job in `run_jobs` ([interactions.md](interactions.md#6-approvals-and-human-input-indirect)).
2. **Who calls the paging tool.** The docs say every cap or failure ends in a page, but name no component that pages. Left open: for now the Notifier only posts to Slack ([notifier/interactions.md](../notifier/interactions.md#5-paging-open-question)).
3. **LLM provider and models per agent.** Not chosen yet ([doc 10](../10-assumptions-and-open-questions.md)).
4. **Where runbooks live** and how the critic, which has no tools, gets them. The proposal is that the supervisor sends candidate runbooks in the critic's task ([critic/interactions.md](critic/interactions.md#3-runbooks)).
5. **How the write path reads the kill switch.** Where it lives is decided: one row in Postgres, read live by the Executor, changed only with the admin login ([executor/interactions.md](../executor/interactions.md#5-kill-switch)). Open: which component checks it a second time on the write call.

Agent identity at the gateway is no longer open: each agent is its own service with its own identity ([interactions.md](interactions.md#how-the-calling-agent-is-identified)).
