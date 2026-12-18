# 4. Tool gateway and permissions

## Why permissions are enforced outside the model

- A prompt is advice, not a control. Alert text, log lines and pod annotations can contain injected instructions, and a model can simply be wrong.
- A rule in code behaves the same whatever the model says.
- Every allow or deny decision can be logged to the incident record.
- One place to change a permission, instead of editing several prompts.
- The agent never holds credentials. The gateway uses short-lived credentials on its behalf.

## One gateway product, three deployments

**agentgateway is the only gateway product in the system, and every interaction goes through it:** agent to agent, agent to tool, every model call, and all traffic to and from the outside world. No agent or service calls another agent, a tool or an outside service directly.

It runs as **three separate deployments that share one set of policies**, so a fault in one does not stop the others:

| Deployment | Traffic | Protocol and route type |
|---|---|---|
| **Edge** (inbound) | Alertmanager to Intake. (Slack clicks would come here with a public interactivity URL; built with Socket Mode instead, they arrive over egress.) | HTTPS, HTTP routes |
| **Internal** | Supervisor to the specialists, critic and Verify. Specialists, Verify and the Executor to the telemetry stores, Kubernetes API, deploy history and runbook steps. | A2A (Agent-to-Agent protocol) and MCP |
| **Egress** (outbound) | Intake to OpenAI embeddings, the supervisor and agents to the LLM provider, the Notifier and approval endpoint to the Slack API, and the approval endpoint's Socket Mode WebSocket | HTTPS and WebSocket. Model calls use agentgateway's OpenAI-compatible LLM routes. |

The three deployments run the same agentgateway version, take their routes and rules from one config repository, and ask the same policy engine. They differ only in which routes each one serves.

### What does not go through agentgateway

| Connection | How it is protected instead | Why it is kept off the gateway |
|---|---|---|
| Services to **Postgres** and **Redis** | Mutual TLS from the service mesh, network policy that admits only the named callers, and a separate database or Redis user per service with the least rights | A gateway TCP route only sees connections, not queries, so it adds little control. It would put the gateway on the most critical path: claiming jobs, saving checkpoints and writing the record. |
| Every component to the **OTel Collector** | Mutual TLS and network policy | Telemetry must keep flowing when a gateway is broken, so the gateway's failure can be seen. |
| **Alertmanager to the paging tool** for critical alerts, and the alert on agentgateway itself | Alertmanager's own configuration | Paging a human must never depend on agentgateway or on this system. |
| Kubernetes control-plane traffic (API server for scheduling, DNS, image pulls) | Platform controls | Platform plumbing, not application communication. |

The rule behind this table: **nothing a human needs to get paged depends on agentgateway.** The triage system is an assistant, not the pager.

What this gives:

- **One place to see and control every interaction.** Identity, allow rules, rate limits and audit apply the same way to an LLM call, a tool call and an agent call.
- **Agents cannot reach each other except through the internal gateway.** It allows A2A calls only from the supervisor to an agent, never from one agent to another, which enforces the supervisor pattern ([graph-workers/supervisor-pattern.md](graph-workers/supervisor-pattern.md)).
- **Outside credentials stay in one place.** The LLM and other outbound API keys are Kubernetes Secrets that only the egress gateway's pods mount, so services never see them ([details](#what-agentgateway-egress-allows-and-where-its-credentials-live)).
- **Smaller failures.** A flood of webhooks on the edge cannot slow down agent and tool calls on the internal gateway, and a bad egress route does not stop jobs, checkpoints or the incident record.

What it costs:

- **One extra hop** on every agent, tool and model call.
- **Three deployments to run** instead of one. One config repository and one policy engine keep them consistent.
- **Two ways of protecting traffic:** gateway policy for interactions, and the mesh and network policy for data stores and telemetry.

### Keeping the gateway from stopping the system

More replicas protect against a pod, node or zone failing. They do not protect against a fault that hits every replica at once: a bad config push, a bug in a new version, an expired certificate, or a policy engine that is down while the gateway fails closed. So each deployment gets both kinds of protection:

- **Replicas and placement.** At least 3 replicas per deployment, spread across zones, with a PodDisruptionBudget, autoscaling and health checks.
- **Safe changes.** Routes and policies are validated in CI. A change goes to one deployment first (usually egress, the least critical), then the others. The last known-good config is kept ready to restore with one command.
- **Certificates.** Expiry is monitored and alerts well before the date.
- **An independent alarm.** Alertmanager has a rule on each gateway deployment's health that pages a human directly ([doc 05](05-failure-handling-and-loops.md)).
- **Seeing what a gateway runs.** Each deployment's admin UI shows its routes, policies and backends, which helps when a call is refused. It listens only inside each pod, so no other pod can reach it; an engineer opens it with a port-forward. agentgateway shows every key as `<redacted>`, and the config comes from a read-only mount, so nothing changed in the UI sticks ([decision 27](09-decisions-and-tradeoffs.md)).

## What the gateway checks on a tool call

The gateway is not the user-facing API gateway of the business applications. For tool calls, agents never talk to Kubernetes, the telemetry stores or the deploy system directly.

On every call it checks:

1. **Identity.** Which agent is calling, for which incident ID.
2. **Role.** Is this tool allowed for this agent? The Logs agent can read logs and cannot touch the Executor.
3. **Scope.** Only the affected namespace and service, with time-range and row limits. agentgateway cannot check this one itself: it does not see a tool call's arguments when it authorizes the call, so each tool's MCP server checks scope, with the backend's own permissions under it ([how](#how-tool-calls-are-scoped)).
4. **Writes.** Only with a valid approval token from the Human gate for that exact action, within its expiry window.
5. **Audit.** Every call, allowed or denied, is logged to the incident record.

### How agentgateway internal knows who is calling

**Decided, and tested on a local cluster.** Every caller sends its own Kubernetes ServiceAccount token. No service holds a shared secret, and no model sees or picks an identity.

```mermaid
sequenceDiagram
  participant K as kubelet
  participant W as Caller pod (graph worker)
  participant G as agentgateway internal
  participant A as Agent
  K->>W: mounts a token for audience "agentgateway-internal", renewed hourly
  W->>G: /a2a/{agent}/..., Bearer: token
  G->>G: signature (cluster's public keys), issuer, audience, expiry
  G->>G: caller = token's sub, e.g. system:serviceaccount:triage:graph-worker
  G->>G: is this caller allowed on this route?
  G->>A: task (prefix /a2a/{agent} removed)
  G->>G: access log line names the caller
```

| Token | Result |
|---|---|
| None, bad signature or expired | 401 |
| Made for the Kubernetes API (the default audience) | 401. A stolen API token is no use at the gateway, and a gateway token is no use against the API |
| Valid, but the caller is not allowed on the route | 403. For example an agent calling another agent |
| The graph worker's, on an agent route | Passed on |

| | |
|---|---|
| Routes | One per agent: `/a2a/traces`, `/a2a/metrics`, `/a2a/logs`, `/a2a/kubernetes`, `/a2a/change`, `/a2a/critic`, `/a2a/verify`. Any other path gets 404 |
| Rules | agentgateway's own CEL rules on each route, for example "the caller is the graph worker". A policy engine can replace them later ([open questions](10-assumptions-and-open-questions.md#open-questions)) |
| Signing keys | The gateway checks tokens against the cluster's public signing keys. In production it fetches them from the API server's key endpoint, so a key rotation needs no change |
| Who can make a token | Anyone allowed to create tokens for a ServiceAccount can act as it. Only cluster admins hold that right |
| Network | Only pods labelled as gateway clients may connect, and the gateway may reach only the agent services and DNS. The network decides who can connect; the token decides what each may do |
| Per route | The A2A marker (agent cards point back through the gateway), a rate limit and a 120 second timeout for one agent's round |

### What agentgateway egress allows, and where its credentials live

**Decided, and tested on a local cluster.** Egress identifies callers the same way, with a token made for the audience `agentgateway-egress`. A token for the internal gateway or the Kubernetes API is refused there, and an egress token is refused at internal.

| Route | Goes to | Allowed callers | Model |
|---|---|---|---|
| Embeddings | OpenAI | Intake only | Always `text-embedding-3-small` |
| Chat completions (`/v1/chat/completions`) | OpenAI | The critic and Verify | The route for the strongest model (`gpt-5.5` today, still to choose), set by the gateway |
| Responses API, mid (`/mid/v1/responses`) | OpenAI | The five specialists | A mid-tier model (`gpt-6.2-sol`), set by the gateway. The Responses API, because this reasoning model calls tools only there ([decision 29](09-decisions-and-tradeoffs.md)) |
| Chat completions, small (`/small/v1/chat/completions`) | OpenAI | The graph workers only (the supervisor's plan) | A small model (`gpt-6-luna`), set by the gateway |
| Slack Web API (`/slack/api/<method>`) | `slack.com/api`, with the bot token | The Notifier and the approval endpoint | |
| Slack Socket Mode (`/slack/apps/connections.open`, `/slack/socket/`) | `apps.connections.open` with the app-level token, then the WebSocket to `wss-primary.slack.com` | The approval endpoint only | The caller's token is removed before the WebSocket reaches Slack. Pinned to HTTP/1.1 toward Slack, since the WebSocket upgrade needs it ([decision 30](09-decisions-and-tradeoffs.md)) |

**The gateway sets the model**, whatever the caller asks for, so a caller, or a model's output, cannot switch to a more expensive model. Each caller is allowed on one chat route only (any other gets 403), so no caller can move to another model ([decision 25](09-decisions-and-tradeoffs.md); tested: the access log shows the model each call was sent with). Each service names its route in one setting, `AGENTGATEWAY_EGRESS_CHAT_PATH`. Each route has its own rate limit and timeout, and every call is logged against the caller.

**Credentials come from Kubernetes Secrets in the gateway's own namespace**: one for the OpenAI key, one for the Slack bot token and one for Slack's app-level token (Socket Mode). Only the gateway pods mount them, as files, and the gateway adds them to the outgoing call. A pod can only mount Secrets from its own namespace, so no service can read them, and a service that is compromised cannot leak a key it never had. In production the Secrets are filled from the secret manager (for example with External Secrets) and rotated there; the gateway pods restart to pick up a new value.

**Only the egress gateway reaches the internet.** Its network policy allows HTTPS to public addresses only, not the cluster's private ranges. Every other pod's network policy leaves it no route out except through egress.

Still open: the token names the workload, not the incident. The incident ID travels in the A2A task and is logged, but is not yet bound to the tool calls ([below](#how-tool-calls-are-scoped)).

### How tool calls are scoped

Each agent's tools sit behind their own route on agentgateway internal (`/mcp/kubernetes`, `/mcp/metrics`, and one per agent as the others are built), in front of a small read-only MCP server of our own ([decision 19](09-decisions-and-tradeoffs.md)). Scope is enforced in three layers, and the model can widen none of them:

| Layer | What it enforces |
|---|---|
| agentgateway internal | Only the owning agent's identity reaches its tool route; another agent, or the graph worker, gets 403. A rule names the agent's tools, so any other tool is hidden from its tool list and refused. Verify is the one other caller: it may use the Metrics route's `query` tool and the Kubernetes route's `list_pods` tool, and no others. Rate limit and timeout per route. Every call is logged with the caller |
| The MCP server | Every tool takes the namespace, and any namespace outside the allowed list is refused. The server holds the backend credential, not the agent. Results are short summaries with caps, never raw objects |
| The backend | Kubernetes: the MCP server's ServiceAccount holds a read-only role bound only in the allowed namespaces, with no Secrets, ConfigMaps, logs or `exec`. Metrics, traces and logs: Prometheus, Jaeger and Loki keep only the allowed namespaces' data. Changes: the MCP server's ServiceAccount may only get and list Deployments and ReplicaSets, in the allowed namespaces |

**Why the gateway does not check the namespace.** agentgateway v1.8.1 offers `mcp.tool.arguments` to its authorization rules, but does not fill it in when it authorizes a call: tested on minikube, any rule that reads the arguments hid every tool or refused every call. A rule on the tool's name works. So the gateway decides who may call which tool, and the MCP server, which sees the arguments, decides on what. Whether the policy engine ([doc 10](10-assumptions-and-open-questions.md), question 5) can see the arguments is part of that open choice.

**Free-form queries.** Where the agent writes the query itself (PromQL for metrics), a namespace argument is not enough: the query could name another namespace. The Metrics MCP server has Prometheus parse each query and refuses it unless every series selector matches the call's namespace exactly and nothing reaches back more than 26 hours ([Metrics agent](graph-workers/metrics-agent/interactions.md#2-tools-through-agentgateway-internal)).

**Searches the server builds.** Where the agent only fills in fields (service, operation, filters), the server builds the query and adds the namespace itself. The Traces MCP server adds `k8s.namespace.name=<namespace>` to every Jaeger search and removes any span from another namespace from what it returns, even inside one trace ([Traces agent](graph-workers/traces-agent/interactions.md#2-tools-through-agentgateway-internal)). The Logs MCP server builds every LogQL query with the namespace first, accepts only plain names in the selector and escaped strings for free text, and drops any line from another namespace ([Logs agent](graph-workers/logs-agent/interactions.md#2-tools-through-agentgateway-internal)).

**Still open:** the allowed list is the set of namespaces this system triages, not the one incident's namespace, so an agent working on an incident in one allowed namespace could read another. Binding each call to the incident's own namespace needs the incident in the call, checked against the task the supervisor sent ([doc 10](10-assumptions-and-open-questions.md), question 13).

## Permission matrix

| Actor | Tools | Access | Scope |
|---|---|---|---|
| Traces agent | Trace store searches (Jaeger, through the Traces MCP server) | Read-only, no credentials | Allowed namespace, added to every search and checked on every span; at most 26 hours back |
| Metrics agent | Metrics store queries (PromQL, through the Metrics MCP server) | Read-only, no credentials | Allowed namespace, checked in every selector; at most 26 hours back |
| Logs agent | Log store queries (Loki, built by the Logs MCP server) | Read-only, no credentials | Allowed namespace, first in every query and checked on every line; 200 lines, 26 hours back, 6 hours wide; lines redacted |
| Kubernetes agent | Kubernetes API (get, list, events), through the Kubernetes MCP server | The MCP server's read-only ServiceAccount, no access to Secrets; the agent has none | Allowed namespace, checked by the MCP server and RBAC |
| Change agent | Deploy history: Kubernetes rollouts (built); GitOps, Helm, config, flags (later) | Read-only: get and list Deployments and ReplicaSets | Allowed namespace, last 2 hours by default, at most 26; secret-looking values hidden |
| Critic | None (LLM route only) | Gets the findings in the A2A task. No database or telemetry access. | Incident |
| Verify | Metrics store queries (`query`, through the Metrics MCP server) and Kubernetes pods (`list_pods`, through the Kubernetes MCP server) | Read-only, no credentials | Allowed namespace, checked by each MCP server; Verify builds each query from the incident's service |
| Supervisor | Incident record | Only writer | Incident |
| Executor | Pre-approved runbook steps: rollback, scale, restart | Write, only after approval | One namespace, no shell, no `exec` |
| Notifier | Slack Web API | Post and edit messages | The incidents channel |
| Approval endpoint | Slack Socket Mode and `chat.postEphemeral` | Receive clicks, reply privately to the clicker | The approver list |
| Supervisor (graph workers) | A2A calls to the specialists, critic and Verify | Call only | Incident |
| Any agent | A2A calls to another agent | Denied | None |

The approval token names the exact action, the incident and an expiry (assumed 15 minutes).

## Defence in depth

The gateway is not the only layer.

- **Kubernetes RBAC.** Per-agent ServiceAccounts with the least verbs. The Kubernetes agent is read-only with no Secrets access.
- **Network policy** (for example Istio authorization or Kubernetes NetworkPolicy). Agents, tools, Intake and the approval endpoint accept traffic only from the matching agentgateway deployment, and pods can reach outside services only through the egress gateway, so a bypass is not possible by accident. Postgres, Redis and the OTel Collector accept traffic only from the named services.
- **Per-agent identity.** Each agent runs as its own service with its own ServiceAccount, so the gateway knows exactly which agent is calling. Its token is made only for the gateway ([how](#how-agentgateway-internal-knows-who-is-calling)).
- **Backend credentials.** Read-only credentials for each tool's backend, held by its MCP server behind the gateway, never by an agent.
- **Short-lived, per-incident credentials** wherever the backend supports it.
- **Tool output is data, never instructions.** Anything returned from a tool is untrusted input to the model.

## Chosen gateway: agentgateway

The gateway is **agentgateway from Solo.io**, run as the three deployments above: an open source MCP and agent gateway built on Envoy, Istio, Cilium and Gateway API foundations. It authenticates and authorizes MCP tool calls and keeps audit logs. It also routes A2A agent traffic, LLM calls through an OpenAI-compatible API, and plain HTTP, which is what lets it carry every interaction in this system. It is hosted under a Linux Foundation project. Check each feature against the version you deploy, because the project moves quickly.

## Other software

This space is moving quickly. Check the maturity of each piece before relying on it.

| Option | Role | Notes |
|---|---|---|
| OPA (Open Policy Agent) | Policy engine candidate | Can read tool permissions from JWT claims. |
| Cerbos | Policy engine candidate | Plugs into agentgateway over Envoy `ext_authz`. Can be set to fail closed so a gateway that cannot reach the policy engine denies. |
| Envoy AI Gateway | Gateway, not chosen | MCP support that aggregates MCP servers behind one endpoint. Access control with JWT scopes and claims and per-tool rules. |
| Docker MCP Gateway | Local development only | Runs as a local process with no inbound authentication, so it is not enough for production here. |
| Custom thin service | Not used for the gateway | You would rebuild identity, policy and audit. Use only for the approval check below. |

### Recommended split

1. agentgateway for identity, per-agent tool allowlists, scoping and audit logs.
2. A policy engine (OPA or Cerbos, not decided) for the rules.
3. One small custom piece: verify that a write call carries a valid Human-gate approval for that exact action, because no gateway knows your approval flow. **Built** ([decision 28](09-decisions-and-tradeoffs.md)): the Executor checks it, and the runbook MCP server checks it again on every write, since agentgateway does not see a tool call's arguments.

## References

- Envoy AI Gateway MCP: https://aigateway.envoyproxy.io/docs/capabilities/mcp/
- agentgateway (Solo.io): https://www.solo.io/discover/mcp-gateway
- agentgateway documentation (A2A, MCP and LLM routes): https://agentgateway.dev/docs/kubernetes/latest/
- Cerbos with agentgateway: https://cerbos.dev/blog/governing-ai-agents-at-the-gateway-with-cerbos-and-agentgateway
- Red Hat, MCP gateway authentication and authorization: https://developers.redhat.com/articles/2025/12/12/advanced-authentication-authorization-mcp-gateway
