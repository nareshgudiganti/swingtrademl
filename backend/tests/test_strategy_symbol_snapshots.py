"""V2-M01-T07 slice S3: a dated record of what version 1's strategies scan, so a replay of a past day does
not use today's lists (audit finding U1). Fictional stocks only; the database is the test database.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from unittest.mock import MagicMock

import pytest
from sqlalchemy import select

from brain_m18_fixtures import brain_strategy, v1_strategy
from swing_trade_ml.brain.reader import DatedReader
from swing_trade_ml.brain.universe import _strategy_scan_symbols, brain_universe
from swing_trade_ml.core import market_session as ms
from swing_trade_ml.db.models.market import Instrument, WatchlistSnapshot
from swing_trade_ml.db.models.strategy_symbols import StrategySymbolSnapshot
from swing_trade_ml.services import strategy_symbol_snapshots as snaps
from swing_trade_ml.services import universe_coverage as uc
from swing_trade_ml.services.universe_eligibility import stock_eligibility, universe_eligibility

IST = ms.IST
F = uc.Finding
S3 = date(2026, 11, 4)  # a Wednesday
BEFORE = date(2026, 11, 3)
AFTER = date(2026, 11, 9)
_token = [983000]


def _at(day, hh=17):
    return datetime.combine(day, time(hh), tzinfo=IST)


def _inst(db, symbol, *, watch=False):
    _token[0] += 1
    inst = Instrument(
        instrument_token=_token[0], tradingsymbol=symbol, exchange="NSE", is_watchlisted=watch, is_active=True
    )
    db.add(inst)
    db.flush()
    return inst


def _strategy(db, symbols, name="s3-v1", **kw):
    s = v1_strategy(db, name=name, **kw)
    s.symbols = symbols
    db.flush()
    return s


@pytest.fixture()
def foxtrot(db_session):
    """The record is taken on S3 while the strategy scans HOTEL; then the strategy is changed to FOXTROT."""
    db = db_session
    _inst(db, "ALPHA", watch=True)
    _inst(db, "HOTEL")
    _inst(db, "FOXTROT")
    db.add(WatchlistSnapshot(snapshot_date=S3, symbol="ALPHA"))
    strat = _strategy(db, ["hotel"])
    assert snaps.record_strategy_symbols(db, now=_at(S3)) is True
    strat.symbols = ["FOXTROT"]
    db.flush()
    return db


# --- the replay -----------------------------------------------------------------------------------
def test_a_replay_uses_the_list_recorded_for_that_day_not_todays(foxtrot):
    assert brain_universe(foxtrot, as_of=S3) == ("ALPHA", "HOTEL")
    assert "FOXTROT" not in DatedReader(foxtrot, as_of=_at(S3, 16), live=False).universe()


def test_a_later_day_without_its_own_record_uses_the_newest_earlier_one(foxtrot):
    assert set(brain_universe(foxtrot, as_of=AFTER)) == {"ALPHA", "HOTEL"}


def test_before_the_record_starts_a_replay_still_uses_todays_list(foxtrot):
    assert snaps.strategy_symbols_as_of(foxtrot, BEFORE) is None
    assert brain_universe(foxtrot, as_of=BEFORE) == ("FOXTROT",)  # as before this change (hindsight)


def test_the_live_universe_does_not_read_the_record(foxtrot):
    assert brain_universe(foxtrot) == ("ALPHA", "FOXTROT")
    assert DatedReader(foxtrot, as_of=_at(S3), live=True).universe() == ("ALPHA", "FOXTROT")


def test_a_record_dated_after_the_replay_day_is_never_used(foxtrot):
    before = brain_universe(foxtrot, as_of=S3)
    assert snaps.record_strategy_symbols(foxtrot, now=_at(AFTER)) is True  # records FOXTROT, later
    assert brain_universe(foxtrot, as_of=S3) == before
    assert (
        brain_universe(foxtrot, as_of=BEFORE) == ("FOXTROT",)
        and snaps.strategy_record_date(foxtrot, BEFORE) is None
    )
    assert set(brain_universe(foxtrot, as_of=AFTER)) == {"ALPHA", "FOXTROT"}


def test_a_recorded_day_with_no_strategy_stocks_stays_empty(db_session):
    db = db_session
    _inst(db, "HOTEL")
    assert snaps.record_strategy_symbols(db, now=_at(S3)) is True
    _strategy(db, ["HOTEL"])
    assert snaps.strategy_symbols_as_of(db, S3) == ()  # recorded and empty is not "not recorded"
    assert brain_universe(db, as_of=S3) == ()


# --- the record -----------------------------------------------------------------------------------
def test_the_record_holds_each_counted_strategys_list_and_matches_the_universe_rule(db_session):
    db = db_session
    a = _strategy(db, ["hotel", "india"], name="s3-a")
    _strategy(db, ["india"], name="s3-b")
    off = _strategy(db, ["OFFCO"], name="s3-off")
    off.is_active = False
    _strategy(db, ["ADVCO"], name="s3-adv", execution_mode="advisory")
    brain_strategy(db, name="s3-brain", symbols=["SELFCO"])
    db.flush()
    snaps.record_strategy_symbols(db, now=_at(S3))
    row = db.execute(select(StrategySymbolSnapshot)).scalar_one()
    assert [(e["name"], e["symbols"]) for e in row.strategies] == [
        ("s3-a", ["HOTEL", "INDIA"]),
        ("s3-b", ["INDIA"]),
    ]
    assert row.strategies[0]["id"] == a.id
    assert snaps.strategy_symbols_as_of(db, S3) == _strategy_scan_symbols(db) == ("HOTEL", "INDIA")


def test_the_first_record_of_a_day_wins(foxtrot):
    assert snaps.record_strategy_symbols(foxtrot, now=_at(S3, 23)) is False
    assert snaps.strategy_symbols_as_of(foxtrot, S3) == ("HOTEL",)
    assert len(foxtrot.execute(select(StrategySymbolSnapshot)).all()) == 1


def test_the_record_is_dated_by_the_ist_day(db_session):
    utc_evening = datetime.fromisoformat("2026-11-03T20:00:00+00:00")  # 01:30 IST on the 4th
    snaps.record_strategy_symbols(db_session, now=utc_evening)
    assert snaps.strategy_record_date(db_session, S3) == S3
    assert snaps.strategy_record_date(db_session, S3 - timedelta(days=1)) is None


# --- the nightly ----------------------------------------------------------------------------------
@contextmanager
def _fake_scope():
    yield MagicMock()


def _nightly(monkeypatch, record, kind="nightly"):
    from swing_trade_ml.brain import service as brain_service
    from swing_trade_ml.workers import jobs

    done: list[str] = []
    reported: list[str] = []
    monkeypatch.setattr(jobs, "session_scope", _fake_scope)
    monkeypatch.setattr(snaps, "record_strategy_symbols", record)
    monkeypatch.setattr(brain_service, "run_brain", lambda db, kind, book: (done.append(kind), "rid"))
    monkeypatch.setattr(jobs, "job_brain_strategy", lambda: done.append("strategy"))
    monkeypatch.setattr(jobs, "_report_error", lambda what, exc: reported.append(what))
    jobs._run_brain_job(kind)
    return done, reported


def test_only_the_nightly_run_records_the_lists(monkeypatch):
    record = MagicMock()
    _nightly(monkeypatch, record, "intraday")
    record.assert_not_called()
    _nightly(monkeypatch, record)
    record.assert_called_once()


def test_a_failed_record_is_reported_and_the_nightly_carries_on(monkeypatch):
    done, reported = _nightly(monkeypatch, MagicMock(side_effect=RuntimeError("table missing")))
    assert done == ["nightly", "strategy"]
    assert reported == ["brain nightly strategy symbol record"]


# --- the reports that describe the universe -------------------------------------------------------
def test_the_coverage_report_says_which_days_the_record_covers(foxtrot):
    covered = uc.universe_coverage(foxtrot, S3)
    assert covered.strategy_record_date == S3
    assert (
        F.STRATEGY_SYMBOLS_AS_OF_TODAY not in covered.findings
        and F.STRATEGY_RECORD_OLD not in covered.findings
    )
    hotel = next(s for s in covered.stocks if s.symbol == "HOTEL")
    assert hotel.findings.count(F.STRATEGY_RECORDED) == 1 and F.STRATEGY_ONLY not in hotel.findings

    later = uc.universe_coverage(foxtrot, AFTER)
    assert later.strategy_record_date == S3 and F.STRATEGY_RECORD_OLD in later.findings

    before = uc.universe_coverage(foxtrot, BEFORE)
    assert before.strategy_record_date is None and F.STRATEGY_SYMBOLS_AS_OF_TODAY in before.findings
    fox = next(s for s in before.stocks if s.symbol == "FOXTROT")
    assert F.STRATEGY_ONLY in fox.findings and F.STRATEGY_RECORDED not in fox.findings


def test_the_single_stock_read_uses_the_record_too(foxtrot):
    iid = foxtrot.query(Instrument).filter_by(tradingsymbol="HOTEL").one().id
    view = uc.stock_coverage(foxtrot, "HOTEL", S3, instrument_ids=[iid])
    assert view.strategy_record_date == S3 and view.stock.in_universe
    assert F.STRATEGY_RECORDED in view.stock.findings


def test_a_replays_eligibility_follows_the_recorded_list(foxtrot):
    got = universe_eligibility(foxtrot, _at(S3, 16), live=False)
    assert [s.symbol for s in got.stocks] == ["ALPHA", "HOTEL"]  # FOXTROT was not followed then
    assert stock_eligibility(foxtrot, _at(S3, 16), "FOXTROT", live=False) is None
