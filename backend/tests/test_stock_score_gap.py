# ruff: noqa: E501, F401, F811 (plain-English test text; imported fixtures)
"""V2-M01-T05 slice 1: the owner's stock profile says WHY a stock has no 5-day score.

Display only, owner only (owner decision D1, 21 Dec 2026: members' fields unchanged). It reuses
`no_score_reason`; the reason is proved from stored bars as of the profile's own session or it is `unknown`.
Fictional SGAP* stocks only.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.market import Candle
from swing_trade_ml.services import no_score_reason as nsr
from swing_trade_ml.services import stock_intelligence as si
from test_item7_profile_checks import NOW, SESSION, _owner, _stock
from test_s4_stock_intelligence import NOW as S4_NOW
from test_s4_stock_intelligence import _ficto, _plant_member, models
from test_universe_eligibility import _bars


def _gap(db, sid):
    return _owner(db, sid)["data_checks"].get("score_gap")


def test_no_bars_at_all_says_no_price_on_file(db_session):
    _, sid = _stock(db_session, "SGAPNONE", bars=False)
    checks = _owner(db_session, sid)["data_checks"]
    assert checks["score_gap"]["code"] == nsr.MISSING_BAR
    assert checks["score_gap"]["text"] == nsr.REASON_TEXT[nsr.MISSING_BAR]
    assert checks["data_quality"] is None  # unchanged rule: no bars is "not available", never a zero


def test_too_little_history_is_named(db_session):
    inst, sid = _stock(db_session, "SGAPSHORT", bars=False)
    _bars(db_session, inst, SESSION, n=100)
    gap = _gap(db_session, sid)
    assert gap["code"] == nsr.TOO_LITTLE_HISTORY and gap["text"] == nsr.REASON_TEXT[nsr.TOO_LITTLE_HISTORY]


def test_a_stale_newest_bar_is_only_an_observation_never_a_claimed_cause(db_session):
    inst, sid = _stock(db_session, "SGAPSTALE", bars=False)
    _bars(db_session, inst, SESSION - timedelta(days=7), n=260)
    checks = _owner(db_session, sid)["data_checks"]
    gap = checks["score_gap"]
    assert gap["code"] == nsr.UNKNOWN and gap["observed"]
    freshness = next(c for c in checks["data_quality"]["components"] if c["name"] == "freshness")
    assert freshness["ok"] is False  # the two parts never disagree


def test_enough_fresh_bars_and_still_no_score_is_unknown_not_a_guess(db_session):
    inst, sid = _stock(db_session, "SGAPFRESH", bars=False)
    _bars(db_session, inst, SESSION, n=260)
    gap = _gap(db_session, sid)
    assert gap == {"code": nsr.UNKNOWN, "text": nsr.REASON_TEXT[nsr.UNKNOWN]}


def test_a_stock_with_a_stored_score_has_no_gap(db_session, models):
    _, sid = _ficto(db_session, models)
    got = si.detail(db_session, sid, now=S4_NOW, include_research=True)
    assert got["states"]["score"] == "available"
    assert "score_gap" not in got["data_checks"]


def test_a_read_that_fails_is_none_and_the_profile_survives(db_session, monkeypatch):
    _, sid = _stock(db_session, "SGAPBROKE")

    def boom(*_a, **_k):
        raise RuntimeError("private detail that must not reach the screen")

    monkeypatch.setattr(nsr, "bar_facts", boom)
    detail = _owner(db_session, sid)
    assert detail["data_checks"]["score_gap"] is None
    assert detail["data_checks"]["eligibility"]["status"] == "eligible"
    assert "private detail" not in str(detail) and "horizons" in detail


def test_a_later_bar_is_never_seen(db_session):
    """251 bars as of the session is too little history; a bar the NEXT day would make it 252 and change the reason."""
    inst, sid = _stock(db_session, "SGAPLATE", bars=False)
    _bars(db_session, inst, SESSION, n=251)
    assert _gap(db_session, sid)["code"] == nsr.TOO_LITTLE_HISTORY
    nxt = SESSION + timedelta(days=1)
    db_session.add(
        Candle(
            instrument_id=inst.id,
            interval="day",
            ts=datetime(nxt.year, nxt.month, nxt.day, tzinfo=IST),
            open=100,
            high=101,
            low=99,
            close=100,
            volume=1000,
        )
    )
    db_session.flush()
    assert _gap(db_session, sid)["code"] == nsr.TOO_LITTLE_HISTORY


def test_the_brain_never_calls_the_display_only_code():
    brain = Path(__file__).resolve().parents[1] / "src" / "swing_trade_ml" / "brain"
    text = "\n".join(p.read_text(encoding="utf-8") for p in brain.rglob("*.py"))
    assert "score_gap_for" not in text and "stock_data_checks" not in text


def test_a_member_never_gets_the_gap(db_session):
    _, sid = _stock(db_session, "SGAPMEM")
    plain = si.detail(db_session, sid, now=NOW, include_research=False)
    assert "data_checks" not in plain
    flagged = si.detail(db_session, sid, now=NOW, include_research=False, include_data_checks=True)
    assert flagged["data_checks"]["audience"] == "member"
    assert "score_gap" not in flagged["data_checks"]


def test_a_request_without_the_5_day_horizon_adds_no_gap(db_session, models):
    """Asking for horizons=[10] must not add a gap, even when a 5-day score is on file (it was simply not asked for)."""
    _, sid = _ficto(db_session, models)
    got = si.detail(db_session, sid, now=S4_NOW, include_research=True, horizons=[10])
    assert "5" not in got["horizons"]
    assert "score_gap" not in got["data_checks"]
    _, bare = _stock(db_session, "SGAPNOFIVE", bars=False)
    assert (
        "score_gap"
        not in si.detail(db_session, bare, now=NOW, include_research=True, horizons=[10])["data_checks"]
    )


def test_a_member_token_gets_no_gap_over_http(client, db_session, models):
    _, sid = _ficto(db_session, models, horizons=(10,))  # no 5-day score: the owner would get a gap here
    pro = _plant_member(db_session, "sgap-pro", "pro")
    r = client.get(f"/api/v1/ml/stock-intelligence/{sid}", headers=pro)
    assert r.status_code == 200
    assert "score_gap" not in r.text
