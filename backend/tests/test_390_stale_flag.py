# ruff: noqa: E501 (long lines in test code)
"""#390 M2: every intelligence record carries a `stale` flag from its age; the collection names each stock's symbol
valid today (`current_symbol`) so a screen can link a row on the day of a rename. Fictional stocks only.

Stale rule (stated once, tested here): a record is stale when MORE trading sessions than its own horizon have
passed between its session and the last closed session, i.e. its window is over. A 15-day record is live for 15
sessions, a 5-day one for 5."""

from __future__ import annotations

from datetime import date, datetime

import pytest

import test_s4_stock_intelligence as s4
from swing_trade_ml.core.market_session import IST, next_trading_day, trading_days_between
from swing_trade_ml.services import stock_intelligence as si
from swing_trade_ml.services.identity import writer

D3 = s4.D3  # Wed 18 Nov: the newest record session in the S4 fixtures
SAME_DAY = s4.NOW  # 18 Nov 17:00: the record is from the last closed session
LATER = datetime(2026, 12, 4, 17, 0, tzinfo=IST)  # Fri 4 Dec, after the close


@pytest.fixture()
def models(db_session):
    return s4._models(db_session)


def _latest(got_stock, h):
    return got_stock["horizons"][str(h)]["latest"]


def test_a_record_from_the_last_closed_session_is_not_stale(db_session, models):
    _, sid = s4._ficto(db_session, models)
    stock = si.collection(db_session, now=SAME_DAY, include_research=True, security_ids=[sid])["stocks"][0]
    for h in (5, 10, 15):
        assert _latest(stock, h)["stale"] is False and _latest(stock, h)["age_sessions"] == 0


def test_each_horizon_is_stale_only_after_its_own_window(db_session, models):
    _, sid = s4._ficto(db_session, models)
    gap = trading_days_between(D3, date(2026, 12, 4))
    assert 10 < gap <= 15  # the fixture dates give 12 sessions
    stock = si.collection(db_session, now=LATER, include_research=True, security_ids=[sid])["stocks"][0]
    assert _latest(stock, 5)["stale"] is True and _latest(stock, 10)["stale"] is True
    assert _latest(stock, 15)["stale"] is False and _latest(stock, 15)["age_sessions"] == gap


def test_the_boundary_is_exactly_the_horizon(db_session, models):
    _, sid = s4._ficto(db_session, models, horizons=(5,))
    day = D3
    for _ in range(5):  # five sessions later: still inside the 5-day window
        day = next_trading_day(day)
    five = datetime(day.year, day.month, day.day, 17, 0, tzinfo=IST)
    six_day = next_trading_day(day)
    six = datetime(six_day.year, six_day.month, six_day.day, 17, 0, tzinfo=IST)
    assert trading_days_between(D3, day) == 5
    row5 = si.collection(db_session, now=five, include_research=True, security_ids=[sid])["stocks"][0]
    row6 = si.collection(db_session, now=six, include_research=True, security_ids=[sid])["stocks"][0]
    assert _latest(row5, 5)["stale"] is False and _latest(row6, 5)["stale"] is True


def test_the_detail_and_its_history_carry_the_flag_too(db_session, models):
    _, sid = s4._ficto(db_session, models)
    got = si.detail(db_session, sid, now=LATER, include_research=True)
    block = got["horizons"]["5"]
    assert block["latest"]["stale"] is True
    assert all("stale" in item and "age_sessions" in item for item in block["record_history"])
    assert got["horizons"]["15"]["latest"]["stale"] is False


def test_the_collection_names_the_symbol_valid_today_beside_the_one_of_the_last_closed_session(
    db_session, models
):
    inst, sid = s4._ficto(db_session, models)
    old = inst.tradingsymbol
    rename_day = date(2026, 12, 7)  # Monday: the first session under the new symbol
    writer.set_symbol(db_session, sid, "RENAMEDSTALE", rename_day)
    morning = datetime(2026, 12, 7, 10, 0, tzinfo=IST)  # last closed session is Fri 4 Dec
    row = si.collection(db_session, now=morning, include_research=True, security_ids=[sid])["stocks"][0]
    assert row["identity"]["symbol"] == old and row["identity"]["current_symbol"] == "RENAMEDSTALE"
    detail = si.detail(db_session, sid, now=morning, include_research=True)
    assert detail["identity"]["symbol"] == "RENAMEDSTALE" == detail["identity"]["current_symbol"]


def test_a_plain_stock_has_the_same_symbol_both_ways(db_session, models):
    inst, sid = s4._ficto(db_session, models)
    row = si.collection(db_session, now=SAME_DAY, include_research=True, security_ids=[sid])["stocks"][0]
    assert row["identity"]["symbol"] == row["identity"]["current_symbol"] == inst.tradingsymbol


def test_the_extra_name_costs_no_extra_statements_per_stock(db_session, models):
    _, a = s4._ficto(db_session, models)
    _, b = s4._ficto(db_session, models)
    with s4._Counter(db_session) as two:
        si.collection(db_session, now=SAME_DAY, include_research=True, security_ids=[a, b])
    more = [s4._ficto(db_session, models)[1] for _ in range(10)]
    with s4._Counter(db_session) as twelve:
        si.collection(db_session, now=SAME_DAY, include_research=True, security_ids=[a, b, *more])
    assert twelve.n == two.n


def test_nothing_is_written(db_session, models):
    _, sid = s4._ficto(db_session, models)
    before = s4._counts(db_session)
    si.collection(db_session, now=LATER, include_research=True, security_ids=[sid])
    si.detail(db_session, sid, now=LATER, include_research=True)
    assert s4._counts(db_session) == before
