"""INT-06: the daily check compares WHY answers with the stored nightly decision (read only).

A WHY answer is a stored "why" run (made when someone opened a stock's "Why?"). The check reads those
stored runs; it never asks the brain a new question and never stores a run. Only WHY runs made the same
IST day, after the nightly, are compared: the market is closed then, so a different word is a real
disagreement, not new data.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain import validation
from swing_trade_ml.brain.modules.m07_risk.allocator import Candidate
from swing_trade_ml.brain.modules.m08_decide.engine import decide_idea
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.services import brain_daily_check as daily

NOW = datetime(2026, 10, 14, 11, 0, tzinfo=UTC)  # 16:30 IST, a trading day
NIGHTLY_AT = datetime(2026, 10, 14, 10, 20, tzinfo=UTC)  # 15:50 IST
TRACE = [{"module_id": "M07"}, {"module_id": "fallback"}]
NAME = "WHY answers match the nightly"


def _run(db, run_id, kind, started, *, live=True, trace=None):
    db.add(
        BrainRun(
            id=run_id,
            kind=kind,
            status="done",
            live=live,
            book="paper",
            as_of=started,
            started_at=started,
            modules={},
            trace=TRACE if trace is None else trace,
            banner_mode="NORMAL",
        )
    )
    db.flush()


def _idea(db, run_id, symbol, word="WAIT", kind="idea"):
    db.add(BrainDecision(run_id=run_id, symbol=symbol, kind=kind, word=word, reasons=["x"]))
    db.flush()


def _nightly(db, symbols, word="WAIT"):
    _run(db, "iw-nightly", "nightly", NIGHTLY_AT)
    for s in symbols:
        _idea(db, "iw-nightly", s, word)


def _why(db, symbol, word, minutes_after=30, run_id=None, **kw):
    rid = run_id or f"iw-why-{symbol}-{minutes_after}"
    _run(db, rid, "why", NIGHTLY_AT + timedelta(minutes=minutes_after), **kw)
    _idea(db, rid, symbol, word)
    return rid


def _row(db, tmp_path):
    result = daily.compute(db, NOW, backup_dir=str(tmp_path))
    return next((c for c in result["checks"] if c["name"] == NAME), None)


def _runs(db):
    return db.query(BrainRun).count(), db.query(BrainDecision).count()


def test_matching_why_answers_are_ok(db_session, tmp_path):
    _nightly(db_session, ["AAA", "BBB"])
    _why(db_session, "AAA", "WAIT")
    _why(db_session, "BBB", "WAIT")
    row = _row(db_session, tmp_path)
    assert row["ok"] is True and row["level"] == "ok"
    assert "AAA" in row["detail"] and "BBB" in row["detail"]


def test_a_mismatch_needs_a_look_and_names_the_stock(db_session, tmp_path):
    _nightly(db_session, ["AAA", "BBB"])
    _why(db_session, "AAA", "WAIT")
    _why(db_session, "BBB", "TRADE")
    row = _row(db_session, tmp_path)
    assert row["ok"] is False and row["level"] == "warn"
    assert "BBB" in row["detail"] and "TRADE" in row["detail"] and "WAIT" in row["detail"]
    assert "AAA" not in row["detail"]  # only the stocks that disagree are named
    full = daily.compute(db_session, NOW, backup_dir=str(tmp_path))
    assert full["status"] == "check" and "BBB" in daily.message_if_problem(full)


def test_a_why_answer_with_an_invented_module_is_flagged(db_session, tmp_path):
    _nightly(db_session, ["AAA"])
    _why(db_session, "AAA", "WAIT", trace=[{"module_id": "M99"}])
    row = _row(db_session, tmp_path)
    assert row["ok"] is False and "AAA" in row["detail"] and "M99" in row["detail"]


def test_no_nightly_run_is_information_not_a_failure(db_session, tmp_path):
    row = _row(db_session, tmp_path)
    assert row["ok"] is True and row["level"] == "info"
    assert "nightly" in row["detail"].lower()


def test_no_why_answers_since_the_nightly_is_information(db_session, tmp_path):
    _nightly(db_session, ["AAA"])
    _why(db_session, "AAA", "TRADE", minutes_after=-60)  # asked BEFORE the nightly: not comparable
    row = _row(db_session, tmp_path)
    assert row["ok"] is True and row["level"] == "info" and "nothing to compare" in row["detail"].lower()


def test_a_why_answer_from_the_next_morning_is_not_compared(db_session, tmp_path):
    _nightly(db_session, ["AAA"])
    _why(db_session, "AAA", "TRADE", minutes_after=24 * 60)  # next day, the market has moved
    assert _row(db_session, tmp_path)["level"] == "info"


def test_the_newest_why_answer_for_a_stock_is_the_one_compared(db_session, tmp_path):
    _nightly(db_session, ["AAA"])
    _why(db_session, "AAA", "TRADE", minutes_after=10)
    _why(db_session, "AAA", "WAIT", minutes_after=40)
    assert _row(db_session, tmp_path)["ok"] is True


def test_the_sample_is_small_fixed_and_the_same_every_time(db_session):
    symbols = [f"S{i:02d}" for i in range(12)]
    _nightly(db_session, symbols)
    for s in symbols:
        _why(db_session, s, "TRADE")  # every one disagrees, so every sampled stock shows up
    run, first = validation.stored_why_integrity(db_session, book="paper")
    _, second = validation.stored_why_integrity(db_session, book="paper")
    assert run.id == "iw-nightly"
    assert len(first) == validation.WHY_SAMPLE == 5
    assert [r.symbol for r in first] == [r.symbol for r in second]


def test_it_is_read_only(db_session, tmp_path):
    _nightly(db_session, ["AAA"])
    _why(db_session, "AAA", "TRADE")
    before = _runs(db_session)
    _row(db_session, tmp_path)
    assert _runs(db_session) == before, "no run and no idea is stored by the check"


def test_a_failing_check_never_hides_the_other_rows(db_session, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(validation, "stored_why_integrity", boom)
    result = daily.compute(db_session, NOW, backup_dir=str(tmp_path))
    row = next(c for c in result["checks"] if c["name"] == NAME)
    assert row["ok"] is False and row["level"] == "warn" and "Could not check" in row["detail"]
    assert any(c["name"] == "Modules ran" for c in result["checks"])


# --- a stock lowered because stronger ideas of the run took the room is not comparable -------------------


def _two_candidates_one_slot(db):
    """The real allocator and rules: AAA (stronger) gets the one free slot, BBB is lowered for lack of it."""
    from test_what_would_change import POLICY, _account, _allocated, _facts

    verdicts = _allocated(
        [Candidate("AAA", 100.0, 0.9, None), Candidate("BBB", 100.0, 0.5, None)], _account(free_slots=1)
    )
    _run(db, "iw-nightly", "nightly", NIGHTLY_AT)
    for symbol in ("AAA", "BBB"):
        d = decide_idea(_facts(verdict=replace(verdicts[symbol], symbol=symbol)), POLICY)
        db.add(
            BrainDecision(
                run_id="iw-nightly",
                symbol=symbol,
                kind="idea",
                word=d.word.value,
                confidence={"AAA": 0.9, "BBB": 0.5}[symbol],
                reasons=list(d.reasons),
                downgraded_from=d.downgraded_from.value if d.downgraded_from else None,
                downgrade_reason=d.downgrade_reason,
            )
        )
    db.flush()
    return verdicts


def test_a_stock_that_lost_the_only_slot_to_a_stronger_idea_is_not_a_mismatch(db_session, tmp_path):
    verdicts = _two_candidates_one_slot(db_session)
    assert verdicts["AAA"].allowed and not verdicts["BBB"].allowed  # the premise: one slot, two candidates
    stored = {d.symbol: d for d in db_session.query(BrainDecision).filter_by(run_id="iw-nightly")}
    assert stored["AAA"].word == "TRADE" and stored["BBB"].word == "WATCH"
    # asked alone, the brain has a free slot for BBB: its WHY says TRADE. That is not a fault.
    _why(db_session, "BBB", "TRADE")
    row = _row(db_session, tmp_path)
    assert row["ok"] is True and row["level"] == "info"
    assert "BBB" in row["detail"] and "stronger ideas" in row["detail"]
    full = daily.compute(db_session, NOW, backup_dir=str(tmp_path))
    assert "BBB" not in (daily.message_if_problem(full) or "")


def test_the_stock_that_got_the_slot_is_still_compared_and_the_skipped_one_is_named(db_session, tmp_path):
    _two_candidates_one_slot(db_session)
    _why(db_session, "AAA", "TRADE")
    _why(db_session, "BBB", "TRADE")
    row = _row(db_session, tmp_path)
    assert row["ok"] is True and row["level"] == "ok"
    assert "agrees" in row["detail"] and "AAA" in row["detail"] and "Not compared: BBB" in row["detail"]
    _why(db_session, "AAA", "WAIT", minutes_after=50)  # a real disagreement on the compared stock still warns
    bad = _row(db_session, tmp_path)
    assert bad["level"] == "warn" and "AAA" in bad["detail"]


def test_an_independent_refusal_is_still_compared(db_session, tmp_path):
    """The watch list does not depend on other ideas: a WHY that disagrees with it is a real mismatch."""
    from test_what_would_change import POLICY, _facts

    d = decide_idea(
        _facts(stock=c.StockState(symbol="ABC", trend="up", restrictions=("ASM (Stage 1)",))), POLICY
    )
    _run(db_session, "iw-nightly", "nightly", NIGHTLY_AT)
    db_session.add(
        BrainDecision(
            run_id="iw-nightly",
            symbol="CCC",
            kind="idea",
            word=d.word.value,
            reasons=list(d.reasons),
            downgraded_from=d.downgraded_from.value if d.downgraded_from else None,
            downgrade_reason=d.downgrade_reason,
        )
    )
    db_session.flush()
    _why(db_session, "CCC", "TRADE")
    row = _row(db_session, tmp_path)
    assert row["level"] == "warn" and "CCC" in row["detail"]


# --- a run-wide refusal only counts when a STRONGER idea was really approved -------------------------------

MIN_POSITION = (
    "Good idea, but the risk check said no: The position would only be ₹4,000 (limited by the "
    "risk-per-trade) — below the ₹10,000 minimum that keeps fixed charges from eating the trade at this "
    "account size"
)


def _lowered_for_min_position(db, symbol, confidence, *, approved=None):
    """A nightly in which `symbol` is lowered for the minimum position; `approved` is (symbol, confidence) of
    an idea the nightly approved as TRADE, or None for a run where nothing was approved."""
    from test_what_would_change import POLICY, _facts

    d = decide_idea(
        _facts(verdict=c.RiskVerdict(symbol=symbol, allowed=False, reason=MIN_POSITION.split(": ", 1)[1])),
        POLICY,
    )
    assert d.word.value == "WATCH" and MIN_POSITION in d.reasons
    _run(db, "iw-nightly", "nightly", NIGHTLY_AT)
    db.add(
        BrainDecision(
            run_id="iw-nightly",
            symbol=symbol,
            kind="idea",
            word=d.word.value,
            confidence=confidence,
            reasons=list(d.reasons),
            downgraded_from=d.downgraded_from.value,
            downgrade_reason=d.downgrade_reason,
        )
    )
    if approved:
        db.add(
            BrainDecision(
                run_id="iw-nightly",
                symbol=approved[0],
                kind="idea",
                word="TRADE",
                confidence=approved[1],
                reasons=["Plan."],
            )
        )
    db.flush()


def test_a_minimum_position_refusal_with_nothing_approved_is_compared_and_a_mismatch_warns(
    db_session, tmp_path
):
    """Nothing was approved above BBB, so the refusal was only about the account's room: a WHY run would
    hit the same wall. A WHY that says TRADE is a real disagreement."""
    _lowered_for_min_position(db_session, "BBB", 0.5)
    _why(db_session, "BBB", "TRADE")
    row = _row(db_session, tmp_path)
    assert row["ok"] is False and row["level"] == "warn" and "BBB" in row["detail"]
    assert "Not compared" not in row["detail"]


def test_the_same_refusal_with_a_stronger_approved_idea_is_not_compared(db_session, tmp_path):
    _lowered_for_min_position(db_session, "BBB", 0.5, approved=("AAA", 0.9))
    _why(db_session, "BBB", "TRADE")
    row = _row(db_session, tmp_path)
    assert row["ok"] is True and row["level"] == "info" and "Not compared: BBB" in row["detail"]


def test_an_approved_idea_with_a_lower_confidence_still_excuses_the_stock(db_session, tmp_path):
    """The allocator ranks by its own strength (the primary opinion plus a share of the modifiers), not by
    the stored confidence: A (confidence 0.80, strength 0.55) can lose the room to B (0.70, strength 0.70).
    So no confidence comparison is made: any approved TRADE excuses an account-room refusal."""
    _lowered_for_min_position(db_session, "AAA", 0.80, approved=("BBB", 0.70))
    _why(db_session, "AAA", "TRADE")
    row = _row(db_session, tmp_path)
    assert row["ok"] is True and row["level"] == "info" and "Not compared: AAA" in row["detail"]


def test_a_stock_without_a_score_is_excused_by_any_approval(db_session, tmp_path):
    _lowered_for_min_position(db_session, "BBB", None, approved=("AAA", 0.3))
    _why(db_session, "BBB", "TRADE")
    assert _row(db_session, tmp_path)["level"] == "info"


def test_a_refusal_that_says_a_stronger_idea_won_is_never_compared_even_without_an_approval(
    db_session, tmp_path
):
    """The text itself says another idea took the slot, so it holds even if that idea's own row is not a
    TRADE in this run's stored decisions."""
    _two_candidates_one_slot(db_session)
    db_session.query(BrainDecision).filter_by(run_id="iw-nightly", symbol="AAA").update({"word": "WATCH"})
    db_session.flush()
    _why(db_session, "BBB", "TRADE")
    row = _row(db_session, tmp_path)
    assert row["level"] == "info" and "Not compared: BBB" in row["detail"]
