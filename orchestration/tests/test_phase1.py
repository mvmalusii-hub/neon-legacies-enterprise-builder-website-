"""Phase 1 tests: Onboard worker (A2A), client, CEO supervisor, audit sink."""
from __future__ import annotations

import asyncio
import os

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from neon_agents.services import onboard_service as onboard
from orchestration.a2a_client import A2AClient, A2AError
from orchestration.audit import AuditClient
from orchestration.neon_ceo import CeoOrchestrator

CORRELATION = "11111111-2222-4333-8444-555555555555"


def run(coro):
    return asyncio.run(coro)


class FakeAudit:
    def __init__(self):
        self.calls = []

    async def record_many(self, rows):
        self.calls.append(list(rows))
        return True


class FakeWorker:
    def __init__(self, result):
        self.result = result
        self.tasks = []

    async def send_task(self, task, context=None, task_id=None, **_):
        self.tasks.append(task)
        return dict(self.result)


def completed(industry="Construction", worker="onboard"):
    return {
        "task_id": "task-" + worker,
        "status": "completed",
        "summary": f"{industry}: roadmap of 84 documents",
        "evidence": {"industry": industry, "roadmap_size": 84,
                     "first_three_documents": ["a", "b", "c"],
                     "compliance_bodies": ["CIPC"], "confidence": "high"},
        "usage": {"tokens_in": 100, "tokens_out": 20, "cost_estimate": 0.00003},
        "error": None,
    }


# ---------------------------------------------------------------- worker --
def test_agent_card_and_health_are_discoverable():
    client = TestClient(onboard.app)
    card = client.get("/.well-known/agent-card.json").json()
    assert card["name"] == "onboard"
    assert card["endpoints"]["task"] == "/a2a/task"
    assert card["skills"][0]["id"] == "classify"
    assert client.get("/healthz").json()["ok"] is True


def test_task_classifies_and_returns_a_task_result(monkeypatch):
    monkeypatch.setenv("ONBOARD_OFFLINE", "1")
    client = TestClient(onboard.app)
    body = client.post("/a2a/task", json={
        "jsonrpc": "2.0", "id": "req-1", "method": "tasks/send",
        "params": {"task": "I run a construction company in Gauteng"}}).json()
    result = body["result"]
    assert body["jsonrpc"] == "2.0" and body["id"] == "req-1"
    assert result["task_id"] == "req-1"
    assert result["status"] == "completed"
    assert result["evidence"]["industry"] == "Construction"
    assert result["usage"]["tokens_in"] == 0
    assert result["error"] is None
    assert "roadmap of" in result["summary"]


def test_unclassified_input_asks_for_a_human(monkeypatch):
    monkeypatch.setenv("ONBOARD_OFFLINE", "1")
    client = TestClient(onboard.app)
    result = client.post("/a2a/task", json={
        "jsonrpc": "2.0", "id": "req-2", "method": "tasks/send",
        "params": {"task": "something nobody can classify at all"}}).json()["result"]
    assert result["status"] == "needs_human"
    assert result["evidence"]["industry"] == "Unclassified"


def test_malformed_envelopes_are_rejected():
    client = TestClient(onboard.app)
    bad = client.post("/a2a/task", json={"id": "x"}).json()
    assert bad["error"]["code"] == -32600
    empty = client.post("/a2a/task", json={
        "jsonrpc": "2.0", "id": "x", "method": "tasks/send", "params": {}}).json()
    assert empty["error"]["code"] == -32602


# ---------------------------------------------------------------- client --
def test_offline_double_passes_the_real_validator(monkeypatch):
    """The deterministic double must satisfy validate_onboard, not just 'look' valid."""
    from neon_agents.validate import validate_onboard

    monkeypatch.setenv("ONBOARD_OFFLINE", "1")
    for text in ("I run a construction company in Gauteng",
                 "something nobody can classify at all"):
        result = onboard.build_task_result(text)
        assert validate_onboard(result["evidence"]) == [], text


def test_client_discovers_and_sends_over_asgi():
    async def scenario():
        transport = httpx.ASGITransport(app=onboard.app)
        async with httpx.AsyncClient(transport=transport,
                                     base_url="http://onboard") as http:
            client = A2AClient("http://onboard", client=http)
            card = await client.discover()
            result = await client.send_task("retail shop in Soweto")
            return card, result

    os.environ["ONBOARD_OFFLINE"] = "1"
    card, result = run(scenario())
    assert card["name"] == "onboard"
    assert result["status"] in ("completed", "needs_human")
    assert result["task_id"]


def test_client_marks_an_unreachable_worker_failed():
    broken = FastAPI()

    @broken.post("/a2a/task")
    async def boom():  # pragma: no cover - exercised through the client
        raise RuntimeError("down")

    async def scenario():
        transport = httpx.ASGITransport(app=broken)
        async with httpx.AsyncClient(transport=transport,
                                     base_url="http://broken") as http:
            return await A2AClient("http://broken", client=http).send_task("x")

    result = run(scenario())
    assert result["status"] == "failed"
    assert result["error"]


# ------------------------------------------------------------------- ceo --
def test_ceo_delegates_synthesises_and_audits(monkeypatch):
    monkeypatch.setenv("CEO_OFFLINE", "1")
    audit = FakeAudit()
    worker = FakeWorker(completed())
    ceo = CeoOrchestrator({"onboard": worker}, audit=audit)
    payload = run(ceo.run("I run a construction company in Gauteng"))

    assert payload["tasks_delegated"][0]["worker"] == "onboard"
    assert payload["escalate_to_human"] is False
    assert payload["conflicts"] == []
    assert "Construction" in payload["final_answer"]
    assert payload["usage"]["tokens_in"] == 100
    assert worker.tasks == ["I run a construction company in Gauteng"]

    rows = audit.calls[0]
    assert len(rows) == 2
    assert {row["worker"] for row in rows} == {"onboard", "ceo"}
    assert all(row["correlation_id"] == payload["correlation_id"] for row in rows)


def test_ceo_escalates_when_a_worker_fails(monkeypatch):
    monkeypatch.setenv("CEO_OFFLINE", "1")
    failure = {"task_id": "t", "status": "failed", "summary": "worker unreachable",
               "evidence": None, "usage": {}, "error": "ConnectError"}
    audit = FakeAudit()
    ceo = CeoOrchestrator({"onboard": FakeWorker(failure)}, audit=audit)
    payload = run(ceo.run("anything"))

    assert payload["escalate_to_human"] is True
    assert payload["conflicts"], "the failure is recorded for the human"
    assert audit.calls[0][-1]["status"] == "needs_human"


def test_ceo_flags_conflicting_classifications(monkeypatch):
    monkeypatch.setenv("CEO_OFFLINE", "1")

    async def planner(_request):
        return [{"worker": "onboard", "task": "classify"},
                {"worker": "legis", "task": "roadmap"}]

    audit = FakeAudit()
    ceo = CeoOrchestrator(
        {"onboard": FakeWorker(completed("Construction")),
         "legis": FakeWorker(completed("Professional Services", worker="legis"))},
        planner=planner, audit=audit)
    payload = run(ceo.run("ambiguous client"))

    assert payload["escalate_to_human"] is True
    assert any("conflicting classifications" in conflict for conflict in payload["conflicts"])
    assert len(payload["tasks_delegated"]) == 2


def test_ceo_escalates_when_no_worker_matches(monkeypatch):
    monkeypatch.setenv("CEO_OFFLINE", "1")

    async def planner(_request):
        return [{"worker": "reg", "task": "check CIPC"}]

    ceo = CeoOrchestrator({"onboard": FakeWorker(completed())}, planner=planner)
    payload = run(ceo.run("renew my CIPC"))
    assert payload["escalate_to_human"] is True
    assert payload["tasks_delegated"] == []
    assert any("unavailable worker" in conflict for conflict in payload["conflicts"])


def test_ceo_falls_through_to_the_next_provider(monkeypatch):
    monkeypatch.setenv("NEON_AI_GATEWAY_TOKEN", "gw-token")
    monkeypatch.setenv("NEON_AI_GATEWAY_BASE_URL", "https://gw.test")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-key")
    monkeypatch.delenv("QWEN_API_KEY", raising=False)

    ceo = CeoOrchestrator({}, offline=False)

    def fake_chat(name, system, user, max_tokens):
        if name == "neon":
            raise RuntimeError("429 daily spend limit")
        return {"tasks": [{"worker": "onboard", "task": "classify"}]}

    monkeypatch.setattr(ceo, "_chat_json", fake_chat)
    assert ceo._providers() == ["neon", "deepseek"]
    assert ceo._llm_json("s", "u")["tasks"][0]["worker"] == "onboard"


def test_ceo_reports_every_provider_failure(monkeypatch):
    monkeypatch.setenv("NEON_AI_GATEWAY_TOKEN", "gw-token")
    monkeypatch.setenv("NEON_AI_GATEWAY_BASE_URL", "https://gw.test")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("QWEN_API_KEY", raising=False)

    ceo = CeoOrchestrator({}, offline=False)

    def always_fail(name, system, user, max_tokens):
        raise RuntimeError(f"{name} is down")

    monkeypatch.setattr(ceo, "_chat_json", always_fail)
    with pytest.raises(RuntimeError) as caught:
        ceo._llm_json("s", "u")
    assert "neon" in str(caught.value) and "down" in str(caught.value)


# ----------------------------------------------------------------- audit --
def test_audit_posts_rows_with_the_bearer_token():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = request.read().decode()
        return httpx.Response(201, json={"ok": True, "inserted": 1})

    async def scenario():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as http:
            client = AuditClient("https://app.test", "secret-token", client=http)
            return await client.record({"correlation_id": CORRELATION,
                                        "worker": "onboard", "status": "completed"})

    assert run(scenario()) is True
    assert seen["url"].endswith("/api/internal/agent-runs")
    assert seen["auth"] == "Bearer secret-token"
    assert '"worker":"onboard"' in seen["body"].replace(" ", "") or \
        '"worker": "onboard"' in seen["body"]


def test_audit_failure_is_logged_not_raised():
    async def scenario():
        transport = httpx.MockTransport(
            lambda request: httpx.Response(500, text="boom"))
        async with httpx.AsyncClient(transport=transport) as http:
            client = AuditClient("https://app.test", "t", client=http)
            return await client.record({"correlation_id": CORRELATION})

    assert run(scenario()) is False
