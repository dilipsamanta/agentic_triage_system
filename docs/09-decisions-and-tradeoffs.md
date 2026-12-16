# 9. Decisions and trade-offs

Short, ADR-style records. Each says what was chosen, why, and what it costs.

| # | Decision | Why | Cost / trade-off |
|---|---|---|---|
| 1 | Separate specialist agents (Traces, Metrics, Logs, Kubernetes, Change), run in parallel | Each has a narrow prompt and a narrow tool set, so it is easier to test, permission and debug. Parallel runs cut time to evidence. | More nodes, more tokens, a merge step. |
| 2 | Supervisor is the only router and the only writer to the record | One place to enforce caps, budgets and validation. Agents cannot call each other or rewrite history. | Supervisor is a bottleneck and must stay simple. |
| 3 | Intake, Notifier, Executor and gateway are plain code | Edges that must always happen should not depend on a model. | Less flexibility at those edges. |
| 4 | Incident record (permanent) separate from checkpoint (resume state) | Different lifetimes and readers. Audit must outlive Redis TTLs. | Two stores to run and keep consistent. |
| 5 | Redis for checkpoints | Fast, fits `thread_id` per incident, same Redis can serve the semantic cache. | Needs Redis 8+ or Stack, and AOF plus a replica, or a restart loses in-flight runs. |
| 6 | Redis semantic cache for duplicate alerts (replaced an exact-key design) | Catches repeats worded differently. | Wrong merges possible. Mitigated by same-service filter, tuned score limit, logged merges, DB unique key backstop. |
| 7 | Tool gateway enforces identity, scope, approval and audit | A prompt is advice; a gateway is a control. | An extra hop and an extra component. Custom approval-token check needed. |
| 8 | Human approval for every write | Rollback, scale and restart change production. | Slower recovery when the on-call is away. Escalation covers that. |
| 9 | Capped loops, escalation as the default exit | Agents that loop burn money and time. | Some incidents hand over before an answer is found. |
| 10 | Slack for human interaction, with a paging tool in parallel | Where the team already works. | Slack is not a pager. |
| 11 | agentgateway from Solo.io as the tool gateway (Envoy AI Gateway not chosen) | Open source and built for MCP and agent traffic: it authenticates and authorizes each tool call and keeps audit logs. Built on Envoy and Gateway API foundations, so it fits a Kubernetes platform. Cerbos plugs into it over `ext_authz` and can fail closed. Hosted under a Linux Foundation project. | A young project in a fast-moving space, so maturity must be tested. A policy engine (OPA or Cerbos) is still to choose. The approval-token check stays custom. See [docs/04](04-tool-gateway-and-permissions.md). |
| 12 | Postgres job table (`run_jobs`) to start graph runs, instead of a broker such as Kafka | Intake writes the job in the same transaction as "incident opened", so an incident can never be left without a run, and no outbox relay is needed. Volume is a few jobs a minute. Postgres is already the incident record store. `FOR UPDATE SKIP LOCKED` gives one worker per job. | Workers poll (or use `LISTEN/NOTIFY`). Lease, retry and dead-job logic must be written and tested. Postgres becomes a dependency for starting runs. See [intake-service/interactions.md](intake-service/interactions.md#5-graph-workers-through-the-postgres-job-table). |
| 13 | OpenAI `text-embedding-3-small` for the semantic cache (not `text-embedding-3-large`) | Alert text is short and structured, and matches are limited to open incidents of the same service, so the small model is precise enough. It is a fast, cheap call on the webhook path. | Alert text leaves the cluster, so labels must carry no secrets or customer data. An OpenAI outage turns off semantic matching (Intake falls back to the exact key). The score limit must be tuned for this model. See [intake-service/interactions.md](intake-service/interactions.md#2-embedding-model). |
| 14 | agentgateway carries every interaction (agent to agent, agent to tool, model calls, outside traffic), run as three deployments (edge, internal, egress) with one set of policies. Agents run as separate A2A services. Postgres, Redis and telemetry are reached directly. | One place to identify, allow, rate-limit and audit every interaction. The internal gateway enforces the supervisor pattern (only the supervisor may call agents). Each agent gets its own identity. Outside credentials stay in egress. Separate deployments keep a fault from stopping everything, and keeping data stores and paging off the gateway means state is never lost and humans are always paged. | An extra hop on agent, tool and model calls. Three deployments to run and keep in step. Data stores are protected by mTLS, network policy and database users instead of gateway policy. Agents as separate services add Deployments to run. First version routed everything, including Postgres and Redis, through one gateway; changed because it made the gateway a single point of failure for the whole system. See [docs/04](04-tool-gateway-and-permissions.md#one-gateway-product-three-deployments). |
| 15 | Kill switch as one row in Postgres, read live before every write, changed only with the admin login (a mounted ConfigMap was tried and rejected) | Every worker reads the same value at the moment of the write, so the switch holds everywhere at once. A ConfigMap reaches pods up to about a minute apart, and in a test a step ran 17 seconds after the switch was on. No service user can change it, so no agent or Slack button can turn it off. Fails closed. See [executor/interactions.md](executor/interactions.md#5-kill-switch). | One more read on every write. If Postgres is down the switch reads as on, but then no write could be recorded anyway. A gateway policy cannot read the row directly, so the second check on the write call needs the runbook MCP server or the policy engine to read it. |
| 16 | KEDA scales the graph workers on ready rows in `run_jobs`, one pod per ready row, minimum 2, capped | Load arrives as rows in Postgres, so the queue itself is the signal: bursts of alerts or approvals add pods within seconds, and incidents waiting for a person hold none. KEDA reads one count through a view, as a user that can read nothing else. See [supervisor/interactions.md](graph-workers/supervisor/interactions.md#11-scaling-with-keda). | One more platform component to run and upgrade. The count is polled, so a new burst waits up to one poll (10 s). Scale-down can remove a busy pod: it finishes its current step, saves the checkpoint and hands the job back. A step that outlasts the shutdown grace period runs again on the next pod, which is safe because every step can repeat. |
| 17 | Callers identify themselves to agentgateway internal with Kubernetes ServiceAccount tokens made only for the gateway; only the graph worker may call an agent | Kubernetes already issues and renews these tokens, so no secret is shared or rotated by hand. A token for the gateway is useless against the Kubernetes API and the other way round. One rule per route keeps agents from calling each other. See [doc 04](04-tool-gateway-and-permissions.md#how-agentgateway-internal-knows-who-is-calling). | The token names the workload, not the incident, so incident scope needs its own check. Anyone allowed to create tokens for a ServiceAccount can act as it. Bearer tokens, not mutual TLS, so the network policy is the second layer. |
| 18 | OpenAI is the only model provider, for chat and embeddings, through agentgateway egress; the gateway sets the model on each route and holds the keys in its own Secrets | One provider and one key to run. A fixed model per route means no caller, prompt or model output can move to a more expensive model. Keys in Secrets only the gateway mounts never reach a service. Only egress reaches the internet. See [doc 04](04-tool-gateway-and-permissions.md#what-agentgateway-egress-allows-and-where-its-credentials-live). | No second provider for an OpenAI outage: the fallback is the default plan and runbook lookup ([doc 05](05-failure-handling-and-loops.md)). One chat model for every agent until per-agent models are chosen. |

## Three challenges (interview-ready)

### 1. Making production access safe

**Problem.** An agent that can read everything and change production is one bad prompt, or one injected log line, from an outage.

**What I did.** Moved enforcement out of the model. Read-only specialists with narrow scopes, all calls through a tool gateway that checks identity, role and scope and keeps the credentials. Writes only with an approval token for one exact action. Kubernetes RBAC and network policy as a second layer. Every call audited.

**Lesson.** Treat tool output as data, never instructions, and make the unsafe path impossible rather than discouraged.

### 2. Treating agents as a distributed system

**Problem.** Loops, retries, partial failures, pod restarts, double messages.

**What I did.** Checkpoints keyed by incident ID so a worker can die and another resumes. Counters in state so a restart cannot reset a cap. Hard caps on evidence rounds, retries, tool calls and budgets. Idempotency keys on writes and Slack posts. Escalation to the on-call as the default exit.

**Lesson.** Design for failure first. Reliability here is mostly classic distributed-systems work around the model.

### 3. Signal quality and trust

**Problem.** Noisy or missing telemetry, duplicate alerts, and engineers who stop trusting a tool that is confidently wrong.

**What I did.** Specialists must report what they could not check, and a gap is "unknown", not "healthy". Findings carry evidence IDs so the on-call can verify them. Semantic dedup with guards. Run in shadow mode first and compare with what humans decided.

**Lesson.** Trust is earned with evidence links and honest uncertainty, and it is the real adoption metric.

> Tie each story to a number from your own experience when you tell it (your profile has several power numbers). The figures in these docs are design assumptions, not results.
