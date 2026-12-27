# ruff: noqa: E501  (long plain-English test text)
"""PERF-03 step 1 (TM-069): the evidence pack's account replays read prices from look-ups instead of tables, and its random
draws average results already in hand. The replay itself (`brain/portfolio_sim.py`) is locked by the 5-day protocol and is
not changed. Every figure must stay exactly the same, so the checks compare whole results, not rounded ones."""

from __future__ import annotations

import random
from datetime import date, timedelta

import pandas as pd
import pytest

from swing_trade_ml.brain.portfolio_sim import Pick, simulate
from swing_trade_ml.services.brain_observatory import baselines, defs

START = date(2026, 6, 1)
CAPITAL = 1_000_000.0
COLUMNS = ["day", "open", "high", "low", "close"]


def _market(seed: int, *, stocks: int = 14, n: int = 45, wild: float = 0.02, drift: float = 0.0):
    """Random daily bars; some stocks miss days, one has no bars at all and one starts late."""
    rng = random.Random(seed)
    days = [START + timedelta(days=i) for i in range(n)]
    bars = {}
    for k in range(stocks):
        close, rows = rng.uniform(50, 3000), []
        for d in days:
            o = close * (1 + rng.gauss(drift, wild / 2))
            close = max(o * (1 + rng.gauss(drift, wild)), 1.0)
            if k % 4 == 1 and rng.random() < 0.2:
                continue  # no trading in this stock today
            rows.append((d, o, max(o, close) * 1.004, min(o, close) * 0.996, close))
        bars[f"S{k:02d}"] = pd.DataFrame(rows[20:] if k == 2 else rows, columns=COLUMNS)
    bars["EMPTY"] = pd.DataFrame(columns=COLUMNS)
    pool = {d: sorted(s for s in bars if rng.random() < 0.8) for d in days[25:-3]}
    return bars, days, pool


def _picks(seed: int, pool: dict[date, list[str]]) -> list[Pick]:
    rng = random.Random(seed)
    return [Pick(d, s, rng.random(), None) for d, syms in pool.items() for s in rng.sample(syms, min(5, len(syms)))]


MARKETS = [(1, 0.02, 0.0), (2, 0.004, 0.0), (3, 0.05, 0.0), (4, 0.03, -0.02), (5, 0.03, 0.012), (6, 0.08, -0.01)]


def test_every_account_replays_exactly_as_with_the_price_tables():
    ends, halted, half, gaps = set(), 0, 0, 0
    for seed, wild, drift in MARKETS:
        bars, days, pool = _market(seed, wild=wild, drift=drift)
        for run in range(12):
            picks = _picks(run, pool)
            got = baselines._run(picks, bars, days, CAPITAL)
            want = simulate(picks, bars, days, capital=CAPITAL, max_drawdown_pct=defs.MAX_DRAWDOWN_HALT)
            assert got == want  # the whole result: every closed trade, every day of the curve, every refusal
            ends |= {t.status for t in want.closed}
            halted += want.halted_days > 0
            half += any(t.half_out for t in want.closed)
            gaps += want.skipped.get("no_price", 0)
    # Only a proof if the accounts really met every situation.
    assert ends == {"stop", "target", "timeout"} and halted and half and gaps


def test_a_stock_with_two_bars_on_one_day_still_fails_openly():
    """Broken prices used to stop the replay with an error, which the page shows as "could not be computed". A look-up
    would quietly take one of the two bars."""
    bars, days, _pool = _market(1)
    df = bars["S00"]
    bars["S00"] = pd.concat([df, df.iloc[30:31]], ignore_index=True).sort_values("day", ignore_index=True)
    day = bars["S00"]["day"].iloc[29]
    with pytest.raises(TypeError):
        simulate([Pick(day, "S00", 1.0, None)], bars, days, capital=CAPITAL)
    with pytest.raises(TypeError):
        baselines._run([Pick(day, "S00", 1.0, None)], bars, days, CAPITAL)


def test_the_shared_accounts_build_no_price_table_per_account(monkeypatch):
    bars, days, pool = _market(1)
    built, real = [], pd.DataFrame.set_index
    monkeypatch.setattr(pd.DataFrame, "set_index", lambda self, *a, **k: built.append(1) or real(self, *a, **k))
    out = baselines.portfolio_baselines(pool, bars, days, {}, None, capital=CAPITAL, runs=20)
    assert out["random_5"]["runs"] == 20 and out["momentum_5"]["trades"] > 0
    assert not built


def test_the_shared_accounts_equal_the_old_calculation():
    for seed, wild, drift in MARKETS[:3]:
        bars, days, pool = _market(seed, wild=wild, drift=drift)
        rng, reports = random.Random(defs.RANDOM_SEED), []
        decision_days = sorted(d for d, syms in pool.items() if syms)
        for _ in range(15):
            picks = [
                Pick(d, s, rng.random(), None)
                for d, syms in {d: rng.sample(sorted(pool[d]), min(defs.TOP_N, len(pool[d]))) for d in decision_days}.items()
                for s in syms
            ]
            reports.append(baselines.risk_report(simulate(picks, bars, days, capital=CAPITAL, max_drawdown_pct=defs.MAX_DRAWDOWN_HALT)))
        got = baselines.portfolio_baselines(pool, bars, days, {}, None, capital=CAPITAL, runs=15)["random_5"]
        for key in ("max_drawdown", "halted_days", "final_net_return"):
            assert got[key] == baselines._spread([r[key] for r in reports])


def _old_random_averages(pool, days, outcomes, draws):
    """The random-5 loop as it stood before PERF-03."""
    rng, avgs = random.Random(defs.RANDOM_SEED), []
    every = {d: sorted(pool.get(d, [])) for d in days}
    for _ in range(draws):
        picks = {d: rng.sample(sorted(every[d]), min(defs.TOP_N, len(every[d]))) for d in days}
        avg = baselines.summarise([outcomes.get((s, d)) for d in days for s in picks[d]])["avg_net"]
        if avg is not None:
            avgs.append(avg)
    return sorted(avgs)


def test_the_random_draws_are_the_same_draws_with_the_same_averages():
    for seed, wild, drift in MARKETS:
        bars, days, pool = _market(seed, wild=wild, drift=drift)
        pool = {**pool, days[24]: []}  # a day with no stocks to draw from
        candidate = {d: syms[:2] for d, syms in pool.items() if syms} | {days[24]: ["S00"]}
        avgs = _old_random_averages(pool, sorted(candidate), baselines.pool_outcomes(set(pool) | set(candidate), bars), 300)
        row = baselines.trade_level(candidate, pool, bars, draws=300)["random_5"]
        assert avgs and row["draws"] == len(avgs)
        assert row["avg_net_mean"] == sum(avgs) / len(avgs)
        assert (row["p5"], row["p95"]) == (avgs[int(0.05 * (len(avgs) - 1))], avgs[int(0.95 * (len(avgs) - 1))])


def test_no_random_average_is_made_up_when_nothing_has_finished():
    bars, days, pool = _market(2, wild=0.0001)
    late = {days[-4]: pool[days[-4]]}  # too few bars left for any idea to finish
    row = baselines.trade_level({days[-4]: pool[days[-4]][:1]}, late, bars, draws=50)["random_5"]
    assert row == {"draws": 0, "avg_net_mean": None, "p5": None, "p95": None, "beaten_share": None}


def test_the_random_draws_do_not_summarise_every_draw(monkeypatch):
    bars, _days, pool = _market(1)
    calls, real = [], baselines.summarise
    monkeypatch.setattr(baselines, "summarise", lambda outs: calls.append(1) or real(outs))
    baselines.trade_level({d: syms[:2] for d, syms in pool.items()}, pool, bars, draws=300)
    assert len(calls) < 10
