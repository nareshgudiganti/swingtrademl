# ruff: noqa: E501 (long sentences)
"""V3-B-01 slice 2: one entry point for the five simple comparisons. Made-up prices only."""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import date, timedelta

import pandas as pd
import pytest

from swing_trade_ml.brain import replay_scoring, walk_forward
from swing_trade_ml.brain.replay_scoring import CostStress
from swing_trade_ml.core.config import settings
from swing_trade_ml.services.brain_observatory import baselines, comparisons, defs


def _weekdays(n: int) -> list[date]:
    out, d = [], date(2025, 1, 6)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


DAYS = _weekdays(90)


def _walk(name: str, drift: float, noise: float = 0.012) -> pd.DataFrame:
    rng, rows, prev = random.Random(f"comparisons {name}"), [], 100.0
    for d in DAYS:
        o = prev * (1 + rng.gauss(0, noise / 3))
        c = o * (1 + rng.gauss(drift, noise))
        rows.append({"day": d, "open": o, "high": max(o, c) * 1.004, "low": min(o, c) * 0.996, "close": c})
        prev = c
    return pd.DataFrame(rows)


STOCKS = [f"S{i:02d}" for i in range(12)]
BARS = {s: _walk(s, (i - 5) * 0.0008) for i, s in enumerate(STOCKS)}
NIFTY = _walk("NIFTY", 0.0005, 0.006)
DECISIONS = DAYS[25:65]  # 40 days; every 15-day trade can finish
POOL = {d: [*STOCKS, "NODATA"] for d in DECISIONS}
_rng = random.Random("comparisons picks")
PICKS = {d: _rng.sample(STOCKS, 5) for d in DECISIONS}
SECTOR = {s: f"sector{i % 4}" for i, s in enumerate(STOCKS)}
FEW = 40  # random draws where the number does not matter


@pytest.fixture(autouse=True)
def _pinned_costs(monkeypatch):
    for name, value in {
        "PAPER_SLIPPAGE_BPS": 5.0,
        "PAPER_BROKERAGE_PER_ORDER": 0.0,
        "PAPER_TAX_BPS_BUY": 11.9,
        "PAPER_TAX_BPS_SELL": 10.4,
        "PAPER_DP_CHARGE_PER_SELL": 15.93,
    }.items():
        monkeypatch.setattr(settings, name, value)


def _compare(picks=PICKS, pool=POOL, bars=BARS, index=NIFTY, **kw):
    return comparisons.compare(picks, pool, bars, index, **{"draws": FEW, **kw})


def test_the_owners_values_are_the_defaults():
    r = comparisons.compare({DECISIONS[0]: STOCKS[:5]}, POOL, BARS, NIFTY)
    assert r["seed"] == 20_261_015 and r["draws"] == 1_000
    assert r["lines"]["random_5"]["draws"] == 1_000
    assert defs.PORTFOLIO_RANDOM_RUNS == 200
    assert r["costs"]["normal"]["label"] == "normal costs"
    assert r["costs"]["harder"]["label"] == "2x charges, fills 0.30% worse"


def test_it_gives_the_same_answer_as_the_locked_definitions():
    old = baselines.trade_level(PICKS, POOL, BARS, NIFTY, draws=FEW)
    new = _compare()["lines"]
    for line, key in (
        ("model", "candidate"),
        ("every_stock", "every_stock"),
        ("strongest_risers", "momentum_5"),
    ):
        assert new[line]["avg_net"] == old[key]["avg_net"]
        assert (new[line]["finished"], new[line]["open"], new[line]["no_data"]) == (
            old[key]["finished"], old[key]["open"], old[key]["no_data"],
        )  # fmt: skip
    assert new["random_5"]["avg_net"] == old["random_5"]["avg_net_mean"]
    assert new["nifty"]["avg_net"] == pytest.approx(old["nifty_matched"]["avg_net"], abs=1e-12)
    assert new["nifty"]["finished"] == old["nifty_matched"]["finished"]
    assert new["cash"]["avg_net"] == 0.0


def test_all_five_comparisons_are_always_there_with_their_cases_and_both_costs():
    r = _compare()
    assert list(r["lines"]) == ["model", "every_stock", "random_5", "strongest_risers", "nifty", "cash"]
    for name, line in r["lines"].items():
        assert {"avg_net", "avg_net_harder"} <= set(line), name
        assert "finished" in line or "finished_per_draw" in line, name
        if name != "cash":
            assert line["avg_net_harder"] < line["avg_net"], name


def test_the_same_seed_gives_the_same_picks_and_another_seed_does_not():
    assert _compare() == _compare()
    assert _compare(seed=1)["lines"]["random_5"] != _compare(seed=2)["lines"]["random_5"]


def test_both_sides_pay_the_same_costs_on_the_same_days_and_stocks():
    """A model that picks every stock can have no edge over every stock, whatever the costs."""
    everyone = {d: list(STOCKS) for d in DECISIONS}
    r = _compare(picks=everyone, pool=everyone)
    model, every = r["lines"]["model"], r["lines"]["every_stock"]
    assert model == every
    assert r["edge"]["mean"] == 0.0 and r["edge"]["mean_harder"] == 0.0


def test_a_flat_market_costs_every_line_the_same():
    flat = pd.DataFrame(
        [{"day": d, "open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0} for d in DAYS]
    )
    r = _compare(bars=dict.fromkeys(STOCKS, flat), index=flat)
    for key in ("avg_net", "avg_net_harder"):
        values = [
            r["lines"][n][key] for n in ("model", "every_stock", "random_5", "strongest_risers", "nifty")
        ]
        assert values == pytest.approx([values[0]] * 5, abs=1e-12) and values[0] < 0


def test_another_cost_set_is_used_for_every_line_and_named():
    dear = CostStress(charges_x=1.5)
    r = _compare(costs=dear)
    assert r["costs"]["normal"]["label"] == "1.5x charges"
    normal = _compare()
    for name in ("model", "every_stock", "random_5", "strongest_risers", "nifty"):
        assert r["lines"][name]["avg_net"] < normal["lines"][name]["avg_net"]


def test_harder_costs_may_not_be_easier_than_the_chosen_ones():
    with pytest.raises(ValueError, match="harder"):
        _compare(costs=CostStress(charges_x=3.0))


def test_unfinished_and_missing_cases_are_counted_apart():
    late = DAYS[85]  # four bars left: most trades cannot finish
    r = _compare(picks={late: STOCKS[:5]}, pool={late: [*STOCKS, "NODATA"]})
    every = r["lines"]["every_stock"]
    assert every["no_data"] == 1 and every["open"] > 0
    assert every["finished"] + every["open"] + every["no_data"] == 13
    rand = r["lines"]["random_5"]
    assert rand["picked_per_draw"] == 5
    assert rand["finished_per_draw"] == pytest.approx(5 * every["finished"] / 13)


def test_too_few_cases_says_so_and_enough_does_not():
    few = _compare(picks={d: PICKS[d] for d in DECISIONS[:29]})
    assert few["enough_cases"] is False and few["edge"]["lower_bound"] is None
    assert comparisons.NOT_ENOUGH in comparisons.report_text(few)
    enough = _compare()
    assert enough["enough_cases"] is True and enough["edge"]["lower_bound"] is not None
    assert comparisons.NOT_ENOUGH not in comparisons.report_text(enough)


def test_ties_between_risers_go_to_the_first_name():
    same = _walk("TWIN", 0.002)
    bars = dict.fromkeys(("A", "B", "C", "D", "E", "F", "G"), same)
    d = DECISIONS[0]
    dropped = {**bars, "F": same.assign(low=same["low"] * 0.5), "G": same.assign(low=same["low"] * 0.5)}
    r = _compare(picks={d: ["A"]}, pool={d: sorted(bars)}, bars=dropped)
    # A to E are taken; F and G, with the same gain, would have hit the stop
    assert r["lines"]["strongest_risers"]["avg_net"] == pytest.approx(r["lines"]["model"]["avg_net"])


def test_no_price_after_the_decision_day_is_used_to_choose_a_stock():
    """Change every price after the decision day: results move, the risers chosen and the random draws do not."""
    d = DECISIONS[0]
    risers = baselines.momentum_picks(BARS, {d: STOCKS}, [d])[d]
    crash = {
        s: df.assign(
            **{c: df[c].where(df["day"] <= d, df[c] * 0.5) for c in ("open", "high", "low", "close")}
        )
        for s, df in BARS.items()
    }
    assert baselines.momentum_picks(crash, {d: STOCKS}, [d])[d] == risers
    a = _compare(picks={d: risers}, pool={d: STOCKS})
    b = _compare(picks={d: risers}, pool={d: STOCKS}, bars=crash)
    for r in (a, b):  # the risers line is the line of exactly those stocks, before and after
        assert r["lines"]["strongest_risers"] == r["lines"]["model"]
    assert a["lines"]["random_5"]["picked_per_draw"] == b["lines"]["random_5"]["picked_per_draw"]


def test_another_trade_rule_is_scored_by_that_rule():
    ten = comparisons.Rule(horizon=10, target=0.06, stop=0.035, half_out=None)
    got = _compare(rule=ten)["lines"]["every_stock"]
    want = [
        replay_scoring.strict_score(
            BARS[s].iloc[DAYS.index(d) + 1 :].head(10), horizon=10, target=0.06, stop=0.035, half_out=None
        ).net_return
        for d in DECISIONS
        for s in STOCKS
    ]
    assert got["finished"] == len(want) and got["avg_net"] == pytest.approx(sum(want) / len(want))


def test_the_settled_rule_scores_exactly_as_the_walk_forward_does():
    got = comparisons.score_pool(BARS, DECISIONS, comparisons.SETTLED, replay_scoring.NORMAL)
    assert got == walk_forward.outcomes_for(
        BARS, DECISIONS, replay_scoring.HORIZON_BARS, replay_scoring.TARGET, replay_scoring.STOP
    )


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({"picks": {DECISIONS[0]: ["OTHER"]}}, "not on that day's stock list"),
        ({"picks": {DAYS[5]: ["S01"]}}, "not on that day's stock list"),
        ({"picks": {DECISIONS[0]: ["S01", "S01"]}}, "twice"),
        ({"pool": {**POOL, DECISIONS[0]: ["S00", *STOCKS]}}, "twice"),
        ({"picks": {}}, "no picks"),
        ({"rule": comparisons.Rule(horizon=20, target=0.08, stop=0.04, half_out=None)}, "15"),
    ],
)
def test_an_unfair_comparison_is_refused(change, words):
    with pytest.raises(ValueError, match=words):
        _compare(**change)


def test_a_missing_index_is_reported_not_hidden():
    r = _compare(index=None)
    assert r["lines"]["nifty"]["avg_net"] is None and r["lines"]["nifty"]["finished"] == 0
    assert "| NIFTY 50, same days | 0 |" in comparisons.report_text(r)


def test_accounts_use_the_locked_account_replay():
    days = [d for d in DAYS if d >= DECISIONS[0]]
    acc = comparisons.Accounts(days=days, sectors=SECTOR, capital=1_000_000.0, runs=5)
    priced = dict.fromkeys(DECISIONS, STOCKS)
    r = _compare(pool=priced, accounts=acc)["accounts"]
    want = baselines.portfolio_baselines(priced, BARS, days, SECTOR, NIFTY, capital=1_000_000.0, runs=5)
    for key in ("random_5", "momentum_5", "nifty_hold", "cash"):
        assert r[key] == want[key]
    assert "candidate" in r
    assert comparisons.Accounts(days=days, sectors=SECTOR, capital=1.0).runs == 200


@pytest.mark.parametrize(
    "change",
    [
        {"rule": comparisons.Rule(horizon=10, target=0.06, stop=0.035, half_out=None)},
        {"costs": CostStress(charges_x=1.5)},
    ],
)
def test_accounts_are_refused_where_the_replay_would_use_other_rules_or_costs(change):
    acc = comparisons.Accounts(days=DAYS[25:], sectors=SECTOR, capital=1_000_000.0, runs=2)
    with pytest.raises(ValueError, match="account"):
        _compare(accounts=acc, **change)


def test_the_report_names_everything_needed_to_repeat_it():
    text = comparisons.report_text(_compare())
    for words in (
        "20261015", f"{FEW} random draws", defs.EVIDENCE_DEFS_VERSION, "Every stock", "Random five",
        "Five strongest risers", "NIFTY 50, same days", "Cash", "Harder costs", "2x charges, fills 0.30% worse",
        "slippage 5 bps per side", "40 days", "not proof",
    ):  # fmt: skip
        assert words in text, words


def test_inputs_are_not_changed():
    before = {s: df.copy() for s, df in BARS.items()}
    picks, pool = {d: list(v) for d, v in PICKS.items()}, {d: list(v) for d, v in POOL.items()}
    _compare(picks=picks, pool=pool)
    assert picks == PICKS and pool == POOL
    assert all(before[s].equals(BARS[s]) for s in BARS)


def test_a_rule_is_a_plain_value():
    assert replace(comparisons.SETTLED) == comparisons.SETTLED
