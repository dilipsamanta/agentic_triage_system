# Verify interactions

Each section covers one component Verify talks to: the direction, what is exchanged, and what happens when it fails. Items marked **Proposed** are design suggestions that the other docs do not settle yet.

Verify is an agent service. The supervisor calls it over A2A through the **agentgateway internal** deployment. Its read-only tool calls go back through the internal gateway over MCP, and its model calls go out through the **agentgateway egress** deployment. It has no route to Postgres or Redis ([the graph worker interactions](../interactions.md#what-runs-where)).

**Built and tested on a local cluster** ([decision 26](../../09-decisions-and-tradeoffs.md)). What is built is stated in each section; the rest is still a proposal.

## One check, from Verify's point of view

```mermaid
sequenceDiagram
  participant W as Graph worker (supervisor)
  participant AI as agentgateway internal
  participant V as Verify service
  participant T as Metric, trace, log and Kubernetes tools
  participant AE as agentgateway egress
  participant L as LLM provider

  Note over W: Executor reports "action executed"
  W->>W: wait for the settle time (verify job in run_jobs)
  W->>AI: A2A task: alert, action, timing, findings
  AI->>V: task
  V->>AI: MCP: the alert's own query, after the action
  AI->>T: scoped, read-only
  V->>AI: MCP: step-specific checks (pods ready, restarts, OOM kills)
  AI->>T: scoped, read-only
  V->>V: the checks decide the verdict (plain code)
  V->>AE: LLM: explain the result, or make it more cautious
  AE->>L: prompt
  V-->>W: typed verdict: recovered, not recovered, worse or inconclusive
  W->>W: close, reopen (max 2) or escalate
```

## 1. Supervisor, through agentgateway internal

| | |
|---|---|
| Direction | Inbound A2A, only from the graph worker's identity. No agent can call Verify ([doc 04](../../04-tool-gateway-and-permissions.md#permission-matrix)). |
| What arrives | One task per check, with everything Verify needs, since it reads no database: the original alert (rule name, its query, threshold and labels), the executed step and when it finished, the before and after state from the Executor, the top hypothesis and the signals that supported it, and the incident's namespace, service and time window. |
| What goes back | A typed verdict (section 2), the checks it ran with their query references, and what it could not check. |
| Built | The task carries the alert name, namespace and service, the step and its runbook, the top hypothesis, when the step ran, the settle time and window, and whether it was a dry run. **Not built:** the before and after state and the supporting findings; the alert's query comes from Verify's own rule (section 3). The answer is the shared `Verification` type: the verdict, the checks' own verdict, each check with its query, what was not checked, and the explanation |
| State | None. Verify keeps nothing between tasks. The retry counter lives in the graph state, not in Verify, so a restart cannot reset it ([doc 03](../../03-state-and-checkpointing.md#graph-state-and-reducers)). |

**When it goes wrong**

- **Verify service down or slow:** the A2A call fails or times out. The incident is never closed without a verdict. The supervisor escalates to the on-call with the record ([doc 05](../../05-failure-handling-and-loops.md)). **Built and tested:** it escalates as `verify_failed`; the worker waits up to 150 seconds, and Verify gives itself 90.
- **A verdict that breaks the rules** (for example "recovered" when a check failed): the worker refuses it when it reads the answer, as the same schema check fails, and escalates as `verify_failed`. **Built.**

## 2. The verdict

| Verdict | Meaning | What the supervisor does |
|---|---|---|
| Recovered | The alert's own condition is clear and stayed clear for the whole observation window, and the step-specific checks pass | Writes the verification result and closes the incident with an outcome note |
| Not recovered | The step applied, but the symptom is still there | Reopens: a new evidence round that includes the post-action state. At most 2 reopens, then escalate ([doc 05](../../05-failure-handling-and-loops.md#loops-and-caps)) |
| Worse | The symptom or a related signal got worse after the step | Escalates at once, and proposes the step's undo, which needs its own approval ([executor/interactions.md](../../executor/interactions.md#4-step-catalog)) |
| Inconclusive | Not enough data to judge: a query failed, a tool was denied, or the signal has no data | Escalates. Missing data is "unknown", never "healthy" ([doc 09](../../09-decisions-and-tradeoffs.md)) |

Each verdict carries evidence references like any finding, so the on-call can open the exact queries behind it.

**Built:** all four verdicts and the supervisor's response, recorded as a `verification_result` event. Closing records `incident_closed` with outcome `recovered`. Escalations carry a code: `cap_reopens`, `worse` (with the step's undo), `verify_inconclusive`, `verify_failed`. **One addition:** after a dry run, anything but "recovered" escalates as `dry_run_not_recovered` instead of reopening, because a dry run changed nothing and a new round would only propose the same step. The Executor runs in dry-run mode for now, so this is the path every approved demo incident takes.

## 3. How recovery is decided

**Built:** a deterministic check first, the model second.

1. **The alert's own condition.** Verify runs the query behind the original alert (from the alert's rule) over the observation window. If it would still fire, the verdict cannot be "recovered". This is plain code: the same rule that raised the incident judges whether it ended.
2. **Step-specific checks,** also plain code. For example, after a rollback or restart: pods ready, restarts stopped, no new OOM kills. After a scale: the replica count is reached and saturation dropped.
3. **The model's part.** Choose supporting signals from the findings (for example memory growth, error rate on the traces), read results that are close to a threshold, and write the plain-language explanation for Slack. The model may turn a passing check into "inconclusive" or "worse" if supporting signals disagree. It may never turn a failing check into "recovered".

This keeps the closing decision out of the model's hands: an incident closes only if the rule that opened it is satisfied.

**What is built:**

| Check | Passes when |
|---|---|
| Observation window | The whole window has passed since the settle time; otherwise inconclusive |
| Pods present | The service has pods; otherwise there is nothing to judge |
| The alert's condition | `KubePodCrashLooping`: no container of the service waiting in `CrashLoopBackOff` at any point in the window. Verify keeps this rule itself, written to match the standard rule, because there is no alert rule store yet; an alert without a rule is inconclusive |
| After a restart | Every container ready and none OOMKilled in the window; no restarts in the window |
| Not worse | Restarts in the window are not well above the same length of time before the step |

The verdict, in order: a failed "not worse" is worse; any other failed check is not recovered; any check that could not run, or found no data at all, is inconclusive; all passed is recovered. Not yet built: the supporting signals from the findings.

The model gets the check results marked as untrusted data, and must answer with one tool call: a verdict and an explanation. It may keep the checks' verdict or make it more cautious (recovered to inconclusive or worse; anything to worse). The shared `Verification` schema refuses any other combination, wherever a verdict is built. If the model breaks the rule, or is down, the checks' verdict stands with a template explanation. Service and namespace names are checked to be plain Kubernetes names before they go into a query.

### Timing

| | Proposed value | Why |
|---|---|---|
| Settle time | 5 minutes after the step finished (built) | Pods need time to start and metrics need time to reflect the change. Judging too early reads the old state. |
| Observation window | 10 minutes, clear the whole time (built) | A symptom that comes back after a few minutes (for example memory slowly growing again) must not count as recovered. |

**Built:** the graph does not hold a worker while it waits. After "action executed", the supervisor writes a `verify` job in `run_jobs`, caused by the `action_executed` event, with `available_at` set to the end of the settle time and the window together (the checks need the whole window), and the graph pauses. The job wakes it, as a resume job does ([approval-endpoint/interactions.md](../../approval-endpoint/interactions.md#2-postgres-incident-record-and-run_jobs-read-and-write)). This adds a third job kind next to `start` and `resume`.

## 4. Read-only tools, through agentgateway internal

| | |
|---|---|
| Direction | Outbound MCP, read-only. Verify has no write tools ([doc 04](../../04-tool-gateway-and-permissions.md#permission-matrix)). |
| Tools | Metric queries (the alert's query and step checks), and as needed trace and log queries and Kubernetes get, list and events. **Built:** two, the Metrics tools' `query` and the Kubernetes tools' `list_pods`. agentgateway internal names the tools for each caller, so every other tool on those routes is hidden from Verify and refused |
| Scope | The incident's namespace and service, from shortly before the step to now. Enforced by the gateway from Verify's own identity. **Built:** the same as the specialists' tools, the allowed namespaces checked by each MCP server ([doc 04](../../04-tool-gateway-and-permissions.md#how-tool-calls-are-scoped)); Verify builds every query itself from the service's pods |

**When it goes wrong**

- **A query fails, times out or is denied:** that check is "could not check". If it was the alert's own query, the verdict is "inconclusive".

## 5. LLM provider, through agentgateway egress

| | |
|---|---|
| Direction | Outbound, LLM route on the egress gateway, which holds the key and logs the call against Verify and the incident. |
| What is sent | The task summary and the check results. Tool output is untrusted data, never instructions ([doc 04](../../04-tool-gateway-and-permissions.md#defence-in-depth)). |
| Provider and model | **Decided:** OpenAI, on the egress route meant for the strongest model, shared with the critic ([decision 25](../../09-decisions-and-tradeoffs.md)). One call per check, with a forced tool choice and no tool loop |

**When it goes wrong**

- **Provider outage:** Verify still returns a verdict from the deterministic checks alone, with a template explanation instead of a written one. "Recovered" stays possible because it never depended on the model. **Built and tested.**

## 6. Kubernetes

| Piece | Use |
|---|---|
| Deployment | One Deployment, stateless, scaled on its own. Shared by every graph worker pod. Built: 2 replicas |
| ServiceAccount | Verify's own identity toward agentgateway, which applies its read-only allowlist and scope. **Built:** no Kubernetes rights and no API token mounted; one token per gateway |
| Secrets | None. The LLM key is in the egress gateway, and tool credentials are behind the internal gateway. |
| Network policy | Ingress only from the agentgateway internal deployment, which lets only the graph worker call it. Egress only to the internal and egress deployments and DNS (the OTel Collector when it exists). No route to Postgres or Redis. **Built and tested.** |

The kill switch does not stop Verify: checking is read-only, and it is most useful exactly when writes are stopped ([doc 05](../../05-failure-handling-and-loops.md#kill-switch)).

## 7. OTel Collector

Verify will send its own telemetry over OTLP, directly to the Collector. **Built so far:** one log line per verdict, with the verdict, the checks' verdict, the failed and unchecked checks, who wrote the explanation, and the verdict the model gave when it was overruled.

**Proposed** signals:

- Verdicts by step type: recovered, not recovered, worse, inconclusive.
- Time from the step finishing to recovery.
- Inconclusive verdicts by cause (no data, denied, timeout). A high rate means the checks or scopes need work.
- Cases where the model's verdict differed from the deterministic checks.
- Cases where the on-call later disagreed with the verdict (reopened a closed incident, or closed an escalated one). This is the main accuracy measure for Verify ([doc 01](../../01-overview-and-goals.md)).
