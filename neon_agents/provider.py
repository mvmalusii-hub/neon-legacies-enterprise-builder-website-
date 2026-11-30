"""One call path for DeepSeek and Qwen (both OpenAI-compatible).

Where this differs from the first draft of the design doc, and why:

* **No `python -c` heredocs in workflows.** There is a real CLI (`cli.py`), so
  quoting bugs and YAML/indentation traps disappear.
* **Tool call first, JSON content second.** `response_format={"type":
  "json_object"}` combined with a forced `tool_choice` is not portable – some
  OpenAI-compatible backends reject the pair or ignore `tool_choice`. We ask for
  the tool, fall back to parsing `message.content` (fences stripped), and only
  then fail.
* **`max_tokens` is per agent.** 800 truncates Legis (`finish_reason=length`).
* **Validation happens before a result is accepted.** A schema violation is fed
  back to the model once as a correction instead of a blind retry.
* **Every attempt logs one JSON line** – agent, provider, attempt, finish_reason,
  token usage, validation verdict. Never the API key.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any, Callable, Dict, List, Optional

from .validate import validate

log = logging.getLogger("neon_agents.provider")

PROVIDERS: Dict[str, Dict[str, Any]] = {
    "deepseek": {
        "base_url": "https://api.deepseek.com",
        "api_key_env": "DEEPSEEK_API_KEY",
        "model": os.getenv("DEEPSEEK_MODEL", "deepseek-chat"),
        "max_tokens": 1400,
    },
    "qwen": {
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "api_key_env": "QWEN_API_KEY",
        # DashScope speaks the OpenAI protocol; model ids are versioned
        # (qwen-plus / qwen-max / qwen-turbo). Set QWEN_MODEL to pin one.
        "model": os.getenv("QWEN_MODEL", "qwen-plus"),
        "max_tokens": 1400,
    },
    "neon": {
        # Neon AI Gateway: one OpenAI-compatible endpoint for the whole catalog.
        # base_url is resolved at call time by configure_gateway(), because the
        # URL is injected by `neon deploy` (empty at import time on a laptop).
        "base_url": "",
        "api_key_env": "NEON_AI_GATEWAY_TOKEN",
        "model": os.getenv("NEON_AI_GATEWAY_MODEL", "gpt-5-mini"),
        "max_tokens": 1400,
    },
    "custom": {
        # Any OpenAI-compatible endpoint you run yourself: Ollama, LM Studio,
        # vLLM, llama.cpp. Same rule as ceo/: a local model is free, so try it
        # before a metered API.
        "base_url": os.getenv("CUSTOM_BASE_URL", ""),
        "api_key_env": "CUSTOM_API_KEY",
        "model": os.getenv("CUSTOM_MODEL", "local-model"),
        "max_tokens": 1400,
    },
}

AGENT_LIMITS = {"onboard": 320, "legis": 1400}


class AgentError(RuntimeError):
    pass


def configure_gateway(model: Optional[str] = None) -> Dict[str, Any]:
    """Point the `neon` provider at this branch's AI Gateway.

    Reads NEON_AI_GATEWAY_BASE_URL (bare host, no path) + NEON_AI_GATEWAY_TOKEN,
    which `neon deploy` / `neon env pull` inject. The OpenAI SDK appends the
    dialect path, so the base URL must end in /v1 for chat completions.
    """
    base = os.getenv("NEON_AI_GATEWAY_BASE_URL", "").strip().rstrip("/")
    if not base:
        raise AgentError(
            "NEON_AI_GATEWAY_BASE_URL is not set - run `neon env pull` or "
            "`neon deploy`, or set PROVIDER=deepseek with DEEPSEEK_API_KEY.")
    if not base.endswith("/v1"):
        base = base + "/v1"
    config = PROVIDERS["neon"]
    config["base_url"] = base
    config["model"] = (model or os.getenv("NEON_AI_GATEWAY_MODEL") or
                       config["model"])
    return config


def default_provider() -> str:
    """Local model first, then the gateway, then DeepSeek/Qwen keys."""
    if os.getenv("CUSTOM_BASE_URL"):
        return "custom"
    if os.getenv("NEON_AI_GATEWAY_TOKEN") and os.getenv("NEON_AI_GATEWAY_BASE_URL"):
        return "neon"
    return os.getenv("PROVIDER", "deepseek")


def _here(*parts: str) -> str:
    base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, *parts)


def load_prompt(agent: str) -> str:
    with open(_here("agents", f"{agent}_prompt.txt"), encoding="utf-8") as handle:
        return handle.read()


def load_schema(agent: str) -> Dict[str, Any]:
    with open(_here("agents", f"{agent}_schema.json"), encoding="utf-8") as handle:
        return json.load(handle)


def _strip_fences(text: str) -> str:
    text = text.strip()
    fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    return fenced.group(1) if fenced else text


def _extract(message: Any) -> str:
    """Prefer the tool call, fall back to message.content."""
    calls = getattr(message, "tool_calls", None) or []
    if calls:
        arguments = calls[0].function.arguments
        if isinstance(arguments, (dict, list)):
            return json.dumps(arguments)
        return str(arguments)
    content = getattr(message, "content", None)
    if content:
        return _strip_fences(content)
    raise AgentError("provider returned neither a tool call nor content")


def call_agent(agent: str, user_message: str, provider: str = "deepseek",
               schema: Optional[Dict[str, Any]] = None,
               prompt: Optional[str] = None,
               client_factory: Optional[Callable[[], Any]] = None,
               max_retries: int = 3,
               validate_output: bool = True) -> Dict[str, Any]:
    """Run one agent. Returns {ok, data|error, attempts, usage, validation}."""
    if provider not in PROVIDERS:
        raise ValueError(f"unknown provider: {provider}")
    config = PROVIDERS[provider]
    if provider == "neon" and not config.get("base_url"):
        config = configure_gateway()
    schema = schema or load_schema(agent)
    prompt = prompt or load_prompt(agent)

    if client_factory is None:  # imported lazily so tests need no SDK
        from openai import OpenAI  # type: ignore

        api_key = os.getenv(config["api_key_env"])
        if not api_key:
            # OpenAI-compatible local servers (Ollama, LM Studio) need no key.
            if provider == "custom":
                api_key = "local"
            else:
                raise AgentError(f"{config['api_key_env']} is not set")

        def client_factory() -> Any:
            kwargs: Dict[str, Any] = {"api_key": api_key,
                                      "base_url": config["base_url"]}
            # Corporate/SANDBOX proxies terminate TLS with their own CA. Point
            # AI_CA_BUNDLE at that bundle instead of disabling verification.
            ca_bundle = os.getenv("AI_CA_BUNDLE")
            if ca_bundle:
                import httpx  # type: ignore

                kwargs["http_client"] = httpx.Client(verify=ca_bundle)
            return OpenAI(**kwargs)

    client = client_factory()
    messages: List[Dict[str, str]] = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": user_message},
    ]
    last_error = "not attempted"
    usage_dump: Dict[str, Any] = {}

    for attempt in range(1, max_retries + 1):
        started = time.time()
        try:
            response = client.chat.completions.create(
                model=config["model"],
                messages=messages,
                temperature=0.1,
                max_tokens=AGENT_LIMITS.get(agent, config["max_tokens"]),
                tools=[{
                    "type": "function",
                    "function": {
                        "name": schema["name"],
                        "description": schema.get("description", agent),
                        "parameters": schema["schema"],
                    },
                }],
                tool_choice={"type": "function",
                             "function": {"name": schema["name"]}},
            )
        except Exception as exc:  # network, 401, 429, 5xx
            last_error = f"{type(exc).__name__}: {exc}"
            log.warning(json.dumps({
                "event": "provider_error", "agent": agent, "provider": provider,
                "attempt": attempt, "error": last_error,
                "ms": int((time.time() - started) * 1000),
            }))
            if attempt == max_retries:
                break
            time.sleep(2 ** attempt)
            continue

        choice = response.choices[0]
        finish = getattr(choice, "finish_reason", None)
        usage = getattr(response, "usage", None)
        if hasattr(usage, "model_dump"):
            usage_dump = usage.model_dump()
        elif isinstance(usage, dict):
            usage_dump = usage

        try:
            data = json.loads(_extract(choice.message))
        except (AgentError, json.JSONDecodeError) as exc:
            last_error = f"unparseable output: {exc}"
            if finish == "length":
                last_error += " (finish_reason=length – raise max_tokens)"
            log.warning(json.dumps({
                "event": "parse_error", "agent": agent, "provider": provider,
                "attempt": attempt, "finish_reason": finish, "error": last_error,
                "usage": usage_dump,
            }))
            if attempt == max_retries:
                break
            messages.append({"role": "assistant",
                             "content": str(getattr(choice.message, "content", ""))})
            messages.append({"role": "user", "content":
                             "That was not valid JSON. Return ONLY the JSON object."})
            continue

        problems = validate(agent, data) if validate_output else []
        log.info(json.dumps({
            "event": "agent_call", "agent": agent, "provider": provider,
            "model": config["model"], "attempt": attempt, "finish_reason": finish,
            "usage": usage_dump, "valid": not problems, "problems": problems,
        }))

        if not problems:
            return {"ok": True, "data": data, "attempts": attempt,
                    "usage": usage_dump, "validation": []}

        last_error = "schema/table violation: " + "; ".join(problems)
        if attempt == max_retries:
            return {"ok": False, "agent": agent, "error": last_error,
                    "attempts": attempt, "usage": usage_dump,
                    "validation": problems, "data": data}

        # One corrective round-trip that quotes the validator back at the model.
        messages.append({"role": "assistant", "content": json.dumps(data)})
        messages.append({"role": "user", "content":
                         "That JSON breaks these rules:\n- " + "\n- ".join(problems) +
                         "\nReturn the corrected JSON object only."})

    return {"ok": False, "agent": agent, "error": last_error,
            "attempts": max_retries}
