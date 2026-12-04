# backend/src/swing_trade_ml/brain/lanes/r4_d1a_run.py
# ruff: noqa: E501, N812
"""Runner for the #272 D1-A research run (mid-cap candidate M, small-cap candidate S). Reads the LOCAL dev database
through a read-only session; writes only to a local output folder (gitignored). Never registers, activates or deploys a
model; never writes to any database. Reuses the #219 runner's loading, windows, scoring and evaluation code.

    python -m swing_trade_ml.brain.lanes.r4_d1a_run fingerprint
    python -m swing_trade_ml.brain.lanes.r4_d1a_run run --group mid|small --out DIR --prereg FILE --model16 FILE --model17 FILE

The database URL comes from the environment variable D1A_DATABASE_URL (never printed).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from swing_trade_ml.brain.lanes import h05_rules as R
from swing_trade_ml.brain.lanes import r4_5d as X
from swing_trade_ml.brain.lanes import r4_5d_run as B
from swing_trade_ml.brain.lanes import r4_d1a as D

CODE_FILES = (
    "brain/lanes/r4_d1a.py",
    "brain/lanes/r4_d1a_run.py",
    "brain/lanes/r4_5d.py",
    "brain/lanes/r4_5d_run.py",
    "brain/lanes/h05_rules.py",
    "brain/lanes/h05_verdict.py",
    "brain/lanes/h05_protocol.py",
    "core/research_config.py",
    "ml/model_card.py",
    "ml/features.py",
    "ml/market_context.py",
    "ml/sector_map.py",
    "ml/dataset.py",
)


def code_fingerprint() -> dict[str, Any]:
    files = {rel: B._file_sha256(rel) for rel in CODE_FILES}
    combined = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    return {"files": files, "combined_sha256": combined}


class PreregMismatchError(RuntimeError):
    """The current fingerprints differ from the pre-registration: nothing may be trained."""


def prereg_mismatch(pre: dict[str, Any], now: dict[str, Any]) -> list[str]:
    return [k for k in B.PREREG_KEYS if pre.get(k) != now.get(k)]


# ------------------------------------------------------------------ loading (read-only)


def local_schema_shim(engine) -> None:
    """The local dev database predates the #389 migration (column `instruments.security_id` does not exist there),
    while the frozen loaders `select(Instrument)` on today's model. Research-only, read-only compat: in SELECT
    statements the column is read as NULL. The column is not used by any loader; no row, price or volume is touched."""
    from sqlalchemy import event

    @event.listens_for(engine, "before_cursor_execute", retval=True)
    def _rewrite(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT") and "instruments.security_id" in statement:
            statement = statement.replace("instruments.security_id", "NULL::integer AS security_id")
        return statement, parameters


def readonly_session(url: str):
    """B.readonly_session (default_transaction_read_only=on) plus the local-schema shim."""
    db = B.readonly_session(url)
    local_schema_shim(db.get_bind())
    return db


def load_inputs(db) -> B.Inputs:
    """The union of the mid and small universes (frozen lists), with the same context frames as #219."""
    from sqlalchemy import select

    from swing_trade_ml.db.models.market import Instrument
    from swing_trade_ml.ml.dataset import load_candles
    from swing_trade_ml.ml.market_context import (
        load_index_candles,
        load_market_breadth,
        load_sector_candles,
        load_vix_candles,
    )
    from swing_trade_ml.ml.sector_map import get_sector_index

    index_df = load_index_candles(db, "day")
    sessions = sorted({B._day(t) for t in index_df["ts"]})
    candles, missing, sector_of, sector_dfs = {}, [], {}, {}
    for sym in sorted({*D.MID_UNIVERSE, *D.SMALL_UNIVERSE}):
        inst = db.execute(select(Instrument).where(Instrument.tradingsymbol == sym)).scalars().first()
        if inst is None:
            missing.append(sym)
            continue
        candles[sym] = load_candles(db, inst.id, "day")
        sector_of[sym] = get_sector_index(sym)
        if sector_of[sym] not in sector_dfs:
            sector_dfs[sector_of[sym]] = load_sector_candles(db, sector_of[sym], "day")
    inputs = B.Inputs(
        sessions, candles, index_df, load_vix_candles(db, "day"), load_market_breadth(db, "day"),
        sector_of, sector_dfs, missing,
    )  # fmt: skip
    db.rollback()
    return inputs


def planned_windows(sessions: Sequence[date]) -> dict[str, Any]:
    """Calendar facts only (no prices, no outcomes): where each window starts and how many full runs fit."""
    out: dict[str, Any] = {}
    for g in D.GROUPS:
        try:
            held = X.signal_days(sessions, X.window_start_after(sessions, D.SERVED[g]["last_train_day"]))
            full = X.signal_days(sessions, D.W_FULL_START)
            out[g] = {
                "W_HELD": {"first_signal_day": held[0].isoformat(), "signal_days": len(held), "full_runs_used": min(3, len(held) // X.RUN_LENGTH)},
                "W_FULL": {"first_signal_day": full[0].isoformat(), "signal_days": len(full), "full_runs": len(full) // X.RUN_LENGTH},
            }  # fmt: skip
        except (ValueError, IndexError):  # a calendar that does not cover the windows (tests only)
            out[g] = None
    return out


def fingerprints(inp: B.Inputs) -> dict[str, Any]:
    return {
        "experiment": D.EXPERIMENT,
        "feature_set": D.feature_set_fingerprint(),
        "config_sha256": D.config_fingerprints(),
        "data_snapshot_sha256": D.snapshot_sha256(inp.frames()),
        "code_sha256": code_fingerprint(),
        "universe_sha256": {g: D.universe_sha256(g) for g in D.GROUPS},
        "rule_sha256": X.COMMON["rule_sha256"],
        "newest_session": inp.sessions[-1].isoformat(),
        "missing_symbols": inp.missing,
        "planned_windows": planned_windows(inp.sessions),
    }


# ------------------------------------------------------------------ panel (46 inputs)


def build_panel(inp: B.Inputs, symbols: Sequence[str]) -> dict[str, B.Stock]:
    panel = {}
    for sym in symbols:
        df = inp.candles.get(sym)
        if df is None or df.empty:
            continue
        feat = X.research_features(
            df, inp.index_df, inp.sector_dfs[inp.sector_of[sym]], inp.vix_df, inp.breadth_df
        )
        days = [B._day(t) for t in df["ts"]]
        feat.index = days
        o, h, lo, c = (df[k].astype(float).to_numpy() for k in ("open", "high", "low", "close"))
        bars = {d: (o[i], h[i], lo[i], c[i]) for i, d in enumerate(days)}
        panel[sym] = B.Stock(
            feat[list(D.FEATURE_NAMES)].astype(float), bars, {d: b[3] for d, b in bars.items()},
            {d: i + 1 for i, d in enumerate(days)},
        )  # fmt: skip
    return panel


def outcomes_for(panel, sessions, pools, group: str) -> dict[tuple[date, str], X.Outcome]:
    out = {}
    for d, syms in pools.items():
        for s in syms:
            st = panel[s]
            t = R.simulate_trade(st.bars, sessions, d, st.closes[d], group)
            ts = R.simulate_trade(st.bars, sessions, d, st.closes[d], group, stress=True)
            out[(d, s)] = X.Outcome(
                t.net_return if t.status in B.FINISHED else None,
                ts.net_return if ts.status in B.FINISHED else None,
                X.endpoint_label(st.closes, sessions, d),
                tuple(t.flags) + ((t.status,) if t.status not in B.FINISHED else ()),
            )
    return out


def window_equivalence(
    inp: B.Inputs, symbols: Sequence[str], n_stocks: int = 12, n_rows: int = 40
) -> dict[str, Any]:
    """Serving scores the newest 400 bars; training saw the full history. Compare the 46 inputs of the last `n_rows`
    bars built both ways for an evenly spread sample of stocks (own-candle inputs and NIFTY inputs alike)."""
    syms = [
        s for s in sorted(symbols) if s in inp.candles and len(inp.candles[s]) > D.OBV_WINDOW_BARS + n_rows
    ]
    pick = syms[:: max(1, len(syms) // n_stocks)][:n_stocks]
    worst, worst_name = 0.0, ""
    for sym in pick:
        df = inp.candles[sym]
        sec = inp.sector_dfs[inp.sector_of[sym]]
        full = X.research_features(df, inp.index_df, sec, inp.vix_df, inp.breadth_df)[list(D.FEATURE_NAMES)]
        for k in range(1, n_rows + 1, 8):
            end = len(df) - k + 1
            win = X.research_features(
                df.iloc[end - D.OBV_WINDOW_BARS : end], inp.index_df, sec, inp.vix_df, inp.breadth_df
            )
            a, b = win[list(D.FEATURE_NAMES)].iloc[-1], full.iloc[end - 1]
            ok = np.isfinite(a.to_numpy(float)) & np.isfinite(b.to_numpy(float))
            rel = (a[ok] - b[ok]).abs() / (b[ok].abs() + 1e-9)
            if len(rel) and float(rel.max()) > worst:
                worst, worst_name = float(rel.max()), str(rel.idxmax())
    return {
        "stocks": len(pick),
        "bars_per_stock": len(range(1, n_rows + 1, 8)),
        "max_relative_difference": worst,
        "worst_input": worst_name,
        "bars_window": D.OBV_WINDOW_BARS,
    }


def load_served(path: Path, group: str) -> dict:
    import joblib

    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    if sha != D.SERVED[group]["artifact_sha256"]:
        raise SystemExit(f"{group}: artifact sha256 differs from the frozen hash")
    bundle = joblib.load(path)
    if list(bundle["feature_names"]) != list(D.FEATURE_NAMES):
        raise SystemExit(
            f"{group}: the served model's inputs differ from the 46 of {D.FEATURE_SET_VERSION} (names or order)"
        )
    return bundle


# ------------------------------------------------------------------ one group


def run_group(
    inp: B.Inputs, group: str, out_dir: Path, served_path: Path, *, prereg: dict[str, Any]
) -> dict[str, Any]:
    import joblib

    from swing_trade_ml.ml import model_card

    fps = fingerprints(inp)
    diff = prereg_mismatch(prereg, fps)
    if diff:  # no caller can train without a matching pre-registration
        raise PreregMismatchError(f"fingerprints differ from the pre-registration: {diff}")
    cid = D.CANDIDATE_OF[group]
    cand = D.CANDIDATES[cid]
    sessions = inp.sessions
    panel = build_panel(inp, D.UNIVERSES[group])
    bundle = load_served(served_path, group)
    windows = {
        "W_HELD": X.signal_days(sessions, X.window_start_after(sessions, D.SERVED[group]["last_train_day"])),
        "W_FULL": X.signal_days(sessions, D.W_FULL_START),
    }
    result: dict[str, Any] = {
        "group": group,
        "candidate": cid,
        "fingerprints": fps,
        "windows": {},
        "artifacts": [],
    }
    result["window_equivalence"] = window_equivalence(inp, D.UNIVERSES[group])
    art_dir = out_dir / "artifacts"
    art_dir.mkdir(parents=True, exist_ok=True)
    for wname, days in windows.items():
        runs, leftover = X.make_runs(days)
        if wname == "W_HELD":
            runs = runs[:3]  # the signed three-run rule, exactly as written
            leftover = list(days[len(runs) * X.RUN_LENGTH :])
        all_days = [d for r in runs for d in r]
        pools = B.pools_for(panel, all_days)
        outcomes = outcomes_for(panel, sessions, pools, group)
        fitted: dict[int, tuple] = {}

        def candidate(k, run_days, wname=wname, runs=runs, pools=pools, fitted=fitted):
            if k not in fitted:
                last = X.last_training_index(sessions, runs[k][0])
                tr = B.training_frame(panel, sessions, last)
                x, y = tr[list(D.FEATURE_NAMES)].to_numpy(np.float64), tr["target"].to_numpy()
                scaler, est = X.fit_candidate(cid, x, y, cand)
                fitted[k] = (scaler, est)
                test = pd.DataFrame(
                    [{"ts": pd.Timestamp(d), "symbol": s} for d in run_days for s in pools[d]]
                )
                card = model_card.build_card(
                    train_df=tr, test_df=test, dataset=pd.concat([tr[["ts", "symbol"]], test]),
                    feature_names=list(D.FEATURE_NAMES), algorithm=cand["algorithm"], train_args=cand["params"],
                    horizon_days=X.HORIZON, target_return=X.LABEL_TARGET, stop_return=None, label_kind="endpoint",
                )  # fmt: skip
                card["training"]["entry_point"] = "swing_trade_ml.brain.lanes.r4_d1a_run.run_group"
                card["training"]["seed"] = cand["params"]["random_state"]
                card["feature_set"] = fps["feature_set"]
                card["candidate"] = {
                    "id": cid,
                    "group": group,
                    "config_sha256": fps["config_sha256"][cid],
                    "window": wname,
                    "run": k,
                }
                card["data_snapshot_sha256"] = fps["data_snapshot_sha256"]
                card["status"] = "research only: never registered, never activated"
                path = art_dir / f"{group}_{wname}_{cid}_run{k + 1}.joblib"
                joblib.dump(
                    {
                        "estimator": est,
                        "scaler": scaler,
                        "feature_names": list(D.FEATURE_NAMES),
                        "card": card,
                    },
                    path,
                )
                card["artifact_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
                card["train_positive_rate"] = float(y.mean())
                result["artifacts"].append({"path": path.name, "card": card})
            scaler, est = fitted[k]
            return B.score_rows(panel, pools, run_days, D.FEATURE_NAMES, lambda x: X.predict(scaler, est, x))

        def served(k, run_days, pools=pools):
            return B.score_rows(
                panel, pools, run_days, D.FEATURE_NAMES,
                lambda x: bundle["estimator"].predict_proba(bundle["scaler"].transform(x))[:, 1],
            )  # fmt: skip

        def momentum(k, run_days, pools=pools):
            return {
                d: X.momentum_scores({s: panel[s].bars for s in pools[d]}, d, pools[d])[0] for d in run_days
            }

        res = B.evaluate_window(
            wname, runs, sessions, panel, pools, outcomes, {"C1": served, cid: candidate, "MOM": momentum}
        )
        sizes = [len(pools[d]) for d in all_days]
        res["leftover_sessions"] = (
            [leftover[0].isoformat(), leftover[-1].isoformat(), len(leftover)] if leftover else None
        )
        res["pool_size"] = {"min": min(sizes), "median": float(np.median(sizes)), "max": max(sizes)}
        res["never_eligible"] = sorted(set(D.UNIVERSES[group]) - {s for d in all_days for s in pools[d]})
        res["flagged_pool_trades"] = sum(
            1 for o in outcomes.values() if "possible_corporate_action" in o.flags
        )
        res["unresolved_pool_trades"] = sum(1 for o in outcomes.values() if o.net is None)
        res["pool_trades"] = len(outcomes)
        res["unresolved_symbols"] = sorted({s for (d, s), o in outcomes.items() if o.net is None})[:50]
        result["windows"][wname] = res
    result["metrics_sha256"] = hashlib.sha256(
        json.dumps({"windows": result["windows"]}, sort_keys=True, default=str).encode()
    ).hexdigest()
    return result


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="r4_d1a_run")
    sub = ap.add_subparsers(dest="cmd", required=True)
    fp = sub.add_parser("fingerprint")
    fp.add_argument("--out", type=Path, help="write the JSON here (stdout also carries log lines)")
    rp = sub.add_parser("run")
    rp.add_argument("--group", required=True, choices=D.GROUPS)
    rp.add_argument("--out", required=True, type=Path)
    rp.add_argument("--prereg", required=True, type=Path)
    rp.add_argument("--model16", required=True, type=Path)
    rp.add_argument("--model17", required=True, type=Path)
    args = ap.parse_args(argv)
    url = os.environ.get("D1A_DATABASE_URL")
    if not url:
        print("D1A_DATABASE_URL is not set", file=sys.stderr)
        return 2
    with readonly_session(url) as db:
        inp = load_inputs(db)
    if args.cmd == "fingerprint":
        text = json.dumps(fingerprints(inp), indent=2, sort_keys=True)
        if args.out:
            args.out.write_text(text + "\n", encoding="utf-8")
        print(text)
        return 0
    pre = json.loads(args.prereg.read_text(encoding="utf-8"))
    served = args.model16 if args.group == "mid" else args.model17
    try:
        result = run_group(inp, args.group, args.out, served, prereg=pre)
    except PreregMismatchError as exc:
        print(f"refusing to run: {exc}", file=sys.stderr)
        return 3
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"results_{args.group}.json").write_text(
        json.dumps(result, indent=2, sort_keys=True, default=str), encoding="utf-8"
    )
    print(result["metrics_sha256"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
