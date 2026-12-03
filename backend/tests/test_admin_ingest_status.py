"""Admin > Jobs, "Today's prices" (#357): the owner-only view of the last price-download report. Read only."""

from __future__ import annotations

import pytest

from swing_trade_ml.api.v1.endpoints import jobs as jobs_endpoint
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.session import User
from swing_trade_ml.services.ingest_report import REASON_TEXT, next_step

URL = "/api/v1/admin/jobs/ingest"

RECORD = {
    "target_session": "2026-11-13",
    "ts": "2026-11-13T16:10:00+05:30",
    "trigger": "retry",
    "attempts": 2,
    "eligible_count": 52,
    "fetched": 49,
    "current": 0,
    "failed": [
        {"symbol": "ABC", "reason": "session_expired"},
        {"symbol": "XYZ", "reason": "session_expired"},
        {"symbol": "QRS", "reason": "not_published"},
    ],
    "last_full_success_ts": "2026-11-12T15:42:00+05:30",
    "alert_sent_at": "2026-11-13T16:10:05+05:30",
    "stocks": [
        {"symbol": "ABC", "status": "failed", "reason": "session_expired"},
        {"symbol": "DEF", "status": "fetched", "reason": None},
        {"symbol": "GHI", "status": "current", "reason": None},
    ],
}

KEYS = {
    "available",
    "target_session",
    "last_run_at",
    "trigger",
    "attempts",
    "eligible_count",
    "fetched",
    "current",
    "missing_count",
    "missing",
    "last_full_success_at",
    "alert_sent_at",
    "all_in",
    "current_session",
    "is_current",
    "stocks",
}


def _as(db, username: str, role: str) -> dict[str, str]:
    user = User(username=username, hashed_password="x", is_active=True, role=role, plan="free")
    db.add(user)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id, 'tv': 0})}"}


def _record(monkeypatch, record):
    monkeypatch.setattr(jobs_endpoint.heartbeat, "read_last_ingest", lambda: record)


def test_owner_gets_the_shaped_report(client, db_session, monkeypatch):
    _record(monkeypatch, RECORD)
    r = client.get(URL, headers=_as(db_session, "ingest-owner", "owner"))
    assert r.status_code == 200
    body = r.json()
    assert set(body) == KEYS
    assert body["available"] is True
    assert body["target_session"] == "2026-11-13"
    assert body["last_run_at"] == "2026-11-13T16:10:00+05:30"
    assert body["trigger"] == "retry" and body["attempts"] == 2
    assert (body["eligible_count"], body["fetched"], body["current"]) == (52, 49, 0)
    assert body["missing_count"] == 3
    assert body["all_in"] is False
    assert body["last_full_success_at"] == "2026-11-12T15:42:00+05:30"
    assert body["alert_sent_at"] == "2026-11-13T16:10:05+05:30"
    assert body["missing"][0] == {
        "symbol": "ABC",
        "reason": "session_expired",
        "reason_text": REASON_TEXT["session_expired"],
        "next_step": next_step("session_expired"),
    }
    assert [m["symbol"] for m in body["missing"]] == ["ABC", "XYZ", "QRS"]
    assert body["stocks"] == [
        {"symbol": "ABC", "status": "failed", "reason": "session_expired"},
        {"symbol": "DEF", "status": "fetched", "reason": None},
        {"symbol": "GHI", "status": "current", "reason": None},
    ]


def test_every_stock_in_means_all_in(client, monkeypatch):
    _record(monkeypatch, {**RECORD, "failed": [], "fetched": 52, "alert_sent_at": None})
    body = client.get(URL, headers={"X-API-Key": "test-api-key"}).json()
    assert body["all_in"] is True and body["missing_count"] == 0 and body["missing"] == []
    assert body["alert_sent_at"] is None


def test_no_record_yet_is_not_available(client, monkeypatch):
    _record(monkeypatch, None)
    body = client.get(URL, headers={"X-API-Key": "test-api-key"}).json()
    assert set(body) == KEYS
    assert body["available"] is False
    assert body["all_in"] is False
    assert body["missing"] == [] and body["missing_count"] == 0 and body["stocks"] == []
    assert body["is_current"] is False and body["current_session"]
    shaped = {"available", "all_in", "missing", "missing_count", "is_current", "current_session", "stocks"}
    for key in KEYS - shaped:
        assert body[key] is None, key


def test_unknown_reason_falls_back_to_unknown_text(client, monkeypatch):
    _record(monkeypatch, {**RECORD, "failed": [{"symbol": "ABC", "reason": "martian_weather"}]})
    body = client.get(URL, headers={"X-API-Key": "test-api-key"}).json()
    row = body["missing"][0]
    assert row["reason"] == "unknown"
    assert row["reason_text"] == REASON_TEXT["unknown"]
    assert row["next_step"] == next_step("unknown")


def test_extra_fields_in_the_record_are_never_passed_on(client, monkeypatch):
    leaky = {
        **RECORD,
        "error": "token=SECRET123",
        "failed": [{"symbol": "ABC", "reason": "provider_error", "message": "api_key=SECRET123"}],
    }
    _record(monkeypatch, leaky)
    r = client.get(URL, headers={"X-API-Key": "test-api-key"})
    assert "SECRET123" not in r.text
    assert set(r.json()) == KEYS
    assert set(r.json()["missing"][0]) == {"symbol", "reason", "reason_text", "next_step"}


def test_api_key_counts_as_owner(client, monkeypatch):
    _record(monkeypatch, None)
    assert client.get(URL, headers={"X-API-Key": "test-api-key"}).status_code == 200


@pytest.mark.parametrize("role", ["member", "tester"])
def test_non_owner_is_refused(client, db_session, monkeypatch, role):
    _record(monkeypatch, RECORD)
    assert client.get(URL, headers=_as(db_session, f"ingest-{role}", role)).status_code == 403


def test_no_credentials_is_refused(client, monkeypatch):
    _record(monkeypatch, RECORD)
    assert client.get(URL).status_code == 401


def test_a_record_for_the_current_session_is_current(client, monkeypatch):
    monkeypatch.setattr(
        jobs_endpoint.scan_readiness, "target_session", lambda now: __import__("datetime").date(2026, 11, 13)
    )
    _record(monkeypatch, RECORD)
    body = client.get(URL, headers={"X-API-Key": "test-api-key"}).json()
    assert body["is_current"] is True and body["current_session"] == "2026-11-13"


def test_an_older_days_record_is_not_shown_as_todays(client, monkeypatch):
    monkeypatch.setattr(
        jobs_endpoint.scan_readiness, "target_session", lambda now: __import__("datetime").date(2026, 11, 16)
    )
    _record(monkeypatch, RECORD)
    body = client.get(URL, headers={"X-API-Key": "test-api-key"}).json()
    assert body["is_current"] is False and body["current_session"] == "2026-11-16"
    assert body["target_session"] == "2026-11-13"


def test_each_stock_row_is_shaped_and_never_carries_error_text(client, monkeypatch):
    record = {
        **RECORD,
        "stocks": [
            {"symbol": "ABC", "status": "failed", "reason": "martian_weather", "message": "token=SECRET123"},
            {"symbol": "DEF", "status": "fetched", "reason": "token=SECRET123"},
            {"symbol": "GHI", "status": "exploded", "reason": None},
            "not a row",
        ],
    }
    _record(monkeypatch, record)
    r = client.get(URL, headers={"X-API-Key": "test-api-key"})
    assert "SECRET123" not in r.text
    assert r.json()["stocks"] == [
        {"symbol": "ABC", "status": "failed", "reason": "unknown"},
        {"symbol": "DEF", "status": "fetched", "reason": None},
    ]


def test_a_record_without_a_stock_list_gives_an_empty_list(client, monkeypatch):
    _record(monkeypatch, {k: v for k, v in RECORD.items() if k != "stocks"})
    assert client.get(URL, headers={"X-API-Key": "test-api-key"}).json()["stocks"] == []
