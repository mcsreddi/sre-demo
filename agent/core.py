"""The Aegis control loop: alert -> evidence -> decide -> guard -> act -> verify -> postmortem."""
from __future__ import annotations

import logging
import time

from .guardrails import Guardrails
from .models import ActionResult, Alert, IncidentRecord
from .postmortem import write_audit, write_postmortem
from .runbooks import RunbookCatalog

log = logging.getLogger("aegis")


class Aegis:
    def __init__(self, telemetry, k8s, planner, catalog: RunbookCatalog, approver=None):
        self.telemetry = telemetry
        self.k8s = k8s
        self.planner = planner
        self.catalog = catalog
        self.guardrails = Guardrails(catalog, k8s, approver=approver)
        self.max_attempts = catalog.defaults.get("escalate_after_failures", 2)

    def handle(self, alert: Alert) -> IncidentRecord:
        rec = IncidentRecord(alert=alert)
        log.info("📟 incident opened: %s on %s/%s", alert.name, alert.namespace, alert.service)

        # 1. gather evidence
        rec.evidence = self.telemetry.gather(alert.service, alert.namespace)
        log.info("🔎 evidence:\n%s", rec.evidence.to_prompt())

        # 2. decide
        rec.decision = self.planner.decide(alert, rec.evidence, self.catalog)
        log.info("🧠 hypothesis: %s", rec.decision.hypothesis)
        log.info("🧠 chosen runbook: %s (confidence %.0f%%)",
                 rec.decision.runbook_id, rec.decision.confidence * 100)

        if rec.decision.runbook_id == "escalate":
            rec.results.append(ActionResult(
                runbook_id="escalate", executed=False, escalated=True,
                blocked_reason="planner chose to escalate (no safe automated fix)",
                dry_run_diff=None))
            return self._finish(rec, resolved=False)

        # 3-6. attempt remediation under guardrails, verify, retry/escalate
        for attempt in range(1, self.max_attempts + 1):
            verdict = self.guardrails.check(
                rec.decision.runbook_id, alert.service, alert.namespace)

            if not verdict.allowed:
                log.warning("🛡️ guardrail blocked: %s", verdict.reason)
                rec.results.append(ActionResult(
                    runbook_id=rec.decision.runbook_id, executed=False,
                    escalated=verdict.needs_approval, blocked_reason=verdict.reason,
                    dry_run_diff=verdict.dry_run_diff))
                return self._finish(rec, resolved=False)

            # execute
            detail = self.k8s.apply(
                rec.decision.runbook_id, alert.service, alert.namespace,
                {**self.catalog.get(rec.decision.runbook_id).params})
            self.guardrails.record_action()
            log.info("⚙️ executed %s: %s", rec.decision.runbook_id, detail)
            rec.results.append(ActionResult(
                runbook_id=rec.decision.runbook_id, executed=True, escalated=False,
                blocked_reason=None, dry_run_diff=verdict.dry_run_diff, detail=detail))

            # verify against the SLI
            if self._verify_recovery(alert):
                log.info("✅ recovered after attempt %d", attempt)
                return self._finish(rec, resolved=True)
            log.warning("↩️ not recovered after attempt %d", attempt)

        # exhausted attempts
        rec.results.append(ActionResult(
            runbook_id=rec.decision.runbook_id, executed=False, escalated=True,
            blocked_reason=f"not recovered after {self.max_attempts} attempts", dry_run_diff=None))
        return self._finish(rec, resolved=False)

    # --- helpers ---------------------------------------------------------- #
    def _verify_recovery(self, alert: Alert, timeout: float = 30.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.k8s.healthy(alert.service, alert.namespace):
                return True
            time.sleep(1 if timeout > 5 else 0)
            if timeout <= 1:  # simulation mode: don't actually sleep long
                break
        return self.k8s.healthy(alert.service, alert.namespace)

    def _finish(self, rec: IncidentRecord, resolved: bool) -> IncidentRecord:
        rec.resolved = resolved
        rec.mttr_seconds = time.time() - rec.started_at if resolved else None
        audit = write_audit(rec)
        pm = write_postmortem(rec)
        log.info("📝 audit: %s", audit)
        log.info("📝 postmortem: %s", pm)
        log.info("%s incident closed\n", "✅" if resolved else "⚠️")
        return rec
