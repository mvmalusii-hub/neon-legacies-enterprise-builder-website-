"""The ledger the whole workforce shares: one SQLite file, standard library only.

Everything here has to survive a power cut, so the design rule is that *state
lives in the ledger, never in a process*. A task is a row. A handoff is a row
with a parent. An approval is a row nobody can skip. If the machine dies
mid-thought, the lease expires and the task comes back on its own.

    tasks        one row per unit of work, with lease + attempts
    runs         one row per model call: backend, model, tokens, verdict
    handoffs     agent -> agent edges (the spiral), each traceable to a parent
    approvals    the human gate; nothing external moves without a decided row
    decisions    the decision log the Records Clerk maintains
    schedules    last_run per (agent, spec) so cadence survives restarts
    spend        tokens per day per model - the zero-budget brake
    heartbeats   proof of life; `ceo status` and `ceo doctor` read this
"""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional

TERMINAL = ("done", "failed", "cancelled")

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id          TEXT PRIMARY KEY,
    parent_id   TEXT,
    division    TEXT NOT NULL,
    agent       TEXT NOT NULL,
    kind        TEXT NOT NULL DEFAULT 'plan',
    title       TEXT NOT NULL,
    payload     TEXT NOT NULL DEFAULT '{}',
    status      TEXT NOT NULL DEFAULT 'queued',
    priority    INTEGER NOT NULL DEFAULT 5,
    attempts    INTEGER NOT NULL DEFAULT 0,
    due_at      TEXT,
    lease_until TEXT,
    created_at  TEXT NOT NULL,
    finished_at TEXT,
    artifact    TEXT,
    result      TEXT,
    error       TEXT
);
CREATE INDEX IF NOT EXISTS tasks_agent_status ON tasks (agent, status);
CREATE INDEX IF NOT EXISTS tasks_status_due ON tasks (status, due_at);

CREATE TABLE IF NOT EXISTS runs (
    id         TEXT PRIMARY KEY,
    task_id    TEXT,
    agent      TEXT NOT NULL,
    backend    TEXT NOT NULL,
    model      TEXT,
    ok         INTEGER NOT NULL DEFAULT 0,
    tokens     INTEGER NOT NULL DEFAULT 0,
    ms         INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL,
    error      TEXT
);

CREATE TABLE IF NOT EXISTS handoffs (
    id         TEXT PRIMARY KEY,
    task_id    TEXT NOT NULL,
    from_agent TEXT NOT NULL,
    to_agent   TEXT NOT NULL,
    artifact   TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approvals (
    id         TEXT PRIMARY KEY,
    task_id    TEXT,
    agent      TEXT NOT NULL,
    kind       TEXT NOT NULL,
    reason     TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL,
    decided_at TEXT,
    note       TEXT
);

CREATE TABLE IF NOT EXISTS decisions (
    id         TEXT PRIMARY KEY,
    ts         TEXT NOT NULL,
    seat       TEXT NOT NULL,
    decision   TEXT NOT NULL,
    sacrifice  TEXT,
    reversal   TEXT
);

CREATE TABLE IF NOT EXISTS schedules (
    agent    TEXT NOT NULL,
    spec     TEXT NOT NULL,
    last_run TEXT,
    PRIMARY KEY (agent, spec)
);

CREATE TABLE IF NOT EXISTS spend (
    day      TEXT NOT NULL,
    provider TEXT NOT NULL,
    model    TEXT NOT NULL,
    tokens   INTEGER NOT NULL DEFAULT 0,
    calls    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, provider, model)
);

CREATE TABLE IF NOT EXISTS heartbeats (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    ts   TEXT NOT NULL,
    pid  INTEGER NOT NULL,
    note TEXT
);

CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""
def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(moment: Optional[datetime] = None) -> str:
    return (moment or utcnow()).replace(microsecond=0).isoformat()


def parse(text: str) -> datetime:
    moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def new_id(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex[:12]}"


class Ledger:
    """Explicit wrapper - no ORM, no magic, one connection owned by one process."""

    def __init__(self, path: str):
        self.path = os.path.abspath(path)
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self._db = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.executescript(SCHEMA)
        self._db.commit()
        # The ledger holds client names, prices and personal notes. Nobody else
        # on the machine needs to read it, so do not leave it 0644 - and that
        # includes the WAL and shared-memory files SQLite creates beside it.
        self._restrict()

    def _restrict(self) -> None:
        for suffix in ("", "-wal", "-shm"):
            try:
                os.chmod(self.path + suffix, 0o600)
            except OSError:
                continue

    def backup_to(self, target: str) -> str:
        """A consistent copy while the daemon keeps running - SQLite's own API,
        not a file copy of a live database (which can capture a torn write)."""
        os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
        destination = sqlite3.connect(target)
        try:
            self._db.backup(destination)
        finally:
            destination.close()
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
        return target

    @contextmanager
    def tx(self):
        try:
            yield self._db
            self._db.commit()
        except Exception:
            self._db.rollback()
            raise

    def query(self, sql: str, params: Iterable[Any] = ()) -> List[sqlite3.Row]:
        return list(self._db.execute(sql, tuple(params)))

    def close(self) -> None:
        self._db.close()

    # ------------------------------------------------------------------- tasks
    def enqueue(self, agent: str, division: str, title: str, kind: str = "plan",
                payload: Optional[Dict[str, Any]] = None, priority: int = 5,
                parent_id: Optional[str] = None, due_at: Optional[str] = None,
                dedupe_key: Optional[str] = None) -> str:
        """Insert a task. A dedupe_key makes a recurring enqueue idempotent, so a
        restart mid-morning cannot create the same daily task twice."""
        if dedupe_key and self.kv_get(f"dedupe:{dedupe_key}"):
            return ""
        task_id = new_id("t_")
        with self.tx() as db:
            db.execute(
                "INSERT INTO tasks (id,parent_id,division,agent,kind,title,payload,"
                "status,priority,due_at,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (task_id, parent_id, division, agent, kind, title,
                 json.dumps(payload or {}), "queued", priority, due_at, iso()))
            if dedupe_key:
                db.execute("INSERT OR REPLACE INTO kv (key,value) VALUES (?,?)",
                           (f"dedupe:{dedupe_key}", task_id))
        return task_id

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        rows = self.query("SELECT * FROM tasks WHERE id=?", (task_id,))
        return dict(rows[0]) if rows else None

    def open_tasks_for(self, agent: str) -> int:
        row = self.query("SELECT COUNT(*) c FROM tasks WHERE agent=? AND status NOT IN "
                         "('done','failed','cancelled')", (agent,))[0]
        return int(row["c"])

    def claim_next(self, lease_seconds: int, agents: Optional[List[str]] = None,
                   now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
        """Take the highest-priority due task and lease it. The UPDATE repeats the
        status guard, so two workers racing can never both win the same row."""
        moment = now or utcnow()
        lease = iso(moment + timedelta(seconds=lease_seconds))
        clause, params = "", []
        if agents:
            clause = " AND agent IN (" + ",".join("?" * len(agents)) + ")"
            params = list(agents)
        with self.tx() as db:
            row = db.execute(
                "SELECT * FROM tasks WHERE status='queued' "
                "AND (due_at IS NULL OR due_at <= ?)" + clause +
                " ORDER BY priority DESC, created_at ASC LIMIT 1",
                [iso(moment)] + params).fetchone()
            if row is None:
                return None
            db.execute("UPDATE tasks SET status='leased', lease_until=?, attempts=attempts+1 "
                       "WHERE id=? AND status='queued'", (lease, row["id"]))
        task = dict(row)
        task.update(status="leased", lease_until=lease, attempts=task["attempts"] + 1)
        return task
    def complete(self, task_id: str, result: str, artifact: str = "") -> None:
        with self.tx() as db:
            db.execute("UPDATE tasks SET status='done', finished_at=?, result=?, "
                       "artifact=?, lease_until=NULL WHERE id=?",
                       (iso(), result, artifact, task_id))

    def fail(self, task_id: str, error: str, retry: bool = False) -> None:
        with self.tx() as db:
            db.execute("UPDATE tasks SET status=?, error=?, lease_until=NULL, "
                       "finished_at=? WHERE id=?",
                       ("queued" if retry else "failed", error,
                        None if retry else iso(), task_id))

    def set_status(self, task_id: str, status: str, error: str = "") -> None:
        with self.tx() as db:
            db.execute("UPDATE tasks SET status=?, error=?, lease_until=NULL WHERE id=?",
                       (status, error, task_id))

    def requeue_stale(self, now: Optional[datetime] = None, max_attempts: int = 3) -> int:
        """An expired lease means the machine died mid-thought: give the work back,
        or park it for a human once it has burned its attempts."""
        moment = now or utcnow()
        fixed = 0
        with self.tx() as db:
            rows = db.execute("SELECT id, attempts FROM tasks WHERE status='leased' "
                              "AND lease_until IS NOT NULL AND lease_until < ?",
                              (iso(moment),)).fetchall()
            for row in rows:
                if row["attempts"] >= max_attempts:
                    db.execute("UPDATE tasks SET status='failed', lease_until=NULL, "
                               "finished_at=?, error=? WHERE id=?",
                               (iso(moment), "lease expired after max attempts", row["id"]))
                else:
                    db.execute("UPDATE tasks SET status='queued', lease_until=NULL "
                               "WHERE id=?", (row["id"],))
                fixed += 1
        return fixed

    def counts(self) -> Dict[str, int]:
        rows = self.query("SELECT status, COUNT(*) c FROM tasks GROUP BY status")
        return {row["status"]: int(row["c"]) for row in rows}

    # -------------------------------------------------------------------- runs
    def record_run(self, task_id: Optional[str], agent: str, backend: str,
                   model: str, ok: bool, tokens: int, ms: int,
                   error: str = "") -> str:
        run_id = new_id("r_")
        with self.tx() as db:
            db.execute("INSERT INTO runs (id,task_id,agent,backend,model,ok,tokens,ms,"
                       "started_at,error) VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (run_id, task_id, agent, backend, model, 1 if ok else 0,
                        tokens, ms, iso(), error))
        return run_id

    # ---------------------------------------------------------------- handoffs
    def add_handoff(self, task_id: str, from_agent: str, to_agent: str,
                    artifact: str = "") -> str:
        handoff_id = new_id("h_")
        with self.tx() as db:
            db.execute("INSERT INTO handoffs (id,task_id,from_agent,to_agent,artifact,"
                       "created_at) VALUES (?,?,?,?,?,?)",
                       (handoff_id, task_id, from_agent, to_agent, artifact, iso()))
        return handoff_id

    def handoff_chain(self, task_id: str) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.query(
            "SELECT * FROM handoffs WHERE task_id=? ORDER BY created_at", (task_id,))]

    # --------------------------------------------------------------- approvals
    def request_approval(self, agent: str, kind: str, reason: str,
                         task_id: Optional[str] = None) -> str:
        approval_id = new_id("a_")
        with self.tx() as db:
            db.execute("INSERT INTO approvals (id,task_id,agent,kind,reason,status,"
                       "created_at) VALUES (?,?,?,?,?,'open',?)",
                       (approval_id, task_id, agent, kind, reason, iso()))
            if task_id:
                db.execute("UPDATE tasks SET status='awaiting_approval' WHERE id=?",
                           (task_id,))
        return approval_id

    def decide(self, approval_id: str, approve: bool, note: str = "") -> bool:
        rows = self.query("SELECT * FROM approvals WHERE id=?", (approval_id,))
        if not rows or rows[0]["status"] != "open":
            return False
        row = rows[0]
        with self.tx() as db:
            db.execute("UPDATE approvals SET status=?, decided_at=?, note=? WHERE id=?",
                       ("approved" if approve else "rejected", iso(), note, approval_id))
            if row["task_id"]:
                db.execute("UPDATE tasks SET status=? WHERE id=?",
                           ("queued" if approve else "cancelled", row["task_id"]))
        return True

    def open_approvals(self) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.query(
            "SELECT * FROM approvals WHERE status='open' ORDER BY created_at")]

    # --------------------------------------------------------------- decisions
    def log_decision(self, seat: str, decision: str, sacrifice: str = "",
                     reversal: str = "") -> str:
        decision_id = new_id("d_")
        with self.tx() as db:
            db.execute("INSERT INTO decisions (id,ts,seat,decision,sacrifice,reversal) "
                       "VALUES (?,?,?,?,?,?)",
                       (decision_id, iso(), seat, decision, sacrifice, reversal))
        return decision_id
    # --------------------------------------------------------------- schedules
    def last_run(self, agent: str, spec: str) -> Optional[str]:
        rows = self.query("SELECT last_run FROM schedules WHERE agent=? AND spec=?",
                          (agent, spec))
        return rows[0]["last_run"] if rows and rows[0]["last_run"] else None

    def mark_run(self, agent: str, spec: str, when: Optional[datetime] = None) -> None:
        with self.tx() as db:
            db.execute("INSERT INTO schedules (agent,spec,last_run) VALUES (?,?,?) "
                       "ON CONFLICT(agent,spec) DO UPDATE SET last_run=excluded.last_run",
                       (agent, spec, iso(when)))

    # ------------------------------------------------------------------- spend
    def add_spend(self, provider: str, model: str, tokens: int,
                  day: Optional[str] = None) -> None:
        day = day or utcnow().date().isoformat()
        with self.tx() as db:
            db.execute("INSERT INTO spend (day,provider,model,tokens,calls) "
                       "VALUES (?,?,?,?,1) ON CONFLICT(day,provider,model) DO UPDATE "
                       "SET tokens=tokens+excluded.tokens, calls=calls+1",
                       (day, provider, model, tokens))

    def tokens_today(self, provider: Optional[str] = None) -> int:
        day = utcnow().date().isoformat()
        if provider:
            rows = self.query("SELECT COALESCE(SUM(tokens),0) t FROM spend "
                              "WHERE day=? AND provider=?", (day, provider))
        else:
            rows = self.query("SELECT COALESCE(SUM(tokens),0) t FROM spend WHERE day=?",
                              (day,))
        return int(rows[0]["t"])

    # --------------------------------------------------------------- heartbeat
    def heartbeat(self, pid: int, note: str = "") -> None:
        with self.tx() as db:
            db.execute("INSERT INTO heartbeats (ts,pid,note) VALUES (?,?,?)",
                       (iso(), pid, note))

    def last_heartbeat(self) -> Optional[Dict[str, Any]]:
        rows = self.query("SELECT * FROM heartbeats ORDER BY id DESC LIMIT 1")
        return dict(rows[0]) if rows else None

    # ---------------------------------------------------------------------- kv
    def kv_get(self, key: str) -> Optional[str]:
        rows = self.query("SELECT value FROM kv WHERE key=?", (key,))
        return rows[0]["value"] if rows else None

    def kv_set(self, key: str, value: str) -> None:
        with self.tx() as db:
            db.execute("INSERT OR REPLACE INTO kv (key,value) VALUES (?,?)", (key, value))

    # ------------------------------------------------------------------ digest
    def digest(self, since_hours: int = 24, limit: int = 25) -> str:
        """The compact history an agent gets in its prompt - and all it gets."""
        cutoff = iso(utcnow() - timedelta(hours=since_hours))
        rows = self.query(
            "SELECT agent,status,title,artifact,error FROM tasks "
            "WHERE created_at >= ? ORDER BY created_at DESC LIMIT ?", (cutoff, limit))
        if not rows:
            return "no tasks in the last %dh" % since_hours
        return "\n".join(
            f"- [{r['status']}] {r['agent']}: {r['title']}"
            + (f" -> {r['artifact']}" if r["artifact"] else "")
            + (f" (error: {r['error']})" if r["error"] else "")
            for r in rows)

    def recent_results(self, agent: str, limit: int = 3) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.query(
            "SELECT * FROM tasks WHERE agent=? AND status='done' "
            "ORDER BY finished_at DESC LIMIT ?", (agent, limit))]
