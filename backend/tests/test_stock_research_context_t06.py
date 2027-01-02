# ruff: noqa: E501 (plain-English test text)
"""V2-M01-T06 (owner-approved 23 Dec 2026): the stock profile read (`stock_intelligence.detail`, the #390 single read
contract) carries a `research_context` block: dated identity, provenance, historical-data coverage and quality
metadata, composed from the existing read paths. Point in time (everything bounded by the profile's session and known
by the request time), explicit missing states, and the access boundary of the profile as it is today. Fictional data.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from sqlalchemy import event

from identity_fixtures import seed_renamed_stock
from swing_trade_ml.core.market_session import IST, previous_trading_day
from swing_trade_ml.db.models.brain import BrainRun
from swing_trade_ml.db.models.market import Candle, CandleArrival, WatchlistSnapshot
from swing_trade_ml.services import candle_asof, universe_coverage
from swing_trade_ml.services import stock_intelligence as si
from test_item7_profile_checks import NOW, SESSION, _stock

OWNER, MEMBER_CHECKS, MEMBER = "owner", "member_checks", "member"


def ctx(db, sid, role=OWNER, now=NOW):
    out = si.detail(
        db, sid, now=now, include_research=role == OWNER, include_data_checks=role in (OWNER, MEMBER_CHECKS)
    )
    return out["research_context"], out


def _run(db, *, run_id="t06-run", manifest=None, at=None):
    at = at or datetime.combine(SESSION, time(15, 50), tzinfo=IST)
    db.add(
        BrainRun(
            id=run_id, kind="nightly", as_of=at, book="paper", live=True, started_at=at, finished_at=at,
            status="done", banner_mode="NORMAL", banner_headline="All clear",
            context={"data_manifest": manifest if manifest is not None else {}, "sectors": []},
        )
    )  # fmt: skip
    db.flush()


def _arrive(db, inst, day, received_at):
    db.add(
        CandleArrival(
            instrument_id=inst.id, interval="day", ts=candle_asof.daily_bar_ts(day), received_at=received_at
        )
    )
    db.flush()


# --- the block exists, and the profile keeps what it had ------------------------------------------------------
def test_the_profile_gains_one_key_and_loses_nothing(db_session):
    _, sid = _stock(db_session, "T06KEYS")
    after = si.detail(db_session, sid, now=NOW, include_research=True)
    assert "research_context" in after
    without = {k for k in after if k != "research_context"}
    assert {
        "identity",
        "context",
        "horizons",
        "data_checks",
        "corporate_actions",
        "flows",
        "states",
    } <= without


# --- identity: dated, rename-safe ------------------------------------------------------------------------------------
def test_the_symbol_on_the_session_and_the_current_symbol_are_both_named(db_session):
    r = seed_renamed_stock(
        db_session, renamed_on=date(2026, 11, 26)
    )  # new symbol from the morning of the profile
    block, _ = ctx(db_session, r.security_id)
    ident = block["identity"]
    assert ident["security_id"] == r.security_id
    assert ident["symbol_on_as_of"] == r.old_symbol and ident["current_symbol"] == r.new_symbol
    assert ident["renamed_since_as_of"] is True


def test_a_stock_that_was_not_renamed_says_so(db_session):
    _, sid = _stock(db_session, "T06SAME")
    ident = ctx(db_session, sid)[0]["identity"]
    assert (
        ident["symbol_on_as_of"] == ident["current_symbol"] == "T06SAME"
        and ident["renamed_since_as_of"] is False
    )


def test_prices_stored_under_the_old_symbols_instrument_still_count_after_a_rename(db_session):
    r = seed_renamed_stock(db_session, renamed_on=date(2026, 11, 26))
    from test_universe_eligibility import _bars

    _bars(db_session, r.instrument, SESSION, n=12)
    db_session.flush()
    hist = ctx(db_session, r.security_id)[0]["history"]
    assert (
        hist["state"] == "available" and hist["last_bar"] == SESSION.isoformat()
    )  # found through the security id, not the symbol


# --- provenance ---------------------------------------------------------------------------------------------------------
def test_the_price_source_and_basis_are_stated_and_the_latest_bar_arrival_is_known_or_unknown(db_session):
    inst, sid = _stock(db_session, "T06PROV")
    first = ctx(db_session, sid)[0]["provenance"]
    assert (first["price_source"], first["price_basis"]) == ("kite_historical", "as_traded")
    assert first["latest_bar"]["state"] == "arrival_unknown"  # a legacy bar: never "known since forever"
    assert (
        first["latest_bar"]["bar_date"] == SESSION.isoformat() and first["latest_bar"]["received_at"] is None
    )
    _arrive(db_session, inst, SESSION, datetime.combine(SESSION, time(16, 5), tzinfo=IST))
    known = ctx(db_session, sid)[0]["provenance"]["latest_bar"]
    assert known["state"] == "known" and known["received_at"].startswith("2026-11-25T16:05")


def test_a_stock_with_no_bar_says_no_bar(db_session):
    _, sid = _stock(db_session, "T06NOBAR", bars=False)
    block, _ = ctx(db_session, sid)
    assert block["provenance"]["latest_bar"] == {"state": "no_bar", "bar_date": None, "received_at": None}
    assert block["history"]["state"] == "no_bars"


def test_the_run_the_context_came_from_is_named_with_its_manifest_version(db_session):
    _, sid = _stock(db_session, "T06RUN")
    assert ctx(db_session, sid)[0]["provenance"]["run"] == {"state": "no_run"}
    _run(db_session, manifest={"manifest_version": 2, "price_basis": "as_traded"})
    run = ctx(db_session, sid)[0]["provenance"]["run"]
    assert run["state"] == "available" and run["run_id"] == "t06-run" and run["manifest_version"] == 2


# --- historical data coverage: known-at, no look-ahead --------------------------------------------------------------------
def test_a_bar_that_reached_us_after_the_request_is_late_and_hidden(db_session):
    inst, sid = _stock(db_session, "T06LATE")
    _arrive(
        db_session, inst, SESSION, NOW + timedelta(hours=3)
    )  # the session's bar arrives after this request
    block, _ = ctx(db_session, sid)
    hist = block["history"]
    assert hist["late_sessions"] == [SESSION.isoformat()]
    assert hist["last_bar"] == previous_trading_day(SESSION).isoformat()  # the late bar stays hidden
    assert block["provenance"]["latest_bar"]["bar_date"] == previous_trading_day(SESSION).isoformat()
    later, _ = ctx(db_session, sid, now=NOW + timedelta(hours=4))
    assert later["history"]["late_sessions"] == [] and later["history"]["last_bar"] == SESSION.isoformat()


def test_a_missing_session_is_named_and_a_later_bar_never_shows(db_session):
    inst, sid = _stock(db_session, "T06GAP")
    gap = previous_trading_day(SESSION)
    db_session.query(Candle).filter(
        Candle.instrument_id == inst.id, Candle.ts == candle_asof.daily_bar_ts(gap)
    ).delete()
    db_session.add(  # a bar for the NEXT day: after the profile's session, so it must not appear
        Candle(instrument_id=inst.id, interval="day", ts=candle_asof.daily_bar_ts(SESSION + timedelta(days=1)),
               open=1, high=2, low=1, close=1, volume=1)
    )  # fmt: skip
    db_session.flush()
    hist = ctx(db_session, sid)[0]["history"]
    assert hist["missing_sessions"] == [gap.isoformat()]
    assert hist["last_bar"] == SESSION.isoformat()
    assert [f["code"] for f in hist["findings"]] == ["MISSING_SESSION"]


def test_quality_is_the_profiles_own_data_check_not_a_second_read(db_session):
    _, sid = _stock(db_session, "T06QUAL")
    block, out = ctx(db_session, sid)
    q = out["data_checks"]["data_quality"]
    assert block["quality"] == {
        "state": "available",
        "score": q["score"],
        "fresh": q["fresh"],
        "last_bar_date": q["last_bar_date"],
    }


# --- the owner-only facts --------------------------------------------------------------------------------------------------
def test_the_owner_sees_the_watchlist_snapshot_and_the_runs_universe(db_session):
    _, sid = _stock(db_session, "T06OWN")
    block, _ = ctx(db_session, sid)
    wl = block["watchlist"]
    assert (
        wl["in_snapshot"] is True
        and wl["snapshot_date"] == SESSION.isoformat()
        and wl["snapshot_age_sessions"] == 0
    )
    assert block["run_universe"] == {"state": "no_run", "contains": None, "count": None}
    _run(db_session, manifest={"manifest_version": 2})
    assert (
        ctx(db_session, sid)[0]["run_universe"]["state"] == "not_recorded"
    )  # a run before the symbols were recorded
    db_session.query(BrainRun).delete()
    _run(
        db_session,
        manifest={
            "universe_symbols": {
                "count": 2,
                "sha256": "x",
                "symbols": ["T06OWN", "OTHER"],
                "truncated": False,
            }
        },
    )
    got = ctx(db_session, sid)[0]["run_universe"]
    assert got == {"state": "recorded", "contains": True, "count": 2}


def test_a_run_that_kept_only_a_count_cannot_say_whether_the_stock_was_in_it(db_session):
    _, sid = _stock(db_session, "T06BIG")
    _run(
        db_session,
        manifest={"universe_symbols": {"count": 900, "sha256": "x", "symbols": None, "truncated": True}},
    )
    assert ctx(db_session, sid)[0]["run_universe"] == {"state": "count_only", "contains": None, "count": 900}


def test_a_snapshot_dated_after_the_session_is_ignored(db_session):
    _, sid = _stock(db_session, "T06SNAP", watch=False)
    db_session.add(WatchlistSnapshot(snapshot_date=SESSION + timedelta(days=1), symbol="T06SNAP"))
    db_session.flush()
    wl = ctx(db_session, sid)[0]["watchlist"]
    assert wl["in_snapshot"] is False and wl["snapshot_date"] is None


# --- who sees what: the profile's own boundary -------------------------------------------------------------------------------
def test_a_member_gets_identity_and_provenance_only(db_session):
    _, sid = _stock(db_session, "T06MEM")
    block, _ = ctx(db_session, sid, MEMBER)
    assert set(block) == {"as_of_session", "known_at", "identity", "provenance", "limitations"}
    assert set(block["provenance"]) == {"price_source", "price_basis", "latest_bar"}  # no run id, no manifest


def test_a_member_with_the_data_checks_flag_gets_history_and_quality_but_never_the_owners_facts(db_session):
    _, sid = _stock(db_session, "T06FLAG")
    strat = __import__("brain_m18_fixtures").v1_strategy(db_session, name="t06-s")
    strat.symbols = ["T06FLAG"]
    db_session.flush()
    block, _ = ctx(db_session, sid, MEMBER_CHECKS)
    assert {"history", "quality"} <= set(block) and not ({"watchlist", "run_universe"} & set(block))
    codes = {f["code"] for f in block["history"]["findings"]}
    assert codes <= {
        "NOT_YET_TRADING",
        "NO_BARS_AFTER",
        "MISSING_SESSION",
        "BAR_KNOWN_LATE",
    }  # price facts only
    text = repr(block)
    assert "STRATEGY_ONLY" not in text and "strategy" not in text.lower() and "watchlist" not in text.lower()


# --- explicit unavailable, read-only, bounded ------------------------------------------------------------------------------------
def test_a_part_that_cannot_be_read_is_not_available_and_the_profile_survives(db_session, monkeypatch):
    _, sid = _stock(db_session, "T06FAIL")

    def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(universe_coverage, "stock_coverage", boom)
    block, out = ctx(db_session, sid)
    assert block["history"] == {"state": "not_available"} and block["watchlist"] is None
    assert block["identity"]["security_id"] == sid and "data_checks" in out  # the rest is intact


def test_the_block_writes_nothing_and_asks_a_bounded_number_of_questions(db_session):
    _, sid = _stock(db_session, "T06READ")
    engine = db_session.get_bind()
    seen: list[str] = []
    listener = lambda conn, cur, statement, *a, **k: seen.append(statement)  # noqa: E731
    event.listen(engine, "before_cursor_execute", listener)
    try:
        before = len(seen)
        si.detail(db_session, sid, now=NOW, include_research=True)
        total = len(seen) - before
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    assert not [
        s
        for s in seen
        if s.lstrip().split(None, 1)[0].upper() in {"INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER"}
    ]
    assert total < 120  # a generous ceiling: the block adds a fixed handful, never one per bar or per session


# --- universe_coverage.stock_coverage, read directly ------------------------------------------------------------------
def test_stock_coverage_gives_the_bar_facts_of_a_stock_outside_the_universe(db_session):
    inst, _ = _stock(db_session, "T06OUT", watch=False)  # not on the watchlist, so not in the universe
    view = universe_coverage.stock_coverage(
        db_session, "t06out", SESSION, instrument_ids=[inst.id], known_at=NOW
    )
    assert view.stock.symbol == "T06OUT" and view.stock.in_universe is False
    assert view.stock.last_bar == SESSION and view.stock.first_bar is not None
    assert view.last_bar_received_at is None  # no arrival row: arrival unknown, never a made-up time


def test_stock_coverage_never_reports_an_arrival_after_the_request_time(db_session):
    # two instrument rows of one stock hold the session's bar: the first has no arrival row (stored before arrivals
    # were recorded), the second's copy reached us only after the request; the later time must not leak in
    old, _ = _stock(db_session, "T06TWOA")
    new, _ = _stock(db_session, "T06TWOB")
    _arrive(db_session, new, SESSION, NOW + timedelta(hours=3))
    view = universe_coverage.stock_coverage(
        db_session, "T06TWOA", SESSION, instrument_ids=[old.id, new.id], known_at=NOW
    )
    assert view.stock.last_bar == SESSION
    assert view.last_bar_received_at is None
    _arrive(db_session, old, SESSION, datetime.combine(SESSION, time(16, 5), tzinfo=IST))
    view = universe_coverage.stock_coverage(
        db_session, "T06TWOA", SESSION, instrument_ids=[old.id, new.id], known_at=NOW
    )
    assert view.last_bar_received_at == datetime.combine(SESSION, time(16, 5), tzinfo=IST)


def test_the_brain_does_not_import_the_new_code():
    from pathlib import Path

    src = Path(si.__file__).resolve().parents[1]
    users = [
        str(p.relative_to(src)) for p in (src / "brain").rglob("*.py")
        if "stock_profile_provenance" in p.read_text(encoding="utf-8", errors="ignore")
    ]  # fmt: skip
    assert users == []


def test_the_recorded_strategy_list_of_the_day_says_why_the_stock_was_in_the_universe(db_session):
    """V3-A-13: the list recorded on the day counts, not the strategies of today."""
    from swing_trade_ml.db.models.strategy_symbols import StrategySymbolSnapshot

    _, sid = _stock(db_session, "T06STR", watch=False)
    assert ctx(db_session, sid)[0]["watchlist"]["strategy_only"] is False
    lists = [{"id": 1, "name": "demo", "symbols": ["T06STR"]}]
    db_session.add(StrategySymbolSnapshot(snapshot_date=SESSION, strategies=lists))
    db_session.flush()
    wl = ctx(db_session, sid)[0]["watchlist"]
    assert wl["strategy_only"] is True and wl["in_universe"] is True and wl["in_snapshot"] is False
