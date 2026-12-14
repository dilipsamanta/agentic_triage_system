# Agentic Incident Triage System

A multi-agent system that triages production incidents on a Kubernetes platform that already emits OpenTelemetry (OTel) data. It groups alerts into incidents, gathers evidence with separate specialist agents, ranks likely causes, asks a human to approve any production change in Slack, runs one pre-approved fix step, and verifies recovery.

**Status:** design document. It captures the architecture discussed on 2026-12-08 to 2026-12-14. No code yet.
**Orchestration:** LangGraph (Python).

## Core idea in one paragraph

Agents think, humans own writes. A supervisor routes each incident to five read-only specialist agents (traces, metrics, logs, Kubernetes, changes). A critic compares their findings and ranks causes. Any production change pauses the graph until the on-call approves it in Slack. Every call, internal or external (agent to agent, agent to tool, service to database, and to and from outside services), goes through one gateway, agentgateway, which enforces identity, role and scope outside the model. All facts live in one append-only incident record. Every loop has a cap, and escalation to a human is the default exit.

## Documents

| # | Document | What it covers |
|---|---|---|
| 1 | [docs/01-overview-and-goals.md](docs/01-overview-and-goals.md) | Problem, goals, non-goals, design principles |
| 2 | [docs/02-architecture.md](docs/02-architecture.md) | Overall diagram, components, end-to-end flow, LangGraph mapping and code sketch, LLM vs plain code, where each piece runs |
| 3 | [docs/03-state-and-checkpointing.md](docs/03-state-and-checkpointing.md) | Incident record, reducers, Redis checkpointer, crash and approval flows |
| 4 | [docs/04-tool-gateway-and-permissions.md](docs/04-tool-gateway-and-permissions.md) | agentgateway as the single gateway for all traffic, permission matrix, software options |
| 5 | [docs/05-failure-handling-and-loops.md](docs/05-failure-handling-and-loops.md) | Failure modes, budgets, loop caps, kill switch |
| 6 | [docs/06-slack-and-human-in-the-loop.md](docs/06-slack-and-human-in-the-loop.md) | Notifier, Slack channel layout, approval flow |
| 7 | [docs/07-intake-and-deduplication.md](docs/07-intake-and-deduplication.md) | Intake service, incident ID, Redis semantic cache. Interactions in [docs/intake-service/](docs/intake-service/README.md) |
| 8 | [docs/08-example-crash-looping-pod.md](docs/08-example-crash-looping-pod.md) | Worked example, step by step |
| 9 | [docs/09-decisions-and-tradeoffs.md](docs/09-decisions-and-tradeoffs.md) | Decision records and the hardest implementation challenges |
| 10 | [docs/10-assumptions-and-open-questions.md](docs/10-assumptions-and-open-questions.md) | Numbers and tools assumed, open questions, rollout plan |

Component folders, each with what the component talks to: [intake-service](docs/intake-service/README.md) · [redis](docs/redis/README.md) · [graph-workers](docs/graph-workers/README.md)

## High-level diagram

```mermaid
flowchart LR
  subgraph PLAT["Kubernetes platform (already in place)"]
    Pods["App pods emit OTLP"] --> Coll["OTel Collector"] --> Stores["Telemetry stores: metrics, traces, logs"] --> Alerting["Alerting via Alertmanager"]
  end

  Alerting -->|"alert webhook"| Intake["Intake: dedupe, makes incident ID (plain code)"]
  Intake <--> Cache[("Redis semantic cache")]
  Intake --> Sup["Supervisor: routes work, owns the state"]

  Sup --> Tr["Traces agent"]
  Sup --> Me["Metrics agent"]
  Sup --> Lo["Logs agent"]
  Sup --> Ku["Kubernetes agent"]
  Sup --> Ch["Change agent"]

  Tr --> Critic["Critic: checks evidence, ranks causes"]
  Me --> Critic
  Lo --> Critic
  Ku --> Critic
  Ch --> Critic

  Critic -. "gaps: ask again (max 3 rounds)" .-> Sup
  Critic --> Gate["Human gate: on-call approves in Slack"]
  Gate --> Exec["Executor: rollback, scale, restart only"]
  Exec --> Verify["Verify: did metrics recover?"]
  Verify -. "still failing: reopen (max 2)" .-> Sup

  Tr & Me & Lo & Ku & Ch & Exec --> Tools["Telemetry stores, Kubernetes API, deploy history, runbook steps"]

  Record[("Incident record: append-only event log")]
  Sup --> Record
  Record -->|"new events"| Notifier["Notifier (plain code)"]
  Notifier --> Slack["Slack: incident channel, approval card"]
  Slack <--> Gate
```

This is the logical flow. Dashed arrows are capped loops. The full whiteboard, with its colour legend, is in [docs/high-level-diagram.md](docs/high-level-diagram.md).

### Every connection goes through agentgateway

Physically, every arrow above passes through **agentgateway**, the only gateway in the system, for internal and external traffic alike. No component talks to another directly.

```mermaid
flowchart LR
  AG{{"agentgateway: every call, internal and external"}}
  AM["Alertmanager"] -->|"HTTPS webhook"| AG
  AG <--> IN["Intake service"]
  AG <--> GW["Graph workers: supervisor graph, human gate, Executor"]
  AG <-->|"A2A"| AGT["Agent services: traces, metrics, logs, Kubernetes, change, critic, verify"]
  AG <-->|"MCP"| TL["Tools: telemetry stores, Kubernetes API, deploy history, runbook steps"]
  AG <-->|"LLM routes"| LLM["OpenAI embeddings, LLM provider"]
  AG <-->|"TCP"| PG[("Postgres: incident record, run_jobs")]
  AG <-->|"TCP"| RD[("Redis: checkpoints, semantic cache")]
  AG <--> NT["Notifier, approval endpoint"]
  AG <-->|"HTTPS"| SL["Slack, paging tool"]
```

Routes, rules and the two exceptions are in [docs/04-tool-gateway-and-permissions.md](docs/04-tool-gateway-and-permissions.md#one-gateway-for-all-communication).

## Technology assumptions

| Area | Choice | Note |
|---|---|---|
| Platform | Kubernetes, OpenTelemetry, Alertmanager | Given |
| Orchestration | LangGraph | Given |
| Checkpointer | Redis (`langgraph-checkpoint-redis`) | Chosen in discussion; needs Redis with JSON and Query Engine. See [docs/redis/](docs/redis/README.md) |
| Duplicate detection | Redis semantic cache with OpenAI `text-embedding-3-small` | Chosen |
| Human interface | Slack | Given |
| Gateway | agentgateway (Solo.io) plus a policy engine | Chosen as the only gateway for all internal and external traffic; policy engine (OPA or Cerbos) not decided |
| Incident record store | Postgres | Chosen |
| Run queue | Postgres job table (`run_jobs`) | Chosen; written in the same transaction as "incident opened" |
| Paging | Existing paging tool in parallel with Slack | Assumption |

See [docs/10-assumptions-and-open-questions.md](docs/10-assumptions-and-open-questions.md) for every number and tool that is still an assumption.
