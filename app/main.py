"""Aegis demo workload.

A tiny FastAPI service with deliberately injectable faults so you have something
realistic to break during a demo. It is OpenTelemetry-instrumented (traces +
metrics) and exposes Prometheus metrics at /metrics.

Fault modes (toggle via env or the /admin endpoints):
  FAULT=none      healthy
  FAULT=latency   adds sleep to /work
  FAULT=errors    returns 500s from /work at ERROR_RATE
  FAULT=leak      leaks memory on each /work call

The SLI is the success rate of GET /work. Aegis watches its error budget.
"""
import os
import random
import threading
import time

from fastapi import FastAPI, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

# --- OpenTelemetry (traces) -------------------------------------------------
try:
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    _resource = Resource.create({"service.name": os.getenv("OTEL_SERVICE_NAME", "demo-app")})
    _provider = TracerProvider(resource=_resource)
    _endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
    if _endpoint:
        _provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=_endpoint)))
    trace.set_tracer_provider(_provider)
    tracer = trace.get_tracer("demo-app")
except Exception:  # OTel is optional for local runs
    tracer = None

# --- Prometheus metrics -----------------------------------------------------
REQS = Counter("app_requests_total", "Requests", ["endpoint", "code"])
LAT = Histogram("app_request_duration_seconds", "Latency", ["endpoint"])

app = FastAPI(title="aegis-demo-app")

_state = {
    "fault": os.getenv("FAULT", "none"),
    "error_rate": float(os.getenv("ERROR_RATE", "0.6")),
    "latency_ms": int(os.getenv("LATENCY_MS", "800")),
}
_leak: list = []  # holds references so memory genuinely grows under FAULT=leak


def _maybe_span(name: str):
    if tracer:
        return tracer.start_as_current_span(name)
    # no-op context manager
    from contextlib import nullcontext
    return nullcontext()


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/work")
def work():
    start = time.time()
    code = "200"
    with _maybe_span("work"):
        fault = _state["fault"]
        if fault == "latency":
            time.sleep(_state["latency_ms"] / 1000.0)
        elif fault == "leak":
            _leak.append(bytearray(5 * 1024 * 1024))  # 5MB per call
        elif fault == "errors" and random.random() < _state["error_rate"]:
            code = "500"
        result = {"status": "ok"} if code == "200" else {"status": "error"}
    LAT.labels("/work").observe(time.time() - start)
    REQS.labels("/work", code).inc()
    return Response(content=str(result), status_code=int(code), media_type="application/json")


@app.post("/admin/fault/{mode}")
def set_fault(mode: str):
    """Manual fault toggle (used by chaos scenarios that can't redeploy)."""
    _state["fault"] = mode
    return {"fault": _state["fault"]}


@app.get("/admin/state")
def get_state():
    return {**_state, "leaked_mb": len(_leak) * 5}


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


def _background_load():
    """Generate steady self-traffic so the SLI moves without an external load gen."""
    import urllib.request
    port = os.getenv("PORT", "8080")
    while True:
        try:
            urllib.request.urlopen(f"http://localhost:{port}/work", timeout=2)
        except Exception:
            pass
        time.sleep(0.2)


if os.getenv("SELF_LOAD", "true") == "true":
    threading.Thread(target=_background_load, daemon=True).start()
