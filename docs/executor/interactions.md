# Executor interactions

Each section covers one component the Executor talks to: the direction, what is exchanged, and what happens when it fails. Items marked **Proposed** are design suggestions that the other docs do not settle yet.

The Executor is a node inside the graph worker pod, not a separate service. Its one write call goes over MCP through the **agentgateway internal** deployment, which checks the approval token ([doc 04](../04-tool-gateway-and-permissions.md#what-the-gateway-checks-on-a-tool-call)). It reads and writes nothing in Postgres or Redis on its own: the graph worker's commit path and checkpointer do that for it ([graph-workers/interactions.md](../graph-workers/interactions.md#what-runs-where)).

## One approved step, from the Executor's point of view

```mermaid
sequenceDiagram
  participant W as Graph worker (supervisor commit path)
  participant X as Executor node
  participant KS as Kill switch flag
  participant AI as agentgateway internal
  participant RS as Runbook MCP server
  participant K as Kubernetes API

  W->>X: Command(resume=...) with the "approved" event and its token
  X->>X: check token matches the exact action, not expired
  X->>KS: is the kill switch on?
  X->>AI: MCP read: is the target still in the state the proposal saw?
  X->>W: "action started" event (committed before the write)
  X->>AI: MCP write: runbook step + approval token + action ID
  AI->>AI: check identity (graph worker) and tool name
  AI->>RS: forward
  RS->>RS: verify the token for this exact action, scope, action ID not already on the target
  RS->>K: patch (restart today) with the action ID, against the version read, with its own narrow RBAC
  RS-->>X: applied, or the earlier result
  X->>AI: MCP read: wait for the rollout to finish (bounded, proposed, not built)
  X->>W: "action executed" event with the result
  W->>W: hand to Verify
```

## 1. Graph worker: input and output

| | |
|---|---|
| Input | The "approved" event from the approval endpoint, delivered through `Command(resume=...)`. It carries the exact action and the approval token ([approval-endpoint/interactions.md](../approval-endpoint/interactions.md#4-approval-token)). |
| The action | One runbook step ID, its parameters (namespace, target, revision or replica count), the expected undo, and the action ID. All of it was written in the "approval requested" event before the human saw it. |
| Output | "action started" and "action executed" events (step, result, before and after state), returned to the supervisor's commit path. Then the graph goes to Verify. |
| What it never does | Choose or change the action. If the step, a parameter or the target differs in any way from what was approved, it refuses. |

**Why "action started" is committed first.** The worker can die between the write call and recording its result. **Proposed:** the Executor asks the commit path to record "action started" before the call. A worker that later resumes the graph and finds "action started" with no "action executed" does not call the step again. It asks the runbook server for the result of that action ID (section 3), and if that is unclear, hands to the on-call.

The single-writer rule still holds: the Executor produces events, and the worker's one commit path writes them ([doc 03](../03-state-and-checkpointing.md)).

## 2. Checks before the write

Plain code, in order. Any failure stops the step, records why, and hands to the on-call.

1. **Token present and matching.** The hash in the token matches the exact action in the proposal, and the token has not expired.
2. **Kill switch off** (section 5).
3. **Incident still open,** and not taken over or closed by a human.
4. **Step in the catalog** (section 4), with parameters inside its bounds.
5. **Target unchanged.** **Proposed:** a read call confirms the target is still in the state the proposal was based on, for example the deployment is still on the revision to roll back from. If someone already fixed it, or deployed again, the step is refused instead of undoing their work.
6. **Not already run.** No "action started" event for this action ID.

The write path checks again on the call itself. **Built** ([decision 28](../09-decisions-and-tradeoffs.md)): the internal gateway checks the identity and the tool name, and the runbook MCP server checks the token and the scope. The Executor's checks catch problems early and explain them. The checks on the call are the ones that cannot be skipped. The kill switch is not yet checked a second time on the call ([section 5](#5-kill-switch)).

## 3. agentgateway internal and the runbook MCP server

| | |
|---|---|
| Direction | Outbound MCP, through the internal gateway. The Executor's only way to change anything. |
| Who may call | Only the graph worker's identity may call write tools, and only with a valid approval token ([doc 04](../04-tool-gateway-and-permissions.md#permission-matrix)). Agents have no write tools at all. |
| What the gateway checks | **Built:** the caller's identity (the graph worker only) and the tool name (only the runbook tools). agentgateway v1.8.1 does not see a tool call's arguments, so it cannot match the token to the action. The runbook server does that. |
| Runbook MCP server | **Built:** a small separate service that exposes each catalog step as one MCP tool (`restart` today), plus `read_target` and `step_result`. It holds the Kubernetes credentials. The Executor and the gateway never hold them. |
| What it checks | **Built:** on every write, the approval token for exactly this action. It rebuilds the action from the call's arguments, hashes it, and checks the signature, incident, action ID, hash and expiry with the public key only. If the key cannot be read, every write is refused. It also refuses namespaces outside its list and anything that is not a Kubernetes object name. |
| Its Kubernetes rights | **Built:** one ServiceAccount, with a RoleBinding in each allowed namespace only: `get` and `patch` on Deployments, nothing else. No `delete`, no pods, no `pods/exec`, no Secrets. `deployments/scale` comes with the Scale step. |
| Idempotency | **Built:** the action ID travels with the call. The server writes it on the Deployment in the same patch as the step (with the incident, the approver and the time), and the patch applies only to the Deployment as it was read. A repeated call, or a second replica, finds the action ID and returns the first result instead of acting twice. After a crash the Executor asks `step_result`, and escalates if the result is unknown. |
| Target unchanged | **Built:** `read_target` returns the Deployment's uid, revision, replicas and images (spec, not status). The supervisor records it with the proposal, and the Executor compares it again just before the write. |

**When it goes wrong**

- **Gateway denies the call:** the step is not run. The denial is recorded and the on-call is told in Slack.
- **Internal gateway or runbook server down:** the step cannot run. The graph escalates. The approval expires on its own, and a new attempt needs a new approval.
- **Kubernetes rejects the patch:** recorded as a failed step with the API error. Nothing was changed.

## 4. Step catalog

**Proposed** first catalog. Each entry is fixed in code, reviewed like any other change, and has its own bounds and undo.

| Step | What it does | Bounds | Undo |
|---|---|---|---|
| Restart | Rolling restart of one Deployment (`kubectl rollout restart` equivalent) | One Deployment, one namespace | None needed |
| Scale | Set the replica count of one Deployment | Within a minimum and maximum per service, and at most a set change (for example ×2) | Scale back to the previous count |
| Rollback | Roll one Deployment back to its previous revision | Only to the revision just before the current one | Roll forward to the revision it replaced |

Not in the catalog, by design: shell commands, `exec`, deleting anything, editing Secrets or ConfigMaps, database changes, changes in more than one namespace, and chains of steps. A second step needs a new proposal and a new approval.

Following [doc 10](../10-assumptions-and-open-questions.md#suggested-rollout), the catalog starts with Restart only, in one namespace, and grows as trust is earned.

**GitOps caveat.** If a Deployment is managed by Argo CD or Flux, a direct patch is reverted at the next sync. **Proposed:** for those Deployments, Rollback goes through the GitOps tool (for example an Argo CD rollback, which pauses auto-sync) instead of the Kubernetes API, and the step records that auto-sync is paused so a human turns it back on. Which deployments are GitOps-managed is read from the Change agent's evidence.

## 5. Kill switch

| | |
|---|---|
| What it does | Stops every write. Specialists and Verify keep investigating read-only ([doc 05](../05-failure-handling-and-loops.md#kill-switch)). |
| Where it lives | **Decided:** one row in Postgres, table `kill_switch` (`enabled`, `changed_by`, `reason`, `changed_at`). A trigger copies every change to `kill_switch_log`. |
| Who may change it | Only a person with the database admin login, for example with a one-line `UPDATE` or a small script. No service user may: not the graph workers, Intake, the Notifier or the approval endpoint. So it is switched without going through this system, and no agent, model or Slack button can turn it off. |
| Who checks it | The Executor, reading the row right before every write, after the token check (it is check 2 of [section 2](#2-checks-before-the-write)). The workers' database user may only read it. |
| If it cannot be read | It counts as on: a missing row, a failed query or no rights all refuse the step (fail closed). |
| On the write call | The design also has the write path check it, so a bug in the Executor cannot skip it. A gateway policy cannot read a Postgres row by itself. **Proposed:** the runbook MCP server, the only holder of the Kubernetes write rights, reads the same row before every write; or the policy engine behind agentgateway internal does ([open questions](README.md#open-questions)). Not built yet: the runbook server is built without it, so today only the Executor reads the switch. |

**Why Postgres and not a ConfigMap.** A ConfigMap mounted into the pods was tried first. The kubelet updates mounted ConfigMaps on its own sync period, so pods see a change at different times, up to about a minute apart. In a test, one pod saw the switch turned on and another did not, and an approved step ran 17 seconds after the switch was on. A row in Postgres is read live by every worker, so the switch holds on all of them at once. Postgres is already the store every worker depends on: if it is down, no write runs anyway.

## 6. Waiting for the rollout

**Proposed, not built yet:** today the Executor records `applied` as soon as the runbook server's patch is accepted, and Verify's checks (pods ready, restarts stopped) see a rollout that did not finish. The design: after the write is accepted, the Executor waits for the rollout to finish, with a read call through the internal gateway, for at most a set time (for example 5 minutes).

- **Rollout finished:** "action executed" with result `applied`, and the graph moves to Verify.
- **Rollout stuck or failed** (pods not ready in time): result `failed`. The Executor does not undo on its own. It records the undo step, and the graph escalates. Undoing is another production change, so it needs its own approval.

The difference matters: a failed rollout is the Executor's failure. "Applied but the symptom is still there" is a judgment for Verify ([doc 05](../05-failure-handling-and-loops.md)).

## 7. Verify (next in the graph)

The Executor does not judge whether the fix worked. It hands Verify the step, the time it finished and the before and after state. Verify then checks the symptom from the original alert ([graph-workers/verify/](../graph-workers/verify/README.md)).

If Verify reopens the incident (at most 2 times), any new step goes through the human gate again with a new approval. A token is never reused.

**Built** ([decision 26](../09-decisions-and-tradeoffs.md)): after "action executed" the supervisor queues Verify's delayed job. The Executor writes through the runbook server by default (`EXECUTOR_MODE=runbook`). In dry-run mode, which records the command and changes nothing, a step that did not recover escalates instead of reopening.

## 8. OTel Collector

The Executor reports through the graph worker's telemetry, directly to the Collector.

**Proposed** signals:

- Steps run, by step type and result (applied, failed, refused).
- Refusals, by reason: token, kill switch, target changed, out of bounds, already run.
- Time from approval to the step finishing.
- Rollouts that did not finish in time.
- Steps where Verify then saw no recovery, per step type. This is the measure that decides whether a step can ever run with less approval ([doc 01](../01-overview-and-goals.md)).
