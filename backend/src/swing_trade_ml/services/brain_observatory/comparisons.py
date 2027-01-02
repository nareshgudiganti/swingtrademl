# ruff: noqa: E501 (long report sentences)
"""One entry point for the five simple comparisons (V3-B-01): every stock, random five, the five strongest risers,
NIFTY 50 and cash. For NEW research tests. Pure: no database, and nothing live calls it.

It adds no second version of a comparison. Picking, drawing and averaging come from `baselines` (evidence-defs-v1), and every
trade, NIFTY included, is scored by `replay_scoring.strict_score`. What it adds is that a comparison is fair:

- every line gets the same days, stock list, trade rule and costs, because they are given once;
- each answer stands beside the same answer at harder costs;
- a day counts only when a whole trade fits between it and the end of the prices. Near the end quick exits would
  count and slow trades drop out. The calendar decides this, never which trades finished;
- what else is unfinished or without prices is counted apart, and too few cases says so;
- "random five" is the locked comparison and always picks five. "Random, same number as the model" picks as many as
  the model did each day, and is the like-for-like one when that is not five;
- the result carries its seed, number of draws, costs and definitions, so that it can be repeated.

Owner decisions, 1 Jan 2027: the evidence-defs-v1 values; costs from `services/costs.py` with one harder line; equal
risers taken by name, A to Z; random picks drawn from every listed stock, finished or not, because which trades
finish is only known later; the same-number line beside the locked random five. Signed tests keep their own versions
(`tests/test_shared_comparisons.py`, slice 1).
"""

from __future__ import annotations

import random
from collections import Counter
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
    POSITION_INR,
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
LAST_LISTS = 15  # the newest stock lists that together judge the days after the last one
LINES = {
    "model": "Model or idea",
    "every_stock": "Every stock",
    "random_5": "Random five",
    "random_same_count": "Random, same number as the model",
    "strongest_risers": "Five strongest risers",
    "nifty": "NIFTY 50, same days",
    "cash": "Cash",
}


class NotComparableError(ValueError):
    """Nothing is wrong, but there is nothing to compare: no picks, or every day is too recent. A report may show this
    as its reason. Any other ValueError is a mistake in what was given and must not be hidden."""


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
    """Ask for whole-account results too. `days`: every trading day from the first day of the stock list to the end
    of the prices. The stock list must then cover every trading day, not only the days the model picked something:
    the random and riser accounts trade daily, whatever the model does (evidence-defs-v1)."""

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
        raise NotComparableError("There are no picks to compare.")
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


def _market_days(pool: Picks, prices: Mapping[str, pd.DataFrame]) -> list[date]:
    """Days on which at least half of the stocks listed at that time traded, so that neither one stock with longer
    prices nor many stocks that left the list long ago decide. "At that time" is the newest list up to the day; before
    the first list it is the first one. After the last list it is every stock on the newest `LAST_LISTS` lists, so that a
    very small last list does not let one stock decide. Stocks without any price are not counted."""
    traded: dict[date, set[str]] = {}
    for symbol, df in prices.items():
        for d in df["day"]:
            traded.setdefault(d, set()).add(symbol)
    lists = [(d, {s for s in pool[d] if s in prices}) for d in sorted(pool)]
    lists = [(d, symbols) for d, symbols in lists if symbols]
    newest = set().union(*(symbols for _, symbols in lists[-LAST_LISTS:]))
    days, at = [], 0
    for d in sorted(traded) if lists else ():
        while at + 1 < len(lists) and lists[at + 1][0] <= d:
            at += 1
        listed = newest if d > lists[-1][0] else lists[at][1]
        if 2 * len(traded[d] & listed) >= len(listed):
            days.append(d)
    return days


def _random_same_count(
    chosen: Picks, listed: Picks, results: Results, model: float | None, draws: int, seed: int
) -> dict:
    """As `baselines.trade_level` draws its random five, but as many stocks a day as the model picked. With five a
    day it is the same line, draw for draw."""
    rng = random.Random(seed)
    days = [
        ([None if (o := results.get((s, d))) is None else o.net_return for s in listed[d]], len(chosen[d]))
        for d in chosen
    ]
    averages = []
    for _ in range(draws):
        got = [x for returns, n in days for x in rng.sample(returns, n) if x is not None]
        if got:
            averages.append(sum(got) / len(got))
    averages.sort()
    last = len(averages) - 1
    return {
        "draws": len(averages),
        "avg_net_mean": sum(averages) / len(averages) if averages else None,
        "p5": averages[int(0.05 * last)] if averages else None,
        "p95": averages[int(0.95 * last)] if averages else None,
        "beaten_share": None
        if model is None or not averages
        else sum(model > a for a in averages) / len(averages),
    }


def _index_line(
    picks: Picks,
    results: Results,
    prices: Mapping[str, pd.DataFrame],
    index_bars: pd.DataFrame | None,
    costs: CostStress,
) -> dict:
    """NIFTY over each finished trade's own days, bought and sold at the costs of a stock trade. A trade counts only
    when the index has a price on its first and its last day; otherwise NIFTY would be held for other days."""
    index = pd.DataFrame(columns=["day"]) if index_bars is None or index_bars.empty else index_bars
    index_days = set(index["day"])
    stock_days: dict[str, list[date]] = {}
    got, left_out = [], 0
    for day, symbols in picks.items():
        for symbol in symbols:
            trade = results.get((symbol, day))
            if trade is None or trade.net_return is None:
                continue
            if symbol not in stock_days:
                stock_days[symbol] = list(prices[symbol]["day"])
            bought = stock_days[symbol][_index_after(stock_days[symbol], day)]
            if bought not in index_days or trade.exit_day not in index_days:
                left_out += 1
                continue
            held = index[(index["day"] >= bought) & (index["day"] <= trade.exit_day)]
            whole = strict_score(  # no target and no stop: simply held to the trade's last day
                held, horizon=len(held), target=float("inf"), stop=1.0, half_out=None, stress=costs
            )
            got.append(whole.net_return)
    return {"avg_net": sum(got) / len(got) if got else None, "finished": len(got), "left_out": left_out}


def _cost_words(costs: CostStress) -> dict:
    return {
        "label": costs.label,
        "trade_size_inr": POSITION_INR,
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

    Every line is measured on the days the model picked something and a whole trade fits before the prices end; the
    other days with picks are counted in `days_left_out`. Accounts run over every day instead. Raises ValueError when
    the two sides could not be compared fairly (a pick outside the day's list, a stock listed twice, a trade longer
    than 15 days), and its kind NotComparableError when there are no picks or every day is too late."""
    _check(picks, pool, rule, costs, harder)
    names = {s for symbols in pool.values() for s in symbols}
    prices = {s: df for s, df in bars.items() if s in names and len(df)}
    market = _market_days(pool, prices)
    last = market[-rule.horizon - 1] if len(market) > rule.horizon else None
    in_time = {d for d, symbols in pool.items() if symbols and last is not None and d <= last}
    picked_days = sorted(d for d in picks if picks[d])
    chosen = {d: list(picks[d]) for d in picked_days if d in in_time}
    if not chosen:
        raise NotComparableError(
            f"Too early: no day with picks has {rule.horizon} trading days of prices after it."
        )
    listed = {d: sorted(pool[d]) for d in chosen}

    def measure(c: CostStress) -> tuple[dict, dict, dict, Results]:
        results = score_pool(prices, list(chosen), rule, c)
        t = baselines.trade_level(chosen, listed, prices, draws=draws, seed=seed, outcomes=results)
        same = _random_same_count(chosen, listed, results, t["candidate"]["avg_net"], draws, seed)
        return t, same, _index_line(chosen, results, prices, index_bars, c), results

    base, base_same, base_index, results = measure(costs)
    dear, dear_same, dear_index, dear_results = measure(harder)

    def counted(key: str) -> dict:
        b = base[key]
        return {
            "avg_net": b["avg_net"],
            "avg_net_harder": dear[key]["avg_net"],
            "finished_harder": dear[key]["finished"],
            **{k: b[k] for k in ("picked", "finished", "open", "no_data", "hit_rate")},
        }

    def finished_per_draw(taken: dict[date, int], r: Results) -> float:
        """What a draw finishes on average: each day's finished share of the list, times the number taken."""
        done = Counter(d for (s, d), trade in r.items() if trade.net_return is not None and s in listed[d])
        return sum(n * done[d] / len(listed[d]) for d, n in taken.items())

    def drawn(taken: dict[date, int], b: dict, h: dict, *, like_for_like: bool) -> dict:
        can_differ = any(n < len(listed[d]) for d, n in taken.items())
        return {
            "avg_net": b["avg_net_mean"],
            "avg_net_harder": h["avg_net_mean"],
            "p5": b["p5"],
            "p95": b["p95"],
            # no share when the draws pick another number than the model, or can only pick the whole list
            "model_beats_share": b["beaten_share"] if like_for_like and can_differ else None,
            "like_for_like": like_for_like,
            "draws": b["draws"],
            "picked_per_draw": sum(taken.values()),
            "finished_per_draw": finished_per_draw(taken, results),
            "finished_per_draw_harder": finished_per_draw(taken, dear_results),
        }

    five = {d: min(defs.TOP_N, len(listed[d])) for d in listed}
    same = {d: len(symbols) for d, symbols in chosen.items()}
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
        "days_available": len(in_time),
        "days_left_out": len(picked_days) - len(chosen),
        "enough_cases": edge["days"] >= defs.MIN_CONFIDENCE_DAYS,
        "lines": {
            "model": counted("candidate"),
            "every_stock": counted("every_stock"),
            "random_5": drawn(five, base["random_5"], dear["random_5"], like_for_like=same == five),
            "random_same_count": drawn(same, base_same, dear_same, like_for_like=True),
            "strongest_risers": counted("momentum_5"),
            "nifty": {
                **base_index,
                "avg_net_harder": dear_index["avg_net"],
                "finished_harder": dear_index["finished"],
            },
            "cash": {"avg_net": 0.0, "avg_net_harder": 0.0, "finished": None, "finished_harder": None},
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
        else _accounts(picks, pool, prices, market, index_bars, rule, costs, seed, accounts),
    }


def _check_account_days(pool: Picks, market: Sequence[date], priced: set[date], days: Sequence[date]) -> None:
    """Every account trades daily from the same first day, so neither list may skip a trading day. A day on which the
    market was closed would push that day's picks to the next one, where they are not bought. `priced` are the days on
    which any stock or NIFTY has a price: the market was open then, even if most prices are missing."""
    listed = sorted(d for d, symbols in pool.items() if symbols)
    if list(days) != sorted(set(days)) or not days or days[0] != listed[0] or not set(listed) <= set(days):
        raise ValueError(
            "The account days must run in order from the first day of the stock list and include all its days."
        )
    if missing := [d for d in market if d >= days[0] and d not in set(days)]:
        raise ValueError(
            f"The account days leave out {len(missing)} trading day(s), the first is {missing[0]}."
        )
    not_traded = sorted(set(days) - set(market))
    if holes := [d for d in not_traded if d in priced]:
        raise ValueError(
            f"Most listed stocks have no price on {len(holes)} of the account days, the first is {holes[0]}."
        )
    if closed := not_traded:
        raise ValueError(
            f"The account days hold {len(closed)} on which the market was closed, first {closed[0]}."
        )
    if missing := [d for d in days if d <= listed[-1] and d not in pool]:
        raise ValueError(
            f"An account needs the stock list of every trading day, not only the days with picks: {missing[0]} has none "
            "(give an empty list for a trading day on which nothing could be bought)."
        )


def _accounts(
    picks: Picks,
    pool: Picks,
    prices: dict[str, pd.DataFrame],
    market: Sequence[date],
    index_bars: pd.DataFrame | None,
    rule: Rule,
    costs: CostStress,
    seed: int,
    ask: Accounts,
) -> dict:
    """The evidence-defs-v1 accounts, over every day of the stock list. That replay knows one trade rule and today's
    costs, so it refuses others."""
    if rule != SETTLED or costs != NORMAL:
        raise ValueError("The account replay works only with the settled 15-day rule at normal costs.")
    with_index = [*prices.values(), *([] if index_bars is None or index_bars.empty else [index_bars])]
    _check_account_days(pool, market, {d for df in with_index for d in df["day"]}, ask.days)
    ordered = [
        Pick(d, s, float(len(picks[d]) - i), ask.sectors.get(s))
        for d in sorted(picks)
        for i, s in enumerate(picks[d])
    ]
    return baselines.portfolio_level(
        ordered,
        {d: list(pool[d]) for d in pool},  # without prices too: the locked accounts draw from the whole list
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
    r, c, rows = result["rule"], result["costs"], result["lines"]
    half = "" if r["half_out"] is None else f", half sold at {r['half_out']:+.1%}"
    n = c["normal"]
    lines = [
        "## Compared with simple choices",
        "",
        f"{result['period'][0]} to {result['period'][1]}, picks on {result['days']} of {result['days_available']} days. "
        f"Trade: bought at the next open, {r['target']:+.1%} target, {-r['stop']:+.1%} stop{half}, {r['horizon']} "
        "trading days at most.",
        "",
        "| | Finished trades | Average per trade | Harder costs |",
        "|---|---|---|---|",
    ]
    for key, name in LINES.items():
        row = rows[key]
        if key == "cash":
            cases = "-"
        elif "finished_per_draw" in row:
            cases = f"about {row['finished_per_draw']:.0f} per draw"
        else:
            cases = str(row["finished"])
        lines.append(f"| {name} | {cases} | {_pct(row['avg_net'])} | {_pct(row['avg_net_harder'])} |")
    lines.append("")
    if result["days_left_out"]:
        lines.append(
            f"{result['days_left_out']} days with picks are left out of every line: fewer than {r['horizon']} trading "
            "days of prices follow them."
        )
    counted = (("model", "model"), ("every stock", "every_stock"), ("risers", "strongest_risers"))
    lines.append(
        "Left out: "
        + "; ".join(
            f"{name} {rows[key]['open']} unfinished and {rows[key]['no_data']} without prices"
            for name, key in counted
        )
        + f"; NIFTY {rows['nifty']['left_out']} without an index price on the trade's first or last day."
    )
    if any(rows[key]["open"] for _, key in counted):
        lines.append(
            "Unfinished trades belong to stocks whose prices stop or have gaps. The averages lean towards trades that ended "
            "quickly."
        )
    if any(row["finished"] != row["finished_harder"] for row in rows.values() if "finished" in row):
        lines.append(
            "At harder costs a different number of trades finished: "
            + ", ".join(
                f"{name} {rows[key]['finished_harder']}" for name, key in (*counted, ("NIFTY", "nifty"))
            )
            + "."
        )
    if not rows["random_5"]["like_for_like"]:
        lines.append(
            "The model did not pick five stocks every day, so its average cannot be set against random five, "
            "every stock or the risers. Use random with the same number, and the difference per day below."
        )
    if (share := rows["random_same_count"]["model_beats_share"]) is not None:
        lines.append(
            f"The model did better than {share:.0%} of the random draws with the same number of stocks."
        )
    edge = result["edge"]
    if result["enough_cases"]:
        lines.append(
            f"Model minus every stock, per day: {_pct(edge['mean'])} (lower bound {_pct(edge['lower_bound'])}); at "
            f"harder costs {_pct(edge['mean_harder'])} (lower bound {_pct(edge['lower_bound_harder'])})."
        )
    else:
        lines.append(
            f"{NOT_ENOUGH}: {edge['days']} days with finished trades, {defs.MIN_CONFIDENCE_DAYS} are needed."
        )
    if accounts := result["accounts"]:
        held = accounts["nifty_hold"]
        lines.append(
            f"Whole accounts from {accounts['first_day']} to {accounts['last_day']}, Rs {accounts['capital']:,.0f} each: "
            f"model {_pct(accounts['candidate']['final_net_return'])}, random five "
            f"{_pct(accounts['random_5']['final_net_return']['median'])} (middle of {accounts['random_5']['runs']} "
            f"accounts), five strongest risers {_pct(accounts['momentum_5']['final_net_return'])}, NIFTY bought and held "
            f"{_pct(held and held['final_net_return'])}, cash {_pct(0.0)}."
        )
    lines += [
        "",
        f"To repeat it: {result['defs']}, seed {result['seed']}, {result['draws']} random draws. Costs: "
        f"Rs {n['trade_size_inr']:,.0f} per trade, slippage {n['slippage_bps_per_side']:g} bps per side, taxes "
        f"{n['tax_bps_buy']:g} bps on buys and {n['tax_bps_sell']:g} bps on sales, brokerage "
        f"Rs {n['brokerage_per_order_inr']:g} per order, Rs {n['fee_per_sale_inr']:g} per sale ({n['label']}). Harder "
        f"costs: {c['harder']['label']}.",
        f"{result['label']}.",
    ]
    return "\n".join(lines) + "\n"
