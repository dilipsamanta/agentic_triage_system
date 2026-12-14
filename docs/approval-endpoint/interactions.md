# Approval endpoint interactions

Each section covers one component the approval endpoint talks to: the direction, what is exchanged, and what happens when it fails. Items marked **Proposed** are design suggestions that the other docs do not settle yet.

Slack requests reach the endpoint only through the **agentgateway edge** deployment. Its few calls back to Slack leave through the **agentgateway egress** deployment, which holds the Slack token. It reads and writes Postgres directly over mutual TLS ([doc 04](../04-tool-gateway-and-permissions.md#one-gateway-product-three-deployments)).

## One approval, from the endpoint's point of view

```mermaid
sequenceDiagram
  participant S as Slack
  participant AG as agentgateway edge
  participant E as Approval endpoint
  participant PG as Postgres
  participant AE as agentgateway egress
  participant W as Graph worker

  S->>AG: button click (signed request)
  AG->>E: forward
  E->>E: check signature and timestamp
  E->>PG: read the "approval requested" event for this action ID
  E->>E: check on-call group, expiry, still undecided
  E->>PG: one transaction: "approved" event (with approval token) + resume job
  E-->>S: HTTP 200 within 3 seconds
  PG-->>W: resume job claimed (SKIP LOCKED)
  W->>W: Command(resume=...) with the decision
  Note over E,AE: on a refusal only: chat.postEphemeral to the clicker, through egress
```

The Notifier, not the endpoint, then edits the approval card to show who decided and when, because it reads the "approved" event like any other ([notifier/interactions.md](../notifier/interactions.md#4-slack-web-api)).

## 1. Slack interactivity, through agentgateway edge

| | |
|---|---|
| Direction | Inbound. Slack sends an HTTPS POST to the interactivity request URL, which is exposed on the edge gateway. |
| What arrives | A signed `block_actions` payload: the button's action ID, the incident ID, the Slack user, and the channel and message. For a hint, a `view_submission` payload from a modal. |
| Time limit | Slack expects an HTTP 200 within 3 seconds. Every check in this section and section 3 must fit in that time, so nothing slow (no LLM, no outside lookups without a cache) runs before the reply. |

Actions the endpoint accepts. **Proposed:** the first two are the approval card's buttons ([doc 06](../06-slack-and-human-in-the-loop.md#approval-back-in)). The others are buttons on the pinned summary ([doc 06](../06-slack-and-human-in-the-loop.md#what-the-on-call-can-do)).

| Action | Event written | Resume job |
|---|---|---|
| Approve | "approved" (with the approval token, section 4) | Yes |
| Reject | "rejected" | Yes |
| Add hint | Opens a modal (section 5). On submit: "hint" | Yes, if the graph is paused. Otherwise the supervisor reads it at its next round. |
| Pause | "paused" | Yes, if the graph is paused at the gate |
| Take over | "taken over": executors stop and a human owns the incident | Yes, so the graph closes its run |
| Close | "incident closed by human", with a note for the postmortem | Yes, so the graph closes its run |

### Checks on every request, in order

1. **Slack signature.** Recompute the `v0` HMAC over the timestamp and body with the signing secret, and compare. Reject a timestamp more than 5 minutes old, so a captured request cannot be replayed.
2. **Known action.** The action ID must match an "approval requested" event (or an open incident, for summary buttons) in Postgres, for the same incident ID as the button.
3. **On-call group.** The Slack user must be in the on-call group (section 3).
4. **Not expired.** For Approve and Reject: within the action's expiry, assumed 15 minutes ([doc 10](../10-assumptions-and-open-questions.md)).
5. **Not decided yet.** Approve and Reject are accepted once per action ID. A unique key on the decision in Postgres makes a second click, or a click by a second person, fail safely (section 2).
6. **Incident still open.** No decision is accepted for a closed or taken-over incident.

A request that fails check 1 is dropped with no reply and counted. A request that fails checks 2 to 6 gets a private message to the clicker saying why (section 5), and an audit event is written: who tried what, and why it was refused.

**Alternative: Socket Mode.** If an inbound URL cannot be exposed, the endpoint can open an outbound WebSocket to Slack through the egress gateway and receive the same payloads there ([doc 06](../06-slack-and-human-in-the-loop.md#slack-setup-checklist)). The checks are the same. The edge gateway is then not on this path.

**When it goes wrong**

- **Edge gateway or endpoint down:** Slack shows the on-call an error on the button. Nothing is recorded, so nothing runs. The approval card still works once the path is back, until it expires. The on-call can always fix by hand or take over.
- **A check takes too long:** Slack shows an error even if the endpoint later records the decision. The record is the truth: the Notifier's card edit shows whether the decision was recorded.

## 2. Postgres: incident record and run_jobs (read and write)

| | |
|---|---|
| Direction | Read and write, direct over mutual TLS with the endpoint's own database user. |
| Reads | The "approval requested" event for an action ID: incident, exact action, expiry. The incident's status. |
| Writes | Human events: "approved", "rejected", "hint", "paused", "taken over", "incident closed by human", and refused-request audit events. A `resume` job in `run_jobs`. |
| What it never writes | Agent findings, hypotheses or anything about the graph's reasoning. It records what a person decided, nothing else. |

**One transaction per decision.** The human event and the resume job are written together, so a decision can never be recorded without the graph being told, and the graph is never told about a decision that was not recorded. This is the same pattern Intake uses for "incident opened" and the start-run job ([intake-service/interactions.md](../intake-service/interactions.md#5-graph-workers-through-the-postgres-job-table)).

**Once only.** **Proposed:** a unique key on (incident ID, action ID) for decision events. A second Approve or Reject for the same action fails the insert, and the endpoint tells the clicker it was already decided.

**Resume jobs need a change to `run_jobs`.** Today its unique key is the incident ID alone, which allows only the start-run job. **Proposed:** add a `kind` column (`start` or `resume`) and make the unique key incident ID plus kind plus the event ID that caused it ([graph-workers/interactions.md](../graph-workers/interactions.md#6-approvals-and-human-input-indirect)).

The incident record is then written by three components: Intake (first events), the supervisor (everything the graph decides) and the approval endpoint (everything a person decides). Each writes only its own event types.

**When it goes wrong**

- **Postgres down:** the decision cannot be recorded. The endpoint replies to Slack and tells the clicker privately that the decision was not saved and to try again. Nothing runs.

## 3. On-call group lookup

| | |
|---|---|
| Source | A Slack user group, or a group in the identity provider mapped to Slack users ([doc 06](../06-slack-and-human-in-the-loop.md#slack-setup-checklist)). Not chosen yet. |
| How | **Proposed:** for a Slack user group, call `usergroups.users.list` through the egress gateway and cache the members for a short time (for example 1 minute). The 3-second limit rules out a live lookup on every click. |
| Why it matters | This check is what makes an approval a human decision by the right person, not just any click in the channel. |

**When it goes wrong**

- **Lookup fails and the cache is empty or too old:** fail closed. Refuse the approval and tell the clicker. A rejection or a hint can still be accepted, since they do not change production.

## 4. Approval token

The internal agentgateway lets the Executor's write through only with an approval token for that exact action ([doc 04](../04-tool-gateway-and-permissions.md#what-the-gateway-checks-on-a-tool-call)). The docs say what the token contains but not who makes it.

**Proposed:** the approval endpoint makes it, because it is the only component that sees a verified human decision.

| | |
|---|---|
| Contents | Incident ID, action ID, a hash of the exact action (runbook step, namespace, target), the approver, the time of approval, and an expiry |
| Signing | Signed with a key that only the approval endpoint holds. The internal agentgateway (or its policy engine) verifies it with the public key. |
| Where it goes | Inside the "approved" event, so the worker passes it to the Executor through `Command(resume=...)` |
| Expiry | Short, for example 15 minutes from approval, so an approval cannot be used much later |

This keeps the rule "agents never approve their own action" in the key, not in code: no graph worker, agent or model holds the signing key, so none can make a valid token.

## 5. Slack Web API, through agentgateway egress

The endpoint posts no channel messages. The Notifier owns those. It makes only two kinds of calls back to Slack, both through the egress gateway, which adds the Slack token:

| Call | When |
|---|---|
| `views.open` | "Add hint": open a modal for the text. It needs the click's `trigger_id`, which Slack accepts only for 3 seconds. |
| `chat.postEphemeral` | Tell only the clicker why a request was refused (not on call, expired, already decided, incident closed, not saved). Nobody else in the channel sees it. |
| `usergroups.users.list` | The on-call group lookup (section 3) |

**When it goes wrong**

- **Egress down:** clicks are still checked and decisions still recorded, because none of that needs Slack. Hints cannot open the modal, and refused clickers get no private explanation.

## 6. Graph workers (indirect, through run_jobs)

The endpoint never calls a worker. A paused graph holds no worker, so the decision must wait as a job for any worker to pick up ([graph-workers/interactions.md](../graph-workers/interactions.md#6-approvals-and-human-input-indirect)).

1. A worker claims the `resume` job with `SKIP LOCKED`.
2. It loads the checkpoint from Redis and calls `Command(resume=...)` with the human event.
3. On approve, the Executor runs the step with the token. On reject, the graph records it and hands to the on-call. On take over or close, the graph ends its run.

If the graph is not paused (for example a hint or a pause while specialists are working), the supervisor reads the new human events from the record at its next round.

## 7. Kubernetes

| Piece | Use |
|---|---|
| Deployment | **Proposed:** 2 or more replicas. Stateless: everything it decides is in Postgres. |
| ServiceAccount | Its identity toward the egress gateway, and the mTLS identity Postgres admits. No Kubernetes RBAC. |
| Secrets | The Slack signing secret, the approval-token signing key, and its own Postgres credentials. The Slack token lives in the egress gateway. Both keys come from a secret manager and are rotated. |
| Network policy | Ingress only from the agentgateway edge deployment. Egress only to the agentgateway egress deployment, Postgres and the OTel Collector. |

## 8. OTel Collector

The endpoint sends its own telemetry over OTLP, directly to the Collector.

**Proposed** signals:

- Clicks received, by action, and how many were accepted or refused, with the reason.
- Bad signatures. A rise means someone is sending forged requests.
- Reply time against the 3-second limit.
- Time from "approval requested" to the decision, which feeds the approval-rate measures in [doc 01](../01-overview-and-goals.md).
- On-call group lookups that failed.
