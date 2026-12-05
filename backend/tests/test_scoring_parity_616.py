# ruff: noqa: E501 (long test sentences)
"""#616 rows 1-2: the one scoring module and its parity with the two live scorers.

`ml/scoring.py` is imported by nothing yet. Until the live scorers are moved onto it (after 29 Jan 2027),
these tests are what stop `scoring.py`, `ml/predict.py` (Path B) and `strategies/ml_swing.py` (Path A)
drifting apart. Pure tests: no database.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from swing_trade_ml.ml import predict, scoring
from swing_trade_ml.ml.features import FEATURE_COLUMNS, build_features
from swing_trade_ml.ml.scoring import (
    ContextFrames,
    InputRecipe,
    NoScore,
    NoScoreReason,
    score_frame,
)

PKG = Path(scoring.__file__).resolve().parent.parent
NAMES = list(FEATURE_COLUMNS)


def _ohlcv(seed: int, n: int = 520, start: str = "2024-01-01") -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0004, 0.014, n)))
    open_ = close * (1 + rng.normal(0, 0.004, n))
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, 0.006, n)))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, 0.006, n)))
    return pd.DataFrame(
        {
            "ts": pd.bdate_range(start, periods=n, tz="UTC"),
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": rng.integers(50_000, 900_000, n).astype(float),
        }
    )


def _context(n: int = 520) -> ContextFrames:
    index_df, sector_df = _ohlcv(101, n), _ohlcv(202, n)
    vix = _ohlcv(303, n)[["ts", "close"]].assign(close=lambda d: 12 + d["close"] / 20)
    breadth = pd.DataFrame(
        {
            "ts": index_df["ts"],
            "breadth_pct_above_sma50": np.linspace(30, 70, n),
            "breadth_advance_pct": np.linspace(40, 60, n),
        }
    )
    return ContextFrames(index_df, sector_df, vix, breadth)


def _bundle(names=NAMES) -> dict:
    stock, ctx = _ohlcv(5), _context()
    x = build_features(stock, *ctx)[names].dropna().to_numpy(float)
    scaler = StandardScaler().fit(x)
    y = (np.arange(len(x)) % 3 == 0).astype(int)
    est = LogisticRegression(max_iter=500).fit(scaler.transform(x), y)
    return {"feature_names": list(names), "scaler": scaler, "estimator": est}


def _old_logic(df: pd.DataFrame, ctx: ContextFrames, bundle: dict) -> float | None:
    """The scoring steps exactly as written in predict_instrument / MLSwingStrategy.evaluate."""
    featured = build_features(df, *ctx)
    row = featured.iloc[[-1]]
    x = row[bundle["feature_names"]]
    if x.isna().to_numpy().any():
        return None
    x_scaled = bundle["scaler"].transform(x.to_numpy(dtype=np.float64))
    est = bundle["estimator"]
    return (
        float(est.predict_proba(x_scaled)[0, 1])
        if hasattr(est, "predict_proba")
        else float(est.predict(x_scaled)[0])
    )


# --- score_frame parity ---------------------------------------------------------------------------


def test_score_frame_equals_the_old_logic_to_1e_12():
    bundle, ctx, stock = _bundle(), _context(), _ohlcv(7)
    out = score_frame(stock.tail(400).reset_index(drop=True), ctx, bundle)
    assert not isinstance(out, NoScore)
    p, row = out
    assert p == pytest.approx(_old_logic(stock.tail(400).reset_index(drop=True), ctx, bundle), abs=1e-12)
    assert next(iter(row["ts"])) == stock["ts"].iloc[-1]
    assert float(row["close"].iloc[0]) == float(stock["close"].iloc[-1])


def test_score_frame_equals_the_real_predict_instrument(monkeypatch):
    """The real Path B code, with only its database readers replaced, against score_frame."""
    bundle, ctx, stock = _bundle(), _context(), _ohlcv(9)
    inst = SimpleNamespace(id=1, tradingsymbol="TESTCO")
    model = SimpleNamespace(id=1, name="m", version="v1")
    monkeypatch.setattr(
        predict, "load_candles", lambda db, iid, interval, limit: stock.tail(limit).reset_index(drop=True)
    )
    monkeypatch.setattr(predict, "load_index_candles", lambda db, interval: ctx.index)
    monkeypatch.setattr(predict, "load_sector_candles", lambda db, sym, interval: ctx.sector)
    monkeypatch.setattr(predict, "load_vix_candles", lambda db, interval: ctx.vix)
    monkeypatch.setattr(predict, "load_market_breadth", lambda db, interval: ctx.breadth)
    monkeypatch.setattr(predict, "_get_bundle", lambda m: bundle)
    old = predict.predict_instrument(None, inst, model)
    out = score_frame(stock.tail(400).reset_index(drop=True), ctx, bundle)
    assert old is not None and not isinstance(out, NoScore)
    p, row = out
    assert p == pytest.approx(old.probability, abs=1e-12)
    assert {k: float(v) for k, v in row[NAMES].iloc[0].items()} == pytest.approx(old.features, abs=1e-12)


def test_score_frame_equals_the_real_ml_swing_evaluate(monkeypatch):
    from swing_trade_ml.strategies import ml_swing

    bundle, ctx, stock = _bundle(), _context(), _ohlcv(11)
    window = stock.tail(310).reset_index(drop=True)
    monkeypatch.setattr(
        ml_swing, "get_active_model", lambda db, name: SimpleNamespace(id=1, name="m", version="v1")
    )
    monkeypatch.setattr(ml_swing, "_get_bundle", lambda m: bundle)
    monkeypatch.setattr(
        ml_swing, "load_index_candles", lambda db, interval, upto: ctx.index[ctx.index["ts"] <= upto]
    )
    monkeypatch.setattr(
        ml_swing, "load_sector_candles", lambda db, sym, interval, upto: ctx.sector[ctx.sector["ts"] <= upto]
    )
    monkeypatch.setattr(
        ml_swing, "load_vix_candles", lambda db, interval, upto: ctx.vix[ctx.vix["ts"] <= upto]
    )
    monkeypatch.setattr(
        ml_swing, "load_market_breadth", lambda db, interval, upto: ctx.breadth[ctx.breadth["ts"] <= upto]
    )
    strat = ml_swing.MLSwingStrategy.__new__(ml_swing.MLSwingStrategy)
    strat.params = dict(ml_swing.MLSwingStrategy.default_params)
    strat.config = SimpleNamespace(name="t", params=strat.params, exit_confidence=None)
    inst = SimpleNamespace(id=1, tradingsymbol="TESTCO")
    decision = strat.evaluate(window, inst, None)
    assert decision is not None
    out = score_frame(stock.tail(400).reset_index(drop=True), ctx, bundle)
    assert not isinstance(out, NoScore)
    assert decision.features["probability"] == round(out[0], 4)


def test_310_bars_and_400_bars_give_the_same_score_on_synthetic_data():
    """M8 on synthetic candles: the window length does not change the score (differences are warm-up tails)."""
    bundle, ctx, stock = _bundle(), _context(), _ohlcv(13, n=700)
    ctx = _context(700)
    p310 = score_frame(stock.tail(310).reset_index(drop=True), ctx, bundle)
    p400 = score_frame(stock.tail(400).reset_index(drop=True), ctx, bundle)
    assert not isinstance(p310, NoScore) and not isinstance(p400, NoScore)
    assert p310[0] == pytest.approx(p400[0], abs=1e-6)


def test_score_frame_is_pure_and_does_not_mutate_its_inputs():
    bundle, ctx, stock = _bundle(), _context(), _ohlcv(15).tail(400).reset_index(drop=True)
    before = stock.copy()
    a = score_frame(stock, ctx, bundle)
    b = score_frame(stock, ctx, bundle)
    pd.testing.assert_frame_equal(stock, before)
    assert a[0] == b[0]


def test_a_missing_input_is_a_no_score_not_an_imputed_number():
    bundle, ctx = _bundle(), _context()
    short = _ohlcv(17, n=40)  # the 52-week high and long averages are still warming up
    out = score_frame(short, ctx, bundle)
    assert isinstance(out, NoScore) and out.reason is NoScoreReason.MISSING_INPUT
    assert out.reason.value == "missing_input"


def test_predict_proba_less_estimators_use_predict():
    from sklearn.linear_model import Ridge

    bundle, ctx, stock = _bundle(), _context(), _ohlcv(19).tail(400).reset_index(drop=True)
    x = build_features(stock, *ctx)[NAMES].dropna().to_numpy(float)
    bundle["estimator"] = Ridge().fit(bundle["scaler"].transform(x), np.arange(len(x)) % 2)
    out = score_frame(stock, ctx, bundle)
    assert out[0] == pytest.approx(_old_logic(stock, ctx, bundle), abs=1e-12)


def test_reason_codes_are_exactly_the_three_in_the_design():
    assert {r.value for r in NoScoreReason} == {"too_little_history", "missing_input", "no_model"}


# --- constants cannot drift from the live code -----------------------------------------------------


def _predict_source() -> str:
    return (PKG / "ml" / "predict.py").read_text(encoding="utf-8")


def test_the_bar_window_equals_the_literal_in_predict_py():
    m = re.search(r"load_candles\(db, instrument\.id, interval, limit=(\d+)\)", _predict_source())
    assert m, (
        "predict.py no longer loads candles the way this test reads it - update scoring.py and this test together"
    )
    assert scoring.BARS_REQUESTED == int(m.group(1)) == 400


def test_the_legacy_path_b_gate_equals_the_literal_in_predict_py():
    m = re.search(r"if len\(df\) < (\d+):", _predict_source())
    assert m, "predict.py no longer has its history gate in the form this test reads"
    assert scoring.LEGACY_PATH_B_GATE == int(m.group(1)) == 220


def test_the_new_gate_equals_path_a_gate_and_is_never_looser_than_path_b():
    from swing_trade_ml.strategies.ml_swing import MLSwingStrategy

    assert scoring.MIN_BARS_GATE == MLSwingStrategy.min_bars_required(None) == 260
    assert scoring.MIN_BARS_GATE >= scoring.LEGACY_PATH_B_GATE


def test_the_h05_lane_gate_is_the_legacy_path_b_gate():
    from swing_trade_ml.brain.lanes import h05_protocol as h05

    assert h05.MIN_BARS == scoring.LEGACY_PATH_B_GATE


def test_scoring_py_imports_neither_predict_nor_ml_swing():
    tree = ast.parse((PKG / "ml" / "scoring.py").read_text(encoding="utf-8"))
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            mods.add(base)
            mods |= {f"{base}.{a.name}" for a in node.names}
    banned = {"swing_trade_ml.ml.predict", "swing_trade_ml.strategies.ml_swing", "swing_trade_ml.strategies"}
    assert not (mods & banned), mods & banned
    assert not any(m.startswith("swing_trade_ml.strategies") for m in mods)


# Row 6 (#616): the ledger writer imports only InputRecipe / feature_code_sha / two constants to RECORD how a
# score was made, never to score. Paths A, B and C must still not import scoring (rows 9-11, after 29 Jan 2027).
RECORD_ONLY_IMPORTERS = {"services/identity/ledger.py"}
# #697 L2 (owner, 2026-12-05: "start L2 now, switched off"): the per-horizon research scorer is a NEW caller of
# score_stock, behind BRAIN_MULTI_HORIZON (off). It moves none of paths A, B or C onto this module.
SWITCHED_OFF_SCORERS = {"brain/horizon_scores.py"}


def test_nothing_in_the_package_imports_scoring_yet():
    """Only the ledger writer imports it, to record. Rows 9-11 (after 29 Jan 2027) are the PRs that change this."""
    offenders = []
    for path in PKG.rglob("*.py"):
        if path.name == "scoring.py" and path.parent.name == "ml":
            continue
        if path.relative_to(PKG).as_posix() in RECORD_ONLY_IMPORTERS | SWITCHED_OFF_SCORERS:
            continue
        text = path.read_text(encoding="utf-8")
        if re.search(
            r"ml\.scoring\b|from swing_trade_ml\.ml import [^\n]*\bscoring\b|from \.scoring import|from \. import [^\n]*scoring",
            text,
        ):
            offenders.append(str(path.relative_to(PKG)))
    assert offenders == []


# --- recipe -----------------------------------------------------------------------------------------


def _model(**kw) -> dict:
    base: dict = dict(  # noqa: C408
        id=2, name="swing_classifier", version="v7", horizon_days=15, artifact_sha16="0123456789abcdef"
    )
    base.update(kw)
    return base


def _recipe(**kw) -> InputRecipe:
    base: dict = dict(  # noqa: C408
        scorer=scoring.SCORER,
        caller="B",
        obv_basis=scoring.OBV_SERVED,
        bar_window="400/400",
        min_bars_gate=260,
        model=_model(),
        feature_code_sha={
            "ml/features.py": "a" * 64,
            "ml/market_context.py": "b" * 64,
            "ml/sector_map.py": "c" * 64,
        },
        scored_bar_ts="2026-12-03T18:30:00+00:00",
        bar_final=True,
    )
    base.update(kw)
    return InputRecipe(**base)


def test_recipe_id_is_16_hex_and_stable_under_key_order():
    r = _recipe()
    assert re.fullmatch(r"[0-9a-f]{16}", r.recipe_id)
    shuffled = _recipe(
        model={
            "artifact_sha16": "0123456789abcdef",
            "horizon_days": 15,
            "version": "v7",
            "name": "swing_classifier",
            "id": 2,
        },
        feature_code_sha={
            "ml/sector_map.py": "c" * 64,
            "ml/features.py": "a" * 64,
            "ml/market_context.py": "b" * 64,
        },
    )
    assert shuffled.recipe_id == r.recipe_id


def test_recipe_id_ignores_the_two_bar_fields():
    r = _recipe()
    assert _recipe(scored_bar_ts="2026-11-01T18:30:00+00:00", bar_final=False).recipe_id == r.recipe_id
    assert _recipe(scored_bar_ts=None, bar_final=None).recipe_id == r.recipe_id


@pytest.mark.parametrize(
    "change",
    [
        {"scorer": "scoring.score_stock/v2"},
        {"caller": "A"},
        {"obv_basis": scoring.OBV_TRAINING},
        {"bar_window": "400/312"},
        {"min_bars_gate": 220},
        {"model": _model(version="v8")},
        {"model": _model(name="other")},
        {"model": _model(artifact_sha16="fedcba9876543210")},
        {"model": _model(horizon_days=5)},
        {"model": _model(horizon_days=10)},
        {
            "feature_code_sha": {
                "ml/features.py": "d" * 64,
                "ml/market_context.py": "b" * 64,
                "ml/sector_map.py": "c" * 64,
            }
        },
    ],
)
def test_recipe_id_changes_when_any_recipe_field_changes(change):
    assert _recipe(**change).recipe_id != _recipe().recipe_id


def test_recipe_id_ignores_the_database_row_id_but_the_id_is_still_stored():
    a, b = _recipe(model=_model(id=2)), _recipe(model=_model(id=9001))
    assert a.recipe_id == b.recipe_id
    assert a.to_dict()["model"]["id"] == 2 and b.to_dict()["model"]["id"] == 9001


def test_recipe_id_differs_for_5_10_and_15_day_horizons():
    ids = {h: _recipe(model=_model(horizon_days=h)).recipe_id for h in (5, 10, 15)}
    assert len(set(ids.values())) == 3
    assert _recipe(model=_model(horizon_days=5)).to_dict()["model"]["horizon_days"] == 5


def test_feature_code_sha_is_the_same_for_lf_crlf_and_lone_cr_endings():
    lf = b"a = 1\nb = 2\n\nc = 3\n"
    crlf, cr = lf.replace(b"\n", b"\r\n"), lf.replace(b"\n", b"\r")
    assert scoring._sha256_normalised(lf) == scoring._sha256_normalised(crlf)
    assert scoring._sha256_normalised(lf) == scoring._sha256_normalised(cr)
    assert scoring._sha256_normalised(lf) != scoring._sha256_normalised(lf + b"x")


def test_recipe_to_dict_is_json_safe_and_carries_id_and_every_field():
    import json

    d = _recipe().to_dict()
    json.dumps(d)
    assert set(d) == {
        "scorer",
        "caller",
        "obv_basis",
        "bar_window",
        "min_bars_gate",
        "model",
        "feature_code_sha",
        "scored_bar_ts",
        "bar_final",
        "recipe_id",
    }
    assert d["recipe_id"] == _recipe().recipe_id


def test_feature_code_sha_matches_the_h05_pins_method_and_files():
    from swing_trade_ml.brain.lanes import h05_protocol as h05

    sha = scoring.feature_code_sha()
    assert set(sha) == {"ml/features.py", "ml/market_context.py", "ml/sector_map.py"}
    assert sha == {k: h05.FEATURE_CODE_SHA256[k] for k in sha}


def test_the_served_obv_basis_is_what_features_py_computes_today():
    stock, ctx = _ohlcv(21), _context()
    from swing_trade_ml.ml.features import on_balance_volume

    f = build_features(stock, *ctx)
    obv = on_balance_volume(stock["close"], stock["volume"])
    want = obv.diff(10) / stock["volume"].rolling(20).mean().replace(0, np.nan)
    pd.testing.assert_series_equal(f["obv_slope"], want, check_names=False)
    assert scoring.OBV_SERVED == "served_volume_denominator"
