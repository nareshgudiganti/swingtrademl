"""#618: why a stock has no score. Every code comes from a recorded fact; anything else is `unknown`."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from swing_trade_ml.db.models.brain import BrainRun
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
        "no_active_model",
        "not_replayed",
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


def _run(db, rid="nsr-t-1", as_of=AS_OF, live=True) -> BrainRun:
    run = BrainRun(id=rid, kind="nightly", as_of=as_of, book="paper", live=live, status="done")
    db.add(run)
    db.flush()
    return run


def test_bars_decide_history_and_a_stale_bar_is_only_observed():
    fresh = _ts(NEWEST)
    code = lambda *a, **k: nsr.code_from_bars(*a, **k)["code"]  # noqa: E731
    assert code(0, None, AS_OF, model_active=True) == "missing_bar"
    assert code(219, fresh, AS_OF, model_active=True) == "too_little_history"
    assert code(251, fresh, AS_OF, model_active=True) == "too_little_history"
    assert code(300, fresh, AS_OF, model_active=False) == "no_active_model"
    assert code(300, fresh, AS_OF, model_active=None) == "unknown"
    assert code(252, fresh, AS_OF, model_active=True) == "unknown"
    stale = nsr.code_from_bars(300, _ts(date(2026, 10, 9)), AS_OF, model_active=True)
    assert stale["code"] == "unknown"  # an old bar does not prove why there is no score
    assert "Out of date" in stale["observed"]
    assert "observed" not in nsr.code_from_bars(300, fresh, AS_OF, model_active=True)


def test_for_decisions_reads_the_stored_bars(db_session, monkeypatch):
    monkeypatch.setattr(nsr, "_model_is_active", lambda db: True)
    run = _run(db_session)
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
        run,
    )
    assert {k: v["code"] for k, v in out.items()} == {
        "NSRSHORT": "too_little_history",
        "NSRSTALE": "unknown",
        "NSRFULL": "unknown",
        "NSRNOBARS": "missing_bar",
        "NSRTEXT": "missing_bar",
    }
    assert "observed" in out["NSRSTALE"]
    assert out["NSRSHORT"]["text"] == nsr.REASON_TEXT["too_little_history"]


def test_bars_after_the_run_do_not_count(db_session, monkeypatch):
    """Point in time: a bar stored after the run's as_of cannot explain that run."""
    monkeypatch.setattr(nsr, "_model_is_active", lambda db: True)
    _stock(db_session, "NSRLATER", 300, newest=date(2026, 10, 30))
    run = _run(db_session, as_of=datetime(2026, 1, 1, tzinfo=UTC))
    assert nsr.for_decision(db_session, "NSRLATER", None, run)["code"] == "missing_bar"


def test_no_active_model_is_claimed_only_for_the_newest_live_run(db_session, monkeypatch):
    monkeypatch.setattr(nsr, "_model_is_active", lambda db: False)
    _stock(db_session, "NSRNOMODEL", 300)
    old = _run(db_session, "nsr-t-old", as_of=datetime(2026, 10, 10, 10, 20, tzinfo=UTC))
    new = _run(db_session, "nsr-t-new")
    assert nsr.for_decision(db_session, "NSRNOMODEL", None, new)["code"] == "no_active_model"
    # The registry is read now; an older run cannot be explained by it.
    assert nsr.for_decision(db_session, "NSRNOMODEL", None, old)["code"] == "unknown"


def test_replays_get_the_replay_reason_and_never_bar_inference(db_session, monkeypatch):
    monkeypatch.setattr(nsr, "_model_is_active", lambda db: False)
    _stock(db_session, "NSRREPLAY", 100)
    run = _run(db_session, live=False)
    text = ["Model scores are not replayed for past dates."]
    got = nsr.for_decision(db_session, "NSRREPLAY", text, run)
    assert got == nsr.reason("not_replayed")
    assert got["text"] == "Past-date replays do not include model scores."
    # Without the replay text a replay is `unknown`, even with only 100 bars and no model.
    assert nsr.for_decision(db_session, "NSRREPLAY", None, run)["code"] == "unknown"
