"""Command line for the CEO: run it, look at it, ask it, approve it.

    python -m ceo.cli run                 # the daemon (this is the always-alive bit)
    python -m ceo.cli tick                # one pass, for cron/Task Scheduler/tests
    python -m ceo.cli status              # heartbeat, queue, approvals, spend
    python -m ceo.cli brief               # today's brief, built from the ledger
    python -m ceo.cli org                 # the workforce as a tree
    python -m ceo.cli ask developer "..." # one agent, one answer
    python -m ceo.cli approvals           # what is waiting on a human
    python -m ceo.cli approve <id> --yes  # decide one
    python -m ceo.cli doctor              # is this machine ready?
    python -m ceo.cli models              # what to pull, given this RAM
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import datetime
from typing import Dict, List, Optional

from . import prompts, scheduler
from .daemon import AlreadyRunning, Daemon
from .router import detect_ram_gb, tier_for
from .state import Ledger, parse, utcnow

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _daemon(args) -> Daemon:
    return Daemon(root=getattr(args, "root", ROOT) or ROOT,
                  config_path=getattr(args, "config", None) or None)


def _light_config(root: str, config_path: Optional[str] = None) -> Dict:
    """Read the config without constructing a Daemon.

    `ceo security` and `ceo backup status` must be able to look at a machine
    *without creating the ledger first* - otherwise the scan reports on state
    the scan itself just made. That was a real bug: a fresh checkout reported
    'no backup archive' because opening the CLI created the database.
    """
    path = config_path or os.path.join(root, "ceo", "config.json")
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


def _ledger(args) -> Ledger:
    daemon = _daemon(args)
    return daemon.ledger


def _age(seconds: float) -> str:
    if seconds < 120:
        return f"{int(seconds)}s"
    if seconds < 7200:
        return f"{int(seconds / 60)}m"
    return f"{seconds / 3600:.1f}h"


# --------------------------------------------------------------------------- run
def cmd_run(args) -> int:
    daemon = _daemon(args)
    try:
        return daemon.run_forever()
    except AlreadyRunning as exc:
        print(f"already alive: {exc}")
        return 0


def cmd_tick(args) -> int:
    daemon = _daemon(args)
    stats = daemon.tick()
    print(json.dumps(stats, indent=2, ensure_ascii=False))
    return 0


# ------------------------------------------------------------------------ status
def cmd_status(args) -> int:
    daemon = _daemon(args)
    ledger = daemon.ledger
    beat = ledger.last_heartbeat()
    now = datetime.now(utcnow().tzinfo)
    age = (now - parse(beat["ts"])).total_seconds() if beat else None
    stale_after = int(daemon.config.get("heartbeat_stale_after", 180))
    alive = age is not None and age <= stale_after
    counts = ledger.counts() or {}
    approvals = ledger.open_approvals()
    spend = ledger.tokens_today()

    print(f"CEO        {'ALIVE' if alive else 'NOT RUNNING'}"
          + (f" (last beat {_age(age)} ago, pid {beat['pid']})" if beat else " (never started)"))
    print(f"model tier {daemon.router.tier} | ollama {daemon.router.availability()['ollama_up']}"
          f" | cloud tokens today {spend}")
    print(f"queue      " + (", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
                           or "empty"))
    print(f"approvals  {len(approvals)} open")
    for approval in approvals[:5]:
        print(f"   [{approval['kind']}] {approval['agent']}: "
              f"{approval['reason'][:90]} ({approval['id']})")
    rows = ledger.query("SELECT agent,status,title,artifact FROM tasks "
                        "ORDER BY created_at DESC LIMIT 5")
    if rows:
        print("last tasks")
        for row in rows:
            print(f"   {row['status']:<10} {row['agent']:<16} {row['title'][:60]}")
    print(f"brief      {daemon.write_brief()}")
    return 0 if alive or not args.strict else 1


def cmd_brief(args) -> int:
    daemon = _daemon(args)
    path = os.path.join(daemon.root, daemon.write_brief(force=args.force))
    print(open(path, encoding="utf-8").read())
    return 0


# --------------------------------------------------------------------------- org
def cmd_org(args) -> int:
    org, agents = prompts.load_org(ROOT)
    by_id = {agent["id"]: agent for agent in agents}
    print(f"{org['company']} - {len(divisions_agents(org))} agents, "
          f"{len(org['divisions'])} divisions, budget R{org['budget']['cash_per_month']}")
    for division in org["divisions"]:
        print(f"\n{division['name']}  ({division['revenue_role']})")
        print(f"  mandate: {division['mandate']}")
        for agent_id in division["agents"]:
            agent = by_id[agent_id]
            veto = " [VETO]" if agent.get("veto") else ""
            print(f"  - {agent_id:<17} {agent['title']}{veto}")
            if args.verbose:
                print(f"      {agent['mission']}")
                for item in agent.get("responsibilities", []):
                    print(f"      * {item}")
                for handoff in agent.get("handoffs", []):
                    print(f"      -> {handoff['to']}: {handoff['artifact']}")
    return 0


def divisions_agents(org) -> List[str]:
    return [agent for division in org["divisions"] for agent in division["agents"]]
# -------------------------------------------------------------------------- add
def cmd_add(args) -> int:
    """Hand the CEO a piece of work without writing Python."""
    daemon = _daemon(args)
    agent = daemon.by_id.get(args.agent)
    if not agent:
        print(f"no such agent: {args.agent}\n\navailable:\n  "
              + "\n  ".join(f"{a['id']:<18} {a['title']}" for a in daemon.agents))
        return 2
    payload: Dict[str, str] = {}
    for pair in args.payload or []:
        if "=" in pair:
            key, value = pair.split("=", 1)
            payload[key.strip()] = value.strip()
    task_id = daemon.ledger.enqueue(
        agent=agent["id"], division=agent["division"], title=args.title,
        kind=args.kind, payload=payload, priority=args.priority)
    if not task_id:
        print("that task was already queued today (dedupe key hit)")
        return 0
    print(f"{task_id} queued for {agent['id']} - {agent['title']}")
    print(f"  kind: {args.kind}  priority: {args.priority}"
          + (f"  payload: {json.dumps(payload)}" if payload else ""))
    print("  the daemon will pick it up on its next tick; "
          "`ceo tick` runs one pass now, `ceo status` shows it")
    return 0


# --------------------------------------------------------------------- security
def cmd_security(args) -> int:
    from . import security as sec
    root = getattr(args, "root", ROOT) or ROOT
    conf = dict(_light_config(root, getattr(args, "config", None)).get("security") or {})
    if args.online:
        conf["online_probe"] = True
    result = sec.scan(root, conf, online=bool(conf.get("online_probe")))

    if args.write:
        directory = os.path.join(root, "ceo", "var", "security")
        os.makedirs(directory, exist_ok=True)
        day = datetime.now().strftime("%Y-%m-%d")
        json_path = os.path.join(directory, f"{day}.json")
        md_path = os.path.join(directory, f"{day}.md")
        with open(json_path, "w", encoding="utf-8") as handle:
            json.dump(result, handle, indent=2, ensure_ascii=False)
        with open(md_path, "w", encoding="utf-8") as handle:
            handle.write(sec.report_markdown(result))
        print(f"written: {os.path.relpath(md_path, root)}", file=sys.stderr)

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(sec.report_markdown(result))

    threshold = args.fail_on or conf.get("fail_on", "high")
    worst = sec.SEVERITIES.get(result["worst"], -1)
    limit = sec.SEVERITIES.get(threshold, sec.SEVERITIES["high"])
    return 1 if worst >= limit and worst >= 0 else 0


# -------------------------------------------------------------------------- ask
def cmd_ask(args) -> int:
    daemon = _daemon(args)
    agent = daemon.by_id.get(args.agent)
    if not agent:
        print(f"no such agent: {args.agent}\navailable: {', '.join(daemon.agent_ids)}")
        return 2
    messages = [
        {"role": "system", "content": prompts.system_prompt(agent, daemon.org, daemon.agent_ids)},
        {"role": "user", "content": prompts.task_prompt(
            {"id": "ad-hoc", "title": args.message, "kind": "plan", "priority": 5},
            daemon.ledger.digest(), daemon.ledger.open_approvals(),
            daemon.ledger.recent_results(agent["id"], 2))},
    ]
    answer = daemon.router.answer(agent["id"], agent.get("model_class", "reason"), messages)
    if not answer.text:
        print("no backend answered. `python -m ceo.cli doctor` will say why.")
        for attempt in answer.attempts:
            print(f"  {attempt.backend}: {attempt.error}")
        return 1
    print(answer.text)
    print(f"\n-- {answer.backend} | {answer.tokens} tokens", file=sys.stderr)
    return 0


# -------------------------------------------------------------------- approvals
def cmd_approvals(args) -> int:
    ledger = _ledger(args)
    open_items = ledger.open_approvals()
    if not open_items:
        print("nothing waiting on you")
        return 0
    for item in open_items:
        print(f"{item['id']}  [{item['kind']}]  {item['agent']}  {item['created_at']}")
        print(f"   {item['reason']}\n")
    return 0


def cmd_approve(args) -> int:
    ledger = _ledger(args)
    ok = ledger.decide(args.id, approve=not args.no, note=args.note or "")
    if not ok:
        print("no open approval with that id")
        return 1
    print(("approved " if not args.no else "rejected ") + args.id)
    return 0

# ------------------------------------------------------------------------ packs
def cmd_packs(args) -> int:
    """Deliverable industry packs - list, validate or build."""
    from . import packs
    return packs.cli(args)


# ----------------------------------------------------------------------- backup
def cmd_backup(args) -> int:
    """Create, inspect, prove or copy the backup - the four things that matter."""
    from . import backup as backup_mod
    root = getattr(args, "root", ROOT) or ROOT
    conf = dict(_light_config(root, getattr(args, "config", None)).get("security") or {})

    if args.action == "status":
        state = backup_mod.status(root, conf)
        if not state["archive"]:
            print("no archive yet - run `ceo backup now`")
        else:
            print(f"archive   {os.path.relpath(state['archive'], root)}"
                  f"  ({state['size_mb']} MB, {state['age_hours']}h old)")
        if state["mirror_folder"]:
            if state["mirror_archive"]:
                print(f"off-site  {state['mirror_folder']}  "
                      f"({state['mirror_age_hours']}h old)")
            else:
                print(f"off-site  {state['mirror_folder']}  - EMPTY, run "
                      "`ceo backup to <folder>`")
        else:
            print("off-site  none configured (security.backup_mirror) - a disk "
                  "failure takes the original and the copy")
        return 0

    daemon = _daemon(args)  # only the actions that write need a ledger

    if args.action == "now":
        result = backup_mod.create(daemon.root, daemon.ledger, conf)
        print(f"archive   {os.path.relpath(result['archive'], daemon.root)}")
        print(f"contents  {result['artifacts']} artifact files, ledger "
              f"{result['counts'] or 'empty'}")
        print(f"size      {result['bytes'] / 1024:.0f} KB   rotated out: {result['kept']}")
        if result["mirrored"]:
            print(f"off-site  {result['mirrored']}")
        verdict = backup_mod.verify(result["archive"])
        print(f"restore   {'OK' if verdict['ok'] else 'FAILED: ' + verdict['reason']}")
        return 0 if verdict["ok"] else 1

    if args.action == "verify":
        archive = args.path or backup_mod.newest(backup_mod._backup_dir(root, conf))
        verdict = backup_mod.verify(archive)
        if not verdict["ok"]:
            print(f"FAILED  {verdict['reason']}")
            return 1
        print(f"restored {os.path.basename(archive)}: integrity ok, "
              f"{verdict['artifacts']} artifacts, ledger {verdict['counts']}")
        return 0

    # action == "to"
    if not args.path:
        print("say where: ceo backup to E:\\ceo-backups   (or a synced folder)")
        return 2
    directory = backup_mod._backup_dir(daemon.root, conf)
    archive = backup_mod.newest(directory)
    if not archive:
        result = backup_mod.create(daemon.root, daemon.ledger, conf)
        archive = result["archive"]
    target = backup_mod.mirror(archive, args.path)
    print(f"copied    {archive} -> {target}")
    # Remember it, so the daily job keeps the off-machine copy current and the
    # security scan can check it is fresh instead of warning about the gap.
    config_path = getattr(args, "config", None) or os.path.join(
        daemon.root, "ceo", "config.json")
    try:
        with open(config_path, encoding="utf-8") as handle:
            stored = json.load(handle)
        stored.setdefault("security", {})["backup_mirror"] = os.path.abspath(args.path)
        with open(config_path, "w", encoding="utf-8") as handle:
            json.dump(stored, handle, indent=2)
            handle.write("\n")
        print(f"saved     security.backup_mirror = {os.path.abspath(args.path)}")
    except (OSError, ValueError) as exc:
        print(f"note      could not save the mirror path ({exc}); add it to "
              "ceo/config.json by hand")
    print("check     `ceo backup verify` on the drive itself before you trust it")
    return 0


# ----------------------------------------------------------------------- doctor
def cmd_doctor(args) -> int:
    daemon = _daemon(args)
    router = daemon.router
    availability = router.availability()
    problems: List[str] = []
    notes: List[str] = []

    python_ok = sys.version_info >= (3, 8)
    print(f"python      {sys.version.split()[0]} {'ok' if python_ok else 'TOO OLD'}")
    if not python_ok:
        problems.append("python 3.8+ required")

    ram = detect_ram_gb()
    print(f"ram         {ram:.1f} GB -> tier {tier_for(ram)} (router uses {router.tier})")
    print(f"ledger      {daemon.db_path}")
    writable = os.access(os.path.dirname(daemon.db_path), os.W_OK)
    print(f"            {'writable' if writable else 'NOT WRITABLE'}")
    if not writable:
        problems.append("ceo/var is not writable")

    free_gb = shutil.disk_usage(daemon.root).free / 1024 ** 3
    print(f"disk free   {free_gb:.1f} GB")
    if free_gb < 5:
        problems.append("under 5 GB free - models need room")

    print(f"ollama      {availability['ollama_url']} -> "
          f"{'up' if availability['ollama_up'] else 'DOWN'}")
    if not availability["ollama_up"]:
        problems.append("ollama is not answering; start it with `ollama serve`")
    else:
        installed = set(availability["installed"])
        for model in availability["wanted"]:
            print(f"  model     {model:<24} {'ok' if model in installed else 'missing'}")
            if model not in installed:
                notes.append(f"ollama pull {model}")
    models_dir = os.environ.get("OLLAMA_MODELS") or os.path.expanduser("~/.ollama/models")
    blobs = os.path.join(models_dir, "blobs")
    if os.path.isdir(blobs):
        partials = [name for name in os.listdir(blobs) if "-partial" in name]
        if partials:
            size_mb = sum(os.path.getsize(os.path.join(blobs, name))
                          for name in partials) / 1024 / 1024
            print(f"download    {len(partials)} partial blob(s), {size_mb:.0f} MB so far")
            print("            a stopped pull resumes with the same `ollama pull` - "
                  "it does not start over")
            print("            is it stuck or slow?  ./ceo/scripts/pull-models.sh --status")
            notes.append("resume the interrupted pull: "
                         + "/".join(sorted({m for m in availability['wanted']})))
    print(f"cloud keys  {', '.join(availability['cloud_keys']) or 'none (fully offline)'}")
    print(f"cloud spend {availability['cloud_tokens_today']} / {availability['cloud_cap']}"
          " tokens today")

    beat = daemon.ledger.last_heartbeat()
    if beat:
        age = (datetime.now(utcnow().tzinfo) - parse(beat["ts"])).total_seconds()
        stale = int(daemon.config.get("heartbeat_stale_after", 180))
        print(f"heartbeat   {_age(age)} ago ({'alive' if age <= stale else 'STALE'})")
        if age > stale:
            problems.append("heartbeat is stale - the supervisor is not running")
    else:
        problems.append("no heartbeat yet; run `python -m ceo.cli run` under a supervisor")

    print(f"quiet hours {daemon.config.get('quiet_hours')}")
    specs_ok = True
    for agent in daemon.agents:
        for spec in agent.get("cadence", []):
            try:
                scheduler.parse_spec(spec)
            except scheduler.SpecError as exc:
                specs_ok = False
                problems.append(str(exc))
    print(f"schedule    {'all specs parse' if specs_ok else 'BROKEN SPEC'}")

    if notes:
        print("\nto pull the missing models:")
        for note in dict.fromkeys(notes):
            print(f"  {note}")
    if problems:
        print("\nproblems:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print("\nall good - this machine can run the CEO")
    return 0


def cmd_models(args) -> int:
    daemon = _daemon(args)
    ram = detect_ram_gb()
    configured = daemon.config.get("ram_tier")
    tier = args.tier or (configured if configured in ("low", "mid", "high")
                         else tier_for(ram))
    table = daemon.config["models"][tier]
    print(f"RAM {ram:.1f} GB -> tier {tier}. Nothing here costs money.\n")
    purposes = {"reason": "planning, drafting, judgement",
                "fast": "triage, routing, digests",
                "code": "software work",
                "vision": "reading screenshots and design proofs",
                "embed": "memory and search"}
    for model_class, model in table.items():
        print(f"  {model_class:<8} {model:<26} {purposes.get(model_class, '')}")
    print("\npull:")
    for model in dict.fromkeys(table.values()):
        print(f"  ollama pull {model}")
    print(f"\nor: ./ceo/scripts/pull-models.sh {tier}")
    return 0




# -------------------------------------------------------------------------- main
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ceo", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default=ROOT, help="repository root")
    parser.add_argument("--config", default=None,
                        help="alternative config file (default: ceo/config.json)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("run", help="run the always-alive daemon").set_defaults(func=cmd_run)
    sub.add_parser("tick", help="one pass, then exit").set_defaults(func=cmd_tick)

    add = sub.add_parser("add", help="queue a piece of work for one agent")
    add.add_argument("agent", help="agent id, e.g. admin_manager")
    add.add_argument("title", help="what needs doing, in one line")
    add.add_argument("--kind", default="plan",
                     choices=["plan", "publish", "send", "spend", "trade",
                              "deploy", "submit"],
                     help="use publish/send/spend/trade/deploy/submit to force approval")
    add.add_argument("--priority", type=int, default=5, help="1-10, higher first")
    add.add_argument("--payload", action="append", metavar="KEY=VALUE",
                     help="repeatable detail, e.g. --payload industry=Construction")
    add.set_defaults(func=cmd_add)

    status = sub.add_parser("status", help="what is happening")
    status.add_argument("--strict", action="store_true",
                        help="exit 1 when the daemon is not alive")
    status.set_defaults(func=cmd_status)

    brief = sub.add_parser("brief", help="today's brief")
    brief.add_argument("--force", action="store_true")
    brief.set_defaults(func=cmd_brief)

    org = sub.add_parser("org", help="the workforce tree")
    org.add_argument("--verbose", action="store_true", help="include JDs and handoffs")
    org.set_defaults(func=cmd_org)

    ask = sub.add_parser("ask", help="one agent, one answer")
    ask.add_argument("agent")
    ask.add_argument("message")
    ask.set_defaults(func=cmd_ask)

    tell = sub.add_parser("tell", help="same as ask - talk to one agent")
    tell.add_argument("agent")
    tell.add_argument("message")
    tell.set_defaults(func=cmd_ask)

    security = sub.add_parser("security", help="run the security scan now")
    security.add_argument("--json", action="store_true")
    security.add_argument("--write", action="store_true",
                          help="save the report into ceo/var/security/")
    security.add_argument("--online", action="store_true",
                          help="also probe the live site for exposed source")
    security.add_argument("--fail-on", choices=["critical", "high", "medium", "low"],
                          help="exit 1 at or above this severity (default: config)")
    security.set_defaults(func=cmd_security)

    sub.add_parser("approvals", help="what waits on a human").set_defaults(func=cmd_approvals)

    approve = sub.add_parser("approve", help="decide one approval")
    approve.add_argument("id")
    approve.add_argument("--yes", action="store_true", help="approve it (default)")
    approve.add_argument("--no", action="store_true", help="reject instead")
    approve.add_argument("--note", default="")
    approve.set_defaults(func=cmd_approve)

    packs_p = sub.add_parser("packs", help="deliverable document packs"
                             " (list | validate | build)")
    packs_p.add_argument("action", choices=["list", "validate", "build"])
    packs_p.add_argument("--industry", default="Construction")
    packs_p.add_argument("--all", action="store_true")
    packs_p.add_argument("--out", default=None, help="write the pack here")
    packs_p.add_argument("--force", action="store_true")
    packs_p.set_defaults(func=cmd_packs)

    backup = sub.add_parser("backup", help="create, inspect, verify or mirror a backup")
    backup.add_argument("action", choices=["now", "status", "verify", "to"])
    backup.add_argument("path", nargs="?", help="folder for 'to', archive for 'verify'")
    backup.set_defaults(func=cmd_backup)

    sub.add_parser("doctor", help="is this machine ready").set_defaults(func=cmd_doctor)

    models = sub.add_parser("models", help="which free models, for this RAM")
    models.add_argument("--tier", choices=["low", "mid", "high"])
    models.set_defaults(func=cmd_models)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
