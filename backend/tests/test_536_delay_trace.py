# ruff: noqa: E501 (long plain-English test text)
"""#536 item 2: does a 5-day result wait on a 15-day workflow, and where? Trace: docs/design/536-delay-trace.md.

One fictional Brain horizon record (a 5-day and a 15-day record from the same run) is followed from storage to
grading. Findings pinned here:

1. The record and the rule are not the cause: the 5-day record is gradable the evening its 5th session closes,
   while the 15-day record from the same run stays ungraded (each record has its own window).
2. The schedule is the cause: the only scheduled grading of per-horizon records runs inside the 15-day
   experiment's weekly learning job (Saturday 10:00 IST), so a finished 5-day result waits up to five days.
3. Defect, fixed (#536): that job used to return before grading when M09 (the 15-day experiment's learning)
   was off, or skip grading when the 15-day learning failed. Grading now runs in its own try either way.

Fictional symbols (TRC*) only; no production data.
"""

from __future__ import annotations

import ast
import importlib
from contextlib import contextmanager
from datetime import datetime, time
from pathlib import Path

import pytest
from apscheduler.triggers.cron import CronTrigger

from swing_trade_ml.brain import horizon_outcomes as ho
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.workers import jobs
from test_brain_l3_horizon_outcomes import SIGNAL, candles, flat, outcomes, record, run_row, sessions

# The package exposes a scheduler OBJECT under the same name, so the module is loaded by its path.
scheduler = importlib.import_module("swing_trade_ml.workers.scheduler")
SRC = Path(__file__).resolve().parents[1] / "src" / "swing_trade_ml"


@pytest.fixture()
def multi_horizon_on(monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_MULTI_HORIZON", True)


def _brain_jobs() -> dict[str, tuple]:
    added: dict[str, tuple] = {}

    class Target:
        def add_job(self, func, trigger, id, **kwargs):
            added[id] = (func, trigger)

    scheduler.add_brain_jobs(Target())
    return added


# ------------------------------------------------------------------------------- 1. the record is not the cause


def test_a_5_day_record_is_gradable_the_evening_its_window_closes_and_does_not_wait_for_the_15_day_one(
    db_session, multi_horizon_on
):
    days = sessions(15)
    candles(db_session, "TRCA", 975_361, flat(days))
    run_row(db_session, "trc-r1")
    five = record(db_session, "trc-r1", "TRCA", 5)
    fifteen = record(db_session, "trc-r1", "TRCA", 15)

    assert ho.grade_pending(db_session, days[3]) == 0  # after 4 sessions: nothing is finished yet
    assert ho.grade_pending(db_session, days[4]) == 1  # the 5th session's close: the 5-day result is known
    got = outcomes(db_session)
    assert got[5].horizon_decision_id == five.id and got[5].exit_session == days[4]
    assert 15 not in got  # the 15-day record from the same run is still open
    assert (
        ho.grade_pending(db_session, days[14]) == 1
        and outcomes(db_session)[15].horizon_decision_id == fifteen.id
    )


# ------------------------------------------------------------------------------- 2. the schedule is the cause


def test_the_only_scheduled_grading_of_horizon_records_is_the_weekly_15_day_learning_job():
    callers = set()
    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for fn in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
            for call in (n for n in ast.walk(fn) if isinstance(n, ast.Call)):
                name = getattr(call.func, "attr", getattr(call.func, "id", ""))
                if name in {"grade_if_enabled", "grade_pending"} and fn.name not in {
                    "grade_if_enabled",
                    "grade_pending",
                }:
                    callers.add((path.relative_to(SRC).as_posix(), fn.name))
    assert callers == {("workers/jobs.py", "_grade_horizon_records"), ("cli.py", "_grade_horizons")}
    func, trigger = _brain_jobs()["brain_learn"]
    assert func is jobs.job_brain_learn
    assert "_grade_horizon_records()" in Path(jobs.__file__).read_text(
        encoding="utf-8"
    )  # called by the weekly job
    assert str(trigger) == str(CronTrigger(day_of_week="sat", hour=10, minute=0, timezone=IST))


def test_a_5_day_result_known_on_tuesday_is_first_graded_on_saturday():
    """The trace's record: decided Tue 1 Sep 2026, 5th session closes Tue 8 Sep; graded Sat 12 Sep, 10:00 IST."""
    due_close = datetime.combine(sessions(5)[-1], time(15, 30), tzinfo=IST)
    _, trigger = _brain_jobs()["brain_learn"]
    first = trigger.get_next_fire_time(None, due_close)
    assert (SIGNAL.isoformat(), due_close.date().isoformat()) == ("2026-09-01", "2026-09-08")
    assert first == datetime(2026, 9, 12, 10, 0, tzinfo=IST)
    assert (first - due_close).days == 3  # 3 days 18.5 hours; a Monday close waits about 4 days 18.5 hours


# ------------------------------------------------------------------------------- 3. the defect


def _run_weekly_job(
    db,
    monkeypatch,
    *,
    m09_off: bool,
    learning_fails: bool,
    errors: list | None = None,
    learned: list | None = None,
) -> list:
    from swing_trade_ml.brain.modules.m09_learn import learn

    @contextmanager
    def scope():
        yield db

    def run_learning(db):
        if learned is not None:
            learned.append(True)
        if learning_fails:
            raise RuntimeError("15-day learning failed")
        return {"n_scored": 0, "new_proposals": []}

    graded: list = []
    monkeypatch.setattr(jobs, "session_scope", scope)
    monkeypatch.setattr(
        jobs, "_report_error", lambda name, exc: (errors if errors is not None else []).append(name)
    )
    monkeypatch.setattr(jobs, "_m09_is_off", lambda db: m09_off)
    monkeypatch.setattr(learn, "run_learning", run_learning)
    monkeypatch.setattr(ho, "grade_pending", lambda db, upto: graded.append(upto) or 0)
    jobs.job_brain_learn()
    return graded


def test_with_the_15_day_learning_on_and_working_the_weekly_job_grades_the_horizon_records(
    db_session, monkeypatch, multi_horizon_on
):
    assert len(_run_weekly_job(db_session, monkeypatch, m09_off=False, learning_fails=False)) == 1


@pytest.mark.parametrize(
    ("m09_off", "learning_fails"), [(True, False), (False, True)], ids=["m09-off", "learning-fails"]
)
def test_5_day_results_are_graded_whatever_the_15_day_learning_does(
    db_session, monkeypatch, multi_horizon_on, m09_off, learning_fails
):
    assert len(_run_weekly_job(db_session, monkeypatch, m09_off=m09_off, learning_fails=learning_fails)) == 1


def test_when_the_15_day_learning_raises_its_failure_is_still_reported_and_grading_still_happens(
    db_session, monkeypatch, multi_horizon_on
):
    errors: list = []
    graded = _run_weekly_job(db_session, monkeypatch, m09_off=False, learning_fails=True, errors=errors)
    assert errors == ["brain_learn"]  # the learning failure is reported as before
    assert len(graded) == 1


def test_with_m09_off_the_learning_is_still_skipped_but_grading_happens(
    db_session, monkeypatch, multi_horizon_on
):
    learned: list = []
    graded = _run_weekly_job(db_session, monkeypatch, m09_off=True, learning_fails=False, learned=learned)
    assert learned == []  # the owner's switch still stops the 15-day learning
    assert len(graded) == 1


def test_a_grading_failure_is_reported_to_the_owner_and_never_raises(
    db_session, monkeypatch, multi_horizon_on
):
    """A broken grader must not go silent: a failed run on Admin > Jobs and a Telegram alert, as any job."""
    from swing_trade_ml.brain.modules.m09_learn import learn

    @contextmanager
    def scope():
        yield db_session

    def broken(db, upto):
        raise RuntimeError("bars unreadable")

    noted, sent, warnings = [], [], []
    monkeypatch.setattr(jobs, "session_scope", scope)
    monkeypatch.setattr(jobs, "_m09_is_off", lambda db: False)
    monkeypatch.setattr(learn, "run_learning", lambda db: {"n_scored": 0, "new_proposals": []})
    monkeypatch.setattr(ho, "grade_pending", broken)
    monkeypatch.setattr(jobs.job_runs, "note_failure", lambda exc: noted.append(exc))
    monkeypatch.setattr(jobs.notifier, "send_sync", lambda text, level: sent.append((text, level)))
    monkeypatch.setattr(jobs.log, "warning", lambda event, **kw: warnings.append((event, kw)))

    jobs.job_brain_learn()  # must not raise

    assert [str(e) for e in noted] == ["bars unreadable"]  # recorded once, as a failed run
    assert len(sent) == 1 and "brain_learn_horizons" in sent[0][0] and sent[0][1] == "error"
    [(event, kw)] = warnings
    assert event == "job.brain.learn.horizons_not_graded" and kw["error_kind"] == "RuntimeError"
    assert "error" not in kw and "could not be graded" in kw["message"]


def test_with_real_sessions_a_failed_learning_is_rolled_back_and_the_grading_is_kept(
    db_engine, monkeypatch, multi_horizon_on
):
    """The real session_scope: learning writes a row and raises (rolled back); grading runs in its own session
    and its row is committed. Only the grading row survives. Cleans up its own committed row."""
    from sqlalchemy import select

    from swing_trade_ml.brain.modules.m09_learn import learn
    from swing_trade_ml.db.models.brain import BrainRun
    from swing_trade_ml.db.session import SessionLocal

    stamp = datetime(2026, 9, 12, 10, 0, tzinfo=IST)
    ids = ("t536-learning-row", "t536-grading-row")

    def run(run_id):
        return BrainRun(
            id=run_id, kind="nightly", as_of=stamp, book="paper", live=False, started_at=stamp, status="done"
        )

    def learning_writes_then_fails(db):
        db.add(run(ids[0]))
        db.flush()
        raise RuntimeError("15-day learning failed")

    def grading_writes(db, upto):
        db.add(run(ids[1]))
        db.flush()
        return 1

    monkeypatch.setattr(jobs, "_report_error", lambda name, exc: None)
    monkeypatch.setattr(jobs, "_m09_is_off", lambda db: False)
    monkeypatch.setattr(learn, "run_learning", learning_writes_then_fails)
    monkeypatch.setattr(ho, "grade_pending", grading_writes)
    try:
        jobs.job_brain_learn()
        with SessionLocal() as check:
            kept = set(check.scalars(select(BrainRun.id).where(BrainRun.id.in_(ids))))
        assert kept == {"t536-grading-row"}
    finally:
        with SessionLocal() as cleanup:
            for row in cleanup.scalars(select(BrainRun).where(BrainRun.id.in_(ids))):
                cleanup.delete(row)
            cleanup.commit()


def test_grading_does_nothing_while_the_multi_horizon_switch_is_off(db_session, monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_MULTI_HORIZON", False)
    assert _run_weekly_job(db_session, monkeypatch, m09_off=True, learning_fails=False) == []
