"""Display and status paths use the one freshness contract (core/bar_freshness.py; #353, #316, #228 G8/G9).

None of these touches the v1 scan, Brain M01 or anything else in the sealed trial.
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from swing_trade_ml.api.v1.endpoints.system import _plain_status
from swing_trade_ml.core import market_session as ms

IST = ZoneInfo("Asia/Kolkata")
HEADERS = {"X-API-Key": "test-api-key"}


def _status(now: datetime, latest: date | None):
    return _plain_status(
        broker_authenticated=True,
        scheduler_running=True,
        latest_candle_date=latest,
        last_scan_at=None,
        now_ist=now,
        calendar_warning=None,
    )


def test_status_at_four_pm_does_not_assume_todays_bar_has_arrived():
    level, msg = _status(datetime(2026, 12, 1, 16, 0, tzinfo=IST), date(2026, 11, 30))
    assert level == "ok"
    assert "hasn't updated" not in msg
    assert "01 Dec closing prices have not arrived yet" in msg


def test_status_warns_once_a_bar_is_overdue_at_the_next_open():
    level, msg = _status(datetime(2026, 12, 1, 9, 15, tzinfo=IST), date(2026, 11, 27))
    assert level == "warning" and "hasn't updated since 27 Nov" in msg


def test_status_on_a_weekend_waits_for_fridays_bar_without_calling_it_stale():
    level, msg = _status(datetime(2026, 11, 28, 11, 0, tzinfo=IST), date(2026, 11, 26))
    assert level == "ok" and "27 Nov closing prices have not arrived yet" in msg


def test_market_session_endpoint_sends_the_contract(client, monkeypatch):
    monkeypatch.setattr(ms, "_now", lambda: datetime(2026, 12, 1, 16, 0, tzinfo=IST))
    body = client.get("/api/v1/market/session", headers=HEADERS).json()
    fresh = body["bar_freshness"]
    assert fresh["status"] == "missing"  # empty test database
    assert fresh["expected_session"] == "2026-12-01"
    assert fresh["due_session"] == "2026-11-30"


def test_status_names_a_bar_from_a_session_still_trading():
    level, msg = _status(datetime(2026, 12, 1, 11, 0, tzinfo=IST), date(2026, 12, 1))
    assert level == "warning" and "still trading" in msg
