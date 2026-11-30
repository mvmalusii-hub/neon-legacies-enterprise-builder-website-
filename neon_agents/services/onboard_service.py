"""Onboard worker - the first real A2A service.

Wraps the existing Onboard prompt + schema (neon_agents/agents/onboard_*) behind
the two wire primitives the CEO uses, so the same logic can be tested with
pytest, called from the CEO, or replaced without the CEO changing.

Local:  uvicorn neon_agents.services.onboard_service:app --port 8001
Vercel: services.onboard (runtime python3.12, entrypoint this file)
"""
from __future__ import annotations

import os
import uuid
from typing import Any, Dict, Optional

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from neon_agents import provider as agent_provider

AGENT = "onboard"
VERSION = "1.0.0"

CARD: Dict[str, Any] = {
    "name": AGENT,
    "description": "Client intake and industry classification for Neon Legacies.",
    "version": VERSION,
    "protocol": "jsonrpc-2.0",
    "endpoints": {
        "card": "/.well-known/agent-card.json",
        "task": "/a2a/task",
        "health": "/healthz",
    },
    "skills": [
        {
            "id": "classify",
            "name": "Classify a business",
            "description": ("Map a plain-language business description onto one of "
                            "the 26 Neon Legacies industries and return the roadmap "
                            "size plus the first three documents."),
            "input": {"type": "string", "description": "Free-text business description"},
            "output_schema": "neon_agents/agents/onboard_schema.json",
        }
    ],
}

app = FastAPI(title="Neon Legacies - Onboard", version=VERSION)


def _offline_result(description: str) -> Dict[str, Any]:
    """Deterministic double for tests and runs without a model."""
    from neon_agents.validate import load_industries

    table = load_industries()
    industries = table["industries"] if isinstance(table, dict) and "industries" in table else table
    lowered = description.lower()
    chosen = "Unclassified"
    for name in industries:
        if name.lower() in lowered:
            chosen = name
            break
    if chosen == "Unclassified":
        return {
            "industry": "Unclassified",
            "roadmap_size": 0,
            "first_three_documents": [
                "CIPC registration (CoR14.1 + MOI)",
                "SARS tax registration",
                "Tax Compliance Status (TCS)",
            ],
            "compliance_bodies": ["CIPC", "SARS"],
            "confidence": "low",
        }
    entry = industries[chosen]
    return {
        "industry": chosen,
        "roadmap_size": entry["roadmap_size"] if isinstance(entry, dict) else 0,
        "first_three_documents": [
            "CIPC registration (CoR14.1 + MOI)",
            "SARS tax registration",
            "COIDA Letter of Good Standing (LOGS)",
        ],
        "compliance_bodies": ["CIPC", "SARS", "COIDA / Compensation Fund"],
        "confidence": "high",
    }


def classify(description: str, client_factory: Optional[Any] = None,
             offline: Optional[bool] = None) -> Dict[str, Any]:
    """Run Onboard; returns the provider's {ok, data|error, usage} shape."""
    if offline is None:
        offline = os.getenv("ONBOARD_OFFLINE") == "1"
    if offline:
        return {"ok": True, "data": _offline_result(description), "attempts": 0,
                "usage": {"prompt_tokens": 0, "completion_tokens": 0}}
    try:
        return agent_provider.call_agent(
            AGENT, description,
            provider=agent_provider.default_provider(),
            client_factory=client_factory,
        )
    except Exception as exc:  # provider down, key missing, gateway 4xx...
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def _tokens(usage: Optional[Dict[str, Any]]) -> Dict[str, int]:
    usage = usage or {}
    return {
        "tokens_in": int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0),
        "tokens_out": int(usage.get("completion_tokens") or usage.get("output_tokens") or 0),
    }


def _cost(tokens_in: int, tokens_out: int) -> float:
    """Optional pricing (USD per 1M tokens) from the environment."""
    try:
        price_in = float(os.getenv("AI_PRICE_IN_PER_M", "0"))
        price_out = float(os.getenv("AI_PRICE_OUT_PER_M", "0"))
    except ValueError:
        return 0.0
    return round((tokens_in * price_in + tokens_out * price_out) / 1_000_000, 6)


def build_task_result(description: str, task_id: Optional[str] = None,
                      client_factory: Optional[Any] = None) -> Dict[str, Any]:
    outcome = classify(description, client_factory=client_factory)
    usage = _tokens(outcome.get("usage"))
    result: Dict[str, Any] = {
        "task_id": task_id or str(uuid.uuid4()),
        "status": "failed",
        "summary": "",
        "evidence": None,
        "usage": {**usage, "cost_estimate": _cost(usage["tokens_in"], usage["tokens_out"])},
        "error": None,
    }
    if not outcome.get("ok"):
        result["summary"] = "Onboard could not classify the request."
        result["error"] = str(outcome.get("error"))[:500]
        return result

    data = outcome["data"]
    industry = data.get("industry", "Unclassified")
    documents = data.get("first_three_documents") or []
    result["evidence"] = data
    result["summary"] = (
        f"{industry}: roadmap of {data.get('roadmap_size', 0)} documents; "
        f"start with {', '.join(documents[:3])}."
    )
    result["status"] = (
        "needs_human"
        if industry == "Unclassified" or data.get("confidence") == "low"
        else "completed"
    )
    return result


@app.get("/.well-known/agent-card.json")
async def agent_card() -> Dict[str, Any]:
    return CARD


@app.get("/healthz")
async def health() -> Dict[str, Any]:
    return {"ok": True, "agent": AGENT, "version": VERSION}


@app.post("/a2a/task")
async def a2a_task(payload: Dict[str, Any]) -> Any:
    request_id = payload.get("id")
    if payload.get("jsonrpc") != "2.0" or "method" not in payload:
        return JSONResponse(
            {"jsonrpc": "2.0", "id": request_id,
             "error": {"code": -32600, "message": "Invalid Request"}},
            status_code=200)

    params = payload.get("params") or {}
    description = params.get("task") or ""
    if isinstance(params.get("message"), dict):
        description = params["message"].get("text", "")
    elif isinstance(params.get("message"), str):
        description = params["message"]
    if not isinstance(description, str) or not description.strip():
        return JSONResponse(
            {"jsonrpc": "2.0", "id": request_id,
             "error": {"code": -32602, "message": "params.task is required"}},
            status_code=200)

    result = build_task_result(description.strip(),
                               task_id=str(request_id or uuid.uuid4()))
    return {"jsonrpc": "2.0", "id": request_id, "result": result}
