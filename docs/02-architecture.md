# 2. Architecture

## Overall diagram

![Agentic incident triage: overall architecture](../images/architecture.svg)

agentgateway sits in the middle as three deployments: edge for traffic coming in, internal for agent and tool calls, and egress for outside calls. Postgres, Redis and the OTel Collector at the bottom are reached directly, not through the gateway. Peach marks what can change production. Blue is the permanent record. The capped loops are listed in the flow under the diagram.

## Components

| Component | Type | Responsibility |
|---|---|---|
| Intake | Plain code (small web service) | Receives the Alertmanager webhook, verifies it, groups and deduplicates, creates or finds the incident, writes the first event, starts the graph run |
| Redis semantic cache | Redis (vector search) | Finds similar open alerts so repeats attach to an existing incident |
| Supervisor | LangGraph node (LLM plus code) | Routes work, enforces budgets, validates agent results, and is the only writer to the incident record. Details: [graph-workers/supervisor/](graph-workers/supervisor/README.md). |
| Traces agent | LLM agent service (A2A), read-only | Slow or failing spans to and from the service in the time window. Details: [graph-workers/traces-agent/](graph-workers/traces-agent/README.md). |
| Metrics agent | LLM agent service (A2A), read-only | Rates, errors, saturation, SLO burn, memory and CPU around the first symptom. Details: [graph-workers/metrics-agent/](graph-workers/metrics-agent/README.md). |
| Logs agent | LLM agent service (A2A), read-only | Error patterns, last lines before a container exit. Details: [graph-workers/logs-agent/](graph-workers/logs-agent/README.md). |
| Kubernetes agent | LLM agent service (A2A), read-only | Pod and container state, last exit reason, restarts, events, rollouts. Details: [graph-workers/kubernetes-agent/](graph-workers/kubernetes-agent/README.md). |
| Change agent | LLM agent service (A2A), read-only | Deploys, GitOps syncs, config and flag changes in the recent window. Details: [graph-workers/change-agent/](graph-workers/change-agent/README.md). |
| Critic | LLM agent service (A2A), no tools | Compares findings, checks evidence, matches runbooks, ranks causes or asks for another round. Details: [graph-workers/critic/](graph-workers/critic/README.md). |
| Human gate | LangGraph `interrupt` plus Slack | Pauses the graph and asks the on-call to approve or reject one exact action |
| Executor | Plain code plus narrow tools | Runs one pre-approved runbook step (rollback, scale, restart) in one namespace. Details: [executor/](executor/README.md). |
| Verify | LLM agent service (A2A) plus metric checks | Checks whether the symptom recovered, reopens the incident if not. Details: [graph-workers/verify/](graph-workers/verify/README.md). |
| Notifier | Plain code | Reads new events from the incident record and posts all Slack messages |
| Approval endpoint | Plain code | Receives Slack button clicks, checks the signature, the on-call group and the expiry, and records the decision with a resume job. Details: [approval-endpoint/](approval-endpoint/README.md). |
| agentgateway | agentgateway (Solo.io) plus a policy engine | Every interaction: HTTP in (edge), A2A between supervisor and agents and MCP to tools (internal), LLM calls and HTTP out (egress). Three deployments, one set of policies. Identity, role, scope and audit on each. Postgres, Redis and telemetry are reached directly over mutual TLS. |
| Incident record | Postgres, append-only | The permanent history of the incident |
| Run job table | Postgres table (`run_jobs`) | Hands each new incident from Intake to a graph worker. Written in the same transaction as "incident opened". |
| Checkpointer | Redis | The graph's internal save file, used to resume after a crash or an approval pause |

## End-to-end flow

Every agent, tool, model and outside call in the steps below passes through agentgateway. Reads and writes to Postgres and Redis go directly ([doc 04](04-tool-gateway-and-permissions.md#one-gateway-product-three-deployments)).

1. **Platform emits signals.** App pods emit OTLP. The OTel Collector batches, samples and redacts, then writes to the telemetry stores. Alert rules (SLO burn, error rules) fire through Alertmanager.
2. **Intake.** Alertmanager calls the Intake webhook through the agentgateway edge deployment. Intake verifies it, normalises the payload, checks the Redis semantic cache for a similar open incident, and either attaches the alert or creates a new incident ID. In one transaction it writes an "incident opened" event and a start-run job. A graph worker claims the job and starts the graph with the incident ID as the `thread_id`.
3. **Supervisor plans.** It reads a snapshot of the record and fans out to the five specialists in parallel, as A2A calls through agentgateway.
4. **Specialists investigate.** Each is a small bounded loop: choose a query, read the result, decide. All tool calls are MCP calls through agentgateway. Each returns a typed finding, never raw data. Agents never call each other: agentgateway allows A2A calls only from the supervisor.
5. **Supervisor commits.** It validates the findings and appends them to the incident record. A reducer merges parallel results under separate keys.
6. **Critic reviews.** It either ranks causes or asks for one more evidence round (maximum 3).
7. **Human gate.** If a fix is proposed, the graph pauses with `interrupt`. The Notifier posts an approval card in Slack. The on-call approves or rejects.
8. **Executor.** On approval, the graph resumes with the approval. The Executor runs one runbook step. The gateway checks the approval token for that exact action.
9. **Verify.** If metrics recover, the incident closes. If not, it reopens (maximum 2 retries).
10. **Always:** the Notifier turns every new event into a Slack update, and any cap or failure ends in a page to the on-call with the record attached.

## LangGraph mapping

| Concept in this design | LangGraph feature |
|---|---|
| Supervisor, specialists, critic, executor, verify | Nodes |
| Fan out to five specialists in parallel | `Send` API (or parallel edges) |
| Merge parallel results without overwriting | State channel with a reducer, one key per specialist |
| Pause for human approval | `interrupt()` |
| Resume with the approval | `Command(resume=...)` on the same `thread_id` |
| Survive a crash or a long pause | Checkpointer (Redis), keyed by incident ID |
| Evidence-round and retry counters | Fields in graph state, so restarts cannot reset them |
| Capped loops | Conditional edges that read the counters |

### Illustrative sketch

This is a sketch of the wiring, not tested code. Check names against the LangGraph version you install.

```python
from typing import Annotated, TypedDict
from langgraph.graph import StateGraph, START, END
from langgraph.types import Send, interrupt, Command
from langgraph.checkpoint.redis import RedisSaver

def merge_findings(old: dict, new: dict) -> dict:
    return {**(old or {}), **(new or {})}

class TriageState(TypedDict):
    incident_id: str
    alert: dict                                    # small pointer, not telemetry
    findings: Annotated[dict, merge_findings]      # one key per specialist
    hypotheses: list
    rounds_used: int
    budget: dict                                   # steps, tokens, minutes, dollars
    proposed_action: dict | None

SPECIALISTS = ["traces", "metrics", "logs", "kubernetes", "change"]

def supervisor(state: TriageState):
    ...  # validate, append to the incident record, update budget

def fan_out(state: TriageState):
    return [Send(name, state) for name in SPECIALISTS]

def human_gate(state: TriageState):
    decision = interrupt({"action": state["proposed_action"]})  # pauses here
    return {"approval": decision}

builder = StateGraph(TriageState)
# add nodes: supervisor, the five specialists, critic, human_gate, executor, verify
# add edges and conditional edges with the caps described in docs/05

with RedisSaver.from_conn_info(host="redis", port=6379, db=0) as saver:
    saver.setup()  # once, creates the indexes
    graph = builder.compile(checkpointer=saver)
    cfg = {"configurable": {"thread_id": "<incident id>"}}
    graph.invoke({"incident_id": "<incident id>", "alert": {...}}, cfg)
    # later, after approval in Slack:
    graph.invoke(Command(resume={"approved": True, "by": "<user>"}), cfg)
```

## What is an LLM and what is plain code

| LLM involved | Plain code (deterministic) |
|---|---|
| Supervisor routing, five specialists, critic, verify reasoning | Intake, semantic-cache lookup, notifier, tool gateway, executor step runner, budget and repeat checks, approval token check |

Keeping the edges deterministic means a confused or manipulated agent cannot skip an update, widen its own permissions or approve its own action.

## Where each piece runs (Kubernetes)

| Piece | Suggested shape |
|---|---|
| Intake | Small Deployment behind a Service. Replies fast and hands work to the graph workers through the Postgres job table. |
| Graph workers | Separate Deployment. Run the supervisor graph, the human gate and the Executor. Claim start-run jobs from Postgres. Stateless, can be killed at any time because state is in Redis. Interactions: [graph-workers/](graph-workers/README.md). |
| Agent services | One Deployment per agent (five specialists, critic, Verify), each with its own ServiceAccount, serving A2A behind agentgateway. Stateless, scaled independently. |
| Notifier | Small Deployment (2 replicas proposed) that reads new events from the incident record and posts to Slack through agentgateway egress. It does not page for now. Interactions: [notifier/](notifier/README.md). |
| agentgateway | Three Deployments (edge, internal, egress), each with at least 3 replicas across zones, a PodDisruptionBudget and autoscaling. Config changes are validated in CI and rolled out one deployment at a time. Agents and tools accept traffic only from the internal gateway; outside calls leave only through egress (network policy). |
| Redis | Managed or in-cluster with persistence on, plus a replica. Holds checkpoints and the semantic cache. |
| Incident record | Postgres, outside Redis. Also holds the `run_jobs` table. |
| Telemetry stores and their UIs | Prometheus, Jaeger and Loki, the stores the specialists read ([decisions 20 to 22](09-decisions-and-tradeoffs.md)). People look at them through Grafana (metrics and logs) and the Jaeger UI (traces), reached only by a port-forward; no pod can reach either ([decision 27](09-decisions-and-tradeoffs.md)). |
