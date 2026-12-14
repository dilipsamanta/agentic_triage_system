# Graph worker interactions

Each section covers one component the graph workers talk to: the direction, what is exchanged, and what happens when it fails. Items marked **Proposed** are design suggestions that the other docs do not settle yet.

## What each node inside a worker calls

The graph's nodes all run in the worker process. This is what each one reaches outside the pod.

| Node | Postgres | Redis | LLM | agentgateway |
|---|---|---|---|---|
| Supervisor | Reads the snapshot, **only writer** of events | Checkpoint (by LangGraph) | Routing | None |
| Traces, Metrics, Logs, Kubernetes, Change agents | Read snapshot only | Checkpoint | Choosing queries, summarising | Read-only tools, scoped to the incident |
| Critic | Read snapshot only | Checkpoint | Ranking causes | None (no tools) |
| Human gate | None directly (the supervisor writes "approval requested") | Checkpoint, then `interrupt()` | None | None |
| Executor | None directly | Checkpoint | None (plain code) | One approved write, with the approval token |
| Verify | Read snapshot only | Checkpoint | Judging recovery | Read-only metric checks |

LangGraph writes a checkpoint after every node, whichever node it is.

## One incident, from a worker's point of view

```mermaid
sequenceDiagram
  participant PG as Postgres
  participant W as Graph worker
  participant R as Redis
  participant L as LLM provider
  participant AG as agentgateway

  W->>PG: claim start-run job (SKIP LOCKED), set lease
  W->>R: load checkpoint for thread_id (none on first run)
  W->>PG: read incident snapshot
  loop each node
    W->>L: prompt (supervisor, specialist, critic or verify)
    W->>AG: tool call (specialists, verify)
    W->>PG: supervisor appends validated events
    W->>R: save checkpoint
    W->>PG: extend job lease
  end
  W->>PG: human gate: "approval requested" event
  W->>R: save checkpoint, interrupt()
  W->>PG: mark job done (graph paused, no worker held)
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
| Reads | A snapshot of the incident: the alert pointer, findings so far, hypotheses, human input. Every agent reads this, never the raw history. |
| Writes | Only the supervisor node appends events: validated findings, hypotheses, "approval requested", allow and deny audit entries, "incident closed". |
| Why one writer | One place to validate agent output and enforce caps. Agents cannot rewrite history ([doc 09](../09-decisions-and-tradeoffs.md), decision 2). |

Workers hold the database credentials, but only the supervisor node's plain code uses the write path. No agent has a tool that writes to the record.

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
| Direction | Outbound HTTPS from the worker to the model API. |
| Who calls | Supervisor (routing), the five specialists, the critic, and Verify. Intake, the Executor and the Notifier use no LLM. |
| What is sent | The node's prompt, a snapshot summary and tool results. Never credentials. Tool output is marked as untrusted data, not instructions ([doc 04](../04-tool-gateway-and-permissions.md#defence-in-depth)). |
| Credentials | Model API key in a Kubernetes Secret. The model never sees it. |
| Provider and models | Not chosen yet ([doc 10](../10-assumptions-and-open-questions.md)). agentgateway can also route LLM traffic, which would put model calls under the same audit, but that is not decided. |

**When it goes wrong**

- **Provider outage or rate limit:** fall back to a second model, then to plain runbook lookup ([doc 05](../05-failure-handling-and-loops.md)).
- **Malformed output:** one repair attempt, then the step is marked failed.
- **Budget reached** (tokens, dollars, steps or minutes): stop and hand to the on-call.

## 5. Tool gateway (agentgateway)

| | |
|---|---|
| Direction | Outbound MCP calls from the worker to agentgateway. Workers cannot reach any tool backend directly. |
| Read calls | The five specialists and Verify: trace, metric and log queries, Kubernetes get, list and events, deploy history. Scoped to the incident's namespace, service and time window. |
| Write calls | Only the Executor: one pre-approved runbook step (rollback, scale or restart), carrying the approval token for that exact action. |
| What the gateway checks | Identity, role, scope, approval token and audit on every call ([doc 04](../04-tool-gateway-and-permissions.md)). |

### How the calling agent is identified (Proposed)

All agents share one worker pod, so the pod's identity cannot say which agent is calling. Proposed:

1. The worker pod proves it is a graph worker with its workload identity (its Kubernetes ServiceAccount, or mTLS through the service mesh).
2. The worker's plain-code tool wrapper, not the model, adds a short-lived signed token to every call. The token names the agent role and the incident ID.
3. agentgateway checks both, then applies that agent's allowlist and scope.
4. The per-agent ServiceAccounts in [doc 04](../04-tool-gateway-and-permissions.md#defence-in-depth) are the credentials the **gateway** uses toward Kubernetes for each agent role. The worker pod never holds them.

The model never sees or chooses the token, so a manipulated prompt cannot make the Logs agent call as the Executor.

**When it goes wrong**

- **Gateway or policy engine unreachable:** fail closed. The call is denied, recorded, and the specialist reports what it could not check.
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
| ServiceAccount | The worker's workload identity toward agentgateway, Postgres and Redis. It has no Kubernetes RBAC for tool actions: those go through the gateway. |
| Secrets | Postgres and Redis credentials, the LLM API key, and the key that signs per-call agent tokens. |
| Network policy | Egress only to agentgateway, Postgres, Redis, the LLM provider and the OTel Collector. No ingress needed: workers pull work, nothing calls them. |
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
