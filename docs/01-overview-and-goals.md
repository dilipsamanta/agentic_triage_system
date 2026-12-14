# 1. Overview and goals

## Problem

When an alert fires on a Kubernetes platform, an on-call engineer has to find the right dashboards, read logs, check recent deploys, inspect pod state and decide on a fix, often while several related alerts are firing at once. Most of that first investigation is repetitive evidence gathering. It is a good fit for agents. The final decision to change production is not.

## Goals

1. Turn a burst of related alerts into one incident with one owner and one Slack channel.
2. Gather evidence from traces, metrics, logs, Kubernetes state and recent changes in parallel, within minutes.
3. Present a ranked list of likely causes, each with links to the queries and IDs behind it.
4. Let a human approve exactly one pre-approved fix step at a time, from Slack.
5. Verify recovery and write a complete, auditable record of what happened.
6. Fail safe: when anything is uncertain, stuck or over budget, hand over to the human with the record attached.

## Non-goals

- Fully autonomous remediation. Autonomy is earned per runbook, later.
- Replacing the paging tool. Slack is where the work happens, not the first alert.
- Free-form shell or `kubectl` access for agents.
- Writing postmortems automatically (the record supports them, but humans write them).

## Design principles

| Principle | What it means in practice |
|---|---|
| Agents think, humans own writes | Specialists are read-only. Every write pauses the graph for human approval. |
| Enforce outside the model | Permissions live in agentgateway (every agent, tool, model and outside call goes through it), Kubernetes RBAC and network policy, never in prompts. |
| Deterministic edges | Intake, notifier and gateway are plain code. Only reasoning steps use an LLM. |
| One source of truth | A single append-only incident record. Agents are stateless and read a snapshot. |
| Evidence or it did not happen | Every claim links to the query and the trace, span or log IDs behind it. |
| Unknown is not healthy | A telemetry gap is reported as unknown, never as a clean result. |
| Every loop has a cap and an exit | Budgets, repeat detection and round limits. Escalation is the default exit. |
| Small context | Alerts are pointers. Specialists pull their own evidence and return short typed findings. |

## Suggested success measures

These are suggestions to agree with the team, not measured results.

- Time from alert to first ranked hypothesis.
- Time to resolution, compared with incidents handled without the system.
- Share of duplicate alerts correctly grouped, and the number of wrongly merged incidents.
- Approval rate and rejection rate of proposed actions, with reasons.
- Number of false "all clear" results (should be zero).
- On-call survey: did the summary save you time?
