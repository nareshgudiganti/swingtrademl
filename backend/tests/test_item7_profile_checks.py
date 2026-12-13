# ruff: noqa: E501 (long plain-English test text)
"""Item 7: the owner's stock profile carries the data-quality breakdown (#771) and the eligibility result (#770).

Both are as of the SAME session as the profile, owner only, display only. A part that cannot be read is None
("not available"). The brain never calls the new code (eligibility stays out of the frozen brain, #770).
Fictional ITM7* stocks only.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from brain_m18_fixtures import v1_strategy
from swing_trade_ml.db.models.feeds import TradingRestriction
from swing_trade_ml.db.models.market import WatchlistSnapshot
from swing_trade_ml.services import data_quality_breakdown
from swing_trade_ml.services import stock_data_checks as sdc
from swing_trade_ml.services import stock_intelligence as si
from swing_trade_ml.services import universe_eligibility as ue
from swing_trade_ml.services.identity import writer
from test_universe_eligibility import _bars, _inst

SESSION = date(2026, 11, 25)  # a Wednesday; the profile below is opened the next morning
NOW = datetime(2026, 11, 26, 4, 30, tzinfo=UTC)  # 10:00 IST on Thursday: the last closed session is Wednesday


def _stock(db, symbol, *, watch=True, bars=True):
    inst = _inst(db, symbol, watch=watch)
    if bars:
        _bars(db, inst, SESSION)
    if watch:
        db.add(WatchlistSnapshot(snapshot_date=SESSION, symbol=symbol))
    db.flush()
    return inst, writer.ensure_for_instrument(db, inst)


def _owner(db, sid):
    return si.detail(db, sid, now=NOW, include_research=True)


def test_owner_profile_has_both_checks_as_of_the_profiles_own_session(db_session):
    _, sid = _stock(db_session, "ITM7OK")
    checks = _owner(db_session, sid)["data_checks"]
    assert checks["session"] == "2026-11-25"
    quality = checks["data_quality"]
    assert [c["name"] for c in quality["components"]] == [
        "freshness", "completeness", "plausibility", "consistency", "corporate_action_integrity",
    ]
    assert quality["as_of"].startswith("2026-11-25") and quality["fresh"] is True
    assert checks["eligibility"]["status"] == "eligible" and checks["eligibility"]["reasons"] == []


def test_a_member_profile_never_carries_the_checks(db_session):
    _, sid = _stock(db_session, "ITM7MEM")
    member = si.detail(db_session, sid, now=NOW, include_research=False)
    assert "data_checks" not in member


def test_stale_prices_show_in_both_checks_with_plain_words(db_session):
    inst, sid = _stock(db_session, "ITM7OLD", bars=False)
    _bars(db_session, inst, SESSION - timedelta(days=7))  # newest price is a week older than the session
    checks = _owner(db_session, sid)["data_checks"]
    freshness = next(c for c in checks["data_quality"]["components"] if c["name"] == "freshness")
    assert freshness["ok"] is False and freshness["reason"]
    assert checks["eligibility"]["status"] == "not_eligible"
    assert [r["code"] for r in checks["eligibility"]["reasons"]] == ["DATA_NOT_FRESH"]
    assert all(r["text"] for r in checks["eligibility"]["reasons"])


def test_the_exchange_watch_list_is_named(db_session):
    _, sid = _stock(db_session, "ITM7WATCH")
    db_session.add(TradingRestriction(symbol="ITM7WATCH", kind="ASM", stage="Stage 1", as_of=SESSION))
    db_session.flush()
    elig = _owner(db_session, sid)["data_checks"]["eligibility"]
    assert elig["status"] == "not_eligible" and "EXCHANGE_WATCH_LIST" in [r["code"] for r in elig["reasons"]]


def test_a_stock_nobody_follows_is_not_called_eligible(db_session):
    _, sid = _stock(db_session, "ITM7NOBODY", watch=False)
    elig = _owner(db_session, sid)["data_checks"]["eligibility"]
    assert elig["status"] == "not_followed" and elig["reasons"] == [] and elig["details"] == [sdc.NOT_FOLLOWED_TEXT]


def test_a_stock_a_strategy_scans_is_looked_at(db_session):
    _, sid = _stock(db_session, "ITM7SCAN", watch=False)
    s = v1_strategy(db_session, name="itm7-v1")
    s.symbols = ["ITM7SCAN"]
    db_session.flush()
    assert _owner(db_session, sid)["data_checks"]["eligibility"]["status"] == "eligible"


def test_a_part_that_cannot_be_read_is_none_and_the_other_part_and_profile_survive(db_session, monkeypatch):
    _, sid = _stock(db_session, "ITM7BROKE")

    def boom(*_a, **_k):
        raise RuntimeError("private detail that must not reach the screen")

    monkeypatch.setattr(data_quality_breakdown, "breakdown_at", boom)
    detail = _owner(db_session, sid)
    checks = detail["data_checks"]
    assert checks["data_quality"] is None and checks["eligibility"]["status"] == "eligible"
    assert "private detail" not in str(detail) and "horizons" in detail

    monkeypatch.setattr(ue, "stock_eligibility", boom)
    checks = _owner(db_session, sid)["data_checks"]
    assert checks["eligibility"] is None


def test_a_stock_with_no_symbol_on_that_session_has_nothing_to_check():
    out = sdc.checks_for(None, None, SESSION)  # no database needed: there is nothing to look up
    unknown = {"state": "unknown", "ex_date": None, "ratio": None, "sessions_left": None, "text": None}
    assert out == {"session": "2026-11-25", "data_quality": None, "eligibility": None, "split_note": unknown}


def test_a_later_price_is_never_seen(db_session):
    """As of the session: a bar after it (a spike the next day) cannot change the session's quality."""
    inst, sid = _stock(db_session, "ITM7LATE")
    before = _owner(db_session, sid)["data_checks"]["data_quality"]["score"]
    from swing_trade_ml.core.market_session import IST
    from swing_trade_ml.db.models.market import Candle

    nxt = SESSION + timedelta(days=1)
    db_session.add(Candle(instrument_id=inst.id, interval="day", ts=datetime(nxt.year, nxt.month, nxt.day, tzinfo=IST),
                          open=300, high=301, low=299, close=300, volume=1))
    db_session.flush()
    assert _owner(db_session, sid)["data_checks"]["data_quality"]["score"] == before


def test_the_brain_never_calls_the_display_only_code():
    brain = Path(__file__).resolve().parents[1] / "src" / "swing_trade_ml" / "brain"
    text = "\n".join(p.read_text(encoding="utf-8") for p in brain.rglob("*.py"))
    assert "stock_eligibility" not in text and "stock_data_checks" not in text


def test_a_stock_with_no_price_bars_has_no_data_quality_not_a_zero(db_session):
    """QA on D16: no bars at all is a missing read (null, "Not available"), never "0 out of 100"."""
    _, sid = _stock(db_session, "ITM7NOBARS", bars=False)
    checks = _owner(db_session, sid)["data_checks"]
    assert checks["data_quality"] is None
    assert sdc.member_view(checks)["data_quality"] is None


def test_a_stock_with_only_old_bars_keeps_its_real_score(db_session):
    inst, sid = _stock(db_session, "ITM7STALE", bars=False)
    _bars(db_session, inst, SESSION - timedelta(days=7))
    quality = _owner(db_session, sid)["data_checks"]["data_quality"]
    assert quality is not None and quality["last_bar_date"] and quality["score"] is not None
    assert sdc.member_view({"data_quality": quality})["data_quality"]["score"] == quality["score"]
