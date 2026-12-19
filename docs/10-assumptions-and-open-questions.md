# 10. Assumptions and open questions

## Assumptions made in this design

Numbers and choices below were picked as reasonable starting points. They are not measured.

| Item | Assumed value | Review after |
|---|---|---|
| Evidence rounds | 3 | First month of real incidents |
| Verify retries | 2 | First month |
| Specialist inner loop | About 6 tool calls or 2 minutes | Shadow mode |
| Approval expiry | 15 minutes | On-call feedback |
| Slack heartbeat | 10 minutes | On-call feedback |
| No-progress re-page | 10 minutes | On-call feedback |
| Semantic cache TTL | 30 minutes | Dedup review |
| Embedding model | OpenAI `text-embedding-3-small`, 1536 dimensions (decided) | Dedup review: compare with `text-embedding-3-large` only if merges are wrong |
| Incident record store | Postgres (decided, also holds the run job table) | Platform decision |
| Run job lease | 2 minutes, extended while the graph runs | Shadow mode |
| Run job attempts before marked dead | 3 | Shadow mode |
| Alert source | Alertmanager | Existing stack |
| Slack as the human channel | Yes, with a paging tool in parallel | Team decision |
| Checkpoint and cache store | Redis 8+ (or Stack), AOF plus replica | Capacity test |
| LangGraph APIs | As described in docs/02 and 03 | Check against the installed version |

## Open questions

1. **Alert text sent to OpenAI** for embedding: confirm labels and annotations never carry secrets or customer data. (The model is decided: `text-embedding-3-small`.)
2. **Vector index settings** and the similarity score limit (tune on past incidents).
3. **Paging tool** (PagerDuty, Opsgenie or other) and how it links to the Slack channel.
4. **Incident record retention** in Postgres, and cleanup of finished rows in the `run_jobs` table.
5. **Policy engine**: OPA or Cerbos alongside agentgateway (the gateway is decided). Test maturity and how the approval-token check is implemented. Until then the internal gateway uses agentgateway's own CEL rules per route; caller identity is decided ([doc 04](04-tool-gateway-and-permissions.md#how-agentgateway-internal-knows-who-is-calling)). agentgateway's own rules cannot see a tool call's arguments, so scope is checked in each MCP server ([doc 04](04-tool-gateway-and-permissions.md#how-tool-calls-are-scoped)); check whether the policy engine can see them.
6. **Multi-cluster / multi-region**: one system or one per cluster? How is scope expressed?
7. **Budgets**: dollar and token limits per incident, per severity. The specialists now log their token use per call, with cached tokens counted apart (cached input costs 0.05 times the input rate for `gpt-6.2-sol`), so a budget can count cost, not only tokens. Still open: recording usage in the incident record, and the limits themselves.
8. **Runbooks**: where they live and who owns them. How the critic matches them is built: the supervisor sends the candidates for the alert, and the critic may name only one of them ([decision 24](09-decisions-and-tradeoffs.md)).
9. **Model choice** per agent. The provider is decided: OpenAI only, through agentgateway egress, which sets the model on each route. Three chat models are decided, one per kind of caller: the critic and Verify, the five specialists (`gpt-6.2-sol`, on the Responses API, [decision 29](09-decisions-and-tradeoffs.md)) and the supervisor's plan (`gpt-6-luna`) ([decision 25](09-decisions-and-tradeoffs.md)). Still open: the critic's model (`gpt-5.5` today, for example GPT-6 Astra instead), chosen by running recorded incidents on each; whether some specialists need a different model from the others; and whether to add a second provider for an outage.
10. **Data handling**: what the OTel Collector redacts before agents ever see it. Built first: `password=`, `secret=`, `token=` and `api_key=` values, bearer tokens and e-mail addresses in logs, redacted by the log collector and again by the Logs MCP server ([decision 22](09-decisions-and-tradeoffs.md)). Still open: other personal data, and attributes in traces.
11. **Channel model**: channel per incident or a shared channel with threads.
12. **agentgateway deployments**: replica counts and zones for edge, internal and egress, the latency each hop adds, whether the policy engine runs once or beside each deployment, and that the deployed version supports every route used here (A2A, MCP, OpenAI-compatible embeddings and chat, HTTP).
13. **Binding tool calls to the incident.** Tool calls are scoped to the namespaces this system triages, not to the one incident's namespace, because the agent's token names the agent, not the incident. Options: the supervisor passes a short-lived, signed scope with the task that the MCP server checks, or one tool route per incident namespace. Until then an agent could read another allowed namespace ([doc 04](04-tool-gateway-and-permissions.md#how-tool-calls-are-scoped)).
14. **Production metrics, trace and log stores.** Prometheus, Jaeger and Loki are decided ([decisions 20 to 22](09-decisions-and-tradeoffs.md)). Still to choose: long-term storage and high availability for metrics (for example Thanos or Mimir), persistent storage for Jaeger and Loki, tail sampling so error traces are always kept, and one OTel Collector in front of all three. Also how people reach Grafana in production (sign-in through the identity provider, kept dashboards), and traces in Grafana once its Jaeger data source reads Jaeger's newer API ([decision 27](09-decisions-and-tradeoffs.md)).
15. **Change sources beyond Kubernetes.** Rollout history is built ([decision 23](09-decisions-and-tradeoffs.md)). Still to choose: the GitOps tool (Argo CD or Flux), Helm release history (stored in Secrets, which the change tools may not read), the feature-flag system, and how ConfigMap changes are recorded, each with a read-only MCP server.

## Suggested rollout

1. **Shadow mode.** Run on real alerts, post findings to a private channel, no actions. Compare with what humans concluded.
2. **Assist mode.** Post to the incident channel. Humans decide everything.
3. **Approved actions.** Enable the Executor for one low-risk step (for example restart in one namespace) behind approval.
4. **Widen.** Add steps and namespaces as measured accuracy and trust allow.

At each stage keep the kill switch, and review every escalation and every wrong finding.
