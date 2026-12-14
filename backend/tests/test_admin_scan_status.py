"""Admin > Jobs, "15:45 scheduled scan": the owner-only, read-only summary of the day's legacy scan.

It reads only what already exists: the scan record (`.last_scan.json`, heartbeat.read_last_scan) and the
last-run records in Redis (job_runs.read_runs). Nothing here writes, and the scan job itself is unchanged.
"""

from __future__ import annotations

from datetime import date

import pytest

from swing_trade_ml.api.v1.endpoints import jobs as jobs_endpoint
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.session import User

URL = "/api/v1/admin/jobs/scan"
OWNER = {"X-API-Key": "test-api-key"}
TODAY = date(2026, 12, 14)

KEYS = {"current_session", "runs_available", "scheduled", "latest", "latest_run"}
SCHEDULED_KEYS = {
    "last_started_at",
    "last_finished_at",
    "last_status",
    "last_error_kind",
    "last_missed_at",
    "running_since",
    "ran_for_session",
    "missed_for_session",
}
LATEST_KEYS = {
    "target_session",
    "is_current",
    "trigger",
    "status",
    "recorded_at",
    "attempts",
    "prices_ready",
    "required_count",
    "arrived_count",
    "missing_count",
    "stocks_checked",
    "signals_generated",
    "skipped_stale_count",
    "error_count",
    "reason",
}
LATEST_RUN_KEYS = {"trigger", "job_id", "last_started_at", "last_status", "last_error_kind"}

# A finished scan record, as workers/jobs.py::_scan_session writes it (15:45 IST = 10:15 UTC).
COMPLETE = {
    "ts": "2026-12-14T15:47:10+05:30",
    "status": "complete",
    "target_session": "2026-12-14",
    "trigger": "scheduled",
    "attempts": 1,
    "prices_ready": True,
    "required_count": 52,
    "arrived_count": 52,
    "missing_count": 0,
    "missing_symbols": [],
    "waiting_reason": None,
    "strategies_run": 2,
    "instruments_evaluated": 104,
    "signals_generated": 3,
    "buys": 1,
    "exits": 0,
    "executed": 1,
    "errors": 0,
    "skipped_stale": ["ml_swing/ABC: newest bar is 2026-12-11"],
    "skipped_stale_count": 1,
    "blocked": [],
    "followups": {"brain_nightly": "done"},
}

SCHEDULED_OK = {
    "job_id": "signal_scan",
    "last_started_at": "2026-12-14T10:15:00+00:00",
    "last_finished_at": "2026-12-14T10:17:10+00:00",
    "last_duration_s": 130.0,
    "last_status": "ok",
    "last_error_kind": None,
    "running_since": None,
}


def _as(db, username: str, role: str) -> dict[str, str]:
    user = User(username=username, hashed_password="x", is_active=True, role=role, plan="free")
    db.add(user)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id, 'tv': 0})}"}


@pytest.fixture
def setup(monkeypatch):
    def _set(record, runs=None, *, available=True, session=TODAY):
        monkeypatch.setattr(jobs_endpoint.scan_readiness, "target_session", lambda now: session)
        monkeypatch.setattr(jobs_endpoint.heartbeat, "read_last_scan", lambda: record)
        monkeypatch.setattr(jobs_endpoint.job_runs, "read_runs", lambda: (runs or {}, available))

    return _set


def _get(client) -> dict:
    r = client.get(URL, headers=OWNER)
    assert r.status_code == 200
    return r.json()


def test_owner_gets_todays_completed_scheduled_scan(client, setup):
    setup(COMPLETE, {"signal_scan": SCHEDULED_OK})
    body = _get(client)
    assert set(body) == KEYS
    assert body["current_session"] == "2026-12-14" and body["runs_available"] is True
    sched = body["scheduled"]
    assert set(sched) == SCHEDULED_KEYS
    assert sched["last_started_at"] == "2026-12-14T10:15:00+00:00" and sched["last_status"] == "ok"
    assert sched["ran_for_session"] is True and sched["missed_for_session"] is False
    latest = body["latest"]
    assert set(latest) == LATEST_KEYS
    assert latest["is_current"] is True
    assert latest["trigger"] == "scheduled" and latest["status"] == "complete"
    assert latest["recorded_at"] == "2026-12-14T15:47:10+05:30"
    assert latest["prices_ready"] is True
    assert latest["required_count"] == 52 and latest["arrived_count"] == 52 and latest["missing_count"] == 0
    assert (latest["stocks_checked"], latest["signals_generated"]) == (104, 3)
    assert (latest["skipped_stale_count"], latest["error_count"]) == (1, 0)
    assert latest["reason"] is None
    # The scheduled run produced the latest result, so there is no separate run to show.
    assert body["latest_run"] is None


def test_yesterdays_result_is_not_shown_as_todays(client, setup):
    yesterday = {**COMPLETE, "target_session": "2026-12-11", "ts": "2026-12-11T15:47:10+05:30"}
    run = {**SCHEDULED_OK, "last_started_at": "2026-12-11T10:15:00+00:00"}
    setup(yesterday, {"signal_scan": run})
    body = _get(client)
    assert body["latest"]["is_current"] is False and body["latest"]["target_session"] == "2026-12-11"
    assert body["scheduled"]["ran_for_session"] is False


def test_before_the_close_yesterdays_scan_is_still_the_current_one(client, setup):
    # Before 15:40 IST the session the app expects is the previous trading day, so its scan is current.
    yesterday = {**COMPLETE, "target_session": "2026-12-11"}
    run = {**SCHEDULED_OK, "last_started_at": "2026-12-11T10:15:00+00:00"}
    setup(yesterday, {"signal_scan": run}, session=date(2026, 12, 11))
    body = _get(client)
    assert body["latest"]["is_current"] is True and body["scheduled"]["ran_for_session"] is True


def test_missed_scheduled_run_then_successful_retry_is_shown_separately(client, setup):
    retried = {**COMPLETE, "trigger": "retry", "attempts": 2, "ts": "2026-12-14T16:02:00+05:30"}
    runs = {
        # 15:45 run never started today (worker busy / down); the last real start was Friday's.
        "signal_scan": {
            **SCHEDULED_OK,
            "last_started_at": "2026-12-11T10:15:00+00:00",
            "last_missed_at": "2026-12-14T10:15:00+00:00",
        },
        "scan_retry": {
            "job_id": "scan_retry",
            "last_started_at": "2026-12-14T10:30:00+00:00",
            "last_status": "ok",
            "last_error_kind": None,
        },
    }
    setup(retried, runs)
    body = _get(client)
    assert body["scheduled"]["ran_for_session"] is False
    assert body["scheduled"]["missed_for_session"] is True
    assert body["latest"]["trigger"] == "retry" and body["latest"]["status"] == "complete"
    assert body["latest_run"] == {
        "trigger": "retry",
        "job_id": "scan_retry",
        "last_started_at": "2026-12-14T10:30:00+00:00",
        "last_status": "ok",
        "last_error_kind": None,
    }


@pytest.mark.parametrize("trigger,job_id", [("recovery", "scan_recovery"), ("manual", None)])
def test_recovery_and_manual_runs_are_named(client, setup, trigger, job_id):
    runs = {"signal_scan": SCHEDULED_OK, "scan_recovery": {"job_id": "scan_recovery", "last_status": "ok"}}
    setup({**COMPLETE, "trigger": trigger}, runs)
    run = _get(client)["latest_run"]
    assert set(run) == LATEST_RUN_KEYS
    assert run["trigger"] == trigger and run["job_id"] == job_id
    if job_id is None:
        assert run["last_status"] is None and run["last_started_at"] is None


def test_waiting_for_prices_shows_readiness_and_reason(client, setup):
    waiting = {
        "ts": "2026-12-14T15:45:05+05:30",
        "status": "waiting",
        "target_session": "2026-12-14",
        "trigger": "scheduled",
        "attempts": 1,
        "prices_ready": False,
        "required_count": 52,
        "arrived_count": 40,
        "missing_count": 12,
        "missing_symbols": ["ABC"],
        "waiting_reason": "12 of 52 stocks do not have the 14 Dec price yet",
        "instruments_evaluated": 0,
        "signals_generated": 0,
        "errors": 0,
    }
    setup(waiting, {"signal_scan": SCHEDULED_OK})
    latest = _get(client)["latest"]
    assert latest["status"] == "waiting" and latest["prices_ready"] is False
    assert (latest["required_count"], latest["arrived_count"], latest["missing_count"]) == (52, 40, 12)
    assert latest["reason"] == "12 of 52 stocks do not have the 14 Dec price yet"
    assert latest["stocks_checked"] == 0
    # A field the record does not carry comes back null, never a guessed zero.
    assert latest["skipped_stale_count"] is None


def test_scan_that_raised_shows_failed_run_and_error_kind(client, setup):
    # The job raised mid-scan: the listener marks the run failed; the file is left at `running`.
    stuck = {**COMPLETE, "status": "running", "instruments_evaluated": 0, "errors": 0}
    runs = {"signal_scan": {**SCHEDULED_OK, "last_status": "failed", "last_error_kind": "OperationalError"}}
    setup(stuck, runs)
    body = _get(client)
    assert body["scheduled"]["last_status"] == "failed"
    assert body["scheduled"]["last_error_kind"] == "OperationalError"
    assert body["latest"]["status"] == "running"


def test_gave_up_and_error_count_are_passed_on(client, setup):
    gave_up = {
        **COMPLETE,
        "status": "gave_up",
        "trigger": "retry",
        "prices_ready": False,
        "waiting_reason": "prices did not arrive by 17:00 IST",
        "errors": 0,
    }
    setup(gave_up, {"signal_scan": SCHEDULED_OK, "scan_retry": {"last_status": "ok"}})
    latest = _get(client)["latest"]
    assert latest["status"] == "gave_up" and latest["reason"] == "prices did not arrive by 17:00 IST"
    setup({**COMPLETE, "status": "partial", "errors": 4}, {"signal_scan": SCHEDULED_OK})
    assert _get(client)["latest"]["error_count"] == 4


def test_no_record_and_no_runs(client, setup):
    setup(None, {})
    body = _get(client)
    assert body["latest"] is None and body["latest_run"] is None
    assert body["scheduled"]["last_started_at"] is None
    assert body["scheduled"]["ran_for_session"] is False and body["scheduled"]["missed_for_session"] is False


def test_redis_down_still_shows_the_scan_record(client, setup):
    setup(COMPLETE, {}, available=False)
    body = _get(client)
    assert body["runs_available"] is False
    assert body["latest"]["status"] == "complete"
    assert body["scheduled"]["last_status"] is None


def test_malformed_fields_come_back_null_and_extra_fields_never_leak(client, setup):
    bad = {
        **COMPLETE,
        "instruments_evaluated": "lots",
        "errors": True,
        "attempts": None,
        "skipped_stale": ["ml_swing/ABC: token=SECRET123"],
        "blocked": [{"rule": "x", "reason": "cash SECRET123"}],
        "error": "token=SECRET123",
    }
    runs = {"signal_scan": {**SCHEDULED_OK, "last_started_at": "not a time", "message": "SECRET123"}}
    setup(bad, runs)
    r = client.get(URL, headers=OWNER)
    assert r.status_code == 200
    assert "SECRET123" not in r.text
    latest = r.json()["latest"]
    assert latest["stocks_checked"] is None and latest["error_count"] is None and latest["attempts"] is None
    assert r.json()["scheduled"]["ran_for_session"] is False


def test_a_record_that_is_not_a_dict_is_treated_as_none(client, setup):
    setup(["not", "a", "record"], {"signal_scan": "garbage"})
    body = _get(client)
    assert body["latest"] is None and body["scheduled"]["last_status"] is None


@pytest.mark.parametrize("role", ["member", "tester"])
def test_non_owner_is_refused(client, db_session, setup, role):
    setup(COMPLETE, {"signal_scan": SCHEDULED_OK})
    assert client.get(URL, headers=_as(db_session, f"scan-{role}", role)).status_code == 403


def test_no_credentials_is_refused(client, setup):
    setup(COMPLETE)
    assert client.get(URL).status_code == 401
