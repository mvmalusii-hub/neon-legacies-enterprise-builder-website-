"""Routing tests: local first, cloud only under cap, offline never lying."""
import os
import tempfile
import unittest
from typing import List, Optional

from ceo.backends import BackendError, Completion, OfflineBackend
from ceo.router import Router, tier_for
from ceo.state import Ledger

MESSAGES = [{"role": "system", "content": "be useful"},
            {"role": "user", "content": "what now?"}]


class FakeOllama:
    def __init__(self, fail: bool = False, models: Optional[List[str]] = None):
        self.fail = fail
        self.models = models or ["qwen3:4b", "qwen3:1.7b"]
        self.url = "http://fake:11434"
        self.calls: List[str] = []

    def health(self) -> bool:
        return not self.fail

    def installed_models(self) -> List[str]:
        return self.models

    def complete(self, messages, model=None, max_tokens=900, temperature=0.2):
        self.calls.append(model)
        if self.fail:
            raise BackendError("connection refused")
        return Completion(f"answer from {model}", f"ollama:{model}", model, 42)


class FakeCloud:
    def __init__(self, provider="deepseek", fail=False):
        self.provider = provider
        self.fail = fail
        self.calls = 0

    def complete(self, messages, model=None, max_tokens=900, temperature=0.2):
        self.calls += 1
        if self.fail:
            raise BackendError("401 unauthorised")
        return Completion("cloud answer", f"cloud:{self.provider}",
                          "deepseek-chat", 500)


CONFIG = {
    "ram_tier": "low",
    "ollama": {"url": "http://127.0.0.1:11434", "timeout_seconds": 5},
    "cloud": {"daily_token_cap": 1000, "providers": {}},
    "models": {"low": {"reason": "qwen3:4b", "fast": "qwen3:1.7b",
                       "code": "qwen2.5-coder:1.5b"}},
}


class TierTest(unittest.TestCase):
    def test_boundaries(self):
        self.assertEqual(tier_for(8), "low")
        self.assertEqual(tier_for(9.9), "low")
        self.assertEqual(tier_for(10), "mid")
        self.assertEqual(tier_for(25.9), "mid")
        self.assertEqual(tier_for(26), "high")


class RouterTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.ledger = Ledger(os.path.join(self.dir, "ceo.db"))

    def router(self, ollama=None, clouds=None, cap=None):
        config = dict(CONFIG)
        if cap is not None:
            config["cloud"] = {"daily_token_cap": cap, "providers": {}}
        return Router(config, self.ledger, ollama=ollama or FakeOllama(),
                      clouds=clouds if clouds is not None else [])

    def test_picks_the_tier_model(self):
        router = self.router()
        self.assertEqual(router.model_for("reason"), "qwen3:4b")
        self.assertEqual(router.model_for("code"), "qwen2.5-coder:1.5b")
        self.assertEqual(router.model_for("unknown"), "qwen3:4b")

    def test_chain_order_is_local_first_and_offline_last(self):
        router = self.router(clouds=[FakeCloud()])
        labels = [label for label, _ in router.chain("reason", MESSAGES, 500)]
        self.assertEqual(labels[0], "ollama:qwen3:4b")
        self.assertIn("ollama:qwen3:1.7b", labels)
        self.assertEqual(labels[-2], "cloud:deepseek")
        self.assertEqual(labels[-1], "offline:none")

    def test_primary_failure_falls_to_the_smaller_local_model(self):
        ollama = FakeOllama()
        router = self.router(ollama=ollama)
        original = ollama.complete

        def flaky(messages, model=None, max_tokens=900, temperature=0.2):
            if model == "qwen3:4b":
                raise BackendError("model not loaded")
            return original(messages, model, max_tokens)

        ollama.complete = flaky
        answer = router.answer("chief_of_staff", "reason", MESSAGES, 500)
        self.assertEqual(answer.backend, "ollama:qwen3:1.7b")
        self.assertEqual(len(answer.attempts), 2)
        self.assertFalse(answer.attempts[0].ok)

    def test_offline_is_the_last_word_and_says_so(self):
        router = self.router(ollama=FakeOllama(fail=True))
        answer = router.answer("developer", "reason", MESSAGES, 500)
        self.assertTrue(answer.text.startswith("[OFFLINE STUB"))
        self.assertEqual(answer.backend, "offline")



class RouterCloudTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.ledger = Ledger(os.path.join(self.dir, "ceo.db"))

    def router(self, ollama, clouds, cap):
        config = dict(CONFIG)
        config["cloud"] = {"daily_token_cap": cap, "providers": {}}
        return Router(config, self.ledger, ollama=ollama, clouds=clouds)

    def test_cloud_is_used_when_local_is_down(self):
        cloud = FakeCloud()
        router = self.router(FakeOllama(fail=True), [cloud], 1000)
        answer = router.answer("developer", "reason", MESSAGES, 500)
        self.assertEqual(answer.backend, "cloud:deepseek")
        self.assertEqual(self.ledger.tokens_today("deepseek"), 500)

    def test_cloud_cap_is_enforced_before_the_call(self):
        self.ledger.add_spend("deepseek", "deepseek-chat", 1000)
        cloud = FakeCloud()
        router = self.router(FakeOllama(fail=True), [cloud], 1000)
        answer = router.answer("developer", "reason", MESSAGES, 500)
        self.assertEqual(cloud.calls, 0)
        self.assertEqual(answer.backend, "offline")
        self.assertTrue(any("cap" in attempt.error for attempt in answer.attempts))

    def test_failed_attempts_are_recorded(self):
        router = self.router(FakeOllama(fail=True), [], 1000)
        router.answer("qa_warden", "reason", MESSAGES, 500)
        runs = self.ledger.query("SELECT backend, ok FROM runs ORDER BY rowid")
        self.assertTrue(runs)
        # every local attempt failed, and the honest fallback is what answered
        self.assertEqual(runs[-1]["backend"], "offline")
        self.assertTrue(any(row["ok"] == 0 for row in runs))

    def test_availability_reports_the_truth(self):
        router = self.router(FakeOllama(fail=True), [], 1000)
        state = router.availability()
        self.assertFalse(state["ollama_up"])
        self.assertEqual(state["installed"], [])
        self.assertEqual(state["tier"], "low")


class OfflineBackendTest(unittest.TestCase):
    def test_stub_is_labelled_and_echoes_the_question(self):
        completion = OfflineBackend().complete(
            [{"role": "user", "content": "draft the R600 file structure"}])
        self.assertIn("OFFLINE STUB", completion.text)
        self.assertIn("R600", completion.text)
        self.assertEqual(completion.model, "none")


if __name__ == "__main__":
    unittest.main()
