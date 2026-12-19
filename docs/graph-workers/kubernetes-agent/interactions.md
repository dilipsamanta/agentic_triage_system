# Kubernetes agent interactions

Each section covers one component the Kubernetes agent talks to: the direction, what is exchanged, and what happens when it fails. Items marked **Proposed** are design suggestions that the other docs do not settle yet.

The Kubernetes agent is one of the five specialists. It is an agent service: the supervisor calls it over A2A through **agentgateway internal**, its read-only tool calls go back through **agentgateway internal** over MCP, and its model calls go out through **agentgateway egress**. It has no route to Postgres or Redis, and it never calls another agent ([supervisor pattern](../supervisor-pattern.md#the-contract-between-supervisor-and-workers)).

## One investigation, from the agent's point of view

```mermaid
sequenceDiagram
  participant S as Supervisor (graph worker)
  participant AI as agentgateway internal
  participant A as Kubernetes agent
  participant T as Kubernetes API (read-only)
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
| What goes back | One typed finding: summary, evidence with the query behind each item, what it supports or weakens, confidence, and what it could not check ([supervisor pattern](../supervisor-pattern.md#the-contract-between-supervisor-and-workers)). Example from [doc 08](../../08-example-crash-looping-pod.md): "OOMKilled 6 times, memory limit 256Mi". |
| State | None. It keeps nothing between tasks, so one Kubernetes agent service serves every graph worker pod. |

**When it goes wrong**

- **Agent down or slow:** the A2A call fails or times out. The supervisor records "Kubernetes: not checked" and the other specialists still report ([supervisor](../supervisor/interactions.md#5-specialists-through-agentgateway-internal)).
- **Malformed finding:** one repair attempt, then the supervisor records it as failed.

## 2. Tools, through agentgateway internal

| Tool | What it returns |
|---|---|
| Get and list | Pods, containers' status and last termination reason, Deployments, ReplicaSets, HorizontalPodAutoscalers, PodDisruptionBudgets |
| Events | Events for the affected objects: probe failures, evictions, image pulls, scheduling, OOM kills |
| Node of the pod | **Proposed:** read-only access to the one node a pod runs on, for memory or disk pressure |

| | |
|---|---|
| Direction | Outbound MCP, read-only. No write tools exist for this agent. |
| Scope | The affected namespace only ([doc 04](../../04-tool-gateway-and-permissions.md#permission-matrix)). No Secrets, no ConfigMap contents, no `exec`, no logs (the Logs agent covers those). |
| Who enforces scope | Three layers, none of them the model ([doc 04](../../04-tool-gateway-and-permissions.md#how-tool-calls-are-scoped)). **agentgateway internal**: only this agent's identity may reach its tool route, and only the listed tools. **The MCP server**: every tool takes the namespace, and any namespace outside the allowed list is refused. **Kubernetes RBAC**: the MCP server's ServiceAccount holds a read-only role bound only in the allowed namespaces. The gateway cannot check the namespace itself, because agentgateway does not see a tool call's arguments when it authorizes it. |
| Backend | The cluster's Kubernetes API, through a small read-only Kubernetes MCP server of our own ([decision 19](../../09-decisions-and-tradeoffs.md)) that holds the read-only ServiceAccount. The agent never holds Kubernetes credentials. |
| Built first (**Proposed**) | Five tools: list pods (status, restarts, current state, last termination reason and exit code, requests and limits), list events (newest 40, with a note that events expire), get a Deployment, list its 5 newest ReplicaSets, list HorizontalPodAutoscalers. Each returns a short summary, never a whole object, so nothing that could hold a credential (environment variables, annotations) reaches the model. PodDisruptionBudgets and node access are not built yet. |

**When it goes wrong**

- **Kubernetes API slow or rate-limited:** the agent answers with what it has. The MCP server keeps its own request rate low so triage cannot load the API server.
- **Call denied by the gateway:** recorded as a denied call and listed under "could not check".
- **Same call twice in a row:** blocked and counted as a repeat ([doc 05](../../05-failure-handling-and-loops.md#loops-and-caps)).

## 3. What it looks for

- **Why containers exit.** Last termination reason and exit code: `OOMKilled`, error exit, or killed by a failed liveness probe.
- **Restarts** and when they started.
- **Probes.** Readiness and liveness failures in events.
- **Scheduling.** Pods stuck in `Pending`, not enough CPU or memory, taints, evictions, node pressure.
- **Images.** `ImagePullBackOff` and wrong tags.
- **Rollouts.** A Deployment stuck mid-rollout, or a HorizontalPodAutoscaler at its maximum.
- **Limits.** The container's memory and CPU requests and limits, so the critic can compare them with what the Metrics agent saw.

What it reports as **could not check**, never as healthy:

- **Events expire.** Kubernetes keeps events for about an hour by default, so older events may be gone. The finding says so instead of reading "no events" as "nothing happened".
- **Other namespaces.** A problem in a shared dependency outside the namespace is out of scope.
- **Cluster-level problems** (control plane, networking) that do not show on the workload's objects.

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
- API calls per investigation, and calls refused by scope.
- Investigations where events had already expired.
- How often its finding supported the cause confirmed in the postmortem.
