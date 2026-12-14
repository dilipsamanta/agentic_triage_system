# 4. Tool gateway and permissions

## Why permissions are enforced outside the model

- A prompt is advice, not a control. Alert text, log lines and pod annotations can contain injected instructions, and a model can simply be wrong.
- A rule in code behaves the same whatever the model says.
- Every allow or deny decision can be logged to the incident record.
- One place to change a permission, instead of editing several prompts.
- The agent never holds credentials. The gateway uses short-lived credentials on its behalf.

## One gateway for all communication

**agentgateway is the only gateway in the system, for internal and external traffic alike.** Every connection between two components, and every connection to or from the outside world, passes through it. No component talks to another directly.

| Traffic | Examples | Protocol and route type |
|---|---|---|
| External, inbound | Alertmanager to Intake, Slack button clicks to the approval endpoint | HTTPS, HTTP routes |
| External, outbound | Intake to OpenAI embeddings, agents to the LLM provider, Notifier to the Slack API and the paging tool | HTTPS. Model calls use agentgateway's OpenAI-compatible LLM routes. |
| Agent to agent | Supervisor to the specialists, critic and Verify | A2A (Agent-to-Agent protocol) |
| Agent to tool | Specialists, Verify and the Executor to the telemetry stores, Kubernetes API, deploy history and runbook steps | MCP |
| Service to data store | Intake, graph workers, the approval endpoint and the Notifier to Postgres and Redis | TCP routes |
| Telemetry | Every component to the OTel Collector | OTLP over HTTP or gRPC |

What this gives:

- **One place to see and control every call.** Identity, allow rules, rate limits and audit apply the same way to an LLM call, a tool call, an agent call or a database connection.
- **Agents cannot reach each other except through the gateway.** The gateway allows A2A calls only from the supervisor to an agent, never from one agent to another, which enforces the supervisor pattern ([graph-workers/supervisor-pattern.md](graph-workers/supervisor-pattern.md)).
- **Outside credentials stay in one place.** Where agentgateway supports it, it holds the LLM and other outbound API keys, so services never see them.

What it costs:

- **One extra hop** on every call.
- **The gateway is critical.** If it is down, the whole system stops. Run it with several replicas across nodes ([doc 05](05-failure-handling-and-loops.md)).
- **TCP routes are layer 4.** For Postgres and Redis the gateway can allow or deny a caller by identity and log the connection, but it cannot see individual queries. Database permissions still matter.

Two things cannot go through the gateway: agentgateway's own telemetry, and the platform alert that pages a human when agentgateway itself is down. Kubernetes control-plane traffic (API server for pod scheduling, DNS, image pulls) is platform plumbing, not application communication, and is also outside it.

## What the gateway checks on a tool call

The gateway is not the user-facing API gateway of the business applications. For tool calls, agents never talk to Kubernetes, the telemetry stores or the deploy system directly.

On every call it checks:

1. **Identity.** Which agent is calling, for which incident ID.
2. **Role.** Is this tool allowed for this agent? The Logs agent can read logs and cannot touch the Executor.
3. **Scope.** Only the affected namespace and service, with time-range and row limits.
4. **Writes.** Only with a valid approval token from the Human gate for that exact action, within its expiry window.
5. **Audit.** Every call, allowed or denied, is logged to the incident record.

## Permission matrix

| Actor | Tools | Access | Scope |
|---|---|---|---|
| Traces agent | Trace store queries | Read-only | Affected service, incident time window |
| Metrics agent | Metrics store queries | Read-only | Affected service, incident time window |
| Logs agent | Log store queries | Read-only | Affected namespace and service, row and time limits |
| Kubernetes agent | Kubernetes API (get, list, events) | Read-only ServiceAccount, no access to Secrets | Affected namespace |
| Change agent | Deploy history (GitOps, Helm, config, flags) | Read-only | Affected service, last 2 hours |
| Critic | None | Reads the incident record only | Incident |
| Supervisor | Incident record | Only writer | Incident |
| Executor | Pre-approved runbook steps: rollback, scale, restart | Write, only after approval | One namespace, no shell, no `exec` |
| Notifier | Slack Web API, paging tool | Post and edit messages, send pages | Incident channel |
| Supervisor (graph workers) | A2A calls to the specialists, critic and Verify | Call only | Incident |
| Any agent | A2A calls to another agent | Denied | None |

The approval token names the exact action, the incident and an expiry (assumed 15 minutes).

## Defence in depth

The gateway is not the only layer.

- **Kubernetes RBAC.** Per-agent ServiceAccounts with the least verbs. The Kubernetes agent is read-only with no Secrets access.
- **Network policy** (for example Istio authorization or Kubernetes NetworkPolicy). Every pod in the system can reach only agentgateway, and every backend (agents, tools, Postgres, Redis, Intake) accepts traffic only from agentgateway, so a bypass is not possible by accident.
- **Per-agent identity.** Each agent runs as its own service with its own ServiceAccount, so the gateway knows exactly which agent is calling.
- **Backend credentials.** Read-only credentials for telemetry stores, held by the gateway.
- **Short-lived, per-incident credentials** wherever the backend supports it.
- **Tool output is data, never instructions.** Anything returned from a tool is untrusted input to the model.

## Chosen gateway: agentgateway

The gateway is **agentgateway from Solo.io**, used for all traffic (see above): an open source MCP and agent gateway built on Envoy, Istio, Cilium and Gateway API foundations. It authenticates and authorizes MCP tool calls and keeps audit logs. It also routes A2A agent traffic, LLM calls through an OpenAI-compatible API, plain HTTP, and TCP (it supports Gateway API HTTP, gRPC, TCP and TLS routes), which is what lets it carry every connection in this system. It is hosted under a Linux Foundation project. Check each feature against the version you deploy, because the project moves quickly.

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
3. One small custom piece: verify that a write call carries a valid Human-gate approval for that exact action. This can live in the Executor service or as a custom policy, because no gateway knows your approval flow.

## References

- Envoy AI Gateway MCP: https://aigateway.envoyproxy.io/docs/capabilities/mcp/
- agentgateway (Solo.io): https://www.solo.io/discover/mcp-gateway
- agentgateway documentation (A2A, MCP, LLM and TCP routes): https://agentgateway.dev/docs/kubernetes/latest/
- Cerbos with agentgateway: https://cerbos.dev/blog/governing-ai-agents-at-the-gateway-with-cerbos-and-agentgateway
- Red Hat, MCP gateway authentication and authorization: https://developers.redhat.com/articles/2025/12/12/advanced-authentication-authorization-mcp-gateway
