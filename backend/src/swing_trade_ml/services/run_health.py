"""One daily row for the research and paper lanes: did each run, how did it end, how old is it (#266, Phase B R4).

Read only. It reads each lane's last-run record (workers/job_runs.py, Redis) and the newest row the lane itself
wrote (the h05 lane, the shadow lane, the paper forward job). It changes no job and writes nothing.

A lane that is switched off says "off". A lane that is on but has no record says "unknown", never ok. If Redis
cannot be read the run records are "unknown"; the lane's own newest row is still shown, so the row can say what
the tables know. A failed last run is a warning; a last run older than MAX_AGE_DAYS is a warning too.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

CHECK_NAME = "Research and paper runs"
#: Four days covers a weekend and a market holiday; a lane quieter than that has stopped running.
MAX_AGE_DAYS = 4


@dataclass(frozen=True)
class Lane:
    job_id: str
    label: str
    enabled: Callable[[], bool]
    newest: Callable[
        [Session], tuple[date | None, str | None]
    ]  # (session day, outcome word) of the lane's own newest row


def _h05_enabled() -> bool:
    from swing_trade_ml.brain.lanes import h05_job

    return h05_job.should_register()


def _h05_newest(db: Session) -> tuple[date | None, str | None]:
    from swing_trade_ml.db.models.lanes import H05GroupDay

    return db.scalar(select(func.max(H05GroupDay.signal_day))), None


def _shadow_enabled() -> bool:
    from swing_trade_ml.shadow_lanes import lane_job

    return lane_job.enabled()


def _shadow_newest(db: Session) -> tuple[date | None, str | None]:
    from swing_trade_ml.db.models.lane_shadow import LanePick

    return db.scalar(select(func.max(LanePick.signal_day))), None


def _forward_enabled() -> bool:
    from swing_trade_ml.services import paper_forward_job

    return bool(paper_forward_job.PaperForwardSettings().ENABLED)


def _forward_newest(db: Session) -> tuple[date | None, str | None]:
    from swing_trade_ml.db.models.simulation_forward import SimJobDay

    row = db.execute(
        select(SimJobDay.session_date, SimJobDay.status).order_by(SimJobDay.session_date.desc()).limit(1)
    ).first()
    return (row[0], row[1]) if row else (None, None)


LANES: tuple[Lane, ...] = (
    Lane("h05_daily", "5-day evaluation lane", _h05_enabled, _h05_newest),
    Lane("lane_shadow_daily", "Shadow lane", _shadow_enabled, _shadow_newest),
    Lane("paper_forward_daily", "Paper forward", _forward_enabled, _forward_newest),
)


def _parse(value: Any) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)


def _age(then: datetime, now: datetime) -> str:
    hours = int((now - then).total_seconds() // 3600)
    return f"{hours} h ago" if hours < 48 else f"{hours // 24} days ago"


def lane_state(
    lane: Lane, records: dict[str, dict], redis_ok: bool, db: Session, now: datetime
) -> dict[str, Any]:
    """{state, text}: state is off, ok, failed, late or unknown."""
    try:
        if not lane.enabled():
            return {"state": "off", "text": f"{lane.label}: switched off."}
    except Exception:  # noqa: BLE001 - not knowing a switch is "unknown", never "off"
        return {"state": "unknown", "text": f"{lane.label}: unknown (its switch could not be read)."}
    try:
        day, outcome = lane.newest(db)
    except Exception:  # noqa: BLE001
        day, outcome = None, None
    seen = f" Newest session on file: {day:%d %b %Y}" + (f" ({outcome})." if outcome else ".") if day else ""
    if not redis_ok:
        return {"state": "unknown", "text": f"{lane.label}: unknown (run records could not be read).{seen}"}
    record = records.get(lane.job_id)
    finished = _parse((record or {}).get("last_finished_at"))
    if record is None or finished is None:
        return {"state": "unknown", "text": f"{lane.label}: unknown (no run record).{seen}"}
    when = f"{finished.astimezone(UTC):%d %b %H:%M} UTC, {_age(finished, now)}"
    if record.get("last_status") == "failed":
        kind = record.get("last_error_kind") or "unknown error"
        return {"state": "failed", "text": f"{lane.label}: last run FAILED ({kind}), {when}.{seen}"}
    if now - finished > timedelta(days=MAX_AGE_DAYS):
        return {"state": "late", "text": f"{lane.label}: last run is old ({when}).{seen}"}
    return {"state": "ok", "text": f"{lane.label}: last run ok, {when}.{seen}"}


def check_run_health(
    db: Session, now: datetime | None = None, read_runs: Callable[[], tuple[dict, bool]] | None = None
) -> dict:
    """The daily-check row. Never raises."""
    from swing_trade_ml.services import brain_weekly_health as weekly
    from swing_trade_ml.workers import job_runs

    now = now or datetime.now(UTC)
    try:
        records, redis_ok = (read_runs or job_runs.read_runs)()
    except Exception:  # noqa: BLE001
        records, redis_ok = {}, False
    states = [lane_state(lane, records, redis_ok, db, now) for lane in LANES]
    detail = " ".join(s["text"] for s in states)
    kinds = {s["state"] for s in states}
    if kinds & {"failed", "late"}:
        return weekly._check(CHECK_NAME, False, detail, "warn")
    if "unknown" in kinds:
        return weekly._check(CHECK_NAME, False, detail, "info")
    if kinds == {"off"}:
        return weekly._check(CHECK_NAME, True, detail, "info")
    return weekly._check(CHECK_NAME, True, detail)
