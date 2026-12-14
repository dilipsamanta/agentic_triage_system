# The supervisor pattern

The triage graph that runs inside every graph worker follows the **supervisor pattern**: one central agent, the supervisor, receives the task, splits it into pieces, hands each piece to a specialised worker agent, and decides what happens next from what they report. Workers never talk to each other. Every result comes back to the supervisor.

A note on names: in this pattern the agents that the supervisor directs are called "workers". In this design, "graph workers" are also the Kubernetes pods that run the whole graph. The diagram shows both: the pods at the top, and one pod expanded to show the supervisor and its worker agents.

![Supervisor pattern inside the graph workers](../../images/supervisor-pattern.svg)

## Roles in this design

| Role in the pattern | In the triage system | What it does |
|---|---|---|
| Supervisor | Supervisor node (LLM plus code) | Plans each round, routes work, validates results, enforces caps and budgets, only writer to the incident record |
| Workers, in parallel | Traces, Metrics, Logs, Kubernetes and Change agents | Each investigates one kind of evidence with read-only tools and returns a typed finding |
| Reviewer worker | Critic | Compares all findings, ranks causes, or asks the supervisor for another round |
| Action worker | Executor | Runs one approved runbook step |
| Checking worker | Verify | Checks whether the symptom recovered |
| Shared state | Graph state, checkpointed in Redis | Findings (one key per specialist), hypotheses, counters, budget |
| Permanent record | Incident record in Postgres | Every validated event, written only by the supervisor |

The Human gate is not a worker. It is a pause in the graph where a person decides ([doc 06](../06-slack-and-human-in-the-loop.md)).

## How a round works

1. **Plan.** The supervisor reads a snapshot of the incident and decides which specialists to ask, and what to ask each one.
2. **Fan out.** It sends each chosen specialist a task and the snapshot, in parallel (LangGraph `Send`).
3. **Investigate.** Each specialist runs its own small loop (choose a query, read the result, decide) through agentgateway, with its own cap.
4. **Report.** Each returns a typed finding. A reducer stores each one under its own key, so parallel results never overwrite each other.
5. **Validate and commit.** The supervisor checks each finding against its schema and appends the valid ones to the incident record.
6. **Review.** The critic ranks causes, or names the gaps and asks for another round (at most 3).
7. **Act.** If a fix is ranked, the supervisor enters the fixed path: Human gate, Executor, Verify. Verify either closes the incident or reopens it (at most 2 retries).
8. **Exit.** Any cap reached, budget spent or unexpected failure ends with escalation to the on-call.

Steps and caps are described in [02. Architecture](../02-architecture.md#end-to-end-flow) and [05. Failure handling and loops](../05-failure-handling-and-loops.md#loops-and-caps).

## The contract between supervisor and workers

The pattern only stays safe if every worker sees and returns the same narrow shape.

**What a worker receives**

- The task: what to check, for which service, namespace and time window.
- A snapshot of the incident: the alert pointer and findings so far. Never the raw history, never other workers' raw output.

**What a worker returns: a typed finding** (illustrative)

| Field | Meaning |
|---|---|
| `agent` | Which worker produced it |
| `summary` | One or two sentences |
| `evidence` | Items, each with the query behind it and a link to the result |
| `supports` | Which hypothesis it supports or weakens |
| `confidence` | Low, medium or high |
| `not_checked` | What it could not check, and why (blocked, timed out, no data) |

A finding that does not match the schema gets one repair attempt, then is recorded as failed. A worker cannot return free text that the supervisor acts on blindly.

**What a worker cannot do**

- Call another worker or hand off to it.
- Write to the incident record or the graph state directly.
- Choose its own tools or scope. agentgateway enforces both ([doc 04](../04-tool-gateway-and-permissions.md)).

## How the pattern maps onto the graph worker pods

- **One incident, one pod at a time.** The pod that holds the incident's job runs the whole supervisor graph for it. The five specialists run concurrently inside that pod's process, not across pods.
- **Many incidents, many pods.** Every pod runs the same graph. Pod A and Pod B can triage two incidents at once without sharing anything but Postgres and Redis.
- **Any pod can continue.** State is in the Redis checkpoint, so after a crash or an approval pause, the next step can run on a different pod ([interactions.md](interactions.md#1-postgres-job-table)).
- **Scaling is per incident.** More pods means more incidents in parallel, not a faster single incident. A single incident is sped up by the parallel fan-out inside its pod.

## Why this pattern

| Alternative | Why not here |
|---|---|
| One agent with every tool | One large prompt and one large tool set: harder to permission, test and debug. A mistake in one area can reach every tool. |
| Agents that hand off to each other (network or swarm) | No single place to enforce caps, budgets and validation. Loops between agents are hard to bound, and history can be rewritten by whoever holds it. |
| A fixed pipeline with no supervisor | Cannot decide which specialists a given alert needs, or ask for a targeted second round. |
| Hierarchy (supervisors of supervisors) | More layers than five specialists need. Worth revisiting only if the number of workers grows a lot. |

The deciding reasons are recorded as decisions 1 and 2 in [09. Decisions and trade-offs](../09-decisions-and-tradeoffs.md).

## Trade-offs and how they are handled

| Trade-off | Handling |
|---|---|
| The supervisor is a bottleneck and a single point of failure in the graph | Keep it simple: routing, validation and caps. Checkpoints let any pod continue after a crash. |
| Extra model calls and latency for routing | Specialists run in parallel. The early-stop rule ends rounds when one cause has strong evidence. |
| Information lost when the supervisor paraphrases workers' results | Findings are stored as returned, with their evidence links. The critic and the on-call read the findings, not the supervisor's summary. |
| A wrong routing decision skips a useful specialist | The critic can ask for another round, and the report always says what was not checked. |
