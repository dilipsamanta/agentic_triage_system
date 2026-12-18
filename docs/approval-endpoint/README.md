# Approval endpoint

The approval endpoint is where a person's decision in Slack enters the system. When the on-call clicks Approve or Reject (later also Add hint, Pause, Take over or Close), Slack delivers the click to this endpoint over a Socket Mode connection the endpoint opened itself. It checks that the person may approve and that the action is still valid. Then it records the decision and hands it to the graph.

It is a small service in plain code, with no LLM. It is the only component that turns a click into a decision, and the only one that can make the approval token that lets the Executor change production.

**Built**, with Approve and Reject, in the code repo's `services/slack`, together with the Notifier. `make approve` records the same decision with the same code, without Slack.

The approval flow as the on-call sees it is described in [06. Slack and the human in the loop](../06-slack-and-human-in-the-loop.md#approval-back-in). This folder covers **what the endpoint talks to** and how.

| Document | What it covers |
|---|---|
| [interactions.md](interactions.md) | Each component the endpoint talks to: direction, what is exchanged, and what happens when it fails |

## Where the endpoint sits

```mermaid
flowchart LR
  AP["Approval endpoint"] -->|"1. Socket Mode: opens a WebSocket, out through egress"| EG{{"agentgateway egress"}}
  SL["Slack: button clicks"] -.->|"1. clicks, over that WebSocket"| AP
  AP <-->|"2. read approval request; write decision + resume job (direct, mTLS)"| PG[("Postgres: incident record, run_jobs")]
  AP -->|"5. private replies"| EG
  EG --> SLA["Slack Web API and Socket Mode"]
  AP -->|"8. OTLP, direct"| OT["OTel Collector"]
  PG -.->|"6. resume job"| GW["Graph workers: Command(resume=...)"]
  PG -.->|"decision event"| NT["Notifier: edits the approval card"]
  GW -.->|"4. Executor sends the approval token"| AI{{"agentgateway internal: verifies the token"}}
```

Solid arrows are the endpoint's own calls. Dotted arrows are what happens next without it: a worker resumes the graph, the Notifier updates Slack, and the internal gateway checks the token on the write.

## Summary of interactions

| # | Component | Direction | Why the endpoint needs it | Detail |
|---|---|---|---|---|
| 1 | Slack interactivity, over Socket Mode | An outbound WebSocket, through egress, that clicks arrive on | The only way a person's decision comes in | [Slack interactivity](interactions.md#1-slack-interactivity-over-socket-mode) |
| 2 | Postgres incident record and `run_jobs` | Read and write, direct over mTLS | Check the request against the record. Write the decision and a resume job in one transaction. | [Postgres](interactions.md#2-postgres-incident-record-and-run_jobs-read-and-write) |
| 3 | Approvers | Built: a fixed list. Later: the on-call group, through egress, cached | Only the on-call may approve | [Approvers](interactions.md#3-on-call-group-lookup) |
| 4 | Approval token | Made by the endpoint, checked by agentgateway internal | The Executor's write is allowed only with it | [Approval token](interactions.md#4-approval-token) |
| 5 | Slack Web API, through agentgateway egress | Outbound | Tell the clicker privately what happened. Later: open the hint modal. | [Slack Web API](interactions.md#5-slack-web-api-through-agentgateway-egress) |
| 6 | Graph workers | Indirect, through `run_jobs` | A paused graph holds no worker, so the decision waits as a job | [Graph workers](interactions.md#6-graph-workers-indirect-through-run_jobs) |
| 7 | Kubernetes | Platform | Runs it, holds its two secrets, limits its network | [Kubernetes](interactions.md#7-kubernetes) |
| 8 | OTel Collector | Outbound, direct | Accepted and refused clicks, forged requests, reply time | [OTel Collector](interactions.md#8-otel-collector) |

## What the endpoint does not talk to

- **Graph workers, agents and the Executor.** It never calls them. Decisions reach the graph only as events and jobs in Postgres.
- **Redis.** It never touches checkpoints. The worker that claims the resume job loads them.
- **Slack channel messages.** It posts nothing in the channel. The Notifier edits the approval card from the decision event, so everyone sees the same record.
- **Any LLM.** Every check is plain code, so no text in an alert or a hint can talk it into approving.
- **Production.** It can make an approval token, but it cannot run anything. Only the Executor can, and only with that token.

## Open questions

1. **How a decision reaches a paused graph.** Decided and built: a `resume` job in `run_jobs`, written in the same transaction as the decision ([interactions.md](interactions.md#2-postgres-incident-record-and-run_jobs-read-and-write)).
2. **Who makes the approval token.** Decided and built: the endpoint signs it (Ed25519) with a key only it holds, and the Executor and the runbook MCP server check it ([interactions.md](interactions.md#4-approval-token)).
3. **Source of the on-call group.** Built: a fixed approver list. Still open: a Slack user group, or an identity-provider group mapped to Slack users.
4. **Two people for risky actions?** Today one on-call approval is enough. Should some steps (for example a rollback in a critical namespace) need a second approver?
5. **Public URL or Socket Mode.** Decided and built: Socket Mode, through the egress gateway ([decision 30](../09-decisions-and-tradeoffs.md)). A public interactivity URL on the edge gateway stays possible later.
6. **How hints and pauses reach a running graph.** The proposal is that the supervisor reads new human events at each round, so a pause can take up to one round to take effect.
