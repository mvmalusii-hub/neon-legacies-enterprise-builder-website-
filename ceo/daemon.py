"""The part that is always alive.

One process, one lock file, one SQLite ledger, a bounded thread pool and a fixed
tick. It is deliberately boring: a supervisor that restarts it (systemd,
launchd, Task Scheduler) plus a lease on every task means a kill -9, a flat
battery or a Windows update costs a lease timeout, not the day's work.

Per tick it does exactly five things:

    heartbeat -> requeue expired leases -> enqueue what the clock owes
              -> run what is queued (bounded) -> write the daily brief once

Nothing in here is allowed to invent work: if no model answers, the task is
parked with a reason and the machine says so out loud.
"""
from __future__ import annotations

import json
import os
import signal
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Dict, List, Optional

from . import prompts, scheduler
from .router import Router
from .state import Ledger, iso

try:  # POSIX
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None
    import msvcrt


class AlreadyRunning(RuntimeError):
    pass


def _restrict(path: str) -> None:
    """Everything this machine writes about clients is owner-only."""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


class Daemon:
    def __init__(self, root: str = ".", config_path: Optional[str] = None,
                 router: Optional[Router] = None, ledger: Optional[Ledger] = None):
        self.root = os.path.abspath(root)
        self.config_path = config_path or os.path.join(self.root, "ceo", "config.json")
        with open(self.config_path, encoding="utf-8") as handle:
            self.config = json.load(handle)
        self.org, self.agents = prompts.load_org(self.root)
        self.by_id = {agent["id"]: agent for agent in self.agents}
        self.agent_ids = [agent["id"] for agent in self.agents]
        self.db_path = os.path.join(self.root, self.config.get("db", "ceo/var/ceo.db"))
        self.outbox = os.path.join(self.root, self.config.get("outbox", "ceo/var/outbox"))
        self.briefs = os.path.join(self.root, self.config.get("briefs", "ceo/var/briefs"))
        os.makedirs(self.outbox, exist_ok=True)
        os.makedirs(self.briefs, exist_ok=True)
        for private in (self.outbox, self.briefs, os.path.dirname(self.db_path)):
            try:
                os.chmod(private, 0o700)
            except OSError:
                pass
        self.ledger = ledger or Ledger(self.db_path)
        self.router = router or Router(self.config, self.ledger)
        self.lock_path = os.path.join(os.path.dirname(self.db_path), "ceo.lock")
        self._lock_handle = None
        self._stop = threading.Event()
        self._pool = ThreadPoolExecutor(
            max_workers=int(self.config.get("max_workers", 2)),
            thread_name_prefix="agent")

    # ------------------------------------------------------------------- basics
    @property
    def tick_seconds(self) -> int:
        return int(self.config.get("tick_seconds", 30))

    def log(self, event: str, **fields: Any) -> None:
        if os.getenv("CEO_QUIET") == "1":
            return
        payload = {"ts": iso(), "event": event, "pid": os.getpid()}
        payload.update(fields)
        # logs go to stderr so `ceo brief` and `ceo status` keep a clean stdout
        print(json.dumps(payload, ensure_ascii=False), file=sys.stderr, flush=True)

    # --------------------------------------------------------------------- lock
    def acquire(self) -> None:
        """One CEO per machine. A stale lock from a dead pid is taken over."""
        handle = open(self.lock_path, "a+")
        try:
            if fcntl:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:  # pragma: no cover - Windows
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            handle.close()
            raise AlreadyRunning(f"another CEO holds {self.lock_path}") from exc
        handle.seek(0)
        handle.truncate()
        handle.write(str(os.getpid()))
        handle.flush()
        self._lock_handle = handle
        self.ledger.kv_set("lock_pid", str(os.getpid()))

    def release(self) -> None:
        if self._lock_handle:
            try:
                if fcntl:
                    fcntl.flock(self._lock_handle.fileno(), fcntl.LOCK_UN)
                else:  # pragma: no cover
                    self._lock_handle.seek(0)
                    msvcrt.locking(self._lock_handle.fileno(), msvcrt.LK_UNLCK, 1)
            finally:
                self._lock_handle.close()
                self._lock_handle = None

    # ------------------------------------------------------------------ schedule
    def enqueue_due(self, now: Optional[datetime] = None) -> List[str]:
        """One task per owed occurrence, tagged so a restart cannot double-book.

        A first boot after a week off owes every agent a run at once, so the
        burst is capped: the rest stay owed and arrive on the following ticks,
        in priority order, instead of burying the queue.
        """
        moment = now or datetime.now().astimezone()
        limit = int(self.config.get("max_new_tasks_per_tick", 6))
        created: List[str] = []
        for agent_id, spec in scheduler.due_jobs(self.agents, self.ledger, moment):
            if len(created) >= limit:
                break
            agent = self.by_id[agent_id]
            key = f"{agent_id}:{scheduler.occurrence_key(spec, moment)}"
            task_id = self.ledger.enqueue(
                agent=agent_id, division=agent["division"],
                title=self._title_for(agent, spec), kind="plan",
                payload={"spec": spec, "occurrence": scheduler.occurrence_key(spec, moment)},
                priority=7 if agent_id == "chief_of_staff" else 6,
                dedupe_key=key)
            self.ledger.mark_run(agent_id, spec, moment)
            if task_id:
                created.append(task_id)
        return created

    def _title_for(self, agent: Dict[str, Any], spec: str) -> str:
        cadence = "daily" if spec.startswith("daily") else "weekly"
        return f"{cadence.capitalize()} {agent['title']}: {agent['mission'].split('.')[0][:90]}"
    # ------------------------------------------------------------------ quiet hours
    def in_quiet_hours(self, now: Optional[datetime] = None) -> bool:
        window = self.config.get("quiet_hours") or {}
        start, end = window.get("start"), window.get("end")
        if not start or not end:
            return False
        moment = (now or datetime.now().astimezone()).strftime("%H:%M")
        if start > end:  # window crosses midnight, e.g. 23:00 -> 05:30
            return moment >= start or moment < end
        return start <= moment < end

    # ------------------------------------------------------------------ dispatch
    def dispatch(self, now: Optional[datetime] = None) -> List[Any]:
        """Fill the pool with leased tasks, never more than it can chew."""
        futures: List[Any] = []
        max_workers = int(self.config.get("max_workers", 2))
        quiet = self.in_quiet_hours(now)
        min_priority = int((self.config.get("quiet_hours") or {}).get("min_priority", 8))
        for _ in range(max_workers - self._in_flight()):
            task = self.ledger.claim_next(int(self.config.get("lease_seconds", 900)))
            if not task:
                break
            if quiet and int(task.get("priority", 5)) < min_priority:
                # Put it back untouched; the clock will come round again.
                self.ledger.set_status(task["id"], "queued", "deferred: quiet hours")
                break
            futures.append(self._pool.submit(self.execute, task))
        return futures

    def _in_flight(self) -> int:
        return sum(1 for thread in threading.enumerate()
                   if thread.name.startswith("agent"))

    def execute(self, task: Dict[str, Any]) -> Dict[str, Any]:
        """One task, one model call, one artifact, zero shared connections."""
        agent = self.by_id.get(task["agent"])
        if not agent:
            self.ledger.fail(task["id"], f"unknown agent {task['agent']}")
            return {"task": task["id"], "ok": False, "error": "unknown agent"}

        ledger = Ledger(self.db_path)  # a connection per worker thread
        try:
            kind = task.get("kind", "plan")
            if kind in (self.config.get("approval_kinds") or []):
                approval_id = ledger.request_approval(
                    agent=agent["id"], kind=kind, task_id=task["id"],
                    reason=task["title"][:400])
                self.log("approval_requested", task=task["id"], approval=approval_id,
                         agent=agent["id"], kind=kind)
                return {"task": task["id"], "ok": True, "gated": True}

            messages = [
                {"role": "system",
                 "content": prompts.system_prompt(agent, self.org, self.agent_ids)},
                {"role": "user", "content": prompts.task_prompt(
                    task, ledger.digest(int(self.config.get("history_lines", 25))),
                    ledger.open_approvals(), ledger.recent_results(agent["id"], 2))},
            ]
            if agent["division"] == "security":
                context = self._security_context()
                if context:
                    messages[-1]["content"] += (
                        "\n\nLATEST DETERMINISTIC SCAN "
                        "(authoritative - do not contradict it)\n" + context)
            answer = self.router.answer(agent["id"], agent.get("model_class", "reason"),
                                        messages,
                                        max_tokens=int(agent.get("max_tokens", 900)),
                                        task_id=task["id"])
            if not answer.text:
                ledger.fail(task["id"], "no backend answered", retry=True)
                self.log("task_failed", task=task["id"], agent=agent["id"],
                         attempts=[a._asdict() for a in answer.attempts][:4])
                return {"task": task["id"], "ok": False, "error": "no backend answered"}

            artifact = self._write_artifact(task, agent, answer)
            handoffs = self._materialise_handoffs(ledger, task, agent, answer.text)
            self._note_approval_needs(ledger, task, agent, answer.text)
            ledger.complete(task["id"], answer.text[:4000], artifact)
            self.log("task_done", task=task["id"], agent=agent["id"],
                     backend=answer.backend, tokens=answer.tokens,
                     handoffs=len(handoffs), artifact=artifact)
            return {"task": task["id"], "ok": True, "artifact": artifact,
                    "handoffs": handoffs, "backend": answer.backend}
        except Exception as exc:  # never let a worker take the supervisor down
            ledger.fail(task["id"], f"{type(exc).__name__}: {exc}")
            self.log("task_error", task=task["id"], agent=task["agent"],
                     error=f"{type(exc).__name__}: {exc}")
            return {"task": task["id"], "ok": False, "error": str(exc)}
        finally:
            ledger.close()

    # ------------------------------------------------------------------ artifacts
    def _write_artifact(self, task: Dict[str, Any], agent: Dict[str, Any],
                        answer) -> str:
        day = datetime.now().strftime("%Y-%m-%d")
        directory = os.path.join(self.outbox, day)
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, f"{agent['id']}-{task['id']}.md")
        header = [
            "---",
            f"task: {task['id']}",
            f"agent: {agent['id']} ({agent['title']})",
            f"division: {agent['division']}",
            f"model: {answer.backend}",
            f"tokens: {answer.tokens}",
            f"title: {task['title']}",
            f"created: {iso()}",
            "---",
            "",
        ]
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(header) + answer.text + "\n")
        return os.path.relpath(path, self.root)

    # ------------------------------------------------------------------ security
    def security_config(self) -> Dict[str, Any]:
        return self.config.get("security") or {}

    def backup_if_due(self, now: Optional[datetime] = None) -> str:
        """One archive a day: ledger + artifacts + manifest + restore notes.

        Weekly, it also restores the newest archive into a temp folder and runs
        SQLite's integrity check. A backup nobody has restored is a hypothesis.
        """
        from . import backup as backup_mod
        conf = self.security_config()
        day = (now or datetime.now()).strftime("%Y-%m-%d")
        if self.ledger.kv_get(f"backup:{day}"):
            return ""

        result = backup_mod.create(self.root, self.ledger, conf, when=now)
        self.ledger.kv_set(f"backup:{day}", result["archive"])
        self.log("backup_done", archive=os.path.relpath(result["archive"], self.root),
                 bytes=result["bytes"], artifacts=result["artifacts"],
                 mirrored=bool(result["mirrored"]))

        week = (now or datetime.now()).strftime("%G-W%V")
        if conf.get("verify_weekly", True) and not self.ledger.kv_get(f"backup-verify:{week}"):
            verdict = backup_mod.verify(result["archive"])
            self.ledger.kv_set(f"backup-verify:{week}", json.dumps(verdict))
            self.log("backup_verify", ok=verdict["ok"], reason=verdict.get("reason", ""))
            if not verdict["ok"]:
                self.ledger.enqueue(
                    agent="hardening_engineer", division="security",
                    title="Backup failed its restore test: " + str(verdict.get("reason"))[:120],
                    kind="plan", priority=9,
                    payload={"archive": result["archive"], "verdict": verdict},
                    dedupe_key=f"backup-verify:{week}")
                self.ledger.request_approval(
                    agent="ciso", kind="action",
                    reason="Backup restore test FAILED - the last line of defence is "
                           "not proven. " + str(verdict.get("reason"))[:200])
        return result["archive"]

    def security_if_due(self, now: Optional[datetime] = None) -> Dict[str, Any]:
        """Run the deterministic scan once a day and turn findings into work.

        The scan is not an LLM call: it is cheap, repeatable and testable. The
        agents then interpret it. Critical findings also open an approval, so a
        breach cannot be silently absorbed into the normal queue.
        """
        conf = self.security_config()
        if not conf.get("scan_daily", True):
            return {"skipped": "disabled"}
        day = (now or datetime.now()).strftime("%Y-%m-%d")
        if self.ledger.kv_get(f"security:{day}"):
            return {"skipped": "already scanned today"}

        from . import security as sec
        result = sec.scan(self.root, conf, online=bool(conf.get("online_probe")))
        directory = os.path.join(self.root, "ceo", "var", "security")
        os.makedirs(directory, exist_ok=True)
        json_path = os.path.join(directory, f"{day}.json")
        md_path = os.path.join(directory, f"{day}.md")
        with open(json_path, "w", encoding="utf-8") as handle:
            json.dump(result, handle, indent=2, ensure_ascii=False)
        with open(md_path, "w", encoding="utf-8") as handle:
            handle.write(sec.report_markdown(result))
        _restrict(json_path)
        _restrict(md_path)
        self.ledger.kv_set(f"security:{day}", json_path)
        self.log("security_scan", worst=result["worst"], totals=result["totals"],
                 report=os.path.relpath(md_path, self.root))

        urgent = [f for f in result["findings"] if f["severity"] in ("critical", "high")]
        if urgent:
            top = urgent[0]
            self.ledger.enqueue(
                agent="hardening_engineer", division="security",
                title=f"Fix {top['severity']} finding: {top['title']}",
                kind="plan", priority=9 if top["severity"] == "critical" else 7,
                payload={"finding": top, "report": os.path.relpath(md_path, self.root)},
                dedupe_key=f"secfix:{day}:{top['title'][:60]}")
            if result["worst"] == "critical":
                self.ledger.request_approval(
                    agent="ciso", kind="action",
                    reason="CRITICAL security finding: " + top["title"] +
                           ". Approve contain/rotate/notify actions: " + top["fix"][:200])
        return {"worst": result["worst"], "totals": result["totals"],
                "report": os.path.relpath(md_path, self.root),
                "remediation_tasks": 1 if urgent else 0}

    def _security_context(self) -> str:
        """The latest scan, for the security agents' prompt only."""
        directory = os.path.join(self.root, "ceo", "var", "security")
        if not os.path.isdir(directory):
            return ""
        reports = sorted(name for name in os.listdir(directory) if name.endswith(".md"))
        if not reports:
            return ""
        with open(os.path.join(directory, reports[-1]), encoding="utf-8",
                  errors="replace") as handle:
            return handle.read()[:1800]

    # ------------------------------------------------------------------- handoffs
    def _materialise_handoffs(self, ledger: Ledger, task: Dict[str, Any],
                              agent: Dict[str, Any], text: str) -> List[str]:
        """Turn `HANDOFF:` lines into real queued work, with a depth brake so two
        agents cannot politely hand the same job back and forth all night."""
        payload = task.get("payload") or "{}"
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except json.JSONDecodeError:
                payload = {}
        depth = int(payload.get("depth", 0))
        max_depth = int(self.config.get("max_handoff_depth", 3))
        created: List[str] = []
        for target, artifact in prompts.parse_handoffs(text, self.agent_ids):
            ledger.add_handoff(task["id"], agent["id"], target, artifact)
            if depth >= max_depth:
                self.log("handoff_dropped", task=task["id"], to=target,
                         reason="max depth")
                continue
            if ledger.open_tasks_for(target) >= int(self.config.get(
                    "max_open_tasks_per_agent", 3)):
                self.log("handoff_deferred", task=task["id"], to=target,
                         reason="queue full")
                continue
            child = ledger.enqueue(
                agent=target, division=self.by_id[target]["division"],
                title=f"From {agent['id']}: {artifact[:120]}",
                kind="plan", priority=max(1, int(task.get("priority", 5)) - 1),
                payload={"depth": depth + 1, "from": agent["id"], "artifact": artifact},
                parent_id=task["id"],
                dedupe_key=f"handoff:{task['id']}:{target}")
            if child:
                created.append(child)
        return created

    def _note_approval_needs(self, ledger: Ledger, task: Dict[str, Any],
                             agent: Dict[str, Any], text: str) -> None:
        """Read the agent's own 'Needs approval' section and queue it for the
        operator. The task still counts as done - the *action* is what is gated."""
        marker = "## Needs approval"
        if marker not in text:
            return
        section = text.split(marker, 1)[1]
        section = section.split("##", 1)[0].strip()
        if not section or section.lower().startswith("none"):
            return
        ledger.request_approval(agent=agent["id"], kind="action",
                                reason=section[:600], task_id=None)

    # ------------------------------------------------------------------ the brief
    def write_brief(self, now: Optional[datetime] = None, force: bool = False) -> str:
        """A brief assembled from the ledger, not from a model - so it always
        exists, is always true, and costs nothing."""
        moment = now or datetime.now()
        day = moment.strftime("%Y-%m-%d")
        path = os.path.join(self.briefs, f"{day}.md")
        if os.path.exists(path) and not force:
            return os.path.relpath(path, self.root)

        counts = self.ledger.counts()
        done = self.ledger.query(
            "SELECT agent,title,artifact FROM tasks WHERE status='done' AND "
            "finished_at LIKE ? ORDER BY finished_at", (day + "%",))
        failed = self.ledger.query(
            "SELECT agent,title,error FROM tasks WHERE status='failed' AND "
            "finished_at LIKE ?", (day + "%",))
        approvals = self.ledger.open_approvals()
        spend = self.ledger.query("SELECT provider,model,tokens FROM spend WHERE day=?",
                                  (day,))
        lines = [f"# CEO brief - {day}", "",
                 f"Queue: {counts or 'empty'}", ""]
        lines.append("## Done today")
        lines += [f"- **{r['agent']}** - {r['title']}\n  artifact: `{r['artifact']}`"
                  for r in done] or ["- nothing finished yet"]
        lines += ["", "## Needs you"]
        lines += [f"- [{a['kind']}] {a['agent']}: {a['reason'][:200]} (`{a['id']}`)"
                  for a in approvals] or ["- nothing waiting"]
        lines += ["", "## Failed - read these"]
        lines += [f"- **{r['agent']}** - {r['title']}: {r['error']}" for r in failed] \
            or ["- nothing failed"]
        lines += ["", "## Security"]
        security_dir = os.path.join(self.root, "ceo", "var", "security")
        if os.path.isdir(security_dir):
            reports = sorted(n for n in os.listdir(security_dir) if n.endswith(".json"))
            if reports:
                try:
                    with open(os.path.join(security_dir, reports[-1]),
                              encoding="utf-8") as handle:
                        report = json.load(handle)
                    totals = report.get("totals", {})
                    lines.append(f"- worst: {report.get('worst')} (" +
                                 ", ".join(f"{k} {v}" for k, v in totals.items() if v) +
                                 f") - `ceo/var/security/{reports[-1]}`")
                    for finding in report.get("findings", [])[:3]:
                        lines.append(f"- [{finding['severity']}] {finding['title']}")
                except (OSError, ValueError):
                    lines.append("- report unreadable - run `ceo security`")
            else:
                lines.append("- no scan yet - run `ceo security`")
        else:
            lines.append("- no scan yet - run `ceo security`")
        lines += ["", "## Spend", "- local (Ollama): R0.00"]
        lines += [f"- {r['provider']}/{r['model']}: {r['tokens']} tokens"
                  for r in spend] or ["- no cloud tokens today"]
        content = "\n".join(lines) + "\n"
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content)
        return os.path.relpath(path, self.root)
    # --------------------------------------------------------------------- loop
    def tick(self, now: Optional[datetime] = None) -> Dict[str, Any]:
        """One pass. Safe to call from cron, from tests, or from the loop."""
        moment = now or datetime.now().astimezone()
        self.router.reset_health()
        self.ledger.heartbeat(os.getpid(), "tick")
        recovered = self.ledger.requeue_stale()
        try:
            self.backup_if_due(moment)
        except Exception as exc:
            self.log("backup_failed", error=f"{type(exc).__name__}: {exc}")
        try:
            security_stats = self.security_if_due(moment)
        except Exception as exc:
            security_stats = {"error": f"{type(exc).__name__}: {exc}"}
            self.log("security_failed", error=security_stats["error"])
        created = self.enqueue_due(moment)
        futures = self.dispatch(moment)
        for future in futures:
            try:
                future.result(timeout=int(self.config.get("lease_seconds", 900)))
            except Exception as exc:  # execute() already logged its own failure
                self.log("worker_error", error=f"{type(exc).__name__}: {exc}")
        brief = self.write_brief(moment)
        return {"recovered": recovered, "created": len(created),
                "ran": len(futures), "brief": brief,
                "security": security_stats, "counts": self.ledger.counts()}

    def run_forever(self) -> int:
        self.acquire()
        self.log("ceo_started", root=self.root, tick=self.tick_seconds,
                 tier=self.router.tier, pid=os.getpid())

        def stop(signum, _frame):
            self.log("ceo_stopping", signal=signum)
            self._stop.set()

        for name in ("SIGTERM", "SIGINT"):
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), stop)
        if hasattr(signal, "SIGHUP"):
            signal.signal(signal.SIGHUP, stop)

        try:
            while not self._stop.is_set():
                started = time.time()
                try:
                    stats = self.tick()
                    self.log("tick", **{k: v for k, v in stats.items() if k != "brief"})
                except Exception as exc:
                    # The supervisor must outlive any single bad tick.
                    self.log("tick_error", error=f"{type(exc).__name__}: {exc}")
                elapsed = time.time() - started
                self._stop.wait(max(1.0, self.tick_seconds - elapsed))
        finally:
            self._pool.shutdown(wait=True)
            self.write_brief(force=True)
            self.log("ceo_stopped")
            self.release()
            self.ledger.close()
        return 0

    def shutdown(self) -> None:
        self._stop.set()
