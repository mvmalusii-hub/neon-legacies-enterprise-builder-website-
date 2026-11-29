"""Which model answers, in which order, and why it is allowed to.

The chain is fixed and boring on purpose:

    1. the local model this agent's class asks for   (Ollama, free, offline)
    2. the smaller local model of that class         (still free, still offline)
    3. a cloud provider with a key, under the daily cap
    4. the labelled offline stub                     (never pretends)

Every attempt is written to `runs`, and every cloud token to `spend`, *before*
the next candidate is tried - so a crash cannot hide a paid call.
"""
from __future__ import annotations

import os
import time
from typing import Any, Dict, List, NamedTuple, Optional

from .backends import (BackendError, CloudBackend, Completion, OfflineBackend,
                       OllamaBackend, cloud_backends)
from .security import redact_messages


class Attempt(NamedTuple):
    backend: str
    model: str
    ok: bool
    error: str
    ms: int


class Answer(NamedTuple):
    text: str
    backend: str
    model: str
    tokens: int
    attempts: List[Attempt]


def detect_ram_gb() -> float:
    """Total physical RAM, best effort, no psutil."""
    try:
        if os.path.exists("/proc/meminfo"):
            with open("/proc/meminfo", encoding="utf-8") as handle:
                for line in handle:
                    if line.startswith("MemTotal:"):
                        return int(line.split()[1]) / 1024 / 1024
    except (OSError, ValueError, IndexError):
        pass
    try:  # macOS
        import subprocess
        out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True,
                             text=True, timeout=5)
        if out.returncode == 0:
            return int(out.stdout.strip()) / 1024 ** 3
    except (OSError, ValueError, Exception):
        pass
    try:  # Windows, no dependency
        import ctypes

        class MemoryStatus(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        status = MemoryStatus()
        status.dwLength = ctypes.sizeof(MemoryStatus)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
        return status.ullTotalPhys / 1024 ** 3
    except Exception:
        return 8.0


def tier_for(ram_gb: float) -> str:
    if ram_gb < 10:
        return "low"
    if ram_gb < 26:
        return "mid"
    return "high"
class Router:
    def __init__(self, config: Dict[str, Any], ledger,
                 ollama: Optional[OllamaBackend] = None,
                 clouds: Optional[List[CloudBackend]] = None):
        self.config = config
        self.ledger = ledger
        configured = config.get("ram_tier")
        self.tier = configured if configured in ("low", "mid", "high") else tier_for(detect_ram_gb())
        ollama_conf = config.get("ollama", {})
        self.ollama = ollama or OllamaBackend(
            url=ollama_conf.get("url", "http://127.0.0.1:11434"),
            timeout=int(ollama_conf.get("timeout_seconds", 180)))
        cloud_conf = (config.get("cloud") or {}).get("providers") or {}
        self.clouds = clouds if clouds is not None else cloud_backends(cloud_conf)
        self.cloud_cap = int((config.get("cloud") or {}).get("daily_token_cap", 0))
        self.redact = bool((config.get("security") or {}).get("redact_cloud_prompts", True))
        self._health: Optional[bool] = None

    # ------------------------------------------------------------------ models
    def models(self) -> Dict[str, str]:
        return self.config.get("models", {}).get(self.tier, {})

    def model_for(self, model_class: str) -> str:
        table = self.models()
        return table.get(model_class) or table.get("reason") or "qwen3:4b"

    def smaller_model(self, model_class: str) -> Optional[str]:
        """A step down on the same class, not a random other model."""
        fallback = self.models().get("fast")
        chosen = self.model_for(model_class)
        return fallback if fallback and fallback != chosen else None

    # --------------------------------------------------------------- candidates
    def chain(self, model_class: str, messages: List[Dict[str, str]],
              max_tokens: int) -> List[tuple]:
        """The ordered list of things that may answer: (label, callable)."""
        chain: List[tuple] = []
        primary = self.model_for(model_class)
        chain.append((f"ollama:{primary}",
                      lambda m=primary: self.ollama.complete(messages, m, max_tokens)))
        secondary = self.smaller_model(model_class)
        if secondary:
            chain.append((f"ollama:{secondary}",
                          lambda m=secondary: self.ollama.complete(messages, m, max_tokens)))
        safe_messages = redact_messages(messages)[0] if self.redact else messages
        for cloud in self.clouds:
            chain.append((f"cloud:{cloud.provider}",
                          lambda c=cloud, m=safe_messages: c.complete(m, None, max_tokens)))
        chain.append(("offline:none",
                      lambda: OfflineBackend().complete(messages, None, max_tokens)))
        return chain

    def availability(self) -> Dict[str, Any]:
        if self._health is None:
            self._health = self.ollama.health()
        return {
            "tier": self.tier,
            "ollama_up": self._health,
            "ollama_url": self.ollama.url,
            "installed": self.ollama.installed_models() if self._health else [],
            "wanted": sorted({self.model_for(c) for c in ("reason", "fast", "code", "vision")}),
            "cloud_keys": [c.provider for c in self.clouds],
            "cloud_tokens_today": self.ledger.tokens_today() if self.ledger else 0,
            "cloud_cap": self.cloud_cap,
        }

    def reset_health(self) -> None:
        self._health = None

    # --------------------------------------------------------------------- run
    def answer(self, agent: str, model_class: str, messages: List[Dict[str, str]],
               max_tokens: int = 900, task_id: Optional[str] = None) -> Answer:
        attempts: List[Attempt] = []
        redaction_logged = False

        for label, call in self.chain(model_class, messages, max_tokens):
            if label.startswith("cloud:"):
                if self.cloud_cap and self.ledger.tokens_today() >= self.cloud_cap:
                    attempts.append(Attempt(label, "", False,
                                            "daily cloud token cap reached", 0))
                    continue
                if self.redact and not redaction_logged:
                    # The only moment this machine leaks is here: record how
                    # much was masked before the prompt leaves (chain() masks).
                    _, masked = redact_messages(messages)
                    if masked:
                        self.ledger.record_run(task_id, agent, "redaction", "pre-cloud",
                                               True, 0, 0, f"{masked} values masked")
                    redaction_logged = True
            started = time.time()
            try:
                completion: Completion = call()
            except BackendError as exc:
                ms = int((time.time() - started) * 1000)
                attempts.append(Attempt(label, "", False, str(exc), ms))
                self.ledger.record_run(task_id, agent, label, "", False, 0, ms, str(exc))
                continue

            ms = int((time.time() - started) * 1000)
            tokens = completion.tokens
            if completion.backend.startswith("cloud:"):
                # Ledger first, so the cap survives a crash on the next line.
                self.ledger.add_spend(completion.backend.split(":", 1)[1],
                                      completion.model, tokens)
            self.ledger.record_run(task_id, agent, completion.backend,
                                   completion.model, True, tokens, ms)
            attempts.append(Attempt(completion.backend, completion.model, True, "", ms))
            return Answer(completion.text, completion.backend, completion.model,
                          tokens, attempts)

        return Answer("", "none", "", 0, attempts)
