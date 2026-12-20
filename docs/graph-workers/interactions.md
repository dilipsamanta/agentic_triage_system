# Graph worker interactions

Each section covers one component the graph workers talk to: the direction, what is exchanged, and what happens when it fails. Items marked **Proposed** are design suggestions that the other docs do not settle yet.

**Every agent, tool and model call a worker makes passes through agentgateway:** A2A to the agents and MCP to tools through the internal deployment, LLM calls through the egress deployment. Postgres, Redis and the OTel Collector are reached directly over mutual TLS, so a gateway fault never loses a job, a checkpoint or an event ([doc 04](../04-tool-gateway-and-permissions.md#one-gateway-product-three-deployments)).

## What runs where

The graph worker runs the supervisor graph. The LLM agents run as separate A2A services, and the supervisor calls them through agentgateway.

| Part | Runs in | Postgres (direct) | Redis (direct) | LLM | Calls through agentgateway |
|---|---|---|---|---|---|
| Supervisor node | Graph worker | Reads the snapshot, **only writer** of events | Checkpoint (by LangGraph) | Routing | A2A to agents (internal), LLM (egress) |
| Human gate node | Graph worker | None directly (the supervisor writes "approval requested") | Checkpoint, then `interrupt()` | None | None |
| Executor node | Graph worker | None directly | Checkpoint | None (plain code) | MCP (internal): one approved write, with the approval token |
| Traces, Metrics, Logs, Kubernetes, Change agents | Own agent services | None (get the snapshot in the A2A task) | None | Choosing queries, summarising | LLM (egress), MCP read-only tools scoped to the incident (internal) |
| Critic | Own agent service | None (gets findings in the A2A task) | None | Ranking causes | LLM only, egress (no tools) |
| Verify | Own agent service | None (gets the snapshot in the A2A task) | None | Judging recovery | LLM (egress), MCP read-only metric and pod checks (internal) |

LangGraph writes a checkpoint after every node in the worker. An A2A call to an agent is one step: its answer is checkpointed when it comes back. Agent services hold no state between calls.

## One incident, from a worker's point of view

```mermaid
sequenceDiagram
  participant W as Graph worker
  participant PG as Postgres
  participant R as Redis
  participant AI as agentgateway internal
  participant A as Agent service
  participant T as Tools (MCP)
  participant AE as agentgateway egress
  participant L as LLM provider

  W->>PG: claim start-run job (SKIP LOCKED, set lease)
  W->>R: load checkpoint (none on first run)
  W->>PG: read incident snapshot
  loop each round
    W->>AE: supervisor routing prompt (LLM route)
    AE->>L: prompt
    W->>AI: A2A task + snapshot to each chosen agent (parallel)
    AI->>A: task (only the supervisor may call agents)
    A->>AI: MCP tool calls
    AI->>T: scoped, audited tool call
    A->>AE: LLM prompts
    AE->>L: prompt
    A-->>W: typed finding (back through agentgateway internal)
    W->>PG: append validated events, extend lease
    W->>R: save checkpoint
  end
  W->>PG: "approval requested" event
  W->>R: checkpoint, interrupt()
  W->>PG: mark job done (graph paused, no worker held)
```

The resume after approval starts again at the top, from a `resume` job (section 6).

## 1. Postgres job table

| | |
|---|---|
| Direction | Workers read and write `run_jobs`. |
| Wake-up | Each worker `LISTEN`s on the `run_jobs` channel; Intake and the approval side notify on every new job. A 5 s poll covers a missed notification. |
| Claim | `SELECT ... FOR UPDATE SKIP LOCKED` on the oldest available `queued` job. One worker per job. |
| Lease | Set `locked_until` 60 s ahead. A heartbeat thread extends it every 20 s while the graph runs, and stops the run if the lease was lost to another worker. |
| Finish | Mark `done` when the run ends or pauses (at the human gate, or waiting for its verify job). If it fails, retry with backoff, up to 3 attempts, then mark it `dead` with `last_error`. |

The table design, retries and dead jobs are in [intake-service/interactions.md](../intake-service/interactions.md#5-graph-workers-through-the-postgres-job-table).

**When it goes wrong**

- **Worker dies:** the lease expires and another worker claims the job, then resumes from the Redis checkpoint.
- **Postgres down:** workers cannot claim jobs or record findings. A running graph stops at its next write, and its job is retried when Postgres is back.
- **Graceful shutdown:** on `SIGTERM`, a worker stops claiming new jobs, stops the run at its next checkpoint and releases its job (`status = queued`), so another worker continues at once instead of waiting for the lease.

## 2. Postgres incident record

| | |
|---|---|
| Reads | A snapshot of the incident: the alert pointer, findings so far, hypotheses, human input. The worker reads it and passes it to each agent inside the A2A task, so agents need no database access and never see the raw history. |
| Writes | Only the supervisor node appends events: validated findings, hypotheses, "approval requested", allow and deny audit entries, "incident closed". |
| Why one writer | One place to validate agent output and enforce caps. Agents cannot rewrite history ([doc 09](../09-decisions-and-tradeoffs.md), decision 2). |

Workers connect to Postgres directly over mutual TLS, with their own database user. Only the supervisor node's plain code uses the write path. Agent services have no route to Postgres at all.

**When it goes wrong**

- A failed write stops the step. The checkpoint is not advanced past an event that was not recorded, so a retry writes it again. Each event has an idempotency key, so a retry never records it twice.

## 3. Redis (checkpoints and close cleanup)

| | |
|---|---|
| Checkpoints | LangGraph's `RedisSaver` saves state after every node and loads the latest checkpoint for the `thread_id` (the incident ID) on start, takeover or resume. |
| Close cleanup | **Proposed:** the worker that runs the closing step deletes the incident's semantic cache entries. |

Details, failure handling and the data layout are in [redis/interactions.md](../redis/interactions.md#2-graph-workers-checkpoints).

**When it goes wrong**

- **Redis down:** workers cannot load or save state, so jobs wait in Postgres. If it stays down, the on-call is paged.

## 4. LLM provider

| | |
|---|---|
| Direction | Outbound, through the agentgateway egress deployment's OpenAI-compatible LLM route, from the graph worker (supervisor) and from each agent service. |
| Who calls | Each caller sends its own token for the egress gateway, which allows each of them one chat route: the small one for the graph workers, the mid one for the specialists, and the one for the strongest model for the critic and Verify. Supervisor (routing) in the worker. The five specialists, the critic and Verify in their own services. The Executor and the Notifier use no LLM. |
| What is sent | The prompt, a snapshot summary and tool results. Never credentials. Tool output is marked as untrusted data, not instructions ([doc 04](../04-tool-gateway-and-permissions.md#defence-in-depth)). |
| Credentials | The model API key is in a Kubernetes Secret that only the egress gateway's pods mount, so neither workers nor agents see it ([doc 04](../04-tool-gateway-and-permissions.md#what-agentgateway-egress-allows-and-where-its-credentials-live)). |
| Audit and limits | The egress gateway logs every model call per agent, so token use and cost per agent and per incident come from one place. |
| Provider and models | **Decided:** OpenAI, through the egress gateway, which sets the model on each route so callers cannot pick another. Three chat models: a small one (`gpt-6-luna`) for the supervisor's plan, a mid-tier one (`gpt-6.2-sol`) for the five specialists, called through the Responses API ([decision 29](../09-decisions-and-tradeoffs.md)), and one for the critic and Verify (`gpt-5.5` today, still to choose) ([decision 25](../09-decisions-and-tradeoffs.md)). The critic's model is still open ([doc 10](../10-assumptions-and-open-questions.md#open-questions), question 9). |

**When it goes wrong**

- **Provider outage or rate limit:** fall back to a second model, then to plain runbook lookup ([doc 05](../05-failure-handling-and-loops.md)).
- **Malformed output:** one repair attempt, then the step is marked failed.
- **Budget reached** (tokens, dollars, steps or minutes): stop and hand to the on-call.

## 5. agentgateway: agents and tools

This section covers the agentgateway internal deployment, which carries the two kinds of call that are specific to the agents: agent to agent (A2A) and agent to tool (MCP). Model calls go through the egress deployment (section 4). Postgres and Redis do not use the gateway (sections 1 to 3).

| | |
|---|---|
| Agent to agent (A2A) | The supervisor in the worker sends each chosen agent a task and the snapshot. The internal gateway allows A2A calls only from the graph workers to an agent, never from one agent to another. That enforces the supervisor pattern in the network, not only in code. |
| Read tool calls (MCP) | The five specialists and Verify: trace, metric and log queries, Kubernetes get, list and events, deploy history. Scoped to the incident's namespace, service and time window. |
| Write tool calls (MCP) | Only the Executor, in the worker: one pre-approved runbook step (rollback, scale or restart), carrying the approval token for that exact action ([executor/](../executor/README.md)). |
| What the gateway checks | Identity, role, scope, approval token and audit on every call ([doc 04](../04-tool-gateway-and-permissions.md)). |

### How the calling agent is identified

Each agent runs as its own service with its own Kubernetes ServiceAccount, so agentgateway knows from the workload identity exactly which agent is calling. It applies that agent's tool allowlist and scope. The graph workers have their own identity, which is the only one allowed to make A2A calls and the Executor's write calls. No agent can call as another, and no model sees or chooses an identity.

**Decided: a Kubernetes ServiceAccount token on every call.** The kubelet mounts into each caller a token made only for the internal gateway, and the caller sends it as `Authorization: Bearer`. The gateway checks it and reads the caller's name from it ([doc 04](../04-tool-gateway-and-permissions.md#how-agentgateway-internal-knows-who-is-calling)). For the graph workers:

| | |
|---|---|
| ServiceAccount | `graph-worker`, in the workers' namespace. It has no Kubernetes rights and no API token is mounted |
| Token | Audience `agentgateway-internal`, valid 1 hour, renewed by the kubelet before it runs out |
| Name the gateway sees | `system:serviceaccount:<namespace>:graph-worker`, the only name allowed on the A2A routes |
| Network | The worker may reach the internal gateway, Postgres, Redis and DNS. The gateway accepts connections only from pods labelled as its clients |

The per-agent ServiceAccounts with Kubernetes RBAC in [doc 04](../04-tool-gateway-and-permissions.md#defence-in-depth) are the credentials agentgateway uses toward the Kubernetes API for each agent role.

**When it goes wrong**

- **agentgateway internal down:** agent and tool calls stop, so the round fails and the run escalates or waits. Jobs, checkpoints and the record are untouched, because they do not use the gateway. The platform's own alert pages a human directly, not through agentgateway ([doc 05](../05-failure-handling-and-loops.md)).
- **agentgateway egress down:** model calls fail, handled like a provider outage (section 4).
- **An agent service down or slow:** the A2A call fails or times out. The specialist is skipped and noted, and the others still report.
- **Policy engine unreachable:** fail closed. The call is denied, recorded, and the specialist reports what it could not check.
- **Denied call:** the denial is logged to the record and counted. A specialist that is blocked is skipped and noted. The others still report.
- **Kill switch on:** the Executor refuses every write: it reads the switch from Postgres right before each one ([executor/interactions.md](../executor/interactions.md#5-kill-switch)). Specialists keep investigating read-only ([doc 05](../05-failure-handling-and-loops.md#kill-switch)).

## 6. Approvals and human input (indirect)

Workers do not receive Slack requests. A paused graph holds no worker, so the on-call's answer has to come back as work for any worker to pick up.

**Proposed** path:

1. The on-call clicks Approve or Reject, adds a hint, or pauses the run in Slack.
2. Slack calls the approval endpoint through the agentgateway edge deployment. The endpoint verifies the Slack signature, the on-call group and the action expiry ([doc 06](../06-slack-and-human-in-the-loop.md#approval-back-in), [approval-endpoint/](../approval-endpoint/interactions.md)).
3. In one Postgres transaction, the endpoint writes the human event ("approved", "rejected", "hint" or "paused") and, for approve, reject or hint, a `resume` job in `run_jobs`.
4. A worker claims the `resume` job, loads the checkpoint and calls `Command(resume=...)` with the human event.
5. On approve, the Executor runs the step with the approval token. On reject, the graph records it and hands to the on-call.

This needs `run_jobs` to allow more than one job per incident (one start, then a resume per decision), so the unique key becomes incident ID plus job kind and sequence, not incident ID alone.

**When it goes wrong**

- **Approval arrives after expiry:** the endpoint rejects it and no job is written ([doc 05](../05-failure-handling-and-loops.md)).
- **Two clicks:** the second finds the action already decided and writes nothing.

## 7. Notifier (indirect)

Workers never call Slack or the paging tool. The supervisor writes an event, and the Notifier reacts to it ([doc 06](../06-slack-and-human-in-the-loop.md)).

| Event the worker writes | What the Notifier does |
|---|---|
| Finding, hypothesis, step | Thread reply in the incident's Slack channel |
| "Approval requested" | Approval card with Approve and Reject buttons |
| "Escalated" (cap reached, budget spent, failure, rejection) | Slack update. Whether it also pages is open. |
| "Incident closed" | Final summary, channel archived |

The docs say every cap and failure ends in a page but do not name who pages. That stays open: for now the Notifier only posts to Slack ([notifier/interactions.md](../notifier/interactions.md#5-paging-open-question)).

## 8. Kubernetes

| Piece | Use |
|---|---|
| Deployment | Several replicas. Any replica can run any incident. Scale on the count of `queued` jobs. |
| Agent services | One Deployment per agent (five specialists, critic, Verify), each with its own ServiceAccount. Stateless, scaled on their own. Ingress only from the agentgateway internal deployment. |
| ServiceAccount | The worker's workload identity toward agentgateway, and the mTLS identity Postgres and Redis admit. It is the only identity allowed to call agents over A2A and to make the Executor's write call. It has no Kubernetes RBAC for tool actions. |
| Secrets | Postgres and Redis credentials for the worker's own users. The LLM key lives in the egress gateway. |
| Network policy | Egress only to the agentgateway internal and egress deployments, Postgres, Redis and the OTel Collector. Agents, tools and the LLM provider are reached only through the gateway. No ingress needed: workers pull work, nothing calls them. |
| Shutdown | A termination grace period long enough to save a checkpoint and release the job (section 1). |

## 9. OTel Collector

Workers send their own telemetry over OTLP, directly to the Collector, so it keeps flowing when a gateway deployment is broken.

**Proposed** signals:

- Jobs claimed, finished, failed and taken over after a lease expired.
- Graph run time per incident, and time paused at the human gate.
- LLM calls, tokens and cost per incident and per agent, against the budget. Built so far: each specialist logs its tokens per call and per investigation, including the tokens read from and written to OpenAI's prompt cache ([decision 32](../09-decisions-and-tradeoffs.md)).
- Tool calls per agent, and how many were denied.
- Caps reached, by type (evidence rounds, verify retries, budget, no progress).
- A trace span per graph node, linked by incident ID, so one incident's run can be followed end to end.

If every worker is down, jobs pile up as `queued`. The "job queued too long" alert from Intake's monitoring catches this, and it must page through the existing paging path.
