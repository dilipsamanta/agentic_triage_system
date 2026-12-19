# Supervisor interactions

Each section covers one component the supervisor node talks to: the direction, what is exchanged, and what happens when it fails. Items marked **Proposed** are design suggestions that the other docs do not settle yet.

The supervisor is a node in the LangGraph graph, running inside the graph worker pod. It is the entry node: every run, resume and verify step starts with it. Its calls to agents go over A2A through **agentgateway internal**, its model calls through **agentgateway egress**, and it reads and writes Postgres and Redis directly over mutual TLS ([doc 04](../../04-tool-gateway-and-permissions.md#one-gateway-product-three-deployments)).

## What is a model call and what is plain code

The supervisor is part LLM, part plain code. The split decides what an injected alert or a confused model can and cannot do.

| LLM (through agentgateway egress) | Plain code |
|---|---|
| Plan round 1: which 3 specialists to ask, with a reason each (built) | Build the snapshot for each task |
| | Later rounds: the specialists and questions the critic asked for, or all five after a failed fix (built) |
| | Validate the plan, and use the fixed plan per alert type when it fails (built) |
| | Validate every returned finding and review against its schema |
| | Append events to the incident record (the only graph writer) |
| | Count rounds, retries and budget, and stop at every cap |
| | Look up candidate runbooks and check a proposed action against the catalog |
| | Enter the fixed path: human gate, Executor, Verify |
| | Close, reopen or escalate on Verify's verdict |

**Built:** the model's plan is itself validated: exactly 3 distinct, known specialists, each with a reason. The model chooses only names. The namespace, service and time window come from the record, never from the model. A plan outside that is replaced by the fixed plan for the alert type (section 4).

## One round, from the supervisor's point of view

```mermaid
sequenceDiagram
  participant J as run_jobs (Postgres)
  participant S as Supervisor node
  participant PG as Incident record (Postgres)
  participant R as Redis
  participant AE as agentgateway egress
  participant AI as agentgateway internal
  participant SP as Specialists
  participant C as Critic

  J->>S: worker claimed a start, resume or verify job
  S->>R: load checkpoint (thread_id = incident ID)
  S->>PG: read snapshot and new human input
  S->>AE: round 1: LLM plans 3 specialists (later rounds: the critic's requests)
  S->>AI: A2A: one task per chosen specialist, in parallel (Send)
  AI->>SP: tasks
  SP-->>S: typed findings
  S->>S: validate, count, check budget
  S->>PG: append valid findings
  S->>AI: A2A: findings to the critic
  AI->>C: task
  C-->>S: typed review
  S->>PG: append "hypothesis ranking"
  S->>S: rank + action: human gate / more evidence: next round / else: escalate
  S->>R: checkpoint after every step (LangGraph)
```

## 1. Graph worker runtime and run_jobs

| | |
|---|---|
| How it starts | A worker claims a job from `run_jobs` and invokes the graph for the incident ID. The supervisor is the first node ([graph-workers/interactions.md](../interactions.md#1-postgres-job-table)). |
| Job kinds | `start` from Intake, `resume` from the approval endpoint ([approval-endpoint](../../approval-endpoint/interactions.md#2-postgres-incident-record-and-run_jobs-read-and-write)) and `verify` from the supervisor itself (section 8). **Built:** all three; until the approval endpoint exists, a local script writes the decision and its resume job |
| What it writes to `run_jobs` | Only the delayed `verify` job. The worker runtime, not the supervisor, extends the lease and marks jobs done. |

## 2. Postgres: incident record

The incident record is the append-only event log per incident, stored in Postgres ([doc 03](../../03-state-and-checkpointing.md#incident-record)). The supervisor writes every event the graph produces. Intake and the approval endpoint write only their own event types.

| | |
|---|---|
| Direction | Read and write, direct over mutual TLS with the graph worker's database user. |
| Reads | A snapshot: alert pointer, committed findings, earlier rankings, the action history and human input (hints, pause, take over). |
| Writes | Every event the graph produces: plan, findings, tool audit entries, hypothesis ranking, "approval requested", "action started" and "action executed" (from the Executor), verification result, budget used, cap reached, escalation, incident closed ([doc 03](../../03-state-and-checkpointing.md)). |
| Why one writer | One place to validate agent output and enforce caps. Agents cannot write or rewrite history ([doc 09](../../09-decisions-and-tradeoffs.md), decision 2). Intake and the approval endpoint write only their own event types. |
| Idempotency | Each event has an idempotency key, so a retried step never records twice. |

**Human input each round.** **Proposed:** before planning, the supervisor reads human events written since its last step. A pause stops the run at a safe point. A take over or close ends it. A hint goes into the next plan and the critic's task ([approval-endpoint](../../approval-endpoint/README.md#open-questions), question 6).

**When it goes wrong**

- **Postgres down:** a failed write stops the step. The checkpoint is not advanced past an event that was not recorded, so the retry writes it again.

## 3. Redis: checkpoints

| | |
|---|---|
| Who calls | LangGraph's `RedisSaver`, not the supervisor's own code. It saves the graph state after every node and loads it on start, takeover, resume and verify ([redis/interactions.md](../../redis/interactions.md#2-graph-workers-checkpoints)). |
| What the supervisor keeps in state | Summaries and IDs only: findings per specialist (one key each, merged by a reducer), hypotheses, `rounds_used`, verify retries, budget, the proposed action. Never telemetry ([doc 03](../../03-state-and-checkpointing.md#graph-state-and-reducers)). |
| Why counters live here | A restart loads the counters with the state, so no crash can reset a cap. |

**When it goes wrong**

- **Redis down:** the graph cannot load or save, so the job waits in Postgres.

## 4. LLM provider, through agentgateway egress

| | |
|---|---|
| Used for | **Built:** planning round 1, which 3 of the 5 specialists to ask, each with a one-line reason ([decision 31](../../09-decisions-and-tradeoffs.md)). Nothing else. Later rounds need no model: they ask the specialists the critic requested, with the critic's questions, or all five after an approved step did not fix the symptom |
| Model | **Decided:** the smallest of the three chat models (`gpt-6-luna`), on the egress gateway's small route, which is the only chat route the graph worker may use ([decision 25](../../09-decisions-and-tradeoffs.md)). The plan is a narrow choice that code checks, made on every incident, with the fixed plan as the fallback. The call uses no tools, so the reasoning-effort limit on Luna's tool calls does not apply |
| What is sent | Only the alert: its name, namespace, service, severity and start time, marked as data, not instructions. No findings or telemetry, so nothing a specialist read can steer the plan ([doc 04](../../04-tool-gateway-and-permissions.md#defence-in-depth)). |
| What comes back | JSON: 3 specialists, each with a reason. Code checks it: exactly 3, distinct, known names, each with a reason. The `plan` event records the specialists, the reasons, the ones not asked and the source (`model_plan`, `fallback_plan`, `critic_requests` or `all_after_reopen`), and the Slack thread shows the reasons. A rerun of the step uses the stored plan, without a new call. |
| Time limit | 30 seconds. Measured: 2 to 3 seconds, 15.5 seconds on a first call. |
| Audit and cost | The egress gateway logs every call against the supervisor and the incident. Tokens and cost count against the incident budget. |

**When it goes wrong**

- **Provider outage, slow reply or no egress configured:** **Built:** the fixed plan per alert type (for a crash loop: Kubernetes, Logs and Change; for an unknown alert, the same). The `plan` event's `note` says why. The run never waits on the planner, and the rest of the supervisor is plain code and keeps working. A second model comes with a second provider ([doc 05](../../05-failure-handling-and-loops.md)).
- **Plan outside the allowed set:** replaced by the fixed plan, with the reason in the `note`.
- **The plan missed the cause:** the critic sees which specialists were not asked and can request them in round 2.

## 5. Specialists, through agentgateway internal

| | |
|---|---|
| Direction | Outbound A2A, in parallel through LangGraph `Send`. Only the graph worker's identity may call agents ([doc 04](../../04-tool-gateway-and-permissions.md#permission-matrix)). |
| Task | What to check, for which service, namespace and time window, plus the snapshot. Never the raw history or other agents' raw output ([supervisor-pattern.md](../supervisor-pattern.md#the-contract-between-supervisor-and-workers)). |
| Result | A typed finding per specialist, stored under its own key so parallel results never overwrite each other. |
| Validation | Schema check, one repair attempt, then recorded as failed. Evidence must carry query references. |

**When it goes wrong**

- **A specialist is down, slow or blocked:** it is skipped and recorded as "not checked". The others still report. The critic sees the gap.

## 6. Critic, through agentgateway internal

| | |
|---|---|
| Task | All findings, earlier rankings, human hints, the round number and rounds left, and candidate runbooks ([critic/interactions.md](../critic/interactions.md#1-supervisor-through-agentgateway-internal)). |
| Checks on the review | Every cited finding ID exists. A proposed action is a catalog step from a candidate runbook, within bounds. Anything else is dropped before it reaches a human. |
| Who decides | The supervisor decides whether there is another round. The critic can only ask. On the cap (3 rounds), it ranks what exists and hands to the on-call ([doc 05](../../05-failure-handling-and-loops.md#loops-and-caps)). |

**Runbook lookup.** **Proposed:** the supervisor's plain code finds candidate runbooks for the incident's service and alert, because the critic has no tools ([critic/interactions.md](../critic/interactions.md#3-runbooks)). Where runbooks live is not decided ([doc 10](../../10-assumptions-and-open-questions.md), question 8).

**When it goes wrong**

- **Critic down or malformed review:** escalate with the findings unranked. No action is proposed without a review.

## 7. Human gate and Executor (inside the pod)

These are the next nodes on the fixed path, not services. The supervisor only decides when to enter it.

| Step | What the supervisor does |
|---|---|
| Before the gate | Writes "approval requested" with the exact action, evidence, blast radius, undo, a new action ID and the expiry (15 minutes assumed). The Notifier turns it into the approval card. |
| Gate | `interrupt()`. The worker marks the job done and holds nothing until a `resume` job arrives. |
| After approval | Passes the "approved" event and its token to the Executor unchanged ([executor/interactions.md](../../executor/interactions.md#1-graph-worker-input-and-output)). |
| After rejection | Records it and hands to the on-call. It does not propose the same action again. |
| Executor events | Commits "action started" before the write and "action executed" after, through the same writer path. |

## 8. Verify, through agentgateway internal

| | |
|---|---|
| When | After "action executed". **Built:** the supervisor writes a delayed `verify` job, due after the settle time and the window, and the graph pauses, so no worker waits ([verify/interactions.md](../verify/interactions.md#3-how-recovery-is-decided)). A verify job for another step, or one that arrives while the run waits for an approval, is ignored |
| Task | The alert's rule, the executed step, its timing, before and after state, and the top hypothesis. Built: the alert name, namespace, service, step, runbook, top hypothesis, when the step ran, the settle time and window, and whether it was a dry run |
| On the verdict | Recovered: close. Not recovered: reopen with a new round, at most 2 times. Worse or inconclusive: escalate. Any new step needs a new approval ([verify/interactions.md](../verify/interactions.md#2-the-verdict)). **Built,** and also: no verdict escalates as `verify_failed`, and a dry run that did not recover escalates instead of reopening |

## 9. Caps, budget and escalation

All plain code, all from counters in the graph state ([doc 05](../../05-failure-handling-and-loops.md#loops-and-caps)).

| Cap | Limit | On reaching it |
|---|---|---|
| Evidence rounds | 3 | Rank what exists, hand to the on-call with gaps |
| Verify reopens | 2 | Escalate |
| Budget | Steps, tokens, minutes, dollars per incident | Escalate |
| Repeated identical tool call | Blocked | Counted as a repeat |
| Early stop | Top cause with strong evidence and no credible rival | Stop asking for more rounds |

Escalation is an "escalated" event with the reason. The Notifier posts it to Slack. Who pages is still open ([notifier](../../notifier/interactions.md#5-paging-open-question)).

## 10. OTel Collector

The supervisor reports through the graph worker's telemetry, directly to the Collector, with a trace span per node linked by incident ID ([graph-workers/interactions.md](../interactions.md#9-otel-collector)).

**Proposed** signals specific to the supervisor:

- Plans per incident, and plans replaced by the default.
- Specialists asked per round, and how many were skipped.
- Findings and reviews rejected by validation.
- Rounds used, early stops, and caps reached by type.
- Budget used against the limit, per incident and per severity.

## 11. Scaling with KEDA

**Decided.** The supervisor has no pod of its own. It runs inside the graph worker pod, so scaling the graph worker Deployment is scaling the supervisor: every extra pod is one more supervisor that can take incidents.

KEDA scales that Deployment on the rows in `run_jobs` that are ready to run, using its PostgreSQL scaler. The count is a view, so KEDA's database user can read this one number and nothing else, not the rows of `run_jobs` and not the incidents:

```sql
CREATE VIEW run_jobs_ready_count AS
SELECT count(*)::integer AS ready FROM run_jobs
WHERE status IN ('queued', 'running') AND available_at <= now();
```

`running` rows are counted because each holds a pod; a running row whose lease ran out is about to be taken over. KEDA runs `SELECT ready FROM run_jobs_ready_count` every 10 seconds and asks for one pod per ready row, because a pod runs one job at a time ([supervisor-pattern.md](../supervisor-pattern.md#how-the-pattern-maps-onto-the-graph-worker-pods)).

```mermaid
flowchart LR
  J["Intake, approval endpoint,<br/>delayed verify jobs"] -->|"insert"| RJ[("run_jobs")]
  RJ --> V["run_jobs_ready_count"]
  K["KEDA, every 10 s,<br/>as its own read-only user"] -->|"SELECT ready"| V
  K -->|"one pod per ready row,<br/>2 to the cap"| D["graph worker Deployment"]
  D -->|"claim, SKIP LOCKED"| RJ
```

| What happens | Effect on pods |
|---|---|
| The queue grows (new incidents, resumes after approval, verify jobs that are due) | KEDA adds graph worker pods, each with its own supervisor |
| The queue empties | Pods are removed, down to the minimum |
| An incident waits at the human gate | No ready row, so it holds no pod |
| A delayed verify job is not due yet | Not counted until `available_at` passes |

| Setting | Value | Why |
|---|---|---|
| Target | 1 ready row per pod | A pod runs one job at a time |
| Polling | Every 10 seconds | A new incident waits at most about 10 seconds before a pod is asked for |
| Minimum replicas | 2 | Not 0: the first incident after a quiet period should not wait for a pod to start, and two pods survive one pod or node failing |
| Maximum replicas | Capped per environment (6 on a small test cluster) | Each pod holds Postgres connections (up to 4), and more supervisors do not help once the LLM provider's rate limit is reached |
| Scale up | Up to 4 pods every 15 seconds, no waiting | A burst of alerts should not queue behind a slow ramp |
| Scale-down delay | 3 minutes at a lower count, then up to 2 pods a minute | Avoids adding and removing pods while the queue moves up and down |
| Shutdown | Graceful | A pod being removed stops at its next step, saves its checkpoint and releases its job, so another pod continues it at once ([graph-workers/interactions.md](../interactions.md#1-postgres-job-table)) |
| Replica count in the Deployment | None | KEDA owns it. A count in the Deployment would reset KEDA's on every redeploy |
| KEDA's database user | Reads `run_jobs_ready_count` only | The scaler needs one number. It gets no incident data |
| Network | KEDA's namespace may reach Postgres on 5432 | KEDA runs in its own namespace; any network policy on Postgres must let it in |

**Tested.** With stub agents that take 10 seconds per specialist, like real ones, a burst of 20 alerts gave 20 ready rows. Within one 10-second poll KEDA asked for 6 pods (the cap), which were ready 10 seconds later. The queue was empty in under a minute. The pods stayed at 6 for 3 minutes, then went to 4, then 2. All 20 incidents reached the human gate exactly once, each job on its first attempt.

This is not a Kubernetes Job per incident. A `run_jobs` row is a unit of work in Postgres, and the pods that claim it are long-running.
