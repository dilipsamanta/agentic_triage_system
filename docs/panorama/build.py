"""Builds the system panorama: index.html (zoomable page) here, and ../images/system-panorama.svg
(the still picture in the README). Run: python docs/panorama/build.py

Every box comes from the codebase's deploy manifests: change them here when the system changes.
"""

from html import escape as e
from pathlib import Path

W, H = 2800, 1420
out = []


def plane(x, y, w, h, label, dashed=False):
    d = ' stroke-dasharray="6 6"' if dashed else ""
    out.append(f'<rect class="plane{" open" if dashed else ""}" x="{x}" y="{y}" width="{w}" height="{h}" rx="4"{d}/>')
    out.append(f'<text class="pl" x="{x + 12}" y="{y + 20}">{e(label)}</text>')


def box(x, y, w, h, title, lines=(), cls="", badge=""):
    out.append(f'<rect class="sh" x="{x + 6}" y="{y + 6}" width="{w}" height="{h}" rx="6"/>')
    out.append(f'<rect class="bx {cls}" x="{x}" y="{y}" width="{w}" height="{h}" rx="6"/>')
    out.append(f'<rect class="lit {cls}" x="{x + 1.5}" y="{y + 1.5}" width="{w - 3}" height="4" rx="2"/>')
    out.append(f'<text class="t {cls}" x="{x + 12}" y="{y + 24}">{e(title)}</text>')
    if badge:
        out.append(f'<text class="bd {cls}" x="{x + w - 10}" y="{y + 24}" text-anchor="end">{e(badge)}</text>')
    for i, ln in enumerate(lines):
        out.append(f'<text class="s {cls}" x="{x + 12}" y="{y + 44 + i * 17}">{e(ln)}</text>')


def arrow(pts, label="", lx=None, ly=None, anchor="middle", cls="", both=False):
    p = " ".join(f"{a},{b}" for a, b in pts)
    ms = ' marker-start="url(#ah)"' if both else ""
    mk = "ahy" if cls == "acc" else "ah"
    if both and cls == "acc":
        ms = ' marker-start="url(#ahy)"'
    out.append(f'<polyline class="ar {cls}" points="{p}" marker-end="url(#{mk})"{ms}/>')
    if label:
        if lx is None:
            (x1, y1), (x2, y2) = pts[0], pts[-1]
            lx, ly = (x1 + x2) / 2, (y1 + y2) / 2 - 6
        for i, part in enumerate(label.split("\n")):
            out.append(f'<text class="al" x="{lx}" y="{ly + i * 15}" text-anchor="{anchor}">{e(part)}</text>')


# ---- the cluster and the internet
out.append(f'<rect class="cluster" x="252" y="36" width="2238" height="1110" rx="10"/>')
out.append('<text class="cl" x="270" y="62">Kubernetes cluster (minikube profile "triage")</text>')
out.append('<text class="cl" x="20" y="62">Outside</text>')
plane(720, 1176, 1770, 224, "Internet, reached only through agentgateway egress", dashed=True)

# ---- outside, left
box(20, 262, 220, 160, "Alert source", ["Alertmanager webhook v4", "KubePodCrashLooping, checkout", "today: make fire-alert", "sends the edge API key"])
box(20, 470, 220, 250, "On-call engineer", ["reads the evidence, decides", "approves one exact action", "clicks Approve in the Slack", "incident thread (Socket Mode),", "or runs make approve ID=…", "", "signs with approval-signing-key", "(Secret, private)"])
box(280, 1200, 410, 150, "Engineer's laptop", ["make forward: kubectl port-forward only", "Grafana :3000, Jaeger UI :16686, Prometheus,", "Loki, Postgres, Redis, gateway admin UIs", ":15000 to :15002. Nothing else opens them."])
arrow([(485, 1200), (485, 1150)], "port-forward", 495, 1180, "start")

# ---- agentgateway edge
plane(268, 232, 186, 214, "agentgateway-edge")
box(282, 262, 158, 172, "Edge gateway", ["v1.8.1, ×2", "one route:", "POST /v1/alerts/", "  alertmanager", "API key required", "other paths 404", "adds Intake token"])
arrow([(240, 340), (282, 340)])

# ---- KEDA
plane(268, 760, 186, 214, "keda")
box(282, 792, 158, 166, "KEDA 2.21.1", ["counts ready", "run_jobs as", "triage_keda", "(count only)", "", "scales workers 2 to 6", "down after 3 min"])
arrow([(440, 820), (466, 820), (466, 705), (490, 705)], "count", 444, 812, "start")
arrow([(360, 958), (360, 990), (905, 990), (905, 962)], "scales the graph workers, 2 to 6", 620, 984)

# ---- triage namespace
plane(470, 232, 1720, 748, "namespace triage")
box(490, 262, 210, 150, "Intake", ["Alertmanager webhook, no LLM", "groups by alertname|", "  namespace|service", "new problem: incident +", "  start job, one transaction"], badge="×2")
arrow([(440, 300), (490, 300)], "Intake token", 465, 292)
box(490, 452, 210, 272, "Postgres 17", ["incidents", "incident_events (append-only)", "run_jobs: start, resume, verify", "  leases, retries, available_at", "notifications", "kill_switch (+ log)", "", "one login per service:", "intake, graph_worker,", "approval, keda, admin"])
arrow([(595, 412), (595, 452)], "incident + job", 603, 436, "start")
arrow([(240, 590), (490, 590)], "approved event, signed\ntoken, resume job", 365, 570)
box(490, 768, 210, 100, "Redis 8", ["LangGraph checkpoints", "per incident thread", "TTL 7 days, refreshed on read"])
box(490, 898, 100, 72, "Notifier", ["Slack thread", "per incident, ×2"])
box(600, 898, 100, 72, "Approval", ["endpoint, ×2", "Socket Mode"])

# graph worker
box(740, 254, 340, 710, "Graph workers", [], badge="×2 to 6")
arrow([(700, 540), (740, 540)], "jobs, events", 720, 532, both=True)
arrow([(700, 818), (740, 818)], "state", 720, 810, both=True)
nodes = [
    (290, 78, "Job loop", ["LISTEN run_jobs, claim with a 60 s lease,", "heartbeat 20 s, retry 3 times"]),
    (386, 150, "Supervisor", ["plan: every specialist over the alert window", "  (the gpt-6-luna plan route is ready)", "fan out to 5 specialists over A2A", "ask the critic; another round, or a cause", "propose one catalog step: restart, with", "  the target's state from read_target"]),
    (554, 96, "Human gate", ["interrupt(); approval_requested", "expires in 15 min; a resume job", "  continues the run from Redis"]),
    (668, 178, "Executor", ["1 token: Ed25519, exact action hash", "2 kill switch off (fails closed)", "3 incident open, no person took over", "4 in the catalog, allowed namespace", "5 target unchanged since the proposal", "6 not already started", "action_started → restart → action_executed"]),
    (864, 88, "Verify job", ["due after 5 min settle + 10 min window", "recovered closes; not recovered reopens", "  (twice at most); worse escalates"]),
]
for y, h, t, ls in nodes:
    box(756, y, 308, h, t, ls, cls="in")
for y1, y2 in [(368, 386), (536, 554), (650, 668), (846, 864)]:
    arrow([(910, y1), (910, y2)])

# agents
ag = [
    (1110, 262, "Kubernetes agent", ["specialist, A2A", "5 tools: list_pods, list_events,", "get_deployment, list_replicasets,", "list_autoscalers", "→ typed finding"]),
    (1110, 432, "Metrics agent", ["specialist, A2A", "4 tools: list_metrics,", "label_values, query, query_range", "scoped to the namespace", "→ typed finding"]),
    (1110, 602, "Traces agent", ["specialist, A2A", "5 tools: list_services, list_ops,", "search_traces, get_trace,", "summarize_operations", "→ typed finding"]),
    (1110, 772, "Logs agent", ["specialist, A2A", "4 tools: list_sources, search_logs,", "summarize_patterns,", "last_lines_before_exit", "→ typed finding"]),
    (1380, 262, "Change agent", ["specialist, A2A", "3 tools: list_changes,", "get_rollout, diff_revisions", "what changed and when", "→ typed finding"]),
    (1380, 432, "Critic", ["no tools, one token (model)", "checks citations, ranks causes", "fix only from a runbook", "high confidence needs two", "  specialists; asks ≤3 narrow requests"]),
    (1380, 602, "Verify", ["checks decide, model explains", "tools: query, list_pods only", "alert clear, pods ready,", "no new OOM, restarts stopped,", "not worse than before"]),
]
for x, y, t, ls in ag:
    box(x, y, 250, 152, t, ls, badge="×2")
box(1380, 772, 250, 152, "Every agent", ["own ServiceAccount and token", "no Kubernetes or store", "  credentials of its own", "tools only through the gateway", "models only through egress"], cls="note")

# MCP servers
mcp = [
    (262, "runbook-mcp: the only write path", ["read_target, restart, step_result. Checks the approval token itself, for the exact action,", "with the public key (ConfigMap approval-verify-key). get + patch Deployments,", "payments only. Writes the action ID on the Deployment: runs at most once."], "acc"),
    (380, "kubernetes-mcp", ["read-only: pods, events, Deployments, ReplicaSets, HPAs, per allowed namespace.", "No Secrets, logs or exec. Summaries, not raw objects. Paced against the API."], ""),
    (482, "change-mcp", ["rollout history: ReplicaSets, change-cause, revision diffs.", "payments only; odd names refused; no pods or Secrets."], ""),
    (584, "metrics-mcp", ["Prometheus parses every query: each selector must name the call's namespace,", "and look back at most 26 hours. Unscoped or other-namespace queries refused."], ""),
    (686, "traces-mcp", ["Jaeger searches pinned to the call's namespace;", "filter overrides and other namespaces refused."], ""),
    (788, "logs-mcp", ["Loki queries must select the call's namespace; selector break-outs refused.", "Secrets already redacted by the collector."], ""),
]
for y, t, ls, c in mcp:
    box(1670, y, 500, 104 if c else 88, t, ls, cls=c, badge="×2")
box(1670, 888, 500, 72, "Gateway checks for every tool call", ["jwt.sub: who calls · mcp.tool.name: which tools it may call"], cls="note")

# ---- internal gateway band
plane(720, 70, 1470, 140, "agentgateway-internal")
box(736, 96, 1440, 102, "Internal gateway, v1.8.1, ×2", [
    "A2A routes /a2a/kubernetes, metrics, traces, logs, change, critic, verify: only the graph worker may call them",
    "MCP routes /mcp/kubernetes, metrics, traces, logs, change: each agent only its own tools · /mcp/runbook: graph worker only",
    "every caller shows its projected ServiceAccount token (jwt.sub) · per-route rate limits and timeouts · admin UI on :15000",
])
arrow([(830, 254), (830, 198)], "A2A tasks", 838, 232, "start")
arrow([(1000, 254), (1000, 198)], cls="acc")
out.append('<text class="al acc" x="1008" y="232">MCP /mcp/runbook</text>')
arrow([(1235, 198), (1235, 262)], "A2A in", 1227, 236, "end")
arrow([(1505, 198), (1505, 262)], "A2A in", 1497, 236, "end")
arrow([(1330, 262), (1330, 198)], "MCP out", 1338, 236, "start")
arrow([(1600, 262), (1600, 198)], "MCP out", 1608, 236, "start")
arrow([(2040, 198), (2040, 262)], cls="acc")
out.append('<text class="al acc" x="2048" y="236">restart + token</text>')
arrow([(1790, 198), (1790, 262)])

# ---- egress band
plane(720, 1000, 1470, 130, "agentgateway-egress")
box(736, 1026, 1440, 92, "Egress gateway, v1.8.1, ×2: the only way out to the internet", [
    "/v1/chat/completions → gpt-5.5 (critic, Verify) · /mid → gpt-6.2-sol (5 specialists) · /small → gpt-6-luna (graph worker plan)",
    "/v1/embeddings (Intake) · /slack/api → slack.com (Notifier, approval endpoint) · /slack/socket WebSocket (approval endpoint) · keys from Secrets, added here; callers never hold them",
])
arrow([(1000, 964), (1000, 1026)], "plan", 1008, 1000, "start")
arrow([(1235, 924), (1235, 1026)], "/mid", 1243, 980, "start")
arrow([(1505, 924), (1505, 1026)], "/v1 chat, /mid", 1513, 980, "start")
arrow([(1300, 1118), (1300, 1236)], "API key added", 1308, 1180, "start")
arrow([(1900, 1118), (1900, 1236)], "bot, app tokens added", 1908, 1180, "start")
box(1120, 1236, 380, 120, "OpenAI API", ["gpt-5.5: critic and Verify", "gpt-6.2-sol: the five specialists", "gpt-6-luna: the plan (route ready)", "placeholder key until you add yours"])
box(1720, 1236, 380, 120, "Slack Web API", ["chat.postMessage, chat.update (Notifier)", "Socket Mode WebSocket: button clicks", "to the approval endpoint"])

# ---- right column: payments, Kubernetes API, monitoring
plane(2206, 70, 270, 140, "namespace payments")
box(2220, 96, 244, 102, "checkout 1.4.0 (demo)", ["leaks memory, OOMKilled at 128Mi,", "crash-loops · traces OTLP to Jaeger", "rolled by the restart"], badge="×2")
box(2220, 262, 244, 304, "Kubernetes API", ["", "kubernetes-mcp reads pods,", "  events, Deployments, HPAs", "change-mcp reads rollouts", "runbook-mcp patches the", "  Deployment's pod template", "  (restartedAt, action ID)", "", "RBAC by RoleBinding in", "allowed namespaces only", "", "NetworkPolicy: only tool", "servers reach it"])
arrow([(2342, 262), (2342, 198)], "rollout", 2350, 232, "start")
arrow([(2170, 300), (2220, 300)], cls="acc")
arrow([(2170, 420), (2220, 420)])
arrow([(2170, 520), (2220, 520)])
plane(2206, 576, 270, 556, "namespace monitoring")
box(2220, 602, 244, 82, "Prometheus 3.17", ["scrapes kubelet cAdvisor,", "kube-state-metrics · 2 days"])
box(2220, 702, 244, 82, "Jaeger 2.23", ["OTLP in on :4318 · UI :16686", "only traces-mcp may query"])
box(2220, 802, 244, 82, "Loki 3.7", ["48 h retention", "only logs-mcp may query"])
box(2220, 902, 244, 110, "Grafana 13.3", ["Prometheus + Loki sources", "anonymous Viewer + Explore", "admin login in a Secret", "no ingress: port-forward only"])
box(2220, 1030, 244, 90, "Log collector", ["OTel Collector DaemonSet", "every node's pod logs, secrets", "redacted → Loki (log-collection)"])
arrow([(2170, 626), (2220, 626)])
arrow([(2170, 728), (2220, 728)])
arrow([(2170, 830), (2220, 830)])
arrow([(2342, 1030), (2342, 884)], "", None, None)

svg = "\n".join(out)

DEPTH = [
    ("Way in", [
        ("Edge gateway", "agentgateway v1.8.1, ns agentgateway-edge, ×2", "Alert source → Intake", "API key on the one route; every other path 404; adds Intake's own token, so nothing else can post alerts"),
        ("Intake", "Python, ns triage, ×2, Postgres login triage_intake", "Postgres (incident, event, start job), NOTIFY run_jobs", "Groups by alertname|namespace|service; a retried webhook records nothing twice; two racing webhooks open one incident"),
    ]),
    ("State and scaling", [
        ("Postgres 17", "StatefulSet, ns triage", "Intake, graph workers, approval, KEDA", "Each service its own login and rights; the record is append-only; the kill switch only changes with the admin login"),
        ("Redis 8", "ns triage", "Graph workers", "LangGraph checkpoints per incident, 7-day TTL refreshed on read; losing one loses a pause, not the record"),
        ("KEDA 2.21.1", "ns keda", "Postgres (count only), graph-worker Deployment", "Reads only the count of ready jobs; scales 2 to 6, down slowly so a pod hands its job back on SIGTERM"),
    ]),
    ("The run", [
        ("Supervisor", "Graph worker node (LangGraph)", "5 specialists and the critic over A2A", "The only router and the only writer to the record; round cap; findings must be typed and cited"),
        ("Human gate", "Graph worker node", "Postgres (approval_requested), the on-call", "interrupt() pauses the run; nothing proceeds without a decision; requests expire in 15 minutes"),
        ("Executor", "Graph worker node, plain code", "runbook-mcp through the internal gateway", "Six checks in order, any failure escalates; records action_started before the write, so a crash never repeats it"),
        ("Verify", "Agent service, ×2", "metrics-mcp query, kubernetes-mcp list_pods, gpt-5.5", "Plain-code checks decide recovered, not recovered, worse or inconclusive; the model may only be more cautious"),
    ]),
    ("Investigators", [
        ("Kubernetes, Metrics, Traces, Logs, Change agents", "Agent services, ×2 each, gpt-6.2-sol", "Their own MCP server only, through the internal gateway", "Report what they could not check; a gap is unknown, not healthy; each finding cites evidence IDs"),
        ("Critic", "Agent service, ×2, gpt-5.5, no tools", "The model only", "Checks cited findings exist, a fix is a catalog runbook for the incident's own service, at most 3 narrow requests"),
        ("Read-only MCP servers", "kubernetes, metrics, traces, logs, change; ×2 each", "Kubernetes API, Prometheus, Jaeger, Loki", "Scope enforced in the server, below the gateway; NetworkPolicy lets only the internal gateway in"),
    ]),
    ("The one write", [
        ("runbook-mcp", "MCP server, ×2, ServiceAccount runbook-mcp", "Kubernetes API (get, patch Deployments in payments)", "Checks the approval token for the exact action itself; the action ID on the Deployment makes it run at most once"),
        ("Approval keys", "Secret approval-signing-key, ConfigMap approval-verify-key", "Signer: the approval endpoint (and make approve); checkers: Executor, runbook-mcp", "No worker, agent or model holds the private key, so none can make a valid approval"),
    ]),
    ("Ways out and ways to look", [
        ("Internal gateway", "agentgateway v1.8.1, ns agentgateway-internal, ×2", "All A2A and MCP traffic", "Who may call (jwt.sub) and which tools (mcp.tool.name), per route; agentgateway does not see tool arguments"),
        ("Egress gateway", "agentgateway v1.8.1, ns agentgateway-egress, ×2", "OpenAI, Slack", "Each caller on its own route and model; keys live in Secrets and are added here; no other pod reaches the internet"),
        ("Grafana, Jaeger UI, admin UIs", "ns monitoring and the gateway pods", "Prometheus, Loki; port-forward from a laptop", "No ingress; anonymous view and explore; settings need the admin login; keys show as redacted"),
    ]),
]
rows = "".join(
    f'<tr class="grp"><th colspan="4">{e(g)}</th></tr>'
    + "".join(f"<tr><td><b>{e(a)}</b></td><td>{e(b)}</td><td>{e(c)}</td><td>{e(d)}</td></tr>" for a, b, c, d in items)
    for g, items in DEPTH
)

STEPS = [
    ("Alert", "Alertmanager posts KubePodCrashLooping for checkout to the edge gateway."),
    ("Open", "Intake opens one incident and queues its start job in the same transaction."),
    ("Claim", "A graph worker claims the job; KEDA adds workers when jobs wait."),
    ("Investigate", "Five specialists read their own stores through their own MCP tools."),
    ("Review", "The critic checks the evidence and ranks causes, or asks for one more round."),
    ("Propose", "The supervisor proposes restart for checkout and records its current state."),
    ("Approve", "The on-call approves; a signed token for that exact action is recorded."),
    ("Execute", "The Executor runs six checks; runbook-mcp checks the token again and restarts once."),
    ("Verify", "Fifteen minutes later Verify's checks decide: close, reopen or escalate."),
]
steps = "".join(f"<li><b>{e(a)}</b><span>{e(b)}</span></li>" for a, b in STEPS)

page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Agentic triage panorama</title>
<meta name="claude:search" content="A wide architecture drawing of an agentic incident triage system on Kubernetes: gateways, Intake, Postgres, Redis, KEDA, graph workers, five specialist agents, a critic, Verify, MCP tool servers, a runbook server and the monitoring stores. Zoom the panorama in and out, drag around it or fit it to the screen, then read each component's identity, connections and safeguards below. Looks like an architect's monograph plate: black line drawing on white and concrete grey, one yellow path for the only write.">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Hanken+Grotesk:wght@400;500;700&display=swap" rel="stylesheet">
<style>
:root{{color-scheme:light dark;--bg:light-dark(#ffffff,#1a1a19);--ink:light-dark(#111111,#ecebe7);--mute:light-dark(#55554f,#a9a8a2);--plane:light-dark(#d8d8d4,#262624);--card:light-dark(#ffffff,#1f1f1e);--shade:light-dark(#b9b9b4,#0c0c0b);--lit:light-dark(#f3f3f0,#34342f);--acc:#ffe600;--accink:#111}}
:root[data-theme=light]{{color-scheme:light}}:root[data-theme=dark]{{color-scheme:dark}}
*{{box-sizing:border-box;min-width:0}}
body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 "Hanken Grotesk",system-ui,sans-serif;overflow-x:clip}}
.band{{padding-block:clamp(24px,3.5vw,56px);padding-inline:max(4vw,16px)}}
header{{display:flex;flex-wrap:wrap;gap:12px 32px;align-items:end;justify-content:space-between}}
h1{{font-weight:500;font-size:clamp(32px,4vw,48px);line-height:1.05;margin:0}}
header p{{margin:8px 0 0;max-width:68ch;color:var(--mute)}}
.ctl{{display:flex;flex-wrap:wrap;gap:8px;align-items:center}}
.ctl output{{min-width:4.2em;text-align:center;font-size:16px;font-variant-numeric:tabular-nums}}
.ctl button.sq{{width:44px;padding:0;font-size:22px;line-height:1}}
button{{font:inherit;font-size:15px;min-height:44px;padding:0 18px;border:1.5px solid var(--ink);background:var(--card);color:var(--ink);border-radius:6px;cursor:pointer}}
button[aria-pressed=true]{{background:var(--ink);color:var(--bg)}}
button:focus-visible{{outline:3px solid var(--acc);outline-offset:2px}}
.pano{{overflow:auto;max-height:82vh;background:var(--bg);border-block:1.5px solid var(--ink);cursor:grab;touch-action:pan-x pan-y;overscroll-behavior:contain}}
.pano.drag{{cursor:grabbing}}
.pano svg{{display:block;width:{W}px;height:auto;max-width:none;user-select:none}}
figure{{margin:0}}figcaption{{padding:12px max(4vw,16px);color:var(--mute);font-size:15px}}
svg text{{font-family:"Hanken Grotesk",system-ui,sans-serif;fill:var(--ink)}}
.cluster{{fill:none;stroke:var(--ink);stroke-width:2}}
.cl{{font-size:15px;font-weight:700}}
.plane{{fill:var(--plane)}}.plane.open{{fill:none;stroke:var(--mute)}}
.pl{{font-size:13px;font-weight:700;fill:var(--mute)}}
.sh{{fill:var(--shade)}}
.bx{{fill:var(--card);stroke:var(--ink);stroke-width:1.5}}
.bx.in{{fill:var(--lit)}}.bx.todo{{stroke-dasharray:5 4;fill:var(--plane)}}.bx.note{{fill:var(--plane);stroke:var(--mute)}}
.bx.acc{{fill:var(--acc);stroke:#111;stroke-width:2}}
.lit{{fill:var(--lit)}}.lit.acc{{fill:#fff59a}}.lit.in{{fill:var(--card)}}
.t{{font-size:15px;font-weight:700}}.s{{font-size:12.5px}}.bd{{font-size:12.5px;fill:var(--mute)}}
.t.acc,.s.acc,.bd.acc{{fill:var(--accink)}}
.ar{{fill:none;stroke:var(--ink);stroke-width:1.6}}
.ar.acc{{stroke:#c9b400;stroke-width:4}}
:root[data-theme=dark] .ar.acc{{stroke:var(--acc)}}
@media(prefers-color-scheme:dark){{:root:not([data-theme=light]) .ar.acc{{stroke:var(--acc)}}}}
.al{{font-size:12.5px;font-weight:500;paint-order:stroke;stroke:var(--bg);stroke-width:5px;stroke-linejoin:round}}
.al.acc{{font-weight:700}}
#ah path{{fill:var(--ink)}}#ahy path{{fill:#c9b400}}
h2{{font-weight:500;font-size:clamp(24px,2.6vw,32px);line-height:1.1;margin:0 0 18px}}
ol{{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,210px),1fr));gap:2px;background:var(--ink);border:2px solid var(--ink)}}
ol li{{background:var(--bg);padding:14px 16px;display:grid;gap:4px}}
ol li:nth-child(8){{background:var(--acc);color:var(--accink)}}
ol b{{font-size:17px}}ol span{{font-size:15px}}
.wrap{{max-width:1400px}}
table{{border-collapse:collapse;width:100%;font-size:15px}}
th,td{{text-align:left;vertical-align:top;padding:10px 12px;border-bottom:1px solid var(--plane)}}
thead th{{border-bottom:2px solid var(--ink);font-size:14px;color:var(--mute);font-weight:500}}
tr.grp th{{background:var(--plane);font-size:15px;padding:8px 12px}}
td:first-child{{width:19%}}td:nth-child(2){{width:22%}}td:nth-child(3){{width:24%}}
.later{{display:flex;flex-wrap:wrap;gap:8px}}
.later span{{border:1.5px dashed var(--mute);border-radius:6px;padding:6px 12px;font-size:15px}}
@media(max-width:700px){{table{{font-size:13px}}.stack thead{{display:none}}.stack tr{{display:grid;padding-block:10px}}.stack td{{display:flow-root;border:0;padding:3px 0;padding-inline-start:7em;text-align:start;width:auto!important}}.stack td::before{{content:attr(data-l);float:inline-start;width:6.5em;margin-inline-start:-7em;color:var(--mute)}}.stack tr.grp{{display:block}}}}
</style><script>new MutationObserver(()=>{{for(const c of document.querySelectorAll('.stack td:not([data-l])')){{let i=0,p=c;while(p=p.previousElementSibling)i+=p.colSpan;c.dataset.l=c.closest('table').tHead.rows[0].cells[i]?.textContent||''}}}}).observe(document,{{childList:true,subtree:true}})</script>
</head><body>
<section class="band"><header>
<div><h1>Agentic triage, end to end</h1>
<p>An alert enters through one gateway. Five read-only specialists investigate through a second gateway. A person approves one exact step, and a separate server makes the only write.</p></div>
<div class="ctl" role="group" aria-label="Zoom the panorama"><button id="zout" class="sq" aria-label="Zoom out">&minus;</button><output id="zval" aria-live="polite">100%</output><button id="zin" class="sq" aria-label="Zoom in">+</button><button id="zfit">Fit</button><button id="z100">100%</button></div>
</header></section>
<figure>
<div class="pano" id="pano" tabindex="0" aria-label="Panorama: drag to move, Ctrl and scroll or pinch to zoom, plus and minus keys">
<svg viewBox="0 0 {W} {H}" role="img" aria-label="Architecture of the agentic triage system: alerts flow through the edge gateway to Intake and Postgres; graph workers scaled by KEDA run the supervisor, human gate, Executor and Verify; all agent and tool calls pass through the internal gateway; all model calls leave through the egress gateway; the only write goes from the Executor through runbook-mcp to the Kubernetes API.">
<defs>
<marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z"/></marker>
<marker id="ahy" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="4" markerHeight="4" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z"/></marker>
</defs>
{svg}
</svg></div>
<figcaption>Every box is a running workload or store from the deploy manifests; ×2 is its replica count. Arrows show who calls whom. The yellow path is the only change triage can make to production: the Executor calls runbook-mcp through the internal gateway, which patches one Deployment. Dashed boxes are designed but not built yet. Zoom with the buttons, Ctrl and the scroll wheel, a pinch or the + and − keys; double-click to zoom in there; drag to move around.</figcaption>
</figure>
<section class="band"><div class="wrap">
<h2>One incident, start to finish</h2>
<ol>{steps}</ol>
</div></section>
<section class="band"><div class="wrap">
<h2>Each component: who it runs as, what it talks to, what stops misuse</h2>
<table class="stack"><thead><tr><th>Component</th><th>Runs as</th><th>Talks to</th><th>What stops misuse</th></tr></thead><tbody>{rows}</tbody></table>
</div></section>
<section class="band"><div class="wrap">
<h2>Designed, not built yet</h2>
<div class="later"><span>Slack heartbeat, and hint, pause, take over and close buttons</span><span>The model plan on gpt-6-luna</span><span>Kill switch read again on the write call</span><span>Waiting for the rollout to finish</span><span>OTel traces from triage itself</span><span>Scale and Rollback steps</span></div>
</div></section>
<script>
{{
const W={W},MIN=.2,MAX=4;
const pano=document.getElementById('pano'),svg=pano.querySelector('svg'),out=document.getElementById('zval');
let z=1,fitMode=false;
const fitZ=()=>pano.clientWidth/W;
const zoom=(nz,ax,ay,fm=false)=>{{
  fitMode=fm;
  nz=Math.min(MAX,Math.max(Math.min(MIN,fitZ()),nz));
  const r=pano.getBoundingClientRect();
  if(ax==null)ax=pano.clientWidth/2;if(ay==null)ay=pano.clientHeight/2;
  const px=(pano.scrollLeft+ax)/z,py=(pano.scrollTop+ay)/z;
  z=nz;svg.style.width=(W*z)+'px';
  pano.scrollLeft=px*z-ax;pano.scrollTop=py*z-ay;
  out.value=Math.round(z*100)+'%';
  try{{localStorage.setItem('pano-zoom',fm?'':String(z))}}catch(_){{}}
}};
document.getElementById('zin').addEventListener('click',()=>zoom(z*1.25));
document.getElementById('zout').addEventListener('click',()=>zoom(z/1.25));
document.getElementById('zfit').addEventListener('click',()=>zoom(fitZ(),0,0,true));
document.getElementById('z100').addEventListener('click',()=>zoom(1));
pano.addEventListener('wheel',ev=>{{
  if(!ev.ctrlKey&&!ev.metaKey)return;
  ev.preventDefault();const r=pano.getBoundingClientRect();
  zoom(z*Math.exp(-ev.deltaY*.0025),ev.clientX-r.left,ev.clientY-r.top);
}},{{passive:false}});
pano.addEventListener('dblclick',ev=>{{const r=pano.getBoundingClientRect();zoom(ev.shiftKey?z/1.6:z*1.6,ev.clientX-r.left,ev.clientY-r.top)}});
pano.addEventListener('keydown',ev=>{{
  const k=ev.key;
  if(k==='+'||k==='='){{zoom(z*1.25);ev.preventDefault()}}
  else if(k==='-'||k==='_'){{zoom(z/1.25);ev.preventDefault()}}
  else if(k==='0'){{zoom(fitZ(),0,0,true);ev.preventDefault()}}
}});
const pts=new Map();let drag=null,pinch=null;
pano.addEventListener('pointerdown',ev=>{{
  pts.set(ev.pointerId,{{x:ev.clientX,y:ev.clientY}});
  if(pts.size===2){{const[a,b]=[...pts.values()];pinch={{d:Math.hypot(a.x-b.x,a.y-b.y),z}};drag=null;return}}
  if(ev.pointerType==='mouse'&&ev.button===0){{drag={{x:ev.clientX,y:ev.clientY,l:pano.scrollLeft,t:pano.scrollTop}};pano.classList.add('drag')}}
}});
addEventListener('pointermove',ev=>{{
  if(pts.has(ev.pointerId))pts.set(ev.pointerId,{{x:ev.clientX,y:ev.clientY}});
  if(pinch&&pts.size===2){{const[a,b]=[...pts.values()];const r=pano.getBoundingClientRect();
    zoom(pinch.z*Math.hypot(a.x-b.x,a.y-b.y)/pinch.d,(a.x+b.x)/2-r.left,(a.y+b.y)/2-r.top);return}}
  if(drag){{pano.scrollLeft=drag.l-(ev.clientX-drag.x);pano.scrollTop=drag.t-(ev.clientY-drag.y)}}
}});
const up=ev=>{{pts.delete(ev.pointerId);if(pts.size<2)pinch=null;drag=null;pano.classList.remove('drag')}};
addEventListener('pointerup',up);addEventListener('pointercancel',up);
let saved=NaN;try{{saved=parseFloat(localStorage.getItem('pano-zoom'))}}catch(_){{}}
if(saved>0)zoom(saved);else zoom(fitZ(),0,0,true);
const ro=new ResizeObserver(()=>{{if(fitMode||z<fitZ())zoom(fitZ(),0,0,true)}});ro.observe(pano);
}}
</script>
</body></html>
"""
Path(__file__).with_name("index.html").write_text(page, encoding="utf-8")
print(len(page))

# ---- standalone SVG for the design repo README (GitHub shows it as an image: no web fonts,
# no page CSS, so the styles and the light colours are inside the file)
SVG_STYLE = """
text{font-family:"Hanken Grotesk","Segoe UI",Helvetica,Arial,sans-serif;fill:#111}
.bg{fill:#fff}
.cluster{fill:none;stroke:#111;stroke-width:2}
.cl{font-size:15px;font-weight:700}
.plane{fill:#d8d8d4}.plane.open{fill:none;stroke:#55554f}
.pl{font-size:13px;font-weight:700;fill:#55554f}
.sh{fill:#b9b9b4}
.bx{fill:#fff;stroke:#111;stroke-width:1.5}
.bx.in{fill:#f3f3f0}.bx.todo{stroke-dasharray:5 4;fill:#d8d8d4}.bx.note{fill:#d8d8d4;stroke:#55554f}
.bx.acc{fill:#ffe600;stroke:#111;stroke-width:2}
.lit{fill:#f3f3f0}.lit.acc{fill:#fff59a}.lit.in{fill:#fff}
.t{font-size:15px;font-weight:700}.s{font-size:12px}.bd{font-size:12px;fill:#55554f}
.ar{fill:none;stroke:#111;stroke-width:1.6}
.ar.acc{stroke:#c9b400;stroke-width:4}
.al{font-size:12px;font-weight:500;paint-order:stroke;stroke:#fff;stroke-width:5px;stroke-linejoin:round}
.al.acc{font-weight:700}
#ah path{fill:#111}#ahy path{fill:#c9b400}
"""
standalone = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" aria-label="Architecture of the agentic triage system, as built">
<title>Agentic triage system, as built</title>
<style>{SVG_STYLE}</style>
<defs>
<marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z"/></marker>
<marker id="ahy" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="4" markerHeight="4" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z"/></marker>
</defs>
<rect class="bg" x="0" y="0" width="{W}" height="{H}"/>
{svg}
</svg>
"""
target = Path(__file__).resolve().parent.parent / "images" / "system-panorama.svg"
target.parent.mkdir(exist_ok=True)
target.write_text(standalone, encoding="utf-8", newline="\n")
print("svg", len(standalone))
