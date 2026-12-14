# Redis server

One Redis server holds two kinds of short-lived data for the triage system:

- **Graph checkpoints.** LangGraph's save file for each incident, so a run can survive a worker crash or a long approval pause. Details in [03. State and checkpointing](../03-state-and-checkpointing.md).
- **The semantic cache.** Vectors of alerts for open incidents, so Intake can attach repeat alerts. Details in [07. Intake and deduplication](../07-intake-and-deduplication.md).

Nothing in Redis is the permanent record. The incident record and the run job table live in Postgres. If Redis loses everything, no incident history is lost, only in-progress state that can be rebuilt or escalated.

| Document | What it covers |
|---|---|
| [interactions.md](interactions.md) | Each component that talks to Redis: what it reads and writes, and what happens when Redis fails |

## Who talks to Redis

```mermaid
flowchart LR
  IN["Intake service"] <-->|"semantic cache: vector search, store alert vectors (TTL)"| AG{{"agentgateway (TCP route)"}}
  GW["Graph workers (LangGraph RedisSaver)"] <-->|"checkpoints: save after every step, load on resume"| AG
  MON["Redis exporter"] <-->|"metrics scrape"| AG
  AG <--> R[("Redis 8+: JSON, Query Engine, vector search")]
  R -->|"replication"| REP[("Replica")]
  K8S["Kubernetes: Secret, volume, network policy"] -.-> R
```

Every client reaches Redis through a TCP route on agentgateway, the only gateway in the system ([doc 04](../04-tool-gateway-and-permissions.md#one-gateway-for-all-communication)). Redis accepts connections only from agentgateway. A TCP route works at layer 4: the gateway allows or denies each client by identity and logs the connection, but it does not see individual commands, so the Redis users and their key permissions still matter.

## Summary of interactions

| # | Component | Reads | Writes | Detail |
|---|---|---|---|---|
| 1 | Intake service | Vector search for similar open incidents | Alert vectors for new incidents, with a TTL | [Intake](interactions.md#1-intake-service-semantic-cache) |
| 2 | Graph workers (LangGraph checkpointer) | Latest checkpoint for an incident, on start, crash recovery or resume after approval | A checkpoint after every graph step | [Graph workers](interactions.md#2-graph-workers-checkpoints) |
| 3 | Incident close | None | Removes the incident's cache entries and sets the checkpoint to expire | [Incident close](interactions.md#3-incident-close-cleanup) |
| 4 | Replica | Replication stream from the primary | None (read-only copy) | [Replica](interactions.md#4-replica-and-failover) |
| 5 | Kubernetes | None | None. Provides storage, credentials and network rules. | [Kubernetes](interactions.md#5-kubernetes) |
| 6 | Monitoring | Redis metrics | None | [Monitoring](interactions.md#6-monitoring) |

## What does not talk to Redis

- **Agent services (specialists, critic, Verify).** They hold no state and have no route to Redis. The supervisor graph in the graph workers checkpoints their results.
- **Tool backends.** Redis is not an MCP tool. agentgateway gives no agent a route to it.
- **Notifier and Slack.** They read the incident record in Postgres, never checkpoints.
- **Postgres.** There is no sync between the two. Each holds different data, keyed by the same incident ID.
