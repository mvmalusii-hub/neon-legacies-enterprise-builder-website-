"""Daemon tests: a fake model, a real ledger - does the spiral actually turn?

These prove the claims that matter on a zero-budget machine:

* a scheduled task is enqueued once, run once, and written to an artifact
* a HANDOFF line becomes a real queued task for a real colleague
* the depth brake stops two agents passing the same job back and forth
* publishing/spending cannot happen without an approval row
* quiet hours park work instead of burning it
"""
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone

from ceo.daemon import AlreadyRunning, Daemon
from ceo.router import Answer

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class StubRouter:
    """Stands in for a model. Returns a fixed answer, records the prompt."""

    tier = "low"

    def __init__(self, text=None):
        self.text = text or "## Decision\nDo one thing.\n\n## Handoff\nnone\n"
        self.prompts = []

    def reset_health(self):
        pass

    def availability(self):
        return {"tier": "low", "ollama_up": True, "installed": ["qwen3:4b"],
                "wanted": ["qwen3:4b"], "cloud_keys": [], "cloud_tokens_today": 0,
                "cloud_cap": 0}

    def answer(self, agent, model_class, messages, max_tokens=900, task_id=None):
        self.prompts.append(messages)
        return Answer(self.text, "ollama:qwen3:4b", "qwen3:4b", 10, [])


def make_repo(**overrides):
    root = tempfile.mkdtemp()
    os.makedirs(os.path.join(root, "ceo"), exist_ok=True)
    for name in ("org.json", "agents.json"):
        shutil.copy(os.path.join(ROOT, "ceo", name), os.path.join(root, "ceo"))
    config = {
        "tick_seconds": 1, "max_workers": 1, "lease_seconds": 60,
        "heartbeat_stale_after": 180,
        "quiet_hours": {"start": "23:00", "end": "05:30", "min_priority": 8},
        "db": "ceo/var/ceo.db", "outbox": "ceo/var/outbox", "briefs": "ceo/var/briefs",
        "ollama": {"url": "http://127.0.0.1:11434", "timeout_seconds": 5},
        "ram_tier": "low", "cloud": {"daily_token_cap": 0, "providers": {}},
        "models": {"low": {"reason": "qwen3:4b", "fast": "qwen3:1.7b"}},
        "approval_kinds": ["publish", "send", "spend", "trade", "deploy", "submit"],
        "max_handoff_depth": 3, "max_open_tasks_per_agent": 3,
        "max_new_tasks_per_tick": 2,
        # Security is exercised in test_security.py; the clock tests below must
        # not have a remediation task stealing the single worker.
        "security": {"scan_daily": False, "backup_path": "ceo/var/backups"},
    }
    config.update(overrides)
    with open(os.path.join(root, "ceo", "config.json"), "w", encoding="utf-8") as handle:
        json.dump(config, handle)
    return root


class DaemonTest(unittest.TestCase):
    def setUp(self):
        self.root = make_repo()
        self.router = StubRouter()
        self.daemon = Daemon(root=self.root, router=self.router)
        self.pair("developer", "qa_warden")

    def pair(self, worker, checker):
        """Keep two real agents so a handoff has somewhere to land."""
        with open(os.path.join(self.root, "ceo", "agents.json"), encoding="utf-8") as handle:
            agents = json.load(handle)
        by_id = {agent["id"]: agent for agent in agents}
        worker_agent = dict(by_id[worker], cadence=["daily@00:01"])
        self.daemon.agents = [worker_agent]
        self.daemon.by_id = {worker: worker_agent, checker: by_id[checker]}
        self.daemon.agent_ids = list(self.daemon.by_id)

    def tearDown(self):
        try:
            self.daemon.ledger.close()
        except Exception:
            pass
        shutil.rmtree(self.root, ignore_errors=True)

    def moment(self, hh=9, mm=0):
        return datetime(2026, 3, 10, hh, mm, tzinfo=timezone.utc).astimezone()

    def test_a_tick_schedules_runs_and_writes_an_artifact(self):
        stats = self.daemon.tick(now=self.moment())
        self.assertEqual(stats["created"], 1)
        self.assertEqual(stats["ran"], 1)
        task = self.daemon.ledger.query("SELECT * FROM tasks")[0]
        self.assertEqual(task["status"], "done")
        self.assertTrue(os.path.exists(os.path.join(self.root, task["artifact"])))
        self.assertIn("MISSION", self.router.prompts[0][0]["content"])

    def test_the_same_day_is_never_scheduled_twice(self):
        self.daemon.tick(now=self.moment())
        stats = self.daemon.tick(now=self.moment(10))
        self.assertEqual(stats["created"], 0)


    def test_a_handoff_becomes_real_queued_work(self):
        self.daemon.router.text = ("## Decision\nBuilt the pack.\n\n"
                                   "## Handoff\nHANDOFF: qa_warden :: pack v1\n")
        self.daemon.tick(now=self.moment())
        children = self.daemon.ledger.query("SELECT * FROM tasks WHERE agent='qa_warden'")
        self.assertEqual(len(children), 1)
        self.assertEqual(children[0]["status"], "queued")
        parent = self.daemon.ledger.query("SELECT id FROM tasks WHERE agent='developer'")[0]
        self.assertEqual(children[0]["parent_id"], parent["id"])
        self.assertEqual(len(self.daemon.ledger.handoff_chain(parent["id"])), 1)

    def test_the_depth_brake_stops_an_endless_loop(self):
        self.daemon.router.text = "## Handoff\nHANDOFF: qa_warden :: again\n"
        task_id = self.daemon.ledger.enqueue(
            agent="developer", division="engineering", title="deep",
            payload={"depth": 3})
        task = self.daemon.ledger.claim_next(60)
        self.assertEqual(task["id"], task_id)
        self.daemon.execute(task)
        self.assertEqual(self.daemon.ledger.query(
            "SELECT * FROM tasks WHERE agent='qa_warden'"), [])
        self.assertEqual(len(self.daemon.ledger.handoff_chain(task_id)), 1)

    def test_publishing_is_gated_behind_an_approval(self):
        task_id = self.daemon.ledger.enqueue(
            agent="developer", division="engineering", title="post the case study",
            kind="publish")
        task = self.daemon.ledger.claim_next(60)
        result = self.daemon.execute(task)
        self.assertTrue(result.get("gated"))
        self.assertEqual(self.daemon.ledger.get_task(task_id)["status"],
                         "awaiting_approval")
        approvals = self.daemon.ledger.open_approvals()
        self.assertEqual(len(approvals), 1)
        self.assertEqual(approvals[0]["kind"], "publish")

    def test_quiet_hours_park_work_instead_of_burning_it(self):
        quiet_root = make_repo(quiet_hours={"start": "00:00", "end": "23:59",
                                            "min_priority": 8})
        daemon = Daemon(root=quiet_root, router=self.router)
        night_id = daemon.ledger.enqueue(agent="developer", division="engineering",
                                        title="night work", priority=3)
        stats = daemon.tick(now=self.moment(2))
        self.assertEqual(stats["ran"], 0)
        self.assertEqual(daemon.ledger.get_task(night_id)["status"], "queued")
        self.assertNotIn("done", daemon.ledger.counts())
        daemon.ledger.close()
        shutil.rmtree(quiet_root, ignore_errors=True)

    def test_the_brief_is_built_from_the_ledger(self):
        self.daemon.tick(now=self.moment())
        path = os.path.join(self.root, self.daemon.write_brief())
        with open(path, encoding="utf-8") as handle:
            body = handle.read()
        self.assertIn("# CEO brief", body)
        self.assertIn("developer", body)
        self.assertIn("R0.00", body)

    def test_heartbeat_proves_life(self):
        self.daemon.tick(now=self.moment())
        beat = self.daemon.ledger.last_heartbeat()
        self.assertIsNotNone(beat)
        self.assertEqual(beat["pid"], os.getpid())

    def test_only_one_ceo_can_hold_the_lock(self):
        self.daemon.acquire()
        try:
            with self.assertRaises(AlreadyRunning):
                Daemon(root=self.root, router=self.router).acquire()
        finally:
            self.daemon.release()

    def test_a_worker_error_never_kills_the_daemon(self):
        def explode(*args, **kwargs):
            raise RuntimeError("model melted")

        self.router.answer = explode
        self.daemon.tick(now=self.moment())
        task = self.daemon.ledger.query("SELECT * FROM tasks")[0]
        self.assertEqual(task["status"], "failed")
        self.assertIn("model melted", task["error"])


class DaemonOfflineTest(unittest.TestCase):
    def test_a_finished_task_is_stored_with_its_artifact(self):
        root = make_repo()
        daemon = Daemon(root=root, router=StubRouter("## Decision\nstub\n"))
        daemon.ledger.enqueue(agent="records_clerk", division="office", title="digest")
        task = daemon.ledger.claim_next(60)
        daemon.execute(task)
        stored = daemon.ledger.get_task(task["id"])
        self.assertEqual(stored["status"], "done")
        self.assertTrue(os.path.exists(os.path.join(root, stored["artifact"])))
        daemon.ledger.close()
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
