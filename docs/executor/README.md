# Executor

The Executor is the only part of the system that changes production. After the on-call approves one exact action in Slack, it runs that one runbook step (restart, scale or rollback) in one namespace, and hands the result to Verify.

It is plain code, not an LLM, and it runs as a node inside the graph worker pod. It never chooses what to do: it runs exactly what a human approved, or refuses.

How it fits into the graph is described in [02. Architecture](../02-architecture.md) and [05. Failure handling and loops](../05-failure-handling-and-loops.md). This folder covers **what the Executor talks to** and how.

| Document | What it covers |
|---|---|
| [interactions.md](interactions.md) | Each component the Executor talks to: direction, what is exchanged, and what happens when it fails |

## Where the Executor sits

```mermaid
flowchart LR
  AP["Approval endpoint"] -.->|"approved event + token, as a resume job"| W
  subgraph W["Graph worker pod"]
    X["Executor node"]
    C["Supervisor commit path"]
  end
  X -->|"1. action started, action executed"| C
  C -->|"direct, mTLS"| PG[("Postgres: incident record")]
  X -->|"3. MCP write + token, MCP reads"| AI{{"agentgateway internal: token, identity, scope, kill switch"}}
  AI --> RS["Runbook MCP server"]
  RS -->|"narrow RBAC: patch Deployments"| K["Kubernetes API"]
  X -.->|"5. checks"| KS["Kill switch flag"]
  X -->|"7. result"| V["Verify"]
```

Solid arrows are calls. Dotted arrows are how the approval reaches the Executor and the flag it checks. The Executor holds no Kubernetes credentials: the runbook MCP server does.

## Summary of interactions

| # | Component | Direction | Why the Executor needs it | Detail |
|---|---|---|---|---|
| 1 | Graph worker | Inside the same pod | Receives the approved action and token. Returns its events to the one commit path. | [Graph worker](interactions.md#1-graph-worker-input-and-output) |
| 2 | Its own checks | Plain code | Token, kill switch, incident open, step in catalog, target unchanged, not already run | [Checks](interactions.md#2-checks-before-the-write) |
| 3 | agentgateway internal and the runbook MCP server | Outbound MCP | The only way to change anything, and only with the token | [Gateway and runbook server](interactions.md#3-agentgateway-internal-and-the-runbook-mcp-server) |
| 4 | Step catalog | Fixed in code | The only steps that exist, each with bounds and an undo | [Step catalog](interactions.md#4-step-catalog) |
| 5 | Kill switch | Read | Stops every write at once | [Kill switch](interactions.md#5-kill-switch) |
| 6 | Rollout status | Outbound MCP read | Tell a failed rollout apart from a fix that did not help | [Waiting for the rollout](interactions.md#6-waiting-for-the-rollout) |
| 7 | Verify | Next node in the graph | Judges whether the symptom recovered | [Verify](interactions.md#7-verify-next-in-the-graph) |
| 8 | OTel Collector | Through the worker, direct | Steps, refusals, failed rollouts | [OTel Collector](interactions.md#8-otel-collector) |

## What the Executor does not do

- **Decide.** No LLM, no choice of step or parameters. A different action needs a new proposal and a new approval.
- **Hold credentials.** No Kubernetes, Git or cloud credentials. The runbook MCP server holds a narrow ServiceAccount.
- **Run anything outside the catalog.** No shell, no `exec`, no deletes, no Secrets, no database changes, one namespace, one step.
- **Undo on its own.** An undo is another production change, so it needs its own approval.
- **Talk to Slack, the approval endpoint or agents.** It learns of the approval through the graph, and its result reaches Slack as events through the Notifier.

## Open questions

1. **Runbook MCP server.** Decided and built ([decision 28](../09-decisions-and-tradeoffs.md)): a small separate service that holds the Kubernetes rights and checks the approval token itself ([interactions.md](interactions.md#3-agentgateway-internal-and-the-runbook-mcp-server)).
2. **First step catalog and bounds.** Restart only at first, built in `payments`, per [doc 10](../10-assumptions-and-open-questions.md#suggested-rollout). Scale limits per service, and which namespaces.
3. **GitOps-managed Deployments.** Rollback through Argo CD or Flux instead of the Kubernetes API, and who turns auto-sync back on ([interactions.md](interactions.md#4-step-catalog)).
4. **How the write path reads the kill switch.** Where it lives is decided: one row in Postgres that the Executor reads before every write ([interactions.md](interactions.md#5-kill-switch)). Still open: whether the runbook MCP server or the policy engine behind agentgateway internal reads it a second time on the call.
5. **Where runbooks live** and how a proposal names a catalog step ([doc 10](../10-assumptions-and-open-questions.md), question 8).
6. **Rollout wait time.** How long the Executor waits before calling a rollout failed (proposed 5 minutes).
