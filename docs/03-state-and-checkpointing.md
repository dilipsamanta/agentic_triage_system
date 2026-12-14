# 3. State and checkpointing

Two different things hold state. They are easy to confuse.

| | Incident record | Checkpoint |
|---|---|---|
| What it is | Permanent, append-only history of the incident | The graph's internal save file |
| Purpose | Audit, notifications, postmortem, agent snapshots | Resume after a crash or an approval pause |
| Written by | The supervisor (everything the graph does, after validating agent output), plus Intake (incident opened, alert attached) and the approval endpoint (human decisions), each only its own event types | LangGraph, after every step |
| Stored in | Postgres | Redis, keyed by incident ID |
| Lifetime | Kept | Expires with a TTL after the incident closes |
| Read by | Agents (snapshot), Notifier, humans | LangGraph only |

## Incident record

An append-only event log per incident. Nothing is edited or deleted.

Typical events:

- incident opened (alert, grouping key, score of any semantic match)
- alert attached (a repeat)
- plan (which specialists, which window)
- tool call (agent, tool, arguments hash, allowed or denied by the gateway)
- finding (agent, claim, confidence, evidence IDs, what it could not check)
- hypothesis ranking (critic)
- approval requested (exact action, evidence, blast radius, rollback, expiry)
- approval decision (who, when, approve or reject)
- action executed (step, result)
- verification result
- human input (question, hint, pause, take over)
- budget used, cap reached, escalation
- incident closed (outcome, note)

Illustrative event shape:

```json
{
  "incident_id": "01J...",
  "seq": 42,
  "ts": "2026-12-14T09:12:48Z",
  "type": "finding",
  "actor": "kubernetes_agent",
  "data": {
    "claim": "Container OOMKilled 6 times in 15 minutes",
    "confidence": "high",
    "evidence": [{"kind": "k8s_event", "ref": "<query or object id>"}],
    "could_not_check": []
  }
}
```

### Rules

- Only the supervisor commits events. Specialists return typed results; the supervisor validates and appends.
- Every claim stores the query and the trace, span or log IDs behind it. Raw telemetry is never copied in.
- Agents never see the full history. They get a built snapshot: a short summary plus pinned facts (alert pointer, affected service, time window, confirmed findings).
- The Notifier subscribes to new events and turns them into Slack messages.

## Graph state and reducers

Parallel specialists must not overwrite each other. Give each specialist its own key in a `findings` channel and merge with a reducer. Counters (`rounds_used`, retries, budget) live in graph state so a restart cannot reset a cap.

Keep graph state small. Every step stores the full state in the checkpoint, so state should hold summaries and IDs, not telemetry.

## Redis checkpointer

- Package: `langgraph-checkpoint-redis` (`RedisSaver`, and an async variant).
- Call `setup()` once to create the indexes.
- Requires Redis with JSON and the Query Engine: Redis 8 or later includes both, older versions need Redis Stack.
- `thread_id` is the incident ID.
- Set a TTL on checkpoints (with refresh on read) so closed incidents expire. The incident record is the permanent copy.
- Redis is not durable by default. Turn on AOF persistence and run a replica, or a Redis restart loses in-flight incidents.
- Everything that talks to Redis, and what happens when it fails: [redis/](redis/README.md).

### Three flows

**Normal run.** A node runs (specialist, critic or tool call). The reducer merges its result into graph state. LangGraph saves a checkpoint in Redis under the incident ID.

**Pod crash.** A worker pod dies mid-triage. A new pod starts the graph with the same incident ID. The latest checkpoint is loaded and the run continues from there. Parallel branches that already finished are not re-run.

**Approval pause.** The graph reaches the human gate and calls `interrupt()`. The graph stops and no worker is held. State stays in Redis. When the on-call approves in Slack, the graph is resumed with `Command(resume=...)` and continues, even hours later and on a different worker.

## Sizing and hygiene

- Store IDs and summaries, not payloads.
- Expire checkpoints after close. Keep the record.
- Separate key prefixes for checkpoints and the semantic cache, so each can have its own TTL. The eviction policy applies to the whole Redis server, so it cannot differ by prefix or database: use `noeviction` ([redis/interactions.md](redis/interactions.md#how-the-data-is-laid-out)).
- Monitor checkpoint size per incident. A growing state is a design smell.
