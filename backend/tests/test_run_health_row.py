"""Phase B R4 (#266): one daily row for the h05 lane, the shadow lane and the paper forward job. Read only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from swing_trade_ml.services import brain_daily_check as daily
from swing_trade_ml.services import run_health as rh

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
IDS = ("h05_daily", "lane_shadow_daily", "paper_forward_daily")


def _rec(hours_ago=3, status="ok", kind=None):
    return {
        "last_finished_at": (NOW - timedelta(hours=hours_ago)).isoformat(),
        "last_status": status,
        "last_error_kind": kind,
    }


def _on(monkeypatch, enabled=IDS):
    lanes = tuple(
        rh.Lane(lane.job_id, lane.label, (lambda j=lane.job_id: j in enabled), lambda db: (None, None))
        for lane in rh.LANES
    )
    monkeypatch.setattr(rh, "LANES", lanes)


def _row(db, records, redis_ok=True):
    return rh.check_run_health(db, NOW, read_runs=lambda: (records, redis_ok))


def test_every_lane_ran_ok_is_an_ok_row(db_session, monkeypatch):
    _on(monkeypatch)
    row = _row(db_session, {j: _rec() for j in IDS})
    assert row["ok"] is True and row["level"] == "ok" and row["detail"].count("last run ok") == 3
    assert "3 h ago" in row["detail"]


def test_a_failed_last_run_is_a_warning_naming_the_error_kind(db_session, monkeypatch):
    _on(monkeypatch)
    records = {j: _rec() for j in IDS} | {"lane_shadow_daily": _rec(status="failed", kind="OperationalError")}
    row = _row(db_session, records)
    assert row["ok"] is False and row["level"] == "warn"
    assert "Shadow lane: last run FAILED (OperationalError)" in row["detail"]


def test_a_missing_record_is_unknown_never_ok(db_session, monkeypatch):
    _on(monkeypatch)
    row = _row(db_session, {"h05_daily": _rec(), "lane_shadow_daily": _rec()})
    assert row["ok"] is False and row["level"] == "info"
    assert "Paper forward: unknown (no run record)" in row["detail"]


def test_a_redis_read_failure_is_unknown_for_every_lane(db_session, monkeypatch):
    _on(monkeypatch)
    row = _row(db_session, {}, redis_ok=False)
    assert row["ok"] is False and row["level"] == "info" and row["detail"].count("unknown") == 3

    def boom():
        raise ConnectionError("redis down")

    assert rh.check_run_health(db_session, NOW, read_runs=boom)["ok"] is False  # never raises


def test_a_lane_that_is_switched_off_says_off_and_an_old_run_is_late(db_session, monkeypatch):
    _on(monkeypatch, enabled=("h05_daily",))
    row = _row(db_session, {"h05_daily": _rec()})
    assert row["ok"] is True and "Shadow lane: switched off." in row["detail"]
    old = _row(db_session, {"h05_daily": _rec(hours_ago=24 * 6)})
    assert old["ok"] is False and old["level"] == "warn" and "last run is old" in old["detail"]


def test_the_daily_row_never_raises_and_is_part_of_compute(db_session, monkeypatch):
    def boom(db, now=None, read_runs=None):
        raise RuntimeError("x")

    monkeypatch.setattr(rh, "check_run_health", boom)
    row = daily.check_run_health_row(db_session, NOW)
    assert row["ok"] is False and row["level"] == "warn" and "RuntimeError" in row["detail"]


def test_the_real_lanes_read_their_own_tables_and_default_to_off(db_session):
    for lane in rh.LANES:  # every lane's own-newest query runs against the real schema
        assert lane.newest(db_session) == (None, None)
    row = rh.check_run_health(db_session, NOW, read_runs=lambda: ({}, True))
    assert row["ok"] is True and row["level"] == "info" and row["detail"].count("switched off") == 3
