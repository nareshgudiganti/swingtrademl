"""#616 row 1: score_stock against the database (as_of bound, 400-bar window, gate 260, NoScore reasons)."""

from __future__ import annotations

import pandas as pd
import pytest

from swing_trade_ml.core.enums import ModelStatus
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.ml import market_context, predict, scoring
from swing_trade_ml.ml.features import FEATURE_COLUMNS
from swing_trade_ml.ml.scoring import NoScore, NoScoreReason, ScoreResult, score_stock
from test_scoring_parity_616 import _bundle, _context, _ohlcv

SYMBOL = "S616R1CO"
# what market_context returns when a symbol or the watchlist is missing: no rows, right columns
EMPTY_OHLCV = pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume"])
EMPTY_BREADTH = pd.DataFrame(columns=["ts", "breadth_pct_above_sma50", "breadth_advance_pct"])


@pytest.fixture()
def world(db_session, monkeypatch):
    market_context.clear_cache()
    predict.clear_cache()
    stock = _ohlcv(31, n=450)
    ctx = _context(450)
    inst = Instrument(
        instrument_token=616_000_001, exchange="NSE", tradingsymbol=SYMBOL, name=SYMBOL, is_active=True
    )
    db_session.add(inst)
    db_session.flush()
    db_session.add_all(
        Candle(
            instrument_id=inst.id,
            interval="day",
            ts=r.ts.to_pydatetime(),
            open=r.open,
            high=r.high,
            low=r.low,
            close=r.close,
            volume=int(r.volume),
        )
        for r in stock.itertuples()
    )
    model = MLModel(
        name="m616",
        version="v1",
        algorithm="logreg",
        status=ModelStatus.ACTIVE,
        feature_names=list(FEATURE_COLUMNS),
        artifact_path="x",
        label_kind="endpoint",
        metrics={"artifact_sha256": "ab" * 32},
    )
    db_session.add(model)
    db_session.flush()
    bundle = _bundle()
    monkeypatch.setattr(predict, "_get_bundle", lambda m: bundle)
    monkeypatch.setattr(scoring, "_get_bundle", lambda m: bundle)
    monkeypatch.setattr(
        scoring, "load_index_candles", lambda db, interval, upto=None: _bound(ctx, upto).index
    )
    monkeypatch.setattr(
        scoring, "load_sector_candles", lambda db, s, interval, upto=None: _bound(ctx, upto).sector
    )
    monkeypatch.setattr(scoring, "load_vix_candles", lambda db, interval, upto=None: _bound(ctx, upto).vix)
    monkeypatch.setattr(
        scoring, "load_market_breadth", lambda db, interval, upto=None: _bound(ctx, upto).breadth
    )
    monkeypatch.setattr(predict, "load_index_candles", lambda db, interval, upto=None: ctx.index)
    monkeypatch.setattr(predict, "load_sector_candles", lambda db, s, interval, upto=None: ctx.sector)
    monkeypatch.setattr(predict, "load_vix_candles", lambda db, interval, upto=None: ctx.vix)
    monkeypatch.setattr(predict, "load_market_breadth", lambda db, interval, upto=None: ctx.breadth)
    return SimpleWorld(inst, model, stock, bundle)


def _bound(ctx, upto):
    if upto is None:
        return ctx
    f = lambda d: d[d["ts"] <= upto].reset_index(drop=True)  # noqa: E731
    return scoring.ContextFrames(f(ctx.index), f(ctx.sector), f(ctx.vix), f(ctx.breadth))


class SimpleWorld:
    def __init__(self, inst, model, stock, bundle):
        self.inst, self.model, self.stock, self.bundle = inst, model, stock, bundle


def test_score_stock_equals_predict_instrument_and_carries_the_recipe(db_session, world):
    old = predict.predict_instrument(db_session, world.inst, world.model)
    res = score_stock(db_session, world.inst, world.model, caller="B")
    assert isinstance(res, ScoreResult) and old is not None
    assert res.probability == pytest.approx(old.probability, abs=1e-12)
    assert res.ts == old.ts and res.price == old.price
    assert res.predicted_class == old.predicted_class
    r = res.recipe
    assert r.caller == "B" and r.bar_window == "400/400" and r.min_bars_gate == 260
    assert r.obv_basis == scoring.OBV_SERVED
    assert r.model == {
        "id": world.model.id,
        "name": "m616",
        "version": "v1",
        "horizon_days": 15,
        "artifact_sha16": "ab" * 8,
    }
    assert r.scored_bar_ts == old.ts.isoformat()
    assert r.bar_final is True  # a 2020s bar is long settled


def test_as_of_bounds_the_window_and_the_scored_bar(db_session, world):
    cut = world.stock["ts"].iloc[-30]
    res = score_stock(db_session, world.inst, world.model, as_of=cut.to_pydatetime())
    assert isinstance(res, ScoreResult)
    assert res.ts == cut.to_pydatetime()
    assert res.recipe.bar_window == "400/400"


def test_history_gate_260_is_stricter_than_the_old_220(db_session, world):
    cut = world.stock["ts"].iloc[239]  # 240 bars: passes Path B's 220, fails the 260 gate
    out = score_stock(db_session, world.inst, world.model, as_of=cut.to_pydatetime())
    assert isinstance(out, NoScore) and out.reason is NoScoreReason.TOO_LITTLE_HISTORY
    assert predict.predict_instrument.__module__  # sanity: the old scorer exists


def test_no_model_is_a_reason(db_session, world):
    out = score_stock(db_session, world.inst, None)
    assert isinstance(out, NoScore) and out.reason is NoScoreReason.NO_MODEL


def test_a_model_without_artifact_is_no_model(db_session, world):
    world.model.artifact_path = None
    out = score_stock(db_session, world.inst, world.model)
    assert isinstance(out, NoScore) and out.reason is NoScoreReason.NO_MODEL


def test_score_stock_writes_nothing(db_session, world):
    from swing_trade_ml.db.models.ml import Prediction

    before = db_session.query(Prediction).count()
    score_stock(db_session, world.inst, world.model)
    assert db_session.query(Prediction).count() == before


@pytest.mark.parametrize("frame", ["index", "sector", "vix", "breadth"])
def test_an_empty_market_context_frame_is_a_missing_input_not_an_exception(
    db_session, world, monkeypatch, frame
):
    names = {
        "index": ("load_index_candles", lambda db, interval, upto=None: EMPTY_OHLCV),
        "sector": ("load_sector_candles", lambda db, s, interval, upto=None: EMPTY_OHLCV),
        "vix": ("load_vix_candles", lambda db, interval, upto=None: EMPTY_OHLCV),
        "breadth": ("load_market_breadth", lambda db, interval, upto=None: EMPTY_BREADTH),
    }
    attr, fn = names[frame]
    monkeypatch.setattr(scoring, attr, fn)
    out = score_stock(db_session, world.inst, world.model)
    assert isinstance(out, NoScore) and out.reason is NoScoreReason.MISSING_INPUT
    assert out.detail
