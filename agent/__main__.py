"""Entrypoint.

  python -m agent --simulate bad_deploy      # run one scripted incident offline
  python -m agent --serve                     # run the Alertmanager webhook server
"""
from __future__ import annotations

import argparse
import logging
import sys

from .backends import SCENARIOS, build_backends
from .core import Aegis
from .models import Alert
from .planner import build_planner
from .runbooks import RunbookCatalog


def _setup_logging():
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)


def _auto_approve(runbook, diff) -> bool:
    """Demo approver. In production, wire this to a Slack interactive approval."""
    print(f"\n🙋 APPROVAL REQUIRED for high-risk runbook '{runbook.id}'.")
    print("   (demo mode: denying — a human would approve in Slack)\n")
    return False


def run_simulation(scenario: str) -> int:
    if scenario not in SCENARIOS:
        print(f"unknown scenario '{scenario}'. options: {', '.join(SCENARIOS)}")
        return 2
    catalog = RunbookCatalog.load()
    telemetry, k8s = build_backends(simulate=scenario)
    planner = build_planner()
    aegis = Aegis(telemetry, k8s, planner, catalog, approver=_auto_approve)

    alert = Alert(
        name="HighErrorBudgetBurn", service="demo-app", namespace="aegis",
        severity="page", summary=f"[simulated:{scenario}] fast-burn alert firing")
    rec = aegis.handle(alert)
    return 0 if rec.resolved or any(r.escalated for r in rec.results) else 1


def serve():
    from .webhook import serve as serve_webhook
    serve_webhook()


def main(argv=None):
    _setup_logging()
    p = argparse.ArgumentParser(prog="agent", description="Aegis incident responder")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--simulate", metavar="SCENARIO",
                   help=f"run a scripted incident offline ({', '.join(SCENARIOS)})")
    g.add_argument("--serve", action="store_true", help="run the Alertmanager webhook server")
    args = p.parse_args(argv)

    if args.simulate:
        return run_simulation(args.simulate)
    serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
