# Redis interactions

Each section covers one component that talks to Redis: what it reads and writes, and what happens when Redis fails. Clients connect directly over mutual TLS, not through agentgateway ([doc 04](../04-tool-gateway-and-permissions.md#one-gateway-product-three-deployments)). Items marked **Proposed** are design suggestions that the other docs do not settle yet.

## How the data is laid out

| Data | Written by | Key prefix (**Proposed**) | Lifetime |
|---|---|---|---|
| Graph checkpoints | Graph workers, through `langgraph-checkpoint-redis` | The checkpointer's own prefixes | Kept while the incident is open, expire after close |
| Semantic cache entries and their vector index | Intake, through RedisVL | `alertcache:` | TTL, assumed 30 minutes, removed at close |

**Proposed:** keep both in one Redis server, separated by key prefix, not by database number. Two reasons:

- Redis search indexes have often been limited to database 0, depending on the version. Prefixes avoid the question.
- The eviction policy (`maxmemory-policy`) applies to the whole server, not to a database or prefix. Separate databases would not give the two kinds of data different eviction rules. That needs separate servers.

**Proposed:** set `maxmemory-policy noeviction`. Redis must never silently drop a checkpoint to make room. Both kinds of data expire on their own, so memory stays small. A full Redis then fails writes loudly instead of losing state, and the memory alert in section 6 fires first.

## 1. Intake service (semantic cache)

| | |
|---|---|
| Direction | Intake calls Redis. Read and write. |
| Reads | Vector search (KNN) on the cache index, filtered by tags to the same service and namespace and to open incidents. |
| Writes | For a new incident: the alert's 1536-number vector from OpenAI `text-embedding-3-small`, with the incident ID, service, namespace and a TTL. |
| Setup | Creates the vector index once, at deploy time. |
| Access | **Proposed:** its own Redis ACL user, allowed only `alertcache:*` keys and the search commands. |

**When it goes wrong**

- **Redis down or slow:** Intake skips the semantic match and relies on the exact key and the Postgres unique key ([intake-service](../intake-service/interactions.md#3-redis-semantic-cache)). Repeats worded differently may open a second incident.
- **Cache entry expired while the incident is still open:** a later repeat alert no longer matches on meaning and falls back to the exact key. **Proposed:** refresh the entry's TTL each time an alert attaches.

## 2. Graph workers (checkpoints)

Everything else the workers talk to is in [graph-workers/](../graph-workers/README.md).

| | |
|---|---|
| Direction | Graph workers call Redis through LangGraph's `RedisSaver`. Read and write. |
| Writes | A checkpoint after every graph step, keyed by `thread_id`, which is the incident ID. |
| Reads | The latest checkpoint for an incident when a worker starts a run, takes over a job after another worker died, or resumes after approval. |
| Setup | `setup()` once, to create the checkpointer's indexes. |
| Access | **Proposed:** its own Redis ACL user, allowed only the checkpointer's keys. |

A checkpoint stores the whole graph state, so the state holds IDs and summaries, never telemetry ([doc 03](../03-state-and-checkpointing.md#sizing-and-hygiene)).

**When it goes wrong**

- **Redis down:** workers cannot load or save state, so start-run jobs wait as `queued` in Postgres. If Redis stays down, the on-call is paged ([doc 05](../05-failure-handling-and-loops.md)).
- **Checkpoint lost** (Redis restarted without persistence, or the key expired): the graph starts again from the beginning for that incident. The incident record in Postgres still has every committed finding, and idempotency keys stop writes and Slack posts from repeating ([doc 05](../05-failure-handling-and-loops.md)).
- **Checkpoint expires during a long approval pause:** the paused graph cannot resume. **Proposed:** set the checkpoint TTL well above the longest an incident can stay open (for example 7 days), and treat the TTL as cleanup after close, not as a time limit on the run.

## 3. Incident close (cleanup)

Doc 07 says cache entries are removed when an incident closes, but no doc says who removes them.

**Proposed:** the graph worker that runs the closing step does it, after the "incident closed" event is in Postgres:

1. Delete the incident's semantic cache entries, so new alerts no longer attach to a closed incident.
2. Leave the checkpoint to expire with its TTL. It is not needed after close, because the record is the permanent copy.

If this step fails, the TTLs still clean up. A closed incident's cache entry could catch a new alert for up to 30 minutes, so Intake also checks in Postgres that the matched incident is still open.

## 4. Replica and failover

| | |
|---|---|
| Direction | The primary streams writes to the replica. |
| Why | A copy of the data if the primary's node or disk fails. |
| Persistence | AOF on, so a restart reloads data from disk ([doc 03](../03-state-and-checkpointing.md#redis-checkpointer)). |

**When it goes wrong**

- **Primary fails:** clients move to the replica, which a managed service or Redis Sentinel promotes (**Proposed**). Replication is asynchronous, so the last few writes can be lost. For a checkpoint, that means the last step re-runs, which idempotency keys make safe.

## 5. Kubernetes

| Piece | Use |
|---|---|
| Where it runs | Managed Redis, or in-cluster as a StatefulSet with a persistent volume for AOF ([doc 02](../02-architecture.md#where-each-piece-runs-kubernetes)) |
| Secret | Redis passwords for the Intake user and the graph-worker user |
| Network policy | Ingress to Redis only from Intake, the graph workers and the metrics exporter (and from the replica for replication), all over mutual TLS. Agent services and agentgateway have no route to Redis. |
| Version | Redis 8 or later (JSON, Query Engine and vector search built in), or Redis Stack on older versions |

## 6. Monitoring

Redis runs on the same platform the system watches, so its own health must be visible.

**Proposed** signals, collected by a Redis exporter and sent through the OTel Collector:

- Memory used against `maxmemory`. With `noeviction`, a full Redis rejects writes, so alert well before that.
- Rejected writes and client errors.
- Replication lag and whether the replica is connected.
- Time since the last successful AOF rewrite.
- Command latency for vector search and checkpoint writes.
- Number of keys per prefix, and checkpoint size per incident. Growing checkpoint size means graph state is holding too much.

If Redis is down, its alert must reach a human through the existing paging path, because this system cannot triage itself without Redis.
