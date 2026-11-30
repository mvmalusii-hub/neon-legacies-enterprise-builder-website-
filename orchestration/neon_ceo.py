"""Neon CEO - supervisor over A2A workers.

Decompose -> delegate in parallel -> review -> synthesise -> escalate.
The supervisor routes on each TaskResult's status/summary/error only; evidence is
passed through, never re-reasoned, which keeps its context small.

Planning and synthesis use the Neon AI Gateway (OpenAI-compatible). With
CEO_OFFLINE=1, or when a planner/synthesizer is injected, no model is called -
that is how the tests run.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import uuid
from typing import Any, Awaitable, Callable, Dict, List, Optional

from orchestration.audit import AuditClient

log = logging.getLogger("neon_ceo")

PROMPT_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "neon_agents", "agents", "neon_ceo_prompt.txt")

WORKER_SCOPES: Dict[str, str] = {
    "onboard": "client intake -> industry classification -> first three documents",
    "legis": "document roadmap generation for a specific industry",
    "reg": "compliance lifecycle tracking (CIPC, SARS, COIDA, B-BBEE)",
    "audit": "gap register against an existing document set",
    "plana": "3D floor plan brief generation",
    "nex": "cross-industry triage and first-contact routing",
}

Planner = Callable[[str], Awaitable[List[Dict[str, str]]]]
Synthesizer = Callable[[str, List[Dict[str, Any]]], Awaitable[Dict[str, Any]]]


def _load_prompt() -> str:
    try:
        with open(PROMPT_FILE, encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return "You are Neon CEO, the supervisor of specialist agents."


def _json_from(text: str) -> Dict[str, Any]:
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            return json.loads(text[start:end + 1])
        raise


class CeoOrchestrator:
    def __init__(self, workers: Dict[str, Any], *,
                 planner: Optional[Planner] = None,
                 synthesizer: Optional[Synthesizer] = None,
                 audit: Optional[AuditClient] = None,
                 offline: Optional[bool] = None,
                 model: Optional[str] = None,
                 timeout: float = 60.0) -> None:
        self.workers = workers
        self.planner = planner
        self.synthesizer = synthesizer
        self.audit = audit
        self.offline = (os.getenv("CEO_OFFLINE") == "1") if offline is None else offline
        self.model = model or os.getenv("CEO_MODEL") or os.getenv("NEON_AI_GATEWAY_MODEL")
        self.timeout = timeout
        # The CEO's own planning/synthesis spend, separate from worker spend.
        self.llm_usage = {"tokens_in": 0, "tokens_out": 0}

    # -- model calls ------------------------------------------------------
    def _providers(self) -> list[str]:
        """Gateway first, then whichever direct provider keys exist.

        Credits/quotas are per provider: when the gateway is capped the CEO can
        still plan and synthesise with DeepSeek/Qwen instead of degrading to the
        deterministic intake router.
        """
        from neon_agents import provider as agent_provider

        order: list[str] = []
        if os.getenv("CUSTOM_BASE_URL"):
            order.append("custom")
        if os.getenv("NEON_AI_GATEWAY_TOKEN") and os.getenv("NEON_AI_GATEWAY_BASE_URL"):
            order.append("neon")
        for name in ("deepseek", "qwen"):
            if os.getenv(agent_provider.PROVIDERS[name]["api_key_env"]):
                order.append(name)
        return order

    def _chat_json(self, name: str, system: str, user: str,
                   max_tokens: int) -> Dict[str, Any]:
        from openai import OpenAI
        from neon_agents import provider as agent_provider

        if name == "neon":
            config = agent_provider.configure_gateway(self.model)
        else:
            config = agent_provider.PROVIDERS[name]
        api_key = os.getenv(config["api_key_env"], "")
        if not api_key and name == "custom":
            api_key = "local"  # Ollama/LM Studio need no key
        if not api_key:
            raise RuntimeError(f"{config['api_key_env']} is not set")

        kwargs: Dict[str, Any] = {"api_key": api_key, "base_url": config["base_url"]}
        ca_bundle = os.getenv("AI_CA_BUNDLE")
        if ca_bundle:
            import httpx  # type: ignore

            kwargs["http_client"] = httpx.Client(verify=ca_bundle)
        client = OpenAI(**kwargs)
        response = client.chat.completions.create(
            model=config["model"],
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": user}],
            max_tokens=max_tokens,
            response_format={"type": "json_object"},
        )
        usage = getattr(response, "usage", None)
        if usage is not None:
            self.llm_usage["tokens_in"] += int(getattr(usage, "prompt_tokens", 0) or 0)
            self.llm_usage["tokens_out"] += int(getattr(usage, "completion_tokens", 0) or 0)
        return _json_from(response.choices[0].message.content or "")

    def _llm_json(self, system: str, user: str, max_tokens: int = 800) -> Dict[str, Any]:
        errors: list[str] = []
        for name in self._providers():
            try:
                return self._chat_json(name, system, user, max_tokens)
            except Exception as exc:  # try the next provider, keep the reason
                errors.append(f"{name}: {type(exc).__name__}: {exc}"[:180])
        raise RuntimeError("; ".join(errors) if errors else "no LLM provider configured")


    # -- planning ---------------------------------------------------------
    async def _plan(self, request: str) -> List[Dict[str, str]]:
        if self.planner is not None:
            return await self.planner(request)
        if self.offline:
            # Onboard is the intake router: the correct default without a model,
            # and it can answer "Unclassified" -> needs_human.
            return [{"worker": "onboard", "task": request}] if "onboard" in self.workers else []
        system = _load_prompt()
        user = json.dumps({
            "client_request": request,
            "workers_available": {name: WORKER_SCOPES.get(name, "") for name in self.workers},
            "respond_with": {"tasks": [{"worker": "<name>", "task": "<instruction>"}]},
        })
        data = await asyncio.to_thread(self._llm_json, system, user, 600)
        tasks = data.get("tasks") or []
        return [task for task in tasks
                if isinstance(task, dict) and task.get("worker") and task.get("task")]

    async def _synthesize(self, request: str, results: List[Dict[str, Any]]) -> Dict[str, Any]:
        if self.synthesizer is not None:
            return await self.synthesizer(request, results)
        if self.offline:
            summaries = [result.get("summary", "") for result in results if result.get("summary")]
            return {"final_answer": " ".join(summaries) or "No worker produced a result.",
                    "conflicts": [], "escalate_to_human": False}
        system = _load_prompt()
        user = json.dumps({
            "client_request": request,
            "worker_results": [
                {"worker": result.get("worker"), "status": result.get("status"),
                 "summary": result.get("summary"), "error": result.get("error")}
                for result in results
            ],
            "respond_with": {"final_answer": "...", "conflicts": ["..."],
                             "escalate_to_human": False},
        })
        data = await asyncio.to_thread(self._llm_json, system, user, 900)
        return data

    # -- run --------------------------------------------------------------
    async def run(self, client_request: str) -> Dict[str, Any]:
        correlation_id = str(uuid.uuid4())
        conflicts: List[str] = []
        rows: List[Dict[str, Any]] = []

        try:
            planned = await self._plan(client_request)
        except Exception as exc:  # gateway down: degrade to the intake router
            conflicts.append(f"planner unavailable: {type(exc).__name__}: {exc}"[:200])
            planned = ([{"worker": "onboard", "task": client_request}]
                       if "onboard" in self.workers else [])
        for task in planned:
            if task.get("worker") not in self.workers:
                conflicts.append(f"planner chose unavailable worker '{task.get('worker')}'")
        tasks = [task for task in planned if task.get("worker") in self.workers]

        if not tasks:
            payload = {
                "correlation_id": correlation_id,
                "client_request_summary": client_request[:280],
                "tasks_delegated": [],
                "final_answer": ("No specialist agent matches this request. "
                                 "A human should triage it."),
                "conflicts": conflicts or ["no worker scope matched the request"],
                "escalate_to_human": True,
                "usage": {"tokens_in": 0, "tokens_out": 0, "cost_estimate": 0},
            }
            await self._audit(correlation_id, payload, rows)
            return payload

        results = list(await asyncio.gather(*[
            self.workers[task["worker"]].send_task(
                task["task"], context={"correlation_id": correlation_id})
            for task in tasks
        ]))

        delegated = []
        for task, result in zip(tasks, results):
            result["worker"] = task["worker"]
            delegated.append({"worker": task["worker"], "task": task["task"],
                              "status": result.get("status"),
                              "task_id": result.get("task_id")})
            usage = result.get("usage") or {}
            rows.append({
                "correlation_id": correlation_id,
                "task_id": result.get("task_id"),
                "worker": task["worker"],
                "status": result.get("status"),
                "summary": (result.get("summary") or "")[:1000],
                "evidence": result.get("evidence"),
                "tokens_in": int(usage.get("tokens_in") or 0),
                "tokens_out": int(usage.get("tokens_out") or 0),
                "cost_estimate": float(usage.get("cost_estimate") or 0),
                "error": result.get("error"),
            })

        usage_total = {
            "tokens_in": sum(row["tokens_in"] for row in rows),
            "tokens_out": sum(row["tokens_out"] for row in rows),
            "cost_estimate": round(sum(row["cost_estimate"] for row in rows), 6),
        }
        conflicts += _industry_conflicts(results)
        for result in results:
            if result.get("status") != "completed":
                conflicts.append(
                    f"worker '{result.get('worker')}' returned {result.get('status')}: "
                    f"{(result.get('summary') or '')[:120]}")

        try:
            synthesis = await self._synthesize(client_request, results)
        except Exception as exc:  # never lose the run because synthesis failed
            conflicts.append(f"synthesis unavailable: {type(exc).__name__}: {exc}"[:200])
            synthesis = {"final_answer": " ".join(
                result.get("summary", "") for result in results if result.get("summary")),
                "conflicts": [], "escalate_to_human": True}

        conflicts += list(synthesis.get("conflicts") or [])

        # The supervisor's own planning + synthesis spend belongs in the run
        # total as well, otherwise the audit under-reports the real cost.
        usage_total["tokens_in"] += self.llm_usage["tokens_in"]
        usage_total["tokens_out"] += self.llm_usage["tokens_out"]
        usage_total["cost_estimate"] = round(
            usage_total["cost_estimate"] + _cost(self.llm_usage["tokens_in"],
                                                 self.llm_usage["tokens_out"]), 6)
        escalate = (any(result.get("status") != "completed" for result in results)
                    or bool(conflicts)
                    or bool(synthesis.get("escalate_to_human")))
        payload = {
            "correlation_id": correlation_id,
            "client_request_summary": client_request[:280],
            "tasks_delegated": delegated,
            "final_answer": synthesis.get("final_answer") or "",
            "conflicts": conflicts,
            "escalate_to_human": bool(escalate),
            "usage": usage_total,
        }
        await self._audit(correlation_id, payload, rows)
        return payload

    async def _audit(self, correlation_id: str, payload: Dict[str, Any],
                     rows: List[Dict[str, Any]]) -> None:
        if not self.audit:
            return
        rows = list(rows)
        rows.append({
            "correlation_id": correlation_id,
            "task_id": correlation_id,
            "worker": "ceo",
            "status": "needs_human" if payload["escalate_to_human"] else "completed",
            "summary": (payload.get("final_answer") or "")[:1000],
            "evidence": {"tasks_delegated": payload["tasks_delegated"],
                         "conflicts": payload["conflicts"]},
            "tokens_in": self.llm_usage["tokens_in"],
            "tokens_out": self.llm_usage["tokens_out"],
            "cost_estimate": _cost(self.llm_usage["tokens_in"],
                                   self.llm_usage["tokens_out"]),
            "error": None,
        })
        try:
            await self.audit.record_many(rows)
        except Exception as exc:  # never lose a run because audit failed
            log.warning(json.dumps({"event": "audit_exception", "error": str(exc)}))


def _cost(tokens_in: int, tokens_out: int) -> float:
    """Optional pricing (USD per 1M tokens) from the environment."""
    try:
        price_in = float(os.getenv("AI_PRICE_IN_PER_M", "0"))
        price_out = float(os.getenv("AI_PRICE_OUT_PER_M", "0"))
    except ValueError:
        return 0.0
    return round((tokens_in * price_in + tokens_out * price_out) / 1_000_000, 6)


def _industry_conflicts(results: List[Dict[str, Any]]) -> List[str]:
    seen: Dict[str, List[str]] = {}
    for result in results:
        evidence = result.get("evidence") or {}
        industry = evidence.get("industry") if isinstance(evidence, dict) else None
        if industry:
            seen.setdefault(industry, []).append(result.get("worker", "?"))
    if len(seen) <= 1:
        return []
    return ["conflicting classifications: " +
            "; ".join(f"{industry} ({', '.join(workers)})"
                      for industry, workers in seen.items())]
