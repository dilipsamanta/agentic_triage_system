# Critic interactions

Each section covers one component the critic talks to: the direction, what is exchanged, and what happens when it fails. Items marked **Proposed** are design suggestions that the other docs do not settle yet.

The critic is an agent service with **no tools**. The supervisor calls it over A2A through the **agentgateway internal** deployment, and its only outgoing call is to the model, through the **agentgateway egress** deployment. It has no route to Postgres, Redis or any telemetry ([the graph worker interactions](../interactions.md#what-runs-where)).

**Built and tested on a local cluster** ([decision 24](../../09-decisions-and-tradeoffs.md)). What is built is stated in each section; the rest is still a proposal.

## One review, from the critic's point of view

```mermaid
sequenceDiagram
  participant W as Graph worker (supervisor)
  participant AI as agentgateway internal
  participant C as Critic service
  participant AE as agentgateway egress
  participant L as LLM provider

  Note over W: all specialists for this round have reported
  W->>W: look up candidate runbooks for the service and alert
  W->>AI: A2A task: findings, earlier rankings, round, runbooks
  AI->>C: task
  C->>AE: LLM: compare findings, rank causes, match a runbook
  AE->>L: prompt
  C->>C: check the rules in code, and one repair if broken
  C-->>W: typed review (rank, ask for more, or no cause), or an error
  W->>W: check every cited finding exists, check the action is in the catalog
  W->>W: commit "hypothesis ranking", then human gate, new round or escalate
```

## 1. Supervisor, through agentgateway internal

| | |
|---|---|
| Direction | Inbound A2A, only from the graph worker's identity ([doc 04](../../04-tool-gateway-and-permissions.md#permission-matrix)). |
| When | Once per evidence round, after all specialists asked in that round have reported or timed out. |
| State | None. Rounds used, earlier rankings and the cap all live in the graph state and arrive in the task ([doc 03](../../03-state-and-checkpointing.md#graph-state-and-reducers)). |

### What arrives in the task

| Part | Contents |
|---|---|
| Alert | The alert pointer: rule, service, namespace, time window, severity |
| Findings | Every committed finding for the incident, keyed by its event ID, as the specialists returned them: summary, evidence with query references, what it supports, confidence, and what it could not check ([the supervisor pattern](../supervisor-pattern.md#the-contract-between-supervisor-and-workers)). Never the supervisor's paraphrase. |
| Earlier rankings | The critic's own rankings from earlier rounds, so it can say what changed. Built: the graph state keeps each round's review |
| Human input | Hints and questions from the on-call ([approval-endpoint/interactions.md](../../approval-endpoint/interactions.md#1-slack-interactivity-over-socket-mode)). Not built: the approval endpoint has Approve and Reject only so far |
| Round | This round's number and how many are left (cap 3). On the last round, the task says so: the critic must rank what exists. |
| Candidate runbooks | Section 3 |

### What goes back: a typed review (illustrative)

| Field | Meaning |
|---|---|
| `decision` | `rank`, `more_evidence` or `no_cause` |
| `hypotheses` | Ranked causes. Each with the finding IDs that support it, the finding IDs that contradict it, a confidence, and the gaps that would change the ranking. |
| `conflicts` | Findings that disagree, named, not smoothed over ([doc 05](../../05-failure-handling-and-loops.md)) |
| `requests` | For `more_evidence`: which specialist and what exact question, for example "Logs: OOM messages for pod X between 09:00 and 09:15" |
| `proposed_action` | For `rank`, if a runbook matches the top cause: one catalog step ID and its parameters, with the runbook it came from. Otherwise empty. |
| `not_assessed` | What the critic could not judge, and why |

**When it goes wrong**

- **Malformed review, or one that breaks a rule:** the critic itself asks the model for one repair, listing what was wrong. If the repair fails too, it returns an error instead of a review. **Built.**
- **Critic fails, is down or slow:** the A2A call returns an error or times out (the worker waits up to 150 seconds; the critic gives itself 90). The supervisor escalates to the on-call as `critic_failed`, with the findings as they are. No action is proposed without a review. **Built and tested:** without a working model key, a real run ends this way.
- **Review that still breaks a rule at the supervisor:** the supervisor checks the cited IDs and the action again, and escalates as `review_invalid`.

## 2. How the critic reviews

The rules are stated in the critic's instructions. **Built:** those that can be checked in code are checked by the critic, before it answers, and again by the supervisor where it matters for an action.

1. **Every claim cites findings.** A hypothesis needs at least one supporting finding ID. Every cited ID must exist in the task (checked by the critic) and in the incident (checked again by the supervisor), so the critic cannot invent evidence.
2. **Contradictions are named.** If one finding weakens a cause another supports, both are listed and the confidence drops.
3. **Gaps count against confidence.** A specialist's "could not check" is unknown, never healthy, and a finding that says the model was unavailable is no evidence at all. A cause that depends on an unchecked area cannot be ranked high ([doc 09](../../09-decisions-and-tradeoffs.md)). **Built in code:** high confidence needs support from at least two different specialists; otherwise it is lowered to medium, and the gap says why.
4. **Rank early when the case is strong.** Early-stop rule, in the instructions only (not checked in code): rank at once when at least two specialists, from different kinds of evidence, support the same cause and nothing contradicts it. This keeps rounds and cost down ([the supervisor pattern](../supervisor-pattern.md)).
5. **Ask narrowly.** A request for more evidence names the specialist and a specific question. It cannot ask for "everything again". **Built in code:** at most 3 requests, each to a known specialist with one question under 300 characters, and none on the last round, where the critic must rank or say no cause.
6. **No cause is a valid answer.** If nothing holds up, the critic returns `no_cause`, and the supervisor hands to the on-call with the gaps listed.
7. **Timing is not cause.** A change just before the symptom is a lead to weigh, not proof.

### What the supervisor does with each decision

| Decision | Next step |
|---|---|
| `rank` with a proposed action | Commit the ranking, then the human gate with the approval card ([doc 06](../../06-slack-and-human-in-the-loop.md#approval-back-in)) |
| `rank` without an action | Commit the ranking and hand to the on-call: cause found, no approved step fits |
| `more_evidence` | A new round with the requested specialists, if rounds are left. On the cap, rank what exists and hand to the on-call ([doc 05](../../05-failure-handling-and-loops.md#loops-and-caps)) |
| `no_cause` | Hand to the on-call with the findings and gaps |

The supervisor, not the critic, decides whether another round happens. The critic only asks.

## 3. Runbooks

The critic matches runbooks but has no tools, so it cannot look them up. **Built:** the supervisor's plain code looks up the candidate runbooks for the alert, and puts them in the task. Today the catalog has one: restart, for a crash-looping pod.

| | |
|---|---|
| What is sent | Built: each candidate's ID, title and step. **Proposed:** also when it applies, the catalog step it uses ([executor/interactions.md](../../executor/interactions.md#4-step-catalog)), its bounds, blast radius and undo |
| What the critic may propose | **Built:** only the ID of a candidate it was sent. The step comes from the runbook and the target is the incident's own namespace and service, so the model chooses neither. The supervisor checks the action against the catalog again before it reaches the human gate. A restart that would only repeat the crash is not a fix, so the critic proposes none. |
| Where runbooks live | Not decided ([doc 10](../../10-assumptions-and-open-questions.md), question 8) |

The approval card's evidence, blast radius and rollback then come from the critic's review and the catalog, not from free text.

## 4. LLM provider, through agentgateway egress

| | |
|---|---|
| Direction | Outbound, LLM route on the egress gateway, which holds the key and logs the call against the critic and the incident. |
| What is sent | The task, with one tool the model must answer with, the review's shape. Finding text comes from tool output, so it is sent marked as untrusted data, never instructions ([doc 04](../../04-tool-gateway-and-permissions.md#defence-in-depth)). |
| Model | **Decided:** its own route on the egress gateway, shared only with Verify, meant for the strongest model, and a different model from the specialists', so it shares fewer of their blind spots ([decision 25](../../09-decisions-and-tradeoffs.md)). Today `gpt-5.5`, which is not clearly stronger than the specialists' `gpt-6.2-sol`; which model it should be is open ([doc 10](../../10-assumptions-and-open-questions.md), question 9). |

**When it goes wrong**

- **Provider outage:** the critic returns an error and the supervisor hands the on-call the findings without a ranking, as `critic_failed`. No action is proposed. **Built.** A second model to fall back to is not chosen ([doc 05](../../05-failure-handling-and-loops.md)).
- **Error text:** the error records only the error type and HTTP status, never the provider's message, which can quote part of an API key. **Built.**

## 5. Kubernetes

| Piece | Use |
|---|---|
| Deployment | One Deployment, stateless, shared by every graph worker pod. Built: 2 replicas |
| ServiceAccount | The critic's own identity toward agentgateway egress, which allows it the agents' chat route and nothing else. **Built:** no Kubernetes rights, no API token mounted, and no token for agentgateway internal, so it cannot reach any tool or agent |
| Secrets | None. The LLM key is in the egress gateway. |
| Network policy | Ingress only from the agentgateway internal deployment, which lets only the graph worker call it. Egress only to the agentgateway egress deployment and DNS (the OTel Collector when it exists). No MCP tools, no Postgres, no Redis. **Built and tested.** |

## 6. OTel Collector

The critic will send its own telemetry over OTLP, directly to the Collector. **Built so far:** one log line per review, with the decision, the number of causes, the proposed action, model calls, and whether it was repaired or a confidence was capped.

**Proposed** signals:

- Decisions per round: rank, more evidence, no cause.
- Rounds used per incident, and how often the cap was reached.
- Reviews dropped or repaired: malformed output, cited finding IDs that did not exist, actions outside the candidates.
- Proposed actions the on-call rejected, with their reasons.
- How often the top-ranked cause matched the cause found in the postmortem. This is the main accuracy measure for the critic ([doc 01](../../01-overview-and-goals.md)).
