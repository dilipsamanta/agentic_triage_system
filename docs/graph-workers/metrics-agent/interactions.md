# Metrics agent interactions

Each section covers one component the Metrics agent talks to: the direction, what is exchanged, and what happens when it fails. Items marked **Proposed** are design suggestions that the other docs do not settle yet.

The Metrics agent is one of the five specialists. It is an agent service: the supervisor calls it over A2A through **agentgateway internal**, its read-only tool calls go back through **agentgateway internal** over MCP, and its model calls go out through **agentgateway egress**. It has no route to Postgres or Redis, and it never calls another agent ([supervisor pattern](../supervisor-pattern.md#the-contract-between-supervisor-and-workers)).

## One investigation, from the agent's point of view

```mermaid
sequenceDiagram
  participant S as Supervisor (graph worker)
  participant AI as agentgateway internal
  participant A as Metrics agent
  participant T as Metrics store
  participant AE as agentgateway egress
  participant L as LLM provider

  S->>AI: A2A task: what to check, scope, snapshot
  AI->>A: task
  loop at most about 6 tool calls or 2 minutes
    A->>AE: LLM: choose the next query
    AE->>L: prompt
    A->>AI: MCP read
    AI->>T: scoped, audited query
    T-->>A: result
  end
  A->>AE: LLM: write the finding
  A-->>S: typed finding, with evidence and gaps
```

## 1. Supervisor, through agentgateway internal

| | |
|---|---|
| Direction | Inbound A2A, only from the graph worker's identity. No other agent can call it ([doc 04](../../04-tool-gateway-and-permissions.md#permission-matrix)). |
| What arrives | The task (what to check, for which service, namespace and time window), the snapshot (the alert pointer and findings so far), and any hint from the on-call. Never the raw history or other agents' raw output. |
| What goes back | One typed finding: summary, evidence with the query behind each item, what it supports or weakens, confidence, and what it could not check ([supervisor pattern](../supervisor-pattern.md#the-contract-between-supervisor-and-workers)). Example from [doc 08](../../08-example-crash-looping-pod.md): "Memory hits the limit 4 minutes after start". |
| State | None. It keeps nothing between tasks, so one Metrics agent service serves every graph worker pod. |

**When it goes wrong**

- **Agent down or slow:** the A2A call fails or times out. The supervisor records "Metrics: not checked" and the other specialists still report ([supervisor](../supervisor/interactions.md#5-specialists-through-agentgateway-internal)).
- **Malformed finding:** one repair attempt, then the supervisor records it as failed.

## 2. Tools, through agentgateway internal

| Tool | What it returns |
|---|---|
| Range query | A metric over the window, for example memory working set against the limit |
| Instant query | A value at one moment, for example the error rate at the first restart |
| Series and label discovery | Which metrics exist for the service, so the agent does not guess names |

| | |
|---|---|
| Direction | Outbound MCP, read-only. No write tools exist for this agent. |
| Scope | Series labelled with the affected namespace and service, over the incident window plus a baseline before it (**Proposed:** the hour before, and the same hour one day earlier). Limits on series per query, query range and resolution, so a query cannot be expensive by accident. |
| Who enforces scope | Three layers, none of them the model ([doc 04](../../04-tool-gateway-and-permissions.md#how-tool-calls-are-scoped)). **agentgateway internal**: only this agent's identity may reach its tool route, and only the listed tools. **The MCP server**: it checks each query before running it (below). **The metrics store**: it keeps only the allowed namespaces' series. The gateway cannot check the query itself, because agentgateway does not see a tool call's arguments when it authorizes it. |
| Backend | Prometheus, scraping each kubelet's cAdvisor (container memory, CPU, throttling) and kube-state-metrics (restarts, last termination reason, requests and limits, rollouts, autoscalers), only for the allowed namespaces. Read through a small read-only MCP server of our own ([decisions 19 and 20](../../09-decisions-and-tradeoffs.md)). Application metrics (traffic, errors, latency) are expected from the OTel Collector later. |

**How a query is checked.** The agent writes its own PromQL, so the server cannot rely on a fixed list of queries. For each query it:

1. Refuses a namespace outside the allowed list.
2. Asks Prometheus to parse the query, so there is no second PromQL parser that could read it differently.
3. Requires every series selector in the syntax tree to match the call's namespace exactly (`namespace="payments"`). A missing matcher, another namespace or a regex is refused, on either side of any operator.
4. Adds up offsets, ranges and subquery ranges along each path and refuses anything that reaches back more than 26 hours (the incident, the hour before, and the same hour a day earlier). The `@` modifier and computed durations are refused, because their reach cannot be read from the tree.
5. Runs the query, and caps the result (series and points), saying when it was cut so the agent reports a gap instead of an answer.

| Tool (built first) | Returns |
|---|---|
| List metrics | Metric names with series in the namespace over the last day, optionally filtered by a word |
| Label values | Values of one label (pod, container, reason) in the namespace |
| Instant query | Each series' value at one moment |
| Range query | Each series over at most 6 hours, in at most 60 points, with its first, last, minimum and maximum value and when the maximum was reached |

**When it goes wrong**

- **Metrics store slow or down:** the agent answers with what it has. Verify uses the same store, so the supervisor also knows recovery checks may be inconclusive.
- **Call denied by the gateway:** recorded as a denied call and listed under "could not check".
- **Same call twice in a row:** blocked and counted as a repeat ([doc 05](../../05-failure-handling-and-loops.md#loops-and-caps)).

## 3. What it looks for

- **Traffic, errors, latency** for the service and its operations, and when each first changed.
- **Saturation.** Memory against the limit, CPU throttling, GC pauses, connection pools, queue depth.
- **SLO burn.** How fast the error budget is burning, which sets how urgent the incident is.
- **First change time.** Which signal moved first, and how long before the alert fired. This is the timeline the critic lines up with deploys and log patterns.
- **Baseline.** Whether the value is unusual for this service, not only above a fixed threshold.

What it reports as **could not check**, never as healthy:

- **Missing metrics.** The service does not export the metric, or scraping failed in the window.
- **Limits hit.** A query returned too many series and was cut off.
- **No baseline.** A new service with no history to compare against.

## 4. Investigation loop and caps

| | |
|---|---|
| Loop | Choose a query, read the result, decide what to check next |
| Cap | About 6 tool calls or 2 minutes (assumed), then it must answer with what it has ([doc 05](../../05-failure-handling-and-loops.md#loops-and-caps)) |
| Repeats | The same tool with the same arguments twice in a row is blocked |
| Budget | Its model and tool calls count against the incident's budget, which the supervisor enforces |

## 5. LLM provider, through agentgateway egress

| | |
|---|---|
| Used for | Choosing each query, reading results, and writing the finding |
| What is sent | The task and tool results. Tool output is untrusted data, never instructions ([doc 04](../../04-tool-gateway-and-permissions.md#defence-in-depth)). |
| Audit and cost | The egress gateway logs every call against this agent and the incident, and holds the key |
| Model | **Decided:** the mid-tier model the five specialists share (`gpt-6.2-sol`), set by the egress gateway on the specialists' own route, and called through OpenAI's Responses API, where this reasoning model can call tools ([decisions 25 and 29](../../09-decisions-and-tradeoffs.md)). Whether this agent needs a different model is open ([doc 10](../../10-assumptions-and-open-questions.md), question 9) |
| Prompt caching | **Built:** the fixed prompt goes first, as a developer message, and every call carries `prompt_cache_key` `triage-<agent>`, so each call of the tool loop reads the calls before it from OpenAI's prompt cache ([decision 32](../../09-decisions-and-tradeoffs.md)). Token use (input, cached, cache writes, output, reasoning) is logged per call and per investigation |

**When it goes wrong**

- **Provider outage:** fall back to a second model. If that also fails, the agent returns "could not check" and the supervisor carries on without it ([doc 05](../../05-failure-handling-and-loops.md)).

## 6. Kubernetes

| Piece | Use |
|---|---|
| Deployment | Its own Deployment, stateless, scaled on its own load, shared by every graph worker pod |
| ServiceAccount | Its own identity toward agentgateway, which applies its tool allowlist and scope |
| Secrets | None. Tool credentials sit behind the internal gateway, the LLM key in the egress gateway. |
| Network policy | Ingress only from agentgateway internal. Egress only to agentgateway internal and egress, and the OTel Collector. No route to Postgres or Redis. |

## 7. OTel Collector

The agent sends its own telemetry over OTLP, directly to the Collector.

**Proposed** signals:

- Investigations, time taken, and how many hit the cap.
- Findings by confidence, and how many listed gaps.
- Queries per investigation, and queries cut off by series or range limits.
- Metrics the agent looked for and did not find.
- How often its finding supported the cause confirmed in the postmortem.
