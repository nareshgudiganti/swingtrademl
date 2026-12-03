# ruff: noqa: E501, N812 (short module aliases and long fixed symbol lists, as in the lane files)
"""#272 D1-A research run (mid-cap M and small-cap S candidates): pure rules, fingerprints and a synthetic end-to-end run. No database."""

from __future__ import annotations

import contextlib
import json
from datetime import date

import numpy as np
import pandas as pd
import pytest

from swing_trade_ml.brain.lanes import h05_protocol as P
from swing_trade_ml.brain.lanes import r4_5d as X
from swing_trade_ml.brain.lanes import r4_5d_run as B
from swing_trade_ml.brain.lanes import r4_d1a as D
from swing_trade_ml.brain.lanes import r4_d1a_run as run
from swing_trade_ml.ml import model_card
from swing_trade_ml.ml.features import FEATURE_COLUMNS, build_features, on_balance_volume

# ------------------------------------------------------------------ feature set: the 46 inputs of models 16 and 17


def test_46_inputs_are_in_todays_builder_order_and_are_models_2s_37_plus_nine():
    assert len(D.FEATURE_NAMES) == 46 and len(set(D.FEATURE_NAMES)) == 46
    assert list(D.FEATURE_NAMES) == [c for c in FEATURE_COLUMNS if c in set(D.FEATURE_NAMES)]
    assert list(D.FEATURE_NAMES[:22]) == list(FEATURE_COLUMNS[:22])
    nine = {
        "days_since_52w_high", "days_since_52w_low", "streak", "volatility_percentile_rank", "cmf_20",
        "relative_strength_5d", "relative_strength_20d", "nifty_volatility_20", "nifty_trend_regime",
    }  # fmt: skip
    model2_37 = set(D.FEATURE_NAMES) - nine
    assert len(model2_37) == 37
    # no sector, VIX or breadth input (the models read NIFTY and the stock's own candles only)
    assert not any(n.startswith(("sector_", "vix_", "breadth_")) for n in D.FEATURE_NAMES)


def test_obv_slope_is_the_volume_denominator_formula_and_independent_of_window_length():
    c = model_card.synthetic_candles(0.0, 900)
    full = X.corrected_obv_slope(c["close"], c["volume"])
    obv = on_balance_volume(c["close"], c["volume"])
    pd.testing.assert_series_equal(full, obv.diff(10) / c["volume"].rolling(20).mean(), check_names=False)
    tail = c.iloc[-D.OBV_WINDOW_BARS :]
    windowed = X.corrected_obv_slope(
        tail["close"].reset_index(drop=True), tail["volume"].reset_index(drop=True)
    )
    np.testing.assert_allclose(windowed.iloc[-60:].to_numpy(), full.iloc[-60:].to_numpy(), rtol=1e-9)


def test_all_46_inputs_agree_between_400_bar_window_and_full_history():
    n = 700
    c = model_card.synthetic_candles(0.0, n)
    idx, sec = model_card.synthetic_candles(1.1, n), model_card.synthetic_candles(2.2, n)
    for f in (c, idx, sec):
        f["ts"] = pd.bdate_range("2022-01-03", periods=n, tz="UTC")
    vix = idx[["ts", "close"]]
    breadth = pd.DataFrame({"ts": c["ts"], "breadth_pct_above_sma50": 0.5, "breadth_advance_pct": 0.5})
    full = X.research_features(c, idx, sec, vix, breadth)[list(D.FEATURE_NAMES)]
    win = X.research_features(c.iloc[-D.OBV_WINDOW_BARS :], idx, sec, vix, breadth)[list(D.FEATURE_NAMES)]
    a, b = win.iloc[-1].to_numpy(float), full.iloc[-1].to_numpy(float)
    ok = np.isfinite(a) & np.isfinite(b)
    assert ok.all()
    np.testing.assert_allclose(a, b, rtol=1e-6, atol=1e-9)
    # and the corrected slope differs from the builder's training-era (level-denominator) one
    base = build_features(c, idx, sec, vix, breadth)
    assert base["obv_slope"].iloc[-1] == pytest.approx(
        full["obv_slope"].iloc[-1]
    )  # today's serving = the consistent formula


def test_feature_set_fingerprint_is_stable_and_differs_from_the_53_input_version():
    a = D.feature_set_fingerprint()
    assert a == D.feature_set_fingerprint()
    assert a["version"] == "r4-fs46-obvvol-v1"
    assert a["fingerprint_sha256"] != X.feature_set_fingerprint()["fingerprint_sha256"]


# ------------------------------------------------------------------ universes and groups


def test_universes_are_frozen_sorted_unique_and_disjoint_from_each_other_and_from_large():
    assert len(D.MID_UNIVERSE) == 148 and len(D.SMALL_UNIVERSE) == 102
    for u in (D.MID_UNIVERSE, D.SMALL_UNIVERSE):
        assert list(u) == sorted(set(u))
    assert not set(D.MID_UNIVERSE) & set(D.SMALL_UNIVERSE)
    assert not set(D.MID_UNIVERSE) & set(X.UNIVERSE)
    assert not set(D.SMALL_UNIVERSE) & set(X.UNIVERSE)
    assert set(D.AMBIGUOUS_EXCLUDED) == {"BLUESTARCO", "JYOTHYLAB"}
    assert not set(D.AMBIGUOUS_EXCLUDED) & (set(D.MID_UNIVERSE) | set(D.SMALL_UNIVERSE))


def test_models_16_and_17_training_symbols_are_inside_their_group_lists_except_the_two_ambiguous():
    m24 = {"AUROPHARMA", "BHEL", "BSE", "COFORGE", "DIXON", "FEDERALBNK", "FORTIS", "GVT&D", "IDFCFIRSTB", "INDUSTOWER", "LAURUSLABS", "LUPIN", "MARICO", "MFSL", "MOTILALOFS", "NAUKRI", "PAYTM", "PERSISTENT", "POLICYBZR", "POLYCAB", "POWERINDIA", "SUNDARMFIN", "SUZLON", "YESBANK"}  # fmt: skip
    assert m24 <= set(D.MID_UNIVERSE)
    s30_in = {"CENTURYPLY", "CLEAN", "CREDITACC", "CYIENT", "FINEORG", "GALAXYSURF", "GESHIP", "GREENPANEL", "GRINDWELL", "HAPPSTMNDS", "KFINTECH", "LATENTVIEW", "NAVINFLUOR", "NEULANDLAB", "POLYMED", "RAILTEL", "RATNAMANI", "RKFORGE", "ROUTE", "SCHAEFFLER", "SHYAMMETL", "SUPRIYA", "SYMPHONY", "TIINDIA", "TRIVENI", "TTKPRESTIG", "VIPIND", "ZFCVINDIA"}  # fmt: skip
    assert s30_in <= set(D.SMALL_UNIVERSE)


def test_costs_and_served_models_match_the_h05_protocol():
    for g in D.GROUPS:
        assert D.common(g)["costs"]["slippage_bps_per_side"] == P.SLIPPAGE_BPS[g]
        assert D.SERVED[g]["model_id"] == P.EXPECTED_MODELS[g]["id"]
        assert D.SERVED[g]["artifact_sha256"] == P.EXPECTED_MODELS[g]["sha256"]
    assert P.SLIPPAGE_BPS["mid"] < P.SLIPPAGE_BPS["small"]
    assert X.HORIZON == 5


def test_served_last_training_day_is_registry_train_end_in_ist():
    # registry train_end 2025-10-28 18:30 UTC -> 2025-10-29 IST; 2025-11-05 18:30 UTC -> 2025-11-06 IST
    assert D.SERVED["mid"]["last_train_day"] == date(2025, 10, 29)
    assert D.SERVED["small"]["last_train_day"] == date(2025, 11, 6)


def test_candidates_are_exactly_two_lightgbm_with_the_served_models_settings():
    assert set(D.CANDIDATES) == {"M", "S"}
    for cid, g in (("M", "mid"), ("S", "small")):
        c = D.CANDIDATES[cid]
        assert c["group"] == g and c["algorithm"] == "lightgbm" and c["features"] == D.FEATURE_SET_VERSION
        assert c["params"]["n_estimators"] == 400 and c["params"]["class_weight"] == "balanced"
        assert c["params"]["deterministic"] is True and c["params"]["random_state"] == 42


def test_config_fingerprints_change_with_any_setting_and_are_distinct():
    fp = D.config_fingerprints()
    assert len(set(fp.values())) == 4 and set(fp) == {"M", "S", "C1_mid", "C1_small"}
    tweaked = {**D.CANDIDATES["M"], "params": {**D.LGBM_PARAMS, "n_estimators": 401}}
    assert D.config_fingerprint("M", "mid", tweaked) != fp["M"]
    assert fp == D.config_fingerprints()


# ------------------------------------------------------------------ the committed pre-registration matches the code


def test_committed_preregistration_fingerprints_match_the_code_when_present():
    import pathlib

    p = (
        pathlib.Path(__file__).resolve().parents[2]
        / "docs"
        / "model-audit"
        / "2026-12-03-d1a-fingerprints.json"
    )
    if not p.exists():
        pytest.skip("pre-registration not written yet")
    pre = json.loads(p.read_text(encoding="utf-8"))
    assert pre["feature_set"] == D.feature_set_fingerprint()
    assert pre["config_sha256"] == D.config_fingerprints()
    assert pre["universe_sha256"] == {g: D.universe_sha256(g) for g in D.GROUPS}
    assert pre["rule_sha256"] == X.COMMON["rule_sha256"]
    assert pre["experiment"] == D.EXPERIMENT


# ------------------------------------------------------------------ runner: refusal and an end-to-end synthetic run


def _candles(shift: float, n: int) -> pd.DataFrame:
    c = model_card.synthetic_candles(shift, n)
    c["ts"] = pd.bdate_range("2022-01-03", periods=n, tz="UTC")
    return c


def _synthetic_inputs(n: int = 1100, n_syms: int = 12):
    syms = [f"S{i:02d}" for i in range(n_syms)]
    idx = _candles(9.9, n)
    inp = B.Inputs(
        sessions=sorted({B._day(t) for t in idx["ts"]}),
        candles={s: _candles(0.37 * k, n) for k, s in enumerate(syms)},
        index_df=idx,
        vix_df=_candles(3.3, n)[["ts", "close"]].assign(close=lambda d: 12 + d["close"] / 20),
        breadth_df=pd.DataFrame(
            {"ts": idx["ts"], "breadth_pct_above_sma50": 0.5, "breadth_advance_pct": 0.5}
        ),
        sector_of=dict.fromkeys(syms, "SEC"),
        sector_dfs={"SEC": _candles(2.2, n)},
    )
    return inp, syms


def _patch_for_synthetic(monkeypatch, inp, syms):
    from lightgbm import LGBMClassifier
    from sklearn.preprocessing import StandardScaler

    monkeypatch.setitem(D.UNIVERSES, "mid", tuple(syms))
    monkeypatch.setitem(D.SERVED["mid"], "last_train_day", inp.sessions[620])
    rng = np.random.default_rng(1)
    xf = rng.normal(size=(300, 46))
    sc = StandardScaler().fit(xf)
    est = LGBMClassifier(n_estimators=5, verbose=-1).fit(sc.transform(xf), (xf[:, 0] > 0).astype(int))
    bundle = {"estimator": est, "scaler": sc, "feature_names": list(D.FEATURE_NAMES)}
    monkeypatch.setattr(run, "load_served", lambda path, group: bundle)


def test_run_group_refuses_a_mismatched_preregistration_before_any_work(tmp_path, monkeypatch):
    inp, syms = _synthetic_inputs(n=40)
    monkeypatch.setitem(D.UNIVERSES, "mid", tuple(syms))
    monkeypatch.setattr(run, "build_panel", lambda *a, **k: pytest.fail("work started despite a mismatch"))
    pre = {**run.fingerprints(inp), "data_snapshot_sha256": "0" * 64}
    with pytest.raises(run.PreregMismatchError, match="data_snapshot_sha256"):
        run.run_group(inp, "mid", tmp_path / "out", tmp_path / "m.joblib", prereg=pre)
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(
    "key", ["config_sha256", "code_sha256", "universe_sha256", "feature_set", "rule_sha256"]
)
def test_every_fingerprint_key_is_checked(key):
    inp, _ = _synthetic_inputs(n=40)
    now = run.fingerprints(inp)
    assert run.prereg_mismatch(now, now) == []
    assert run.prereg_mismatch({**now, key: "changed"}, now) == [key]


def test_cli_exits_3_on_mismatch_and_writes_nothing(tmp_path, monkeypatch, capsys):
    inp, syms = _synthetic_inputs(n=40)
    monkeypatch.setitem(D.UNIVERSES, "mid", tuple(syms))
    monkeypatch.setenv("D1A_DATABASE_URL", "unused")
    monkeypatch.setattr(run, "readonly_session", lambda url: contextlib.nullcontext())
    monkeypatch.setattr(run, "load_inputs", lambda db: inp)
    pre = tmp_path / "pre.json"
    pre.write_text(json.dumps({**run.fingerprints(inp), "code_sha256": {}}), encoding="utf-8")
    code = run.main(
        [
            "run",
            "--group",
            "mid",
            "--out",
            str(tmp_path / "o"),
            "--prereg",
            str(pre),
            "--model16",
            "x",
            "--model17",
            "y",
        ]
    )
    assert code == 3
    assert "refusing to run" in capsys.readouterr().err
    assert not (tmp_path / "o").exists()


def test_cli_needs_the_database_variable(monkeypatch, capsys):
    monkeypatch.delenv("D1A_DATABASE_URL", raising=False)
    assert run.main(["fingerprint"]) == 2


def test_code_fingerprint_covers_the_new_and_reused_modules():
    fp = run.code_fingerprint()
    assert fp == run.code_fingerprint() and len(fp["combined_sha256"]) == 64
    for rel in (
        "brain/lanes/r4_d1a.py",
        "brain/lanes/r4_d1a_run.py",
        "brain/lanes/r4_5d.py",
        "ml/features.py",
        "brain/lanes/h05_rules.py",
    ):
        assert rel in fp["files"]


def test_run_group_end_to_end_on_synthetic_data_is_reproducible(tmp_path, monkeypatch):
    inp, syms = _synthetic_inputs()
    _patch_for_synthetic(monkeypatch, inp, syms)
    pre = run.fingerprints(inp)
    a = run.run_group(inp, "mid", tmp_path / "a", tmp_path / "m.joblib", prereg=pre)
    b = run.run_group(inp, "mid", tmp_path / "b", tmp_path / "m.joblib", prereg=pre)
    assert a["metrics_sha256"] == b["metrics_sha256"]
    held, full = a["windows"]["W_HELD"], a["windows"]["W_FULL"]
    assert len(held["runs"]) == 3 and len(full["runs"]) >= 3
    assert set(held["candidates"]) == {"C1", "M", "MOM"}
    assert "M_minus_MOM" in held["comparisons"] and "M_minus_C1" in held["comparisons"]
    # the held-out window starts 11 sessions after the served model's last training row
    sessions = inp.sessions
    assert held["runs"][0][0] == sessions[620 + 5 + 5 + 1].isoformat()
    cards = [x["card"] for x in a["artifacts"]]
    assert len(cards) == 3 + len(full["runs"])
    assert all(c["artifact_sha256"] and c["feature_set"]["version"] == D.FEATURE_SET_VERSION for c in cards)
    assert all(c["label"]["kind"] == "endpoint" and c["candidate"]["group"] == "mid" for c in cards)
    for c in cards:  # every training row ends before the first test day (purge + embargo)
        start = date.fromisoformat(a["windows"][c["candidate"]["window"]]["runs"][c["candidate"]["run"]][0])
        assert pd.Timestamp(c["data_window"]["train_end"]).date() < start
    assert a["window_equivalence"]["max_relative_difference"] < 1e-6


def test_window_equivalence_reports_a_tiny_difference():
    inp, syms = _synthetic_inputs(n=600, n_syms=4)
    out = run.window_equivalence(inp, syms, n_stocks=3, n_rows=20)
    assert out["stocks"] == 3 and out["max_relative_difference"] < 1e-6
