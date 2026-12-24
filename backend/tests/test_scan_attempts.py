# ruff: noqa: E501 (long plain-English test text)
"""V2-M01-T03 S3: the permanent scan-attempt record.

One add-only row per state a 15:45 scan attempt reaches (waiting, running, partial, complete, gave_up, interrupted,
error), with a copy and a hash of the strategy settings and symbol list. It is written beside the scan: it never
changes what the scan does, and a failure to write it never reaches the scan. Forward only, no backfill.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.scan_attempt import ScanAttemptRow
from swing_trade_ml.db.models.trading import Strategy
from swing_trade_ml.services import engine, scan_attempts, scan_evidence, server_health
from swing_trade_ml.workers import jobs
from test_manual_scan_safeguards import FRIDAY, World, at

SKIPPED = [f"SYM{i}: newest bar is old" for i in range(60)]


@pytest.fixture()
def world(monkeypatch, db_session):
    return World(monkeypatch, db_session)


def _rows(db) -> list[ScanAttemptRow]:
    return list(db.scalars(select(ScanAttemptRow).order_by(ScanAttemptRow.id)))


def _stock(db, symbol: str, token: int) -> None:
    db.add(
        Instrument(
            instrument_token=token,
            tradingsymbol=symbol,
            exchange="NSE",
            instrument_type="EQ",
            is_active=True,
            is_watchlisted=True,
        )
    )
    db.flush()


def _strategy(db, name="s3-ml", **kw) -> Strategy:
    row = Strategy(name=name, strategy_type="ml_swing", mode="paper", is_active=True, **kw)
    db.add(row)
    db.flush()
    return row


# ----------------------------------------------------------------------------- written at each outcome


def test_a_successful_scan_is_recorded_as_running_then_complete(world, db_session, monkeypatch):
    _stock(db_session, "S3B", 975_002)
    _stock(db_session, "S3A", 975_001)
    _strategy(db_session, params={"threshold": 0.6})
    world.prices_in = True
    result = engine.ScanResult(
        strategies_run=1,
        instruments_evaluated=2,
        signals_generated=3,
        buys=1,
        exits=1,
        executed=1,
        errors=["S3B: boom"],
        skipped=list(SKIPPED),
    )
    monkeypatch.setattr(jobs.engine, "run_all_active", lambda db, interval="day": result)

    assert jobs.run_daily_scan("scheduled", at(15, 45)) == "complete"

    running, done = _rows(db_session)
    assert [running.state, done.state] == ["running", "complete"]
    for row in (running, done):
        assert row.target_session == FRIDAY and row.scan_key == f"v1:{FRIDAY}"
        assert row.triggered_by == "scheduled" and row.attempt_no == 1
        assert row.universe_count >= 2 and len(row.settings_hash) == 64
        mine = next(s for s in row.strategies if s["name"] == "s3-ml")
        assert mine["params"] == {"threshold": 0.6}
        assert {"S3A", "S3B"} <= set(mine["universe"]) and mine["universe"] == sorted(mine["universe"])
        assert row.recorded_at is not None and row.started_at is not None
    assert running.strategies_run is None and running.skipped is None
    assert (done.strategies_run, done.instruments_evaluated, done.signals_generated) == (1, 2, 3)
    assert (done.buys, done.exits, done.executed, done.error_count) == (1, 1, 1, 1)
    assert done.skipped == SKIPPED  # the full list, not the 50 names the scan file keeps
    assert done.settings_hash == running.settings_hash


def test_waiting_then_gave_up_each_leave_a_row(world, db_session):
    assert jobs.run_daily_scan("scheduled", at(15, 45)) == "waiting"
    assert jobs.run_daily_scan("retry", at(16, 0)) == "waiting"
    assert jobs.run_daily_scan("retry", at(17, 5)) == "gave_up"
    assert jobs.run_daily_scan("retry", at(17, 10)) == "gave_up"  # already closed: not another attempt

    rows = _rows(db_session)
    assert [(r.state, r.triggered_by, r.attempt_no) for r in rows] == [
        ("waiting", "scheduled", 1),
        ("waiting", "retry", 2),
        ("gave_up", "retry", 3),
    ]
    assert rows[0].prices_ready is False and "13 Nov candle" in rows[0].waiting_reason


def test_a_cut_off_scan_is_recorded_as_interrupted_for_the_attempt_that_was_cut_off(world, db_session):
    world.prices_in = True
    world.record = {
        "target_session": FRIDAY.isoformat(),
        "status": "running",
        "attempts": 2,
        "trigger": "retry",
    }
    assert jobs.run_daily_scan("recovery", at(16, 0)) == "interrupted"
    (row,) = _rows(db_session)
    assert (row.state, row.triggered_by, row.attempt_no) == ("interrupted", "retry", 2)


def test_a_failed_scan_is_recorded_as_an_error_without_the_message(world, db_session, monkeypatch):
    world.prices_in = True

    def boom(db, interval="day"):
        raise ValueError("password=hunter2")

    monkeypatch.setattr(jobs.engine, "run_all_active", boom)
    assert jobs.run_daily_scan("scheduled", at(15, 45)) == "error"

    running, failed = _rows(db_session)
    assert (running.state, failed.state, failed.error_kind) == ("running", "error", "ValueError")
    assert failed.attempt_no == 1 and failed.settings_hash == running.settings_hash
    assert "hunter2" not in str({c.name: getattr(failed, c.name) for c in ScanAttemptRow.__table__.columns})


def test_nothing_is_recorded_for_calls_that_are_not_an_attempt(world, db_session):
    assert jobs.run_daily_scan("retry", at(15, 0)) == "outside_window"
    world.record = {"target_session": FRIDAY.isoformat(), "status": "complete", "attempts": 1}
    assert jobs.run_daily_scan("retry", at(16, 0)) == "already_done"
    assert _rows(db_session) == []


def test_no_backfill_only_the_scanned_session_gets_rows(world, db_session):
    world.prices_in = True
    jobs.run_daily_scan("scheduled", at(15, 45))
    assert {r.target_session for r in _rows(db_session)} == {FRIDAY}


# ----------------------------------------------------------------------------- the settings copy and hash


def test_the_settings_hash_is_deterministic_and_follows_settings_and_stocks(db_session):
    _stock(db_session, "S3H1", 975_011)
    _stock(db_session, "S3H2", 975_012)
    row = _strategy(db_session, "s3-hash", symbols=["S3H2", "S3H1"], params={"b": 2, "a": 1})
    first = scan_attempts.snapshot_inputs(db_session)
    row.symbols, row.params = ["S3H1", "S3H2"], {"a": 1, "b": 2}  # same settings, other order
    db_session.flush()
    assert scan_attempts.snapshot_inputs(db_session) == first
    row.params = {"a": 1, "b": 3}
    db_session.flush()
    changed = scan_attempts.snapshot_inputs(db_session)
    assert changed["settings_hash"] != first["settings_hash"]
    row.symbols = ["S3H1"]
    db_session.flush()
    assert scan_attempts.snapshot_inputs(db_session)["settings_hash"] != changed["settings_hash"]


# ----------------------------------------------------------------------------- the scan is not affected


def test_a_write_failure_never_changes_the_scan(world, db_session, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("table is gone")

    monkeypatch.setattr(scan_attempts, "_insert", boom)
    world.prices_in = True
    assert jobs.run_daily_scan("scheduled", at(15, 45)) == "complete"
    assert world.scans == ["all"] and world.record["status"] == "complete"
    assert world.record["signals_generated"] == 3
    assert _rows(db_session) == []


def test_a_settings_copy_failure_still_records_the_attempt(world, db_session, monkeypatch):
    def boom(db):
        raise RuntimeError("no broker")

    monkeypatch.setattr(scan_attempts, "snapshot_inputs", boom)
    world.prices_in = True
    assert jobs.run_daily_scan("scheduled", at(15, 45)) == "complete"
    assert world.scans == ["all"]
    done = _rows(db_session)[-1]
    assert done.state == "complete" and done.settings_hash is None and done.strategies is None


def test_a_refused_insert_leaves_the_callers_transaction_usable(db_session):
    assert (
        scan_attempts.record_safely(db_session, target_session=FRIDAY, triggered_by="x", state="nonsense")
        is False
    )
    assert _rows(db_session) == []  # the session still works


# ----------------------------------------------------------------------------- the evidence view and G10


def test_the_view_shows_the_attempts_and_drops_what_is_now_recorded(world, db_session):
    _stock(db_session, "S3V", 975_021)
    _strategy(db_session, "s3-view")
    world.prices_in = True
    jobs.run_daily_scan("scheduled", at(15, 45))

    out = scan_evidence.build(db_session, FRIDAY, at(18, 0))
    part = out["attempts"]
    assert part["recorded"] is True and [r["state"] for r in part["rows"]] == ["running", "complete"]
    assert part["rows"][1]["settings_hash"] and part["rows"][1]["strategies"]
    text = " ".join(out["not_recorded"]).lower()
    assert "stock list" not in text and "settings in force" not in text and "each scan attempt" not in text
    assert "feature values" in text


def test_the_view_says_not_recorded_for_a_day_before_the_record(db_session):
    out = scan_evidence.build(db_session, FRIDAY - timedelta(days=30), at(18, 0))
    assert out["attempts"]["recorded"] is False and "Not recorded" in out["attempts"]["message"]
    text = " ".join(out["not_recorded"]).lower()
    assert "stock list" in text and "settings in force" in text and "each scan attempt" in text


def test_the_server_checks_report_the_history_size(world, db_session):
    world.prices_in = True
    jobs.run_daily_scan("scheduled", at(15, 45))
    out = {c["name"]: c for c in server_health.checks(db_session, FRIDAY)}
    line = out["Scan history"]
    assert line["level"] == "info" and "2 scan attempt record(s)" in line["detail"] and "MB" in line["detail"]
