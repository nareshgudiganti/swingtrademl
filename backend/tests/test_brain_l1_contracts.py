"""#697 L1: an opinion says which horizon, model and prediction it is. Unknown stays None, never 15."""

from __future__ import annotations

import inspect

from brain_fakes import FAKE_MODEL, FakeReader, request
from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain import fallbacks
from swing_trade_ml.brain.context import BrainContext
from swing_trade_ml.brain.modules.m06_reason import module as m06
from swing_trade_ml.brain.modules.m06_reason.trainer import LABEL_HORIZON_DAYS
from swing_trade_ml.ml.features import build_label


def test_a_bare_opinion_knows_nothing_about_its_horizon_or_model():
    o = c.Opinion(source="model", symbol="ABC", stance=0.1, confidence=0.1, reasons=("x",))
    assert (o.horizon_days, o.model_id, o.model_name, o.model_version) == (None, None, None, None)
    assert (o.label_kind, o.target_pct, o.stop_pct) == (None, None, None)


def test_the_active_models_opinion_carries_its_identity_and_question():
    reader = FakeReader(probabilities={"ABC": 0.9})
    (o,) = fallbacks.reason(BrainContext.start(request(universe=("ABC",)), reader)).opinions
    assert (o.horizon_days, o.model_id, o.model_name, o.model_version) == (5, 1, "swing_classifier", "v1")
    assert (o.label_kind, o.target_pct, o.stop_pct) == (FAKE_MODEL.label_kind, 0.02, None)


def test_an_unreadable_model_leaves_every_identity_field_unknown():
    reader = FakeReader(probabilities={"ABC": 0.9}, model=None)
    (o,) = fallbacks.reason(BrainContext.start(request(universe=("ABC",)), reader)).opinions
    assert (o.horizon_days, o.model_id, o.model_name, o.model_version, o.label_kind) == (None,) * 5


def test_the_combiner_states_the_label_it_was_trained_on():
    label = inspect.signature(build_label).parameters
    assert label["horizon_days"].default == LABEL_HORIZON_DAYS
    assert label["target_return"].default == m06.LABEL_TARGET_PCT
    assert label["stop_return"].default == m06.LABEL_STOP_PCT
