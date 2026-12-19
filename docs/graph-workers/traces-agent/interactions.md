# Traces agent interactions

Each section covers one component the Traces agent talks to: the direction, what is exchanged, and what happens when it fails. Items marked **Proposed** are design suggestions that the other docs do not settle yet.

The Traces agent is one of the five specialists. It is an agent service: the supervisor calls it over A2A through **agentgateway internal**, its read-only tool calls go back through **agentgateway internal** over MCP, and its model calls go out through **agentgateway egress**. It has no route to Postgres or Redis, and it never calls another agent ([supervisor pattern](../supervisor-pattern.md#the-contract-between-supervisor-and-workers)).

## One investigation, from the agent's point of view

```mermaid
sequenceDiagram
  participant S as Supervisor (graph worker)
  participant AI as agentgateway internal
  participant A as Traces agent
  participant T as Trace store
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
| What goes back | One typed finding: summary, evidence with the query behind each item, what it supports or weakens, confidence, and what it could not check ([supervisor pattern](../supervisor-pattern.md#the-contract-between-supervisor-and-workers)). Example from [doc 08](../../08-example-crash-looping-pod.md): "Downstream calls healthy, no new errors". |
| State | None. It keeps nothing between tasks, so one Traces agent service serves every graph worker pod. |

**When it goes wrong**

- **Agent down or slow:** the A2A call fails or times out. The supervisor records "Traces: not checked" and the other specialists still report ([supervisor](../supervisor/interactions.md#5-specialists-through-agentgateway-internal)).
- **Malformed finding:** one repair attempt, then the supervisor records it as failed.

## 2. Tools, through agentgateway internal

| Tool | What it returns |
|---|---|
| Search traces | Find traces for the service in the window, filtered by operation, status (error), duration or `service.version` |
| Get trace | One full trace by ID, to see where in the chain a failure starts |
| Service summary | Request rate, error rate and latency per operation, from span metrics, to compare the window with the time before |

| | |
|---|---|
| Direction | Outbound MCP, read-only. No write tools exist for this agent. |
| Scope | The incident's namespace: its services' spans, over the incident window plus the time before it, at most 26 hours back. The design's narrower aim is the affected service plus one hop up and down ([open question 2](README.md#open-questions)). At most 20 traces per search and 200 per summary window (starting values, to tune). |
| Who enforces scope | The same three layers as every agent's tools, none of them the model ([doc 04](../../04-tool-gateway-and-permissions.md#how-tool-calls-are-scoped)): agentgateway internal lets only this agent's identity call its tools, and only those tools; its MCP server checks the namespace, service and time window on every call (including inside any query it writes); the backend's own permissions hold only what is allowed. The gateway cannot check the scope itself, because agentgateway does not see a tool call's arguments. |
| Backend | Jaeger, fed over OTLP, read through a small read-only MCP server of our own ([decisions 19 and 21](../../09-decisions-and-tradeoffs.md)). Jaeger accepts spans only from the allowed namespaces and drops any span whose `k8s.namespace.name` is not allowed, so it stores nothing else. Services set that attribute from the Kubernetes downward API. |

**How a call is scoped.** Trace searches are not a query language the agent writes, so the server builds every search itself:

1. Refuses a namespace outside the allowed list.
2. Adds `k8s.namespace.name=<namespace>` to every search, which Jaeger matches on the spans' resource attributes. The agent cannot set or override it.
3. Checks every span it returns again and removes any span from another namespace, even inside a trace that crosses namespaces, saying how many were removed.
4. Keeps windows within the last 26 hours and at most 6 hours wide.
5. Accepts only plain service and operation names and 32-character trace IDs, so nothing reaches Jaeger's query string or path unchecked.

| Tool (built first) | Returns |
|---|---|
| List services, list operations | What exists in the namespace, so the agent does not guess names |
| Search traces | Up to 20 traces, one line each: root operation, duration, span count, version, and the error spans deepest first (where the failure starts). Filters: operation, errors only, minimum duration, attributes such as `service.version` |
| Get trace | One trace's spans in start order, with offsets, durations, error messages and parents; at most 100 spans |
| Summarize operations | Per operation: count, errors, error rate, p50, p95 and maximum latency, for the window and the same length of time just before it. Computed from a sample of up to 200 traces per window, and says so; span metrics would give exact rates later |

**When it goes wrong**

- **Trace store slow or down:** the agent answers with what it has and lists the trace checks it could not run.
- **Call denied by the gateway:** recorded as a denied call and listed under "could not check".
- **Same call twice in a row:** blocked and counted as a repeat ([doc 05](../../05-failure-handling-and-loops.md#loops-and-caps)).

## 3. What it looks for

- **Where errors start.** Error spans by operation, and whether the first failing span is in this service or in a downstream call.
- **Latency change.** Duration by operation before and after the first symptom, and which span grew.
- **Downstream health.** Calls from this service to databases, queues and other services: failing, slow or healthy.
- **New versions.** Spans from a new `service.version` that line up with the first symptom, which the critic can match with the Change agent's finding.
- **Exemplars.** Trace IDs linked from the error and latency metrics, so the Metrics agent's evidence and this one point at the same requests.

What it reports as **could not check**, never as healthy:

- **Sampling.** Most systems sample traces. No error trace in a sampled window is not proof that there were none, so the finding says how the window was sampled.
- **Low traffic.** Too few requests in the window to compare with the baseline.
- **Uninstrumented calls.** A dependency that emits no spans shows up only as a gap in the caller's span.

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
- Traces fetched per investigation, and searches that hit the limit.
- Windows where sampling made a check inconclusive.
- How often its finding supported the cause confirmed in the postmortem.
