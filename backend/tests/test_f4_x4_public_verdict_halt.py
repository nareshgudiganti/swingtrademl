"""Feature 4 X4: a public stock verdict is never TRADE while the run's banner says NO NEW TRADES.

Ported from the #277 verification test (strict xfail there).
Real pieces: the allocator, M08, the constitution.
"""

from __future__ import annotations

from datetime import UTC, datetime

from swing_trade_ml.brain import constitution
from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.context import BrainContext
from swing_trade_ml.brain.contracts import IdeaWord, MarketMode
from swing_trade_ml.brain.modules.m07_risk.allocator import Candidate
from swing_trade_ml.brain.modules.m08_decide.engine import decide_idea
from swing_trade_ml.services import public_verdict as pv
from test_brain_m08_engine import POLICY, _idea
from test_what_would_change import _account, _allocated

AS_OF = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


def _opinion() -> c.Opinion:
    return c.Opinion(
        source="model", symbol="ABC", stance=0.9, confidence=0.9, probability=0.99, threshold=0.6,
        reasons=("The model scores this stock 99%.",),
    )  # fmt: skip


def _ctx(*, halted: bool) -> BrainContext:
    """Full position slots (a capacity-only refusal), with or without an owner pause."""
    verdicts = _allocated([Candidate("ABC", 1000.0, 0.99, None)], _account(free_slots=0))
    d = decide_idea(_idea(opinion=_opinion(), verdict=verdicts["ABC"]), POLICY)
    ctx = BrainContext(
        request=c.RunRequest(run_id="f4x4", kind="nightly", as_of=AS_OF, universe=("ABC",)),
        reader=None,
        risk_gate_ran=True,
    )
    # A normal run: the market judge and the decision rules answered (A4, #664: a missing M10 means NO NEW TRADES).
    ctx.trace = [
        c.TraceEvent(step="state", module_id="M10", status="used"),
        c.TraceEvent(step="decide", module_id="M08", status="used"),
    ]
    ctx.market = c.MarketState(mode=MarketMode.NORMAL)
    ctx.banner = c.Banner(mode=MarketMode.NORMAL, headline="Normal")
    if halted:
        ctx.system = c.SystemState(entries_halted=True, halt_reason="owner pause")
    ctx.quality["*"] = c.DataQuality(symbol="*", score=1.0, fresh=True)
    ctx.quality["ABC"] = c.DataQuality(symbol="ABC", score=1.0, fresh=True)
    ctx.verdicts["ABC"] = verdicts["ABC"]
    ctx.decisions["ABC"] = d
    constitution.enforce(ctx)
    return ctx


def _public_word(ctx, *, trend="up") -> str:
    d = ctx.decisions["ABC"]
    return pv.stock_verdict(
        kind=d.kind,
        word=d.word.value,
        downgraded_from=d.downgraded_from.value,
        downgrade_reason=d.downgrade_reason,
        reasons=d.reasons,
        banner_mode=ctx.banner.mode.value,
        trend=lambda: trend,
    ).word


def test_a_public_stock_verdict_is_never_trade_while_the_run_banner_is_no_new_trades():
    ctx = _ctx(halted=True)
    assert ctx.banner.mode is MarketMode.NO_NEW_TRADES
    assert ctx.decisions["ABC"].word is IdeaWord.WATCH
    assert _public_word(ctx) == "WATCH"
    assert _public_word(ctx, trend="down") == "WATCH"


def test_control_with_a_normal_banner_a_capacity_only_block_is_still_restored():
    ctx = _ctx(halted=False)
    assert ctx.banner.mode is MarketMode.NORMAL and _public_word(ctx) == "TRADE"


def test_control_a_defensive_banner_still_needs_an_up_trend_proof_to_restore():
    kw = {"kind": "idea", "word": "WATCH", "downgraded_from": "TRADE", "reasons": []}
    reason = _ctx(halted=False).decisions["ABC"].downgrade_reason
    kw["reasons"] = [reason]
    up = pv.stock_verdict(downgrade_reason=reason, banner_mode="DEFENSIVE", trend=lambda: "up", **kw)
    down = pv.stock_verdict(downgrade_reason=reason, banner_mode="DEFENSIVE", trend=lambda: "down", **kw)
    assert up.word == "TRADE" and down.word == "WATCH"
