"""A4 (#261 AC-23): a required check that did not answer gives no new paper entry.

Design: docs/superpowers/specs/2026-12-04-a4-required-check-entry-block-design.md
(owner decisions 4 Dec 2026: Q1 = A, Q2 = A, Q3 = A). Constitution rule C13 caps TRADE at WATCH when the
decision rules (M08) did not answer (G1) or the score's model version is unknown (G2); C2 turns a missing
market judge (M10) into NO NEW TRADES (G3).
Holdings are never touched, and nothing ever becomes bolder.

Pure: hand-built contexts, no database.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from itertools import product
from types import SimpleNamespace

import pytest

from swing_trade_ml.brain import constitution, evidence
from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.context import BrainContext
from swing_trade_ml.brain.contracts import HoldingWord, IdeaWord, MarketMode, rank
from swing_trade_ml.brain.modules.m08_decide.policy import DecidePolicy

AS_OF = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
SYMBOL, HELD = "AAA", "HLD"

MODEL = SimpleNamespace(
    id=2,
    name="swing_classifier",
    version="v3",
    metrics={},
    feature_names=["rsi_14"],
    label_kind="endpoint",
    prediction_horizon_days=5,
    target_return_pct=0.02,
    stop_return_pct=None,
)


class _Reader:
    """Only what `score_evidence.scoring_model` reads: a live reader with or without a loaded model."""

    live = True

    def __init__(self, model):
        self._model_loaded = model is not None
        self._model = model


def _event(step: str, module_id: str, status: str) -> c.TraceEvent:
    return c.TraceEvent(step=step, module_id=module_id, status=status)


def _trace(*, m08: str = "used", m10: str = "used") -> list[c.TraceEvent]:
    """A run trace. `used` = the module answered; `fallback` / `shadow` / `skipped` / `rejected` = it did not;
    `absent` = no such module, so the step's fallback answered."""
    events = [_event("perceive", "M01", "used"), _event("risk", "M07", "used")]
    for step, mid, status in (("state", "M10", m10), ("decide", "M08", m08)):
        if status == "absent":
            events.append(_event(step, "fallback", "fallback"))
        else:
            events.append(_event(step, mid, status))
            if status != "used":
                events.append(_event(step, "fallback", "fallback"))
    return events


def _trade(symbol: str = SYMBOL) -> c.Decision:
    return c.Decision(
        symbol=symbol,
        kind="idea",
        word=IdeaWord.TRADE,
        reasons=("Model score 82 is above the buy level 60.",),
        entry_low=99.0,
        entry_high=100.0,
        stop=96.0,
        target=108.0,
        qty=5,
    )


def _ctx(
    *,
    m08: str = "used",
    m10: str = "used",
    model=MODEL,
    source: str = "model",
    evidence_rows: str = "",
    banner: MarketMode = MarketMode.NORMAL,
    word: IdeaWord = IdeaWord.TRADE,
    holding: HoldingWord | None = HoldingWord.HOLD,
) -> BrainContext:
    universe = (SYMBOL, HELD) if holding is not None else (SYMBOL,)
    ctx = BrainContext(
        request=c.RunRequest(run_id="a4", kind="nightly", as_of=AS_OF, universe=universe),
        reader=_Reader(model),
        risk_gate_ran=True,
        holdings=(c.Holding(symbol=HELD, qty=3, avg_price=100.0),) if holding is not None else (),
    )
    ctx.trace = _trace(m08=m08, m10=m10)
    ctx.quality = {SYMBOL: c.DataQuality(symbol=SYMBOL, score=1.0, fresh=True)}
    ctx.verdicts = {SYMBOL: c.RiskVerdict(symbol=SYMBOL, allowed=True, max_qty=10, reason="Within limits")}
    ctx.opinions = [
        c.Opinion(
            source=source,
            symbol=SYMBOL,
            stance=0.64,
            confidence=0.64,
            probability=0.82,
            threshold=0.6,
            horizon_days=5,
            evidence=evidence_rows,
            reasons=("Test score.",),
        )
    ]
    ctx.banner = c.Banner(mode=banner, headline="Test market.")
    ctx.market = c.MarketState(mode=banner, reasons=("Test market.",))
    d = _trade()
    ctx.decisions = {SYMBOL: d if word is IdeaWord.TRADE else replace(d, word=word)}
    if holding is not None:
        ctx.decisions[HELD] = c.Decision(symbol=HELD, kind="holding", word=holding, reasons=("On track.",))
    return ctx


def _run(ctx: BrainContext) -> BrainContext:
    constitution.enforce(ctx)
    return ctx


# ---------------------------------------------------------------- the normal case does not change (T5)


def test_all_required_checks_answered_keeps_the_trade():
    ctx = _run(_ctx())
    d = ctx.decisions[SYMBOL]
    assert d.word is IdeaWord.TRADE
    assert ctx.banner.mode is MarketMode.NORMAL
    assert d.qty == 5


def test_a_combined_opinion_with_evidence_needs_no_model_record():
    ctx = _run(_ctx(model=None, source="combined", evidence_rows="M06: momentum and model agree"))
    assert ctx.decisions[SYMBOL].word is IdeaWord.TRADE


# ---------------------------------------------------------------- G1: decision rules did not answer (T1, T2)


@pytest.mark.parametrize("m08", ["fallback", "shadow", "skipped", "rejected", "absent"])
def test_decision_rules_not_answering_caps_the_trade_at_watch(m08):
    ctx = _run(_ctx(m08=m08))
    d = ctx.decisions[SYMBOL]
    assert d.word is IdeaWord.WATCH
    assert d.reasons[0] == constitution.DECISION_RULES_MISSING


def test_no_decide_event_at_all_counts_as_not_answered():
    ctx = _ctx()
    ctx.trace = [e for e in ctx.trace if e.step != "decide"]
    assert _run(ctx).decisions[SYMBOL].word is IdeaWord.WATCH


# ---------------------------------------------------------------- G2: unknown model identity (T3)


def test_unknown_scoring_model_caps_the_trade_at_watch():
    ctx = _run(_ctx(model=None))
    d = ctx.decisions[SYMBOL]
    assert d.word is IdeaWord.WATCH
    assert d.reasons[0] == constitution.MODEL_UNKNOWN


def test_a_model_without_a_version_counts_as_unknown():
    ctx = _run(_ctx(model=replace_ns(MODEL, version="")))
    assert ctx.decisions[SYMBOL].reasons[0] == constitution.MODEL_UNKNOWN


def test_a_combined_opinion_without_evidence_counts_as_unknown():
    ctx = _run(_ctx(model=None, source="combined", evidence_rows=""))
    assert ctx.decisions[SYMBOL].word is IdeaWord.WATCH


def replace_ns(ns: SimpleNamespace, **kw) -> SimpleNamespace:
    return SimpleNamespace(**{**vars(ns), **kw})


# ---------------------------------------------------------------- G3: market judge did not answer (T4)


@pytest.mark.parametrize("m10", ["fallback", "shadow", "skipped", "rejected", "absent"])
def test_market_judge_not_answering_means_no_new_trades(m10):
    ctx = _run(_ctx(m10=m10, banner=MarketMode.DEFENSIVE))
    assert ctx.banner.mode is MarketMode.NO_NEW_TRADES
    assert ctx.banner.headline == constitution.MARKET_JUDGE_MISSING
    d = ctx.decisions[SYMBOL]
    assert d.word is IdeaWord.WATCH
    assert d.reasons[0] == constitution.MARKET_JUDGE_MISSING


# ---------------------------------------------------------------- order of reasons


def test_the_risk_gate_reason_still_comes_first():
    ctx = _ctx(m08="fallback", model=None)
    ctx.verdicts = {SYMBOL: c.RiskVerdict(symbol=SYMBOL, allowed=False, max_qty=0, reason="Sector full")}
    assert _run(ctx).decisions[SYMBOL].reasons[0] == constitution.NOT_APPROVED


def test_decision_rules_reason_comes_before_model_identity():
    assert _run(_ctx(m08="fallback", model=None)).decisions[SYMBOL].reasons[0] == (
        constitution.DECISION_RULES_MISSING
    )


# ---------------------------------------------------------------- holdings and other words (T7, T8)

GAPS = list(product(("used", "fallback"), ("used", "fallback"), (MODEL, None)))


@pytest.mark.parametrize(("m08", "m10", "model"), GAPS)
@pytest.mark.parametrize("holding", list(HoldingWord))
def test_holdings_are_never_touched(m08, m10, model, holding):
    ctx = _run(_ctx(m08=m08, m10=m10, model=model, holding=holding))
    assert ctx.decisions[HELD].word is holding


@pytest.mark.parametrize(("m08", "m10", "model"), GAPS)
@pytest.mark.parametrize("word", list(IdeaWord))
def test_never_bolder_and_only_trade_moves(m08, m10, model, word):
    clean = _run(_ctx(word=word))
    gapped = _run(_ctx(m08=m08, m10=m10, model=model, word=word))
    d = gapped.decisions[SYMBOL]
    assert rank(d.word) <= rank(clean.decisions[SYMBOL].word)
    assert rank(gapped.banner.mode) <= rank(clean.banner.mode)
    if word is not IdeaWord.TRADE:
        assert d.word is word
    if d.word is IdeaWord.TRADE:
        assert d.qty <= clean.decisions[SYMBOL].qty


@pytest.mark.parametrize(("m08", "m10", "model"), GAPS)
def test_running_the_constitution_twice_changes_nothing(m08, m10, model):
    once = _run(_ctx(m08=m08, m10=m10, model=model))
    first = dict(once.decisions)
    banner = once.banner
    constitution.enforce(once)
    assert once.decisions == first
    assert once.banner.mode is banner.mode


# ---------------------------------------------------------------- parity with the evidence record (T6)

REQUIRED_GAPS = {"decision_rules", "prediction_identity", "market_state"}


@pytest.mark.parametrize(("m08", "m10", "model"), GAPS)
def test_capped_exactly_when_the_evidence_record_has_a_required_gap(m08, m10, model):
    """Before the constitution: which of the three checks is UNAVAILABLE. After: capped iff any is."""
    ctx = _ctx(m08=m08, m10=m10, model=model)
    before = ctx.decisions[SYMBOL]
    score_model = evidence_score_model(model)
    records = evidence.decision_checks(
        ctx, before, score_model=score_model, policy=DecidePolicy(), sector_gate_top_n=3, playbook_gate=False
    )
    gaps = {r["check"] for r in records if r["required"] and r["state"] == evidence.UNAVAILABLE}
    after = _run(ctx).decisions[SYMBOL]
    assert (after.word is IdeaWord.WATCH) == bool(gaps & REQUIRED_GAPS), gaps


def evidence_score_model(model) -> dict | None:
    from swing_trade_ml.brain.score_evidence import model_identity

    return model_identity(model)
