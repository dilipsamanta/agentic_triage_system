# 6. Slack and the human in the loop

The on-call engineer stays informed and in control through Slack. The notifier is plain code, not an LLM, so an agent cannot skip or soften an update.

## Updates out

1. A step, evidence item or approval request is written to the incident record.
2. The **Notifier** (plain code) subscribes to new events. How it reads them and delivers them in order is in [notifier/](notifier/README.md).
3. It posts with the Slack Web API (`chat.postMessage` and `chat.update`).
4. The post lands in the incident's channel, `#inc-<id>`.

### Channel layout

- One channel per incident, created by the Notifier. (Alternative: one shared channel with a thread per incident. Decide per team size.)
- The first message is the summary. Status changes edit one pinned message (`chat.update`) so the channel stays readable.
- Steps and evidence are thread replies, each with links to the query behind it.
- Heartbeat message every 10 minutes (assumed) even if nothing changed, so silence is never ambiguous.

### Delivery rules

- Messages are queued per channel (Slack allows about one message per second) and keyed by event ID, so a retry never posts twice.
- Slack is not a pager. Keep a paging tool for the first alert and post to Slack in parallel.

## What the on-call sees

- Page: severity, one-line summary, link to the record.
- Live timeline in the incident's Slack thread: every step, with links to the query behind it.
- Approval card in Slack: proposed action, evidence, blast radius, rollback.
- Heartbeat every 10 minutes.

## What the on-call can do

- Approve or reject the proposed step.
- Ask a question or add a hint. It enters the state as human input.
- Pause the run or take over. Executors stop and a human owns the incident.
- Close the incident with a note for the postmortem.

## Approval back in

1. The graph reaches the Human gate and calls `interrupt()`. It stops and holds no worker.
2. The Notifier posts a **Block Kit** message with Approve and Reject buttons. The button carries the incident ID and an action ID that expires (assumed 15 minutes).
3. The on-call clicks Approve in the thread.
4. Slack sends the click to the agentgateway edge deployment, which routes it to the approval endpoint (or over Socket Mode if you cannot expose one). Slack traffic comes in through the edge gateway and goes out through the egress gateway.
5. The **approval endpoint verifies** the Slack request signature, that the user is in the on-call group, and that the action ID has not expired ([approval-endpoint/](approval-endpoint/README.md)).
6. The graph resumes with `Command(resume=...)` carrying the approval.
7. The Executor runs the step. The internal agentgateway checks that the call carries the approval token for that exact action.

Who approved what, and when, is written to the incident record.

## Why the on-call can trust it

- The Notifier reads the event log and nothing else.
- No progress for 10 minutes, or any cap reached, pages the on-call again with the record attached.
- An approval names the exact action and expires.
- The on-call can open the full record and every query link at any time, and sees the same facts the critic used.

## Slack setup checklist

- Slack app with scopes to create channels, post messages and receive interactivity.
- Signing secret stored in a secret manager. Verify every interactivity request.
- On-call group mapping (Slack user group or an identity-provider group) used for the approver check.
- Interactivity request URL, or Socket Mode if the endpoint cannot be public.
- Channel naming and retention policy for incident channels.
