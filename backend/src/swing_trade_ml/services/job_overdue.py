"""Did each scheduled job start when it was expected to? (V2-M08-T03 slice 1.) Read only.

Admin > Jobs showed each job's last run, so a job that silently stopped firing looked the same as a
healthy one. This judges one job from what already exists: its schedule text (the worker's heartbeat job
list, as `str(trigger)`) and its last-run record (workers/job_runs.py, Redis). Nothing here starts, stops
or changes a job.

States: on_time, running, failed, overdue, never_ran, not_due, unknown. Never "on time" by default:
unreadable records, a dead worker or a schedule this cannot read are "unknown".

- Timed (cron) jobs: the latest scheduled start at or before now minus the grace must have a start at or
  after it. The grace is the existing RUN_HEALTH_GRACE_MINUTES. Every cron job in workers/scheduler.py is
  on India time (a test reads the real scheduler), and the trigger text carries no time zone, so IST is
  assumed.
- Interval jobs: a start within the last two intervals plus a short grace (one interval, 1 min at least,
  the full grace at most).
- One-off (date) jobs, e.g. scan_recovery queued at worker start: judged by their start once there is one;
  until then "not due" until their time plus the grace.
- A "running since" from before the expected start is a leftover (worker restarted mid-run), not a live run.
- The daily scan chain keeps its own, stricter verdict in services/run_health.py; this does not replace it.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from apscheduler.triggers.cron import CronTrigger

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.workers.job_runs import describe_schedule

ON_TIME, RUNNING, FAILED, OVERDUE, NEVER_RAN, NOT_DUE, UNKNOWN = (
    "on_time",
    "running",
    "failed",
    "overdue",
    "never_ran",
    "not_due",
    "unknown",
)

_INTERVAL = re.compile(r"interval\[(?:(\d+) days?, )?(\d+):(\d\d):(\d\d)(?:\.\d+)?\]")
_CRON = re.compile(r"cron\[(.*)\]")
_DATE = re.compile(r"date\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (IST|UTC)\]")
_ZONES = {"IST": IST, "UTC": UTC}
# Search windows for the latest scheduled start, short first so frequent jobs stay cheap.
_SPANS = (timedelta(hours=2), timedelta(days=2), timedelta(days=9), timedelta(days=40))
_MAX_STEPS = 20_000


def _interval(trigger: str) -> timedelta | None:
    m = _INTERVAL.fullmatch(trigger)
    if not m:
        return None
    every = timedelta(days=int(m[1] or 0), hours=int(m[2]), minutes=int(m[3]), seconds=int(m[4]))
    return every if every > timedelta(0) else None


def _cron(trigger: str) -> CronTrigger | None:
    m = _CRON.fullmatch(trigger)
    if not m:
        return None
    fields = dict(re.findall(r"(\w+)='([^']*)'", m[1]))
    if not fields:
        return None
    try:
        return CronTrigger(**fields, timezone=IST)
    except (TypeError, ValueError):
        return None


def _one_off(trigger: str) -> datetime | None:
    m = _DATE.fullmatch(trigger)
    if not m:
        return None
    return datetime.strptime(m[1], "%Y-%m-%d %H:%M:%S").replace(tzinfo=_ZONES[m[2]])


def _latest_fire(cron: CronTrigger, cutoff: datetime) -> datetime | None:
    for span in _SPANS:
        latest = None
        fire = cron.get_next_fire_time(None, cutoff - span)
        steps = 0
        while fire is not None and fire <= cutoff and steps < _MAX_STEPS:
            latest = fire
            fire = cron.get_next_fire_time(fire, fire + timedelta(seconds=1))
            steps += 1
        if fire is not None and fire <= cutoff:
            return None  # too dense to walk to the end: the slot is not known, so do not guess one
        if latest is not None:
            return latest
    return None


def last_expected_start(trigger: str, now: datetime, grace: timedelta = timedelta(0)) -> datetime | None:
    """The time the job's most recent start must be at or after, or None when the schedule cannot be read.
    For a one-off job this is its single start time, which can still be in the future (not due)."""
    if (every := _interval(trigger)) is not None:
        # A short grace for a short interval: one interval, at least a minute, never more than the full grace.
        return now - 2 * every - min(grace, max(every, timedelta(minutes=1)))
    if (once := _one_off(trigger)) is not None:
        return once
    cron = _cron(trigger)
    return None if cron is None else _latest_fire(cron, now - grace)


def _parse(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _when(dt: datetime) -> str:
    local = dt.astimezone(IST)
    return f"{local:%H:%M} on {local.day} {local:%b}"


def _dropped(run: dict[str, Any], started: datetime | None) -> str:
    """A sentence about a start the scheduler dropped after the last start (or any, if none), else empty."""
    missed = _parse(run.get("last_missed_at"))
    if missed is None or (started is not None and missed <= started):
        return ""
    local = missed.astimezone(IST)
    return (
        f" The scheduler dropped the {local:%H:%M} start on {local.day} {local:%b}"
        " (the worker was busy or down)."
    )


def _out(state: str, text: str, expected: datetime | None = None) -> dict[str, Any]:
    return {
        "on_time_state": state,
        "on_time_text": text,
        "expected_at": expected.isoformat() if expected else None,
    }


def job_on_time(
    trigger: str | None,
    run: dict[str, Any],
    *,
    now: datetime,
    runs_available: bool,
    worker_alive: bool,
    grace: timedelta | None = None,
) -> dict[str, Any]:
    """{on_time_state, on_time_text, expected_at} for one job. `run` is its job_runs record ({} when none)."""
    if grace is None:
        from swing_trade_ml.core.config import settings

        grace = timedelta(minutes=settings.RUN_HEALTH_GRACE_MINUTES)
    if not trigger:
        return _out(UNKNOWN, "Not in the current schedule.")
    if not runs_available:
        return _out(UNKNOWN, "Unknown: the run records could not be read.")
    if not worker_alive:
        return _out(UNKNOWN, "Unknown: the worker is not running, so no job can start.")
    expected = last_expected_start(trigger, now, grace)
    if expected is None:
        return _out(UNKNOWN, "Unknown: this schedule could not be read.")
    timed = _interval(trigger) is None
    shown = expected if timed else None
    once = _one_off(trigger)
    running = _parse(run.get("running_since"))
    if running is not None and running >= expected:
        return _out(RUNNING, f"Running since {_when(running)}.", shown)
    # A "running since" before the expected start is a leftover from a restarted worker: judge the start.
    raw_start = run.get("last_started_at")
    started = _parse(raw_start)
    if raw_start and started is None:
        return _out(UNKNOWN, "Unknown: the run record has no readable start time.", shown)
    if once is not None and (started is None or started < expected) and expected > now - grace:
        if now < expected:
            return _out(NOT_DUE, f"Runs once at {_when(expected)}; not due yet.", shown)
        return _out(
            NOT_DUE,
            f"Queued to run once at {_when(expected)}; no start yet, "
            f"allowed until {_when(expected + grace)}.",
            shown,
        )
    if started is None:
        due = f"it was expected at {_when(expected)}" if timed else describe_schedule(trigger).lower()
        return _out(NEVER_RAN, f"No run recorded yet; {due}.{_dropped(run, None)}", shown)
    if started < expected:
        if timed:
            text = f"Overdue: expected at {_when(expected)}, no start since {_when(started)}."
        else:
            text = f"Overdue: runs {describe_schedule(trigger).lower()}, no start since {_when(started)}."
        return _out(OVERDUE, text + _dropped(run, started), shown)
    if run.get("last_status") == "failed":
        return _out(FAILED, f"Started at {_when(started)} but failed.", shown)
    return _out(ON_TIME, f"Started on time at {_when(started)}.", shown)
