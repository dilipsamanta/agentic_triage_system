# Critic interactions

Each section covers one component the critic talks to: the direction, what is exchanged, and what happens when it fails. Items marked **Proposed** are design suggestions that the other docs do not settle yet.

The critic is an agent service with **no tools**. The supervisor calls it over A2A through the **agentgateway internal** deployment, and its only outgoing call is to the model, through the **agentgateway egress** deployment. It has no route to Postgres, Redis or any telemetry ([the graph worker interactions](../interactions.md#what-runs-where)).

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
  W->>AI: A2A task: findings, earlier rankings, hints, round, runbooks
  AI->>C: task
  C->>AE: LLM: compare findings, rank causes, match a runbook
  AE->>L: prompt
  C-->>W: typed review: rank, ask for more, or no cause found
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
| Findings | Every committed finding for the incident, as the specialists returned them: summary, evidence with query references, what it supports, confidence, and what it could not check ([the supervisor pattern](../supervisor-pattern.md#the-contract-between-supervisor-and-workers)). Never the supervisor's paraphrase. |
| Earlier rankings | The critic's own rankings from earlier rounds, so it can say what changed |
| Human input | Hints and questions from the on-call ([approval-endpoint/interactions.md](../../approval-endpoint/interactions.md#1-slack-interactivity-through-agentgateway-edge)) |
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

- **Malformed review:** one repair attempt, then the supervisor records it as failed and escalates with the findings unranked.
- **Critic service down or slow:** the A2A call fails or times out. The supervisor escalates to the on-call with the findings as they are. No action is proposed without a review.

## 2. How the critic reviews

**Proposed** rules, stated in its instructions and checked by the supervisor where they can be checked in code.

1. **Every claim cites findings.** A hypothesis without at least one supporting finding ID is dropped. The supervisor checks in plain code that every cited ID exists in the incident, so the critic cannot invent evidence.
2. **Contradictions are named.** If one finding weakens a cause another supports, both are listed and the confidence drops.
3. **Gaps count against confidence.** A specialist's "could not check" is unknown, never healthy. A cause that depends on an unchecked area cannot be ranked high ([doc 09](../../09-decisions-and-tradeoffs.md)).
4. **Rank early when the case is strong.** **Proposed** early-stop rule: rank at once when at least two specialists, from different kinds of evidence, support the same cause and nothing contradicts it. This keeps rounds and cost down ([the supervisor pattern](../supervisor-pattern.md)).
5. **Ask narrowly.** A request for more evidence names the specialist and a specific question. It cannot ask for "everything again".
6. **No cause is a valid answer.** If nothing holds up, the critic returns `no_cause`, and the supervisor hands to the on-call with the gaps listed.

### What the supervisor does with each decision

| Decision | Next step |
|---|---|
| `rank` with a proposed action | Commit the ranking, then the human gate with the approval card ([doc 06](../../06-slack-and-human-in-the-loop.md#approval-back-in)) |
| `rank` without an action | Commit the ranking and hand to the on-call: cause found, no approved step fits |
| `more_evidence` | A new round with the requested specialists, if rounds are left. On the cap, rank what exists and hand to the on-call ([doc 05](../../05-failure-handling-and-loops.md#loops-and-caps)) |
| `no_cause` | Hand to the on-call with the findings and gaps |

The supervisor, not the critic, decides whether another round happens. The critic only asks.

## 3. Runbooks

The critic matches runbooks but has no tools, so it cannot look them up. **Proposed:** the supervisor's plain code looks up the candidate runbooks for the incident's service and alert, and puts them in the task.

| | |
|---|---|
| What is sent | For each candidate: when it applies, the catalog step it uses ([executor/interactions.md](../../executor/interactions.md#4-step-catalog)), its bounds, blast radius and undo |
| What the critic may propose | Only a step from a candidate it was sent, with parameters inside the catalog bounds. The supervisor rejects anything else before it reaches the human gate. |
| Where runbooks live | Not decided ([doc 10](../../10-assumptions-and-open-questions.md), question 8) |

The approval card's evidence, blast radius and rollback then come from the critic's review and the catalog, not from free text.

## 4. LLM provider, through agentgateway egress

| | |
|---|---|
| Direction | Outbound, LLM route on the egress gateway, which holds the key and logs the call against the critic and the incident. |
| What is sent | The task. Finding text comes from tool output, so it is untrusted data, never instructions ([doc 04](../../04-tool-gateway-and-permissions.md#defence-in-depth)). |
| Model | Not chosen yet ([doc 10](../../10-assumptions-and-open-questions.md)). **Proposed:** consider a different model, or at least different instructions, from the specialists, so the critic does not share their blind spots. |

**When it goes wrong**

- **Provider outage:** fall back to a second model ([doc 05](../../05-failure-handling-and-loops.md)). If that also fails, the supervisor hands the on-call the findings and the candidate runbooks without a ranking. No action is proposed.

## 5. Kubernetes

| Piece | Use |
|---|---|
| Deployment | One Deployment, stateless, shared by every graph worker pod |
| ServiceAccount | The critic's own identity toward agentgateway, which allows it the LLM route and nothing else |
| Secrets | None. The LLM key is in the egress gateway. |
| Network policy | Ingress only from the agentgateway internal deployment. Egress only to the agentgateway egress deployment and the OTel Collector. No MCP tools, no Postgres, no Redis. |

## 6. OTel Collector

The critic sends its own telemetry over OTLP, directly to the Collector.

**Proposed** signals:

- Decisions per round: rank, more evidence, no cause.
- Rounds used per incident, and how often the cap was reached.
- Reviews dropped or repaired: malformed output, cited finding IDs that did not exist, actions outside the candidates.
- Proposed actions the on-call rejected, with their reasons.
- How often the top-ranked cause matched the cause found in the postmortem. This is the main accuracy measure for the critic ([doc 01](../../01-overview-and-goals.md)).
