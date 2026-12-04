# backend/src/swing_trade_ml/brain/lanes/r4_d1a.py
# ruff: noqa: E501, N812 (long rule sentences and the R alias, as in r4_5d.py)
"""R4 research envelope, #272 owner decision D1 = Option A: mid-cap and small-cap LightGBM candidates trained with ONE
consistent `obv_slope` formula. Pure: no database.

Candidate M = model 16's 46-input recipe (mid caps), candidate S = model 17's 46-input recipe (small caps), both with
`obv_slope` = obv.diff(10) / volume.rolling(20).mean() for training AND scoring (the formula `ml/features.py` serves
today). That formula uses only the last 30 bars of volume and OBV differences, so a 400-bar scoring window and the full
training history give the same value (checked in the run, see `r4_d1a_run.window_equivalence`).

Everything that is not group-specific is reused from `r4_5d` (#219): the window logic, the endpoint label, momentum five,
selection, the per-run daily series, the verdict words and the three-run combining rule. `ml/features.py` is frozen and
only imported. NOTHING here registers, activates or deploys a model; nothing writes to a database.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import date
from typing import Any

import pandas as pd

from swing_trade_ml.brain.lanes import h05_protocol as P
from swing_trade_ml.brain.lanes import r4_5d as X
from swing_trade_ml.core import research_config

EXPERIMENT = "r4-d1a-5d-midsmall-obvconsistent-v1"
GROUPS: tuple[str, ...] = ("mid", "small")
HORIZON = X.HORIZON
EVIDENCE_LABEL = "selection-biased exploratory evidence"

# ------------------------------------------------------------------ universes (frozen from the local dev DB)

# Same method as #219 and as the h05 lane (`h05_models.build_universe`): the symbol lists of the local active, paper,
# auto `ml_swing` strategies of the group (id 4 `ml_swing_midcap`: 150 symbols; id 5 `ml_swing_smallcap`: 104 symbols;
# the large list is id 1). A stock in two lists has no single right model and is excluded (BLUESTARCO and JYOTHYLAB are
# in both the mid and the small list). Today's lists, so survivors by construction. Models 16 and 17 were trained on
# only 24 / 30 of these symbols; the rest were never in their training data.
MID_UNIVERSE: tuple[str, ...] = (
    "ABB", "ABBOTINDIA", "ABCAPITAL", "ABFRL", "ACC", "ADANIENSOL", "ADANIGREEN", "ADANIPOWER", "AIAENG", "ALKEM",
    "AMBUJACEM", "ANGELONE", "APLAPOLLO", "APOLLOTYRE", "ASHOKLEY", "ASTRAL", "AUBANK", "AUROPHARMA", "BALKRISIND",
    "BANDHANBNK", "BANKINDIA", "BHARATFORG", "BHEL", "BIOCON", "BOSCHLTD", "BRIGADE", "BSE", "CAMS", "CANBK",
    "CDSL", "CGPOWER", "CHOLAFIN", "COFORGE", "COLPAL", "CONCOR", "CROMPTON", "CUB", "CUMMINSIND", "DABUR",
    "DALBHARAT", "DEEPAKNTR", "DIXON", "DLF", "EMAMILTD", "ESCORTS", "EXIDEIND", "FEDERALBNK", "FORTIS", "GAIL",
    "GICRE", "GLAXO", "GLENMARK", "GMRAIRPORT", "GNFC", "GODREJCP", "GODREJPROP", "GVT&D", "HAVELLS", "HDFCAMC",
    "HINDPETRO", "HINDZINC", "ICICIGI", "ICICIPRULI", "IDBI", "IDEA", "IDFCFIRSTB", "IEX", "IIFL", "INDIANB",
    "INDIGO", "INDUSTOWER", "IPCALAB", "IRCTC", "IRFC", "J&KBANK", "JINDALSTEL", "JKCEMENT", "KEI", "KPITTECH",
    "LALPATHLAB", "LAURUSLABS", "LICHSGFIN", "LTTS", "LUPIN", "MANAPPURAM", "MARICO", "MAXHEALTH", "MCX",
    "METROPOLIS", "MFSL", "MOTHERSON", "MOTILALOFS", "MPHASIS", "MRF", "MUTHOOTFIN", "NATIONALUM", "NAUKRI", "NHPC",
    "NIACL", "NMDC", "OBEROIRLTY", "OFSS", "PAGEIND", "PAYTM", "PERSISTENT", "PETRONET", "PFC", "PGHH",
    "PHOENIXLTD", "PIIND", "PNB", "POLICYBZR", "POLYCAB", "POONAWALLA", "POWERINDIA", "PRESTIGE", "RADICO",
    "RAMCOCEM", "RBLBANK", "RECLTD", "RELAXO", "RVNL", "SAIL", "SANOFI", "SBICARD", "SHREECEM", "SIEMENS", "SJVN",
    "SONACOMS", "SRF", "STARHEALTH", "SUNDARMFIN", "SUPREMEIND", "SUZLON", "TATACHEM", "TATAELXSI", "TATAPOWER",
    "THERMAX", "TORNTPHARM", "TORNTPOWER", "TRENT", "TVSMOTOR", "UBL", "UNIONBANK", "VBL", "VEDL", "VOLTAS",
    "YESBANK"
)  # fmt: skip

SMALL_UNIVERSE: tuple[str, ...] = (
    "5PAISA", "AAVAS", "AJANTPHARM", "ALLCARGO", "BAJAJELEC", "BASF", "BAYERCROP", "CAMPUS", "CANFINHOME",
    "CAPLIPOINT", "CARBORUNIV", "CENTURYPLY", "CERA", "CHAMBLFERT", "CLEAN", "COROMANDEL", "CREDITACC", "CYIENT",
    "DEEPAKFERT", "DHANUKA", "ENDURANCE", "ERIS", "FACT", "FIEMIND", "FINCABLES", "FINEORG", "FINPIPE", "GABRIEL",
    "GALAXYSURF", "GEOJITFSL", "GESHIP", "GHCL", "GILLETTE", "GRANULES", "GRAPHITE", "GREENPANEL", "GRINDWELL",
    "HAPPSTMNDS", "HEG", "HEIDELBERG", "HINDCOPPER", "HOMEFIRST", "HONAUT", "HUDCO", "INDIACEM", "IRCON", "IREDA",
    "JAMNAAUTO", "JKLAKSHMI", "JUBLPHARMA", "KAJARIACER", "KEC", "KFINTECH", "KIRLOSBROS", "KIRLOSENG",
    "LATENTVIEW", "LUMAXTECH", "METROBRAND", "MINDACORP", "NATCOPHARM", "NAVINFLUOR", "NBCC", "NEULANDLAB",
    "NUVAMA", "ORIENTCEM", "ORIENTELEC", "PNBHOUSING", "POLYMED", "RAILTEL", "RAJRATAN", "RALLIS", "RATNAMANI",
    "RCF", "RITES", "RKFORGE", "ROUTE", "SAFARI", "SANDHAR", "SCHAEFFLER", "SCI", "SHYAMMETL", "SKFINDIA",
    "SOMANYCERA", "SUBROS", "SUPRAJIT", "SUPRIYA", "SUVEN", "SYMPHONY", "TCIEXP", "TIINDIA", "TIMKEN", "TITAGARH",
    "TRIDENT", "TRITURBINE", "TRIVENI", "TTKPRESTIG", "VGUARD", "VIPIND", "WABAG", "WELCORP", "WHIRLPOOL",
    "ZFCVINDIA"
)  # fmt: skip

AMBIGUOUS_EXCLUDED: tuple[str, ...] = ("BLUESTARCO", "JYOTHYLAB")


UNIVERSES: dict[str, tuple[str, ...]] = {"mid": MID_UNIVERSE, "small": SMALL_UNIVERSE}

# ------------------------------------------------------------------ feature set version (46 inputs of models 16 and 17)

FEATURE_SET_VERSION = "r4-fs46-obvvol-v1"
# Models 16 and 17: model 2's 37 inputs plus nine (days_since_52w_high/low, streak, volatility_percentile_rank, cmf_20,
# relative_strength_5d/20d, nifty_volatility_20, nifty_trend_regime), in the builder's column order (names verified
# against both artifacts by the runner, and against today's 53 by a test).
FEATURE_NAMES: tuple[str, ...] = (
    "sma_10_ratio", "sma_20_ratio", "sma_50_ratio", "sma_200_ratio", "ema_12_ratio", "ema_26_ratio",
    "sma_10_50_cross", "sma_50_200_cross", "rsi_14", "macd", "macd_signal", "macd_hist", "stoch_k", "stoch_d",
    "williams_r", "roc_10", "roc_20", "atr_14_pct", "bb_position", "bb_width", "volatility_20", "volume_ratio_20",
    "obv_slope", "mfi_14", "return_1d", "return_5d", "return_10d", "return_20d", "high_20_dist", "low_20_dist",
    "high_52w_dist", "gap_pct", "body_pct", "upper_wick_pct", "lower_wick_pct", "days_since_52w_high",
    "days_since_52w_low", "streak", "adx_14", "trend_strength", "volatility_percentile_rank", "cmf_20",
    "relative_strength_5d", "relative_strength_20d", "nifty_volatility_20", "nifty_trend_regime",
)  # fmt: skip
OBV_FORMULA = X.OBV_FORMULA + "; scored on the stock's newest 400 bars exactly as today's serving code does"
OBV_WINDOW_BARS = (
    400  # the serving window (`ml/predict.py`); training uses the same recipe on each row's own trailing bars
)


def feature_set_fingerprint() -> dict[str, str]:
    """Names, formula text and the recipe's output on the fixed model-card fixture (6 decimals), hashed together."""
    from swing_trade_ml.ml import model_card

    stock = model_card.synthetic_candles(0.0)
    frame = model_card.golden_fixture_frame().copy()
    frame["obv_slope"] = X.corrected_obv_slope(stock["close"], stock["volume"]).to_numpy()
    row = frame.iloc[-1]
    golden = {n: None if pd.isna(row[n]) else round(float(row[n]), 6) for n in FEATURE_NAMES}
    names_sha = X._sha(json.dumps(list(FEATURE_NAMES)))
    golden_sha = X._sha(json.dumps(golden, sort_keys=True))
    return {
        "version": FEATURE_SET_VERSION,
        "names_sha256": names_sha,
        "obv_formula": OBV_FORMULA,
        "golden_output_sha256": golden_sha,
        "fingerprint_sha256": X._sha(FEATURE_SET_VERSION + names_sha + X._sha(OBV_FORMULA) + golden_sha),
    }


# ------------------------------------------------------------------ the two served models and the two candidates

# Last training row of each served model, in IST: registry train_end (18:30 UTC stamp) + 1 calendar day.
SERVED = {
    "mid": {
        "model_id": 16, "model_name": "swing_classifier_midcap", "model_version": "v2",
        "artifact_sha256": P.EXPECTED_MODELS["mid"]["sha256"], "last_train_day": date(2025, 10, 29),
        "trained_on_symbols": 24,
    },
    "small": {
        "model_id": 17, "model_name": "swing_classifier_smallcap", "model_version": "v1",
        "artifact_sha256": P.EXPECTED_MODELS["small"]["sha256"], "last_train_day": date(2025, 11, 6),
        "trained_on_symbols": 30,
    },
}  # fmt: skip
W_FULL_START = X.W_FULL_START

# Model 16/17's own settings (verified from their artifacts in the as-built record), no tuning; determinism pinned.
LGBM_PARAMS: dict[str, Any] = {
    "n_estimators": 400, "learning_rate": 0.05, "max_depth": 6, "num_leaves": 31, "subsample": 0.8,
    "colsample_bytree": 0.8, "min_child_samples": 50, "reg_alpha": 0.1, "reg_lambda": 0.1,
    "class_weight": "balanced", "random_state": 42, "n_jobs": 4, "deterministic": True,
    "force_row_wise": True, "verbose": -1,
}  # fmt: skip

CANDIDATES: dict[str, dict[str, Any]] = {
    "M": {
        "kind": "trained", "group": "mid", "algorithm": "lightgbm", "features": FEATURE_SET_VERSION,
        "what": "mid-cap LightGBM, model 16's 46-input recipe, one consistent volume-denominator obv_slope for training and scoring; trained on the pooled mid universe",
        "params": LGBM_PARAMS, "scaler": "StandardScaler fitted on the training rows only",
    },
    "S": {
        "kind": "trained", "group": "small", "algorithm": "lightgbm", "features": FEATURE_SET_VERSION,
        "what": "small-cap LightGBM, model 17's 46-input recipe, one consistent volume-denominator obv_slope for training and scoring; trained on the pooled small universe",
        "params": LGBM_PARAMS, "scaler": "StandardScaler fitted on the training rows only",
    },
}  # fmt: skip
CANDIDATE_OF = {"mid": "M", "small": "S"}


def served_candidate(group: str) -> dict[str, Any]:
    s = SERVED[group]
    return {
        "kind": "served_model", "group": group, "model_id": s["model_id"], "model_name": s["model_name"],
        "model_version": s["model_version"], "artifact_sha256": s["artifact_sha256"],
        "last_train_day": s["last_train_day"].isoformat(),
        "what": f"{s['model_name']} {s['model_version']} as served: its own 46 inputs from today's builder (production obv_slope since 2026-10-06), no training",
    }  # fmt: skip


def common(group: str) -> dict[str, Any]:
    return {
        "experiment": EXPERIMENT,
        "group": group,
        "universe": list(UNIVERSES[group]),
        "universe_sha256": universe_sha256(group),
        "evidence_label": EVIDENCE_LABEL,
        "rule_version": X.RULE_VERSION,
        "rule_sha256": research_config.HZ_RULES_V1.sha256,
        "label": X.COMMON["label"],
        "trade": f"h05_rules.simulate_trade, group {group}: entry session-1 open, +2% / -4% from the entry fill, stop first, both-levels candle = stop, gaps at the open, else session-5 close; a price above the Rs 1,00,000 reference order leaves the trade UNRESOLVED",
        "costs": {"charges": P.COSTS, "slippage_bps_per_side": P.SLIPPAGE_BPS[group], "stress": P.STRESS, "notional_inr": P.NOTIONAL_INR},
        "eligibility": f"in the frozen {group} list, candle on the signal session, >= {X.MIN_BARS} bars, all 46 inputs of {FEATURE_SET_VERSION} finite (one common scored pool for every candidate and comparison)",
        "selection": X.COMMON["selection"],
        "matured_day": X.COMMON["matured_day"],
        "verdicts": X.COMMON["verdicts"],
        "combined": X.COMMON["combined"],
        "windows": {
            "W_HELD (primary)": f"the served model's own held-out period: from the session after its last training row ({SERVED[group]['last_train_day']}) + {X.HORIZON} + {X.EMBARGO} sessions; 3 full runs of {X.RUN_LENGTH} (a longer period is cut at 3 runs), exactly as W_M2 in #219",
            "W_FULL (secondary)": f"from the first session on or after {W_FULL_START}; every full run of {X.RUN_LENGTH}; the served model is in-sample for most of it and is reported as contaminated, never as evidence",
            "retrain": X.COMMON["windows"]["retrain"],
            "leftover": X.COMMON["windows"]["leftover"],
        },
        "comparisons": f"every scored stock (SELECTION baseline), momentum five (as #219), model {SERVED[group]['model_id']} as served (C1), random five (200 draws, seed 7, pools sorted by symbol)",
        "feature_set": FEATURE_SET_VERSION,
        "obv_window_bars": OBV_WINDOW_BARS,
    }  # fmt: skip


def universe_sha256(group: str) -> str:
    return X._sha("\n".join(UNIVERSES[group]))


def config_fingerprint(cid: str, group: str, candidate: Mapping[str, Any] | None = None) -> str:
    cfg = (
        candidate
        if candidate is not None
        else (CANDIDATES[cid] if cid in CANDIDATES else served_candidate(group))
    )
    body = {"id": cid, "group": group, "candidate": dict(cfg), "common": common(group)}
    return X._sha(json.dumps(body, sort_keys=True, default=str))


def config_fingerprints() -> dict[str, str]:
    out = {}
    for g in GROUPS:
        out[f"C1_{g}"] = config_fingerprint("C1", g)
        out[CANDIDATE_OF[g]] = config_fingerprint(CANDIDATE_OF[g], g)
    return out


def snapshot_sha256(frames: Mapping[str, pd.DataFrame]) -> str:
    return X.snapshot_sha256(frames)
