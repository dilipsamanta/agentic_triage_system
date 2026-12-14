# 8. Worked example: a crash-looping pod

The numbers and findings below are illustrative.

## 1. The alert is only a pointer

`KubePodCrashLooping`, namespace `payments`, pod `checkout-7d9f`, restarts 6 in 15 minutes, severity high.

Intake verifies the webhook, checks the semantic cache (no similar open alert), creates incident `01J...`, writes "incident opened", starts the graph, and the Notifier creates `#inc-01J...` with the first summary.

## 2. Each specialist pulls its own evidence

Using the pod, namespace and time window from the alert, each specialist (called by the supervisor over A2A) queries its tools over MCP, both through agentgateway:

| Specialist | Looks at | Returns one short finding (example) |
|---|---|---|
| Kubernetes agent | Last exit reason, restart count, events (probe, evict, image pull) | OOMKilled 6 times, memory limit 256Mi |
| Metrics agent | Memory vs limit, CPU throttling, error rate near first restart | Memory hits the limit 4 minutes after start |
| Logs agent | Previous container's last lines before exit, grouped by pattern | Out-of-memory error after cache warm-up |
| Traces agent | Slow or failing spans to and from this service in the window | Downstream calls healthy, no new errors |
| Change agent | Deploys, GitOps syncs, config and flag changes in the last 2 hours | Deploy 3 minutes before the first restart |

## 3. What comes back

Each specialist returns a typed finding, never raw data: claim, confidence, evidence IDs (query, trace, span or log IDs) and what it could not check. A specialist is a small bounded loop (about 6 tool calls or 2 minutes, assumed), then it must answer.

The supervisor validates and appends the findings to the incident record. The Notifier posts them in the thread.

## 4. The critic ranks causes

It compares findings and matches runbooks. Here the deploy, the memory growth and the OOM log agree, so the top cause is "the new deploy increased memory use past the limit". If evidence conflicted or a specialist was blocked, the critic would ask for one more round (maximum 3) or hand to the human with the gaps listed.

## 5. Human gate

The proposed action is "roll back the last deploy in `payments`", with evidence, blast radius and rollback. The graph pauses with `interrupt()`. The Notifier posts the approval card. The on-call clicks Approve.

## 6. Execute and verify

The gateway checks the approval token for that exact action. The Executor runs the rollback in one namespace. Verify watches restarts and memory. If they recover, the incident closes with an outcome note. If not, it reopens (maximum 2) or escalates.

## 7. If something goes wrong

- A worker dies during step 2: another worker resumes from the Redis checkpoint with the same incident ID.
- The on-call is away at step 5: the graph waits with no worker held. After the heartbeat and no-progress rules, the page repeats.
- The Logs agent is blocked: its gap is reported as unknown, not as "no errors".
