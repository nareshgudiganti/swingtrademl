# ruff: noqa: E501 (plain-English text)
"""V2-M01-T07 slice S1 (owner-approved 22 Dec 2026): a read-only report of the brain's universe on a past day and
how well the bars cover it. Fixture = the audit's dated universe (docs/ai/v2-tracker/audits/V2-M01-T07.md, section 5),
fictional stocks only. Nothing here reads production or writes anywhere but the test database.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest
from sqlalchemy import event

from brain_m18_fixtures import v1_strategy
from identity_fixtures import FAR_PAST
from swing_trade_ml.brain.universe import brain_universe
from swing_trade_ml.core import holidays as cal
from swing_trade_ml.core import market_session as ms
from swing_trade_ml.db.models.market import Candle, CandleArrival, Instrument, WatchlistSnapshot
from swing_trade_ml.services import candle_asof
from swing_trade_ml.services import universe_coverage as uc
from swing_trade_ml.services.identity import writer

F = uc.Finding
IST = ms.IST


def _sessions(n=10, start=date(2026, 11, 2)):
    out, d = [], start
    while len(out) < n:
        if ms.is_trading_day(d):
            out.append(d)
        d += timedelta(days=1)
    return out


S = [None, *_sessions()]  # S[1]..S[10]; S[0] unused so the names match the audit
BEFORE_S1 = ms.previous_trading_day(S[1])
_token = [982000]


def _inst(db, symbol, *, watch=False):
    _token[0] += 1
    inst = Instrument(
        instrument_token=_token[0], tradingsymbol=symbol, exchange="NSE", is_watchlisted=watch, is_active=True
    )
    db.add(inst)
    db.flush()
    return inst


def _bar(db, inst, day):
    db.add(
        Candle(
            instrument_id=inst.id,
            interval="day",
            ts=candle_asof.daily_bar_ts(day),
            open=10,
            high=11,
            low=9,
            close=10,
            volume=100,
        )
    )


def _arrival(db, inst, day, received_at):
    db.add(
        CandleArrival(
            instrument_id=inst.id, interval="day", ts=candle_asof.daily_bar_ts(day), received_at=received_at
        )
    )


def _at(day, hh, mm=0):
    return datetime.combine(day, time(hh, mm), tzinfo=IST)


@pytest.fixture()
def world(db_session):
    db = db_session
    alpha, bravo, charlie, delta, echo, foxtrot, latex, golf = (
        _inst(db, n, watch=True)
        for n in ("ALPHA", "BRAVO", "CHARLIE", "DELTA", "ECHO_NEW", "FOXTROT", "LATEX", "GOLF")
    )
    for s in S[1:]:
        for inst in (alpha, delta, echo, latex):
            if not (inst is delta and s == S[4]):
                _bar(db, inst, s)
    for s in S[1:6]:
        _bar(db, bravo, s)
    for s in S[6:]:
        _bar(db, charlie, s)
        _bar(db, golf, s)
    _bar(db, foxtrot, S[1])
    # LATEX: every bar arrives on its own evening, except S7's, which arrives on S8 at 10:00
    for s in S[1:]:
        _arrival(db, latex, s, _at(S[8], 10) if s == S[7] else _at(s, 18))
    # watchlist snapshots: S1, S2, S3, S5..S10 (S4 was never recorded)
    early = ("ALPHA", "BRAVO", "DELTA", "ECHO_OLD", "LATEX", "GOLF")
    late = ("ALPHA", "BRAVO", "CHARLIE", "DELTA", "ECHO_NEW", "LATEX", "GOLF")
    for i, s in enumerate(S[1:], start=1):
        if i == 4:
            continue
        for sym in early if i <= 5 else late:
            db.add(WatchlistSnapshot(snapshot_date=s, symbol=sym))
    # ECHO: one security, OLD until the day before S6, NEW from S6
    sid = writer.create_security(db, name="Echo Fixture Ltd")
    writer.set_symbol(db, sid, "ECHO_OLD", FAR_PAST)
    writer.set_symbol(db, sid, "ECHO_NEW", S[6])
    # FOXTROT is named only by an active version 1 strategy
    strat = v1_strategy(db, name="uc-v1")
    strat.symbols = ["FOXTROT"]
    db.flush()
    return db


def stock(report, symbol):
    return next((s for s in report.stocks if s.symbol == symbol), None)


def day_report(db, n, **kw):
    return uc.universe_coverage(db, S[n], **kw)


# --- the universe is the brain's own ----------------------------------------------------------------------
@pytest.mark.parametrize("n", range(1, 11))
def test_the_universe_is_exactly_what_the_brain_uses(world, n):
    assert day_report(world, n).universe == brain_universe(world, as_of=S[n])


def test_the_report_lists_the_universe_and_nothing_it_invented(world):
    r = day_report(world, 3)
    assert {s.symbol for s in r.stocks if s.in_universe} == set(r.universe)


# --- each stock of the audit's fixture -----------------------------------------------------------------------------
def test_alpha_is_clean_every_day(world):
    for n in range(1, 11):
        a = stock(day_report(world, n), "ALPHA")
        assert a.findings == () and a.first_bar == S[1] and a.last_bar == S[n] and a.missing_sessions == ()


def test_bravo_stays_in_the_universe_after_its_bars_stop_and_says_so(world):
    r5, r10 = day_report(world, 5), day_report(world, 10)
    assert stock(r5, "BRAVO").findings == ()
    b = stock(r10, "BRAVO")
    assert "BRAVO" in r10.universe and b.last_bar == S[5] and b.findings == (F.NO_BARS_AFTER,)
    assert b.missing_sessions == ()  # the tail is a stop, not a run of gaps


def test_charlie_is_not_in_the_universe_before_it_is_watched_and_is_clean_after(world):
    assert "CHARLIE" not in day_report(world, 5).universe
    c = stock(day_report(world, 6), "CHARLIE")
    assert c.first_bar == S[6] and c.findings == ()


def test_golf_is_watched_before_its_first_bar_and_says_so(world):
    g = stock(day_report(world, 3), "GOLF")
    assert g.in_snapshot and g.first_bar is None and g.findings == (F.NOT_YET_TRADING,)
    assert stock(day_report(world, 6), "GOLF").findings == ()


def test_delta_misses_one_session_and_only_that_one(world):
    assert stock(day_report(world, 3), "DELTA").missing_sessions == ()
    d = stock(day_report(world, 10), "DELTA")
    assert d.missing_sessions == (S[4],) and d.findings == (F.MISSING_SESSION,)
    others = [s for s in day_report(world, 10).stocks if s.symbol != "DELTA"]
    assert all(F.MISSING_SESSION not in s.findings for s in others)


def test_echo_old_is_missing_from_the_universe_but_the_report_names_it_and_its_new_symbol(world):
    r = day_report(world, 3)
    assert "ECHO_OLD" not in r.universe  # what the brain does today: reported, not repaired
    e = stock(r, "ECHO_OLD")
    assert e.in_snapshot and not e.in_universe
    assert set(e.findings) == {F.SYMBOL_NOT_FOUND, F.SYMBOL_RENAMED}
    assert any("ECHO_NEW" in d for d in e.details)
    assert "ECHO_NEW" in day_report(world, 6).universe
    assert stock(day_report(world, 6), "ECHO_NEW").findings == ()


def test_without_identity_history_a_missing_symbol_is_only_not_found(db_session):
    db = db_session
    db.add(WatchlistSnapshot(snapshot_date=S[1], symbol="NOSUCH"))
    db.flush()
    assert stock(uc.universe_coverage(db, S[1]), "NOSUCH").findings == (F.SYMBOL_NOT_FOUND,)  # never a guess


def test_foxtrot_comes_only_from_todays_strategy_list_and_is_flagged(world):
    r = day_report(world, 3)
    f = stock(r, "FOXTROT")
    assert "FOXTROT" in r.universe and not f.in_snapshot and F.STRATEGY_ONLY in f.findings
    assert all(F.STRATEGY_ONLY not in s.findings for s in r.stocks if s.symbol != "FOXTROT")


# --- late bars, known-at -----------------------------------------------------------------------------------------------
def test_a_bar_that_arrived_after_the_asked_time_is_late_and_hidden(world):
    r = day_report(world, 7)  # asked at the end of S7; the S7 bar arrived on S8 at 10:00
    x = stock(r, "LATEX")
    assert x.late_sessions == (S[7],) and F.BAR_KNOWN_LATE in x.findings
    assert x.last_bar == S[6]  # the late bar stays hidden
    assert F.NO_BARS_AFTER not in x.findings and x.missing_sessions == ()  # late is not a stop or a gap


def test_the_same_bar_is_known_once_it_has_arrived(world):
    assert stock(day_report(world, 8), "LATEX").findings == ()
    again = uc.universe_coverage(world, S[7], known_at=_at(S[8], 12))
    assert stock(again, "LATEX").findings == () and stock(again, "LATEX").last_bar == S[7]


def test_the_bulk_arrival_read_agrees_with_candle_asof(world):
    inst = world.query(Instrument).filter_by(tradingsymbol="LATEX").one()
    got = uc.arrival_times(world, [inst.id], S[1], S[10])
    for s in S[1:]:
        assert got.get((inst.id, s)) == candle_asof.bar_known_at(
            world, inst.id, "day", candle_asof.daily_bar_ts(s)
        )


def test_a_bar_stamped_at_ist_midnight_belongs_to_its_ist_session(world):
    assert candle_asof.daily_bar_ts(S[1]).date() == S[1] - timedelta(days=1)  # 18:30 UTC the day before
    a = stock(day_report(world, 1), "ALPHA")
    assert a.first_bar == S[1] and a.last_bar == S[1]


# --- the report itself -------------------------------------------------------------------------------------------------------
def test_a_missing_snapshot_reuses_the_older_one_and_says_how_old(world):
    r = day_report(world, 4)
    assert r.snapshot_date == S[3] and r.snapshot_age_sessions == 1 and F.SNAPSHOT_OLD in r.findings
    r5 = day_report(world, 5)
    assert r5.snapshot_date == S[5] and r5.snapshot_age_sessions == 0 and F.SNAPSHOT_OLD not in r5.findings


def test_a_day_before_any_snapshot_says_no_universe_recorded(world):
    r = uc.universe_coverage(world, BEFORE_S1)
    assert F.NO_UNIVERSE_RECORDED in r.findings and r.snapshot_date is None
    assert r.universe == brain_universe(world, as_of=BEFORE_S1)


def test_an_unconfirmed_holiday_year_is_flagged_and_a_confirmed_one_is_not(world, monkeypatch):
    assert F.CALENDAR_UNCONFIRMED in day_report(world, 5).findings
    year = S[5].year
    monkeypatch.setitem(
        cal.CALENDAR_YEARS, year, cal.CalendarYear(cal.CONFIRMED, "NSE circular", "t", date(2026, 12, 22))
    )
    assert F.CALENDAR_UNCONFIRMED not in day_report(world, 5).findings


def test_a_window_that_spans_a_year_end_is_flagged_if_either_year_is_unconfirmed(db_session, monkeypatch):
    # day in Jan 2027, window back into Dec 2026: 2027 confirmed, 2026 not -> still flagged (the old check read only day.year)
    monkeypatch.setitem(cal.CALENDAR_YEARS, 2027, cal.CalendarYear(cal.CONFIRMED, "NSE circular", "t", date(2026, 12, 22)))
    day = date(2027, 1, 5)
    r = uc.universe_coverage(db_session, day)
    assert r.sessions[0].year == 2026 and day.year == 2027
    assert F.CALENDAR_UNCONFIRMED in r.findings
    monkeypatch.setitem(cal.CALENDAR_YEARS, 2026, cal.CalendarYear(cal.CONFIRMED, "NSE circular", "t", date(2026, 12, 22)))
    assert F.CALENDAR_UNCONFIRMED not in uc.universe_coverage(db_session, day).findings


def test_a_listed_holiday_inside_the_window_is_not_a_missing_session(db_session):
    day = date(2026, 12, 29)  # 25 Dec (a listed holiday) falls inside the window
    sessions = uc.session_window(day)
    holiday = date(2026, 12, 25)
    assert holiday not in sessions and not ms.is_trading_day(holiday) and sessions[0] < holiday < sessions[-1]
    inst = _inst(db_session, "HOLIDAYCO", watch=True)
    for s in sessions:
        _bar(db_session, inst, s)
    db_session.add(WatchlistSnapshot(snapshot_date=sessions[0], symbol="HOLIDAYCO"))
    db_session.flush()
    x = stock(uc.universe_coverage(db_session, day), "HOLIDAYCO")
    assert x is not None and x.in_universe
    assert x.missing_sessions == () and F.MISSING_SESSION not in x.findings


def test_a_bar_not_yet_due_at_the_asked_time_is_not_reported_as_the_prices_stopping(world):
    # BRAVO's last bar is S5. Asking about S6 as known at the end of S5: S6 has not closed yet, so nothing has stopped.
    early = uc.universe_coverage(world, S[6], known_at=_at(S[5], 23))
    assert F.NO_BARS_AFTER not in stock(early, "BRAVO").findings
    # asked at the end of S6 the S6 bar is due and absent: now it is reported
    assert F.NO_BARS_AFTER in stock(uc.universe_coverage(world, S[6]), "BRAVO").findings


def test_a_non_trading_day_is_read_as_the_last_trading_day_before_it(world):
    sat = S[5] + timedelta(days=(5 - S[5].weekday()) % 7 or 7)
    assert not ms.is_trading_day(sat)
    r = uc.universe_coverage(world, sat)
    assert r.sessions[-1] == ms.previous_trading_day(sat)


def test_the_window_covers_the_asked_number_of_sessions(world):
    r = day_report(world, 10, window_sessions=4)
    assert r.sessions == tuple(S[7:11])
    assert len(uc.universe_coverage_window(world, S[3], S[6])) == 4  # one report per trading day


# --- no look-ahead, read-only, isolation ------------------------------------------------------------------------------------------
def test_nothing_known_only_after_the_day_changes_the_answer(world):
    before = day_report(world, 5)
    world.add(WatchlistSnapshot(snapshot_date=S[9], symbol="FOXTROT"))  # a later snapshot
    inst = world.query(Instrument).filter_by(tradingsymbol="BRAVO").one()
    _bar(world, inst, S[8])  # a later bar
    world.flush()
    assert day_report(world, 5) == before


def test_the_report_writes_nothing_and_repeats_itself(world):
    seen: list[str] = []

    def spy(conn, cursor, statement, parameters, context, executemany):
        seen.append(statement)

    conn = world.get_bind()
    event.listen(conn, "before_cursor_execute", spy)
    try:
        a = [uc.universe_coverage(world, S[n]) for n in (1, 5, 10)]
        b = [uc.universe_coverage(world, S[n]) for n in (1, 5, 10)]
    finally:
        event.remove(conn, "before_cursor_execute", spy)
    assert seen and a == b
    assert not [
        s
        for s in seen
        if s.lstrip().split(None, 1)[0].upper() in {"INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER"}
    ]


def test_every_finding_has_plain_words():
    assert set(uc.FINDING_TEXT) == set(F)
    assert all(t.strip() and not t.isupper() for t in uc.FINDING_TEXT.values())


def test_nothing_else_in_the_app_imports_universe_coverage():
    src = Path(uc.__file__).resolve().parents[1]
    me = Path(uc.__file__).resolve()
    users = [
        str(p.relative_to(src))
        for p in src.rglob("*.py")
        if p.resolve() != me and "universe_coverage" in p.read_text(encoding="utf-8", errors="ignore")
    ]
    # V2-M01-T06: the stock profile's research context (services/stock_profile_provenance.py) is the one reader
    users = [u for u in users if Path(u).as_posix() != "services/stock_profile_provenance.py"]
    assert users == []


def test_the_service_uses_no_writer():
    text = Path(uc.__file__).read_text(encoding="utf-8")
    for banned in (".commit(", ".flush(", ".add(", "session.begin", "insert(", "update(", "delete("):
        assert banned not in text, banned
