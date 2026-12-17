# Agentic Incident Triage System

![Python 3.12+](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white) ![LangGraph graph](https://img.shields.io/badge/LangGraph-graph-1C3C3C?logo=langchain&logoColor=white) ![Pydantic v2](https://img.shields.io/badge/Pydantic-v2-E92063?logo=pydantic&logoColor=white) ![FastAPI Intake](https://img.shields.io/badge/FastAPI-Intake-009688?logo=fastapi&logoColor=white) ![uv workspace](https://img.shields.io/badge/uv-workspace-DE5FE9?logo=uv&logoColor=white) ![Ruff lint](https://img.shields.io/badge/Ruff-lint-D7FF64?logo=ruff&logoColor=white)
![Kubernetes minikube](https://img.shields.io/badge/Kubernetes-minikube-326CE5?logo=kubernetes&logoColor=white) ![KEDA 2.21.1](https://img.shields.io/badge/KEDA-2.21.1-2A62C6) ![PostgreSQL 17](https://img.shields.io/badge/PostgreSQL-17-4169E1?logo=postgresql&logoColor=white) ![Redis 8](https://img.shields.io/badge/Redis-8-FF4438?logo=redis&logoColor=white) ![Docker images](https://img.shields.io/badge/Docker-images-2496ED?logo=docker&logoColor=white) ![PowerShell scripts](https://img.shields.io/badge/PowerShell-scripts-5391FE)
![agentgateway v1.8.1](https://img.shields.io/badge/agentgateway-v1.8.1-6E40C9) ![A2A agents](https://img.shields.io/badge/A2A-agents-0A7D5A) ![MCP tools](https://img.shields.io/badge/MCP-tools-111111) ![OpenAI GPT-5.5, GPT-6.2 Sol, GPT-6 Luna](https://img.shields.io/badge/OpenAI-GPT--5.5%20%C2%B7%206.2%20Sol%20%C2%B7%206%20Luna-412991?logo=openai&logoColor=white)
![OpenTelemetry Collector 0.167](https://img.shields.io/badge/OpenTelemetry-Collector%200.167-425CC7?logo=opentelemetry&logoColor=white) ![Prometheus v3.17](https://img.shields.io/badge/Prometheus-v3.17-E6522C?logo=prometheus&logoColor=white) ![Jaeger v2.23](https://img.shields.io/badge/Jaeger-v2.23-66CFE3?logo=jaeger&logoColor=white) ![Grafana 13.3](https://img.shields.io/badge/Grafana-13.3-F46800?logo=grafana&logoColor=white) ![Loki 3.7](https://img.shields.io/badge/Loki-3.7-F46800?logo=grafana&logoColor=white)

A multi-agent system that triages production incidents on a Kubernetes platform that already emits OpenTelemetry (OTel) data. It groups alerts into incidents, gathers evidence with separate specialist agents, ranks likely causes, asks a human to approve any production change in Slack, runs one pre-approved fix step, and verifies recovery.

**Status:** design document, with a working codebase that implements it (see [Codebase](#codebase)). The design captures the architecture discussed from 2026-12-08 onward.
**Orchestration:** LangGraph (Python).

## Codebase

A codebase, [agentic_triage_platform](https://github.com/dilipsamanta/agentic_triage_platform), implements this design, in Python, and runs on a local Kubernetes cluster (minikube), with a smoke test of 91 checks that covers who may call what, scope and the record's rules. Decisions marked as built or tested in these documents were checked against it.

| Part | State |
|---|---|
| Intake, the incident record (Postgres), Redis, the `run_jobs` queue and the kill switch | Built |
| agentgateway edge, internal and egress, with each caller's own identity and routes | Built |
| Graph workers: supervisor, human gate and Executor, scaled by KEDA | Built. The supervisor uses the default plan (no model yet) |
| The five specialists (Kubernetes, Metrics, Traces, Logs, Change), each with its own read-only MCP server | Built, with Prometheus, Jaeger and Loki as their stores |
| The critic | Built |
| Verify, which checks recovery after an approved step | Built. Its checks decide; the model only explains |
| Grafana (metrics and logs) and the Jaeger UI (traces), for people, and each gateway's admin UI | Built, reached only by a port-forward |
| A demo app that crash-loops after a bad change | Built, as the worked example's incident |
| The runbook MCP server, the Executor's only write path (Restart), which checks the approval token itself | Built |
| Notifier, approval endpoint (Slack), the model plan | Not built yet |

The model calls are tested with placeholder credentials only: the gateways and the failure paths are tested, a real model answer is not.

## Core idea in one paragraph

Agents think, humans own writes. A supervisor routes each incident to five read-only specialist agents (traces, metrics, logs, Kubernetes, changes). A critic compares their findings and ranks causes. Any production change pauses the graph until the on-call approves it in Slack. Every interaction (agent to agent, agent to tool, every model call, and all traffic to and from outside services) goes through agentgateway, which enforces identity, role and scope outside the model. It runs as three separate deployments (edge, internal, egress) with one set of policies, so one fault cannot stop the whole system. All facts live in one append-only incident record. Every loop has a cap, and escalation to a human is the default exit.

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

Component folders, each with what the component talks to: [intake-service](docs/intake-service/README.md) · [redis](docs/redis/README.md) · [graph-workers](docs/graph-workers/README.md) (with its [supervisor](docs/graph-workers/supervisor/README.md), the specialists ([traces](docs/graph-workers/traces-agent/README.md), [metrics](docs/graph-workers/metrics-agent/README.md), [logs](docs/graph-workers/logs-agent/README.md), [kubernetes](docs/graph-workers/kubernetes-agent/README.md), [change](docs/graph-workers/change-agent/README.md)), [critic](docs/graph-workers/critic/README.md) and [verify](docs/graph-workers/verify/README.md)) · [notifier](docs/notifier/README.md) · [approval-endpoint](docs/approval-endpoint/README.md) · [executor](docs/executor/README.md)

## The system as built

[![The agentic triage system as built: alerts enter through the edge gateway to Intake and Postgres; graph workers scaled by KEDA run the supervisor, human gate, Executor and Verify; every agent and tool call passes through the internal gateway; every model call leaves through the egress gateway; the only write goes from the Executor through the runbook MCP server to the Kubernetes API](docs/images/system-panorama.svg)](docs/images/system-panorama.svg)

Every box is a workload or store from the [codebase](#codebase)'s deploy manifests, with its replica count. Arrows show who calls whom and what they carry. The yellow path is the only change triage can make to production: the Executor calls the runbook MCP server through agentgateway internal, and the server restarts one Deployment after checking the approval token itself. Dashed boxes are designed but not built yet. Click the picture for full size.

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

This is the logical flow. Dashed arrows are capped loops. The full architecture diagram is in [docs/02-architecture.md](docs/02-architecture.md#overall-diagram).

### How traffic flows through agentgateway

Every interaction passes through **agentgateway**, run as three deployments that share one set of policies. Data stores and telemetry are reached directly, protected by mutual TLS and network policy, so the gateway is never on the path that saves state or pages a human.

```mermaid
flowchart LR
  AM["Alertmanager"] -->|"HTTPS webhook"| EDGE{{"agentgateway edge"}}
  SLI["Slack button clicks"] -->|"HTTPS"| EDGE
  EDGE --> IN["Intake service"]
  EDGE --> AP["Approval endpoint"]
  GW["Graph workers: supervisor, human gate, Executor"] <-->|"A2A"| INT{{"agentgateway internal"}}
  INT <-->|"A2A"| AGT["Agent services: traces, metrics, logs, Kubernetes, change, critic, verify"]
  AGT <-->|"MCP"| INT
  INT <-->|"MCP"| TL["Tools: telemetry stores, Kubernetes API, deploy history, runbook steps"]
  IN --> EG{{"agentgateway egress"}}
  GW --> EG
  AGT --> EG
  NT["Notifier"] --> EG
  EG -->|"LLM routes"| LLM["OpenAI embeddings, LLM provider"]
  EG -->|"HTTPS"| SL["Slack API, paging tool"]
  IN & GW & AP & NT -.->|"direct, mTLS"| DB[("Postgres and Redis")]
  AM -.->|"critical alerts and gateway health, direct"| PAGE["Paging tool"]
```

Dotted arrows do not pass through agentgateway on purpose. Routes, rules and what stays off the gateway are in [docs/04-tool-gateway-and-permissions.md](docs/04-tool-gateway-and-permissions.md#one-gateway-product-three-deployments).

## Technology assumptions

| Area | Choice | Note |
|---|---|---|
| Platform | Kubernetes, OpenTelemetry, Alertmanager | Given |
| Orchestration | LangGraph | Given |
| Checkpointer | Redis (`langgraph-checkpoint-redis`) | Chosen in discussion; needs Redis with JSON and Query Engine. See [docs/redis/](docs/redis/README.md) |
| Duplicate detection | Redis semantic cache with OpenAI `text-embedding-3-small` | Chosen |
| Human interface | Slack | Given |
| Gateway | agentgateway (Solo.io) plus a policy engine | Chosen for every interaction, run as three deployments (edge, internal, egress) with one set of policies. Postgres, Redis and telemetry are reached directly. Policy engine (OPA or Cerbos) not decided |
| Incident record store | Postgres | Chosen |
| Run queue | Postgres job table (`run_jobs`) | Chosen; written in the same transaction as "incident opened" |
| Paging | Existing paging tool in parallel with Slack | Assumption |

See [docs/10-assumptions-and-open-questions.md](docs/10-assumptions-and-open-questions.md) for every number and tool that is still an assumption.
