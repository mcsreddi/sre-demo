"""Audit log + auto-generated postmortem.

Every incident produces (a) a structured JSON audit record and (b) a human
readable markdown postmortem. This is the 'trust' artifact — it shows exactly
what the agent saw, what it decided, and what happened.
"""
from __future__ import annotations

import json
import os
import time

from .models import IncidentRecord

_AUDIT_DIR = os.getenv("AEGIS_AUDIT_DIR", "audit")
_PM_DIR = os.getenv("AEGIS_POSTMORTEM_DIR", "postmortems")


def write_audit(rec: IncidentRecord) -> str:
    os.makedirs(_AUDIT_DIR, exist_ok=True)
    ts = time.strftime("%Y%m%dT%H%M%S", time.localtime(rec.started_at))
    path = os.path.join(_AUDIT_DIR, f"{ts}-{rec.alert.service}.json")
    with open(path, "w") as f:
        json.dump(rec.as_dict(), f, indent=2, default=str)
    return path


def write_postmortem(rec: IncidentRecord) -> str:
    os.makedirs(_PM_DIR, exist_ok=True)
    ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(rec.started_at))
    fname = time.strftime("%Y%m%dT%H%M%S", time.localtime(rec.started_at))
    path = os.path.join(_PM_DIR, f"{fname}-{rec.alert.service}.md")

    a, e, d = rec.alert, rec.evidence, rec.decision
    status = "✅ Auto-resolved" if rec.resolved else "⚠️ Escalated to human"
    mttr = f"{rec.mttr_seconds:.0f}s" if rec.mttr_seconds is not None else "n/a"

    lines = [
        f"# Postmortem — {a.service} ({ts})",
        "",
        f"**Status:** {status}  ·  **MTTR:** {mttr}  ·  **Responder:** Aegis (automated)",
        "",
        "## Alert",
        f"- `{a.name}` on `{a.namespace}/{a.service}` (severity: {a.severity})",
        f"- {a.summary}" if a.summary else "",
        "",
        "## Evidence gathered",
        f"```\n{e.to_prompt()}\n```" if e else "_none_",
        "",
        "## Diagnosis",
        f"**Hypothesis:** {d.hypothesis}" if d else "_none_",
        f"**Confidence:** {d.confidence:.0%}" if d else "",
        f"**Rationale:** {d.rationale}" if d else "",
        f"**Chosen runbook:** `{d.runbook_id}`" if d else "",
        "",
        "## Actions & guardrails",
    ]
    for r in rec.results:
        if r.executed:
            lines.append(f"- ✅ Executed `{r.runbook_id}` — {r.detail}")
        elif r.escalated:
            lines.append(f"- 🙋 Escalated: {r.blocked_reason}")
        else:
            lines.append(f"- 🛡️ Blocked `{r.runbook_id}` — {r.blocked_reason}")
        if r.dry_run_diff:
            lines.append("  <details><summary>dry-run diff</summary>\n\n  ```\n  "
                         + r.dry_run_diff.replace(chr(10), chr(10) + '  ')
                         + "\n  ```\n  </details>")
    lines += [
        "",
        "## Follow-ups",
        "- [ ] Confirm root cause and add a regression test",
        "- [ ] Review whether the chosen runbook should remain in the allowlist",
        "",
        "_Generated automatically by Aegis. Review before sharing externally._",
    ]
    with open(path, "w") as f:
        f.write("\n".join(line for line in lines if line is not None))
    return path
