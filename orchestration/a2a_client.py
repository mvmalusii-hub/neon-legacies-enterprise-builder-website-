"""A2A client: discover a worker by Agent Card, send a task, retry once.

Kept dependency-light on purpose: `httpx` only, so the same code runs in the
CEO service, in tests (ASGI transport), and from a script.
"""
from __future__ import annotations

import asyncio
import uuid
from typing import Any, Dict, Optional

import httpx


class A2AError(RuntimeError):
    pass


class A2AClient:
    def __init__(self, base_url: str, *, timeout: float = 25.0,
                 client: Optional[httpx.AsyncClient] = None,
                 token: Optional[str] = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._client = client
        self.token = token
        self._card: Optional[Dict[str, Any]] = None

    # -- plumbing ---------------------------------------------------------
    def _headers(self) -> Dict[str, str]:
        return {"authorization": f"Bearer {self.token}"} if self.token else {}

    async def _request(self, method: str, path: str, payload: Any = None) -> httpx.Response:
        url = f"{self.base_url}{path}"
        if self._client is not None:
            return await self._client.request(method, url, json=payload,
                                              headers=self._headers())
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            return await client.request(method, url, json=payload,
                                        headers=self._headers())

    # -- protocol ---------------------------------------------------------
    async def discover(self, refresh: bool = False) -> Dict[str, Any]:
        if self._card is not None and not refresh:
            return self._card
        response = await self._request("GET", "/.well-known/agent-card.json")
        if response.status_code != 200:
            raise A2AError(f"agent card returned HTTP {response.status_code}")
        self._card = response.json()
        return self._card

    async def send_task(self, task: str, context: Optional[Dict[str, Any]] = None,
                        task_id: Optional[str] = None,
                        retries: int = 1) -> Dict[str, Any]:
        request_id = task_id or str(uuid.uuid4())
        envelope = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tasks/send",
            "params": {"task": task, "context": context or {}},
        }
        last_error: Optional[Exception] = None
        for attempt in range(retries + 1):
            try:
                response = await self._request("POST", "/a2a/task", envelope)
                if response.status_code >= 500:
                    raise A2AError(f"HTTP {response.status_code}")
                body = response.json()
                if "error" in body:
                    raise A2AError(body["error"].get("message", "rpc error"))
                result = body["result"]
                result.setdefault("task_id", request_id)
                return result
            except Exception as exc:  # transport, 5xx, malformed envelope
                last_error = exc
                if attempt < retries:
                    await asyncio.sleep(0.2 * (attempt + 1))
        return {
            "task_id": request_id,
            "status": "failed",
            "summary": f"worker unreachable: {last_error}",
            "evidence": None,
            "usage": {"tokens_in": 0, "tokens_out": 0, "cost_estimate": 0},
            "error": type(last_error).__name__ if last_error else "A2AError",
        }
