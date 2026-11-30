"""Neon CEO service - the HTTP face of the supervisor.

Two endpoints:
    GET  /healthz     liveness + which workers are bound
    POST /agents/run  {"request": "..."} -> the CEO payload (audited)

Guarded by CEO_TOKEN: this endpoint can spend AI Gateway tokens and write rows,
so an unset token disables it rather than leaving it open. Workers come from
service bindings (ONBOARD_URL, LEGIS_URL, ...), never from hard-coded hosts.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict

from fastapi import FastAPI, Header
from fastapi.responses import JSONResponse

from orchestration.a2a_client import A2AClient
from orchestration.audit import AuditClient
from orchestration.neon_ceo import WORKER_SCOPES, CeoOrchestrator

app = FastAPI(title="Neon Legacies - CEO", version="1.0.0")


def bound_workers() -> Dict[str, A2AClient]:
    """A worker is available when its binding env var exists (injected by Vercel)."""
    workers: Dict[str, A2AClient] = {}
    for name in WORKER_SCOPES:
        url = os.getenv(f"{name.upper()}_URL")
        if url:
            workers[name] = A2AClient(url)
    return workers


def _authorised(authorization: str) -> bool:
    import hmac
    expected = os.getenv("CEO_TOKEN", "")
    if not expected:
        return False
    return hmac.compare_digest(authorization or "", f"Bearer {expected}")


@app.get("/healthz")
async def health() -> Dict[str, Any]:
    workers = bound_workers()
    return {"ok": True, "service": "neon-ceo", "workers": sorted(workers),
            "audit": AuditClient().configured}


async def _run(request_text: str) -> Dict[str, Any]:
    workers = bound_workers()
    if not workers:
        return {"escalate_to_human": True,
                "final_answer": "No worker is bound (set ONBOARD_URL).",
                "conflicts": ["no workers bound"], "tasks_delegated": [],
                "client_request_summary": request_text[:280],
                "usage": {"tokens_in": 0, "tokens_out": 0, "cost_estimate": 0}}
    ceo = CeoOrchestrator(workers, audit=AuditClient())
    return await ceo.run(request_text)


@app.post("/agents/run")
@app.post("/run")
async def run(payload: Dict[str, Any],
              authorization: str = Header(default="")) -> Any:
    if not os.getenv("CEO_TOKEN"):
        return JSONResponse({"ok": False, "error": "ceo_not_configured",
                             "message": "Set CEO_TOKEN to enable the CEO."},
                            status_code=503)
    if not _authorised(authorization):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    request_text = str((payload or {}).get("request", "")).strip()
    if not request_text:
        return JSONResponse({"ok": False, "error": "invalid_request",
                             "message": "Send {\"request\": \"...\"}"}, status_code=400)
    try:
        return await _run(request_text)
    except Exception as exc:  # never leak a stack to the caller
        return JSONResponse({"ok": False, "error": "ceo_failed",
                             "message": f"{type(exc).__name__}: {exc}"[:300]},
                            status_code=500)


@app.get("/agents/healthz")
async def health_aliased() -> Dict[str, Any]:
    return await health()
