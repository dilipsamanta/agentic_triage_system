# 5. Failure handling and loops

Assume every call can fail, hang or return something wrong. Assume every loop can run forever unless something stops it.

## Failure modes and responses

| Failure | Response |
|---|---|
| Tool timeout or transient error | Timeout, backoff retries. Idempotency keys on every write. |
| One specialist fails or is blocked | It is skipped and noted. The others still report. The report says what was not checked. |
| Malformed model output | One repair attempt, then the step is marked failed. |
| Telemetry gap (sampled-out traces, collector lag, store down) | Reported as unknown, never as healthy. |
| Conflicting or weak evidence | Flagged to the critic and the human, not smoothed over. |
| Model or provider outage | Fall back to a second model, then to plain runbook lookup. With OpenAI as the only provider for now, an OpenAI outage goes straight to the supervisor's fixed plan per alert type (built) and runbook lookup. |
| Worker pod dies mid-run | Its job lease in Postgres expires, another worker claims the job and resumes from the last checkpoint with the same incident ID. |
| Graph run keeps failing | The start-run job is retried with backoff. After the attempt limit (assumed 3) it is marked dead and the on-call is paged. |
| Redis down | Checkpoints and the semantic cache are unavailable. Intake falls back to the database unique key. Start-run jobs wait in the Postgres job table. If Redis stays down, escalate to a human. |
| Postgres down | Intake cannot record alerts and returns an error, so Alertmanager retries. No run starts for an unrecorded incident. |
| Slack down or rate-limited | Notifier queues per channel (about one message per second) and keys by event ID, so a retry never posts twice. Page the on-call through the paging tool. |
| Policy engine unreachable | Fail closed. agentgateway denies the call. |
| agentgateway edge down | New alerts and Slack clicks cannot get in. Alertmanager retries the webhook, and its direct route to the paging tool still pages humans for critical alerts. Running triage continues. |
| agentgateway internal down | Agent and tool calls stop. Runs pause or escalate. Jobs, checkpoints and the record are unaffected, because they do not use the gateway. |
| agentgateway egress down | Model calls and the Notifier's Slack posts stop. Intake falls back to the exact dedupe key. Events wait in the record and are posted when egress returns. |
| A bad gateway config or version reaches every replica | Changes go to one deployment first, so at most one is affected. Roll back to the last known-good config. The platform's own Alertmanager rule on each gateway's health pages a human directly, not through agentgateway. |
| An agent service down | The supervisor's A2A call fails. The specialist is skipped and noted, like any blocked specialist. |
| Approval expires or is rejected | The action is not run. The record notes it. The on-call can ask for a new proposal. |
| Action fails or makes things worse | Verify detects no recovery, reopens (max 2) or escalates. Rollback is always part of the proposal. |
| Anything unexpected | Escalate to the on-call with the record attached. |

## Kill switch

A single switch stops every write at once. Specialists and Verify keep investigating read-only.

**Decided:** the switch is one row in Postgres, read live right before every write, and changed only by a person with the database admin login, never by a service. If it cannot be read, it counts as on. Every change is logged with who and why. A mounted ConfigMap was tried first and rejected: pods see a ConfigMap change at different times, up to about a minute apart, and in a test one pod ran an approved step 17 seconds after the switch was turned on. Details: [executor/interactions.md](executor/interactions.md#5-kill-switch).

## Loops and caps

| Loop | Cap | Exit |
|---|---|---|
| Evidence rounds (critic asks for more) | 3 | Rank what exists and hand to a human with gaps listed |
| Verify retries (still failing after an action) | 2 | Escalate to the on-call |
| Specialist inner loop (query, read, decide) | About 6 tool calls or 2 minutes (assumed) | Must answer with what it has |
| Repeated identical call (same tool and arguments twice in a row) | Blocked | Counted as a repeat |
| Budgets per incident | Steps, tokens, minutes, dollars | Hand to the on-call |
| No progress for 10 minutes (assumed) | Page again with the record attached | Human takes over |

### Rules

- The supervisor is the only router. Agents never call each other.
- Stop early when the top cause has strong evidence and no credible rival.
- Counters live in graph state, so a restart cannot reset a cap.
- Hitting any cap hands the record to the on-call. **Escalation is the default exit.**
- Caps and budgets are configuration, reviewed after real incidents.
