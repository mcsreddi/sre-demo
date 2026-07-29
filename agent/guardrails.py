"""Guardrails — the part that makes giving an agent cluster access defensible.

A remediation must clear EVERY check below before it executes:
  1. allowlist       — the runbook id must exist in the catalog
  2. blast radius    — at most N actions per incident, cooldown enforced
  3. approval gate   — high-risk runbooks always require a human ✅
  4. dry-run + diff  — server-side dry-run must succeed and not look destructive

Anything that fails => the action is blocked and the incident is escalated.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Optional

from .runbooks import Runbook, RunbookCatalog

# Patterns in a dry-run diff that should never be auto-applied.
_DESTRUCTIVE_PATTERNS = [
    r"\bWARNING\b",
    r"missing configmap",
    r"missing secret",
    r"\-\s*persistentvolumeclaim",   # removing a PVC
    r"replicas:\s*0",                # accidental scale-to-zero (unless intended)
    r"\bDelete\b",
]


@dataclass
class GuardrailVerdict:
    allowed: bool
    needs_approval: bool
    reason: str
    dry_run_diff: Optional[str] = None


class Guardrails:
    def __init__(self, catalog: RunbookCatalog, k8s, approver=None):
        self.catalog = catalog
        self.k8s = k8s
        self.approver = approver  # callable(runbook, diff) -> bool; None => deny
        d = catalog.defaults
        self.max_actions = d.get("max_actions_per_incident", 1)
        self.cooldown = d.get("cooldown_seconds", 300)
        self._action_count = 0
        self._last_action_at = 0.0

    def check(self, runbook_id: str, service: str, namespace: str) -> GuardrailVerdict:
        # 1. allowlist
        rb: Optional[Runbook] = self.catalog.get(runbook_id)
        if rb is None:
            return GuardrailVerdict(False, False,
                                    f"runbook '{runbook_id}' is not in the allowlist")

        # 2. blast radius
        if self._action_count >= self.max_actions:
            return GuardrailVerdict(False, False,
                                    "blast-radius limit reached for this incident")
        if time.time() - self._last_action_at < self.cooldown and self._action_count > 0:
            return GuardrailVerdict(False, False, "cooldown active")

        # 3. enforced namespace
        ns = rb.params.get("namespace", self.catalog.defaults.get("namespace", namespace))
        if ns != namespace and "namespace" in rb.params:
            return GuardrailVerdict(False, False, "namespace mismatch — refusing")

        # 4. dry-run + diff inspection
        params = {**rb.params, "action": rb.action}
        diff = self.k8s.diff_for(runbook_id, service, namespace, params)
        if self._looks_destructive(diff):
            return GuardrailVerdict(False, False,
                                    "dry-run diff looks destructive — blocked", diff)

        # 5. approval gate for high-risk
        if rb.requires_approval:
            ok = bool(self.approver and self.approver(rb, diff))
            if not ok:
                return GuardrailVerdict(False, True,
                                        "high-risk action requires human approval", diff)

        return GuardrailVerdict(True, rb.requires_approval, "passed all guardrails", diff)

    def record_action(self):
        self._action_count += 1
        self._last_action_at = time.time()

    @staticmethod
    def _looks_destructive(diff: str) -> bool:
        return any(re.search(p, diff, re.IGNORECASE) for p in _DESTRUCTIVE_PATTERNS)
