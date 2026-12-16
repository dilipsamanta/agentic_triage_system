# Critic

The critic reviews the specialists' findings after each evidence round. It compares them, checks that each cause is backed by evidence, names conflicts and gaps, and then does one of three things: ranks the likely causes (with a fix, if a runbook matches), asks for one more targeted round, or says no cause holds up.

It is an agent service with **no tools**. It sees only what the specialists found, never the raw telemetry, so it judges the evidence instead of gathering more of its own. The supervisor calls it over A2A and acts on its review.

**Built and tested on a local cluster** ([decision 24](../../09-decisions-and-tradeoffs.md)): its only token is for agentgateway egress, the rules that can be checked in code are, and when it cannot give a valid review it fails instead of guessing, so the run escalates with the findings unranked.

How it fits into the graph is described in [02. Architecture](../../02-architecture.md) and the [supervisor pattern](../supervisor-pattern.md). This folder covers **what the critic talks to** and how.

| Document | What it covers |
|---|---|
| [interactions.md](interactions.md) | Each component the critic talks to: direction, what is exchanged, and what happens when it fails |

## Where the critic sits

```mermaid
flowchart LR
  SP["Specialists: typed findings"] --> S["Supervisor (graph worker)"]
  S -->|"3. candidate runbooks for the service"| S
  S <-->|"1. A2A: findings, rankings, hints, round; typed review"| AI{{"agentgateway internal"}}
  AI <--> C["Critic service (no tools)"]
  C -->|"4. LLM"| AE{{"agentgateway egress"}}
  AE --> L["LLM provider"]
  C -.->|"6. OTLP, direct (not built)"| OT["OTel Collector"]
  S -->|"rank + action"| HG["Human gate"]
  S -->|"more evidence (max 3 rounds)"| SP
  S -->|"rank without action, or no cause"| E["Hand to on-call"]
```

The critic only returns a review. The supervisor checks it, commits it, and decides what happens next.

## Summary of interactions

| # | Component | Direction | Why the critic needs it | Detail |
|---|---|---|---|---|
| 1 | Supervisor, through agentgateway internal | Inbound A2A | Gets all findings, its earlier rankings, the round number and the candidate runbooks. Returns a typed review. | [Supervisor](interactions.md#1-supervisor-through-agentgateway-internal) |
| 2 | Review rules | Instructions, checked in code | Every claim cites findings, conflicts are named, gaps lower confidence, early stop when the case is strong | [How the critic reviews](interactions.md#2-how-the-critic-reviews) |
| 3 | Runbooks | Sent in the task by the supervisor | Match a fix to the top cause, only from the catalog | [Runbooks](interactions.md#3-runbooks) |
| 4 | LLM provider, through agentgateway egress | Outbound | The reasoning itself | [LLM provider](interactions.md#4-llm-provider-through-agentgateway-egress) |
| 5 | Kubernetes | Platform | Runs it with one token, for the model route only, and no Kubernetes rights | [Kubernetes](interactions.md#5-kubernetes) |
| 6 | OTel Collector | Outbound, direct | Decisions, rounds, rejected proposals, accuracy against postmortems | [OTel Collector](interactions.md#6-otel-collector) |

## What the critic does not do

- **Gather evidence.** No tools. If it needs more, it asks the supervisor for a specific check by a specific specialist.
- **Decide another round.** It asks. The supervisor decides, and the cap of 3 rounds is enforced in the graph state.
- **Invent evidence or actions.** The supervisor drops any cited finding that does not exist and any action that is not a catalog step from a candidate runbook.
- **Write anything.** No route to Postgres or Redis. The supervisor commits the "hypothesis ranking" event.
- **Call other agents.** agentgateway denies agent-to-agent calls.

## Open questions

1. **Where runbooks live** and how the supervisor finds the candidates for a service and alert ([doc 10](../../10-assumptions-and-open-questions.md), question 8).
2. **Early-stop rule.** "Two specialists from different kinds of evidence agree and nothing contradicts" is in the critic's instructions, not checked in code. Tune it on real incidents.
3. **The critic's model.** It has its own route and a different model from the specialists ([decision 25](../../09-decisions-and-tradeoffs.md)), so it shares fewer of their blind spots. Today that is `gpt-5.5`, which is not clearly stronger than the specialists' `gpt-6.2-sol`. Choose by running recorded incidents on each candidate, for example GPT-6 Astra ([doc 10](../../10-assumptions-and-open-questions.md), question 9).
4. **Human hints.** The task has no place yet for hints and questions from the on-call; they arrive once the approval endpoint is built.
5. **Measuring accuracy.** Comparing the top-ranked cause with the postmortem needs the postmortem cause recorded in a form that can be matched.
