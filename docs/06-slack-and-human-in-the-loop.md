# 6. Slack and the human in the loop

The on-call engineer stays informed and in control through Slack. The notifier is plain code, not an LLM, so an agent cannot skip or soften an update.

## Updates out

1. A step, evidence item or approval request is written to the incident record.
2. The **Notifier** (plain code) subscribes to new events. How it reads them and delivers them in order is in [notifier/](notifier/README.md).
3. It posts with the Slack Web API (`chat.postMessage` and `chat.update`).
4. The post lands in the incident's thread in the incidents channel.

### Channel layout

- **Built:** one shared incidents channel, with a thread per incident. The Notifier's first message for an incident (alert, service, incident ID) is the thread's parent, and every event after it is a reply, in order ([decision 30](09-decisions-and-tradeoffs.md)).
- Later, for larger teams: one channel per incident, created by the Notifier, with the summary pinned and edited (`chat.update`) as the status changes.
- Steps and evidence are thread replies, each with links to the query behind it.
- Heartbeat message every 10 minutes (assumed) even if nothing changed, so silence is never ambiguous. Not built yet.

### Delivery rules

- Messages are queued per incident (Slack allows about one message per second per channel) and keyed by event ID, so a retry never posts twice. A failed post holds back that incident's later events, so the thread stays in order.
- Text from the record, including a model's words, is escaped before posting, so it cannot mention `@channel` or make a link.
- Slack is not a pager. Keep a paging tool for the first alert and post to Slack in parallel.

## What the on-call sees

- Page: severity, one-line summary, link to the record.
- Live timeline in the incident's Slack thread: every step, with links to the query behind it.
- Approval card in Slack: proposed action, evidence, blast radius, rollback. After a decision the card is edited: the buttons go, and "Approved by slack:<name>" takes their place.
- Heartbeat every 10 minutes (not built yet).

## What the on-call can do

- Approve or reject the proposed step. **Built**, from the card's buttons.
- Ask a question or add a hint. It enters the state as human input.
- Pause the run or take over. Executors stop and a human owns the incident.
- Close the incident with a note for the postmortem.

Hint, pause, take over and close are designed but have no Slack buttons yet.

## Approval back in

1. The graph reaches the Human gate and calls `interrupt()`. It stops and holds no worker.
2. The Notifier posts a **Block Kit** message with Approve and Reject buttons. The button carries the incident ID and an action ID that expires (assumed 15 minutes).
3. The on-call clicks Approve in the thread.
4. Slack sends the click over **Socket Mode**: a WebSocket the approval endpoint opened to Slack through the egress gateway. Nothing in the cluster takes inbound traffic from Slack, so it works without a public URL ([decision 30](09-decisions-and-tradeoffs.md)).
5. The **approval endpoint checks** that the user is on the approver list, that the card is for the action pending now, that the incident is open, that the request has not expired and that the action was not decided already ([approval-endpoint/](approval-endpoint/README.md)). It records the decision with the signed approval token, or records the refusal, and tells the clicker privately.
6. The graph resumes with `Command(resume=...)` carrying the approval.
7. The Executor runs the step. The internal agentgateway checks that the call carries the approval token for that exact action.

Who approved what, and when, is written to the incident record.

## Why the on-call can trust it

- The Notifier reads the event log and nothing else.
- No progress for 10 minutes, or any cap reached, pages the on-call again with the record attached.
- An approval names the exact action and expires.
- The on-call can open the full record and every query link at any time, and sees the same facts the critic used.

## Slack setup checklist

Built (the code repo's `services/slack` README has the app manifest):

- A Slack app with Socket Mode and interactivity on, and the bot scope `chat:write`.
- An app-level token (`connections:write`) for Socket Mode and the bot token. Both are Secrets in the egress gateway's namespace; no service holds them.
- The bot invited to the incidents channel.
- The approver list: Slack member IDs mapped to names, which are recorded as `slack:<name>`.

Later:

- Approvers from an on-call group (a Slack user group or an identity-provider group) instead of a fixed list.
- Scopes to create channels, if each incident gets its own; channel naming and retention policy.
