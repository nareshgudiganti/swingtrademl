"""#316 part B: the 15:42 watchlist prediction waits for the session's candles like the scan does.

A late or partial ingest must not leave the day without predictions: the prediction re-checks on the same
retry cadence, runs once when the candles are in, never twice for a session, and records scored /
skipped-stale / missing counts (labelled partial when some stocks had no bar). It never places orders.
"""

from __future__ import annotations

import importlib
from contextlib import contextmanager
from datetime import date, datetime, time

import pytest
from apscheduler.schedulers.background import BackgroundScheduler

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.services import scan_readiness, watchlist_prediction
from swing_trade_ml.workers import jobs

scheduler_module = importlib.import_module("swing_trade_ml.workers.scheduler")

FRIDAY = date(2026, 11, 13)
HOLIDAY = date(2026, 11, 24)  # a Tuesday on the NSE holiday list


def at(hh: int, mm: int, day: date = FRIDAY) -> datetime:
    return datetime.combine(day, time(hh, mm), tzinfo=IST)


class World:
    def __init__(self, monkeypatch, db_session):
        self.record: dict | None = None
        self.status = "waiting"  # what scan_readiness reports
        self.runs = 0
        self.skipped_per_run: list[str] = []
        self.scored_per_run = 3

        @contextmanager
        def scope():
            yield db_session

        monkeypatch.setattr(jobs, "session_scope", scope)
        monkeypatch.setattr(jobs.heartbeat, "read_last_scan", lambda: self.record)
        monkeypatch.setattr(jobs.heartbeat, "write_last_scan", lambda d: setattr(self, "record", dict(d)))
        monkeypatch.setattr(jobs.scan_readiness, "check", self._check)
        monkeypatch.setattr(watchlist_prediction, "predict_watchlist_fresh", self._predict)

    def _check(self, db, now=None):
        day = scan_readiness.target_session(now)
        if self.status == "waiting":
            return scan_readiness.Readiness(day, "waiting", 4, 0, ["A", "B", "C", "D"], "prices not in yet")
        if self.status == "partial":
            return scan_readiness.Readiness(day, "partial", 4, 3, ["D"])
        return scan_readiness.Readiness(day, "complete", 4, 4, [])

    def _predict(self, db, model_name=None, interval="day", persist=True, skipped=None, now=None):
        self.runs += 1
        assert persist is True
        if skipped is not None:
            skipped.extend(self.skipped_per_run)
        return [object()] * self.scored_per_run


@pytest.fixture()
def world(monkeypatch, db_session):
    return World(monkeypatch, db_session)


def test_late_data_at_1605_is_predicted_once_at_the_retry_not_at_1542(world):
    assert jobs.run_watchlist_prediction("scheduled", now=at(15, 42)) == "waiting"
    assert world.runs == 0  # no prediction on stale bars
    world.status = "complete"
    assert jobs.run_watchlist_prediction("retry", now=at(16, 5)) == "complete"
    assert world.runs == 1
    assert world.record["prediction"]["status"] == "complete"
    assert world.record["prediction"]["scored"] == 3


def test_a_finished_session_is_never_predicted_again(world):
    world.status = "complete"
    assert jobs.run_watchlist_prediction("scheduled", now=at(15, 42)) == "complete"
    for trigger, now in (("retry", at(15, 47)), ("retry", at(16, 30)), ("scheduled", at(16, 40))):
        assert jobs.run_watchlist_prediction(trigger, now=now) == "already_done"
    assert world.runs == 1


def test_data_that_never_arrives_is_recorded_and_never_predicted(world):
    jobs.run_watchlist_prediction("scheduled", now=at(15, 42))
    jobs.run_watchlist_prediction("retry", now=at(16, 55))
    assert not (world.record or {}).get("prediction")
    assert jobs.run_watchlist_prediction("retry", now=at(17, 0)) == "gave_up"
    assert jobs.run_watchlist_prediction("retry", now=at(17, 5)) == "gave_up"
    assert world.runs == 0
    assert world.record["prediction"]["status"] == "gave_up"
    assert world.record["prediction"]["reason"] == "prices not in yet"


def test_a_partial_run_is_labelled_partial_with_every_symbol_accounted_for(world):
    world.status = "partial"
    world.skipped_per_run = ["D: Not scored (missing price data): no bar"]
    world.scored_per_run = 3
    assert jobs.run_watchlist_prediction("scheduled", now=at(15, 42)) == "partial"
    pred = world.record["prediction"]
    assert pred["status"] == "partial"
    assert (pred["scored"], pred["skipped_stale_count"], pred["missing_count"]) == (3, 1, 1)
    assert pred["required_count"] == 4 and pred["missing_symbols"] == ["D"]
    assert pred["skipped_stale"] == world.skipped_per_run


def test_prediction_state_survives_the_scan_rewriting_the_record(world, monkeypatch):
    world.status = "complete"
    jobs.run_watchlist_prediction("scheduled", now=at(15, 42))

    class _Result:
        strategies_run = instruments_evaluated = signals_generated = 1
        buys = exits = executed = 0
        errors = ()
        skipped = ["S/X: Not scored (stale price data): old"]  # noqa: RUF012

    monkeypatch.setattr(jobs.engine, "run_all_active", lambda db, interval="day": _Result())
    monkeypatch.setattr(jobs.held_read, "score_tester_positions", lambda db: None)
    monkeypatch.setattr(jobs.held_read, "score_tracked_stocks", lambda db: None)
    monkeypatch.setattr(jobs.notifier, "send_sync", lambda *a, **k: True)
    assert jobs.run_daily_scan("scheduled", now=at(15, 45)) == "complete"
    assert world.record["prediction"]["status"] == "complete"
    # the scan record accounts for skipped-stale stocks with an exact count
    assert world.record["skipped_stale_count"] == 1
    assert world.runs == 1
    assert jobs.run_watchlist_prediction("retry", now=at(15, 50)) == "already_done"


@pytest.mark.parametrize(
    "now",
    [at(15, 41), at(16, 0, date(2026, 11, 14)), at(16, 0, HOLIDAY)],  # before 15:42, Saturday, holiday
)
def test_nothing_runs_outside_a_trading_session_window(world, now):
    world.status = "complete"
    for trigger in ("scheduled", "retry"):
        assert jobs.run_watchlist_prediction(trigger, now=now) == "outside_window"
    assert world.runs == 0 and world.record is None


def test_the_scheduler_registers_a_prediction_retry(monkeypatch):
    fresh = BackgroundScheduler(timezone="UTC")
    real_start = fresh.start
    monkeypatch.setattr(fresh, "start", lambda *a, **k: real_start(paused=True))
    monkeypatch.setattr(scheduler_module.settings, "ENABLE_SCHEDULER", True)
    monkeypatch.setattr(scheduler_module.job_runs, "attach", lambda s: None)
    monkeypatch.setattr(scheduler_module, "scheduler", fresh)
    scheduler_module.start_scheduler()
    try:
        assert fresh.get_job("predict_retry").func is jobs.job_predict_retry
        assert fresh.get_job("predict_watchlist").func is jobs.job_predict_scheduled
    finally:
        fresh.shutdown(wait=False)
