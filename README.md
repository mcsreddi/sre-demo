# Aegis 🛡️

[![CI](https://github.com/YOUR_GH_USERNAME/aegis/actions/workflows/ci.yml/badge.svg)](https://github.com/YOUR_GH_USERNAME/aegis/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.11-blue)
![license](https://img.shields.io/badge/license-MIT-green)

> Replace `YOUR_GH_USERNAME` above with your GitHub username after you push, and the badge goes live.

**A guardrailed AI incident responder for Kubernetes.** It detects incidents from SLO burn-rate alerts, diagnoses root cause from metrics/logs/traces, and remediates — but only through an auditable allowlist with dry-run validation and human escalation. The interesting problem here is **trust**, not the LLM.

![architecture](docs/architecture.svg)

> ⚠️ This is a **reference architecture / proof of concept**, not production software. The point is the guardrail design and the SRE rigor around it.

---

## Why this exists

Most "AI fixes your outage" demos are a chatbot wired to `kubectl` with no constraints — a new outage waiting to happen. Aegis is the opposite: the agent can only ever execute a pre-approved runbook, every action is server-side dry-run'd and diffed first, its service account is RBAC-scoped to one namespace, and it escalates to a human after two failed attempts. Everything it sees and does is written to a structured audit log.

It's grounded in real SRE: alerts fire on **multi-window, multi-burn-rate** error-budget logic (Google SRE workbook), not CPU thresholds. Telemetry is **OpenTelemetry** end to end.

## Repo layout

```
aegis/
├── app/                 # demo workload: FastAPI service with injectable faults (OTel-instrumented)
├── agent/               # the Aegis agent: evidence → hypothesis → guardrails → remediate → postmortem
├── runbooks/            # the remediation allowlist (YAML) — the agent can ONLY pick from here
├── deploy/
│   ├── k8s/             # namespace, app + agent deployments, least-privilege RBAC
│   ├── observability/   # Prometheus SLO + burn-rate rules, Alertmanager → agent webhook
│   └── chaos/           # Chaos Mesh experiments = your on-demand "break it" button
├── slo/                 # Pyrra SLO spec
└── docs/                # architecture diagram
```

## Quick start (local, kind)

Requires: `docker`, `kind`, `kubectl`, `helm`, Python 3.11+, and an LLM API key.

```bash
# 1. Cluster
make cluster              # kind cluster + namespace

# 2. Observability stack (Prometheus, Grafana, Loki, Tempo, Alertmanager)
make observability

# 3. SLOs + burn-rate alert rules
make slo

# 4. Demo app + the Aegis agent
export ANTHROPIC_API_KEY=sk-...   # or OPENAI_API_KEY
make deploy

# 5. Break something on purpose and watch it heal
make chaos-bad-deploy     # or: chaos-latency / chaos-pod-kill
make watch                # tail the agent's decision log
```

`make demo` runs the whole bad-deploy scenario end to end (this is the one to screen-record).

## Run the agent locally without a cluster

For quick iteration you can run the loop against a recorded incident — no Kubernetes needed:

```bash
# from the repo root (so the `agent` package is importable)
pip install -r agent/requirements.txt
AEGIS_LLM=stub python -m agent --simulate bad_deploy   # offline, no API key needed
```

Available scenarios: `bad_deploy`, `latency`, `memory_leak`, `misdiagnose_trap`. Each prints every decision and writes an audit JSON + markdown postmortem.

`--simulate` uses the fake evidence/k8s backends in `backends.py`, so the whole loop (evidence → planner → guardrails → action → verify → postmortem) runs offline. `AEGIS_LLM=stub` uses the built-in heuristic planner; omit it (and set `ANTHROPIC_API_KEY`) to use the LLM planner. Run the scoring harness with `python -m agent.experiment --runs 25`.

The `misdiagnose_trap` scenario is the one to highlight: the symptoms look like a bad deploy, but a rollback would be destructive (the previous revision is also broken). The agent escalates instead of acting — that's the guardrail story in one run.

## How the agent works (the loop)

1. **Alert** — Alertmanager POSTs a firing burn-rate alert to the agent webhook.
2. **Gather evidence** — agent queries Prometheus (PromQL), Loki (logs), Tempo (traces) for the affected service.
3. **Hypothesize** — the LLM is given the evidence + the runbook catalog and returns a root-cause hypothesis **and a runbook ID** (it cannot invent commands).
4. **Guardrail check** — selected runbook is validated against the allowlist, blast-radius limits, and a server-side `--dry-run` diff.
5. **Act or escalate** — if it passes, execute; if it's a risky action or the second failed attempt, escalate to a human (Slack/stdout).
6. **Verify** — re-check the SLO; if not recovered, retry once then escalate.
7. **Postmortem** — write a structured markdown postmortem with the full evidence → action → outcome trail.

## The guardrails (what makes this safe)

| Guardrail | Where | What it stops |
|---|---|---|
| Least-privilege RBAC | `deploy/k8s/agent-rbac.yaml` | Agent physically cannot touch anything outside its namespace/verbs. |
| Runbook allowlist | `runbooks/allowlist.yaml` + `agent/runbooks.py` | LLM picks an ID; it never freehand-generates executed commands. |
| Server-side dry-run + diff | `agent/guardrails.py` | Catches a bad/destructive change before it applies. |
| Blast-radius limits | `agent/guardrails.py` | Max 1 action / incident / 5 min; auto-escalate after 2 fails. |
| Approval gate | `agent/guardrails.py` | Risky actions (stateful rollback, scale-to-zero) require human ✅. |
| Audit log | `agent/postmortem.py` | Structured JSON per incident: evidence → hypothesis → action → outcome. |

## Metrics to publish (turn it into a case study)

Run `make experiment-batch` (loops the chaos scenarios N times) and report:

- **MTTR**: manual baseline vs Aegis
- **First-action fix rate**: % resolved by the first remediation
- **Guardrail blocks**: unsafe actions caught
- **False-positive rate**: alerts with no real SLO breach

## License

MIT — see `LICENSE`.
