"""Admin > Jobs, "Today's scan" (R03): owner-only, read-only summary that tells the scheduled 15:45 run from
retries, start-up recovery and manual runs. Built from the scan record + the signal_scan last-run record."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from swing_trade_ml.api.v1.endpoints import jobs as jobs_endpoint
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.session import User
from swing_trade_ml.services import scan_summary

URL = "/api/v1/admin/jobs/scan"
NOW = datetime(2026, 12, 14, 11, 0, tzinfo=UTC)  # 16:30 IST on Mon 14 Dec
SESSION = "2026-12-14"

KEYS = {
    "available", "today", "current_session", "is_current", "runs_available", "scheduled", "target_session",
    "status", "produced_by", "attempts", "last_run_at", "prices_ready", "waiting_reason", "required_count",
    "arrived_count", "instruments_evaluated", "skipped_stale_count", "skipped_stale", "errors",
    "signals_generated",
}  # fmt: skip

RAN_1545 = {"signal_scan": {"last_started_at": "2026-12-14T10:15:00+00:00", "last_status": "ok"}}


def _rec(**over):
    base = {
        "ts": "2026-12-14T16:20:00+05:30",
        "trigger": "scheduled",
        "attempts": 1,
        "status": "complete",
        "target_session": SESSION,
        "prices_ready": True,
        "required_count": 220,
        "arrived_count": 220,
        "instruments_evaluated": 214,
        "skipped_stale_count": 6,
        "skipped_stale": ["A", "B"],
        "errors": 0,
        "signals_generated": 3,
        "blocked": [{"rule": "x", "count": 1, "reason": "account has 9 positions and Rs 5,00,000"}],
    }
    return {**base, **over}


def _build(record, runs=None):
    return scan_summary.build(record, runs if runs is not None else RAN_1545, True, NOW, SESSION)


def test_no_record_says_nothing_recorded_and_still_reports_the_scheduled_job():
    out = _build(None)
    assert out["available"] is False
    assert out["is_current"] is False
    assert out["scheduled"]["ran_today"] is True
    assert set(out) == KEYS


def test_nothing_ran_today():
    out = _build(None, {})
    assert out["scheduled"] == {"ran_today": False, "started_at": None, "status": None, "error_kind": None}


def test_scheduled_run_from_an_earlier_day_is_not_today():
    runs = {"signal_scan": {"last_started_at": "2026-12-12T10:15:00+00:00", "last_status": "ok"}}
    assert _build(None, runs)["scheduled"]["ran_today"] is False


def test_today_scheduled_done():
    out = _build(_rec())
    assert out["is_current"] is True
    assert out["produced_by"] == "scheduled"
    assert out["status"] == "complete"
    assert out["scheduled"]["ran_today"] is True
    assert (out["instruments_evaluated"], out["skipped_stale_count"], out["errors"]) == (214, 6, 0)


def test_scheduled_waited_then_retry_done():
    out = _build(_rec(trigger="retry", attempts=3))
    assert out["produced_by"] == "retry"
    assert out["attempts"] == 3
    assert out["scheduled"]["ran_today"] is True


def test_manual_run_with_no_scheduled_run():
    out = _build(_rec(trigger="manual", attempts=1), {})
    assert out["produced_by"] == "manual"
    assert out["scheduled"]["ran_today"] is False


def test_recovery_trigger_is_kept():
    assert _build(_rec(trigger="recovery"))["produced_by"] == "recovery"


def test_gave_up_with_reason():
    out = _build(
        _rec(status="gave_up", prices_ready=False, waiting_reason="12 of 220 stocks have no price for 14 Dec")
    )
    assert out["status"] == "gave_up"
    assert out["waiting_reason"] == "12 of 220 stocks have no price for 14 Dec"
    assert out["prices_ready"] is False


def test_record_from_an_older_session_is_not_current():
    out = _build(_rec(target_session="2026-12-11"))
    assert out["is_current"] is False
    assert out["target_session"] == "2026-12-11"


def test_skipped_list_is_capped_and_errors_are_a_count_only():
    out = _build(_rec(skipped_stale=[f"S{i}" for i in range(80)], skipped_stale_count=80, errors=2))
    assert len(out["skipped_stale"]) == 50
    assert out["skipped_stale_count"] == 80
    assert out["errors"] == 2


def test_a_list_of_error_messages_is_not_passed_on():
    assert _build(_rec(errors=["secret boom"]))["errors"] is None


def test_blocked_sentences_are_never_included():
    assert "blocked" not in _build(_rec())
    assert "account has" not in str(_build(_rec()))


def test_unknown_trigger_and_status_are_not_trusted():
    out = _build(_rec(trigger="weird", status="weird"))
    assert out["produced_by"] is None
    assert out["status"] == "unknown"


def test_failed_scheduled_job_keeps_only_the_error_kind():
    runs = {"signal_scan": {"last_started_at": "2026-12-14T10:15:00+00:00", "last_status": "failed",
                            "last_error_kind": "OperationalError"}}  # fmt: skip
    s = _build(None, runs)["scheduled"]
    assert (s["status"], s["error_kind"]) == ("failed", "OperationalError")


# ---------------------------------------------------------------- the route -------------------------


def _as(db, username: str, role: str) -> dict[str, str]:
    user = User(username=username, hashed_password="x", is_active=True, role=role, plan="free")
    db.add(user)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id, 'tv': 0})}"}


@pytest.fixture
def stub(monkeypatch):
    monkeypatch.setattr(jobs_endpoint.heartbeat, "read_last_scan", lambda: _rec(target_session="2026-12-11"))
    monkeypatch.setattr(jobs_endpoint.job_runs, "read_runs", lambda: (RAN_1545, True))


def test_owner_gets_the_summary(client, db_session, stub):
    r = client.get(URL, headers=_as(db_session, "scan-owner", "owner"))
    assert r.status_code == 200
    assert set(r.json()) == KEYS
    assert r.json()["target_session"] == "2026-12-11"


@pytest.mark.parametrize("role", ["member", "tester"])
def test_other_roles_are_refused(client, db_session, stub, role):
    assert client.get(URL, headers=_as(db_session, f"scan-{role}", role)).status_code == 403


def test_no_login_is_refused(client, stub):
    assert client.get(URL).status_code in (401, 403)
