"""#618: why a stock has no score. Every code comes from a recorded fact; anything else is `unknown`."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.services import no_score_reason as nsr

IST = ZoneInfo("Asia/Kolkata")
AS_OF = datetime(2026, 10, 16, 10, 20, tzinfo=UTC)  # 15:50 IST on a Friday, after the close
NEWEST = date(2026, 10, 16)


def _ts(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=IST)


def _stock(db, symbol: str, bars: int, newest: date = NEWEST) -> None:
    inst = Instrument(instrument_token=7_100_000_000 + abs(hash(symbol)) % 10**6, tradingsymbol=symbol)
    db.add(inst)
    db.flush()
    db.add_all(
        Candle(
            instrument_id=inst.id,
            interval="day",
            ts=_ts(newest - timedelta(days=i)),
            open=10,
            high=11,
            low=9,
            close=10,
            volume=1,
        )
        for i in range(bars)
    )
    db.flush()


def test_every_code_has_plain_text_and_unknown_is_the_fallback():
    assert set(nsr.REASON_TEXT) == {
        "too_little_history",
        "missing_input",
        "stale_bar",
        "missing_bar",
        "no_model_for_group",
        "not_checked_by_brain",
        "unknown",
    }
    assert all(text.strip() and text[0].isupper() for text in nsr.REASON_TEXT.values())
    assert nsr.reason("made_up") == {"code": "unknown", "text": nsr.REASON_TEXT["unknown"]}
    assert nsr.reason("stale_bar")["code"] == "stale_bar"


def test_the_brains_own_stored_text_names_the_cause_exactly():
    assert nsr.from_stored_reasons(["No price data for this stock yet."]) == "missing_bar"
    assert (
        nsr.from_stored_reasons(["The model score for this stock is not a usable number today."])
        == "missing_input"
    )
    assert nsr.from_stored_reasons(["No model score is available for this stock today."]) is None
    assert nsr.from_stored_reasons(None) is None


def test_bars_decide_history_then_freshness_then_model():
    fresh = _ts(NEWEST)
    assert nsr.code_from_bars(0, None, AS_OF, model_active=True) == "missing_bar"
    assert nsr.code_from_bars(251, fresh, AS_OF, model_active=True) == "too_little_history"
    stale = _ts(date(2026, 10, 9))
    assert nsr.code_from_bars(300, stale, AS_OF, model_active=True) == "stale_bar"
    assert nsr.code_from_bars(300, fresh, AS_OF, model_active=False) == "no_model_for_group"
    # Enough fresh history and a model: nothing recorded explains it, so we do not guess.
    assert nsr.code_from_bars(300, fresh, AS_OF, model_active=True) == "unknown"
    assert nsr.code_from_bars(252, fresh, AS_OF, model_active=True) == "unknown"


def test_for_decisions_reads_the_stored_bars(db_session, monkeypatch):
    monkeypatch.setattr(nsr, "_model_is_active", lambda db: True)
    _stock(db_session, "NSRSHORT", 100)
    _stock(db_session, "NSRSTALE", 300, newest=date(2026, 10, 9))
    _stock(db_session, "NSRFULL", 300)
    out = nsr.for_decisions(
        db_session,
        [
            ("NSRSHORT", ["No model score is available for this stock today."]),
            ("NSRSTALE", None),
            ("NSRFULL", None),
            ("NSRNOBARS", None),
            ("NSRTEXT", ["No price data for this stock yet."]),
        ],
        AS_OF,
    )
    assert {k: v["code"] for k, v in out.items()} == {
        "NSRSHORT": "too_little_history",
        "NSRSTALE": "stale_bar",
        "NSRFULL": "unknown",
        "NSRNOBARS": "missing_bar",
        "NSRTEXT": "missing_bar",
    }
    assert out["NSRSHORT"]["text"] == nsr.REASON_TEXT["too_little_history"]


def test_bars_after_the_run_do_not_count(db_session, monkeypatch):
    """Point in time: a bar stored after the run's as_of cannot explain that run."""
    monkeypatch.setattr(nsr, "_model_is_active", lambda db: True)
    _stock(db_session, "NSRLATER", 300, newest=date(2026, 10, 30))
    got = nsr.for_decision(db_session, "NSRLATER", None, datetime(2026, 1, 1, tzinfo=UTC))
    assert got["code"] == "missing_bar"


def test_no_active_model_is_named(db_session, monkeypatch):
    monkeypatch.setattr(nsr, "_model_is_active", lambda db: False)
    _stock(db_session, "NSRNOMODEL", 300)
    assert nsr.for_decision(db_session, "NSRNOMODEL", None, AS_OF)["code"] == "no_model_for_group"
