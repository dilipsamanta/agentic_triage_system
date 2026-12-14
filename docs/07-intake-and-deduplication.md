# 7. Intake and deduplication

## What Intake is

Intake is a small, ordinary web service. It is the webhook endpoint that Alertmanager calls. It is not an agent and uses no LLM. It is the front door that decides no alert is lost and no incident is opened twice. The Alertmanager webhook reaches it through the agentgateway edge deployment, and its OpenAI embedding calls leave through the egress deployment. It reads and writes Redis and Postgres directly, over mutual TLS ([doc 04](04-tool-gateway-and-permissions.md#one-gateway-product-three-deployments)).

## Responsibilities

1. Verify the request is from Alertmanager (shared secret or mTLS).
2. Normalise the payload into the system's own alert format.
3. Group and deduplicate (see below).
4. Create or find the incident and write the first event ("incident opened" or "alert attached").
5. Start the graph run for that incident.
6. Reply quickly. Hand the real work to the graph workers through a start-run job in the Postgres `run_jobs` table, written in the same transaction as the first event, because the graph can run for minutes and Alertmanager retries slow webhooks.

## The alert is only a pointer

Example: `KubePodCrashLooping`, namespace `payments`, pod `checkout-7d9f`, restarts 6 in 15 minutes, severity high. No logs, metrics or traces travel with it. Specialists pull their own evidence, so the supervisor's context stays small.

## Incident ID

- Created once, by Intake, when no open incident matches.
- The same ID is the LangGraph `thread_id`, the Redis checkpoint key, the Slack channel name and the incident-record key.
- Use a sortable unique ID such as a ULID or UUID.

## Duplicate detection: Redis semantic cache

Alerts that describe the same problem often differ in wording and labels, so a purely exact key misses some repeats. Intake uses a Redis semantic cache to find similar open alerts.

Flow:

1. Embed the alert text (alert name, summary, key labels).
2. Search the vector index for similar alerts belonging to **open** incidents.
3. **Same service and close score:** attach the alert to that incident. No new run.
4. **No match:** create a new incident ID and log the first event.
5. Entries expire with a TTL (assumed 30 minutes) and are removed when an incident closes.

### Guards against wrong merges

Similarity can merge two different incidents, for example two services failing with similar messages. Guards:

- Filter to the same service (and namespace) before scoring. Use tags on the vector index.
- Only compare against open incidents.
- Tune the score limit on past incidents, and review merges.
- Log the score and the matched incident in the event, so a human can undo a merge.
- Optional: check an exact key first (alert name, namespace, service), then the semantic match.

### Safety net

A database **unique key** on the open-incident grouping key backs up the cache. If Redis is down or two webhooks arrive at once, a second create fails and the alert joins the existing incident instead.

### Redis notes

- The semantic cache needs Redis with vector search (for example through RedisVL), so Redis 8 or later or Redis Stack.
- Use a separate key prefix from checkpoints. How the Redis server is shared: [redis/](redis/README.md).
- The embedding model is OpenAI `text-embedding-3-small` (1536 dimensions). Tune the score limit on alerts embedded with this model. Why it was chosen, and what happens when OpenAI is down: [intake-service/interactions.md](intake-service/interactions.md#2-embedding-model).

## Interactions with other components

Every component Intake talks to, what is exchanged and what happens when each one fails: [intake-service/](intake-service/README.md).

## Kubernetes shape

A small Deployment behind a Service. It needs testing as carefully as any front door: retries, concurrent webhooks, malformed payloads, Redis down.
