# Graph worker interactions

Each section covers one component the graph workers talk to: the direction, what is exchanged, and what happens when it fails. Items marked **Proposed** are design suggestions that the other docs do not settle yet.

**Every connection a worker makes passes through agentgateway**, the only gateway in the system: A2A to the agents, MCP to tools, LLM calls, and TCP to Postgres and Redis ([doc 04](../04-tool-gateway-and-permissions.md#one-gateway-for-all-communication)). A worker pod can reach nothing else.

## What runs where

The graph worker runs the supervisor graph. The LLM agents run as separate A2A services, and the supervisor calls them through agentgateway.

| Part | Runs in | Postgres | Redis | LLM | Calls through agentgateway |
|---|---|---|---|---|---|
| Supervisor node | Graph worker | Reads the snapshot, **only writer** of events | Checkpoint (by LangGraph) | Routing | A2A to agents, LLM, TCP to Postgres and Redis |
| Human gate node | Graph worker | None directly (the supervisor writes "approval requested") | Checkpoint, then `interrupt()` | None | None |
| Executor node | Graph worker | None directly | Checkpoint | None (plain code) | MCP: one approved write, with the approval token |
| Traces, Metrics, Logs, Kubernetes, Change agents | Own agent services | None (get the snapshot in the A2A task) | None | Choosing queries, summarising | LLM, MCP read-only tools scoped to the incident |
| Critic | Own agent service | None (gets findings in the A2A task) | None | Ranking causes | LLM only (no tools) |
| Verify | Own agent service | None (gets the snapshot in the A2A task) | None | Judging recovery | LLM, MCP read-only metric checks |

LangGraph writes a checkpoint after every node in the worker. An A2A call to an agent is one step: its answer is checkpointed when it comes back. Agent services hold no state between calls.

## One incident, from a worker's point of view

```mermaid
sequenceDiagram
  participant W as Graph worker
  participant AG as agentgateway
  participant PG as Postgres
  participant R as Redis
  participant A as Agent service
  participant L as LLM provider
  participant T as Tools (MCP)

  W->>AG: claim start-run job (TCP)
  AG->>PG: SKIP LOCKED, set lease
  W->>AG: load checkpoint (TCP)
  AG->>R: thread_id (none on first run)
  W->>AG: read incident snapshot (TCP)
  AG->>PG: snapshot
  loop each round
    W->>AG: supervisor routing prompt (LLM route)
    AG->>L: prompt
    W->>AG: A2A task + snapshot to each chosen agent (parallel)
    AG->>A: task (only the supervisor may call agents)
    A->>AG: LLM prompts and MCP tool calls
    AG->>L: prompt
    AG->>T: scoped, audited tool call
    A-->>W: typed finding (back through agentgateway)
    W->>AG: append validated events, save checkpoint, extend lease
    AG->>PG: events, lease
    AG->>R: checkpoint
  end
  W->>AG: "approval requested" event, checkpoint, interrupt()
  W->>AG: mark job done (graph paused, no worker held)
```

The resume after approval starts again at the top, from a `resume` job (section 6).

## 1. Postgres job table

| | |
|---|---|
| Direction | Workers read and write `run_jobs`. |
| Claim | `SELECT ... FOR UPDATE SKIP LOCKED` on the oldest available `queued` job. One worker per job. |
| Lease | Set `locked_until` about 2 minutes ahead and extend it while the graph runs. |
| Finish | Mark `done` when the run ends or pauses at the human gate. Mark `failed` with `last_error` if it fails. |

The table design, retries and dead jobs are in [intake-service/interactions.md](../intake-service/interactions.md#5-graph-workers-through-the-postgres-job-table).

**When it goes wrong**

- **Worker dies:** the lease expires and another worker claims the job, then resumes from the Redis checkpoint.
- **Postgres down:** workers cannot claim jobs or record findings. A running graph stops at its next write, and its job is retried when Postgres is back.
- **Graceful shutdown (Proposed):** on `SIGTERM`, a worker stops claiming new jobs, saves its checkpoint and releases its job (`status = queued`), so another worker continues at once instead of waiting for the lease.

## 2. Postgres incident record

| | |
|---|---|
| Reads | A snapshot of the incident: the alert pointer, findings so far, hypotheses, human input. The worker reads it and passes it to each agent inside the A2A task, so agents need no database access and never see the raw history. |
| Writes | Only the supervisor node appends events: validated findings, hypotheses, "approval requested", allow and deny audit entries, "incident closed". |
| Why one writer | One place to validate agent output and enforce caps. Agents cannot rewrite history ([doc 09](../09-decisions-and-tradeoffs.md), decision 2). |

Workers hold the database credentials and reach Postgres through agentgateway's TCP route. Only the supervisor node's plain code uses the write path. Agent services have no route to Postgres at all.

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
| Direction | Outbound, through agentgateway's OpenAI-compatible LLM route, from the graph worker (supervisor) and from each agent service. |
| Who calls | Supervisor (routing) in the worker. The five specialists, the critic and Verify in their own services. The Executor and the Notifier use no LLM. |
| What is sent | The prompt, a snapshot summary and tool results. Never credentials. Tool output is marked as untrusted data, not instructions ([doc 04](../04-tool-gateway-and-permissions.md#defence-in-depth)). |
| Credentials | The model API key is held by agentgateway, so neither workers nor agents see it. |
| Audit and limits | agentgateway logs every model call per agent, so token use and cost per agent and per incident come from one place. |
| Provider and models | Not chosen yet ([doc 10](../10-assumptions-and-open-questions.md)). |

**When it goes wrong**

- **Provider outage or rate limit:** fall back to a second model, then to plain runbook lookup ([doc 05](../05-failure-handling-and-loops.md)).
- **Malformed output:** one repair attempt, then the step is marked failed.
- **Budget reached** (tokens, dollars, steps or minutes): stop and hand to the on-call.

## 5. agentgateway: agents and tools

agentgateway carries every connection the workers make (sections 1 to 4 too). This section covers the two kinds that are specific to the agents: agent to agent (A2A) and agent to tool (MCP).

| | |
|---|---|
| Agent to agent (A2A) | The supervisor in the worker sends each chosen agent a task and the snapshot. agentgateway allows A2A calls only from the graph workers to an agent, never from one agent to another. That enforces the supervisor pattern in the network, not only in code. |
| Read tool calls (MCP) | The five specialists and Verify: trace, metric and log queries, Kubernetes get, list and events, deploy history. Scoped to the incident's namespace, service and time window. |
| Write tool calls (MCP) | Only the Executor, in the worker: one pre-approved runbook step (rollback, scale or restart), carrying the approval token for that exact action. |
| What the gateway checks | Identity, role, scope, approval token and audit on every call ([doc 04](../04-tool-gateway-and-permissions.md)). |

### How the calling agent is identified

Each agent runs as its own service with its own Kubernetes ServiceAccount, so agentgateway knows from the workload identity exactly which agent is calling. It applies that agent's tool allowlist and scope. The graph workers have their own identity, which is the only one allowed to make A2A calls and the Executor's write calls. No agent can call as another, and no model sees or chooses an identity.

The per-agent ServiceAccounts with Kubernetes RBAC in [doc 04](../04-tool-gateway-and-permissions.md#defence-in-depth) are the credentials agentgateway uses toward the Kubernetes API for each agent role.

**When it goes wrong**

- **agentgateway down:** every call stops, because it is the only path. Jobs wait in Postgres. The platform's own alert pages a human directly, not through agentgateway ([doc 05](../05-failure-handling-and-loops.md)).
- **An agent service down or slow:** the A2A call fails or times out. The specialist is skipped and noted, and the others still report.
- **Policy engine unreachable:** fail closed. The call is denied, recorded, and the specialist reports what it could not check.
- **Denied call:** the denial is logged to the record and counted. A specialist that is blocked is skipped and noted. The others still report.
- **Kill switch on:** the gateway and the Executor refuse writes. Specialists keep investigating read-only ([doc 05](../05-failure-handling-and-loops.md#kill-switch)).

## 6. Approvals and human input (indirect)

Workers do not receive Slack requests. A paused graph holds no worker, so the on-call's answer has to come back as work for any worker to pick up.

**Proposed** path:

1. The on-call clicks Approve or Reject, adds a hint, or pauses the run in Slack.
2. Slack calls the approval endpoint, which verifies the Slack signature, the on-call group and the action expiry ([doc 06](../06-slack-and-human-in-the-loop.md#approval-back-in)).
3. In one Postgres transaction, the endpoint writes the human event ("approved", "rejected", "hint" or "paused") and, for approve, reject or hint, a `resume` job in `run_jobs`.
4. A worker claims the `resume` job, loads the checkpoint and calls `Command(resume=...)` with the human event.
5. On approve, the Executor runs the step with the approval token. On reject, the graph records it and hands to the on-call.

This needs `run_jobs` to allow more than one job per incident (one start, then a resume per decision), so the unique key becomes incident ID plus job kind and sequence, not incident ID alone.

**When it goes wrong**

- **Approval arrives after expiry:** the endpoint rejects it and no job is written ([doc 05](../05-failure-handling-and-loops.md)).
- **Two clicks:** the second finds the action already decided and writes nothing.

## 7. Notifier and paging (indirect)

Workers never call Slack or the paging tool. The supervisor writes an event, and the Notifier reacts to it ([doc 06](../06-slack-and-human-in-the-loop.md)).

| Event the worker writes | What the Notifier does |
|---|---|
| Finding, hypothesis, step | Thread reply in the incident's Slack channel |
| "Approval requested" | Approval card with Approve and Reject buttons |
| "Escalated" (cap reached, budget spent, failure, rejection) | Slack update, and **Proposed:** a page through the paging tool |
| "Incident closed" | Final summary, channel archived |

The docs say every cap and failure ends in a page but do not name who pages. **Proposed:** the Notifier, because it already turns every event into an outside message.

## 8. Kubernetes

| Piece | Use |
|---|---|
| Deployment | Several replicas. Any replica can run any incident. Scale on the count of `queued` jobs. |
| Agent services | One Deployment per agent (five specialists, critic, Verify), each with its own ServiceAccount. Stateless, scaled on their own. Ingress only from agentgateway. |
| ServiceAccount | The worker's workload identity toward agentgateway. It is the only identity allowed to call agents over A2A and to make the Executor's write call. It has no Kubernetes RBAC for tool actions. |
| Secrets | Postgres and Redis credentials. The LLM key lives in agentgateway. |
| Network policy | Egress only to agentgateway. Postgres, Redis, the agents, the LLM provider, the tools and the OTel Collector are all reached through it. No ingress needed: workers pull work, nothing calls them. |
| Shutdown | A termination grace period long enough to save a checkpoint and release the job (section 1). |

## 9. OTel Collector

Workers send their own telemetry over OTLP.

**Proposed** signals:

- Jobs claimed, finished, failed and taken over after a lease expired.
- Graph run time per incident, and time paused at the human gate.
- LLM calls, tokens and cost per incident and per agent, against the budget.
- Tool calls per agent, and how many were denied.
- Caps reached, by type (evidence rounds, verify retries, budget, no progress).
- A trace span per graph node, linked by incident ID, so one incident's run can be followed end to end.

If every worker is down, jobs pile up as `queued`. The "job queued too long" alert from Intake's monitoring catches this, and it must page through the existing paging path.
