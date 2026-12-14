"""Admin > Jobs, "Today's scan": a read-only summary of the daily scan, built from existing records.

Two sources, nothing new is written:
- the scan record (`workers/heartbeat.read_last_scan`). The latest attempt overwrites it, so its `trigger`
  says who produced the current outcome (scheduled / retry / recovery / manual) and `attempts` how many tries
  the session has had;
- the `signal_scan` last-run record (`workers/job_runs`). Only the scheduled 15:45 job writes it: did that job
  fire today, when, and did it fail.

Only listed fields are passed on. `errors` is a count; no error text. No `blocked` sentences either (they
quote account figures). The one free-form field is the readiness reason, a fixed sentence from scan_readiness.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
MAX_SKIPPED = 50
_TRIGGERS = ("scheduled", "retry", "recovery", "manual")
_STATUSES = ("not_started", "waiting", "running", "partial", "complete", "gave_up", "interrupted")


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _ist_date(iso: Any) -> date | None:
    try:
        d = datetime.fromisoformat(str(iso))
    except (TypeError, ValueError):
        return None
    return d.astimezone(IST).date() if d.tzinfo else d.date()


def scheduled_run(runs: dict[str, dict[str, Any]], today: date) -> dict[str, Any]:
    """The 15:45 job's own last run. `ran_today` is false when its last run was on an earlier day."""
    run = runs.get("signal_scan") or {}
    started = _text(run.get("last_started_at"))
    status = run.get("last_status")
    return {
        "ran_today": bool(started) and _ist_date(started) == today,
        "started_at": started,
        "status": status if status in ("ok", "failed") else None,
        "error_kind": _text(run.get("last_error_kind")),
    }


def build(
    record: dict[str, Any] | None,
    runs: dict[str, dict[str, Any]],
    runs_available: bool,
    now: datetime,
    current_session: str,
) -> dict[str, Any]:
    today = now.astimezone(IST).date()
    out: dict[str, Any] = {
        "available": False,
        "today": today.isoformat(),
        "current_session": current_session,
        "is_current": False,
        "runs_available": runs_available,
        "scheduled": scheduled_run(runs, today),
        "target_session": None,
        "status": None,
        "produced_by": None,
        "attempts": None,
        "last_run_at": None,
        "prices_ready": None,
        "waiting_reason": None,
        "required_count": None,
        "arrived_count": None,
        "instruments_evaluated": None,
        "skipped_stale_count": None,
        "skipped_stale": [],
        "errors": None,
        "signals_generated": None,
    }
    if not isinstance(record, dict):
        return out
    trigger = record.get("trigger")
    status = record.get("status")
    skipped = record.get("skipped_stale")
    out.update(
        available=True,
        target_session=_text(record.get("target_session")),
        status=status if status in _STATUSES else "unknown",
        produced_by=trigger if trigger in _TRIGGERS else None,
        attempts=_int(record.get("attempts")),
        last_run_at=_text(record.get("ts")),
        prices_ready=record.get("prices_ready") if isinstance(record.get("prices_ready"), bool) else None,
        waiting_reason=_text(record.get("waiting_reason") or record.get("reason")),
        required_count=_int(record.get("required_count")),
        arrived_count=_int(record.get("arrived_count")),
        instruments_evaluated=_int(record.get("instruments_evaluated")),
        skipped_stale_count=_int(record.get("skipped_stale_count")),
        skipped_stale=[str(s) for s in skipped[:MAX_SKIPPED]] if isinstance(skipped, list) else [],
        errors=_int(record.get("errors")),
        signals_generated=_int(record.get("signals_generated")),
        is_current=record.get("target_session") == current_session,
    )
    return out
