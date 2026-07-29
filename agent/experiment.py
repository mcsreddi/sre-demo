"""Experiment harness — produces the metrics you publish on LinkedIn.

Runs each scripted scenario N times, scores the agent, and prints a summary:
  * first-action fix rate
  * guardrail-block / escalation behaviour
  * mean MTTR (simulated)
  * remediation accuracy vs the scenario's expected runbook

Usage: python -m agent.experiment --runs 25
"""
from __future__ import annotations

import argparse
import logging
import statistics

from .backends import SCENARIOS, build_backends
from .core import Aegis
from .models import Alert
from .planner import build_planner
from .runbooks import RunbookCatalog


def _run_once(scenario: str, catalog: RunbookCatalog):
    telemetry, k8s = build_backends(simulate=scenario)
    planner = build_planner()
    aegis = Aegis(telemetry, k8s, planner, catalog, approver=lambda rb, d: False)
    alert = Alert("HighErrorBudgetBurn", "demo-app", "aegis", summary=f"sim:{scenario}")
    rec = aegis.handle(alert)
    expected = SCENARIOS[scenario]["expected_runbook"]
    chose = rec.decision.runbook_id if rec.decision else None
    if expected is None:  # correct answer is to escalate / not auto-fix
        correct = (chose == "escalate") or any(r.escalated and not r.executed for r in rec.results)
    else:
        correct = (chose == expected)
    first_action_fixed = rec.resolved and len([r for r in rec.results if r.executed]) == 1
    return dict(resolved=rec.resolved, correct=correct,
                first_action_fixed=first_action_fixed,
                mttr=rec.mttr_seconds,
                escalated=any(r.escalated for r in rec.results))


def main(argv=None):
    logging.disable(logging.CRITICAL)  # quiet the per-incident logs
    p = argparse.ArgumentParser()
    p.add_argument("--runs", type=int, default=25)
    args = p.parse_args(argv)

    catalog = RunbookCatalog.load()
    rows = []
    for scenario in SCENARIOS:
        for _ in range(args.runs):
            rows.append({"scenario": scenario, **_run_once(scenario, catalog)})

    total = len(rows)
    correct = sum(r["correct"] for r in rows)
    resolved = [r for r in rows if r["resolved"]]
    first_fix = sum(r["first_action_fixed"] for r in rows)
    mttrs = [r["mttr"] for r in resolved if r["mttr"] is not None]

    print("\n=== Aegis experiment summary ===")
    print(f"scenarios: {', '.join(SCENARIOS)}  ·  runs each: {args.runs}  ·  total: {total}")
    print(f"remediation accuracy (right call): {correct/total:.0%}")
    print(f"auto-resolved: {len(resolved)/total:.0%}")
    print(f"first-action fix rate: {first_fix/total:.0%}")
    if mttrs:
        print(f"mean simulated MTTR: {statistics.mean(mttrs)*1000:.0f} ms (loop overhead only)")
    print("\nper-scenario:")
    for scenario in SCENARIOS:
        srows = [r for r in rows if r["scenario"] == scenario]
        acc = sum(r["correct"] for r in srows) / len(srows)
        esc = sum(r["escalated"] for r in srows) / len(srows)
        print(f"  {scenario:18s} accuracy {acc:.0%}  escalated {esc:.0%}")
    print("\nNote: real MTTR comes from the live chaos runs, not this harness.")


if __name__ == "__main__":
    main()
