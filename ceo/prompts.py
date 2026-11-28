"""Turning a job description into a prompt, and a reply into work.

Two rules here:

* The agent gets its own JD, the shared ledger digest and the open approvals -
  nothing else. No repo dump, no 40 pages of context. Small models on a small
  machine need a small prompt.
* Handoffs are parsed from a strict line format (`HANDOFF: agent :: artifact`).
  A handoff that does not name a real agent is ignored and logged, so the org
  chart cannot be corrupted by a hallucinated colleague.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

HANDOFF_LINE = re.compile(r"^\s*HANDOFF:\s*([a-z_]+)\s*::\s*(.+)$", re.IGNORECASE)

OUTPUT_CONTRACT = """\
Answer in markdown, under 400 words, in exactly these sections:

## Decision
One sentence: what you decided to do, or why you are doing nothing today.

## Actions
1-3 numbered actions. Each one names a real artifact (a file, a message, a page)
and the first concrete step. No vague verbs.

## Handoff
For each other agent that must act, one line, exactly:
HANDOFF: <agent_id> :: <what you are handing over>
Valid agent ids: {agent_ids}
Write nothing else on a handoff line. If nobody needs to act, write "none".

## Needs approval
Anything the operator must personally approve before it leaves the machine
(publishing, sending, spending, trading, deploying, submitting). If nothing,
write "none".

## Evidence
The files, prices, dates or rule numbers you relied on. If you relied on
nothing verifiable, say so plainly instead of inventing a source.
"""


def load_org(root: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    with open(os.path.join(root, "ceo", "org.json"), encoding="utf-8") as handle:
        org = json.load(handle)
    with open(os.path.join(root, org.get("agent_manifest", "ceo/agents.json")),
              encoding="utf-8") as handle:
        agents = json.load(handle)
    return org, agents


def division_of(org: Dict[str, Any], division_id: str) -> Dict[str, Any]:
    for division in org.get("divisions", []):
        if division.get("id") == division_id:
            return division
    return {"id": division_id, "name": division_id, "mandate": "", "revenue_role": ""}


def system_prompt(agent: Dict[str, Any], org: Dict[str, Any],
                  agent_ids: List[str]) -> str:
    division = division_of(org, agent.get("division", ""))
    lines = [
        f"You are {agent['title']} at {org.get('company', 'the group')}, working for "
        f"{org.get('operator', 'the operator')}.",
        f"Division: {division.get('name')} - {division.get('mandate')}",
        f"Reports to: {agent.get('reports_to')}.",
        "",
        "MISSION",
        agent.get("mission", ""),
        "",
        "WHAT YOU ARE ACCOUNTABLE FOR",
    ]
    lines += [f"- {item}" for item in agent.get("responsibilities", [])]
    if agent.get("kpis"):
        lines += ["", "HOW YOU ARE MEASURED"] + [f"- {k}" for k in agent["kpis"]]
    guardrails = list(agent.get("guardrails", []))
    if org.get("budget", {}).get("hard_rules"):
        guardrails += org["budget"]["hard_rules"]
    if guardrails:
        lines += ["", "HARD RULES - breaking one of these is worse than doing nothing"]
        lines += [f"- {g}" for g in guardrails]
    if agent.get("approval_required"):
        lines += ["", "YOU MAY NEVER DO THESE WITHOUT EXPLICIT APPROVAL"]
        lines += [f"- {a}" for a in agent["approval_required"]]
    lines += ["", "The group has five operator seats: enterprise (Neon Legacies), "
                  "licc (Liwelile Impumelelo, NPO 167-542), code (mvmalusii-hub), "
                  "trading, and brand. Serve your own seat and do not wander.",
              "You are one agent in a workforce. Do your own job; hand the rest over.",
              "", OUTPUT_CONTRACT.format(agent_ids=", ".join(agent_ids))]
    return "\n".join(lines)


def task_prompt(task: Dict[str, Any], digest: str,
                approvals: List[Dict[str, Any]],
                history: Optional[List[Dict[str, Any]]] = None) -> str:
    payload = task.get("payload") or "{}"
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            payload = {"raw": payload}
    lines = [
        f"TASK: {task['title']}",
        f"Kind: {task.get('kind', 'plan')} | Priority: {task.get('priority', 5)} "
        f"| Attempt: {task.get('attempts', 1)}",
    ]
    if payload:
        lines.append("Details: " + json.dumps(payload, ensure_ascii=False)[:800])
    if task.get("parent_id"):
        lines.append(f"Handed to you by task {task['parent_id']}.")
    lines += ["", "WHAT THE GROUP DID RECENTLY", digest or "nothing yet"]
    if approvals:
        lines += ["", "WAITING ON THE OPERATOR (do not re-request these)"]
        lines += [f"- {a['agent']} / {a['kind']}: {a['reason']}" for a in approvals[:5]]
    if history:
        lines += ["", "YOUR LAST OUTPUTS - do not repeat them"]
        for item in history:
            snippet = (item.get("result") or "")[:300].replace("\n", " ")
            lines.append(f"- {snippet}")
    lines += ["", "Do the work now, in the required sections."]
    return "\n".join(lines)


def parse_handoffs(text: str, known_agents: List[str]) -> List[Tuple[str, str]]:
    """Only real colleagues, only once each, in the order they were asked for."""
    found: List[Tuple[str, str]] = []
    seen = set()
    for line in text.splitlines():
        match = HANDOFF_LINE.match(line)
        if not match:
            continue
        target = match.group(1).lower()
        artifact = match.group(2).strip()[:300]
        if target in known_agents and target not in seen:
            found.append((target, artifact))
            seen.add(target)
    return found
