"""Cadence, without a cron daemon and without guessing.

A spec is one of:

    daily@06:15          every day at local 06:15
    weekly@mon 07:30     every Monday at local 07:30
    event:new_order      no clock - triggered by the daemon when something happens

Rules that matter on a machine that gets switched off:

* **Coalescing.** If the PC was off for three days, a daily job fires once, not
  three times. We compare against the *most recent* occurrence, so 72 hours of
  downtime costs one run, not a backlog.
* **Catch-up.** A job whose time passed while the machine slept still runs today,
  which is the whole point of an always-on CEO.
* **Idempotence.** The enqueue carries a dedupe key of agent+spec+occurrence, so
  a restart between "mark run" and "insert task" cannot double-book the day.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Iterable, List, Optional, Tuple

WEEKDAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


class SpecError(ValueError):
    pass


def parse_spec(spec: str) -> Tuple[str, Optional[int], Optional[int], Optional[int]]:
    """Return (kind, weekday, hour, minute). `event:` specs have no clock."""
    if spec.startswith("event:"):
        if len(spec) <= len("event:"):
            raise SpecError(f"event spec needs a name: {spec!r}")
        return "event", None, None, None

    for kind in ("daily", "weekly"):
        prefix = kind + "@"
        if not spec.startswith(prefix):
            continue
        rest = spec[len(prefix):].strip()
        weekday = None
        if kind == "weekly":
            parts = rest.split()
            if len(parts) != 2 or parts[0].lower()[:3] not in WEEKDAYS:
                raise SpecError(f"weekly spec must be 'weekly@mon 07:30': {spec!r}")
            weekday = WEEKDAYS[parts[0].lower()[:3]]
            rest = parts[1]
        try:
            hour_text, minute_text = rest.split(":")
            hour, minute = int(hour_text), int(minute_text)
        except ValueError as exc:
            raise SpecError(f"bad time in {spec!r}") from exc
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise SpecError(f"time out of range in {spec!r}")
        return kind, weekday, hour, minute

    raise SpecError(f"unknown schedule spec: {spec!r}")


def last_occurrence(spec: str, now: datetime) -> Optional[datetime]:
    """The most recent moment this spec *should* have fired, at or before `now`.

    `now` is timezone-aware; the returned moment carries the same tzinfo, so the
    wall clock the operator typed is the wall clock that fires.
    """
    kind, weekday, hour, minute = parse_spec(spec)
    if kind == "event":
        return None

    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if kind == "daily":
        if candidate > now:
            candidate -= timedelta(days=1)
        return candidate

    assert weekday is not None
    delta = (candidate.weekday() - weekday) % 7
    candidate -= timedelta(days=delta)
    if candidate > now:
        candidate -= timedelta(days=7)
    return candidate


def is_due(spec: str, last_run: Optional[datetime], now: datetime) -> bool:
    """Fire when the latest occurrence has not been served yet."""
    occurrence = last_occurrence(spec, now)
    if occurrence is None:
        return False
    if last_run is None:
        return True
    return last_run < occurrence


def occurrence_key(spec: str, now: datetime) -> str:
    """Stable id used for dedupe - one per occurrence, not one per tick."""
    occurrence = last_occurrence(spec, now)
    if occurrence is None:
        return f"{spec}:{now.strftime('%Y%m%d%H%M')}"
    return f"{spec}:{occurrence.strftime('%Y%m%d%H%M')}"


def due_jobs(agents: Iterable[dict], ledger, now: datetime) -> List[Tuple[str, str]]:
    """(agent_id, spec) for every clock job that is owed right now."""
    owed: List[Tuple[str, str]] = []
    for agent in agents:
        for spec in agent.get("cadence", []):
            if not spec or spec.startswith("event:"):
                continue
            parse_spec(spec)  # fail loudly on a typo in org data
            stored = ledger.last_run(agent["id"], spec)
            last_run = datetime.fromisoformat(stored) if stored else None
            if last_run is not None and last_run.tzinfo is None:
                last_run = last_run.replace(tzinfo=now.tzinfo)
            if is_due(spec, last_run, now):
                owed.append((agent["id"], spec))
    return owed
