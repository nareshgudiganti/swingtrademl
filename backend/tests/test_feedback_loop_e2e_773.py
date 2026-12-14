"""#773: the feedback and learning loop, end to end, on fictional data.

The chain under test, with the real code at every link (only the broker, the account cash figure and the
v1 risk verdict are stubbed, so no order can ever be placed):

  Brain idea (stored decision) -> practice-stage strategy turns it into a recorded Signal
  -> after its horizon `evaluate_pending_signals` scores it (target / stop / time exit, also the ideas a risk
  limit blocked)  -> the M18 comparison counts it (or not) toward the 30-idea gate
  -> M09 `run_learning` scores the stored decisions, checks drift and proposes
  -> nothing changes a live decision until the owner accepts a proposal.

Hand-computed expectations (entry 100, stop 96, target 108, horizon 15 trading days):

  FLTA  TRADE, D1: bar 3 high 108.5            -> TARGET_HIT +0.08; M09 target, 3 days, max_up +0.085
  FLTB  TRADE, D2: bar 2 low 95.5              -> STOP_LOSS_HIT -0.04; M09 stop, 2 days, max_down -0.045
  FLTC  TRADE, D3: 15 quiet bars, bar 15 = 103 -> EXPIRED_NO_HIT +0.03; M09 timeout +0.03 (bar 16 ignored)
  FLTD  brain lowered TRADE to WATCH (risk said no), D4: bar 4 high 109 -> blocked, TARGET_HIT +0.08
  FLTE  TRADE refused by v1's sector cap, D5: bar 2 low 95 -> blocked, STOP_LOSS_HIT -0.04
  FLTF  TRADE, D6: 4 quiet bars only             -> still open at both scorers
  FLTG  second TRADE on D1 (beyond the one counted slot): bar 1 high 109 -> beyond-slot, TARGET_HIT +0.08

The M18 gate (compare.finished_brain_ideas) counts only finished, validated-recommendation, placeable ideas:
A, B, C. Blocked (D, E) and beyond-slot (G) are scored and reported apart. See the module docstring of the
last test class for the written-down summary.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import select

from brain_m18_fixtures import (
    DAY,
    IST,
    at,
    brain_strategy,
    candle,
    decision,
    instrument,
    no_broker,
    run,
    signal,
)
from swing_trade_ml.brain import service
from swing_trade_ml.brain.modules.m09_learn import drift as drift_mod
from swing_trade_ml.brain.modules.m09_learn import learn as learn_mod
from swing_trade_ml.brain.modules.m09_learn import store
from swing_trade_ml.brain.reader import DatedReader
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import ModelStatus, SignalType
from swing_trade_ml.core.market_session import next_trading_day
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun, FeatureSnapshot
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.db.models.trading import Order, Signal
from swing_trade_ml.ml.predict import evaluate_pending_signals
from swing_trade_ml.services import execution
from swing_trade_ml.services.brain_golive import compare
from swing_trade_ml.services.risk import RiskDecision
from swing_trade_ml.strategies import brain as brain_mod
from swing_trade_ml.strategies import get_strategy

DF = pd.DataFrame({"ts": [pd.Timestamp("2031-01-06")], "close": [100.0]})
RISK_NO = "Good idea, but the risk check said no: The market looks under stress right now."


def _days(n: int) -> list[date]:
    out = [DAY]
    for _ in range(n - 1):
        out.append(next_trading_day(out[-1]))
    return out


D1, D2, D3, D4, D5, D6 = _days(6)  # Mon 6 Jan .. Mon 13 Jan 2031 (no listed holidays that year)
NOW_EARLY = datetime.combine(date(2031, 1, 16), time(16, 0), tzinfo=IST).astimezone(
    UTC
)  # Thu, after the close
NOW_LATE = datetime.combine(date(2031, 2, 3), time(16, 0), tzinfo=IST).astimezone(UTC)  # past FLTC's horizon
# FLTF (decision 13 Jan) has its 15th trading day on 3 Feb too, so it stays open here only because of the
# two-day grace in evaluate_pending_signals (and because M09 has just 4 bars for it).

QUIET = (101.0, 99.0, 100.0)  # (high, low, close): touches neither barrier


@dataclass(frozen=True)
class Idea:
    symbol: str
    token: int
    day: date
    kind: str  # "trade" | "downgraded" (brain's own risk downgrade) | "v1_refused" (v1 limit says no)
    bars: tuple  # (high, low, close) for the trading days AFTER the decision day
    signal_outcome: str | None  # expected at NOW_LATE
    pct: float | None
    m09: tuple | None  # (outcome, ret, days) expected at NOW_LATE
    tag: str | None = None  # blocked_by_risk_limit value, or "BEYOND"


IDEAS = (
    Idea(
        "FLTA",
        977001,
        D1,
        "trade",
        (QUIET, (105.0, 101.0, 104.0), (108.5, 103.0, 107.0)),
        "TARGET_HIT",
        0.08,
        ("target", 0.08, 3),
    ),
    Idea(
        "FLTG",
        977007,
        D1,
        "trade",
        ((109.0, 99.0, 105.0),),
        "TARGET_HIT",
        0.08,
        ("target", 0.08, 1),
        "BEYOND",
    ),
    Idea(
        "FLTB", 977002, D2, "trade", (QUIET, (100.0, 95.5, 96.0)), "STOP_LOSS_HIT", -0.04, ("stop", -0.04, 2)
    ),
    Idea(
        "FLTC",
        977003,
        D3,
        "trade",
        (QUIET,) * 14 + ((106.0, 98.0, 103.0), (120.0, 99.0, 110.0)),
        "EXPIRED_NO_HIT",
        0.03,
        ("timeout", 0.03, 15),
    ),
    Idea(
        "FLTD",
        977004,
        D4,
        "downgraded",
        ((102.0, 99.0, 101.0), (104.0, 100.0, 103.0), (106.0, 102.0, 105.0), (109.0, 104.0, 108.0)),
        "TARGET_HIT",
        0.08,
        ("target", 0.08, 4),
        "BRAIN_RISK_CHECK",
    ),
    Idea(
        "FLTE",
        977005,
        D5,
        "v1_refused",
        (QUIET, (100.0, 95.0, 96.0)),
        "STOP_LOSS_HIT",
        -0.04,
        ("stop", -0.04, 2),
        "SECTOR_CAP",
    ),
    Idea("FLTF", 977006, D6, "trade", (QUIET,) * 4, None, None, None),
)
BY_SYMBOL = {i.symbol: i for i in IDEAS}


def _plant_bars(db, inst: Instrument, decision_day: date, bars: tuple) -> None:
    candle(db, inst, decision_day, 100.0, 101.0, 99.0)  # the decision day's close is the entry
    day = decision_day
    for high, low, close in bars:
        day = next_trading_day(day)
        candle(db, inst, day, close, high, low)


def _risk_verdict(refused_ids: set[int]):
    def check_entry(**kw):
        if kw["instrument_id"] in refused_ids:
            return RiskDecision(False, 0, "Too many stocks in one sector.", rule="SECTOR_CAP")
        return RiskDecision(True, 5, "ok")

    return check_entry


def _signal_of(db, symbol: str) -> Signal:
    return db.execute(
        select(Signal)
        .join(Instrument, Instrument.id == Signal.instrument_id)
        .where(Instrument.tradingsymbol == symbol)
    ).scalar_one()


def _decision_of(db, symbol: str) -> BrainDecision:
    return db.execute(select(BrainDecision).where(BrainDecision.symbol == symbol)).scalar_one()


def _live_fields(db) -> list[tuple]:
    """Everything a live decision is made of (not its later outcome columns)."""
    rows = db.execute(select(BrainDecision).order_by(BrainDecision.id)).scalars()
    return [
        (d.id, d.symbol, d.word, d.stop, d.target, d.qty, d.confidence, d.horizon_days, d.overruled_word)
        for d in rows
    ]


@pytest.fixture()
def book(db_session, monkeypatch, synthetic_validated):
    """Seven fictional ideas recorded the way the practice stage records them (real strategy + real
    process_decision), with their price bars planted. Returns the brain strategy row."""
    no_broker(monkeypatch)
    monkeypatch.setattr(execution, "portfolio_value_and_cash", lambda db, mode: (1_000_000.0, 1_000_000.0))
    strategy = brain_strategy(db_session, name="fb773-brain")
    insts = {i.symbol: instrument(db_session, i.symbol, i.token) for i in IDEAS}
    refused = {insts[i.symbol].id for i in IDEAS if i.kind == "v1_refused"}
    monkeypatch.setattr(execution.risk, "check_entry", _risk_verdict(refused))

    for day in sorted({i.day for i in IDEAS}):
        monkeypatch.setattr(brain_mod, "today_ist", lambda day=day: day)
        run_id = f"fb773-{day.isoformat()}"
        run(db_session, run_id, day)
        todays = [i for i in IDEAS if i.day == day]
        for idea in todays:
            d = decision(
                db_session,
                run_id,
                idea.symbol,
                "WATCH" if idea.kind == "downgraded" else "TRADE",
                reasons=(RISK_NO if idea.kind == "downgraded" else "Strong trend with room to the target.",),
            )
            if idea.kind == "downgraded":
                d.downgraded_from, d.downgrade_reason = "TRADE", RISK_NO
        db_session.flush()
        made = [
            execution.process_decision(
                db_session,
                strategy,
                insts[i.symbol],
                get_strategy(strategy).evaluate(DF, insts[i.symbol], db_session),
            )
            for i in todays
        ]
        for sig in made:  # a recorded idea carries its own day; this stands in for the clock
            sig.generated_at = at(day)
        db_session.flush()
    for idea in IDEAS:
        _plant_bars(db_session, insts[idea.symbol], idea.day, idea.bars)
    db_session.flush()
    return strategy


# ---------------------------------------------------------------------------------------------------------
# 1. Idea recorded -> scored (including blocked-but-scored) -> gate vs scored
# ---------------------------------------------------------------------------------------------------------


def test_recording_tags_blocked_and_beyond_slot_ideas_and_places_nothing(db_session, book):
    for idea in IDEAS:
        sig = _signal_of(db_session, idea.symbol)
        assert sig.signal_type == SignalType.BUY, idea.symbol  # even the blocked ones are recorded as ideas
        assert (sig.stop_loss, sig.take_profit, sig.horizon_days, sig.price) == (96.0, 108.0, 15, 100.0)
        assert sig.outcome is None and not sig.was_executed
        features = sig.features or {}
        if idea.tag in (None,):
            assert execution.BLOCKED_BY_RISK_KEY not in features and execution.BEYOND_SLOT_KEY not in features
        elif idea.tag == "BEYOND":
            assert execution.BEYOND_SLOT_KEY in features and execution.BLOCKED_BY_RISK_KEY not in features
        else:
            assert features[execution.BLOCKED_BY_RISK_KEY] == idea.tag
    assert db_session.query(Order).count() == 0


def test_every_outcome_matches_the_hand_computed_result_in_both_scorers(db_session, book):
    # Phase 1: Thursday 16 Jan, after the close. Hits are known; the time exit and the short series are not.
    assert evaluate_pending_signals(db_session, now=NOW_EARLY) == 5
    for symbol in ("FLTA", "FLTB", "FLTD", "FLTE", "FLTG"):
        sig = _signal_of(db_session, symbol)
        assert (sig.outcome, sig.outcome_pct) == (
            BY_SYMBOL[symbol].signal_outcome,
            pytest.approx(BY_SYMBOL[symbol].pct),
        )
    assert _signal_of(db_session, "FLTC").outcome is None  # horizon not over
    assert _signal_of(db_session, "FLTF").outcome is None

    first = learn_mod.run_learning(db_session, now=NOW_EARLY)
    assert first["newly_scored"] == 5 and first["n_scored"] == 5

    # Phase 2: 3 Feb. FLTC's 15 trading days (and the two-day grace) are over; FLTF's are not.
    assert evaluate_pending_signals(db_session, now=NOW_LATE) == 1
    second = learn_mod.run_learning(db_session, now=NOW_LATE)
    assert second["newly_scored"] == 1 and second["n_scored"] == 6

    for idea in IDEAS:
        sig = _signal_of(db_session, idea.symbol)
        assert sig.outcome == idea.signal_outcome, idea.symbol
        if idea.pct is None:
            assert sig.outcome_pct is None
        else:
            assert sig.outcome_pct == pytest.approx(idea.pct), idea.symbol
        d = _decision_of(db_session, idea.symbol)
        if idea.m09 is None:
            assert d.outcome is None, idea.symbol
        else:
            outcome, ret, days = idea.m09
            assert (d.outcome, d.outcome_days) == (outcome, days), idea.symbol
            assert d.outcome_return == pytest.approx(ret), idea.symbol
    # Path extremes, hand-computed from the planted bars.
    a = _decision_of(db_session, "FLTA")
    assert (a.max_up, a.max_down) == (pytest.approx(0.085), pytest.approx(-0.01))
    assert _decision_of(db_session, "FLTB").max_down == pytest.approx(-0.045)
    # The two scorers agree on every finished idea (same bars, same rule).
    mapping = {"TARGET_HIT": "target", "STOP_LOSS_HIT": "stop", "EXPIRED_NO_HIT": "timeout"}
    for idea in (i for i in IDEAS if i.m09):
        assert (
            mapping[_signal_of(db_session, idea.symbol).outcome]
            == _decision_of(db_session, idea.symbol).outcome
        )

    # The blocked-but-scored idea is a WATCH decision: M09 grades it too and reports it under WATCH.
    assert _decision_of(db_session, "FLTD").word == "WATCH"
    words = {w["word"]: w for w in second.get("by_word", [])}
    assert set(words) == {"TRADE", "WATCH"} and words["WATCH"]["n"] == 1 and words["WATCH"]["hit"] == 1.0
    assert words["TRADE"]["n"] == 5


def test_the_gate_counts_only_placeable_finished_ideas_while_blocked_ones_are_scored_and_shown_apart(
    db_session, book, monkeypatch
):
    assert compare.COUNT_BLOCKED_TOWARD_GATE is False and compare.NEEDED_FINISHED == 30

    evaluate_pending_signals(db_session, now=NOW_EARLY)
    early = compare.report(db_session)
    assert early["brain_finished_placeable"] == 2  # FLTA, FLTB (FLTC and FLTF still open)
    assert early["brain_finished_blocked"] == 2  # FLTD, FLTE: scored, not counted
    assert early["brain_finished_beyond_slot"] == 1  # FLTG
    assert early["brain_finished"] == 2 and early["needed"] == 30

    evaluate_pending_signals(db_session, now=NOW_LATE)
    late = compare.report(db_session)
    assert late["brain_finished_placeable"] == 3  # + FLTC at its time exit
    assert (late["brain_finished_blocked"], late["brain_finished_beyond_slot"]) == (2, 1)
    assert late["brain_finished"] == compare.finished_brain_ideas(db_session) == 3
    assert late["brain_finished_research_only"] == 0 and late["eligibility_note"] is None

    # Everything scored is visible, though: 7 recorded ideas, 6 finished, in the report's own rows.
    rows, _ = compare.load(db_session)
    mine = [r for r in rows if r.is_brain]
    assert len(mine) == 7 and sum(r.outcome is not None for r in mine) == 6
    assert {r.symbol for r in mine if r.blocked} == {"FLTD", "FLTE"}
    assert {r.symbol for r in mine if r.beyond_slot} == {"FLTG"}

    # The owner's one switch: flipping it adds the blocked ideas to the gate and nothing else.
    monkeypatch.setattr(compare, "COUNT_BLOCKED_TOWARD_GATE", True)
    assert compare.finished_brain_ideas(db_session) == 5  # 3 placeable + 2 blocked
    assert compare.finished_beyond_slot_brain_ideas(db_session) == 1  # never counted, even with the switch on


def test_learning_and_scoring_never_change_a_decision_or_place_an_order(db_session, book):
    before = _live_fields(db_session)
    signals_before = db_session.query(Signal).count()
    evaluate_pending_signals(db_session, now=NOW_LATE)
    report = learn_mod.run_learning(db_session, now=NOW_LATE)
    assert _live_fields(db_session) == before  # word, levels, size, confidence, horizon: untouched
    assert db_session.query(Signal).count() == signals_before
    assert db_session.query(Order).count() == 0
    # Six finished ideas are too few to say anything: no proposal, no change of the buy level.
    assert report["new_proposals"] == [] and store.list_proposals(db_session) == []
    assert store.accepted_buy_level(db_session) is None
    assert report["note"].startswith("Only 6 ideas have finished")


# ---------------------------------------------------------------------------------------------------------
# 2. Drift planted -> flagged, stored, shown; proposals stay proposals
# ---------------------------------------------------------------------------------------------------------


def _active_model(db) -> MLModel:
    model = MLModel(
        name="swing_classifier",
        version="v773",
        algorithm="lightgbm",
        status=ModelStatus.ACTIVE,
        artifact_path="/nowhere/model.joblib",
        activated_at=datetime(2031, 1, 1, tzinfo=UTC),
    )
    db.add(model)
    db.flush()
    return model


def test_planted_drift_is_flagged_stored_and_changes_nothing(db_session, monkeypatch):
    from swing_trade_ml.brain.modules.m02_perception.snapshot import feature_set_version

    _active_model(db_session)
    reference = pd.DataFrame(
        {"rsi_14": np.linspace(40, 60, 400), "sma_50_ratio": np.linspace(0.9, 1.1, 400), "day": range(400)}
    )
    monkeypatch.setattr(drift_mod, "_reference_frame", lambda db, model: reference)
    # 16 recent bar days x 5 stocks = 80 snapshots. RSI jumped to 80-95 (the model learnt on 40-60);
    # the 50-day-average distance keeps exactly the learnt spread.
    rsi = np.linspace(80, 95, 80)
    sma = np.linspace(0.9, 1.1, 80)
    day = date(2031, 1, 6)
    bar_days = []
    for _ in range(16):
        bar_days.append(day)
        day = next_trading_day(day)
    n = 0
    for bar in bar_days:
        for s in range(5):
            db_session.add(
                FeatureSnapshot(
                    symbol=f"FLD{s}",
                    bar_date=bar,
                    feature_set_version=feature_set_version(),
                    close=100.0,
                    features={"rsi_14": float(rsi[n]), "sma_50_ratio": float(sma[n])},
                )
            )
            n += 1
    db_session.flush()
    modes_before = service.load_modes(db_session)

    report = learn_mod.run_learning(db_session, now=NOW_LATE)

    by_feature = {d["feature"]: d for d in report["drift"]}
    assert by_feature["rsi_14"]["level"] == "major" and by_feature["rsi_14"]["psi"] > 0.25
    assert by_feature["sma_50_ratio"]["level"] == "stable"  # a stable feature is not flagged
    assert report["drift"][0]["feature"] == "rsi_14"  # most-drifted first
    assert len(report["drift_lines"]) == 1
    assert report["drift_lines"][0].startswith("Short-term momentum (RSI) has shifted a lot")
    assert report["drift_note"] is None

    # Stored for the console, and read back without recomputing.
    stored = store.latest_learning_run(db_session)
    assert stored.drift_lines == report["drift_lines"]
    assert learn_mod.learning_report(db_session)["drift_lines"] == report["drift_lines"]

    # Drift is information only: no proposal, no buy-level change, no module mode change.
    assert store.list_proposals(db_session) == []
    assert store.accepted_buy_level(db_session) is None
    assert service.load_modes(db_session) == modes_before


def _planted_history(db, prefix: str) -> None:
    """30 finished model-scored ideas: 20 at 65% (15 targets, 5 stops) and 10 at 60% (all stops)."""
    plan = [(0.65, "target", 0.08)] * 15 + [(0.65, "stop", -0.04)] * 5 + [(0.60, "stop", -0.04)] * 10
    as_of = datetime(2030, 12, 2, 10, 0, tzinfo=UTC)
    for i, (conf, outcome, ret) in enumerate(plan):
        rid = f"{prefix}-{i}"
        db.add(
            BrainRun(
                id=rid, kind="nightly", as_of=as_of, book="paper", live=True, started_at=as_of, status="done"
            )
        )
        db.flush()
        db.add(
            BrainDecision(
                run_id=rid,
                symbol=f"HIST{i}",
                kind="idea",
                word="TRADE",
                confidence=conf,
                score_source="model",
                outcome=outcome,
                outcome_return=ret,
                reasons=["r"],
            )
        )
    db.flush()


@pytest.mark.parametrize("owner_choice", ["accept", "reject"])
def test_a_proposal_stays_a_proposal_until_the_owner_decides(db_session, monkeypatch, owner_choice):
    from swing_trade_ml.ml import predict

    assert settings.ML_MIN_CONFIDENCE == 0.60  # the hand arithmetic below assumes the default buy level
    inst = instrument(db_session, "FLTBUY", 977101)
    _active_model(db_session)
    _planted_history(db_session, "fb773-hist")

    class _Result:
        probability = 0.77

    monkeypatch.setattr(predict, "predict_instrument", lambda *a, **k: _Result())
    as_of = datetime(2031, 1, 20, 12, 0, tzinfo=UTC)

    def threshold() -> float:
        return DatedReader(db_session, as_of=as_of, live=True).model_probability(inst.tradingsymbol)[1]

    assert threshold() == settings.ML_MIN_CONFIDENCE
    modes_before = service.load_modes(db_session)

    report = learn_mod.run_learning(db_session, now=NOW_LATE)

    # Hand arithmetic: at 60% the 30 ideas average (15*0.08 - 15*0.04)/30 = +0.02 = +0.50 R; at 65% the
    # 20 ideas average (15*0.08 - 5*0.04)/20 = +0.05 = +1.25 R. Raising would skip 10 of 15 losers, 0 winners.
    assert [p["title"] for p in report["new_proposals"]] == ["Raise the buy level to 65%"]
    assert report["new_proposals"][0]["evidence"] == (
        "Among 20 past ideas scored 65% or more, the average result was +1.25 R per trade, against +0.50 R "
        "for 30 ideas at the current 60%. It would have skipped 10 of 15 losing ideas and 0 of 15 "
        "winning ones."
    )
    proposal = store.list_proposals(db_session, status="open")[0]
    assert proposal.change == {"buy_level": 0.65}

    # It is only a suggestion: nothing live moved.
    assert store.accepted_buy_level(db_session) is None
    assert threshold() == settings.ML_MIN_CONFIDENCE
    assert service.load_modes(db_session) == modes_before
    # Running the weekly job again does not pile up a duplicate or apply the first.
    assert learn_mod.run_learning(db_session, now=NOW_LATE)["new_proposals"] == []
    assert len(store.list_proposals(db_session)) == 1 and threshold() == settings.ML_MIN_CONFIDENCE

    if owner_choice == "accept":
        store.accept(db_session, proposal.id, by="owner")
        assert store.accepted_buy_level(db_session) == 0.65
        assert threshold() == pytest.approx(0.65)  # only now does a live decision change
    else:
        store.reject(db_session, proposal.id, by="owner", note="not now")
        assert store.list_proposals(db_session, status="dismissed")[0].id == proposal.id
        assert store.accepted_buy_level(db_session) is None
        assert threshold() == settings.ML_MIN_CONFIDENCE
    assert service.load_modes(db_session) == modes_before


# ---------------------------------------------------------------------------------------------------------
# 3. Safe fallbacks
# ---------------------------------------------------------------------------------------------------------


def test_an_empty_book_learns_nothing_and_proposes_nothing(db_session):
    report = learn_mod.run_learning(db_session, now=NOW_LATE)
    assert (report["newly_scored"], report["n_scored"], report["new_proposals"]) == (0, 0, [])
    assert report["note"].startswith("Only 0 ideas have finished")
    assert report["drift"] == [] and "Not enough recent days" in report["drift_note"]
    assert store.accepted_buy_level(db_session) is None
    gate = compare.report(db_session)
    assert (
        gate["brain_finished"] == 0
        and gate["needed"] == 30
        and gate["note"].startswith("The brain strategy has not run")
    )


def test_without_a_validated_model_finished_ideas_never_count_toward_the_gate(db_session):
    """The real validated-model list is empty today (#697), so a finished brain idea is a research experiment:
    scored and visible, never counted. Written without the synthetic validated model on purpose."""
    from swing_trade_ml.services.recommendation_status import ELIGIBILITY_NOTE

    strategy = brain_strategy(db_session, name="fb773-unvalidated")
    sig = signal(
        db_session, strategy, instrument(db_session, "FLTU", 977201), outcome="TARGET_HIT", outcome_pct=0.08
    )
    assert sig.outcome == "TARGET_HIT"
    assert compare.finished_brain_ideas(db_session) == 0
    assert compare.finished_research_brain_ideas(db_session) == 1
    out = compare.report(db_session)
    assert out["brain_finished"] == 0 and out["brain_finished_research_only"] == 1
    assert out["eligibility_note"] == ELIGIBILITY_NOTE


# ---------------------------------------------------------------------------------------------------------
# 4. Gap found while writing the above (see the PR notes): a time exit is scored on missing data.
# ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("bars_present", [2, 14])  # #948: far short, and one bar short of 15
def test_an_idea_with_missing_bars_is_not_scored_as_expired(db_session, bars_present):
    """#773 finding, fixed by #948 (owner rule 13 Dec 2026): when the horizon's bars are incomplete
    the outcome stays ungraded, so it never counts toward the M18 30-idea gate (compare counts
    only outcome != None)."""
    strategy = brain_strategy(db_session, name="fb773-gap")
    inst = instrument(db_session, "FLTGAP", 977301)
    sig = signal(db_session, strategy, inst, D1)
    _plant_bars(db_session, inst, D1, (QUIET,) * bars_present)  # the other bars never arrived
    evaluate_pending_signals(db_session, now=NOW_LATE)  # weeks past the horizon
    assert sig.outcome is None  # the cautious answer: not known yet


def test_an_idea_with_all_its_bars_still_expires_as_today(db_session):
    """#948 control: 15 bars, no barrier touched -> EXPIRED_NO_HIT from the 15th bar's close."""
    strategy = brain_strategy(db_session, name="fb948-full")
    inst = instrument(db_session, "FLTFULL", 977302)
    sig = signal(db_session, strategy, inst, D1)
    _plant_bars(db_session, inst, D1, (QUIET,) * 14 + ((104.0, 99.0, 103.0),))
    assert evaluate_pending_signals(db_session, now=NOW_LATE) == 1
    assert sig.outcome == "EXPIRED_NO_HIT"
    assert sig.outcome_pct == pytest.approx(0.03)
    assert sig.outcome_at.astimezone(IST).date() == date(2031, 1, 27)  # 15th trading day after 6 Jan


def test_a_barrier_hit_is_scored_even_when_later_bars_are_missing(db_session):
    """#948 control: missing bars only hold back a time expiry, never a target or stop that did happen."""
    strategy = brain_strategy(db_session, name="fb948-hit")
    inst = instrument(db_session, "FLTHIT", 977303)
    sig = signal(db_session, strategy, inst, D1)
    _plant_bars(db_session, inst, D1, (QUIET, (108.5, 101.0, 107.0)))  # target touched on bar 2, then nothing
    assert evaluate_pending_signals(db_session, now=NOW_LATE) == 1
    assert sig.outcome == "TARGET_HIT"
    assert sig.outcome_pct == pytest.approx(0.08)
