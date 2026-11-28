"""Ledger tests: leases, dedupe, the approval gate and the spend brake."""
import os
import tempfile
import unittest
from datetime import timedelta

from ceo.state import Ledger, iso, utcnow


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.ledger = Ledger(os.path.join(self.dir, "ceo.db"))

    def enqueue(self, **kwargs):
        defaults = dict(agent="developer", division="engineering", title="do a thing")
        defaults.update(kwargs)
        return self.ledger.enqueue(**defaults)

    def test_claim_respects_priority(self):
        low = self.enqueue(title="low", priority=1)
        high = self.enqueue(title="high", priority=9)
        claimed = self.ledger.claim_next(60)
        self.assertEqual(claimed["id"], high)
        self.assertEqual(self.ledger.claim_next(60)["id"], low)

    def test_claim_leaves_a_lease(self):
        task_id = self.enqueue()
        claimed = self.ledger.claim_next(60)
        self.assertEqual(claimed["status"], "leased")
        self.assertGreater(claimed["lease_until"], iso())
        self.assertEqual(claimed["attempts"], 1)
        self.assertEqual(self.ledger.get_task(task_id)["status"], "leased")

    def test_two_claims_never_share_a_task(self):
        self.enqueue()
        self.assertIsNotNone(self.ledger.claim_next(60))
        self.assertIsNone(self.ledger.claim_next(60))

    def test_future_task_is_not_claimed(self):
        self.enqueue(due_at=iso(utcnow() + timedelta(hours=2)))
        self.assertIsNone(self.ledger.claim_next(60))

    def test_expired_lease_comes_back(self):
        self.enqueue()
        self.ledger.claim_next(60)
        later = utcnow() + timedelta(minutes=5)
        self.assertEqual(self.ledger.requeue_stale(later), 1)
        self.assertEqual(self.ledger.counts().get("queued"), 1)

    def test_expired_lease_parks_after_max_attempts(self):
        task_id = self.enqueue()
        self.ledger.claim_next(60)
        self.ledger.fail(task_id, "boom", retry=True)
        for _ in range(2):
            self.ledger.claim_next(60)
        self.ledger.requeue_stale(utcnow() + timedelta(minutes=5), max_attempts=1)
        self.assertEqual(self.ledger.get_task(task_id)["status"], "failed")

    def test_dedupe_key_is_idempotent(self):
        first = self.enqueue(dedupe_key="dev:daily:2026-03-10")
        second = self.enqueue(dedupe_key="dev:daily:2026-03-10")
        self.assertTrue(first)
        self.assertEqual(second, "")
        self.assertEqual(self.ledger.counts().get("queued"), 1)

    def test_approval_blocks_then_releases(self):
        task_id = self.enqueue(kind="publish")
        approval = self.ledger.request_approval("brand_director", "publish",
                                                "post the case study", task_id)
        self.assertEqual(self.ledger.get_task(task_id)["status"], "awaiting_approval")
        self.assertEqual(len(self.ledger.open_approvals()), 1)
        self.assertTrue(self.ledger.decide(approval, approve=True, note="go"))
        self.assertEqual(self.ledger.get_task(task_id)["status"], "queued")
        self.assertEqual(self.ledger.open_approvals(), [])

    def test_approval_can_only_be_decided_once(self):
        approval = self.ledger.request_approval("risk_officer", "trade", "open a position")
        self.assertTrue(self.ledger.decide(approval, approve=False))
        self.assertFalse(self.ledger.decide(approval, approve=True))

    def test_rejection_cancels_the_task(self):
        task_id = self.enqueue(kind="send")
        approval = self.ledger.request_approval("admin_manager", "send", "email", task_id)
        self.ledger.decide(approval, approve=False)
        self.assertEqual(self.ledger.get_task(task_id)["status"], "cancelled")

    def test_spend_is_totalled_per_day(self):
        self.ledger.add_spend("deepseek", "deepseek-chat", 100)
        self.ledger.add_spend("deepseek", "deepseek-chat", 50)
        self.assertEqual(self.ledger.tokens_today(), 150)
        self.assertEqual(self.ledger.tokens_today("deepseek"), 150)
        self.assertEqual(self.ledger.tokens_today("groq"), 0)

    def test_handoff_chain_is_traceable(self):
        parent = self.enqueue()
        child = self.enqueue(agent="qa_warden", division="engineering",
                             title="verify", parent_id=parent)
        self.ledger.add_handoff(parent, "developer", "qa_warden", "branch + evidence")
        chain = self.ledger.handoff_chain(parent)
        self.assertEqual(len(chain), 1)
        self.assertEqual(chain[0]["to_agent"], "qa_warden")
        self.assertEqual(self.ledger.get_task(child)["parent_id"], parent)

    def test_digest_is_readable(self):
        self.enqueue(title="ship the order form")
        self.assertIn("ship the order form", self.ledger.digest())

    def test_survives_reopening(self):
        self.enqueue(title="durable")
        self.ledger.close()
        again = Ledger(os.path.join(self.dir, "ceo.db"))
        self.assertEqual(again.counts().get("queued"), 1)
        again.close()


if __name__ == "__main__":
    unittest.main()
