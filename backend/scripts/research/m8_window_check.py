# ruff: noqa: E501 (long explanatory lines)
"""Research only (#616 M8): does the 310-bar window score differ from the 400-bar window?

Not wired anywhere. Read-only: the session is `default_transaction_read_only=on`, only SELECTs run.
For each served model (2, 16, 17) it takes N stocks of that model's own strategy list and, for the newest
K bars of each stock, builds the inputs with the serving feature code AS-IS (`ml.features.build_features`)
twice from the same stored candles: once on the newest 310 bars (path A, `engine.py`: 260 + 50) and once on the
newest 400 bars (paths B/C, `predict.py`). Both use the context frames bounded at the scored bar (`upto`), so only
the stock's own window differs. Scores use the model artifact's own scaler and estimator.

Usage (database URL from the environment, never printed; artifacts copied from the local stack, sha256 checked):
  M8_DATABASE_URL=... python m8_window_check.py --models-dir DIR --out result.json [--stocks 20] [--bars 5]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import Session

from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.ml.dataset import load_candles
from swing_trade_ml.ml.features import build_features
from swing_trade_ml.ml.market_context import (
    load_index_candles,
    load_market_breadth,
    load_sector_candles,
    load_vix_candles,
)
from swing_trade_ml.ml.sector_map import get_sector_index

MODELS = {
    2: ("swing_classifier", "swing_classifier_v2.joblib", "d3a73b09a7b658e9a32c904e16ffd63de4ccdc9da824fbb09cc74370c8201f19"),
    16: ("swing_classifier_midcap", "swing_classifier_midcap_v2.joblib", "633259b084da1f3f0998c54795a03c8a641aca08e711ecf722021b3a21792a20"),
    17: ("swing_classifier_smallcap", "swing_classifier_smallcap_v1.joblib", "75675a4e465ca38d9e941e717db40703a6c097556a831e70b191c23a9dd2d358"),
}  # fmt: skip
WIN_A, WIN_B = 310, 400  # engine.py: min_bars_required() 260 + 50; predict.py: limit=400
BUY, BUY_DOWNTREND, EXIT = 0.60, 0.70, 0.35  # ML_MIN_CONFIDENCE, +0.10 in a NIFTY downtrend, ML_EXIT_CONFIDENCE


def _session(url: str) -> Session:
    eng = create_engine(url, connect_args={"options": "-c default_transaction_read_only=on"})

    @event.listens_for(eng, "before_cursor_execute", retval=True)
    def _shim(conn, cursor, statement, parameters, context, executemany):  # local DB predates #389
        if statement.lstrip().upper().startswith("SELECT") and "instruments.security_id" in statement:
            statement = statement.replace("instruments.security_id", "NULL::integer AS security_id")
        return statement, parameters

    return Session(eng)


def _lists(db: Session) -> dict[str, list[str]]:
    rows = db.execute(
        text("select params, symbols from strategies where strategy_type='ml_swing' and is_active and mode='paper'")
    ).all()
    out: dict[str, list[str]] = {}
    for params, symbols in rows:
        name = (params or {}).get("model_name") or "swing_classifier"
        out.setdefault(name, []).extend(s.upper() for s in (symbols or []))
    return out


def _score(bundle, row: pd.DataFrame) -> float | None:
    names = bundle["feature_names"]
    x = row[names]
    if x.isna().to_numpy().any():
        return None
    xs = bundle["scaler"].transform(x.to_numpy(dtype="float64"))
    est = bundle["estimator"]
    return float(est.predict_proba(xs)[0, 1]) if hasattr(est, "predict_proba") else float(est.predict(xs)[0])


def run(url: str, models_dir: Path, n_stocks: int, n_bars: int) -> dict:
    db = _session(url)
    lists = _lists(db)
    result: dict = {"window_a": WIN_A, "window_b": WIN_B, "models": {}}
    for mid, (mname, fname, sha) in MODELS.items():
        path = models_dir / fname
        if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            raise SystemExit(f"model {mid}: artifact sha256 differs from the frozen hash")
        bundle = joblib.load(path)
        symbols = sorted(set(lists.get(mname, [])))
        if mid != 2:  # a symbol in two groups has no single right model (h05 rule)
            served = {m[0] for m in MODELS.values()}  # barrier variants share the same lists: ignore them
            others = {s for n, v in lists.items() if n in served and n != mname for s in v}
            symbols = [s for s in symbols if s not in others]
        diffs, rows, skipped = [], [], 0
        taken = 0
        for sym in symbols:
            if taken >= n_stocks:
                break
            inst = db.execute(select(Instrument).where(Instrument.tradingsymbol == sym)).scalars().first()
            if inst is None:
                continue
            full = load_candles(db, inst.id, "day", limit=WIN_B + n_bars)
            if len(full) < WIN_B + n_bars:  # need a full 400 bars at every scored bar, else the windows are equal
                skipped += 1
                continue
            taken += 1
            sector = get_sector_index(sym)
            for k in range(n_bars):
                end = len(full) - k
                a_df, b_df = full.iloc[end - WIN_A : end], full.iloc[end - WIN_B : end]
                as_of = b_df["ts"].max()
                ctx = (
                    load_index_candles(db, "day", upto=as_of),
                    load_sector_candles(db, sector, "day", upto=as_of),
                    load_vix_candles(db, "day", upto=as_of),
                    load_market_breadth(db, "day", upto=as_of),
                )
                fa, fb = (build_features(d.reset_index(drop=True), *ctx).iloc[[-1]] for d in (a_df, b_df))
                pa, pb = _score(bundle, fa), _score(bundle, fb)
                if pa is None or pb is None:
                    skipped += 1
                    continue
                names = bundle["feature_names"]
                rel = (fa[names].iloc[0] - fb[names].iloc[0]).abs()
                worst = rel.idxmax()
                nifty = float(fb["nifty_trend_regime"].iloc[0]) if "nifty_trend_regime" in fb else 0.0
                buy = BUY_DOWNTREND if nifty < 0 else BUY
                cross = (pa >= buy) != (pb >= buy) or (pa <= EXIT) != (pb <= EXIT)
                diffs.append(abs(pa - pb))
                rows.append(
                    {"symbol": sym, "bar": str(pd.Timestamp(as_of).date()), "p310": pa, "p400": pb,
                     "abs_diff": abs(pa - pb), "max_input_abs_diff": float(rel.max()), "worst_input": str(worst),
                     "crosses_threshold": bool(cross)}
                )  # fmt: skip
        arr = np.array(diffs) if diffs else np.array([0.0])
        result["models"][str(mid)] = {
            "model": mname, "stocks": taken, "scored_pairs": len(diffs), "skipped": skipped,
            "max_abs_diff": float(arr.max()), "mean_abs_diff": float(arr.mean()),
            "p99_abs_diff": float(np.quantile(arr, 0.99)),
            "crossings": sum(r["crosses_threshold"] for r in rows),
            "max_input_abs_diff": max((r["max_input_abs_diff"] for r in rows), default=math.nan),
            "worst_inputs": sorted({r["worst_input"] for r in rows if r["max_input_abs_diff"] > 1e-9}),
            "rows": rows,
        }  # fmt: skip
    db.rollback()
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models-dir", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--stocks", type=int, default=20)
    ap.add_argument("--bars", type=int, default=5)
    args = ap.parse_args()
    url = os.environ.get("M8_DATABASE_URL")
    if not url:
        print("M8_DATABASE_URL is not set", file=sys.stderr)
        raise SystemExit(2)
    res = run(url, args.models_dir, args.stocks, args.bars)
    args.out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    for mid, m in res["models"].items():
        print(mid, {k: v for k, v in m.items() if k != "rows"})


if __name__ == "__main__":
    main()
