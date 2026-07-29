"""The planner — turns evidence + the runbook catalog into a Decision.

Two implementations:
  * StubPlanner    — deterministic heuristics, no API key. Great for CI/offline.
  * AnthropicPlanner — asks an LLM to reason and pick a runbook id.

Both are constrained to return a runbook id that exists in the catalog; the
LLM never produces executable commands.
"""
from __future__ import annotations

import json
import os
import re

from .models import Alert, Decision, Evidence
from .runbooks import RunbookCatalog

SYSTEM_PROMPT = """You are Aegis, an SRE incident-response assistant for Kubernetes.
You are given: an alert, observed evidence, and a fixed catalog of remediation
runbooks. Your job is to (a) state the most likely root cause in one or two
sentences, and (b) choose EXACTLY ONE runbook id from the catalog, or the
special value "escalate" if no runbook is appropriate or it would be unsafe.

Rules:
- You may ONLY return a runbook id that appears in the catalog, or "escalate".
- Never invent commands. Never choose a high-risk runbook unless containment is
  clearly justified; a human will still have to approve it.
- Prefer the least destructive action that addresses the evidence.
- If the evidence is ambiguous or points to a cause no runbook fixes (e.g.
  missing config/secret, data corruption), choose "escalate".

Respond ONLY with JSON:
{"hypothesis": "...", "runbook_id": "...", "confidence": 0.0-1.0, "rationale": "..."}"""


def _user_prompt(alert: Alert, evidence: Evidence, catalog: RunbookCatalog) -> str:
    return (
        f"ALERT: {alert.name} on {alert.namespace}/{alert.service}\n"
        f"{alert.summary}\n\n"
        f"EVIDENCE:\n{evidence.to_prompt()}\n\n"
        f"RUNBOOK CATALOG (choose one id, or 'escalate'):\n{catalog.to_prompt()}\n"
    )


class StubPlanner:
    """Heuristic planner — no LLM. Mirrors the reasoning a human would apply."""

    def decide(self, alert: Alert, evidence: Evidence, catalog: RunbookCatalog) -> Decision:
        ev = evidence
        # Ambiguous / non-fixable causes => escalate.
        joined = " ".join(ev.log_signatures).lower()
        if "configmap" in joined or "secret" in joined or "not found" in joined:
            return Decision("escalate", "Missing config/secret dependency — no safe "
                            "automated remediation.", 0.7, "Config/secret issues need a human.")
        if ev.recent_deploy and ev.error_rate > 0.2:
            return Decision("rollback_last_good", "Error spike began right after a new "
                            "rollout; previous revision was healthy.", 0.8,
                            "Recent deploy + high error rate is the classic bad-deploy signature.")
        if ev.oomkills >= 2:
            return Decision("scale_out", "Pods OOMKilling under memory pressure.", 0.7,
                            "Scaling out dilutes per-pod pressure while a fix is prepared.")
        if ev.p95_latency_ms > 1000:
            return Decision("disable_feature_flag", "Latency from a slow downstream "
                            "dependency.", 0.65, "Shed the slow code path via feature flag.")
        return Decision("restart_rollout", "Transient state; a rolling restart should clear it.",
                        0.4, "No deploy and no clear saturation — try the least invasive action.")


class AnthropicPlanner:
    """LLM planner via the Anthropic API."""

    def __init__(self, model: str = "claude-sonnet-4-6"):
        from anthropic import Anthropic  # imported lazily
        self.client = Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
        self.model = model

    def decide(self, alert: Alert, evidence: Evidence, catalog: RunbookCatalog) -> Decision:
        msg = self.client.messages.create(
            model=self.model,
            max_tokens=400,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": _user_prompt(alert, evidence, catalog)}],
        )
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        data = _extract_json(text)
        rb = data.get("runbook_id", "escalate")
        # Hard constraint: never trust an id outside the catalog.
        if rb != "escalate" and rb not in catalog.ids():
            rb = "escalate"
        return Decision(rb, data.get("hypothesis", ""), float(data.get("confidence", 0.0)),
                        data.get("rationale", ""))


def _extract_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.DOTALL)
    return json.loads(m.group(0)) if m else {"runbook_id": "escalate"}


def build_planner() -> "StubPlanner | AnthropicPlanner":
    mode = os.getenv("AEGIS_LLM", "auto")
    if mode == "stub" or (mode == "auto" and not os.getenv("ANTHROPIC_API_KEY")):
        return StubPlanner()
    return AnthropicPlanner(os.getenv("AEGIS_MODEL", "claude-sonnet-4-6"))
