"""#697 L1: with the switch on, one opinion is kept per (source, symbol, horizon). The experiment's own
opinion list is the same with the switch on or off, so a second horizon can never speak in its place."""

from __future__ import annotations

from dataclasses import replace

from brain_fakes import FakeReader, request
from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.context import BrainContext
from swing_trade_ml.brain.module import Manifest, Step
from swing_trade_ml.core.config import Settings


def _op(horizon: int | None, score: float = 0.9, source: str = "model") -> c.Opinion:
    return c.Opinion(
        source=source,
        symbol="ABC",
        stance=0.5,
        confidence=0.5,
        reasons=("x",),
        probability=score,
        horizon_days=horizon,
    )


def _ctx(multi: bool) -> BrainContext:
    ctx = BrainContext.start(replace(request(), multi_horizon=multi), FakeReader())
    ctx.merge(c.Contribution(opinions=(_op(5, 0.9),)))
    ctx.merge(c.Contribution(opinions=(_op(10, 0.4), _op(15, 0.2))))
    ctx.merge(c.Contribution(opinions=(_op(5, 0.1),)))
    return ctx


def test_the_switch_is_off_by_default():
    assert Settings.model_fields["BRAIN_MULTI_HORIZON"].default is False
    assert request().multi_horizon is False


def test_switch_off_keeps_no_per_horizon_opinions():
    ctx = _ctx(False)
    assert ctx.horizon_opinions == {}
    assert [(o.horizon_days, o.probability) for o in ctx.opinions] == [(5, 0.9)]


def test_switch_on_keeps_the_first_opinion_of_every_horizon():
    ctx = _ctx(True)
    assert {k: o.probability for k, o in ctx.horizon_opinions.items()} == {
        ("model", "ABC", 5): 0.9,
        ("model", "ABC", 10): 0.4,
        ("model", "ABC", 15): 0.2,
    }
    assert ctx.opinions == _ctx(False).opinions


def test_a_module_reading_opinions_may_read_them_per_horizon():
    manifest = Manifest(id="T", name="t", step=Step.DECIDE, kind="step", version="1", reads=("Opinion@1",))
    assert len(_ctx(True).view_for(manifest).horizon_opinions) == 3
