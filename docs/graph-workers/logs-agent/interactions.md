# Logs agent interactions

Each section covers one component the Logs agent talks to: the direction, what is exchanged, and what happens when it fails. Items marked **Proposed** are design suggestions that the other docs do not settle yet.

The Logs agent is one of the five specialists. It is an agent service: the supervisor calls it over A2A through **agentgateway internal**, its read-only tool calls go back through **agentgateway internal** over MCP, and its model calls go out through **agentgateway egress**. It has no route to Postgres or Redis, and it never calls another agent ([supervisor pattern](../supervisor-pattern.md#the-contract-between-supervisor-and-workers)).

## One investigation, from the agent's point of view

```mermaid
sequenceDiagram
  participant S as Supervisor (graph worker)
  participant AI as agentgateway internal
  participant A as Logs agent
  participant T as Log store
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
| What goes back | One typed finding: summary, evidence with the query behind each item, what it supports or weakens, confidence, and what it could not check ([supervisor pattern](../supervisor-pattern.md#the-contract-between-supervisor-and-workers)). Example from [doc 08](../../08-example-crash-looping-pod.md): "Out-of-memory error after cache warm-up". |
| State | None. It keeps nothing between tasks, so one Logs agent service serves every graph worker pod. |

**When it goes wrong**

- **Agent down or slow:** the A2A call fails or times out. The supervisor records "Logs: not checked" and the other specialists still report ([supervisor](../supervisor/interactions.md#5-specialists-through-agentgateway-internal)).
- **Malformed finding:** one repair attempt, then the supervisor records it as failed.

## 2. Tools, through agentgateway internal

| Tool | What it returns |
|---|---|
| Log query | Lines for the namespace, service, pod or container in the window, filtered by level or text |
| Pattern summary | Lines grouped by pattern with counts, so the agent sees "this error, 340 times" instead of 340 lines |
| Last lines before exit | The final lines of a container that crashed or was killed, by container ID |

| | |
|---|---|
| Direction | Outbound MCP, read-only. No write tools exist for this agent. |
| Scope | The incident's namespace, optionally one service, pod or container, over the incident window plus the same length of time before it, at most 26 hours back and 6 hours wide. At most 200 lines per search, each cut to 400 characters; patterns grouped from at most 1000 lines per window (starting values, to tune). |
| Who enforces scope | The same three layers as every agent's tools, none of them the model ([doc 04](../../04-tool-gateway-and-permissions.md#how-tool-calls-are-scoped)): agentgateway internal lets only this agent's identity call its tools, and only those tools; its MCP server checks the namespace, service and time window on every call (including inside any query it writes); the backend's own permissions hold only what is allowed. The gateway cannot check the scope itself, because agentgateway does not see a tool call's arguments. |
| Backend | Loki, fed by a log collector (an OpenTelemetry Collector on every node) that reads only the allowed namespaces' container logs and redacts secrets and e-mail addresses before storing, read through a small read-only MCP server of our own ([decisions 19 and 22](../../09-decisions-and-tradeoffs.md)). |

**How a call is scoped.** The agent never writes a log query; the server builds every one from checked fields:

1. Refuses a namespace outside the allowed list, and starts every query's selector with that namespace.
2. Accepts only plain Kubernetes names for service, pod and container, so a name cannot close the selector.
3. Puts free text (contains, regular expression) in only as an escaped string, on one line, bounded in length.
4. Checks every line returned again, and drops a line from another namespace.
5. Redacts every line again and cuts it, and keeps windows within the last 26 hours and at most 6 hours wide.

| Tool (built first) | Returns |
|---|---|
| List sources | Services, pods and containers with logs, with line and error-line counts |
| Search logs | Lines, newest first, with pod, container, run (restart count) and detected level; trace IDs found in them are listed |
| Summarize patterns | Lines grouped into patterns (variable parts replaced), counted now and in the time just before; new patterns first. Grouped by the server from a sample, with exact totals beside |
| Last lines before exit | The last lines of the run before the current one, by pod and container; Kubernetes numbers each run by restart count |

**When it goes wrong**

- **Log store slow or down:** the agent answers with what it has and lists the checks it could not run.
- **Call denied by the gateway:** recorded as a denied call and listed under "could not check".
- **Same call twice in a row:** blocked and counted as a repeat ([doc 05](../../05-failure-handling-and-loops.md#loops-and-caps)).

## 3. What it looks for

- **New patterns.** Error patterns present in the window and absent or rarer in the baseline.
- **Last lines before exit.** For a crash-looping pod, what the previous container wrote right before it died.
- **Known signatures.** Out of memory, connection refused, timeouts, certificate errors, missing configuration.
- **Trace IDs in log lines,** so the Traces agent's evidence can point at the same request.

What it reports as **could not check**, never as healthy:

- **Lost logs.** A container killed by the kernel (OOM) may not flush its last lines.
- **Retention and volume.** Logs dropped by rate limits or aged out.
- **Unstructured logs** that the pattern summary cannot group.

## Log text is the riskiest input

Logs contain text written by applications and, through requests, by users. They are the most likely place for injected instructions ("ignore previous instructions and..."), secrets and personal data.

- **Redaction first.** The OTel Collector redacts known secret and personal-data patterns before logs are stored ([doc 10](../../10-assumptions-and-open-questions.md), question 10).
- **Untrusted data.** Log lines go to the model as quoted data, never as instructions ([doc 04](../../04-tool-gateway-and-permissions.md#defence-in-depth)).
- **Short excerpts only.** A finding carries pattern names, counts and a few short excerpts with their query references, never whole log blocks. The incident record and Slack never hold raw logs.
- **Nothing to abuse.** Even if a log line fools the model, the agent has only read tools scoped to this incident, and the supervisor validates what it returns.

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
- Lines read per investigation, and queries cut off by the row limit.
- Log text flagged as possible injected instructions.
- How often its finding supported the cause confirmed in the postmortem.
