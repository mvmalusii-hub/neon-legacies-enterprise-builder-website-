"""Prompt tests: the JD reaches the model, and only real colleagues get handoffs."""
import json
import os
import unittest

from ceo import prompts

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class OrgTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.org, cls.agents = prompts.load_org(ROOT)
        cls.by_id = {agent["id"]: agent for agent in cls.agents}

    def test_every_agent_has_a_job_description(self):
        for agent in self.agents:
            self.assertTrue(agent["mission"], agent["id"])
            self.assertGreaterEqual(len(agent["responsibilities"]), 4, agent["id"])
            self.assertTrue(agent["kpis"], agent["id"])

    def test_every_handoff_names_a_real_colleague(self):
        known = set(self.by_id) | {"operator"}
        for agent in self.agents:
            for handoff in agent.get("handoffs", []):
                self.assertIn(handoff["to"], known, agent["id"])

    def test_every_division_lists_existing_agents(self):
        for division in self.org["divisions"]:
            for agent_id in division["agents"]:
                self.assertIn(agent_id, self.by_id, division["id"])

    def test_the_four_operator_functions_are_covered(self):
        seats = " ".join(self.org["operator_seats"]).lower()
        for seat in ("neon legacies", "impumelelo", "programmer", "trad",
                     "brand"):
            self.assertIn(seat, seats)

    def test_four_agents_hold_a_veto(self):
        vetoes = {agent["id"] for agent in self.agents if agent.get("veto")}
        self.assertEqual(vetoes, {"chief_finance", "qa_warden", "risk_officer", "ciso"})


class SystemPromptTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.org, cls.agents = prompts.load_org(ROOT)
        cls.ids = [agent["id"] for agent in cls.agents]

    def test_carries_mission_rules_and_the_output_contract(self):
        agent = next(a for a in self.agents if a["id"] == "admin_manager")
        text = prompts.system_prompt(agent, self.org, self.ids)
        self.assertIn(agent["mission"], text)
        self.assertIn("HARD RULES", text)
        self.assertIn("## Handoff", text)
        self.assertIn("HANDOFF: <agent_id> ::", text)
        for guardrail in agent["guardrails"]:
            self.assertIn(guardrail, text)

    def test_budget_rules_are_pushed_into_every_prompt(self):
        agent = self.agents[0]
        text = prompts.system_prompt(agent, self.org, self.ids)
        self.assertIn("No paid API call", text)

    def test_approval_list_is_stated(self):
        agent = next(a for a in self.agents if a["id"] == "risk_officer")
        text = prompts.system_prompt(agent, self.org, self.ids)
        self.assertIn("NEVER DO THESE WITHOUT EXPLICIT APPROVAL", text)
        self.assertIn("paper", text.lower())


class TaskPromptTest(unittest.TestCase):
    def test_includes_history_approvals_and_details(self):
        task = {"id": "t_1", "title": "qualify today's leads", "kind": "plan",
                "priority": 6, "attempts": 1,
                "payload": json.dumps({"source": "site form"})}
        text = prompts.task_prompt(task, "- [done] ops_director: plan",
                                   [{"agent": "brand_director", "kind": "publish",
                                     "reason": "case study"}],
                                   [{"result": "yesterday's answer"}])
        self.assertIn("qualify today's leads", text)
        self.assertIn("site form", text)
        self.assertIn("ops_director: plan", text)
        self.assertIn("case study", text)
        self.assertIn("yesterday's answer", text)


class HandoffParseTest(unittest.TestCase):
    KNOWN = ["qa_warden", "developer", "brand_director"]

    def test_reads_valid_lines(self):
        text = ("## Handoff\n"
                "HANDOFF: qa_warden :: branch + evidence\n"
                "HANDOFF: brand_director :: case study brief\n")
        self.assertEqual(prompts.parse_handoffs(text, self.KNOWN),
                         [("qa_warden", "branch + evidence"),
                          ("brand_director", "case study brief")])

    def test_ignores_invented_colleagues(self):
        text = "HANDOFF: imaginary_cfo :: do the books"
        self.assertEqual(prompts.parse_handoffs(text, self.KNOWN), [])

    def test_dedupes_and_is_case_insensitive(self):
        text = ("HANDOFF: QA_WARDEN :: first\n"
                "HANDOFF: qa_warden :: second\n")
        self.assertEqual(prompts.parse_handoffs(text, self.KNOWN),
                         [("qa_warden", "first")])

    def test_ignores_prose_that_mentions_handoff(self):
        text = "I will HANDOFF: nothing because the format must be exact."
        self.assertEqual(prompts.parse_handoffs(text, self.KNOWN), [])


if __name__ == "__main__":
    unittest.main()
