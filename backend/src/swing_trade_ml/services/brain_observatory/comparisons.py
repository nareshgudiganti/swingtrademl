# ruff: noqa: E501 (long report sentences)
"""One entry point for the five simple comparisons (V3-B-01): every stock, random five, the five strongest risers,
NIFTY 50 and cash. For NEW research tests. Pure: no database, and nothing live calls it.

It adds no second version of a comparison. Picking, drawing and averaging come from `baselines` (evidence-defs-v1), and every
trade, NIFTY included, is scored by `replay_scoring.strict_score`. What it adds is that a comparison is fair:

- every line gets the same days, stock list, trade rule and costs, because they are given once;
- each answer stands beside the same answer at harder costs;
- unfinished trades and stocks without prices are counted apart, and too few cases says so;
- the result carries its seed, number of draws, costs and definitions, so that it can be repeated.

Owner decisions, 1 Jan 2027: the evidence-defs-v1 values; costs from `services/costs.py` with one harder line; equal
risers taken by name, A to Z; random picks drawn from every listed stock, finished or not, because which trades
finish is only known later. Signed tests keep their own versions (`tests/test_shared_comparisons.py`, slice 1).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

import pandas as pd

from swing_trade_ml.brain.cost_stress import HARSHEST
from swing_trade_ml.brain.horizon_grid import _index_after
from swing_trade_ml.brain.portfolio_sim import Pick
from swing_trade_ml.brain.replay_scoring import (
    HALF_OUT,
    HORIZON_BARS,
    NORMAL,
    STOP,
    TARGET,
    CostStress,
    StrictOutcome,
    strict_score,
)
from swing_trade_ml.core.config import settings
from swing_trade_ml.services.brain_observatory import baselines, defs

Picks = Mapping[date, Sequence[str]]
Results = dict[tuple[str, date], StrictOutcome]

NOT_ENOUGH = "Not enough cases"
LINES = {
    "model": "Model or idea",
    "every_stock": "Every stock",
    "random_5": "Random five",
    "strongest_risers": "Five strongest risers",
    "nifty": "NIFTY 50, same days",
    "cash": "Cash",
}


@dataclass(frozen=True, slots=True)
class Rule:
    """How each trade ends. The stop is checked before the target; otherwise sold at the last day's close."""

    horizon: int
    target: float
    stop: float
    half_out: float | None


SETTLED = Rule(HORIZON_BARS, TARGET, STOP, HALF_OUT)  # +8% / -4%, half out at +5%, 15 trading days


@dataclass(frozen=True, slots=True)
class Accounts:
    """Ask for whole-account results too. `days`: every trading day from the first decision to the end."""

    days: Sequence[date]
    sectors: Mapping[str, str | None]
    capital: float
    runs: int = defs.PORTFOLIO_RANDOM_RUNS


def score_pool(
    bars: Mapping[str, pd.DataFrame], days: Sequence[date], rule: Rule, costs: CostStress
) -> Results:
    """Each stock bought at the open after each decision day. A stock without a bar that day has no result."""
    out: Results = {}
    for symbol, df in bars.items():
        bar_days = list(df["day"])
        have = set(bar_days)
        for day in days:
            k = _index_after(bar_days, day) if day in have else None
            if k is not None:
                out[(symbol, day)] = strict_score(
                    df.iloc[k : k + rule.horizon],
                    horizon=rule.horizon,
                    target=rule.target,
                    stop=rule.stop,
                    half_out=rule.half_out,
                    stress=costs,
                )
    return out


def _check(picks: Picks, pool: Picks, rule: Rule, costs: CostStress, harder: CostStress) -> None:
    if not any(picks.values()):
        raise ValueError("There are no picks to compare.")
    if rule.horizon > defs.BLOCK_DAYS:
        raise ValueError(
            f"Trades of up to {defs.BLOCK_DAYS} trading days can be compared, not {rule.horizon}: the confidence "
            "range would treat overlapping trades as independent."
        )
    if harder.charges_x < costs.charges_x or harder.extra_slip < costs.extra_slip or harder == costs:
        raise ValueError(
            f"The harder costs ({harder.label}) must be harder than the chosen ones ({costs.label})."
        )
    for what, lists in (("picked", picks), ("on the stock list", pool)):
        for day, symbols in lists.items():
            if len(set(symbols)) != len(symbols):
                raise ValueError(f"{day}: a stock is {what} twice.")
    for day, symbols in picks.items():
        other = sorted(set(symbols) - set(pool.get(day, ())))
        if other:
            raise ValueError(f"{day}: {', '.join(other)} not on that day's stock list, so the sides differ.")


def _index_average(
    picks: Picks, results: Results, index_bars: pd.DataFrame | None, costs: CostStress
) -> tuple[float | None, int]:
    """NIFTY over each finished trade's own days, bought and sold at the costs of a stock trade."""
    if index_bars is None or index_bars.empty:
        return None, 0
    got = []
    for day, symbols in picks.items():
        for symbol in symbols:
            trade = results.get((symbol, day))
            if trade is None or trade.net_return is None:
                continue
            held = index_bars[(index_bars["day"] > day) & (index_bars["day"] <= trade.exit_day)]
            if len(held):  # no target and no stop: simply held to the trade's last day
                whole = strict_score(
                    held, horizon=len(held), target=float("inf"), stop=1.0, half_out=None, stress=costs
                )
                got.append(whole.net_return)
    return (sum(got) / len(got) if got else None), len(got)


def _cost_words(costs: CostStress) -> dict:
    return {
        "label": costs.label,
        "slippage_bps_per_side": settings.PAPER_SLIPPAGE_BPS,
        "tax_bps_buy": settings.PAPER_TAX_BPS_BUY,
        "tax_bps_sell": settings.PAPER_TAX_BPS_SELL,
        "fee_per_sale_inr": settings.PAPER_DP_CHARGE_PER_SELL,
        "brokerage_per_order_inr": settings.PAPER_BROKERAGE_PER_ORDER,
        "charges_x": costs.charges_x,
        "extra_slip": costs.extra_slip,
    }


def compare(
    picks: Picks,
    pool: Picks,
    bars: dict[str, pd.DataFrame],
    index_bars: pd.DataFrame | None,
    *,
    rule: Rule = SETTLED,
    costs: CostStress = NORMAL,
    harder: CostStress = HARSHEST,
    seed: int = defs.RANDOM_SEED,
    draws: int = defs.TRADE_RANDOM_DRAWS,
    accounts: Accounts | None = None,
) -> dict:
    """`picks[day]` are the model's stocks, best first; `pool[day]` is the whole list it chose from that day.

    Every line is measured on the days the model picked something. Raises ValueError when the two sides could not
    be compared fairly (a pick outside the day's list, a stock listed twice, a trade longer than 15 days)."""
    _check(picks, pool, rule, costs, harder)
    chosen = {d: list(picks[d]) for d in sorted(picks) if picks[d]}
    listed = {d: sorted(pool[d]) for d in chosen}
    names = {s for symbols in listed.values() for s in symbols}
    prices = {s: df for s, df in bars.items() if s in names and len(df)}

    def measure(c: CostStress) -> tuple[dict, tuple[float | None, int], Results]:
        results = score_pool(prices, list(chosen), rule, c)
        t = baselines.trade_level(chosen, listed, prices, draws=draws, seed=seed, outcomes=results)
        return t, _index_average(chosen, results, index_bars, c), results

    (base, base_index, results), (dear, dear_index, _) = measure(costs), measure(harder)

    def counted(key: str) -> dict:
        b = base[key]
        return {
            "avg_net": b["avg_net"],
            "avg_net_harder": dear[key]["avg_net"],
            **{k: b[k] for k in ("picked", "finished", "open", "no_data", "hit_rate")},
        }

    rand = base["random_5"]
    done = dict.fromkeys(listed, 0)
    for (symbol, day), trade in results.items():
        done[day] += trade.net_return is not None and symbol in listed[day]
    taken = {d: min(defs.TOP_N, len(listed[d])) for d in listed}
    finished_per_draw = sum(taken[d] * done[d] / len(listed[d]) for d in listed)
    edge, dear_edge = base["edge"], dear["edge"]
    return {
        "defs": defs.EVIDENCE_DEFS_VERSION,
        "label": defs.OBSERVED_NOT_PROOF,
        "rule": {
            "horizon": rule.horizon,
            "target": rule.target,
            "stop": rule.stop,
            "half_out": rule.half_out,
        },
        "seed": seed,
        "draws": draws,
        "costs": {"normal": _cost_words(costs), "harder": _cost_words(harder)},
        "period": [min(chosen).isoformat(), max(chosen).isoformat()],
        "days": len(chosen),
        "enough_cases": edge["days"] >= defs.MIN_CONFIDENCE_DAYS,
        "lines": {
            "model": counted("candidate"),
            "every_stock": counted("every_stock"),
            "random_5": {
                "avg_net": rand["avg_net_mean"],
                "avg_net_harder": dear["random_5"]["avg_net_mean"],
                "p5": rand["p5"],
                "p95": rand["p95"],
                "model_beats_share": rand["beaten_share"],
                "draws": rand["draws"],
                "picked_per_draw": sum(taken.values()),
                "finished_per_draw": finished_per_draw,
            },
            "strongest_risers": counted("momentum_5"),
            "nifty": {"avg_net": base_index[0], "avg_net_harder": dear_index[0], "finished": base_index[1]},
            "cash": {"avg_net": 0.0, "avg_net_harder": 0.0, "finished": None},
        },
        "edge": {
            "days": edge["days"],
            "mean": edge["mean"],
            "lower_bound": edge["lower_bound"],
            "mean_harder": dear_edge["mean"],
            "lower_bound_harder": dear_edge["lower_bound"],
        },
        "accounts": None
        if accounts is None
        else _accounts(chosen, listed, prices, index_bars, rule, costs, seed, accounts),
    }


def _accounts(
    chosen, listed, prices, index_bars, rule: Rule, costs: CostStress, seed: int, ask: Accounts
) -> dict:
    """The evidence-defs-v1 accounts. That replay knows one trade rule and today's costs, so it refuses others."""
    if rule != SETTLED or costs != NORMAL:
        raise ValueError("The account replay works only with the settled 15-day rule at normal costs.")
    ordered = [
        Pick(d, s, float(len(symbols) - i), ask.sectors.get(s))
        for d, symbols in chosen.items()
        for i, s in enumerate(symbols)
    ]
    priced = {d: [s for s in symbols if s in prices] for d, symbols in listed.items()}
    return baselines.portfolio_level(
        ordered,
        priced,
        prices,
        list(ask.days),
        dict(ask.sectors),
        index_bars,
        capital=ask.capital,
        runs=ask.runs,
        seed=seed,
    )


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x:+.2%}"


def report_text(result: dict) -> str:
    """The comparison as plain Markdown."""
    r, c = result["rule"], result["costs"]
    half = "" if r["half_out"] is None else f", half sold at {r['half_out']:+.1%}"
    n = c["normal"]
    lines = [
        "## Compared with simple choices",
        "",
        f"{result['period'][0]} to {result['period'][1]}, {result['days']} days with picks. Trade: bought at the next "
        f"open, {r['target']:+.1%} target, {-r['stop']:+.1%} stop{half}, {r['horizon']} trading days at most.",
        "",
        "| | Finished trades | Average per trade | Harder costs |",
        "|---|---|---|---|",
    ]
    for key, name in LINES.items():
        row = result["lines"][key]
        if key == "cash":
            cases = "-"
        elif key == "random_5":
            cases = f"about {row['finished_per_draw']:.0f} per draw"
        else:
            cases = str(row["finished"])
        lines.append(f"| {name} | {cases} | {_pct(row['avg_net'])} | {_pct(row['avg_net_harder'])} |")
    model, every = result["lines"]["model"], result["lines"]["every_stock"]
    edge = result["edge"]
    lines += [
        "",
        f"Left out: model {model['open']} unfinished and {model['no_data']} without prices; every stock "
        f"{every['open']} unfinished and {every['no_data']} without prices.",
    ]
    if result["enough_cases"]:
        lines.append(
            f"Model minus every stock, per day: {_pct(edge['mean'])} (lower bound {_pct(edge['lower_bound'])}); at "
            f"harder costs {_pct(edge['mean_harder'])}."
        )
    else:
        lines.append(
            f"{NOT_ENOUGH}: {edge['days']} days with finished trades, {defs.MIN_CONFIDENCE_DAYS} are needed."
        )
    lines += [
        "",
        f"To repeat it: {result['defs']}, seed {result['seed']}, {result['draws']} random draws. Costs: slippage "
        f"{n['slippage_bps_per_side']:g} bps per side, taxes {n['tax_bps_buy']:g} bps on buys and "
        f"{n['tax_bps_sell']:g} bps on sales, Rs {n['fee_per_sale_inr']:g} per sale ({n['label']}). Harder costs: "
        f"{c['harder']['label']}.",
        f"{result['label']}.",
    ]
    return "\n".join(lines) + "\n"
