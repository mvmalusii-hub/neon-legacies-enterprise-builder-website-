"""Model access with zero dependencies: Ollama over HTTP, cloud only on a key.

`urllib` instead of the SDKs is deliberate. On a budget-zero machine every
dependency is a thing that can break at 2am, and the two protocols we need
(Ollama's `/api/chat` and OpenAI-compatible `/chat/completions`) are a few lines
of JSON each.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, NamedTuple, Optional, Sequence


class BackendError(RuntimeError):
    """Anything that stops a model answering: no server, no key, bad JSON."""


class Completion(NamedTuple):
    text: str
    backend: str
    model: str
    tokens: int


def _post_json(url: str, payload: Dict[str, Any], headers: Dict[str, str],
               timeout: int) -> Dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST")
    request.add_header("Content-Type", "application/json")
    for key, value in headers.items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise BackendError(f"HTTP {exc.code} from {url}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise BackendError(f"cannot reach {url}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise BackendError(f"{url} returned non-JSON: {exc}") from exc


def _get_json(url: str, timeout: int) -> Dict[str, Any]:
    request = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise BackendError(f"HTTP {exc.code} from {url}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise BackendError(f"cannot reach {url}: {exc}") from exc


def estimate_tokens(text: str) -> int:
    """Rough and honest - only used when the server does not report usage."""
    return max(1, len(text) // 4)


class OllamaBackend:
    """The default backend. Local, free, and the reason this works offline."""

    name = "ollama"

    def __init__(self, url: str = "http://127.0.0.1:11434",
                 timeout: int = 180, model: str = "qwen3:4b"):
        self.url = url.rstrip("/")
        self.timeout = timeout
        self.model = model

    # ------------------------------------------------------------------ probes
    def health(self) -> bool:
        try:
            _get_json(f"{self.url}/api/tags", min(self.timeout, 5))
            return True
        except BackendError:
            return False

    def installed_models(self) -> List[str]:
        try:
            payload = _get_json(f"{self.url}/api/tags", min(self.timeout, 8))
        except BackendError:
            return []
        return sorted(m.get("name", "") for m in payload.get("models", []) if m.get("name"))

    def has_model(self, model: str) -> bool:
        """True if this tag is installed, ignoring a missing/extra ':latest'."""
        installed = self.installed_models()
        base = model.split(":")[0]
        return any(name == model or name.split(":")[0] == base for name in installed)

    # -------------------------------------------------------------------- call
    def complete(self, messages: Sequence[Dict[str, str]], model: Optional[str] = None,
                 max_tokens: int = 900, temperature: float = 0.2) -> Completion:
        model = model or self.model
        payload = {
            "model": model,
            "messages": list(messages),
            "stream": False,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        data = _post_json(f"{self.url}/api/chat", payload, {}, self.timeout)
        text = ((data.get("message") or {}).get("content") or "").strip()
        if not text:
            raise BackendError(f"ollama returned no content for {model} "
                               f"(done_reason={data.get('done_reason')})")
        tokens = int(data.get("prompt_eval_count") or 0) + int(data.get("eval_count") or 0)
        if not tokens:
            tokens = (estimate_tokens(" ".join(m.get("content", "") for m in messages))
                      + estimate_tokens(text))
        return Completion(text=text, backend=f"ollama:{model}", model=model, tokens=tokens)
class CloudBackend:
    """OpenAI-compatible endpoint, used only when a free key exists and the daily
    token cap has room. Never the first choice."""

    name = "cloud"

    def __init__(self, provider: str, base_url: str, model: str, api_key: str,
                 timeout: int = 120):
        self.provider = provider
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout

    def complete(self, messages: Sequence[Dict[str, str]], model: Optional[str] = None,
                 max_tokens: int = 900, temperature: float = 0.2) -> Completion:
        model = model or self.model
        data = _post_json(
            f"{self.base_url}/chat/completions",
            {"model": model, "messages": list(messages), "max_tokens": max_tokens,
             "temperature": temperature},
            {"Authorization": f"Bearer {self.api_key}"},
            self.timeout)
        choices = data.get("choices") or []
        if not choices:
            raise BackendError(f"{self.provider} returned no choices")
        text = ((choices[0].get("message") or {}).get("content") or "").strip()
        if not text:
            raise BackendError(f"{self.provider} returned empty content "
                               f"(finish_reason={choices[0].get('finish_reason')})")
        usage = data.get("usage") or {}
        tokens = int(usage.get("total_tokens") or
                     estimate_tokens(" ".join(m.get("content", "") for m in messages))
                     + estimate_tokens(text))
        return Completion(text=text, backend=f"cloud:{self.provider}",
                          model=model, tokens=tokens)


class OfflineBackend:
    """No model at all - and it refuses to pretend.

    It returns a labelled skeleton containing the prompt it was given, so the
    machinery (tasks, handoffs, briefs, approvals) stays testable and visible,
    while making it impossible to mistake the output for finished thinking.
    """

    name = "offline"

    def complete(self, messages: Sequence[Dict[str, str]], model: Optional[str] = None,
                 max_tokens: int = 900, temperature: float = 0.2) -> Completion:
        prompt = messages[-1].get("content", "") if messages else ""
        text = (
            "[OFFLINE STUB - no model answered, this is not a real answer]\n\n"
            "The CEO loop is alive: this task was scheduled, routed and logged.\n"
            "What a model would have been asked:\n"
            + "\n".join("  " + line for line in prompt.splitlines()[:12])
            + "\n\nFix: run `ollama serve`, then `ceo/scripts/pull-models.sh low`, "
              "then re-run this task."
        )
        return Completion(text=text, backend="offline", model="none",
                          tokens=estimate_tokens(prompt))


def cloud_backends(config: Dict[str, Any]) -> List[CloudBackend]:
    """Every configured provider that actually has a key in the environment."""
    backends: List[CloudBackend] = []
    for provider, settings in (config or {}).items():
        key = os.getenv(settings.get("api_key_env", ""), "")
        if key:
            backends.append(CloudBackend(provider=provider,
                                         base_url=settings["base_url"],
                                         model=settings["model"],
                                         api_key=key))
    return backends
