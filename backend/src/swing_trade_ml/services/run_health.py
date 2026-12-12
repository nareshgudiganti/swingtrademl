# ruff: noqa: E501  (long plain-English text)
"""One daily row for the research and paper lanes: did each run, how did it end, how old is it (#266, Phase B R4).

Read only. It reads each lane's last-run record (workers/job_runs.py, Redis) and each lane's on/off switch from
settings. It never imports lane code or reads lane tables: those stay behind the isolation guards (the h05 tables,
the lane records and the simulation store each have their own pinned readers). It changes no job and writes nothing.

A lane that is switched off says "off". A lane that is on but has no record says "unknown", never ok (this also
covers a switch that is on while the lane did not register, for example an unaccepted protocol). If Redis cannot be
read the run records are "unknown". A failed last run is a warning; a last run older than MAX_AGE_DAYS is a warning too.

A recent record that is not "failed" says "finished, outcome unverified", never ok: the three lane jobs catch their
own errors and return normally, so the run recorder writes "ok" even when the lane crashed inside. The record proves
the job ran and ended, not that it worked. Only every lane being switched off makes the row ok.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.orm import Session

from swing_trade_ml.core.config import REPO_ROOT

CHECK_NAME = "Research and paper runs"
#: Four days covers a weekend and a market holiday; a lane quieter than that has stopped running.
MAX_AGE_DAYS = 4  # the default; the live value is settings.RUN_HEALTH_LANE_MAX_AGE_DAYS (owner to confirm)


class _H05Switch(BaseSettings):
    """Only the h05 lane's on/off flag (LANE_H05_ENABLED), read from the environment like the lane reads it."""

    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", REPO_ROOT / "backend" / ".env"),
        env_prefix="LANE_H05_",
        extra="ignore",
        case_sensitive=False,
    )

    ENABLED: bool = False


@dataclass(frozen=True)
class Lane:
    job_id: str
    label: str
    enabled: Callable[[], bool]


def _h05_enabled() -> bool:
    return bool(_H05Switch().ENABLED)


def _shadow_enabled() -> bool:
    from swing_trade_ml.core.config import settings

    return bool(settings.LANE_SHADOW_ENABLED)


def _forward_enabled() -> bool:
    from swing_trade_ml.services import paper_forward_job

    return bool(paper_forward_job.PaperForwardSettings().ENABLED)


LANES: tuple[Lane, ...] = (
    Lane("h05_daily", "5-day evaluation lane", _h05_enabled),
    Lane("lane_shadow_daily", "Shadow lane", _shadow_enabled),
    Lane("paper_forward_daily", "Paper forward", _forward_enabled),
)


def _lane_max_age_days() -> int:
    from swing_trade_ml.core.config import settings

    return int(getattr(settings, "RUN_HEALTH_LANE_MAX_AGE_DAYS", MAX_AGE_DAYS))


def _parse(value: Any) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)


def _age(then: datetime, now: datetime) -> str:
    hours = int((now - then).total_seconds() // 3600)
    return f"{hours} h ago" if hours < 48 else f"{hours // 24} days ago"


def lane_state(lane: Lane, records: dict[str, dict], redis_ok: bool, now: datetime) -> dict[str, Any]:
    """{state, text}: state is off, finished, failed, late or unknown (never ok: see the module note)."""
    try:
        if not lane.enabled():
            return {"state": "off", "text": f"{lane.label}: switched off."}
    except Exception:  # noqa: BLE001 - not knowing a switch is "unknown", never "off"
        return {"state": "unknown", "text": f"{lane.label}: unknown (its switch could not be read)."}
    if not redis_ok:
        return {"state": "unknown", "text": f"{lane.label}: unknown (run records could not be read)."}
    record = records.get(lane.job_id)
    finished = _parse((record or {}).get("last_finished_at"))
    if record is None or finished is None:
        return {"state": "unknown", "text": f"{lane.label}: unknown (no run record)."}
    from swing_trade_ml.core.market_session import IST

    when = f"{finished.astimezone(IST):%d %b %H:%M} IST, {_age(finished, now)}"
    if record.get("last_status") == "failed":
        kind = record.get("last_error_kind") or "unknown error"
        return {"state": "failed", "text": f"{lane.label}: last run FAILED ({kind}), {when}."}
    if now - finished > timedelta(days=_lane_max_age_days()):
        return {"state": "late", "text": f"{lane.label}: last run is old ({when})."}
    # A lane job swallows its own errors, so a non-failed record is not proof the run worked.
    return {"state": "finished", "text": f"{lane.label}: Finished at {when} · outcome unverified."}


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
    states = [lane_state(lane, records, redis_ok, now) for lane in LANES]
    detail = " ".join(s["text"] for s in states)
    kinds = {s["state"] for s in states}
    if kinds & {"failed", "late"}:
        return weekly._check(CHECK_NAME, False, detail, "warn")
    if "unknown" in kinds:
        return weekly._check(CHECK_NAME, False, detail, "info")
    if kinds == {"off"}:
        return weekly._check(CHECK_NAME, True, detail, "info")
    # "finished" (alone or beside "off"): the lanes ran, but their outcome is not verified, so never ok.
    return weekly._check(CHECK_NAME, False, detail, "info")


# ---------------------------------------------------------------------------------------------------------------
# The daily chain (#266, Phase B): did each step of today's scan-to-score-to-Brain chain run?
#
# A step is "ran ok" only on a positive record. Never ok by default: no record is "unknown", a step before its time
# is "not due yet", a weekend or holiday is "no session". Expected times mirror workers/scheduler.py (a test reads the
# real scheduler so they cannot drift); the grace minutes are settings (owner to confirm, design D-O1).
# ---------------------------------------------------------------------------------------------------------------

CHAIN_CHECK_NAME = "Daily run health"
RAN_OK, RUNNING, FAILED, LATE, WAITING, NOT_DUE, NO_SESSION, SKIPPED, NOT_STARTED, UNKNOWN = (
    "ran ok",
    "running",
    "failed",
    "late",
    "waiting",
    "not due yet",
    "no session",
    "skipped",
    "did not start",
    "unknown",
)
#: States that need a look (warn). Everything else is information, and only "ran ok" for every step is ok.
NEEDS_A_LOOK = frozenset({FAILED, LATE, SKIPPED, NOT_STARTED})


@dataclass(frozen=True)
class Step:
    key: str
    label: str
    job_ids: tuple[str, ...]  # the job and its retry jobs: an ok run of any of them counts
    hour: int
    minute: int
    brain: bool = False  # uses the longer Brain grace


#: Job ids and times are those of workers/scheduler.py. The daily check itself (16:20) is the host of this row, so it
#: is not a step. The scan time follows settings.SIGNAL_SCAN_CRON_*.
def chain_steps() -> tuple[Step, ...]:
    from swing_trade_ml.core.config import settings

    return (
        Step("ingest", "Prices in", ("daily_ingest",), 15, 40),
        Step("predict", "Scores made", ("predict_watchlist", "predict_retry"), 15, 42),
        Step(
            "scan",
            "Daily scan",
            ("signal_scan", "scan_retry", "scan_recovery"),
            settings.SIGNAL_SCAN_CRON_HOUR,
            settings.SIGNAL_SCAN_CRON_MINUTE,
        ),
        Step("brain", "Brain run", ("brain_nightly",), 15, 50, brain=True),
        Step("summary", "Daily summary", ("daily_summary",), 16, 0, brain=True),
        Step("grade_predictions", "Old predictions graded", ("evaluate_predictions",), 16, 15),
        Step("grade_signals", "Old signals graded", ("evaluate_signals",), 16, 17),
    )


@dataclass(frozen=True)
class StepState:
    key: str
    label: str
    state: str
    text: str


def _ist(now: datetime) -> datetime:
    from swing_trade_ml.core.market_session import IST

    return now.astimezone(IST)


def _grace(step: Step) -> timedelta:
    from swing_trade_ml.core.config import settings

    return timedelta(
        minutes=settings.RUN_HEALTH_BRAIN_GRACE_MINUTES if step.brain else settings.RUN_HEALTH_GRACE_MINUTES
    )


def _record_today(step: Step, records: dict[str, dict], today: date) -> tuple[str | None, str | None, bool]:
    """(best state seen today: 'ok' / 'failed' / None, finished-time text, any record exists at all, ever)."""
    best: str | None = None
    when: str | None = None
    for jid in step.job_ids:
        rec = records.get(jid)
        finished = _parse((rec or {}).get("last_finished_at"))
        if finished is None or _ist(finished).date() != today:
            continue
        if rec.get("last_status") == "ok":
            return "ok", f"{_ist(finished):%H:%M}", True
        best, when = "failed", rec.get("last_error_kind") or "unknown error"
    return best, when, any(jid in records for jid in step.job_ids)


def _running(step: Step, records: dict[str, dict]) -> bool:
    return any((records.get(jid) or {}).get("running_since") for jid in step.job_ids)


def step_state(
    step: Step,
    now: datetime,
    records: dict[str, dict],
    redis_ok: bool,
    evidence: Callable[[Step], tuple[str, str] | None] | None = None,
) -> StepState:
    """One step's state. `evidence(step)` may return a positive fact read from the database ('ran ok', text) or a
    negative one (state, text); it is consulted when the run record is missing or unreadable, never to hide a
    failure the run record shows."""
    from swing_trade_ml.core.market_session import is_trading_day

    local = _ist(now)
    today = local.date()
    if not is_trading_day(today):
        return StepState(step.key, step.label, NO_SESSION, f"{step.label}: no market today.")
    due = local.replace(hour=step.hour, minute=step.minute, second=0, microsecond=0)
    at = f"{step.hour:02d}:{step.minute:02d}"
    if local < due:
        return StepState(step.key, step.label, NOT_DUE, f"{step.label}: not due yet (runs at {at}).")
    if redis_ok:
        seen, detail, known = _record_today(step, records, today)
        if seen == "ok":
            return StepState(step.key, step.label, RAN_OK, f"{step.label}: ran ok at {detail}.")
        if seen == "failed":
            return StepState(step.key, step.label, FAILED, f"{step.label}: FAILED ({detail}).")
        if _running(step, records):
            return StepState(step.key, step.label, RUNNING, f"{step.label}: running now.")
    else:
        known = False
    found = evidence(step) if evidence else None
    if found is not None:
        return StepState(step.key, step.label, found[0], f"{step.label}: {found[1]}")
    if not redis_ok:
        return StepState(
            step.key, step.label, UNKNOWN, f"{step.label}: unknown (run records could not be read)."
        )
    if not known:
        return StepState(step.key, step.label, UNKNOWN, f"{step.label}: unknown (no run record).")
    if local <= due + _grace(step):
        return StepState(step.key, step.label, WAITING, f"{step.label}: due at {at}, not finished yet.")
    return StepState(step.key, step.label, LATE, f"{step.label}: LATE, no run since {at} today.")


def database_evidence(db: Session, now: datetime) -> Callable[[Step], tuple[str, str] | None]:
    """Facts the database already holds, used only when the run record cannot answer. Read only."""

    def evidence(step: Step) -> tuple[str, str] | None:
        try:
            if step.key == "ingest":
                from swing_trade_ml.services import scan_readiness

                ready = scan_readiness.check(db, now)
                if ready.status == "waiting":
                    return None
                return RAN_OK, f"candles are in for {ready.arrived} of {ready.required} stocks."
            if step.key == "brain":
                from sqlalchemy import select

                from swing_trade_ml.core.market_session import IST
                from swing_trade_ml.db.models.brain import BrainRun

                today = now.astimezone(IST).date()
                rows = db.execute(
                    select(BrainRun.status, BrainRun.started_at)
                    .where(BrainRun.kind == "nightly", BrainRun.live.is_(True))
                    .order_by(BrainRun.started_at.desc())
                    .limit(3)
                ).all()
                for status, started in rows:
                    if started is not None and started.astimezone(IST).date() == today:
                        if status in ("done", "superseded"):
                            return RAN_OK, f"a nightly run finished at {started.astimezone(IST):%H:%M}."
                        if status == "failed":
                            return FAILED, "today's nightly run failed."
        except Exception:  # noqa: BLE001 - evidence is a bonus; no evidence stays "unknown" or "late"
            return None
        return None

    return evidence


def check_daily_chain(
    db: Session,
    now: datetime | None = None,
    read_runs: Callable[[], tuple[dict, bool]] | None = None,
    evidence: Callable[[Step], tuple[str, str] | None] | None = None,
) -> dict:
    """The daily-check row for today's chain. Never raises."""
    from swing_trade_ml.services import brain_weekly_health as weekly
    from swing_trade_ml.workers import job_runs

    now = now or datetime.now(UTC)
    try:
        records, redis_ok = (read_runs or job_runs.read_runs)()
    except Exception:  # noqa: BLE001
        records, redis_ok = {}, False
    steps = chain_steps()
    if evidence is None:
        evidence = database_evidence(db, now)
    states = [step_state(s, now, records, redis_ok, evidence) for s in steps]
    # A step that never started because the one before it failed or is late says so, instead of "late" on its own.
    by_key = {s.key: s for s in states}
    scan = by_key.get("scan")
    if scan is not None and scan.state in (FAILED, LATE):
        for key in ("brain", "summary"):
            cur = by_key.get(key)
            if cur is not None and cur.state in (LATE, WAITING, UNKNOWN):
                label = next(s.label for s in steps if s.key == key)
                by_key[key] = StepState(
                    key, label, NOT_STARTED, f"{label}: did not start (the scan did not finish)."
                )
    states = [by_key[s.key] for s in steps]
    detail = " ".join(s.text for s in states)
    kinds = {s.state for s in states}
    if kinds & NEEDS_A_LOOK:
        row = weekly._check(CHAIN_CHECK_NAME, False, detail, "warn")
        row["symbols"] = [
            s.label for s in states if s.state in NEEDS_A_LOOK
        ]  # lets the job alert once (why_mismatch_alert)
        return row
    if kinds == {RAN_OK}:
        return weekly._check(CHAIN_CHECK_NAME, True, detail)
    return weekly._check(CHAIN_CHECK_NAME, False, detail, "info")
