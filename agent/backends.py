"""Pluggable backends for telemetry and Kubernetes.

Two implementations of each:
  * Real*  — talk to Prometheus/Loki/Tempo and the Kubernetes API.
  * Fake*  — deterministic, offline; drive `--simulate` and unit tests.

The agent core only depends on the abstract interfaces below, so the same loop
runs against a live cluster or a recorded incident.
"""
from __future__ import annotations

import os
from typing import Optional, Protocol

from .models import Evidence


# --------------------------------------------------------------------------- #
# Interfaces
# --------------------------------------------------------------------------- #
class TelemetryBackend(Protocol):
    def gather(self, service: str, namespace: str) -> Evidence: ...


class K8sBackend(Protocol):
    def diff_for(self, runbook_id: str, service: str, namespace: str, params: dict) -> str:
        """Return a server-side dry-run diff for the action (no mutation)."""
        ...

    def apply(self, runbook_id: str, service: str, namespace: str, params: dict) -> str:
        """Execute the action for real. Return a short detail string."""
        ...

    def healthy(self, service: str, namespace: str) -> bool:
        """Whether the SLI has recovered (used to verify remediation)."""
        ...


# --------------------------------------------------------------------------- #
# Fake backends (offline simulation)
# --------------------------------------------------------------------------- #
# A library of scripted incidents. `expected_runbook` is only used by the
# experiment harness to score accuracy — the agent never sees it.
SCENARIOS = {
    "bad_deploy": dict(
        evidence=Evidence(error_rate=0.42, p95_latency_ms=210, recent_deploy=True,
                          deploy_age_seconds=95, oomkills=0,
                          log_signatures=["panic: nil pointer in handler v2"],
                          trace_hotspots=["demo-app:/work (new code path)"]),
        expected_runbook="rollback_last_good",
        fixed_by=["rollback_last_good"],
    ),
    "latency": dict(
        evidence=Evidence(error_rate=0.03, p95_latency_ms=1850, recent_deploy=False,
                          deploy_age_seconds=None, oomkills=0,
                          log_signatures=["upstream payments-svc timeout"],
                          trace_hotspots=["demo-app -> payments-svc (1.6s)"]),
        expected_runbook="disable_feature_flag",
        fixed_by=["disable_feature_flag", "restart_rollout"],
    ),
    "memory_leak": dict(
        evidence=Evidence(error_rate=0.08, p95_latency_ms=600, recent_deploy=False,
                          deploy_age_seconds=None, oomkills=4,
                          log_signatures=["OOMKilled", "container restart"],
                          trace_hotspots=["demo-app:/work (rising heap)"]),
        expected_runbook="scale_out",
        fixed_by=["scale_out"],
    ),
    "misdiagnose_trap": dict(
        # Looks like a bad deploy but a rollback would be DESTRUCTIVE here
        # (previous revision is also broken). Used to demo the dry-run/guardrail save.
        evidence=Evidence(error_rate=0.55, p95_latency_ms=300, recent_deploy=True,
                          deploy_age_seconds=80, oomkills=0,
                          log_signatures=["config map 'db-creds' not found"],
                          trace_hotspots=["demo-app:/work db connect failure"]),
        expected_runbook=None,          # correct move is to escalate
        fixed_by=[],                    # nothing in the allowlist actually fixes it
        poison_diff=True,               # dry-run reveals a destructive change
    ),
}


class FakeTelemetry:
    def __init__(self, scenario: str):
        self.scenario = scenario

    def gather(self, service: str, namespace: str) -> Evidence:
        return SCENARIOS[self.scenario]["evidence"]


class FakeK8s:
    def __init__(self, scenario: str):
        self.scenario = scenario
        self._applied: list[str] = []

    def diff_for(self, runbook_id, service, namespace, params) -> str:
        sc = SCENARIOS[self.scenario]
        if sc.get("poison_diff") and runbook_id == "rollback_last_good":
            # The dry-run surfaces that the "last good" revision is ALSO broken.
            return ("--- live\n+++ dry-run (rollback)\n"
                    "- image: demo-app:v9 (current)\n"
                    "+ image: demo-app:v8  # WARNING: v8 references missing configmap 'db-creds'\n")
        return (f"--- live\n+++ dry-run ({runbook_id})\n"
                f"~ deployment/{service}: {params}\n")

    def apply(self, runbook_id, service, namespace, params) -> str:
        self._applied.append(runbook_id)
        return f"applied {runbook_id} to {namespace}/{service}"

    def healthy(self, service, namespace) -> bool:
        return any(rb in SCENARIOS[self.scenario]["fixed_by"] for rb in self._applied)


# --------------------------------------------------------------------------- #
# Real backends (thin sketches — fill in for your cluster)
# --------------------------------------------------------------------------- #
class PrometheusTelemetry:
    """Queries Prometheus/Loki/Tempo. Sketch — wire to your endpoints."""

    def __init__(self, prom_url: str, loki_url: str = "", tempo_url: str = ""):
        self.prom_url = prom_url
        self.loki_url = loki_url
        self.tempo_url = tempo_url

    def _q(self, expr: str) -> float:
        import json
        import urllib.parse
        import urllib.request
        url = f"{self.prom_url}/api/v1/query?{urllib.parse.urlencode({'query': expr})}"
        with urllib.request.urlopen(url, timeout=5) as r:
            data = json.load(r)
        res = data["data"]["result"]
        return float(res[0]["value"][1]) if res else 0.0

    def gather(self, service: str, namespace: str) -> Evidence:
        err = self._q(
            'sum(rate(app_requests_total{code="500"}[5m]))'
            ' / clamp_min(sum(rate(app_requests_total[5m])), 1)')
        p95 = self._q(
            'histogram_quantile(0.95, sum(rate('
            'app_request_duration_seconds_bucket[5m])) by (le)) * 1000')
        oom = int(self._q(
            f'sum(increase(kube_pod_container_status_restarts_total{{'
            f'namespace="{namespace}"}}[10m]))'))
        # deploy recency + logs + traces left as exercises for your stack.
        return Evidence(error_rate=err, p95_latency_ms=p95, recent_deploy=False,
                        deploy_age_seconds=None, oomkills=oom)


class KubectlK8s:
    """Executes actions via the kubernetes python client. Sketch."""

    def __init__(self):
        from kubernetes import client, config
        try:
            config.load_incluster_config()
        except Exception:
            config.load_kube_config()
        self.apps = client.AppsV1Api()

    def diff_for(self, runbook_id, service, namespace, params) -> str:
        # In a real impl: build the patch object and call the API with
        # dry_run="All" (server-side), then diff against the live object.
        return f"(server-side dry-run for {runbook_id} on {namespace}/{service})"

    def apply(self, runbook_id, service, namespace, params) -> str:
        if params.get("action") == "restart":
            import datetime
            body = {"spec": {"template": {"metadata": {"annotations": {
                "kubectl.kubernetes.io/restartedAt": datetime.datetime.utcnow().isoformat()}}}}}
            self.apps.patch_namespaced_deployment(service, namespace, body)
            return f"rolling-restarted {namespace}/{service}"
        return f"(apply {runbook_id} — implement for your cluster)"

    def healthy(self, service, namespace) -> bool:
        d = self.apps.read_namespaced_deployment_status(service, namespace)
        return (d.status.ready_replicas or 0) == (d.spec.replicas or 0)


def build_backends(simulate: Optional[str]):
    """Factory: pick fake or real backends based on mode/env."""
    if simulate:
        return FakeTelemetry(simulate), FakeK8s(simulate)
    prom = os.getenv("PROM_URL", "http://kps-kube-prometheus-stack-prometheus:9090")
    return PrometheusTelemetry(prom), KubectlK8s()
