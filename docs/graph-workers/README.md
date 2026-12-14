# Graph workers

Graph workers are the pods that run the LangGraph triage graph. Every agent in the design (supervisor, the five specialists, critic, Executor, Verify) runs as a node inside a worker process. Workers are stateless: each run's state is in a Redis checkpoint and its history is in the Postgres incident record, so any worker can pick up any incident and a worker can be killed at any time.

The graph itself (nodes, edges, caps) is described in [02. Architecture](../02-architecture.md) and [05. Failure handling and loops](../05-failure-handling-and-loops.md). This folder covers **what the workers talk to** and how.

| Document | What it covers |
|---|---|
| [supervisor-pattern.md](supervisor-pattern.md) | The supervisor design pattern the graph follows, with an expanded diagram across the worker pods |
| [interactions.md](interactions.md) | Each component the workers talk to: direction, what is exchanged, and what happens when it fails |

## Who the workers talk to

```mermaid
flowchart LR
  subgraph W["Graph worker pod"]
    G["LangGraph graph: supervisor, specialists, critic, human gate, Executor, verify"]
  end
  PGJ[("Postgres: run_jobs")] <-->|"1. claim job, extend lease, finish"| G
  PGR[("Postgres: incident record")] <-->|"2. read snapshot, supervisor appends events"| G
  R[("Redis: checkpoints")] <-->|"3. save after every step, load on resume"| G
  LLM["LLM provider"] <-->|"4. prompts and answers"| G
  G -->|"5. tool calls"| AG["agentgateway"] --> T["Telemetry stores, Kubernetes API, deploy history, runbook steps"]
  AP["Approval endpoint (from Slack)"] -.->|"6. approval or human input, via Postgres"| PGJ
  PGR -.->|"7. new events (read by Notifier, not workers)"| N["Notifier: Slack, paging"]
  G -.->|"8. own telemetry and run traces"| OT["OTel Collector"]
```

Solid arrows are calls the workers make. Dotted arrows are indirect: workers never call Slack, the paging tool or the approval endpoint. They meet through events and jobs in Postgres.

## Summary of interactions

| # | Component | Direction | Why workers need it | Detail |
|---|---|---|---|---|
| 1 | Postgres `run_jobs` table | Read and write | Get work: claim a start-run job, hold its lease, mark it done | [Run jobs](interactions.md#1-postgres-job-table) |
| 2 | Postgres incident record | Read and write | Agents read a snapshot. Only the supervisor node appends events. | [Incident record](interactions.md#2-postgres-incident-record) |
| 3 | Redis | Read and write | Save and load checkpoints. Remove cache entries at close. | [Redis](interactions.md#3-redis-checkpoints-and-close-cleanup) |
| 4 | LLM provider | Outbound | Reasoning for supervisor, specialists, critic and Verify | [LLM provider](interactions.md#4-llm-provider) |
| 5 | Tool gateway (agentgateway) | Outbound | Every tool call: specialist reads, Verify's metric checks, the Executor's approved write | [Tool gateway](interactions.md#5-tool-gateway-agentgateway) |
| 6 | Approval endpoint | Indirect, through Postgres | Brings the on-call's approval, rejection or hint back into a paused graph | [Approvals and human input](interactions.md#6-approvals-and-human-input-indirect) |
| 7 | Notifier and paging | Indirect, through the incident record | Every event the supervisor writes becomes a Slack update or a page | [Notifier and paging](interactions.md#7-notifier-and-paging-indirect) |
| 8 | Kubernetes | Platform | Runs the workers, gives them an identity, limits their network | [Kubernetes](interactions.md#8-kubernetes) |
| 9 | OTel Collector | Outbound | Worker health and a trace of every graph run | [OTel Collector](interactions.md#9-otel-collector) |

## What the workers do not talk to

- **Tool backends directly.** No telemetry store, Kubernetes API or deploy system is reachable except through agentgateway. The network policy enforces this.
- **Slack and the paging tool.** All messages and pages come from the Notifier, so an agent cannot skip or soften an update.
- **Intake and Alertmanager.** Workers only see the job Intake left and the events in the record.
- **Redis semantic cache search.** Workers only delete an incident's cache entries at close. Matching alerts is Intake's job.

## Open questions

1. **Agent identity at the gateway.** All agents run in one worker pod, so the pod's identity alone cannot tell the Logs agent from the Executor. How is the calling agent proven to agentgateway? A proposal is in [interactions.md](interactions.md#5-tool-gateway-agentgateway).
2. **How a resume reaches a worker.** Doc 06 says the approval click reaches "an HTTPS endpoint on our API" and the graph resumes, but not how. The proposal is a `resume` job in `run_jobs` ([interactions.md](interactions.md#6-approvals-and-human-input-indirect)).
3. **Who calls the paging tool.** The docs say every cap or failure ends in a page, but name no component that pages. The proposal is the Notifier, reading an "escalated" event ([interactions.md](interactions.md#7-notifier-and-paging-indirect)).
4. **LLM provider and models per agent.** Not chosen yet ([doc 10](../10-assumptions-and-open-questions.md)).
5. **Where runbooks live** and how the critic, which has no tools, gets them ([doc 10](../10-assumptions-and-open-questions.md)).
6. **Where the kill switch flag is stored.** [Doc 05](../05-failure-handling-and-loops.md#kill-switch) says the gateway and the Executor check it, but not where it lives.
