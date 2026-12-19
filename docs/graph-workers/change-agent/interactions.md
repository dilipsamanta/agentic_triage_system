# Change agent interactions

Each section covers one component the Change agent talks to: the direction, what is exchanged, and what happens when it fails. Items marked **Proposed** are design suggestions that the other docs do not settle yet.

The Change agent is one of the five specialists. It is an agent service: the supervisor calls it over A2A through **agentgateway internal**, its read-only tool calls go back through **agentgateway internal** over MCP, and its model calls go out through **agentgateway egress**. It has no route to Postgres or Redis, and it never calls another agent ([supervisor pattern](../supervisor-pattern.md#the-contract-between-supervisor-and-workers)).

## One investigation, from the agent's point of view

```mermaid
sequenceDiagram
  participant S as Supervisor (graph worker)
  participant AI as agentgateway internal
  participant A as Change agent
  participant T as Change history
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
| What goes back | One typed finding: summary, evidence with the query behind each item, what it supports or weakens, confidence, and what it could not check ([supervisor pattern](../supervisor-pattern.md#the-contract-between-supervisor-and-workers)). Example from [doc 08](../../08-example-crash-looping-pod.md): "Deploy 3 minutes before the first restart". |
| State | None. It keeps nothing between tasks, so one Change agent service serves every graph worker pod. |

**When it goes wrong**

- **Agent down or slow:** the A2A call fails or times out. The supervisor records "Change: not checked" and the other specialists still report ([supervisor](../supervisor/interactions.md#5-specialists-through-agentgateway-internal)).
- **Malformed finding:** one repair attempt, then the supervisor records it as failed.

## 2. Tools, through agentgateway internal

| Tool | What it returns |
|---|---|
| Rollout history | Deployment revisions and when each rolled out, with what changed (image, resources, environment) |
| GitOps and Helm history | Argo CD or Flux syncs and Helm releases for the service, with the commit or chart version |
| Config and flag changes | Feature-flag flips and configuration changes, from those systems' audit logs |

| | |
|---|---|
| Direction | Outbound MCP, read-only. No write tools exist for this agent. |
| Scope | The incident's namespace, by default the last 2 hours, at most 26 hours back ([doc 04](../../04-tool-gateway-and-permissions.md#permission-matrix)). |
| Who enforces scope | The same three layers as every agent's tools, none of them the model ([doc 04](../../04-tool-gateway-and-permissions.md#how-tool-calls-are-scoped)): agentgateway internal lets only this agent's identity call its tools, and only those tools; its MCP server checks the namespace, service and time window on every call (including inside any query it writes); the backend's own permissions hold only what is allowed. The gateway cannot check the scope itself, because agentgateway does not see a tool call's arguments. |
| Backend | Built first: Kubernetes rollout history, read through a small read-only MCP server of our own ([decisions 19 and 23](../../09-decisions-and-tradeoffs.md)). Each Deployment keeps its recent pod templates as ReplicaSets, numbered by revision, with the time each was created; the server diffs them. GitOps (Argo CD, Flux), Helm release history and feature flags: not built yet; their markers on a Deployment are read, so the finding says who manages it. |

**How a call is scoped.** The server's ServiceAccount may only get and list Deployments and ReplicaSets, bound in each allowed namespace only: no pods, Secrets or ConfigMaps. It refuses other namespaces, odd names and more than 26 hours back. Environment values whose names look secret are returned only as a short fingerprint, so a change shows without the value. Every answer lists what it cannot see.

| Tool (built first) | Returns |
|---|---|
| List changes | Rollouts in the namespace since a time, oldest first: Deployment, revision, time, change-cause, and what changed against the revision before |
| Get rollout | Current revision, replicas ready, rollout conditions, kept revisions, the previous revision to roll back to, and whether Argo CD, Flux or Helm manages the Deployment |
| Diff revisions | The pod template's changes between two revisions: images, command, environment, resources, probes, ports, labels, service account, node selector, volumes |

**When it goes wrong**

- **A change source is unreachable:** the agent lists it under "could not check". A missing deploy history is a serious gap, because recent changes are the most common cause.
- **Call denied by the gateway:** recorded as a denied call and listed under "could not check".
- **Same call twice in a row:** blocked and counted as a repeat ([doc 05](../../05-failure-handling-and-loops.md#loops-and-caps)).

## 3. What it looks for

- **What changed, in time order,** up to the first symptom.
- **What a deploy changed.** New image tag, changed memory or CPU limits, new environment values.
- **Flags and config** flipped in the window.
- **Failed or partial syncs** in the GitOps tool.
- **Facts the Executor needs.** Whether the Deployment is managed by Argo CD or Flux, and whether a previous revision exists to roll back to ([executor](../../executor/interactions.md#4-step-catalog)).

What it reports as **could not check**, never as healthy:

- **Changes outside tracked systems.** A manual `kubectl edit` or a change in a system the agent cannot read.
- **Dependencies.** A change in another team's service that this one calls is out of scope unless the incident's scope includes it.
- **Timing is not cause.** A change just before the symptom is a lead, not proof. The finding reports the timing and what changed, and the critic weighs it against the other findings.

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
- Change sources queried per investigation, and sources that failed.
- How often the top-ranked cause was a change this agent found.
- How often its finding supported the cause confirmed in the postmortem.
