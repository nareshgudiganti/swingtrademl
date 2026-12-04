# ruff: noqa: E501
"""#325: one prediction, every surface (pure tests, no database).

Input recipe for every number below: "as served" (`ml/predict.py`: newest 400 bars, volume-denominator
`obv_slope`), the recipe the live models use today (see #272). A training-recipe score is a different number and is
not compared here.

Three different things share the word "confidence":
  * model score: `round(100 x probability)`, an uncalibrated ranking (5-day model, not a chance);
  * the Brain decision's `confidence`: the model score when `score_source` is set, some other opinion's
    conviction when it is not;
  * the decision word (TRADE/WATCH/WAIT/AVOID): not a number.

Pins say "this already reconciles". Strict xfails (if any remain) say "confirmed mismatch, proposed fix not applied".
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd

from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.contracts import IdeaWord, MarketMode
from swing_trade_ml.brain.modules.m08_decide.engine import IdeaFacts, decide_idea
from swing_trade_ml.brain.modules.m08_decide.policy import DecidePolicy
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import SignalType
from swing_trade_ml.db.models.brain import BrainDecision
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.trading import Strategy as StrategyModel
from swing_trade_ml.services import idea_report
from swing_trade_ml.strategies import ml_swing
from swing_trade_ml.strategies.ml_swing import MLSwingStrategy


def _model():
    return SimpleNamespace(
        name="swing_classifier",
        version="2",
        label_kind="barrier",
        target_return_pct=settings.ML_TARGET_RETURN_PCT,
        stop_return_pct=settings.ML_STOP_RETURN_PCT,
        prediction_horizon_days=settings.ML_PREDICTION_HORIZON_DAYS,
    )


def _candles(bars: int = 280) -> pd.DataFrame:
    closes = [1000.0 - (bars - 1 - i) * 0.5 for i in range(bars)]
    return pd.DataFrame(
        {
            "ts": pd.date_range("2025-01-01", periods=bars, freq="D"),
            "open": closes,
            "high": [x * 1.02 for x in closes],
            "low": [x * 0.98 for x in closes],
            "close": closes,
            "volume": [500_000] * bars,
        }
    )


def _v1_signal(monkeypatch, probability: float):
    """What the version 1 strategy (`ml_swing.evaluate`) records for a stock the model scores `probability`."""
    monkeypatch.setattr(ml_swing, "get_active_model", lambda db, name=None: _model())
    for loader in ("load_index_candles", "load_sector_candles", "load_vix_candles", "load_market_breadth"):
        monkeypatch.setattr(ml_swing, loader, lambda *a, **k: pd.DataFrame())

    def fake_build_features(d, *a, **k):
        featured = d.copy()
        featured["nifty_trend_regime"] = 1.0
        featured["f1"] = 0.5
        return featured

    monkeypatch.setattr(ml_swing, "build_features", fake_build_features)
    monkeypatch.setattr(
        ml_swing,
        "_get_bundle",
        lambda m: {
            "feature_names": ["f1"],
            "scaler": SimpleNamespace(transform=lambda x: x),
            "estimator": SimpleNamespace(predict_proba=lambda x: np.array([[1 - probability, probability]])),
        },
    )
    strategy = MLSwingStrategy(StrategyModel(name="t325", strategy_type="ml_swing", mode="paper", params={}))
    return strategy.evaluate(_candles(), Instrument(instrument_token=1, tradingsymbol="TITAN"), db=None)


# --- v1 path: one prediction, three stored numbers ----------------------------------------------------------------


def test_v1_buy_signal_confidence_and_stock_trail_score_are_the_same_score(monkeypatch):
    """Pin. A BUY signal's `confidence` (3 decimals) and `features.probability` (4 decimals, the number the
    stock trail / score ledger store) give the same 0-100 score."""
    d = _v1_signal(monkeypatch, 0.9123)
    assert d is not None and d.signal == SignalType.BUY
    assert d.features["probability"] == 0.9123
    assert d.confidence == 0.912
    assert round(d.confidence * 100) == round(d.features["probability"] * 100) == 91


def test_v1_exit_signal_confidence_is_the_inverse_of_the_score(monkeypatch):
    """Pin of a CONFIRMED trap: on an EXIT the signal's `confidence` is `1 - probability` (conviction in getting
    out). The model's score on the stock is `features.probability`. A surface that shows `confidence` as 'model
    score' for an EXIT row shows 70 for a stock the model scores 30 (fixed in the Discover list, #325)."""
    d = _v1_signal(monkeypatch, 0.30)
    assert d is not None and d.signal == SignalType.EXIT
    assert d.features["probability"] == 0.3
    assert d.confidence == 0.7
    assert round(d.confidence * 100) != round(d.features["probability"] * 100)


def test_v1_scores_are_stored_at_four_decimals_while_predictions_keep_full_precision(monkeypatch):
    """Pin. The `predictions` table keeps the full probability; the signal / stock-trail copy is rounded to four
    decimals. They differ by under 0.00005, which can move a displayed whole number only at an exact .5 tie."""
    p = 0.844961234
    d = _v1_signal(monkeypatch, p)
    assert d.features["probability"] == round(p, 4) == 0.845
    assert abs(d.features["probability"] - p) < 0.00005 + 1e-12
    assert round(p * 100) == 84  # the `predictions` row shown as a whole number
    assert (
        round(d.features["probability"] * 100) == 84
    )  # Python half-even; the browser rounds this tie up (see UI test)


def test_python_wording_rounds_ties_to_even_and_the_browser_rounds_them_up():
    """Confirmed (reproduction in the vitest file `scoreText.test.ts`): 46 of the 10,001 four-decimal values
    (0.46%) sit on an exact tie. Python's `f"{p:.0%}"`, `f"{p*100:.0f}"` and `round(p*100)` all agree with each
    other (half-even); `Math.round(p*100)` in the browser rounds up, so the Brain's stored line says 84% where the
    stock trail drew 85.

    Fixed on the browser side (#325 P2): `scorePoints` in `frontend/src/trademind/scoreText.ts` now rounds the same
    double half to even, so the screen shows 84 too (pinned by the vitest table generated from Python). The census
    below is kept: it counts how many scores a half-up browser WOULD have shown differently."""
    ties = []
    for x in range(10_001):
        p = round(x / 10_000, 4)
        py = {int(f"{p:.0%}".rstrip("%")), int(f"{p * 100:.0f}"), round(p * 100)}
        assert len(py) == 1, p  # the Python spellings never disagree with each other
        js_like = int(np.floor(p * 100 + 0.5))  # Math.round
        if js_like != py.pop():
            ties.append(p)
    assert len(ties) == 46
    assert 0.845 in ties and 0.6 not in ties


# --- Brain path -----------------------------------------------------------------------------------------------------


def _idea(opinion: c.Opinion) -> IdeaFacts:
    return IdeaFacts(
        symbol="ABC",
        snapshot=c.Snapshot(symbol="ABC", as_of="2026-09-25", close=1000.0, atr_14=20.0),
        opinion=opinion,
        verdict=c.RiskVerdict(symbol="ABC", allowed=True, max_qty=25, reason="ok"),
        quality=c.DataQuality(symbol="ABC", score=1.0, fresh=True),
        stock=c.StockState(symbol="ABC", trend="up", rel_strength_vs_nifty=0.03),
        situations=(),
        recall=None,
        market_mode=MarketMode.NORMAL,
    )


def test_brain_decision_confidence_is_the_model_score_not_the_opinions_conviction():
    """Pin. The model opinion's `confidence` is conviction |2p-1| (0.4 for p=0.7); the Brain decision stores the
    score itself (0.7) and names its source, so the three words 'score', 'conviction' and 'confidence' stay apart."""
    op = c.Opinion(
        source="model",
        symbol="ABC",
        stance=0.4,
        confidence=0.4,
        probability=0.7,
        threshold=0.6,
        reasons=("x",),
    )
    d = decide_idea(_idea(op), DecidePolicy())
    assert d.word is IdeaWord.TRADE
    assert d.confidence == 0.7 and d.confidence_source == "model"
    assert round(d.confidence * 100) == 70


def test_brain_decision_from_a_module_without_a_score_has_no_source():
    """Pin of a CONFIRMED ambiguity: an opinion with no probability gives `confidence` = that opinion's own
    conviction and `confidence_source` None. The number is NOT a model score. Only `idea_report` honours this."""
    op = c.Opinion(source="other", symbol="ABC", stance=0.4, confidence=0.4, reasons=("x",))
    d = decide_idea(_idea(op), DecidePolicy())
    assert d.word is IdeaWord.TRADE
    assert d.confidence == 0.4 and d.confidence_source is None


def test_idea_report_shows_a_score_only_when_the_source_is_named():
    scored = SimpleNamespace(confidence=0.7, score_source="model")
    unsourced = SimpleNamespace(confidence=0.4, score_source=None)
    assert idea_report._score_of(scored) == 70
    assert idea_report._score_of(unsourced) is None


def _stored_decision(**over) -> BrainDecision:
    base = {
        "id": 1,
        "run_id": 1,
        "symbol": "ABC",
        "kind": "idea",
        "word": "TRADE",
        "reasons": ["x"],
        "confidence": 0.7,
        "score_source": "model",
        "qty": 0,
        "evidence_text": "",
    }
    return BrainDecision(**{**base, **over})


def _decision_payload(d: BrainDecision) -> dict:
    from swing_trade_ml.api.v1.endpoints import brain as brain_api
    from swing_trade_ml.brain import score_evidence

    return brain_api._decision_out(d, score_evidence.Choice(None, "unverified_model"), owner=True, db=None)


def test_api_decision_payload_carries_the_score_unchanged_and_never_calls_it_a_chance():
    out = _decision_payload(_stored_decision())
    assert out["confidence"] == 0.7
    assert out["honest_score"]["status"] != "calibrated"  # an uncalibrated model score has no honest chance


def test_api_decision_payload_names_what_the_confidence_is():
    assert _decision_payload(_stored_decision())["score_source"] == "model"
    assert _decision_payload(_stored_decision(score_source=None))["score_source"] is None
