# ruff: noqa: E501 (long report sentences, as in the modules it measures)
"""V3-B-01 slice 1: what every existing comparison answers today, on one small made-up market.

A model or idea is judged against five simple alternatives: every stock, random five, the five strongest risers,
NIFTY 50 and cash. Those comparisons exist in several places that grew apart. This file changes none of them. It
runs each version on the SAME made-up prices and records its answer, its number of cases, its seed, its number of
draws and its costs, so that a later shared version can be checked against known numbers.

- The prices are invented (a seeded random walk). No market data, no database, no result about any real model.
- A difference between two versions is written down in `DIFFERENCES` and shown by a test. It is not repaired here.
- The versions in `SIGNED` belong to signed or locked tests. They never move; only unsigned users may, in slice 3.
- `INVENTORY` lists every function that draws at random or is named like a comparison. A new one fails the test
  until somebody decides whether it is a further copy.

If a number here changes, a comparison changed. Do not re-record it to get a green run: first find out which
version moved, and whether it was allowed to.
"""

from __future__ import annotations

import ast
import inspect
import random
import re
from dataclasses import replace
from datetime import date, timedelta
from functools import cache
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

import swing_trade_ml
import swing_trade_ml.services.risk  # (load order: the brain package has a circular import without it)
from swing_trade_ml.brain import (
    five_day,
    phase_b,
    pit_replay,
    portfolio_sim,
    ranking_diagnostics,
    replay_report,
    replay_scoring,
    selection_lab,
    ten_day,
    walk_forward,
)
from swing_trade_ml.brain.horizon_grid import _group, summarise, top_k_by_day
from swing_trade_ml.brain.lanes import h05_protocol, h05_rules, r4_5d
from swing_trade_ml.core.config import settings
from swing_trade_ml.ml import sector_walkforward
from swing_trade_ml.services.brain_observatory import baselines, comparisons, defs
from swing_trade_ml.services.experiments import protocol as exp_protocol
from swing_trade_ml.services.experiments import rules as exp_rules
from swing_trade_ml.services.experiments import scorer as exp_scorer

# ------------------------------------------------------------------ the made-up market


def _weekdays(start: date, n: int) -> list[date]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


DAYS = _weekdays(date(2025, 5, 5), 60)  # a Monday; invented prices, so the dates carry no market information
DECISIONS = DAYS[40:50]  # two whole weeks: 20 bars of history before, and the last ones cannot finish 15 days
GAP_AT = 42  # the bar on which GAPPY opens 32% higher
NO_PRICES = "NODATA"  # on the stock list, without a single price

# name -> (daily drift, daily noise). TWIN_A and TWIN_Z share every close, so their 20-day gains tie exactly.
_STOCKS = {
    "ALPHA": (0.006, 0.010),
    "BRAVO": (0.005, 0.012),
    "CARGO": (-0.004, 0.012),
    "DELTA": (0.000, 0.009),
    "ECHO": (-0.002, 0.014),
    "FLINT": (0.001, 0.004),
    "GAPPY": (0.003, 0.010),
    "HOTEL": (-0.006, 0.010),
    "INDIA": (0.004, 0.011),
}
SECTOR = {
    "ALPHA": "bank", "BRAVO": "bank", "CARGO": "auto", "DELTA": "auto", "ECHO": "it", "FLINT": "it",
    "GAPPY": "pharma", "HOTEL": "pharma", "INDIA": "metal", "TWIN_A": "metal", "TWIN_Z": "metal",
}  # fmt: skip


def _walk(seed: str, drift: float, noise: float, *, gap_at: int | None = None, reach: float = 0.004):
    rng = random.Random(f"v3-b-01 {seed}")  # a text seed: the same on every machine
    rows, prev = [], 100.0
    for i, d in enumerate(DAYS):
        o = prev * (1 + rng.gauss(0, noise / 3)) * (1.32 if i == gap_at else 1.0)
        c = o * (1 + rng.gauss(drift, noise))
        hi, lo = max(o, c) * (1 + reach), min(o, c) * (1 - reach)
        rows.append({"day": d, "open": o, "high": hi, "low": lo, "close": c, "volume": 1_000_000.0})
        prev = c
    return pd.DataFrame(rows)


def _market() -> dict[str, pd.DataFrame]:
    bars = {s: _walk(s, *dn, gap_at=GAP_AT if s == "GAPPY" else None) for s, dn in _STOCKS.items()}
    bars["TWIN_A"] = _walk("TWIN", 0.002, 0.006)
    bars["TWIN_Z"] = bars["TWIN_A"].assign(low=bars["TWIN_A"]["low"] * 0.95)  # same closes, deeper lows
    return bars


BARS = _market()
NIFTY = _walk("NIFTY", 0.001, 0.006)
STOCKS = sorted(BARS)
POOL = {d: sorted([*STOCKS, NO_PRICES]) for d in DECISIONS}
PRICED_POOL = {d: list(STOCKS) for d in DECISIONS}
SIM_DAYS = DAYS[40:]
CAPITAL = 1_000_000.0  # for the versions that have no starting amount of their own
ACCOUNTS = 12  # random accounts per version here (each version's own number is in SETTINGS)

# The "model": made-up scores. Every version judges the same five stocks a day.
_score_rng = random.Random("v3-b-01 scores")
SCORES = {s: {d: round(_score_rng.uniform(0.40, 0.95), 6) for d in DECISIONS} for s in STOCKS}
MODEL = top_k_by_day(SCORES, DECISIONS, 5)
FOLD = walk_forward.Fold(cutoff=DECISIONS[0] - timedelta(days=1), start=DECISIONS[0], end=DECISIONS[-1])

# The paper cost settings, pinned so that a developer's own .env cannot move a recorded number.
COST_SETTINGS = {
    "PAPER_SLIPPAGE_BPS": 5.0,
    "PAPER_BROKERAGE_PER_ORDER": 0.0,
    "PAPER_TAX_BPS_BUY": 11.9,
    "PAPER_TAX_BPS_SELL": 10.4,
    "PAPER_DP_CHARGE_PER_SELL": 15.93,
}


@pytest.fixture(autouse=True)
def _pinned_costs(monkeypatch):
    for name, value in COST_SETTINGS.items():
        monkeypatch.setattr(settings, name, value)


# ------------------------------------------------------------------ one adapter per version
#
# Each returns {comparison: {"value": average result or account return, "cases": ..., ...}}, calling the version's
# own code with the version's own rules. A comparison that is left out is one the version does not have.

COMPARISONS = ("every_stock", "random_5", "strongest_risers", "nifty", "cash")


def _row(value, cases=None, **more) -> dict:
    return {"value": value, "cases": cases, **more}


def _default(fn, name: str):
    return inspect.signature(fn).parameters[name].default


def observatory_trades() -> dict:
    t = baselines.trade_level(MODEL, POOL, BARS, NIFTY)
    every, mom, rand = t["every_stock"], t["momentum_5"], t["random_5"]
    return {
        "every_stock": _row(
            every["avg_net"], every["finished"], still_open=every["open"], no_data=every["no_data"]
        ),
        "random_5": _row(rand["avg_net_mean"], rand["draws"]),
        "strongest_risers": _row(mom["avg_net"], mom["finished"], still_open=mom["open"]),
        "nifty": _row(t["nifty_matched"]["avg_net"], t["nifty_matched"]["finished"]),
        "cash": _row(t["cash"]["avg_net"]),
    }


def shared_trades() -> dict:
    """The one entry point for new tests (slices 2 and 2b). It measures only the first five of the ten days: fewer than
    15 trading days follow the others. On those days it must give the Observatory's answer, number for number."""
    lines = comparisons.compare(MODEL, POOL, BARS, NIFTY)["lines"]
    every, risers, rand = lines["every_stock"], lines["strongest_risers"], lines["random_5"]
    return {
        "every_stock": _row(
            every["avg_net"], every["finished"], still_open=every["open"], no_data=every["no_data"]
        ),
        "random_5": _row(rand["avg_net"], rand["draws"]),
        "random_same_count": _row(lines["random_same_count"]["avg_net"], lines["random_same_count"]["draws"]),
        "strongest_risers": _row(risers["avg_net"], risers["finished"], still_open=risers["open"]),
        "nifty": _row(lines["nifty"]["avg_net"], lines["nifty"]["finished"]),
        "cash": _row(lines["cash"]["avg_net"]),
    }


def observatory_accounts() -> dict:
    a = baselines.portfolio_baselines(
        PRICED_POOL, BARS, SIM_DAYS, SECTOR, NIFTY, capital=CAPITAL, runs=ACCOUNTS
    )
    return {
        "random_5": _row(a["random_5"]["final_net_return"]["median"], a["random_5"]["runs"]),
        "strongest_risers": _row(a["momentum_5"]["final_net_return"], a["momentum_5"]["trades"]),
        "nifty": _row(a["nifty_hold"]["final_net_return"]),
        "cash": _row(a["cash"]["final_net_return"]),
    }


def _settled() -> dict:
    """Every stock and day under the settled +8% / -4% / 15-day rule, as Phase B and the replay score it."""
    return walk_forward.outcomes_for(
        BARS, DECISIONS, replay_scoring.HORIZON_BARS, replay_scoring.TARGET, replay_scoring.STOP
    )


def _averages(picks, outcomes) -> dict:
    s = summarise(_group(picks, outcomes))
    return _row(s["avg_net"], s["ideas"])


def phase_b_trades() -> dict:
    out = _settled()
    risers = top_k_by_day(walk_forward.momentum_scores(BARS, DECISIONS), DECISIONS, phase_b.TOP_K)
    rand = phase_b.random5_trade(DECISIONS, POOL, out, candidate_avg=None)
    matched = phase_b.risk_matched_random(
        MODEL, PRICED_POOL, out, SECTOR, phase_b.vol20_by_day(BARS, DECISIONS)
    )
    nifty = phase_b.nifty_matched(MODEL, out, NIFTY)
    return {
        "every_stock": _averages(POOL, out),
        "random_5": _row(rand["avg_net_mean"], rand["draws"]),
        "random_same_risk": _row(matched["avg_net_mean"], matched["ideas"]),
        "strongest_risers": _averages(risers, out),
        "nifty": _row(nifty["avg_net"], nifty["ideas"]),
        "cash": _row(phase_b.CASH["final_net_return"]),
    }


def phase_b_accounts() -> dict:
    r = phase_b.portfolio_random5(PRICED_POOL, BARS, SIM_DAYS, buckets=SECTOR, draws=ACCOUNTS)
    risers = top_k_by_day(walk_forward.momentum_scores(BARS, DECISIONS), DECISIONS, phase_b.TOP_K)
    m = phase_b.portfolio_strategy(risers, BARS, SIM_DAYS, buckets=SECTOR)
    return {
        "random_5": _row(r["final_net_return_median"], r["runs"]),
        "strongest_risers": _row(m["final_net_return"], m["trades"]),
        "nifty": _row(phase_b.nifty_buy_and_hold(NIFTY, SIM_DAYS)["final_net_return"]),
        "cash": _row(phase_b.CASH["final_net_return"]),
    }


class _StockList:
    """Stands in for the one query the walk-forward run makes: the watchlisted stocks."""

    def execute(self, _query):
        return self

    def scalars(self):
        return [SimpleNamespace(tradingsymbol=s) for s in STOCKS]


def walk_forward_trades() -> dict:
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(walk_forward, "load_bars", lambda _db, _symbols, _upto: BARS)
        res = walk_forward.run_walk_forward(
            _StockList(),
            first_start=FOLD.start,
            last_end=FOLD.end,
            train_fn=lambda *_a: SimpleNamespace(roc_auc=None),
            score_fn=lambda _db, i, _m, _after: SCORES[i.tradingsymbol],
        )
    p = res["pooled"]
    return {
        "every_stock": _row(p["every_stock"]["avg_net"], p["every_stock"]["ideas"]),
        "strongest_risers": _row(p["momentum"]["avg_net"], p["momentum"]["ideas"]),
    }


@cache
def _five_day_result() -> dict:
    inp = five_day.Inputs(bars=BARS, nifty=NIFTY, scores=SCORES, folds=[FOLD], buckets=SECTOR)
    return five_day.evaluate(inp, portfolio_draws=ACCOUNTS, stresses=[])


def five_day_trades() -> dict:
    s = _five_day_result()["skill"]
    return {
        "every_stock": _row(s["every_stock"]["avg_net"], s["every_stock"]["ideas"]),
        "random_5": _row(s["random_5"]["avg_net_mean"], s["random_5"]["draws"]),
        "strongest_risers": _row(s["momentum"]["avg_net"], s["momentum"]["ideas"]),
        "nifty": _row(s["nifty_matched"]["avg_net"], s["nifty_matched"]["ideas"]),
        "cash": _row(s["cash"]["avg_net"]),
    }


def _account_rows(a: dict, risers: str) -> dict:
    return {
        "random_5": _row(a["random_5_accounts"]["final_net_return_median"], a["random_5_accounts"]["runs"]),
        "strongest_risers": _row(a[risers]["final_net_return"], a[risers]["trades"]),
        "nifty": _row(a["nifty_held"]["final_net_return"]),
        "cash": _row(a["cash"]["final_net_return"]),
    }


def five_day_accounts() -> dict:
    return _account_rows(_five_day_result()["portfolio"], "momentum_5")


@cache
def _ten_day_result() -> dict:
    return ten_day.evaluate(
        BARS, [FOLD], lambda _fold: SCORES, nifty=NIFTY, buckets=SECTOR, account_draws=ACCOUNTS
    )


def ten_day_trades() -> dict:
    p, b = _ten_day_result()["pooled"], _ten_day_result()["benchmarks"]
    return {
        "every_stock": _row(p["every_stock"]["avg_net"], p["every_stock"]["ideas"]),
        "random_5": _row(b["random_5"]["avg_net_mean"], b["random_5"]["draws"]),
        "strongest_risers": _row(p["momentum"]["avg_net"], p["momentum"]["ideas"]),
        "nifty": _row(b["nifty_matched"]["avg_net"], b["nifty_matched"]["ideas"]),
        "cash": _row(b["cash"]["avg_net"]),
    }


def ten_day_accounts() -> dict:
    return _account_rows(_ten_day_result()["benchmarks"]["accounts"], "strongest_risers_5")


def portfolio_sim_accounts() -> dict:
    five = dict.fromkeys(DECISIONS, 5)
    r = portfolio_sim.random_baseline(
        PRICED_POOL, five, BARS, SIM_DAYS, SECTOR, capital=CAPITAL, draws=ACCOUNTS
    )
    rules = portfolio_sim.rules_only_baseline(
        PRICED_POOL, BARS, SIM_DAYS, SECTOR, capital=CAPITAL, per_day=five, draws=ACCOUNTS
    )
    return {
        "random_5": _row(r["return_mean"], r["draws"]),
        "random_rules_only": _row(rules["total_return"]["median"], rules["draws"]),
    }


def replay_report_trades() -> dict:
    out = _settled()
    every = replay_report.all_eligible_stats(POOL, out)
    r = replay_report.random_baseline(POOL, dict.fromkeys(DECISIONS, 5), out)
    return {
        "every_stock": _row(
            every["avg_net_return"],
            every["resolved"],
            still_open=every["open"],
            no_data=every["no_price_data"],
        ),
        "random_5": _row(r["mean"], r["draws"]),
    }


def pit_replay_accounts() -> dict:
    accounts = pit_replay.random_accounts(
        PRICED_POOL, dict.fromkeys(DECISIONS, 5), BARS, SIM_DAYS, {}, SECTOR.get, draws=ACCOUNTS
    )
    r = pit_replay.random_row(accounts, {})
    return {
        "random_5": _row(r["return"]["median"], r["draws"]),
        "nifty": _row(pit_replay.nifty_row(NIFTY, SIM_DAYS)["return"]),
        "cash": _row(pit_replay.CASH_ROW["return"]),
    }


def _lab_returns() -> dict:
    return {(s, d): selection_lab.forward_return(BARS[s], d) for s in STOCKS for d in DECISIONS}


def selection_lab_ranking() -> dict:
    """The lab judges ranking only: the value is the five risers' return ABOVE the day's middle stock, no costs."""
    m = selection_lab.top5_measures(selection_lab.momentum_scores(BARS, DECISIONS), _lab_returns())
    return {"strongest_risers": _row(m["excess"], m["days"], above_average_stock=m["excess_vs_mean"])}


LANE_BARS = {s: {r.day: (r.open, r.high, r.low, r.close) for r in df.itertuples()} for s, df in BARS.items()}


def _lane_trades(group: str) -> dict:
    """(day, stock) -> the locked 5-day trade, as the h05 lane scores it."""
    return {
        (d, s): h05_rules.simulate_trade(LANE_BARS[s], DAYS, d, LANE_BARS[s][d][3], group)
        for d in DECISIONS
        for s in STOCKS
    }


def r4_trades() -> dict:
    trades = _lane_trades(r4_5d.GROUP)
    out = {k: r4_5d.Outcome(t.net_return, None, None, t.flags) for k, t in trades.items()}
    picks = {d: r4_5d.top_k(r4_5d.momentum_scores(LANE_BARS, d, PRICED_POOL[d])[0])[0] for d in DECISIONS}
    res = r4_5d.evaluate_run(DECISIONS, DAYS, PRICED_POOL, picks, out)
    rand = h05_rules.random_k_distribution(res["random_pools"])
    return {
        "every_stock": _row(r4_5d.safe_mean(res["pool_net"]), sum(len(p) for p in res["random_pools"])),
        "random_5": _row(r4_5d.safe_mean(rand), len(rand)),
        "strongest_risers": _row(
            r4_5d.safe_mean(res["picks_net"]), res["counted_picks"], repeats_left_out=res["blocked_repeats"]
        ),
    }


def h05_trades() -> dict:
    trades = _lane_trades("mid")
    pools = [[trades[(d, s)].net_return for s in STOCKS] for d in DECISIONS]
    rand = h05_rules.random_k_distribution(pools)
    return {
        "every_stock": _row(r4_5d.safe_mean([sum(p) / len(p) for p in pools]), sum(map(len, pools))),
        "random_5": _row(r4_5d.safe_mean(rand), len(rand)),
    }


EXPERIMENT = replace(
    exp_protocol.PROTOCOL_V1,
    costs=exp_protocol.Costs(
        brokerage_per_order=0.0, tax_bps_buy=11.9, tax_bps_sell=10.4, dp_charge_per_sell=15.93
    ),
)
INDEX_ID = 99


class _StoredCandles:
    """Answers the experiment scorer's three reads from the made-up market: stocks, candles, corporate actions."""

    def __init__(self) -> None:
        self.ids = dict(enumerate(STOCKS, start=1))
        self._rows: list = []
        self._asked = 0

    def execute(self, _query):
        self._asked += 1
        if self._asked == 1:
            self._rows = list(self.ids.items())
        else:
            self._rows = self.candles
        return self

    def all(self):
        return self._rows

    def scalars(self, _query):
        return []


def experiment_trades(sessions: int = 5) -> dict:
    nifty, universe, held, dropped = [], [], [], set()
    frames = {**dict(enumerate((BARS[s] for s in STOCKS), start=1)), INDEX_ID: NIFTY}
    for d in DECISIONS:
        i = DAYS.index(d)
        window = DAYS[i + 1 : i + 1 + sessions]
        db = _StoredCandles()
        db.candles = [
            (iid, exp_scorer._ist_midnight(r.day), r.open, r.close)
            for iid, df in frames.items()
            for r in df.itertuples()
            if r.day in window
        ]
        n, u, count, left_out = exp_scorer._Benchmarks(db, INDEX_ID, EXPERIMENT).get(window[0], window[-1])
        nifty.append(n)
        universe.append(u)
        dropped.add((count, left_out))
        for s in MODEL[d]:
            held.append(
                exp_rules.simulate(
                    LANE_BARS[s][window[0]][0], LANE_BARS[s][window[-1]][3], EXPERIMENT
                ).gross_return
            )
    return {
        "every_stock": _row(
            r4_5d.safe_mean(universe), len(universe), stocks_used_and_left_out=sorted(dropped)
        ),
        "same_stock_held": _row(r4_5d.safe_mean(held), len(held)),
        "nifty": _row(r4_5d.safe_mean(nifty), len(nifty)),
    }


def _ranking_frame() -> pd.DataFrame:
    out = _settled()
    rows = [
        {"day": d, "symbol": s, "score": SCORES[s][d], "ret": o.net_return}
        for (s, d), o in sorted(out.items())
        if o.net_return is not None
    ]
    return pd.DataFrame(rows)


def ranking_diagnostics_trades() -> dict:
    """Best 3, not 5: the tool needs three times as many stocks as it picks, and the market has eleven."""
    r = ranking_diagnostics.random_percentile(_ranking_frame(), k=3)
    return {"random_5": _row(r["random_mean"], r["days"])}


def sector_test_ranking() -> dict:
    got = []
    returns = _lab_returns()
    for d in DECISIONS:
        g = pd.DataFrame(
            [
                {"symbol": s, "score": SCORES[s][d], "forward_return": returns[(s, d)], "target": 0,
                 "decision_date": pd.Timestamp(d)}
                for s in STOCKS
                if returns[(s, d)] is not None
            ]
        )  # fmt: skip
        if len(g):
            got.append(sector_walkforward._day_metrics(g, 5, sector_walkforward.RANDOM_DRAWS, None))
    return {
        "every_stock": _row(r4_5d.safe_mean([m["all_return"] for m in got]), len(got)),
        "random_5": _row(r4_5d.safe_mean([m["random_return"] for m in got]), len(got)),
    }


VERSIONS = {
    "shared, trades": shared_trades,
    "observatory, trades": observatory_trades,
    "observatory, accounts": observatory_accounts,
    "phase_b, trades": phase_b_trades,
    "phase_b, accounts": phase_b_accounts,
    "walk_forward, trades": walk_forward_trades,
    "five_day, trades": five_day_trades,
    "five_day, accounts": five_day_accounts,
    "ten_day, trades": ten_day_trades,
    "ten_day, accounts": ten_day_accounts,
    "portfolio_sim, accounts": portfolio_sim_accounts,
    "replay_report, trades": replay_report_trades,
    "pit_replay, accounts": pit_replay_accounts,
    "selection_lab, ranking": selection_lab_ranking,
    "r4_5d, trades": r4_trades,
    "h05, trades": h05_trades,
    "experiments, trades": experiment_trades,
    "ranking_diagnostics, trades": ranking_diagnostics_trades,
    "sector_walkforward, ranking": sector_test_ranking,
}


# ------------------------------------------------------------------ what they answered on 1 Jan 2027
#
# "value": average result per trade after costs, or the account's total return for the "accounts" versions. "cases":
# finished trades (every stock, risers, NIFTY), draws or accounts (random), days where the version averages by day.
# The accounts use 12 random accounts here to stay quick; each version's own number is in SETTINGS.

RECORDED: dict[str, dict[str, dict]] = {
    "shared, trades": {  # re-recorded by slice 2b: five of the ten days are too late to finish and are left out
        "every_stock": {"value": 0.0089667578, "cases": 55, "still_open": 0, "no_data": 5},
        "random_5": {"value": 0.0088799052, "cases": 1000},
        "random_same_count": {"value": 0.0088799052, "cases": 1000},
        "strongest_risers": {"value": 0.0254181985, "cases": 25, "still_open": 0},
        "nifty": {"value": -0.0164068262, "cases": 25},
        "cash": {"value": 0.0},
    },
    "observatory, trades": {
        "every_stock": {"value": 0.0016631197, "cases": 78, "still_open": 32, "no_data": 10},
        "random_5": {"value": 0.0016282097, "cases": 1000},
        "strongest_risers": {"value": 0.0289982267, "cases": 31, "still_open": 19},
        "nifty": {"value": -0.014275232, "cases": 36},
        "cash": {"value": 0.0},
    },
    "observatory, accounts": {
        "random_5": {"value": 0.0094147975, "cases": 12},
        "strongest_risers": {"value": 0.0134734897, "cases": 9},
        "nifty": {"value": -0.0337062439},
        "cash": {"value": 0.0},
    },
    "phase_b, trades": {
        "every_stock": {"value": 0.0016631197, "cases": 78},
        "random_5": {"value": -0.0028010957, "cases": 1000},
        "random_same_risk": {"value": -0.0004398939, "cases": 36},
        "strongest_risers": {"value": 0.0148157106, "cases": 34},
        "nifty": {"value": -0.014275232, "cases": 36},
        "cash": {"value": 0.0},
    },
    "phase_b, accounts": {
        "random_5": {"value": 0.0087023953, "cases": 12},
        "strongest_risers": {"value": -0.0069871553, "cases": 15},
        "nifty": {"value": -0.0340880906},
        "cash": {"value": 0.0},
    },
    "walk_forward, trades": {
        "every_stock": {"value": 0.0016631197, "cases": 78},
        "strongest_risers": {"value": 0.0148157106, "cases": 34},
    },
    "five_day, trades": {
        "every_stock": {"value": -0.004927714, "cases": 102},
        "random_5": {"value": -0.0048246298, "cases": 1000},
        "strongest_risers": {"value": 0.0033832011, "cases": 48},
        "nifty": {"value": -0.0065812673, "cases": 44},
        "cash": {"value": 0.0},
    },
    "five_day, accounts": {
        "random_5": {"value": -0.0040483049, "cases": 12},
        "strongest_risers": {"value": -0.0220540018, "cases": 21},
        "nifty": {"value": -0.0340880906},
        "cash": {"value": 0.0},
    },
    "ten_day, trades": {
        "every_stock": {"value": 0.0047757093, "cases": 110},
        "random_5": {"value": 0.0044521881, "cases": 1000},
        "strongest_risers": {"value": 0.0159496021, "cases": 50},
        "nifty": {"value": -0.0087033478, "cases": 50},
        "cash": {"value": 0.0},
    },
    "ten_day, accounts": {
        "random_5": {"value": 0.0060451679, "cases": 12},
        "strongest_risers": {"value": -0.0040372935, "cases": 17},
        "nifty": {"value": -0.0340880906},
        "cash": {"value": 0.0},
    },
    "portfolio_sim, accounts": {
        "random_5": {"value": 0.0114897775, "cases": 12},
        "random_rules_only": {"value": 0.0099607312, "cases": 12},
    },
    "replay_report, trades": {
        "every_stock": {"value": 0.0016631197, "cases": 78, "still_open": 32, "no_data": 10},
        "random_5": {"value": 0.0012235606, "cases": 200},
    },
    "pit_replay, accounts": {
        "random_5": {"value": 0.0074779505, "cases": 12},
        "nifty": {"value": -0.0262846226},
        "cash": {"value": 0.0},
    },
    "selection_lab, ranking": {
        "strongest_risers": {"value": 0.0146115485, "cases": 5, "above_average_stock": 0.0251552163},
    },
    "r4_5d, trades": {
        "every_stock": {"value": -0.0051790353, "cases": 33},
        "random_5": {"value": -0.0058757649, "cases": 200},
        "strongest_risers": {"value": 0.0025615263, "cases": 11, "repeats_left_out": 39},
    },
    "h05, trades": {
        "every_stock": {"value": -0.0084331814, "cases": 110},
        "random_5": {"value": -0.0086372132, "cases": 200},
    },
    "experiments, trades": {
        "every_stock": {"value": 0.0036687221, "cases": 10, "stocks_used_and_left_out": [(10, 1), (11, 0)]},
        "same_stock_held": {"value": 0.0025879748, "cases": 50},
        "nifty": {"value": -0.002623974, "cases": 10},
    },
    "ranking_diagnostics, trades": {
        "random_5": {"value": 0.0085094344, "cases": 5},
    },
    "sector_walkforward, ranking": {
        "every_stock": {"value": 0.0225477822, "cases": 5},
        "random_5": {"value": 0.0218191367, "cases": 5},
    },
}

DOES_NOT_HAVE = {
    "observatory, accounts": {"every_stock"},
    "phase_b, accounts": {"every_stock"},
    "walk_forward, trades": {"random_5", "nifty", "cash"},
    "five_day, accounts": {"every_stock"},
    "ten_day, accounts": {"every_stock"},
    "portfolio_sim, accounts": {"every_stock", "strongest_risers", "nifty", "cash"},
    "replay_report, trades": {"strongest_risers", "nifty", "cash"},
    "pit_replay, accounts": {"every_stock", "strongest_risers"},
    "selection_lab, ranking": {"every_stock", "random_5", "nifty", "cash"},
    "r4_5d, trades": {"nifty", "cash"},
    "h05, trades": {"strongest_risers", "nifty", "cash"},
    "experiments, trades": {"random_5", "strongest_risers", "cash"},
    "ranking_diagnostics, trades": {"every_stock", "strongest_risers", "nifty", "cash"},
    "sector_walkforward, ranking": {"strongest_risers", "nifty", "cash"},
}


def _same(got, want) -> bool:
    if isinstance(want, float):
        return got == pytest.approx(want, abs=1e-9)
    return got == want


def _changes(version: str) -> list[str]:
    """Which recorded numbers of one version no longer hold."""
    _five_day_result.cache_clear()
    _ten_day_result.cache_clear()
    got, want = VERSIONS[version](), RECORDED[version]
    out = [f"{version}: {name}" for name in sorted(set(got) ^ set(want))]
    for name in sorted(set(got) & set(want)):
        for key in sorted(set(got[name]) | set(want[name])):
            a, b = got[name].get(key), want[name].get(key)
            if not _same(a, b):
                out.append(f"{version}: {name} {key} was {b}, now {a}")
    return out


@pytest.mark.parametrize("version", VERSIONS)
def test_each_version_still_gives_its_recorded_answer(version):
    assert _changes(version) == []


@pytest.mark.parametrize("version", VERSIONS)
def test_the_same_seed_gives_the_same_answer_twice(version):
    _five_day_result.cache_clear()
    _ten_day_result.cache_clear()
    first = VERSIONS[version]()
    _five_day_result.cache_clear()
    _ten_day_result.cache_clear()
    assert VERSIONS[version]() == first


@pytest.mark.parametrize("version", VERSIONS)
def test_each_of_the_five_comparisons_is_recorded_or_listed_as_missing(version):
    have = set(RECORDED[version]) & set(COMPARISONS)
    assert have | DOES_NOT_HAVE.get(version, set()) == set(COMPARISONS)
    assert not have & DOES_NOT_HAVE.get(version, set())


# ------------------------------------------------------------------ seeds, draws and costs


def test_the_shared_version_answers_exactly_as_the_observatory_does_on_days_that_can_finish():
    whole = DECISIONS[:5]  # the last of them has exactly 15 trading days after it
    assert len(DAYS) - 1 - DAYS.index(whole[-1]) == replay_scoring.HORIZON_BARS
    t = baselines.trade_level({d: MODEL[d] for d in whole}, {d: POOL[d] for d in whole}, BARS, NIFTY)
    got = shared_trades()
    for line, key in (("every_stock", "every_stock"), ("strongest_risers", "momentum_5"), ("nifty", "nifty_matched")):
        assert got[line]["value"] == pytest.approx(t[key]["avg_net"], abs=1e-12)
        assert got[line]["cases"] == t[key]["finished"]
    assert got["random_5"]["value"] == t["random_5"]["avg_net_mean"]
    assert got["random_same_count"] == got["random_5"]  # the model picks five a day here
    assert _default(comparisons.compare, "seed") == _default(baselines.trade_level, "seed")
    assert _default(comparisons.compare, "draws") == _default(baselines.trade_level, "draws")


def _settings_today() -> dict:
    """version -> (seed, random draws of trades, random accounts), read from the code, never from a document."""
    d = _default
    return {
        "observatory": (
            d(baselines.trade_level, "seed"),
            d(baselines.trade_level, "draws"),
            d(baselines.portfolio_baselines, "runs"),
        ),
        "phase_b, five_day, ten_day": (phase_b.RANDOM_SEED, phase_b.RANDOM_DRAWS, phase_b.PORTFOLIO_DRAWS),
        "portfolio_sim random": (
            d(portfolio_sim.random_baseline, "seed"), None, d(portfolio_sim.random_baseline, "draws"),
        ),
        "portfolio_sim rules only": (
            d(portfolio_sim.rules_only_baseline, "seed"), None, d(portfolio_sim.rules_only_baseline, "draws"),
        ),
        "replay_report": (
            d(replay_report.random_baseline, "seed"), d(replay_report.random_baseline, "draws"), None,
        ),
        "pit_replay": (pit_replay.SEED, None, pit_replay.DRAWS),
        "r4_5d, h05": (
            d(h05_rules.random_k_distribution, "seed"), d(h05_rules.random_k_distribution, "draws"), None,
        ),
        "ranking_diagnostics": (
            d(ranking_diagnostics.random_percentile, "seed"),
            d(ranking_diagnostics.random_percentile, "draws"),
            None,
        ),
        "sector_walkforward": (sector_walkforward.RANDOM_SEED, sector_walkforward.RANDOM_DRAWS, None),
    }  # fmt: skip


SETTINGS = {
    "observatory": (20_261_015, 1_000, 200),  # evidence-defs-v1
    "phase_b, five_day, ten_day": (7, 1_000, 200),
    "portfolio_sim random": (11, None, 30),
    "portfolio_sim rules only": (11, None, 200),
    "replay_report": (7, 200, None),
    "pit_replay": (12, None, 200),
    "r4_5d, h05": (7, 200, None),
    "ranking_diagnostics": (7, 500, None),
    "sector_walkforward": (7, 200, None),  # seeded afresh each day from (seed, day)
}


def test_seeds_and_draws_are_the_recorded_ones():
    assert _settings_today() == SETTINGS


def _flat(n: int = 20) -> pd.DataFrame:
    return pd.DataFrame(
        [{"day": d, "open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0} for d in DAYS[:n]]
    )


def _flat_trade_costs() -> dict[str, float]:
    """What a trade loses when the price never moves: each version's whole cost, slippage and charges together."""
    flat = _flat()
    lane = dict.fromkeys(DAYS, (100.0, 100.0, 100.0, 100.0))

    def h05(group: str, stress: bool = False) -> float:
        return h05_rules.simulate_trade(lane, DAYS, DAYS[0], 100.0, group, stress=stress).net_return

    days = list(flat["day"])
    return {
        "settled rule (observatory, phase_b, walk_forward, replay_report)": replay_scoring.strict_score(
            flat
        ).net_return,
        "five_day": five_day.score_trade(flat, 1, ref_close=100.0, sell_close_at=5)[0].net_return,
        "ten_day": ten_day.score_trade(flat).net_return,
        "h05 large and r4_5d": h05("large"),
        "h05 mid": h05("mid"),
        "h05 small": h05("small"),
        "h05 large, harder costs": h05("large", stress=True),
        "experiments": exp_rules.simulate(100.0, 100.0, EXPERIMENT).net_return,
        "NIFTY held, observatory and pit_replay": baselines.nifty_hold(flat, days, CAPITAL)[
            "final_net_return"
        ],
        "NIFTY held, phase_b, five_day, ten_day": phase_b.nifty_buy_and_hold(flat, days)["final_net_return"],
        "selection_lab": selection_lab.forward_return(flat, DAYS[0]),
    }


FLAT_TRADE_COSTS = {
    "settled rule (observatory, phase_b, walk_forward, replay_report)": -0.0036224001,
    "five_day": -0.0036224001,
    "ten_day": -0.0046186774,
    "h05 large and r4_5d": -0.004380012,
    "h05 mid": -0.0063695851,
    "h05 small": -0.0073629631,
    "h05 large, harder costs": -0.012699933,
    "experiments": -0.004380012,
    "NIFTY held, observatory and pit_replay": -0.0032405535,
    "NIFTY held, phase_b, five_day, ten_day": -0.0036224001,
    "selection_lab": 0.0,
}


def test_the_cost_of_a_trade_that_goes_nowhere_is_the_recorded_one():
    got = _flat_trade_costs()
    assert got.keys() == FLAT_TRADE_COSTS.keys()
    assert {k: v for k, v in got.items() if not _same(v, FLAT_TRADE_COSTS[k])} == {}


def test_both_sides_of_a_comparison_pay_the_same_costs_except_in_the_experiments():
    """If the model picks every stock, its edge over every stock must be nothing at all."""
    everyone = {d: list(STOCKS) for d in DECISIONS}
    assert walk_forward.daily_edge(everyone, everyone, _settled()) == [0.0] * len(DECISIONS)
    # The experiment ledger is the exception: its pick pays costs, its NIFTY and every-stock lines do not.
    fill = exp_rules.simulate(100.0, 100.0, EXPERIMENT)
    assert fill.net_return < 0 == fill.gross_return
    assert 'excess_vs_nifty": None if nifty is None else fill.net_return - nifty' in inspect.getsource(
        exp_scorer
    )


# ------------------------------------------------------------------ the differences, written down and shown

DIFFERENCES = {
    "ties": "Risers with the same 20-day gain: observatory, selection_lab and r4_5d take the first name A to Z; phase_b, "
    "walk_forward, five_day and ten_day take the last.",
    "unfinished": "Random five: observatory and replay_report draw from every listed stock and then drop what has no "
    "result; phase_b, five_day, ten_day and r4_5d draw only from trades that did finish, so late days "
    "lean on the few that ended early.",
    "gaps": "r4_5d does not rank a riser after an unexplained overnight gap above 20%; the others do.",
    "repeats": "r4_5d counts a stock again only after its earlier pick is over; the other trade versions count it every day.",
    "replacement": "ranking_diagnostics may draw the same stock twice on one day; the others never do.",
    "nifty_size": "NIFTY held: observatory and pit_replay charge the whole account once, phase_b charges a trade of "
    "Rs 40,000, so the flat depository fee weighs more.",
    "nifty_start": "NIFTY held: pit_replay buys a day later (the first fill day) than observatory and phase_b.",
    "accounts": "Riser accounts: the same account rules, so observatory and phase_b part only through the tie rule. One "
    "different stock a day is enough to turn a gain into a loss here.",
    "exits": "Each horizon has its own trade: +8%/-4% in 15 days with half sold at +5%; +6%/-3.5% in 10 days; +2%/-4% "
    "with a trailing stop up to 30 calendar days; +2%/-4% in 5 sessions.",
    "late_days": "The shared version leaves out days with fewer trading days after them than a trade may last, and the "
    "NIFTY line of a trade without an index price on its first or last day. The observatory counts what finished.",
    "gross": "selection_lab and sector_walkforward rank on returns without any cost; the others are after costs.",
}


def test_difference_ties():
    scores = walk_forward.momentum_scores(BARS, DECISIONS)
    a_first = baselines.momentum_picks(BARS, PRICED_POOL, DECISIONS)
    z_first = top_k_by_day(scores, DECISIONS, 5)
    apart = [d for d in DECISIONS if set(a_first[d]) != set(z_first[d])]
    assert len(apart) == 6
    for d in apart:
        assert set(a_first[d]) - set(z_first[d]) == {"TWIN_A"}
        assert set(z_first[d]) - set(a_first[d]) == {"TWIN_Z"}
        assert scores["TWIN_A"][d] == scores["TWIN_Z"][d]


def test_difference_unfinished():
    """One finished and five unfinished stocks: Phase B always draws the finished one, the Observatory only
    when it comes up, and a draw without it gives no average at all."""
    d = DECISIONS[0]
    done = replay_scoring.StrictOutcome("target", 0.07, 4, True, False, DAYS[45])
    outcomes = {(s, d): replace(done) for s in STOCKS[:1]} | {(s, d): five_day.OPEN for s in STOCKS[1:7]}
    pool = {d: STOCKS[:7]}
    assert phase_b.random5_trade([d], pool, outcomes, candidate_avg=None, draws=100)["draws"] == 100
    t = baselines.trade_level({d: STOCKS[:1]}, pool, BARS, draws=100, outcomes=outcomes)
    assert 0 < t["random_5"]["draws"] < 100


def test_difference_gaps_and_repeats():
    after_gap = DAYS[GAP_AT]
    ranked, left_out = r4_5d.momentum_scores(LANE_BARS, after_gap, STOCKS)
    assert left_out == {"GAPPY": "overnight_gap_over_20pct"} and "GAPPY" not in ranked
    assert "GAPPY" in baselines.momentum_picks(BARS, PRICED_POOL, [after_gap])[after_gap]
    r = RECORDED["r4_5d, trades"]["strongest_risers"]
    assert r["cases"] + r["repeats_left_out"] == 5 * len(DECISIONS)


def test_difference_accounts():
    """Give Phase B's account the Observatory's riser lists and it ends with the Observatory's result."""
    picks = baselines.momentum_picks(BARS, PRICED_POOL, DECISIONS)
    got = phase_b.portfolio_strategy(picks, BARS, SIM_DAYS, buckets=SECTOR, capital=CAPITAL)
    want = RECORDED["observatory, accounts"]["strongest_risers"]
    assert (
        got["final_net_return"] == pytest.approx(want["value"], abs=1e-9) and got["trades"] == want["cases"]
    )
    assert RECORDED["phase_b, accounts"]["strongest_risers"]["value"] < 0 < want["value"]


def test_difference_replacement():
    """Two picks from six stocks, one of them the winner. Without replacement a draw holds the winner in 1/3 of the
    draws; with replacement in 1 - (5/6)^2 = 30.6%, because the same stock can come up twice."""
    frame = pd.DataFrame([{"day": DAYS[0], "score": 6 - i, "ret": float(i == 0)} for i in range(6)])
    share = ranking_diagnostics.random_percentile(frame, k=2, draws=20_000)["share_random_at_least_as_good"]
    assert share == pytest.approx(1 - (5 / 6) ** 2, abs=0.01)


def test_difference_exits():
    rule = (replay_scoring.TARGET, replay_scoring.STOP, replay_scoring.HORIZON_BARS, replay_scoring.HALF_OUT)
    assert rule == (0.08, 0.04, 15, 0.05)
    assert (ten_day.TARGET, ten_day.STOP, ten_day.HORIZON_BARS) == (0.06, 0.035, 10)
    assert (five_day.TARGET, five_day.STOP, five_day.TIME_STOP_DAYS) == (0.02, 0.04, 30)
    lane = (h05_protocol.TRADE_TARGET, h05_protocol.TRADE_STOP, h05_protocol.TRADE_SESSIONS)
    assert lane == (0.02, 0.04, 5)


def test_difference_nifty():
    whole = baselines.nifty_hold(NIFTY, SIM_DAYS, CAPITAL)["final_net_return"]
    assert whole > phase_b.nifty_buy_and_hold(NIFTY, SIM_DAYS)["final_net_return"]  # the fee weighs less
    later = baselines.nifty_hold(NIFTY, SIM_DAYS[1:], pit_replay.CAPITAL)["final_net_return"]
    assert RECORDED["pit_replay, accounts"]["nifty"]["value"] == pytest.approx(later, abs=1e-9)
    assert whole != pytest.approx(later, abs=1e-4)


def test_what_the_versions_do_agree_on():
    """The safe starting point for one shared version: the 20-day gain, and the settled rule's every-stock line."""
    wf_scores = walk_forward.momentum_scores(BARS, DECISIONS)
    assert selection_lab.momentum_scores(BARS, DECISIONS) == wf_scores
    d = DECISIONS[0]  # before the gap, so r4_5d leaves nobody out
    r4_scores, left_out = r4_5d.momentum_scores(LANE_BARS, d, STOCKS)
    assert left_out == {} and r4_scores == pytest.approx({s: wf_scores[s][d] for s in STOCKS}, abs=1e-12)
    lines = ("observatory, trades", "phase_b, trades", "walk_forward, trades", "replay_report, trades")
    assert (
        len({(RECORDED[v]["every_stock"]["value"], RECORDED[v]["every_stock"]["cases"]) for v in lines}) == 1
    )


def test_risers_are_chosen_without_any_later_price():
    """Cutting the prices off at the decision day must not change who the strongest risers are."""
    for d in DECISIONS:
        cut = {s: df[df["day"] <= d].reset_index(drop=True) for s, df in BARS.items()}
        lane_cut = {s: {x: b for x, b in per.items() if x <= d} for s, per in LANE_BARS.items()}
        assert walk_forward.momentum_scores(cut, [d]) == walk_forward.momentum_scores(BARS, [d])
        assert selection_lab.momentum_scores(cut, [d]) == selection_lab.momentum_scores(BARS, [d])
        assert baselines.momentum_picks(cut, PRICED_POOL, [d]) == baselines.momentum_picks(
            BARS, PRICED_POOL, [d]
        )
        assert r4_5d.momentum_scores(lane_cut, d, STOCKS) == r4_5d.momentum_scores(LANE_BARS, d, STOCKS)


# ------------------------------------------------------------------ signed versions, and no further copy

# Module -> why it may never move to a shared version. Their files and results stay as they are.
# To settle before slice 3: brain/pit_replay.py and ml/sector_walkforward.py also belong to written protocols. Until the
# owner says otherwise, treat them as not movable either.
SIGNED = {
    "brain/walk_forward.py": "wf-protocol-v1, and five_day, ten_day and phase_b read it",
    "brain/five_day.py": "fd-protocol-v1 (frozen file)",
    "brain/portfolio_sim.py": "fd-protocol-v1 (frozen file)",
    "brain/ten_day.py": "td-protocol-v1 (frozen file)",
    "brain/phase_b.py": "evidence plan Phase B, settings tag phase-b-settings",
    "brain/selection_lab.py": "sl-protocol-v1.1",
    "brain/lanes/r4_5d.py": "R4 research envelope #219, pre-registered fingerprints",
    "brain/lanes/h05_rules.py": "the 5-day trial (h05 protocol hash)",
    "services/experiments/protocol.py": "horizon-v1, costs stored with the protocol",
}

PACKAGE = Path(swing_trade_ml.__file__).parent


def test_the_signed_list_matches_the_code():
    assert [f for f in SIGNED if not (PACKAGE / f).exists()] == []
    for module in (five_day, ten_day):
        frozen = {p.split("swing_trade_ml/")[1] for p in module.FROZEN_FILES if p.endswith(".py")}
        assert frozen - {"brain/five_day_train.py"} <= set(SIGNED)  # the trainer makes no comparison
    names = {v.split(",")[0] for v in VERSIONS}
    stems = {"h05_rules": "h05", "protocol": "experiments"}
    assert {stems.get(Path(f).stem, Path(f).stem) for f in SIGNED} <= names


# Where research comparisons live. Brain decision modules are left out (they draw nothing), and so are the customer
# screens that compare an account with NIFTY (services/insights, weekly_paper_report, paper_forward_view).
SEARCHED = ("brain", "services/brain_observatory", "services/experiments", "simulation", "shadow_lanes", "ml")
NAMED = re.compile(r"random|momentum|nifty|benchmark|baseline|buy_and_hold|rules_only|index_matched")
DRAWS = {"sample", "choice", "choices", "randrange", "integers", "permutation", "shuffle"}

MEASURED = "a version measured above"
USES = "uses or prints a version above"
OTHER_COPY = "a further copy of its own, not measured here"
RANGE = "draws for a confidence range or a power study, not a comparison"
NOT_ONE = "not a comparison"

INVENTORY = {
    "brain/five_day.py::nifty_downtrend": NOT_ONE,
    "brain/lanes/h05_power.py::_group_day_series": RANGE,
    "brain/lanes/h05_power.py::bootstrap_positions": RANGE,
    "brain/lanes/h05_power.py::history_positions": RANGE,
    "brain/lanes/h05_rules.py::block_range": RANGE,
    "brain/lanes/h05_rules.py::random_k_distribution": MEASURED,
    "brain/lanes/r4_5d.py::momentum_scores": MEASURED,
    "brain/lanes/r4_5d_run.py::momentum": USES,
    "brain/lanes/r4_d1a_run.py::momentum": USES,
    "brain/pause_check.py::iid_streak_and_months": RANGE,
    "brain/pause_check.py::pick_day": OTHER_COPY,
    "brain/phase_b.py::nifty_buy_and_hold": MEASURED,
    "brain/phase_b.py::nifty_matched": MEASURED,
    "brain/phase_b.py::portfolio_random5": MEASURED,
    "brain/phase_b.py::random5_trade": MEASURED,
    "brain/phase_b.py::risk_matched_random": MEASURED,
    "brain/phase_b.py::rules_only_real": USES,
    "brain/pit_replay.py::_random_line": USES,
    "brain/pit_replay.py::nifty_row": MEASURED,
    "brain/pit_replay.py::random_accounts": MEASURED,
    "brain/pit_replay.py::random_row": MEASURED,
    "brain/portfolio_sim.py::beats_rules_only": USES,
    "brain/portfolio_sim.py::compare_with_rules_only": USES,
    "brain/portfolio_sim.py::random_baseline": MEASURED,
    "brain/portfolio_sim.py::random_picks": MEASURED,
    "brain/portfolio_sim.py::rules_only_baseline": MEASURED,
    "brain/portfolio_sim.py::rules_only_inputs": USES,
    "brain/portfolio_sim.py::rules_only_picks": MEASURED,
    "brain/portfolio_sim.py::rules_only_report": USES,
    "brain/portfolio_sim.py::run_rules_only_comparison": USES,
    "brain/prediction_reliability.py::paired_days_own_baseline": NOT_ONE,
    "brain/ranking_diagnostics.py::random_percentile": MEASURED,
    "brain/replay_report.py::random_baseline": MEASURED,
    "brain/selection_lab.py::block_quantile": RANGE,
    "brain/selection_lab.py::momentum_scores": MEASURED,
    "brain/stock_split.py::split_population": NOT_ONE,
    "brain/ten_day.py::_benchmarks": MEASURED,
    "brain/ten_day.py::benchmark_lines": USES,
    "brain/trial_journal.py::index_baseline": OTHER_COPY,
    "brain/walk_forward.py::bootstrap_low": RANGE,
    "brain/walk_forward.py::momentum_scores": MEASURED,
    "ml/sector_walkforward.py::_day_metrics": MEASURED,
    "ml/sx_verdict.py::block_bootstrap_means": RANGE,
    "services/brain_observatory/baselines.py::_random_day_picks": MEASURED,
    "services/brain_observatory/baselines.py::index_matched_return": MEASURED,
    "services/brain_observatory/baselines.py::momentum_picks": MEASURED,
    "services/brain_observatory/baselines.py::nifty_hold": MEASURED,
    "services/brain_observatory/baselines.py::portfolio_baselines": MEASURED,
    "services/brain_observatory/baselines.py::trade_level": MEASURED,
    "services/brain_observatory/comparisons.py::_random_same_count": MEASURED,
    "services/brain_observatory/pack.py::_practice_baselines": USES,
    "services/brain_observatory/pack.py::practice_baselines": USES,
    "services/brain_observatory/spot_check.py::_nifty_trend": NOT_ONE,
    "services/brain_observatory/spot_check.py::pick": NOT_ONE,
    "services/experiments/rules.py::bootstrap_mean_range": RANGE,
    "services/experiments/scorer.py::_Benchmarks": MEASURED,
    "shadow_lanes/horizon_report.py::nifty_bars": NOT_ONE,
    "shadow_lanes/horizon_report.py::nifty_summary": OTHER_COPY,
    "shadow_lanes/lane_service.py::group_baseline": OTHER_COPY,
    "shadow_lanes/outcome_ledger.py::_benchmark": OTHER_COPY,
    "simulation/momentum.py::MomentumResult": USES,
    "simulation/momentum.py::momentum_decisions": USES,
    "simulation/momentum.py::momentum_result": USES,
}


def _found_in_code(root: Path = PACKAGE) -> set[str]:
    found = set()
    for area in SEARCHED:
        for path in sorted((root / area).rglob("*.py")):
            rel = path.relative_to(root).as_posix()
            if rel.startswith("brain/modules/"):
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, ast.FunctionDef | ast.ClassDef):
                    continue
                calls = {
                    c.func.attr
                    for c in ast.walk(node)
                    if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
                }
                if NAMED.search(node.name.lower()) or (isinstance(node, ast.FunctionDef) and calls & DRAWS):
                    found.add(f"{rel}::{node.name}")
    return found


def test_no_new_copy_of_a_comparison_has_appeared():
    found = _found_in_code()
    new, gone = sorted(found - set(INVENTORY)), sorted(set(INVENTORY) - found)
    assert not new, (
        f"New function(s) that look like a comparison: {new}. Use an existing version if you can (V3-B-01); "
        "otherwise add it to INVENTORY with what it is."
    )
    assert not gone, f"No longer in the code, remove from INVENTORY: {gone}"


def test_a_new_copy_would_be_noticed(tmp_path):
    (tmp_path / "brain").mkdir()
    (tmp_path / "brain" / "new_test.py").write_text(
        "def lucky_five(rng, pool):\n    return rng.sample(pool, 5)\n\n\ndef nifty_line(bars):\n    return bars\n",
        encoding="utf-8",
    )
    assert _found_in_code(tmp_path) == {"brain/new_test.py::lucky_five", "brain/new_test.py::nifty_line"}


# ------------------------------------------------------------------ breaking a version on purpose


def _seed(fn, value: int = 99):
    """Change a function's own default seed, as an edit to the code would."""

    def change(mp: pytest.MonkeyPatch) -> None:
        if fn.__kwdefaults__ and "seed" in fn.__kwdefaults__:
            mp.setattr(fn, "__kwdefaults__", {**fn.__kwdefaults__, "seed": value})
            return
        names = [
            n for n, p in inspect.signature(fn).parameters.items() if p.default is not inspect.Parameter.empty
        ]
        mp.setattr(
            fn,
            "__defaults__",
            tuple(value if n == "seed" else v for n, v in zip(names, fn.__defaults__, strict=True)),
        )

    return change


def _value(owner, name: str, value):
    return lambda mp: mp.setattr(owner, name, value)


BREAKS = {
    "shared, trades": _value(defs, "TOP_N", 4),
    "observatory, trades": _value(defs, "TOP_N", 4),
    "observatory, accounts": _seed(baselines.portfolio_baselines),
    "phase_b, trades": _seed(phase_b.random5_trade),
    "phase_b, accounts": _seed(phase_b.portfolio_random5),
    "walk_forward, trades": _value(walk_forward, "MOMENTUM_BARS", 10),
    "five_day, trades": _value(five_day, "TARGET", 0.03),
    "five_day, accounts": _value(five_day, "TOP_K", 4),
    "ten_day, trades": _value(ten_day, "STOP", 0.03),
    "ten_day, accounts": _value(ten_day, "TARGET", 0.05),
    "portfolio_sim, accounts": _seed(portfolio_sim.random_baseline),
    "replay_report, trades": _seed(replay_report.random_baseline),
    "pit_replay, accounts": _seed(pit_replay.random_accounts),
    "selection_lab, ranking": _value(selection_lab, "MOMENTUM_BARS", 10),
    "r4_5d, trades": _value(r4_5d, "MOMENTUM_GAP", 0.50),
    "h05, trades": _value(h05_protocol, "SLIPPAGE_BPS", {"large": 10.0, "mid": 30.0, "small": 25.0}),
    "experiments, trades": lambda mp: mp.setitem(globals(), "EXPERIMENT", replace(EXPERIMENT, big_gap=0.50)),
    "ranking_diagnostics, trades": _seed(ranking_diagnostics.random_percentile),
    "sector_walkforward, ranking": _value(sector_walkforward, "RANDOM_SEED", 99),
}


@pytest.mark.parametrize("version", VERSIONS)
def test_breaking_a_version_on_purpose_is_noticed(version, monkeypatch):
    BREAKS[version](monkeypatch)
    try:
        assert _changes(version) != []
    finally:  # the two kept results were made with the broken rule
        _five_day_result.cache_clear()
        _ten_day_result.cache_clear()


def test_a_cost_change_is_noticed_wherever_the_shared_cost_model_is_used(monkeypatch):
    """The pinned tests (r4_5d, h05, experiments) and the cost-free rankings must NOT move with the app's costs."""
    monkeypatch.setattr(settings, "PAPER_SLIPPAGE_BPS", 15.0)
    moved = {v for v in VERSIONS if _changes(v)}
    _five_day_result.cache_clear()
    _ten_day_result.cache_clear()
    own_costs = {"r4_5d, trades", "h05, trades", "experiments, trades"}
    no_costs = {"selection_lab, ranking", "sector_walkforward, ranking"}
    assert moved == set(VERSIONS) - own_costs - no_costs
