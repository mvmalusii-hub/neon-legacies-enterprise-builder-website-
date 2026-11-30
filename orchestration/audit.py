"""Audit sink for the orchestration layer.

Every worker TaskResult and the CEO's own synthesis is written to the
`agent_runs` table through the app's internal API
(`POST /api/internal/agent-runs`, bearer AUDIT_TOKEN). Doing it over HTTP keeps
database access in one place (the Node API that already owns the schema and the
pooler), and it works from networks that cannot open 5432.

An audit failure is logged, never raised: a run should not be lost because the
audit endpoint blipped.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict, Iterable, Optional

import httpx

log = logging.getLogger("neon_ceo.audit")


class AuditClient:
    def __init__(self, base_url: Optional[str] = None, token: Optional[str] = None,
                 *, client: Optional[httpx.AsyncClient] = None,
                 timeout: float = 15.0) -> None:
        self.base_url = (base_url or os.getenv("API_URL") or
                         os.getenv("APP_URL") or "").rstrip("/")
        self.token = token or os.getenv("AUDIT_TOKEN", "")
        self._client = client
        self.timeout = timeout
        self.last_error: Optional[str] = None

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.token)

    async def _post(self, payload: Dict[str, Any]) -> bool:
        if not self.configured:
            self.last_error = "audit not configured (APP_URL/AUDIT_TOKEN)"
            return False
        url = f"{self.base_url}/api/internal/agent-runs"
        headers = {"authorization": f"Bearer {self.token}"}
        try:
            if self._client is not None:
                response = await self._client.post(url, json=payload, headers=headers)
            else:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    response = await client.post(url, json=payload, headers=headers)
            if response.status_code >= 300:
                self.last_error = f"HTTP {response.status_code}: {response.text[:200]}"
                log.warning(json.dumps({"event": "audit_failed",
                                        "error": self.last_error}))
                return False
            return True
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            log.warning(json.dumps({"event": "audit_failed", "error": self.last_error}))
            return False

    async def record_many(self, runs: Iterable[Dict[str, Any]]) -> bool:
        rows = [run for run in runs if run]
        if not rows:
            return True
        return await self._post({"runs": rows})

    async def record(self, run: Dict[str, Any]) -> bool:
        return await self._post({"runs": [run]})
