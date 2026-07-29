"""Shared data structures for the Aegis agent."""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any, Optional


@dataclass
class Alert:
    """A firing SLO burn-rate alert (from Alertmanager)."""
    name: str
    service: str
    namespace: str
    severity: str = "page"
    summary: str = ""
    labels: dict[str, str] = field(default_factory=dict)
    fired_at: float = field(default_factory=time.time)


@dataclass
class Evidence:
    """Everything the agent observed before deciding."""
    error_rate: float
    p95_latency_ms: float
    recent_deploy: bool
    deploy_age_seconds: Optional[float]
    oomkills: int
    log_signatures: list[str] = field(default_factory=list)
    trace_hotspots: list[str] = field(default_factory=list)

    def to_prompt(self) -> str:
        recent = "yes" if self.recent_deploy else "no"
        age = f"{self.deploy_age_seconds:.0f}s ago" if self.deploy_age_seconds else "n/a"
        return (
            f"- error_rate: {self.error_rate:.1%}\n"
            f"- p95_latency_ms: {self.p95_latency_ms:.0f}\n"
            f"- recent_deploy: {recent} ({age})\n"
            f"- oomkills (last 10m): {self.oomkills}\n"
            f"- log_signatures: {', '.join(self.log_signatures) or 'none'}\n"
            f"- trace_hotspots: {', '.join(self.trace_hotspots) or 'none'}"
        )


@dataclass
class Decision:
    """The agent's chosen course of action."""
    runbook_id: str
    hypothesis: str
    confidence: float
    rationale: str


@dataclass
class ActionResult:
    runbook_id: str
    executed: bool
    escalated: bool
    blocked_reason: Optional[str]
    dry_run_diff: Optional[str]
    detail: str = ""


@dataclass
class IncidentRecord:
    """The full audit trail for one incident."""
    alert: Alert
    evidence: Optional[Evidence] = None
    decision: Optional[Decision] = None
    results: list[ActionResult] = field(default_factory=list)
    resolved: bool = False
    mttr_seconds: Optional[float] = None
    started_at: float = field(default_factory=time.time)

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d
