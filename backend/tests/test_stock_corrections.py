# ruff: noqa: E501 (plain-English test text)
"""V2-M01-T05 slice 2: the owner's stock profile says a price bar was CHANGED after we stored it.

Display only, owner only (owner decisions 21 Dec 2026: members get nothing new; window 20 trading sessions;
"none on record" when there are none; known-at = the request time). It reads `candle_corrections` through the one
shared row builder of the admin Candle log. Fictional SCOR* stocks only.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from sqlalchemy import event

from swing_trade_ml.core.market_session import IST, previous_trading_day
from swing_trade_ml.db.models.market import CandleCorrection, Instrument
from swing_trade_ml.services import admin_candle_log as acl
from swing_trade_ml.services import stock_intelligence as si
from test_item7_profile_checks import NOW, SESSION, _owner, _stock
from test_s4_stock_intelligence import _plant_member


def _fix(db, inst, bar_day: date, corrected_at: datetime, old=100.0, new=101.5, *, old_vol=10, new_vol=12):
    db.add(
        CandleCorrection(
            instrument_id=inst.id, interval="day", ts=datetime(bar_day.year, bar_day.month, bar_day.day, tzinfo=IST),
            old_open=1, old_high=1, old_low=1, old_close=old, old_volume=old_vol,
            new_open=1, new_high=1, new_low=1, new_close=new, new_volume=new_vol, corrected_at=corrected_at,
        )
    )
    db.flush()


def _corr(db, sid, now=NOW):
    return si.detail(db, sid, now=now, include_research=True)["data_checks"].get("corrections")


def _window(session: date, n: int = 20) -> list[date]:
    days = [session]
    while len(days) < n:
        days.append(previous_trading_day(days[-1]))
    return days  # newest first


def test_no_changed_bar_says_none_on_record_not_none(db_session):
    _, sid = _stock(db_session, "SCORNONE")
    assert _corr(db_session, sid) == {"state": "none_on_record", "count": 0}


def test_one_change_is_listed_with_the_bar_day_and_the_record_time_in_india_time(db_session):
    inst, sid = _stock(db_session, "SCORONE")
    _fix(db_session, inst, SESSION, datetime(2026, 11, 26, 3, 0, tzinfo=UTC))  # 08:30 IST on the 26th
    got = _corr(db_session, sid)
    assert got["state"] == "changed" and got["count"] == 1
    item = got["items"][0]
    assert got["newest"] == item
    assert item["day"] == "2026-11-25" and item["corrected_at"].startswith("2026-11-26T08:30")
    assert (item["old_close"], item["new_close"], item["close_change_pct"]) == (100.0, 101.5, 0.015)
    assert (item["old_volume"], item["new_volume"]) == (10, 12)
    assert "id" not in item and "symbol" not in item


def test_known_at_a_change_recorded_after_the_request_time_never_shows(db_session):
    inst, sid = _stock(db_session, "SCORLATE")
    _fix(db_session, inst, SESSION, NOW + timedelta(hours=1))  # recorded one hour after this request's now
    assert _corr(db_session, sid, now=NOW) == {"state": "none_on_record", "count": 0}
    later = _corr(db_session, sid, now=NOW + timedelta(hours=2))  # a later request sees the same row
    assert later["state"] == "changed" and later["count"] == 1
    # the boundary itself is known: recorded exactly at the request time
    assert _corr(db_session, sid, now=NOW + timedelta(hours=1))["count"] == 1


def test_event_date_a_bar_dated_after_the_profile_session_never_shows(db_session):
    inst, sid = _stock(db_session, "SCOREVENT")
    _fix(db_session, inst, SESSION + timedelta(days=1), NOW - timedelta(hours=1))  # a bar for the next day
    assert _corr(db_session, sid) == {"state": "none_on_record", "count": 0}


def test_the_window_is_20_sessions_counted_with_the_trading_clock_across_a_holiday(db_session):
    days = _window(SESSION)
    assert len(days) == 20
    assert date(2026, 11, 24) not in days  # a listed holiday is not a session
    inst, sid = _stock(db_session, "SCORBORD")
    oldest_in = days[-1]
    first_out = previous_trading_day(oldest_in)
    _fix(db_session, inst, first_out, NOW - timedelta(hours=1))
    assert _corr(db_session, sid) == {"state": "none_on_record", "count": 0}
    _fix(db_session, inst, oldest_in, NOW - timedelta(hours=2))
    got = _corr(db_session, sid)
    assert got["count"] == 1 and got["items"][0]["day"] == oldest_in.isoformat()


def test_other_stocks_and_other_listings_are_not_mixed_in(db_session):
    _, sid = _stock(db_session, "SCORMINE")
    other, _ = _stock(db_session, "SCOROTHER")
    bse = Instrument(instrument_token=985911, tradingsymbol="SCORMINE", exchange="BSE", is_active=True)
    db_session.add(bse)
    db_session.flush()
    _fix(db_session, other, SESSION, NOW - timedelta(hours=1))
    _fix(db_session, bse, SESSION, NOW - timedelta(hours=1))
    assert _corr(db_session, sid) == {"state": "none_on_record", "count": 0}


def test_more_than_three_changes_report_the_true_count_and_three_newest_first(db_session):
    inst, sid = _stock(db_session, "SCORMANY")
    days = _window(SESSION)
    for i in range(5):  # recorded at 1h, 2h, ... before the request; the newest is i == 0
        _fix(db_session, inst, days[i], NOW - timedelta(hours=i + 1), new=101.0 + i)
    got = _corr(db_session, sid)
    assert got["count"] == 5 and len(got["items"]) == 3
    assert [i["day"] for i in got["items"]] == [days[0].isoformat(), days[1].isoformat(), days[2].isoformat()]
    assert got["newest"] == got["items"][0]


def test_a_read_that_fails_is_none_and_the_profile_survives(db_session, monkeypatch):
    _, sid = _stock(db_session, "SCORBROKE")

    def boom(*_a, **_k):
        raise RuntimeError("private detail that must not reach the screen")

    monkeypatch.setattr(acl, "stock_corrections", boom)
    detail = _owner(db_session, sid)
    assert detail["data_checks"]["corrections"] is None
    assert detail["data_checks"]["eligibility"]["status"] == "eligible"
    assert "private detail" not in str(detail) and "horizons" in detail


def test_a_member_never_gets_the_line(db_session):
    inst, sid = _stock(db_session, "SCORMEM")
    _fix(db_session, inst, SESSION, NOW - timedelta(hours=1))
    plain = si.detail(db_session, sid, now=NOW, include_research=False)
    assert "data_checks" not in plain
    flagged = si.detail(db_session, sid, now=NOW, include_research=False, include_data_checks=True)
    assert flagged["data_checks"]["audience"] == "member"
    assert "corrections" not in flagged["data_checks"]


def test_a_member_token_gets_no_corrections_over_http(client, db_session):
    inst, sid = _stock(db_session, "SCORHTTP")
    _fix(db_session, inst, SESSION, datetime.now(UTC) - timedelta(minutes=5))
    pro = _plant_member(db_session, "scor-pro", "pro")
    r = client.get(f"/api/v1/ml/stock-intelligence/{sid}", headers=pro)
    assert r.status_code == 200
    assert "corrections" not in r.text and "changed after we stored" not in r.text


def test_the_brain_never_calls_the_display_only_code():
    brain = Path(__file__).resolve().parents[1] / "src" / "swing_trade_ml" / "brain"
    text = "\n".join(p.read_text(encoding="utf-8") for p in brain.rglob("*.py"))
    assert "stock_corrections" not in text and "corrections_for" not in text


def test_the_admin_row_builder_is_shared_and_keeps_the_admin_wording(db_session):
    inst, _ = _stock(db_session, "SCORROW")
    _fix(db_session, inst, SESSION, datetime(2026, 11, 26, 3, 0, tzinfo=UTC), old=0.0, new=5.0)
    c = db_session.query(CandleCorrection).filter_by(instrument_id=inst.id).one()
    row = acl.correction_row(c, "SCORROW")
    assert row == {
        "id": c.id, "symbol": "SCORROW", "day": "2026-11-25", "corrected_at": "2026-11-26T08:30:00+05:30",
        "old_close": 0.0, "new_close": 5.0, "close_change_pct": None, "old_volume": 10, "new_volume": 12,
    }


def test_the_query_count_does_not_depend_on_the_number_of_changes(db_session):
    inst, sid = _stock(db_session, "SCORQ")
    days = _window(SESSION)
    statements: list[str] = []

    def count(conn, cursor, statement, *_a):
        if "candle_corrections" in statement and statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", count)
    try:
        _corr(db_session, sid)
        zero = len(statements)
        for i in range(6):
            _fix(db_session, inst, days[i], NOW - timedelta(hours=i + 1))
        statements.clear()  # the inserts above are not reads
        _corr(db_session, sid)
        many = len(statements)
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert zero == many == 2  # one count, one bounded list; the same for none and for many
