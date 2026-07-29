"""Alertmanager webhook receiver.

Alertmanager POSTs firing alerts here; each becomes an incident handled by the
core loop. Run with: python -m agent --serve
"""
from __future__ import annotations

import logging
import os

import uvicorn
from fastapi import FastAPI, Request

from .backends import build_backends
from .core import Aegis
from .models import Alert
from .planner import build_planner
from .runbooks import RunbookCatalog

log = logging.getLogger("aegis")
app = FastAPI(title="aegis-agent")

_catalog = RunbookCatalog.load()
_telemetry, _k8s = build_backends(simulate=None)
_planner = build_planner()
_aegis = Aegis(_telemetry, _k8s, _planner, _catalog)


@app.get("/healthz")
def healthz():
    return {"ok": True, "runbooks": _catalog.ids()}


@app.post("/alert")
async def alert(request: Request):
    """Receive an Alertmanager webhook payload and handle each firing alert."""
    payload = await request.json()
    handled = []
    for a in payload.get("alerts", []):
        if a.get("status") != "firing":
            continue
        labels = a.get("labels", {})
        annotations = a.get("annotations", {})
        alert_obj = Alert(
            name=labels.get("alertname", "unknown"),
            service=labels.get("service", labels.get("deployment", "demo-app")),
            namespace=labels.get("namespace", "aegis"),
            severity=labels.get("severity", "page"),
            summary=annotations.get("summary", ""),
            labels=labels,
        )
        rec = _aegis.handle(alert_obj)
        handled.append({"service": alert_obj.service, "resolved": rec.resolved})
    return {"handled": handled}


def serve():
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8090")))
