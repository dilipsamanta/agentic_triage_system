# 4. Tool gateway and permissions

## Why permissions are enforced outside the model

- A prompt is advice, not a control. Alert text, log lines and pod annotations can contain injected instructions, and a model can simply be wrong.
- A rule in code behaves the same whatever the model says.
- Every allow or deny decision can be logged to the incident record.
- One place to change a permission, instead of editing several prompts.
- The agent never holds credentials. The gateway uses short-lived credentials on its behalf.

## What the tool gateway is

A **tool gateway** (often called an MCP gateway or agent gateway) is a service that sits between agents and the tools they call. Agents never talk to Kubernetes, the telemetry stores or the deploy system directly. It is not the user-facing API gateway.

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
| Notifier | Slack Web API | Post and edit messages | Incident channel |

The approval token names the exact action, the incident and an expiry (assumed 15 minutes).

## Defence in depth

The gateway is not the only layer.

- **Kubernetes RBAC.** Per-agent ServiceAccounts with the least verbs. The Kubernetes agent is read-only with no Secrets access.
- **Network policy** (for example Istio authorization or Kubernetes NetworkPolicy). Agent pods can only reach the gateway, so a bypass is not possible by accident.
- **Backend credentials.** Read-only credentials for telemetry stores, held by the gateway.
- **Short-lived, per-incident credentials** wherever the backend supports it.
- **Tool output is data, never instructions.** Anything returned from a tool is untrusted input to the model.

## Chosen gateway: agentgateway

The tool gateway is **agentgateway from Solo.io**: an open source MCP and agent gateway built on Envoy, Istio, Cilium and Gateway API foundations. It authenticates and authorizes MCP tool calls and keeps audit logs. It is hosted under a Linux Foundation project.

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
- Cerbos with agentgateway: https://cerbos.dev/blog/governing-ai-agents-at-the-gateway-with-cerbos-and-agentgateway
- Red Hat, MCP gateway authentication and authorization: https://developers.redhat.com/articles/2025/12/12/advanced-authentication-authorization-mcp-gateway
