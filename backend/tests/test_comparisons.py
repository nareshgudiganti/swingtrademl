# ruff: noqa: E501 (long sentences)
"""V3-B-01 slices 2 and 2b: one entry point for the five simple comparisons. Made-up prices only.

The second half holds one test or more for each fault the research-integrity review of slice 2 found (M1 to M4 and
the minor ones). Each of them failed on the code of slice 2."""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import date, timedelta

import pandas as pd
import pytest

from swing_trade_ml.brain import replay_scoring, walk_forward
from swing_trade_ml.brain.cost_stress import HARSHEST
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
    assert list(r["lines"]) == [
        "model", "every_stock", "random_5", "random_same_count", "strongest_risers", "nifty", "cash",
    ]  # fmt: skip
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


def _stopped(names, last: date) -> dict[str, pd.DataFrame]:
    """The market, in which some stocks stop trading after `last`. The market itself goes on."""
    return {s: df[df["day"] <= last] if s in names else df for s, df in BARS.items()}


def test_unfinished_and_missing_cases_are_counted_apart():
    d = DECISIONS[0]
    bars = _stopped(("S05", "S06"), DAYS[DAYS.index(d) + 1])  # one bar after the decision, then nothing
    r = _compare(picks={d: STOCKS[:5]}, pool={d: [*STOCKS, "NODATA"]}, bars=bars)
    every = r["lines"]["every_stock"]
    assert (every["finished"], every["open"], every["no_data"]) == (10, 2, 1)
    rand = r["lines"]["random_5"]
    assert rand["picked_per_draw"] == 5
    assert rand["finished_per_draw"] == pytest.approx(5 * 10 / 13)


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


def _draws_by_name(pool, counts, bars, seed=defs.RANDOM_SEED) -> float:
    """The random average worked out again from stock NAMES only: the picks cannot depend on any price."""
    rng = random.Random(seed)
    results = comparisons.score_pool(bars, sorted(pool), comparisons.SETTLED, replay_scoring.NORMAL)
    averages = []
    for _ in range(FEW):
        drawn = [(s, d) for d in sorted(pool) for s in rng.sample(sorted(pool[d]), counts[d])]
        got = [results[k].net_return for k in drawn if k in results and results[k].net_return is not None]
        if got:
            averages.append(sum(got) / len(got))
    return sum(averages) / len(averages)


def test_no_price_after_the_decision_day_is_used_to_choose_a_stock():
    """Change every price after the decision day: results move, the risers chosen and the random draws do not."""
    d = DECISIONS[0]
    pool = {d: STOCKS}
    risers = baselines.momentum_picks(BARS, pool, [d])[d]
    crash = {
        s: df.assign(
            **{
                c: df[c].where(df["day"] <= d, df[c] * (0.5 + i / 50))
                for c in ("open", "high", "low", "close")
            }
        )
        for i, (s, df) in enumerate(BARS.items())
    }
    assert baselines.momentum_picks(crash, pool, [d])[d] == risers
    for bars in (BARS, crash):
        lines = _compare(picks={d: risers[:3]}, pool=pool, bars=bars)["lines"]
        assert lines["random_5"]["avg_net"] == pytest.approx(_draws_by_name(pool, {d: 5}, bars))
        assert lines["random_same_count"]["avg_net"] == pytest.approx(_draws_by_name(pool, {d: 3}, bars))
        full = _compare(picks={d: risers}, pool=pool, bars=bars)["lines"]
        assert (
            full["strongest_risers"] == full["model"]
        )  # the risers line is the line of exactly those stocks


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
        "slippage 5 bps per side", "picks on 40 of 40 days", "not proof",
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


# ------------------------------------------------------------------ the faults found by the review of slice 2

ACCOUNT_DAYS = [d for d in DAYS if d >= DECISIONS[0]]
PRICED = dict.fromkeys(DECISIONS, STOCKS)


def _accounts(days=ACCOUNT_DAYS, runs=5):
    return comparisons.Accounts(days=days, sectors=SECTOR, capital=1_000_000.0, runs=runs)


@pytest.mark.parametrize("every", [1, 5, 10])
def test_m1_the_account_opponents_do_not_depend_on_how_often_the_model_picks(every):
    want = baselines.portfolio_baselines(
        PRICED, BARS, ACCOUNT_DAYS, SECTOR, NIFTY, capital=1_000_000.0, runs=5
    )
    picks = {d: PICKS[d][:1] for d in DECISIONS[::every]}
    got = _compare(picks=picks, pool=PRICED, accounts=_accounts())["accounts"]
    for key in ("random_5", "momentum_5", "nifty_hold", "cash"):
        assert got[key] == want[key], key


def test_m1_a_stock_list_for_the_models_days_only_is_refused():
    """Such a list would bring the fault back through the caller."""
    picks = {d: PICKS[d] for d in DECISIONS[::5]}
    with pytest.raises(ValueError, match="every trading day"):
        _compare(picks=picks, pool=dict.fromkeys(picks, STOCKS), accounts=_accounts())


@pytest.mark.parametrize(
    "days",
    [
        ACCOUNT_DAYS[1:],  # starts after the first decision
        DAYS[20:],  # starts before it, so NIFTY would be held longer than the others can trade
        ACCOUNT_DAYS[:20],  # ends before the last decision
        [d for d in ACCOUNT_DAYS if d != DECISIONS[-1] and d != DAYS[70]],
        [d for d in ACCOUNT_DAYS if d != DAYS[70]],  # a trading day is missing after the last decision
        ACCOUNT_DAYS[::-1],
        [],
    ],
)
def test_account_days_that_do_not_fit_the_decisions_are_refused(days):
    with pytest.raises(ValueError, match="account"):
        _compare(pool=PRICED, accounts=_accounts(days))


def _path(start: int, moves: list[float]) -> pd.DataFrame:
    """Flat at 100 up to the bar after `start`, then one close a day at the given prices, then flat again."""
    rows, prev = [], 100.0
    for i, d in enumerate(DAYS):
        k = i - start - 1
        c = prev if k < 0 or k >= len(moves) else moves[k]
        rows.append({"day": d, "open": prev, "high": max(prev, c), "low": min(prev, c), "close": c})
        prev = c
    return pd.DataFrame(rows)


def _fast_winners_slow_losers():
    """Each day the model picks one stock that gains 9% at once and two that slowly lose 3%."""
    bars, picks, pool = {}, {}, {}
    for k in range(25, 65):
        slow = [100 - 0.2 * (i + 1) for i in range(15)]
        bars |= {f"F{k}": _path(k, [100, 109]), f"L{k}": _path(k, slow), f"M{k}": _path(k, slow)}
        picks[DAYS[k]] = [f"F{k}", f"L{k}", f"M{k}"]
        bars[f"Z{k}"] = _path(k, [100 + 0.1 * (i + 1) for i in range(15)])
        pool[DAYS[k]] = [*picks[DAYS[k]], f"Z{k}"]
    return bars, picks, pool


def test_m2_days_too_late_to_finish_are_left_out_whoever_finished():
    bars, picks, pool = _fast_winners_slow_losers()
    full = _compare(picks=picks, pool=pool, bars=bars, index=None)
    assert full["days"] == 40 and full["days_left_out"] == 0 and full["lines"]["model"]["avg_net"] < 0.0
    cut = {s: df[df["day"] <= DAYS[66]] for s, df in bars.items()}  # two bars after the last decision
    naive = baselines.trade_level(picks, pool, cut, draws=1)["candidate"]["avg_net"]
    assert naive > 0.0  # the fault: counting whatever finished turns the losing model into a winner
    short = _compare(picks=picks, pool=pool, bars=cut, index=None)
    assert short["days"] == 27 and short["days_left_out"] == 13
    assert short["lines"]["model"]["open"] == short["lines"]["every_stock"]["open"] == 0
    assert short["lines"]["model"]["avg_net"] == pytest.approx(full["lines"]["model"]["avg_net"])
    assert short["edge"]["mean"] == pytest.approx(full["edge"]["mean"])
    assert short["enough_cases"] is False
    assert "13 days with picks are left out" in comparisons.report_text(short)


def test_m2_the_last_day_with_a_whole_horizon_counts_and_the_next_does_not():
    last = DAYS[-16]  # fifteen trading days follow it
    r = _compare(picks=dict.fromkeys(DAYS[-17:-14], STOCKS[:5]), pool=dict.fromkeys(DAYS[-17:-14], STOCKS))
    assert r["period"][1] == last.isoformat() and (r["days"], r["days_left_out"]) == (2, 1)
    five = replace(comparisons.SETTLED, horizon=5)
    r = _compare(picks={DAYS[-6]: STOCKS[:5]}, pool={DAYS[-6]: STOCKS}, rule=five)
    assert r["days_left_out"] == 0


def test_m2_one_stock_with_longer_prices_does_not_make_late_days_count():
    cut = {s: df if s == "S00" else df[df["day"] <= DAYS[66]] for s, df in BARS.items()}
    assert _compare(bars=cut)["days_left_out"] == 13


def test_m2_only_days_that_are_too_late_is_refused_with_the_reason():
    late = DAYS[-5]
    with pytest.raises(ValueError, match="15 trading days"):
        _compare(picks={late: STOCKS[:5]}, pool={late: STOCKS})


def test_m2_trades_that_stop_short_are_said_to_flatter_or_hurt_the_average():
    bars = _stopped(("S05", "S06"), DAYS[50])
    assert "lean towards trades that ended quickly" in comparisons.report_text(_compare(bars=bars))
    assert "lean towards" not in comparisons.report_text(_compare())


def _uneven(good: int, bad: int):
    """All stocks alike, good and bad spells in turn. A model without skill picks `good` or `bad` many at random."""
    rng = random.Random("uneven")
    spell = {d: (i // 10) % 2 == 0 for i, d in enumerate(DAYS)}
    bars = {}
    for s in STOCKS:
        rows, prev = [], 100.0
        for d in DAYS:
            c = prev * (1 + (0.006 if spell[d] else -0.006) + rng.gauss(0, 0.003))
            rows.append({"day": d, "open": prev, "high": max(prev, c), "low": min(prev, c), "close": c})
            prev = c
        bars[s] = pd.DataFrame(rows)
    return bars, {d: rng.sample(STOCKS, good if spell[d] else bad) for d in DECISIONS}


@pytest.mark.parametrize(("good", "bad"), [(10, 1), (1, 10)])
def test_m3_the_same_number_line_takes_away_what_only_the_number_of_picks_explains(good, bad):
    bars, picks = _uneven(good, bad)
    r = _compare(picks=picks, pool=PRICED, bars=bars, draws=300)
    model, five, same = (r["lines"][k] for k in ("model", "random_5", "random_same_count"))
    assert abs(model["avg_net"] - five["avg_net"]) > 0.005  # not like for like: no skill, yet far apart
    assert abs(model["avg_net"] - same["avg_net"]) < 0.002
    assert five["model_beats_share"] is None and five["like_for_like"] is False
    assert 0.02 < same["model_beats_share"] < 0.98
    assert same["picked_per_draw"] == model["picked"]
    text = comparisons.report_text(r)
    assert "did not pick five stocks every day" in text and "Random, same number as the model" in text


def test_m3_one_pick_a_day_is_not_called_better_than_chance_more_often_than_it_should_be(monkeypatch):
    lucky = 0
    score = comparisons.score_pool  # the same trades in every trial, so they are scored once
    kept = {c: score(BARS, DECISIONS, comparisons.SETTLED, c) for c in (replay_scoring.NORMAL, HARSHEST)}
    monkeypatch.setattr(comparisons, "score_pool", lambda _bars, _days, _rule, costs: kept[costs])
    for trial in range(100):
        rng = random.Random(f"one a day {trial}")
        lines = _compare(
            picks={d: [rng.choice(STOCKS)] for d in DECISIONS}, pool=PRICED, index=None, draws=100
        )["lines"]
        lucky += lines["random_same_count"]["model_beats_share"] >= 0.95
    assert lucky <= 12  # 5 expected


def test_m3_with_five_a_day_both_random_lines_are_the_same_and_random_five_stays_locked():
    lines = _compare()["lines"]
    locked = baselines.trade_level(PICKS, POOL, BARS, NIFTY, draws=FEW)["random_5"]
    assert lines["random_5"]["model_beats_share"] == locked["beaten_share"] is not None
    assert lines["random_same_count"] == lines["random_5"]
    assert (lines["random_5"]["p5"], lines["random_5"]["p95"]) == (locked["p5"], locked["p95"])
    assert lines["random_5"]["like_for_like"] is True
    assert "did not pick five" not in comparisons.report_text(_compare())


def test_no_share_is_given_when_every_draw_is_the_whole_list():
    five = dict.fromkeys(DECISIONS, STOCKS[:5])
    lines = _compare(picks=five, pool=five)["lines"]
    assert lines["random_5"]["model_beats_share"] is None
    assert lines["random_same_count"]["model_beats_share"] is None


def test_m4_nifty_counts_only_with_a_price_on_the_first_and_the_last_day():
    full = _compare()["lines"]["nifty"]
    assert full["left_out"] == 0 and full["finished"] == 200
    stale = _compare(index=NIFTY[NIFTY["day"] <= DAYS[30]])
    got = stale["lines"]["nifty"]
    results = comparisons.score_pool(BARS, DECISIONS, comparisons.SETTLED, replay_scoring.NORMAL)
    covered = sum(results[(s, d)].exit_day <= DAYS[30] for d in DECISIONS for s in PICKS[d])
    assert got["finished"] == covered and got["left_out"] == 200 - covered > 0
    assert f"NIFTY {200 - covered} without an index price" in comparisons.report_text(stale)


def test_m4_a_hole_on_the_first_day_is_left_out_and_one_in_the_middle_is_harmless():
    d = DECISIONS[0]
    flat = pd.DataFrame(
        [{"day": x, "open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0} for x in DAYS]
    )
    ask = {"picks": {d: ["A"]}, "pool": {d: ["A"]}, "bars": {"A": flat}}  # held all fifteen days
    first, middle, last = (DAYS[DAYS.index(d) + i] for i in (1, 7, 15))
    whole = _compare(**ask)["lines"]["nifty"]
    assert _compare(**ask, index=NIFTY[NIFTY["day"] != middle])["lines"]["nifty"] == whole
    for hole in (first, last):
        got = _compare(**ask, index=NIFTY[NIFTY["day"] != hole])["lines"]["nifty"]
        assert got["avg_net"] is None and (got["finished"], got["left_out"]) == (0, 1)


def test_m4_nifty_is_bought_on_the_day_the_stock_was():
    """A stock without a price on the next day is bought a day later; so is NIFTY."""
    d = DECISIONS[0]
    k = DAYS.index(d)
    bars = {**BARS, "S00": BARS["S00"][BARS["S00"]["day"] != DAYS[k + 1]]}
    jump = NIFTY.assign(open=NIFTY["open"].where(NIFTY["day"] != DAYS[k + 1], 1.0))  # a price not to be used
    ask = {"picks": {d: ["S00"]}, "pool": {d: STOCKS}, "bars": bars}
    assert _compare(**ask, index=jump)["lines"]["nifty"] == _compare(**ask)["lines"]["nifty"]


def test_the_count_of_finished_trades_at_harder_costs_is_given_when_it_differs():
    """Dearer fills move the target: at normal costs the trade ends just before the stock stops trading, at harder
    costs it does not end at all."""
    d = DECISIONS[0]
    k = DAYS.index(d)
    near = _path(k, [100, 108.2])
    bars = {**BARS, "S00": near[near["day"] <= DAYS[k + 2]]}
    r = _compare(picks={d: ["S00", "S01"]}, pool={d: STOCKS}, bars=bars)
    model = r["lines"]["model"]
    assert (model["finished"], model["finished_harder"]) == (2, 1)
    assert "At harder costs a different number of trades finished" in comparisons.report_text(r)
    even = _compare()
    assert all(v["finished"] == v["finished_harder"] for k, v in even["lines"].items() if "finished" in v)
    assert "different number" not in comparisons.report_text(even)


def test_the_report_gives_the_lower_bound_at_harder_costs():
    r = _compare()
    edge = r["edge"]
    want = f"at harder costs {edge['mean_harder']:+.2%} (lower bound {edge['lower_bound_harder']:+.2%})."
    assert want in comparisons.report_text(r)


def test_the_report_counts_what_every_line_left_out():
    bars = _stopped(STOCKS[6:], DAYS[40])
    r = _compare(bars=bars)
    text, lines = comparisons.report_text(r), r["lines"]
    for name, key in (("model", "model"), ("every stock", "every_stock"), ("risers", "strongest_risers")):
        assert lines[key]["open"] > 0
        assert f"{name} {lines[key]['open']} unfinished and {lines[key]['no_data']} without prices" in text


def test_the_trade_size_brokerage_and_days_available_are_named():
    picks = {d: PICKS[d] for d in DECISIONS[::4]}
    r = _compare(picks=picks)
    assert r["days_available"] == 40 and r["costs"]["normal"]["trade_size_inr"] == 40_000.0
    text = comparisons.report_text(r)
    assert "picks on 10 of 40 days" in text and "Rs 40,000 per trade" in text and "brokerage Rs 0" in text


# ------------------------------------------------------------------ minor points of the second review


def test_n1_a_day_on_which_the_market_was_closed_is_refused_as_an_account_day():
    saturday = DECISIONS[4] + timedelta(days=1)
    assert saturday.weekday() == 5
    days = sorted([*ACCOUNT_DAYS, saturday])
    with pytest.raises(ValueError, match="market was closed"):
        _compare(pool={**PRICED, saturday: []}, accounts=_accounts(days))


def test_n2_stocks_that_left_the_list_long_ago_do_not_make_later_days_disappear():
    """Seven of twelve stocks stop trading and leave the list. The other five go on, so the later days count."""
    gone, stay = STOCKS[:7], STOCKS[7:]
    last = DECISIONS[9]
    pool = {d: STOCKS if d <= last else stay for d in DECISIONS}
    r = _compare(picks=dict.fromkeys(DECISIONS, stay[:3]), pool=pool, bars=_stopped(gone, last))
    assert (r["days"], r["days_left_out"], r["days_available"]) == (40, 0, 40)


def test_n3_the_random_accounts_draw_from_the_whole_list_as_the_locked_ones_do():
    days = ACCOUNT_DAYS
    want = baselines.portfolio_baselines(POOL, BARS, days, SECTOR, NIFTY, capital=1_000_000.0, runs=5)
    got = _compare(accounts=_accounts())["accounts"]  # POOL holds one stock without any price
    assert got["random_5"] == want["random_5"]


def test_n4_the_uneven_picks_warning_names_every_line_it_is_about():
    text = comparisons.report_text(_compare(picks={d: PICKS[d][:2] for d in DECISIONS}))
    assert "cannot be set against random five, every stock or the risers" in text


def test_n5_an_empty_index_table_reads_as_no_prices():
    assert _compare(index=pd.DataFrame()) == _compare(index=None)


def test_n6_the_report_shows_the_accounts_when_they_were_asked_for():
    r = _compare(pool=PRICED, accounts=_accounts())
    a = r["accounts"]
    text = comparisons.report_text(r)
    assert f"model {a['candidate']['final_net_return']:+.2%}" in text
    assert f"random five {a['random_5']['final_net_return']['median']:+.2%} (middle of 5 accounts)" in text
    assert "Whole accounts" not in comparisons.report_text(_compare())
    no_index = _compare(pool=PRICED, index=None, accounts=_accounts())
    assert "NIFTY bought and held n/a" in comparisons.report_text(no_index)


# ------------------------------------------------------------------ minor points of the review of slice 3 (A1 to A3)


def test_a1_a_very_small_last_list_does_not_make_late_days_count():
    """Prices end two days after the last list, except those of the one stock that is on it."""
    cut = {s: df if s == "S00" else df[df["day"] <= DAYS[66]] for s, df in BARS.items()}
    pool = {**PRICED, DECISIONS[-1]: ["S00"]}
    picks = {**PICKS, DECISIONS[-1]: ["S00"]}
    r = _compare(picks=picks, pool=pool, bars=cut)
    assert (r["days"], r["days_left_out"]) == (27, 13)
    whole = _compare(picks=picks, pool=pool)  # with everyone's prices the same small list changes nothing
    assert (whole["days"], whole["days_left_out"]) == (40, 0)


def test_a1_earlier_days_are_still_judged_by_the_stocks_listed_then():
    """Every stock on the newest lists is new. The days before they existed were trading days all the same."""
    old, new, start = STOCKS[:5], STOCKS[5:], DECISIONS[10]
    pool = {d: old if d < start else new for d in DECISIONS}
    bars = {s: BARS[s] if s in old else BARS[s][BARS[s]["day"] >= start] for s in STOCKS}
    assert comparisons._market_days(pool, bars) == DAYS


def _hole(names, day: date) -> dict[str, pd.DataFrame]:
    return {s: df[df["day"] != day] if s in names else df for s, df in BARS.items()}


# when no stock has a price, NIFTY shows the market was open
@pytest.mark.parametrize("names", [STOCKS[:8], STOCKS])
def test_a2_a_hole_in_the_prices_is_not_called_a_closed_market(names):
    with pytest.raises(ValueError, match="have no price") as refused:
        _compare(pool=PRICED, bars=_hole(names, DAYS[70]), accounts=_accounts())
    assert "closed" not in str(refused.value) and str(DAYS[70]) in str(refused.value)


def test_a3_only_no_picks_and_too_early_are_reasons_not_to_compare():
    late = DAYS[-5]
    for picks, pool in (({}, POOL), ({late: STOCKS[:5]}, {late: STOCKS})):
        with pytest.raises(comparisons.NotComparableError):
            _compare(picks=picks, pool=pool)
    with pytest.raises(ValueError, match="stock list") as fault:
        _compare(picks={DECISIONS[0]: ["ELSEWHERE"]})
    assert not isinstance(fault.value, comparisons.NotComparableError)
