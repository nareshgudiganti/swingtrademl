"""Was the scheduled nightly brain run cut off? (V2-M08-T07 G1, owner-approved 22 Dec 2026.) Read only.

A scheduled nightly run is stored in one commit, so a kill leaves no brain run row. The follow-up state in the
day's scan record (`.last_scan.json`, workers/jobs.py `run_followup`) is the only trace: it is set to
"running" before the job body and to "done" in a `finally`, so a state still at "running" means the process
died inside the job. Nothing here retries or writes: it only lets the 16:20 daily check, the ops digest
and Admin > Jobs call the gap by its name. Whether to re-run automatically is a separate owner decision.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from swing_trade_ml.services.job_overdue import NEVER_RAN, OVERDUE
from swing_trade_ml.workers import heartbeat

JOB = "brain_nightly"
# The scan is over (so the follow-up was due); a scan that is still running or not started owes nothing yet.
_SCAN_OVER = ("partial", "complete", "gave_up", "interrupted")


def reason(
    record: dict[str, Any] | None,
    expected: date,
    *,
    finished_day: date | None = None,
    allow_missing: bool = True,
    live_running: bool = False,
) -> str | None:
    """ "running" (state stuck at running), "missing" (scan over, follow-up never recorded), or None.

    `finished_day` is the IST date of the newest finished live nightly run: when it is at or after
    `expected`, the run finished and nothing is interrupted. `allow_missing` is off where the caller cannot
    know whether a finished run exists. `live_running` is on when the job is genuinely running right now."""
    if live_running or not record or record.get("target_session") != expected.isoformat():
        return None
    if finished_day is not None and finished_day >= expected:
        return None
    state = (record.get("followups") or {}).get(JOB)
    if state == "running":
        return "running"
    if state is None and allow_missing and record.get("status") in _SCAN_OVER:
        return "missing"
    return None


def text(why: str, expected: date) -> str:
    day = f"{expected:%a %d %b}"
    cause = (
        "it was cut off before it finished"
        if why == "running"
        else "it did not start, or was cut off before it finished"
    )
    return f"The nightly brain run for {day} was interrupted: {cause}, and it was not re-run."


def job_verdict(now: datetime) -> dict[str, Any] | None:
    """Admin > Jobs' own verdict for the brain nightly (`job_on_time`: it ignores a stale "running since",
    #1050), from the same records. None when the records cannot be read."""
    from swing_trade_ml.services.job_overdue import job_on_time
    from swing_trade_ml.workers import job_runs
    from swing_trade_ml.workers.scheduler import list_jobs

    try:
        trigger = next((j.get("trigger") for j in list_jobs() if j.get("id") == JOB), None)
        runs, available = job_runs.read_runs()
        return job_on_time(
            trigger, runs.get(JOB, {}), now=now, runs_available=available, worker_alive=heartbeat.is_alive()
        )
    except Exception:  # noqa: BLE001 - observability must not break the check it decorates
        return None


def finished_day(db: Any) -> date | None:
    """The day of the newest finished live nightly brain run, or None. Read only. It is the day the run was
    made for, so a run that ends after midnight does not hide that the next day's run was cut off. A finished
    run is never "interrupted", even if a later step of the job died. A run for chosen stocks is not
    the night."""
    from swing_trade_ml.core.config import settings
    from swing_trade_ml.services import brain_runs

    run = brain_runs.newest_full(db, settings.TRADING_MODE)
    return brain_runs.run_day(run) if run else None


def lock_held(kind: str = "nightly", book: str | None = None) -> bool | None:
    """Is the brain-run advisory lock for (kind, book) held right now? Read from `pg_locks`; the lock is never
    taken. Postgres frees it the moment the holding process dies, so held means a run is live and not held
    means none is, whatever a leftover Redis "running since" says. None when it cannot be read."""
    from sqlalchemy import text

    from swing_trade_ml.brain.queue import _lock_key
    from swing_trade_ml.core.config import settings
    from swing_trade_ml.db.session import engine

    key = _lock_key(kind, book if book is not None else settings.TRADING_MODE)
    # The key is an unsigned crc32 today. If it ever becomes a signed 64-bit key, the high half needs
    # (key >> 32) & 0xFFFFFFFF.
    try:
        with engine.connect() as conn:
            return bool(
                conn.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted"
                        " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
                        " AND classid = :hi AND objid = CAST(:lo AS oid) AND objsubid = 1)"
                    ),
                    {"hi": key >> 32, "lo": key & 0xFFFFFFFF},
                ).scalar()
            )
    except Exception:  # noqa: BLE001 - observability must not break the check it decorates
        return None


def current(
    expected: date,
    *,
    finished_day: date | None = None,
    allow_missing: bool = True,
    verdict: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> str | None:
    """`reason` on the live scan record.

    - "Live right now" is the brain-run lock (`lock_held`), not Redis: a worker killed mid-run and restarted
      the same day leaves a "running since" that Admin > Jobs' on-time rule reads as running for ever.
    - "missing" (the follow-up never recorded) is reported only when the job is late by that on-time rule
      (overdue or never ran), so nothing shows before its slot or while the scan is still going.
    - An unreadable scan record, lock or verdict means no label, never a guess."""
    try:
        record = heartbeat.read_last_scan()
    except Exception:  # noqa: BLE001
        return None
    live = lock_held()
    if live is None:
        return None
    late = False
    if allow_missing:
        verdict = verdict if verdict is not None else job_verdict(now or datetime.now(UTC))
        if verdict is None:
            return None
        late = verdict.get("on_time_state") in (OVERDUE, NEVER_RAN)
    return reason(
        record, expected, finished_day=finished_day, allow_missing=allow_missing and late, live_running=live
    )
