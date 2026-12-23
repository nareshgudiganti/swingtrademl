# ruff: noqa: E501 (long plain-English test text)
"""V2-M01-T09 S1: display-only agree / disagree / unknown for Kite close against NSE bhavcopy close.

Unknown by default: agreement is claimed only when both sides exist, are provably the same thing (same stock, EQ series,
no recorded split or bonus between the day and now that could put the sides on different price bases, no bar change after the
NSE row was stored) and are within the tolerance. Nothing here is stored, scored or fed to a decision.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import event, func, select

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.corporate_actions import CorporateAction
from swing_trade_ml.db.models.feeds import DailyDelivery, UpcomingEvent
from swing_trade_ml.db.models.market import Candle, CandleCorrection, Instrument
from swing_trade_ml.services import source_reconciliation as sr
from test_tenant_isolation import API, make_user

DAY = date(2026, 12, 15)
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=IST)
OWNER = {"X-API-Key": "test-api-key"}
_tokens = iter(range(975_000, 975_900))
TOL = sr.DEFAULT_TOLERANCE


def _ts(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=IST).astimezone(UTC)


def _stock(
    db,
    symbol: str,
    *,
    kite: float | None = 100.0,
    nse: float | None = 100.0,
    series: str = "EQ",
    day: date = DAY,
):
    inst = Instrument(instrument_token=next(_tokens), tradingsymbol=symbol, exchange="NSE", instrument_type="EQ",
                      is_active=True, is_watchlisted=True)  # fmt: skip
    db.add(inst)
    db.flush()
    if kite is not None:
        db.add(
            Candle(
                instrument_id=inst.id,
                interval="day",
                ts=_ts(day),
                open=kite,
                high=kite,
                low=kite,
                close=kite,
                volume=10,
            )
        )
    if nse is not None:
        db.add(DailyDelivery(symbol=symbol, series=series, trade_date=day, close_price=nse, traded_qty=10))
    db.flush()
    return inst


def _row(db, symbol: str, **kw):
    out = sr.build(db, DAY, NOW, **kw)
    (row,) = [r for r in out["rows"] if r["symbol"] == symbol]
    return row, out


# ------------------------------------------------------------------------------------------ the pure rule


def test_pure_agree_inside_the_tolerance_and_disagree_just_outside():
    assert sr.compare_close(100.0, 100.0)[0] == "agree"
    assert sr.compare_close(100.0, 100.0 * (1 + TOL * 0.99))[0] == "agree"
    assert sr.compare_close(100.0, 100.0 * (1 + TOL * 1.5))[0] == "disagree"
    assert sr.compare_close(100.0, 100.0 * (1 - TOL * 1.5))[0] == "disagree"


@pytest.mark.parametrize(
    "kite,nse",
    [(None, 100.0), (100.0, None), (None, None), (0.0, 100.0), (100.0, -1.0), (float("nan"), 100.0)],
)
def test_pure_a_missing_or_unusable_side_is_unknown_never_agree(kite, nse):
    state, code, reason, _ = sr.compare_close(kite, nse)
    assert state == "unknown" and code and reason


def test_pure_a_split_between_the_sides_makes_a_disagreement_unknown_but_not_an_agreement():
    assert sr.compare_close(50.0, 100.0, split_after_day=True)[:2] == ("unknown", "basis_may_differ")
    assert (
        sr.compare_close(100.0, 100.0, split_after_day=True)[0] == "agree"
    )  # equal values are the same basis


def test_pure_a_kite_bar_changed_after_the_nse_row_was_stored_is_unknown_when_they_differ():
    assert sr.compare_close(103.0, 100.0, kite_changed_after_nse=True)[:2] == (
        "unknown",
        "kite_changed_after_nse",
    )
    assert sr.compare_close(100.0, 100.0, kite_changed_after_nse=True)[0] == "agree"


def test_pure_only_a_non_eq_series_is_unknown():
    assert sr.compare_close(100.0, None, other_series_only=True)[:2] == ("unknown", "other_series_only")


# ------------------------------------------------------------------------------------------ against stored rows


def test_fixture_identical_close_agrees(db_session):
    _stock(db_session, "SRAGREE")
    row, out = _row(db_session, "SRAGREE")
    assert row["state"] == "agree" and row["diff_pct"] == 0.0 and out["counts"]["agree"] >= 1


def test_fixture_a_gap_outside_the_tolerance_disagrees_and_shows_both_values(db_session):
    _stock(db_session, "SRDIS", kite=100.0, nse=102.0)
    row, _ = _row(db_session, "SRDIS")
    assert (
        row["state"] == "disagree"
        and row["kite_close"] == 100.0
        and row["nse_close"] == 102.0
        and row["nse_stored_at"]
    )


def test_fixture_no_nse_row_is_unknown(db_session):
    _stock(db_session, "SRNONSE", nse=None)
    row, _ = _row(db_session, "SRNONSE")
    assert row["state"] == "unknown" and row["code"] == "no_nse_row"


def test_fixture_no_kite_bar_is_unknown(db_session):
    _stock(db_session, "SRNOKITE", kite=None)
    row, _ = _row(db_session, "SRNOKITE")
    assert row["state"] == "unknown" and row["code"] == "no_kite_bar"


def test_fixture_only_another_series_is_unknown(db_session):
    _stock(db_session, "SRBE", series="BE")
    row, _ = _row(db_session, "SRBE")
    assert row["state"] == "unknown" and row["code"] == "other_series_only"


def test_fixture_a_recorded_split_after_the_day_makes_a_disagreement_unknown(db_session):
    _stock(db_session, "SRSPLIT", kite=50.0, nse=100.0)
    db_session.add(
        UpcomingEvent(
            symbol="SRSPLIT",
            kind="corporate_action",
            event_date=DAY + timedelta(days=3),
            detail="Stock Split From Rs.10/- To Rs.5/-",
        )
    )
    db_session.flush()
    row, _ = _row(db_session, "SRSPLIT")
    assert (
        row["state"] == "unknown" and row["code"] == "basis_may_differ" and "split" in row["reason"].lower()
    )


def test_fixture_a_hand_entered_bonus_after_the_day_does_the_same(db_session):
    inst = _stock(db_session, "SRBONUS", kite=66.7, nse=100.0)
    db_session.add(CorporateAction(instrument_id=inst.id, symbol="SRBONUS", kind="bonus", ex_date=DAY + timedelta(days=2),
                                   ratio_numerator=1, ratio_denominator=2, status="VERIFIED"))  # fmt: skip
    db_session.flush()
    row, _ = _row(db_session, "SRBONUS")
    assert row["state"] == "unknown" and row["code"] == "basis_may_differ"


def test_fixture_a_split_with_matching_prices_still_agrees(db_session):
    _stock(db_session, "SRSPLITOK", kite=100.0, nse=100.0)
    db_session.add(
        UpcomingEvent(
            symbol="SRSPLITOK",
            kind="corporate_action",
            event_date=DAY + timedelta(days=3),
            detail="Stock Split From Rs.10/- To Rs.5/-",
        )
    )
    db_session.flush()
    assert _row(db_session, "SRSPLITOK")[0]["state"] == "agree"


def test_fixture_a_dividend_after_the_day_does_not_make_anything_unknown(db_session):
    _stock(db_session, "SRDIV", kite=100.0, nse=104.0)
    db_session.add(
        UpcomingEvent(
            symbol="SRDIV",
            kind="corporate_action",
            event_date=DAY + timedelta(days=3),
            detail="Dividend - Rs 5 per share",
        )
    )
    db_session.flush()
    assert _row(db_session, "SRDIV")[0]["state"] == "disagree"


def test_fixture_a_bar_corrected_after_the_nse_row_was_stored_is_flagged_and_unknown_when_they_differ(
    db_session,
):
    inst = _stock(db_session, "SRCORR", kite=103.0, nse=100.0)
    db_session.add(CandleCorrection(instrument_id=inst.id, interval="day", ts=_ts(DAY), old_open=100, old_high=100, old_low=100,
                                    old_close=100.0, old_volume=10, new_open=103, new_high=103, new_low=103, new_close=103.0,
                                    new_volume=10, corrected_at=datetime.now(UTC) + timedelta(minutes=5)))  # fmt: skip
    db_session.flush()
    row, _ = _row(db_session, "SRCORR")
    assert (
        row["state"] == "unknown"
        and row["code"] == "kite_changed_after_nse"
        and row["kite_changed_after_nse"] is True
    )


def test_fixture_a_revised_nse_file_is_ignored_today_and_the_check_shows_the_stored_value(db_session):
    """Pins the current first-write-wins loader (market_feeds._insert_ignoring_duplicates): a second, different row for
    the same stock, series and day cannot be stored, so the check can only ever see the first value."""
    from swing_trade_ml.services import market_feeds

    _stock(db_session, "SRFIRST", kite=100.0, nse=100.0)
    added = market_feeds._insert_ignoring_duplicates(
        db_session, DailyDelivery,
        [{"symbol": "SRFIRST", "series": "EQ", "trade_date": DAY, "close_price": 90.0}],
        ["symbol", "series", "trade_date"],
    )  # fmt: skip
    assert added == 0
    assert _row(db_session, "SRFIRST")[0]["nse_close"] == 100.0


def test_fixture_the_check_is_deterministic_and_adds_nothing(db_session):
    _stock(db_session, "SRREPLAY")
    first = sr.build(db_session, DAY, NOW)
    second = sr.build(db_session, DAY, NOW)
    assert first == second


def test_fixture_a_day_with_no_data_at_all_reports_nothing_not_agreement(db_session):
    out = sr.build(db_session, date(2026, 12, 13), NOW)  # a Sunday
    assert out["rows"] == [] and out["counts"] == {"agree": 0, "disagree": 0, "unknown": 0}
    assert "Not measured" in out["message"]


def test_other_facts_are_listed_as_not_measured(db_session):
    out = sr.build(db_session, DAY, NOW)
    text = " ".join(out["not_measured"]).lower()
    for word in ("volume", "flows", "surveillance"):
        assert word in text


def test_it_only_selects_and_changes_nothing(db_session):
    _stock(db_session, "SRRO")
    before = db_session.scalar(select(func.count()).select_from(DailyDelivery))
    kinds: list[str] = []
    engine = db_session.get_bind()

    def grab(conn, cursor, statement, *a):
        kinds.append(statement.lstrip().split(None, 1)[0].upper())

    event.listen(engine, "before_cursor_execute", grab)
    try:
        sr.build(db_session, DAY, NOW)
    finally:
        event.remove(engine, "before_cursor_execute", grab)
    assert kinds and set(kinds) == {"SELECT"}
    assert db_session.scalar(select(func.count()).select_from(DailyDelivery)) == before


# ------------------------------------------------------------------------------------------ the route


def test_the_route_is_owner_only_get_only_and_validates_the_day(client, db_session):
    _, member = make_user(db_session, "sr-member")
    url = f"{API}/ops/source-reconciliation"
    assert client.get(url, params={"day": DAY.isoformat()}, headers=member).status_code == 403
    ok = client.get(url, params={"day": DAY.isoformat()}, headers=OWNER)
    assert ok.status_code == 200 and ok.json()["session"] == DAY.isoformat()
    future = (datetime.now(IST).date() + timedelta(days=3)).isoformat()
    assert client.get(url, params={"day": future}, headers=OWNER).status_code == 400
    assert client.get(url, headers=OWNER).status_code == 422
    assert client.post(url, params={"day": DAY.isoformat()}, headers=OWNER).status_code == 405


def test_an_ops_service_key_cannot_read_it(client, db_session):
    from swing_trade_ml.services import service_keys

    key = service_keys.create_key(db_session, name="sr-ops", scope="read_ops", created_by="o")[1]
    r = client.get(
        f"{API}/ops/source-reconciliation", params={"day": DAY.isoformat()}, headers={"X-API-Key": key}
    )
    assert r.status_code == 403
