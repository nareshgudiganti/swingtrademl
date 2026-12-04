# ruff: noqa: E501 (long test sentences)
"""#272: model input verification for the production artifacts 2 (37 inputs), 16 and 17 (46 inputs each).

These tests PIN what the code does on baseline c8f984bd. They change no model behaviour and read no database.
Evidence and the per-input table: docs/model-audit/2026-12-03-272-input-verification.md.

Two kinds of test:
* plain tests pin current behaviour (so a silent change fails CI);
* `xfail(strict=True)` tests state a wished-for property that is NOT true today. When someone fixes the
  behaviour the test starts to pass, strict xfail then FAILS the run, and the author must turn it into a normal
  test on purpose. Nothing here decides which behaviour is right; owner decision D1 does that.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from swing_trade_ml.brain.lanes.h05_features import old_obv_slope
from swing_trade_ml.core import bar_freshness as bf
from swing_trade_ml.core import market_session as ms
from swing_trade_ml.ml import predict as predict_mod
from swing_trade_ml.ml.features import FEATURE_COLUMNS, build_features
from test_h05_historical_features import _historical, _ohlcv

REPO = Path(__file__).resolve().parents[2]
SAVED = json.loads(
    (REPO / "docs/brain/evidence/sector_prep/model2_saved_features_v1.json").read_text("utf-8")
)
MODEL_INPUTS = {
    "model 2": SAVED["model_2"]["feature_names"],
    "model 16": SAVED["model_16"]["feature_names"],
    "model 17": SAVED["model_17"]["feature_names"],
}
IST = ZoneInfo("Asia/Kolkata")


def _context(n: int, ts: pd.Series) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    index_df, sector_df = _ohlcv(101, n), _ohlcv(202, n)
    vix = _ohlcv(303, n)[["ts", "close"]].assign(close=lambda d: 12 + d["close"] / 20)
    breadth = pd.DataFrame({"ts": ts, "breadth_pct_above_sma50": 0.5, "breadth_advance_pct": 0.5})
    return index_df, sector_df, vix, breadth


def _build(stock: pd.DataFrame, n_context: int | None = None) -> pd.DataFrame:
    ctx = _context(n_context or len(stock), _ohlcv(101, n_context or len(stock))["ts"])
    return build_features(stock, *ctx)


# ------------------------------------------------------------------ 1. what the models consume
def test_the_saved_input_lists_have_the_stated_sizes_and_come_from_the_serving_builder():
    assert [len(v) for v in MODEL_INPUTS.values()] == [37, 46, 46]
    for name, cols in MODEL_INPUTS.items():
        assert len(set(cols)) == len(cols), name
        assert set(cols) <= set(FEATURE_COLUMNS), name
        assert [c for c in FEATURE_COLUMNS if c in cols] == cols, f"{name}: saved order is the builder order"
    assert MODEL_INPUTS["model 16"] == MODEL_INPUTS["model 17"]
    assert set(MODEL_INPUTS["model 2"]) < set(MODEL_INPUTS["model 16"])


def test_no_model_reads_sector_vix_or_breadth_inputs_only_the_stock_and_nifty():
    """So the side feeds that could skew (sector map, VIX history, breadth counting) are NOT inputs of 2/16/17."""
    for name, cols in MODEL_INPUTS.items():
        banned = [c for c in cols if c.startswith(("sector_", "vix_", "breadth_"))]
        assert banned == [], f"{name} reads {banned}"
    nifty = {c for c in MODEL_INPUTS["model 16"] if "nifty" in c or c.startswith("relative_strength")}
    assert nifty == {
        "nifty_volatility_20",
        "nifty_trend_regime",
        "relative_strength_5d",
        "relative_strength_20d",
    }
    assert not [c for c in MODEL_INPUTS["model 2"] if "nifty" in c or c.startswith("relative_strength")]


# ------------------------------------------------------------------ 2. training / scoring parity
def test_only_obv_slope_of_the_46_differs_between_the_last_old_formula_builder_and_today():
    """Extends test_h05_historical_features (it compares all shared columns) with the exact 37 / 46 lists."""
    old = _historical()
    stock = _ohlcv(7)
    ctx = _context(len(stock), stock["ts"])
    then, now = old.build_features(stock, *ctx), build_features(stock, *ctx)
    for name, cols in MODEL_INPUTS.items():
        differing = [
            c for c in cols if not np.allclose(then[c].fillna(-9e9), now[c].fillna(-9e9), rtol=1e-12, atol=0)
        ]
        assert differing == ["obv_slope"], name


def test_serving_obv_slope_window_does_not_depend_on_history_length_but_the_training_one_did():
    stock = _ohlcv(11, 900)
    ctx = _context(900, stock["ts"])
    full, window = build_features(stock, *ctx), build_features(stock.iloc[-400:].reset_index(drop=True), *ctx)
    assert full["obv_slope"].iloc[-1] == pytest.approx(window["obv_slope"].iloc[-1], rel=1e-12)
    old_full = old_obv_slope(stock["close"], stock["volume"]).iloc[-1]
    old_400 = old_obv_slope(
        stock["close"].iloc[-400:].reset_index(drop=True), stock["volume"].iloc[-400:].reset_index(drop=True)
    ).iloc[-1]
    assert old_full != pytest.approx(old_400, rel=1e-6), (
        "the training-era OBV level depended on how many bars were loaded"
    )


@pytest.mark.xfail(
    strict=True,
    reason="KNOWN MISMATCH (#272, owner decision D1): models 2/16/17 were trained on obv_slope = 10-day OBV change / "
    "20-day mean OBV LEVEL on full history; serving divides by the 20-day mean VOLUME on the newest 400 bars "
    "(ml/features.py:296-300 since fcaef35, 2026-10-05). Nothing may be changed while the trial is sealed.",
)
def test_serving_obv_slope_equals_the_training_obv_slope_on_a_fixed_series():
    stock = _ohlcv(21, 900)
    ctx = _context(900, stock["ts"])
    served = build_features(stock.iloc[-400:].reset_index(drop=True), *ctx)["obv_slope"].iloc[-1]
    trained = old_obv_slope(stock["close"], stock["volume"]).iloc[-1]  # full history, as in training
    assert served == pytest.approx(trained, rel=1e-6)


def test_the_size_of_the_obv_slope_difference_on_the_fixed_series_is_pinned():
    """Fixed numbers so a later 'fix' or drift is noticed: both values are deterministic (seeded series)."""
    stock = _ohlcv(21, 900)
    ctx = _context(900, stock["ts"])
    served = float(build_features(stock.iloc[-400:].reset_index(drop=True), *ctx)["obv_slope"].iloc[-1])
    trained = float(old_obv_slope(stock["close"], stock["volume"]).iloc[-1])
    assert abs(served - trained) > 0.05  # different scales: whole units apart, not rounding
    assert np.isfinite(served) and np.isfinite(trained)


def test_serving_with_400_bars_changes_no_other_input_versus_full_history():
    """Every one of the 53 builder columns except the old OBV level formula is window safe (EWMs forget fast)."""
    n = 1000
    stock = _ohlcv(5, n)
    ctx = _context(n, stock["ts"])
    full = build_features(stock, *ctx).iloc[-1]
    served = build_features(stock.iloc[-400:].reset_index(drop=True), *ctx).iloc[-1]
    for col in FEATURE_COLUMNS:
        assert served[col] == pytest.approx(full[col], rel=1e-6, abs=1e-9), col


# ------------------------------------------------------------------ 3. point in time
def _cut(stock: pd.DataFrame, upto: int):
    return stock.iloc[:upto].reset_index(drop=True)


@pytest.mark.parametrize("model", list(MODEL_INPUTS))
def test_model_inputs_at_a_bar_do_not_change_when_every_later_bar_is_removed_or_wrecked(model):
    cols = MODEL_INPUTS[model]
    n, t = 700, 520
    stock = _ohlcv(9, n)
    ctx = _context(n, stock["ts"])
    base = build_features(_cut(stock, t + 1), *ctx).set_index("ts")[cols]
    # (a) later stock bars removed vs present
    longer = build_features(stock, *ctx).set_index("ts")[cols].loc[base.index]
    pd.testing.assert_frame_equal(base.iloc[: t - 10], longer.iloc[: t - 10], atol=1e-9, check_dtype=False)
    # (b) every bar after t replaced by wild values, stock and market alike
    wrecked_stock = stock.copy()
    wrecked_ctx = [c.copy() for c in ctx]
    for frame in (wrecked_stock, *wrecked_ctx[:3]):
        for col in [c for c in ("open", "high", "low", "close", "volume") if c in frame.columns]:
            frame.loc[t + 1 :, col] = frame.loc[t + 1 :, col] * 7.3 + 11
    wrecked_ctx[3].loc[t + 1 :, ["breadth_pct_above_sma50", "breadth_advance_pct"]] = 0.99
    after = build_features(wrecked_stock, *wrecked_ctx).set_index("ts")[cols].loc[base.index]
    pd.testing.assert_frame_equal(base, after, atol=1e-9, check_dtype=False)


def test_the_market_join_is_backward_so_a_stock_bar_never_sees_a_later_market_bar():
    stock = _ohlcv(3, 400)
    index_df, *rest = _context(400, stock["ts"])
    base = build_features(stock, index_df, *rest)
    later = index_df.tail(1).assign(ts=lambda d: d["ts"] + pd.Timedelta(days=1), close=1e6)
    extended = build_features(stock, pd.concat([index_df, later], ignore_index=True), *rest)
    for col in MODEL_INPUTS["model 16"]:  # ml/features.py:347 merge_asof(direction="backward")
        assert extended[col].iloc[-1] == pytest.approx(base[col].iloc[-1], rel=1e-12, abs=1e-12), col


# ------------------------------------------------------------------ 4. missing values and warm-up
def test_inputs_need_252_bars_for_model_2_and_272_for_models_16_and_17():
    n = 400
    stock = _ohlcv(7, n)
    f = _build(stock)
    for name, need in (("model 2", 252), ("model 16", 272)):
        ok = f[MODEL_INPUTS[name]].notna().all(axis=1).to_numpy()
        assert not ok[need - 2] and ok[need - 1] and ok[need:].all(), name
    # ml/predict.py:78 only demands 220 bars, so 220..251 / 220..271 bars end in "no score" (NaN guard), never a guess
    assert 220 < 252 < 272


def test_a_zero_volume_window_gives_missing_inputs_not_infinities():
    stock = _ohlcv(7, 400)
    stock.loc[stock.index[-25:], "volume"] = 0.0
    f = _build(stock).iloc[-1]
    assert np.isnan(f["volume_ratio_20"]) and np.isnan(f["obv_slope"])
    assert not np.isinf(f[FEATURE_COLUMNS].astype(float)).any()


class _Spy:
    """Stands in for the saved scaler + estimator; records whether the model was ever asked."""

    def __init__(self):
        self.calls = 0

    def transform(self, x):
        return x

    def predict_proba(self, x):
        self.calls += 1
        return np.array([[0.4, 0.6]])


def _install(monkeypatch, stock: pd.DataFrame, names: list[str]):
    spy = _Spy()
    bundle = {"feature_names": names, "scaler": spy, "estimator": spy}
    ctx = [
        c.assign(ts=stock["ts"].to_numpy()) for c in _context(len(stock), stock["ts"])
    ]  # same calendar/zone as the stock
    monkeypatch.setattr(predict_mod, "_get_bundle", lambda model: bundle)
    monkeypatch.setattr(
        predict_mod,
        "load_candles",
        lambda db, iid, interval, limit=None: stock.tail(limit) if limit else stock,
    )
    monkeypatch.setattr(predict_mod, "load_index_candles", lambda db, interval: ctx[0])
    monkeypatch.setattr(predict_mod, "load_sector_candles", lambda db, sym, interval: ctx[1])
    monkeypatch.setattr(predict_mod, "load_vix_candles", lambda db, interval: ctx[2])
    monkeypatch.setattr(predict_mod, "load_market_breadth", lambda db, interval: ctx[3])
    monkeypatch.setattr(predict_mod, "get_sector_index", lambda symbol: "NIFTY 50")
    return spy


INSTRUMENT = SimpleNamespace(id=1, tradingsymbol="TESTCO")
MODEL = SimpleNamespace(id=2, name="swing_classifier", version="2", artifact_path="x")


def _score(monkeypatch, stock, names):
    spy = _install(monkeypatch, stock, names)
    return predict_mod.predict_instrument(None, INSTRUMENT, MODEL), spy


@pytest.mark.parametrize("model", list(MODEL_INPUTS))
def test_scoring_refuses_when_history_is_too_short_or_an_input_is_still_warming_up(monkeypatch, model):
    names = MODEL_INPUTS[model]
    result, spy = _score(monkeypatch, _ohlcv(7, 219), names)
    assert result is None and spy.calls == 0  # < 220 bars: predict.py:78
    result, spy = _score(monkeypatch, _ohlcv(7, 251), names)
    assert (
        result is None and spy.calls == 0
    )  # 251 bars: high_52w_dist missing, nothing imputed (predict.py:92-96)
    if model != "model 2":
        result, spy = _score(monkeypatch, _ohlcv(7, 271), names)
        assert result is None and spy.calls == 0  # 271 bars: volatility_percentile_rank missing


@pytest.mark.parametrize("model", list(MODEL_INPUTS))
def test_scoring_refuses_one_missing_input_and_never_fills_it(monkeypatch, model):
    stock = _ohlcv(7, 400)
    stock.loc[stock.index[-25:], "volume"] = 0.0
    result, spy = _score(monkeypatch, stock, MODEL_INPUTS[model])
    assert result is None and spy.calls == 0


@pytest.mark.parametrize("model", list(MODEL_INPUTS))
def test_scoring_with_full_inputs_returns_the_inputs_it_used_for_exactly_the_saved_names(monkeypatch, model):
    result, spy = _score(monkeypatch, _ohlcv(7, 400), MODEL_INPUTS[model])
    assert result is not None and spy.calls == 1
    assert list(result.features) == MODEL_INPUTS[model]  # same names, same order as the artifact
    assert result.probability == pytest.approx(0.6)


# ------------------------------------------------------------------ 5. completed candles only
def _session_series(last_day: str, n: int = 400) -> pd.DataFrame:
    stock = _ohlcv(7, n)
    stock["ts"] = pd.bdate_range(end=last_day, periods=n, tz=IST)  # daily candles are stamped IST midnight
    return stock


def test_current_behaviour_scores_the_newest_stored_bar_even_if_it_is_a_forming_one(monkeypatch):
    """No completed-bar check exists in ml/predict.py (load_candles takes whatever is stored, predict.py:77, :90).
    A half-formed last bar (tiny volume, close near the low) is scored like a finished one. Pinned, not endorsed."""
    stock = _session_series("2026-12-01")
    full, _ = _score(monkeypatch, stock, MODEL_INPUTS["model 2"])
    forming = stock.copy()
    last = forming.index[-1]
    forming.loc[last, "volume"] = 0.05 * forming.loc[last, "volume"]
    forming.loc[last, "close"] = forming.loc[last, "low"] * 1.0005
    partial, spy = _score(monkeypatch, forming, MODEL_INPUTS["model 2"])
    assert full is not None and partial is not None and spy.calls == 1
    assert partial.ts.astimezone(IST).date().isoformat() == "2026-12-01"
    assert (
        partial.features["volume_ratio_20"] < 0.3 * full.features["volume_ratio_20"]
    )  # the inputs used the forming bar


def test_the_freshness_contract_calls_a_bar_from_a_session_still_trading_incomplete():
    status = bf.assess(datetime(2026, 12, 1).date(), datetime(2026, 12, 1, 11, 0, tzinfo=IST))
    assert status.status == bf.BarStatus.INCOMPLETE
    after_close = bf.assess(datetime(2026, 12, 1).date(), datetime(2026, 12, 1, 15, 45, tzinfo=IST))
    assert after_close.status == bf.BarStatus.CURRENT
    # and the contract is not wired into scoring: core/bar_freshness.py says the v1 scan and Brain M01 do not use it
    assert "bar_freshness" not in Path(predict_mod.__file__).read_text("utf-8")


@pytest.mark.xfail(
    strict=True,
    reason="NOT TRUE TODAY (#272, #316/#353): ml/predict.py scores the newest stored bar without asking core/bar_freshness "
    "whether it is a finished session; 539 of 637 saved model-2 rows were scored on a bar that was later changed "
    "(docs/model-audit/2026-11-24-score-trace-and-obv-slope.md addendum). Wiring it in touches the sealed trial: "
    "needs the owner's approval.",
)
def test_scoring_refuses_a_bar_from_a_session_that_is_still_trading(monkeypatch):
    monkeypatch.setattr(ms, "_now", lambda: datetime(2026, 12, 1, 11, 0, tzinfo=IST))
    result, _ = _score(monkeypatch, _session_series("2026-12-01"), MODEL_INPUTS["model 2"])
    assert result is None


def test_h05_and_scan_clock_rules_name_the_same_final_bar_time():
    """Daily bars are final from 15:40 IST (market_session.SESSION_FINAL); the 15:42 prediction job runs after it."""
    assert ms.last_closed_trading_day(datetime(2026, 12, 1, 15, 39, tzinfo=IST)).isoformat() == "2026-11-30"
    assert ms.last_closed_trading_day(datetime(2026, 12, 1, 15, 40, tzinfo=IST)).isoformat() == "2026-12-01"
