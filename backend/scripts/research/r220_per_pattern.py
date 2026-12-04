# ruff: noqa: E501, N812, RUF059, RUF046, F401
"""#220 step B1: READ-ONLY per-pattern breakdown of the existing #219 5-day large-cap candidates.

Research only, not wired into anything. No training of any new candidate: C2/C3 are the SAME walk-forward fits the
#219 runner makes (same config, same data), re-run for SCORING ONLY and checked against the #219 figures; C1 is model 2
as served. Reads the local dev database in a read-only session (SELECT only). Writes only the JSON it is told to.

A "pattern" is one of the four setups in brain/modules/m12_stock/setups.py (find_setups), recomputed point-in-time from
the stock's own candles up to and including the signal session (last 300 bars, as the Brain's DatedReader does).

Run (with the #219 code tree on PYTHONPATH because the local dev DB predates the newest ORM columns):
  R219_DATABASE_URL=... PYTHONPATH=<#219 backend/src> python r220_per_pattern.py --model2 <joblib> --out out.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

import numpy as np

from swing_trade_ml.brain.lanes import h05_rules as R
from swing_trade_ml.brain.lanes import r4_5d as X
from swing_trade_ml.brain.lanes import r4_5d_run as RUN
from swing_trade_ml.brain.modules.m12_stock.setups import find_setups

PATTERNS = ("pullback in up-trend", "breakout", "base", "breakdown")
GROUPS = (*PATTERNS, "ANY", "NONE")  # ANY = at least one pattern, NONE = no pattern
MIN_TAG_POOL_A = 5  # architecture A: tagged stocks needed that day for the "every tagged stock" reference
MIN_TAG_POOL_B = X.MIN_SCORED  # architecture B: same 10-scored rule as #219
MIN_DAYS = 100  # evaluable = at least this many matured days ...
MIN_PICKS = 300  # ... and this many counted picks (see the report for why)
TRAIN_MIN_ROWS = 5000  # a pattern-specific model needs at least this many labelled training rows (see report)


def rng(values):
    r = X.block_range(values) if len(values) >= 5 else None
    return None if r is None else [round(r[0] * 100, 3), round(r[1] * 100, 3)]  # percent per trade


def pct(v):
    return None if v is None else round(v * 100, 3)


def tag_all(inp, panel) -> dict[tuple[date, str], frozenset]:
    """Pattern labels for every (session, stock) with >= 60 bars, point-in-time."""
    tags: dict[tuple[date, str], frozenset] = {}
    for sym, df in inp.candles.items():
        if df.empty:
            continue
        days = [RUN._day(t) for t in df["ts"]]
        b = df[["open", "high", "low", "close", "volume"]].astype(float).reset_index(drop=True)
        for i, d in enumerate(days):
            if i + 1 < 60:
                continue
            tags[(d, sym)] = frozenset(s.label for s in find_setups(b.iloc[max(0, i - 299) : i + 1]))
    return tags


def in_group(tagset: frozenset, g: str) -> bool:
    if g == "ANY":
        return bool(tagset)
    if g == "NONE":
        return not tagset
    return g in tagset


def window_scores(name, runs, sessions, panel, pools, bundle, m2_names, with_c1):
    """Same scorers as r4_5d_run.run(): C1 model 2 as served; C2/C3 refit per run (purged, embargoed)."""
    scores: dict[str, dict[date, dict[str, float]]] = defaultdict(dict)
    n_train = {}
    for k, days in enumerate(runs):
        if with_c1:
            scores["C1"] |= RUN.score_rows(
                panel,
                pools,
                days,
                m2_names,
                lambda x: bundle["estimator"].predict_proba(bundle["scaler"].transform(x))[:, 1],
            )
        last = X.last_training_index(sessions, runs[k][0])
        tr = RUN.training_frame(panel, sessions, last)
        xx, yy = tr[list(X.FEATURE_NAMES)].to_numpy(np.float64), tr["target"].to_numpy()
        n_train[k] = len(tr)
        for cid in ("C2", "C3"):
            scaler, est = X.fit_candidate(cid, xx, yy)
            scores[cid] |= RUN.score_rows(
                panel, pools, days, X.FEATURE_NAMES, lambda x, s=scaler, e=est: X.predict(s, e, x)
            )
        print(f"  {name} run {k + 1}/{len(runs)} fitted ({len(tr)} rows)", file=sys.stderr, flush=True)
    return scores, n_train


def coverage(runs, pools, tags, outcomes):
    days = [d for r in runs for d in r]
    out = {}
    for g in GROUPS:
        per_day = {d: [s for s in pools[d] if in_group(tags.get((d, s), frozenset()), g)] for d in days}
        stock_days = sum(len(v) for v in per_day.values())
        total = sum(len(pools[d]) for d in days)
        resolved = [outcomes[(d, s)].net for d in days for s in per_day[d] if outcomes[(d, s)].net is not None]
        out[g] = {
            "signal_days": len(days),
            "days_with_any": sum(bool(v) for v in per_day.values()),
            "days_tagged_pool_ge5": sum(len(v) >= MIN_TAG_POOL_A for v in per_day.values()),
            "days_tagged_pool_ge10": sum(len(v) >= MIN_TAG_POOL_B for v in per_day.values()),
            "stock_days": stock_days,
            "share_of_pool_stock_days": round(stock_days / total, 4) if total else None,
            "distinct_stocks": len({s for v in per_day.values() for s in v}),
            "resolved_trades": len(resolved),
            "mean_net_all_tagged_pct": pct(X.safe_mean(resolved)),
            "hit_rate_pct": round(100 * sum(v > 0 for v in resolved) / len(resolved), 2) if resolved else None,
        }
    return out


def pattern_effect(runs, pools, tags, outcomes, g):
    """Daily (tagged mean net - whole-pool mean net): does the pattern itself carry an edge?"""
    series = []
    for days in runs:
        for d in days:
            tg = [s for s in pools[d] if in_group(tags.get((d, s), frozenset()), g)]
            if len(tg) < MIN_TAG_POOL_A:
                continue
            t = [outcomes[(d, s)].net for s in tg if outcomes[(d, s)].net is not None]
            a = [outcomes[(d, s)].net for s in pools[d] if outcomes[(d, s)].net is not None]
            if t and a:
                series.append(X.safe_mean(t) - X.safe_mean(a))
    return {"days": len(series), "mean_pct": pct(X.safe_mean(series)), "range_pct": rng(series)}


def arch_a(runs, sessions, pools, tags, outcomes, scores, g):
    """A: the shared scorer's normal top 5 (repeat rule as #219), kept only where the stock carries the pattern."""
    pick_s, edge_s, n_picks, n_unres = [], [], 0, 0
    for days in runs:
        picks = {d: X.top_k(scores[d])[0] for d in days}
        blocked = R.repeat_blocked({d: list(p) for d, p in picks.items() if p}, sessions)
        for d in days:
            mine = [s for s in picks[d] if (d, s) not in blocked and in_group(tags.get((d, s), frozenset()), g)]
            tg = [s for s in pools[d] if in_group(tags.get((d, s), frozenset()), g)]
            if not mine or len(tg) < MIN_TAG_POOL_A:
                continue
            n_picks += len(mine)
            n_unres += sum(outcomes[(d, s)].net is None for s in mine)
            pn = [outcomes[(d, s)].net for s in mine if outcomes[(d, s)].net is not None]
            bn = [outcomes[(d, s)].net for s in tg if outcomes[(d, s)].net is not None]
            if pn and bn:
                pick_s.append(X.safe_mean(pn))
                edge_s.append(X.safe_mean(pn) - X.safe_mean(bn))
    return {
        "days": len(pick_s),
        "picks": n_picks,
        "unresolved_picks": n_unres,
        "picks_net_pct": pct(X.safe_mean(pick_s)),
        "picks_net_range_pct": rng(pick_s),
        "edge_pct": pct(X.safe_mean(edge_s)),
        "edge_range_pct": rng(edge_s),
    }


def arch_b(runs, sessions, pools, tags, outcomes, scores, g):
    """B: the shared scorer used as a filter: top 5 by score among only the stocks carrying the pattern (own pool)."""
    pick_s, edge_s, n_picks, n_unres = [], [], 0, 0
    for days in runs:
        tpools = {d: [s for s in pools[d] if in_group(tags.get((d, s), frozenset()), g)] for d in days}
        picks = {d: X.top_k({s: scores[d][s] for s in tpools[d]})[0] if tpools[d] else [] for d in days}
        res = X.evaluate_run(days, sessions, tpools, picks, outcomes)
        pick_s += res["picks_net"]
        edge_s += res["trade_edge"]
        n_picks += res["counted_picks"]
        n_unres += res["unresolved_counted"]
    return {
        "days": len(pick_s),
        "picks": n_picks,
        "unresolved_picks": n_unres,
        "picks_net_pct": pct(X.safe_mean(pick_s)),
        "picks_net_range_pct": rng(pick_s),
        "edge_pct": pct(X.safe_mean(edge_s)),
        "edge_range_pct": rng(edge_s),
    }


def auc_in_group(runs, pools, tags, outcomes, scores, g):
    from sklearn.metrics import roc_auc_score

    ys, ps = [], []
    for days in runs:
        for d in days:
            for s in pools[d]:
                if in_group(tags.get((d, s), frozenset()), g) and outcomes[(d, s)].label is not None:
                    ys.append(outcomes[(d, s)].label)
                    ps.append(scores[d][s])
    return round(float(roc_auc_score(ys, ps)), 4) if len(set(ys)) == 2 else None, len(ys)


def evaluable(entry) -> bool:
    return entry["days"] >= MIN_DAYS and entry["picks"] >= MIN_PICKS


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model2", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args(argv)
    url = os.environ.get("R219_DATABASE_URL")
    if not url:
        print("R219_DATABASE_URL is not set", file=sys.stderr)
        return 2
    with RUN.readonly_session(url) as db:
        inp = RUN.load_inputs(db)
    fps = RUN.fingerprints(inp)
    sessions = inp.sessions
    panel = RUN.build_panel(inp)
    bundle = RUN._load_model2(args.model2)
    m2_names = list(bundle["feature_names"])
    print("tagging patterns ...", file=sys.stderr, flush=True)
    tags = tag_all(inp, panel)
    windows = {
        "W_M2": X.signal_days(sessions, X.window_start_after(sessions, X.MODEL2_LAST_TRAIN_DAY)),
        "W_FULL": X.signal_days(sessions, X.W_FULL_START),
    }
    out = {
        "experiment": "r220-per-pattern-breakdown-v1",
        "evidence_label": X.EVIDENCE_LABEL,
        "fingerprints": fps,
        "thresholds": {
            "MIN_TAG_POOL_A": MIN_TAG_POOL_A,
            "MIN_TAG_POOL_B": MIN_TAG_POOL_B,
            "MIN_DAYS": MIN_DAYS,
            "MIN_PICKS": MIN_PICKS,
            "TRAIN_MIN_ROWS": TRAIN_MIN_ROWS,
        },
        "pattern_source": "brain/modules/m12_stock/setups.py find_setups (bars up to the signal close, last 300)",
        "windows": {},
    }
    for wname, days in windows.items():
        runs, leftover = X.make_runs(days)
        all_days = [d for r in runs for d in r]
        pools = RUN.pools_for(panel, all_days)
        outcomes = RUN.outcomes_for(panel, sessions, pools)
        scores, n_train = window_scores(wname, runs, sessions, panel, pools, bundle, m2_names, wname == "W_M2")
        w = {"runs": len(runs), "days": len(all_days), "coverage": coverage(runs, pools, tags, outcomes)}
        w["pattern_effect"] = {g: pattern_effect(runs, pools, tags, outcomes, g) for g in GROUPS}
        w["candidates"] = {}
        for cid, sc in scores.items():
            cand = {"all_stocks_reference": None, "groups": {}}
            for g in GROUPS:
                a = arch_a(runs, sessions, pools, tags, outcomes, sc, g)
                b = arch_b(runs, sessions, pools, tags, outcomes, sc, g)
                au, n_au = auc_in_group(runs, pools, tags, outcomes, sc, g)
                cand["groups"][g] = {
                    "A_shared_top5_tagged": {**a, "evaluable": evaluable(a)},
                    "B_filter_top5_within_pattern": {**b, "evaluable": evaluable(b)},
                    "label_auc_in_pattern": au,
                    "label_rows_in_pattern": n_au,
                }
            w["candidates"][cid] = cand
        # reproduction check vs #219: ordinary top-5 of each candidate, all stocks (no pattern filter)
        repro = {}
        for cid, sc in scores.items():
            ps, es = [], []
            for days_r in runs:
                picks = {d: X.top_k(sc[d])[0] for d in days_r}
                res = X.evaluate_run(days_r, sessions, {d: pools[d] for d in days_r}, picks, outcomes)
                ps += res["picks_net"]
                es += res["trade_edge"]
            repro[cid] = {
                "days": len(ps),
                "mean_picks_net_pct": pct(X.safe_mean(ps)),
                "picks_net_range_pct": rng(ps),
                "mean_trade_edge_pct": pct(X.safe_mean(es)),
                "trade_edge_range_pct": rng(es),
            }
        w["reproduction_of_219_pooled"] = repro
        w["train_rows_per_run"] = n_train
        out["windows"][wname] = w
    # training-sample feasibility for a pattern-specific model: labelled finite rows tagged, up to W_M2 run-1 cutoff
    last = X.last_training_index(sessions, X.make_runs(windows["W_M2"])[0][0][0])
    tr = RUN.training_frame(panel, sessions, last)
    feas = {}
    for g in GROUPS:
        m = [in_group(tags.get((d, s), frozenset()), g) for d, s in zip(tr["day"], tr["symbol"], strict=True)]
        sub = tr[np.array(m, dtype=bool)]
        feas[g] = {
            "labelled_rows": int(len(sub)),
            "positive_rate": round(float(sub["target"].mean()), 4) if len(sub) else None,
            "distinct_stocks": int(sub["symbol"].nunique()) if len(sub) else 0,
        }
    out["training_rows_before_W_M2"] = {"all_rows": int(len(tr)), "by_group": feas, "last_train_day": sessions[last].isoformat()}
    out["setups_py_sha256"] = hashlib.sha256(
        Path(sys.modules[find_setups.__module__].__file__).read_bytes().replace(b"\r\n", b"\n")
    ).hexdigest()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=2, sort_keys=True, default=str), encoding="utf-8")
    print("done", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
