# ruff: noqa: E501 (long plain-English sentences)
"""Final results summary for the frozen 5-day models (#274). Pure and read-only.

It reads two JSON documents the owner (or the lead, with approval) saves from the running system:
  GET /api/v1/research/h05/report          -> the lane's own report (frozen protocol numbers, verdicts)
  GET /api/v1/research/lanes/outcome-ledger -> one row per recorded pick, with the NIFTY 50 comparison

and prints one plain-English page. It recalculates NO verdict, touches no database and imports nothing from the
lane's scoring code: every number is copied from those two documents; the only arithmetic here is counting rows
and averaging the ledger's stored fractions. Nothing is made up for a missing field; it is shown as "n/a".

    python -m swing_trade_ml.shadow_lanes.final_results --report report.json --ledger ledger.json [--out final.md]
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import fmean
from typing import Any

STATUSES = ("completed", "immature", "missing", "blocked")
MODEL_BY_GROUP = {"large": 2, "mid": 16, "small": 17}  # the frozen models as named in the h05 protocol

HEADER = (
    "Results are hypothetical fixed-rule selections after assumed costs, not executable portfolio returns. "
    "A score is a ranking number, not a probability of profit. These are the lane's frozen numbers; nothing "
    "here is a new verdict."
)


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x * 100:.2f}%"


def _range(r: dict | None) -> str:
    if not r or r.get("low") is None:
        return f"n/a ({(r or {}).get('note') or 'no range'})"
    return f"{_pct(r['mean'])} (90% range {_pct(r['low'])} to {_pct(r['high'])}, {r['days']} signal days)"


def ledger_summary(ledger: dict[str, Any]) -> dict[str, Any]:
    """Per (run, group): pick counts by status and the NIFTY comparison of the completed picks."""
    rows = [r for r in ledger.get("rows", []) if r.get("kind") == "pick"]
    sessions = [r for r in ledger.get("rows", []) if r.get("kind") == "session"]
    out: dict[tuple, dict[str, Any]] = {}
    by: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        by[(r["run_no"], r["group"])].append(r)
    for key, picks in sorted(by.items()):
        counts = Counter(p["status"] for p in picks)
        done = [p for p in picks if p["status"] == "completed"]
        excess = [p["excess_vs_benchmark"] for p in done if p.get("excess_vs_benchmark") is not None]
        nets = [p["net_return"] for p in done if p.get("net_return") is not None]
        bench = [p["benchmark_return"] for p in done if p.get("benchmark_return") is not None]
        out[key] = {
            "picks": len(picks),
            **{s: counts[s] for s in STATUSES},
            "mean_net": fmean(nets) if nets else None,
            "mean_nifty": fmean(bench) if bench else None,
            "mean_excess_vs_nifty": fmean(excess) if excess else None,
            "n_with_nifty": len(excess),
            "win_rate": (sum(1 for x in nets if x > 0) / len(nets)) if nets else None,
        }
    return {
        "groups": out,
        "missed_sessions": Counter(s["run_no"] for s in sessions),
        "counts": ledger.get("counts", {}),
        # An empty totals list proves nothing: report False, never a vacuous True.
        "all_totals_reconcile": bool(ledger.get("totals"))
        and all(t.get("reconciles") for t in ledger.get("totals", [])),
        "events": ledger.get("events", []),
    }


def render(report: dict[str, Any], ledger: dict[str, Any]) -> str:
    led = ledger_summary(ledger)
    runs = report.get("runs", [])
    # "Final" only when every run is closed; an open run gives an interim measurement, never a result.
    final = bool(runs) and all(r.get("status") == "closed" for r in runs)
    title = (
        "final forward results" if final else "INTERIM forward results (a run is still open: no verdict yet)"
    )
    lines = [
        f"# Frozen 5-day models: {title}",
        "",
        f"> {HEADER}",
        f"> Protocol `{report.get('protocol_code')}` hash `{str(report.get('protocol_hash'))[:16]}` accepted: {report.get('protocol_accepted')}",
        *[
            f"> {a}" if str(a).startswith("ASSUMPTION:") else f"> ASSUMPTION: {a}"
            for a in report.get("assumptions", [])
        ],
        "",
        "Baselines available in the lane's own data: every eligible stock (the SELECTION baseline), random five "
        "(same days, same costs) and the NIFTY 50 over each trade's window (ledger). A momentum baseline is NOT "
        "part of the lane's forward data (see the plan note).",
        "",
    ]
    for run in report.get("runs", []):
        lines += [
            f"## Run {run['run_no']} ({run['status']}) {run['start_day']} to {run['end_day']}",
            f"- sessions in window {run['sessions_in_window']} · recorded {run['days_recorded']} · missed {len(run['days_missed'])}",
            *[f"  - MISSED {m['signal_day']}: {m['reason']}" for m in run.get("missed_sessions", [])],
            "",
        ]
        for g, s in run["groups"].items():
            e, t = s["endpoint_label"], s["shadow_trade"]
            picks_t, base_t = t["counted_picks"], t["baseline_every_eligible_stock"]
            lg = led["groups"].get((run["run_no"], g), {})
            lines += [
                f"### {g} cap (model {MODEL_BY_GROUP.get(g, '?')})",
                f"- cases: signal days {s['signal_days']} · stock-days scored {s['scored']} · not scored {sum(s['not_scored'].values())} "
                f"{s['not_scored'] or ''} · counted picks {s['counted_selections']} · repeats not counted {s['repeat_not_counted']} · "
                f"outcomes still immature {s['pending_outcomes']}",
                f"- ledger status of recorded picks: completed {lg.get('completed', 0)} · immature {lg.get('immature', 0)} · "
                f"missing {lg.get('missing', 0)} · blocked {lg.get('blocked', 0)}",
                f"- reached +2% at session 5: picks {_pct(e['counted_picks']['hit_rate'])} (n={e['counted_picks']['n']}) vs every eligible stock "
                f"{_pct(e['baseline_every_eligible_stock']['hit_rate'])} (n={e['baseline_every_eligible_stock']['n']}); daily edge {_range(e['daily_edge_vs_baseline'])}",
                f"- shadow trade, net of costs: picks {_pct(picks_t['mean_net_return'])} (finished {picks_t['finished']}, win rate {_pct(picks_t['win_rate'])}) "
                f"vs every eligible stock {_pct(base_t['mean_net_return'])} (finished {base_t['finished']}); daily edge {_range(t['daily_edge_vs_baseline'])}",
                f"- random five (5th to 95th percentile): {t['random_5_same_days_5th_to_95th_percentile']} · {t['picks_vs_random_note'] or 'no random yardstick'}",
                f"- picks' own daily net return (economic test): {_range(t['daily_picks_net_return'])}",
                f"- higher-cost test: picks {_pct(t['higher_cost_sensitivity']['counted_picks']['mean_net_return'])} vs every eligible stock "
                f"{_pct(t['higher_cost_sensitivity']['baseline_every_eligible_stock']['mean_net_return'])}",
                f"- vs NIFTY 50 (ledger, completed picks with an index window, n={lg.get('n_with_nifty', 0)}): picks net {_pct(lg.get('mean_net'))}, "
                f"NIFTY {_pct(lg.get('mean_nifty'))}, mean excess {_pct(lg.get('mean_excess_vs_nifty'))} (a plain average of overlapping trades, no range)",
                f"- exits {picks_t['exits']} · same-candle {picks_t['ambiguous_same_candle']} · unresolved {picks_t['unresolved']} · flagged corporate action {picks_t['corporate_action_flagged']}",
                "",
            ]
    v = report.get("verdict", {})
    lines.append("## Verdict (the frozen rule, taken from the report)")
    if "state" in v:
        lines.append(f"- {v.get('why', 'not calculated')}")
    else:
        for g, info in v.items():
            c = info["combined"]
            lines.append(
                f"- {g}: SELECTION {c['selection']['verdict']} · ECONOMIC {c['economic']['verdict']} · {c['reading']}"
            )
    lines += [
        "",
        "## Ledger checks",
        f"- every (run, day, group) total reconciles: {led['all_totals_reconcile']}",
        f"- missed sessions by run: {dict(led['missed_sessions']) or 'none'}",
        f"- lane events that are neither picks nor misses: {len(led['events'])}",
        *[f"  - run {e['run_no']} {e['signal_day']} {e['kind']}: {e['detail']}" for e in led["events"][:20]],
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="final_results", description="Plain-English page from two saved JSON files"
    )
    ap.add_argument("--report", type=Path, required=True)
    ap.add_argument("--ledger", type=Path, required=True)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    text = render(json.loads(a.report.read_text("utf-8")), json.loads(a.ledger.read_text("utf-8")))
    print(text)
    if a.out:
        a.out.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
