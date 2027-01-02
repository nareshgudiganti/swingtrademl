# ruff: noqa: E501 (long lines in test code)
"""V3-B-04 slice 3: a test that uses information from the future is caught.

Each cheating example here is the honest example with one change. All prices, stocks and days are made up.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from swing_trade_ml.ml import future_check as fc

DAYS = [d.date() for d in pd.bdate_range("2022-01-03", periods=60)]
STOCKS = ["AAA", "BBB", "CCC", "DDD"]
FORM = SimpleNamespace(test_id="made-up", first_day=DAYS[30], last_day=DAYS[49], horizon_days=5)
UNTIL = DAYS[55]
_rng = np.random.default_rng(7)
RAW = pd.DataFrame(
    [
        {"day": d, "stock": s, "close": float(c)}
        for s in STOCKS
        for d, c in zip(DAYS, 100 * np.cumprod(1 + _rng.normal(0, 0.03, len(DAYS))), strict=True)
    ]
)
WINNER = RAW[RAW["day"] == DAYS[-1]].sort_values("close")["stock"].iloc[-1]


def raw(until: date) -> pd.DataFrame:
    return RAW[RAW["day"] <= until].reset_index(drop=True)


def load(_form, until):
    prices = raw(until)
    prices["change"] = prices.groupby("stock")["close"].pct_change(5)
    return {"prices": fc.Table(prices, known_on="day")}


def pick(tables, day, _form):
    rows = tables["prices"]
    rows = rows[rows["day"] == rows["day"].max()]
    return list(rows.sort_values("change", ascending=False)["stock"].head(2))


def labels(until, horizon=5, known_after=5):
    """One row per stock and day: did it rise over the next `horizon` days, and the day on which that is known."""
    rows = []
    for stock, mine in RAW.groupby("stock"):
        close = list(mine["close"])
        for i in range(len(DAYS) - max(horizon, known_after)):
            if DAYS[i + known_after] <= until:
                rows.append(
                    {
                        "stock": stock,
                        "day": DAYS[i],
                        "known": DAYS[i + known_after],
                        "rose": close[i + horizon] > close[i],
                    }
                )
    return pd.DataFrame(rows, columns=["stock", "day", "known", "rose"])


def picks_of(load=load, pick=pick):
    return fc.make_picks(FORM, load, pick, UNTIL)


# ------------------------------------------------------------------------------------------------ honest tests pass


def test_an_honest_test_gets_one_answer_for_every_day():
    picks, tables = picks_of()
    assert list(picks) == DAYS[30:50]
    by_hand = raw(DAYS[40]).pivot(index="day", columns="stock", values="close").pct_change(5).iloc[-1]
    assert list(picks[DAYS[40]]) == list(by_hand.sort_values(ascending=False).index[:2])
    assert tables["prices"]["day"].max() == UNTIL, "the scoring needs the days after the decisions"


def test_the_picks_see_nothing_after_their_day():
    seen = []

    def look(tables, day, _form):
        if len(tables["prices"]):
            seen.append((day, tables["prices"]["day"].max()))
        return []

    picks_of(pick=look)
    assert seen
    assert all(day == last for day, last in seen)


def test_honest_training_rows_pass_and_scores_are_allowed():
    def with_labels(form, until):
        return load(form, until) | {"labels": fc.Table(labels(until), known_on="known", decided_on="day")}

    def learned(tables, _day, _form):
        return tables["labels"].groupby("stock")["rose"].mean().to_dict()

    picks, _ = picks_of(with_labels, learned)
    assert set(picks[DAYS[30]]) == set(STOCKS)


def test_rows_in_another_order_or_with_another_number_type_are_the_same_data():
    def other(form, until):
        prices = load(form, until)["prices"].rows
        prices["volume"] = 5 if until != UNTIL else 5.0
        prices["note"] = None if until != UNTIL else np.nan
        return {"prices": fc.Table(prices.sample(frac=1, random_state=until.day), known_on="day")}

    picks_of(other)


def test_a_gap_that_appears_later_does_not_waste_the_run():
    """A true/false column turns into another type once a later row has no value. What was known is still the same."""

    def gaps(form, until):
        prices = load(form, until)["prices"].rows
        traded = [bool(i % 3) for i in range(len(prices))]
        prices["traded"] = traded
        prices["sector"] = pd.Categorical(prices["stock"])
        if until == UNTIL:
            prices["traded"] = prices["traded"].astype(object)
            prices.loc[prices["day"] == UNTIL, "traded"] = None
            prices["sector"] = prices["sector"].astype(object)
        prices["traded"] = [
            None if v is None else bool(d.day % 2)
            for v, d in zip(prices["traded"], prices["day"], strict=True)
        ]
        return {"prices": fc.Table(prices, known_on="day")}

    assert gaps(FORM, UNTIL)["prices"].rows["traded"].dtype == object
    assert gaps(FORM, DAYS[40])["prices"].rows["traded"].dtype == bool
    picks_of(gaps)


def test_numpy_names_and_the_last_digit_of_a_score_do_not_waste_the_run():
    calls = []

    def scores(tables, _day, _form):
        calls.append(1)
        noise = 1e-15 * len(calls)
        names = np.unique(tables["prices"]["stock"].to_numpy(dtype=str))
        return dict.fromkeys(names, 0.1 + noise)

    picks_of(pick=scores)
    picks, _ = picks_of(pick=lambda t, _d, _f: list(np.unique(t["prices"]["stock"].to_numpy(dtype=str))))
    assert all(type(name) is str for name in picks[DAYS[30]])


# ------------------------------------------------------------------------------------------------ cheating inputs


def test_a_number_worked_out_with_later_prices_is_caught():
    def cheat(_form, until):
        prices = raw(until)
        prices["change"] = prices.groupby("stock")["close"].shift(-5) / prices["close"] - 1
        return {"prices": fc.Table(prices, known_on="day")}

    with pytest.raises(fc.FutureDataError, match="prices"):
        picks_of(cheat)


def test_an_average_over_the_whole_period_is_caught():
    """The quiet kind: each row is compared with an average that already holds later days."""

    def cheat(_form, until):
        prices = raw(until)
        prices["change"] = prices["close"] / prices.groupby("stock")["close"].transform("mean")
        return {"prices": fc.Table(prices, known_on="day")}

    with pytest.raises(fc.FutureDataError, match="prices"):
        picks_of(cheat)


def test_a_load_that_ignores_its_last_day_is_caught():
    with pytest.raises(fc.FutureDataError, match="holds rows from after"):
        picks_of(lambda form, _until: load(form, UNTIL))


def test_one_row_that_changes_late_in_the_period_is_caught():
    """One checked day would not be enough: the leak is in a single row near the end."""

    def cheat(form, until):
        prices = load(form, until)["prices"].rows
        if until > DAYS[46]:
            prices.loc[prices["day"] == DAYS[44], "close"] += 1
        return {"prices": fc.Table(prices, known_on="day")}

    with pytest.raises(fc.FutureDataError, match="prices"):
        picks_of(cheat)


@pytest.mark.parametrize("when", ["only with later days", "only without them"])
@pytest.mark.parametrize("what", ["a column", "a table"])
def test_a_column_or_table_that_comes_and_goes_is_caught(what, when):
    def cheat(form, until):
        prices, now = raw(until), (until == UNTIL) == (when == "only with later days")
        if what == "a column":
            prices["hint" if now else "hint (new)"] = 1.0
        tables = {"prices": fc.Table(prices, known_on="day")}
        return (
            tables | {"news": fc.Table(raw(until), known_on="day")} if what == "a table" and now else tables
        )

    with pytest.raises(fc.FutureDataError, match="left out"):
        fc.make_picks(FORM, cheat, lambda *_: [], UNTIL)


def test_a_row_dated_too_early_is_caught():
    """News of the next day, filed under today."""

    def cheat(form, until):
        later = raw(until)
        later["close"] = later.groupby("stock")["close"].shift(-1)
        return load(form, until) | {"news": fc.Table(later, known_on="day")}

    with pytest.raises(fc.FutureDataError, match="news"):
        picks_of(cheat)


def _best_first(until):
    rose = raw(until).groupby("stock")["close"].apply(lambda c: c.iloc[-1] / c.iloc[-4])
    return list(rose.sort_values(ascending=False).index)


@pytest.mark.parametrize("hidden_in", ["the order of rows", "the categories", "the order of columns"])
def test_a_hint_that_is_not_in_the_rows_themselves_is_caught(hidden_in):
    """Every row is honest. What gives the future away is how the table is arranged."""

    def cheat(_form, until):
        rows, best = raw(until), _best_first(until)
        if hidden_in == "the order of columns":
            rows = rows.pivot(index="day", columns="stock", values="close")[best].reset_index()
        else:
            rows["stock"] = pd.Categorical(rows["stock"], categories=best)
            if hidden_in == "the order of rows":
                rows = rows.sort_values("stock").astype({"stock": str})
        return {"prices": fc.Table(rows, known_on="day")}

    def first_two(tables, _day, _form):
        rows = tables["prices"]
        if "stock" not in rows:
            return list(rows.columns[1:3]) if len(rows) else []
        if hidden_in == "the categories":
            return list(rows["stock"].cat.categories[:2]) if len(rows) else []
        return list(rows["stock"].unique()[:2])

    with pytest.raises(fc.FutureDataError, match="second time"):
        picks_of(cheat, first_two)


@pytest.mark.parametrize("kept", ["whole", "filtered"])
def test_a_load_that_keeps_its_first_answer_is_caught(kept):
    """Ordinary code: work a column out once, keep it, and cut it to the day that is asked for."""
    store = {}

    def cheat(_form, until):
        if "rows" not in store:
            rows = raw(until)
            rows["change"] = rows.groupby("stock")["close"].shift(-5) / rows["close"]
            store["rows"] = rows
        rows = store["rows"]
        return {
            "prices": fc.Table(rows[rows["day"] <= until] if kept == "filtered" else rows, known_on="day")
        }

    with pytest.raises(fc.FutureDataError):
        picks_of(cheat)


def test_later_data_is_loaded_only_after_every_checked_day():
    asked = []

    def watched(form, until):
        asked.append(until)
        return load(form, until)

    picks_of(watched)
    assert asked == sorted(set(asked))
    assert (len(asked), asked[0], asked[-1]) == (fc.CHECKED_DAYS + 1, FORM.first_day, UNTIL)


def test_equal_scores_do_not_carry_the_order_of_the_rows():
    """A scoring that takes the first of equal scores would otherwise follow how the whole data is arranged."""

    def arranged(_form, until):
        rows = raw(until)
        rows["stock"] = pd.Categorical(rows["stock"], categories=_best_first(until))
        return {"prices": fc.Table(rows.sort_values("stock").astype({"stock": str}), known_on="day")}

    def all_equal(tables, _day, _form):
        return dict.fromkeys(tables["prices"]["stock"].unique(), 1.0)

    picks, _ = picks_of(arranged, all_equal)
    assert all(list(scores) == STOCKS for scores in picks.values())


def test_an_old_listing_date_is_not_history_that_was_read():
    def listed(form, until):
        stocks = pd.DataFrame({"stock": STOCKS, "listed": date(1996, 1, 1)})
        return load(form, until) | {"stocks": fc.Table(stocks, known_on="listed")}

    told = []
    fc.make_picks(FORM, listed, pick, UNTIL, may_read=told.append)
    assert told == [DAYS[0]]


def test_an_earlier_first_day_that_turns_up_late_is_reported_too():
    def longer_later(form, until):
        prices = load(form, until)["prices"].rows
        return {"prices": fc.Table(prices[prices["day"] >= DAYS[0 if until == UNTIL else 9]], known_on="day")}

    told = []
    with pytest.raises(fc.FutureDataError):
        fc.make_picks(FORM, longer_later, lambda *_: [], UNTIL, may_read=told.append)
    assert told == [DAYS[9], DAYS[0]]


def test_a_pick_that_remembers_later_days_is_caught():
    highest = {}

    def cheat(tables, _day, _form):
        for stock, rows in tables["prices"].groupby("stock"):
            highest[stock] = max(rows["day"].max().toordinal(), highest.get(stock, 0))
        return dict(highest)

    with pytest.raises(fc.FutureDataError, match="second time"):
        picks_of(pick=cheat)


def test_a_pick_that_opens_its_own_data_is_caught():
    with pytest.raises(fc.FutureDataError, match="without any data"):
        picks_of(pick=lambda _tables, _day, _form: [WINNER])


# ------------------------------------------------------------------------------------------------ cheating labels


@pytest.mark.parametrize("known_after", [0, 4])
def test_training_on_an_outcome_before_it_is_finished_is_caught(known_after):
    def cheat(form, until):
        rows = labels(until, known_after=known_after)
        return load(form, until) | {"labels": fc.Table(rows, known_on="known", decided_on="day")}

    with pytest.raises(fc.FutureDataError, match="not finished"):
        picks_of(cheat)


def test_a_label_from_before_the_first_price_cannot_be_checked_and_is_refused():
    def early(form, until):
        rows = pd.DataFrame({"day": [date(2021, 1, 4)], "known": [DAYS[20]], "rose": [True]})
        return load(form, until) | {"labels": fc.Table(rows, known_on="known", decided_on="day")}

    with pytest.raises(fc.FutureDataError, match="first price"):
        picks_of(early)


# ------------------------------------------------------------------------------------------------ cheating stock lists


def test_a_stock_list_of_today_is_caught():
    def dated_today(form, until):
        winners = pd.DataFrame({"stock": [WINNER], "listed": [DAYS[-1]]})
        return load(form, until) | {"stocks": fc.Table(winners, known_on="listed")}

    with pytest.raises(fc.FutureDataError, match="holds rows from after"):
        picks_of(dated_today)

    def survivors(form, until):
        """Only the best stocks at the end of what was loaded, listed from the first day."""
        rose = raw(until).groupby("stock")["close"].apply(lambda c: c.iloc[-1] / c.iloc[-4])
        rows = pd.DataFrame({"stock": rose.nlargest(2).index, "listed": DAYS[0]})
        return load(form, until) | {"stocks": fc.Table(rows, known_on="listed")}

    with pytest.raises(fc.FutureDataError, match="stocks"):
        picks_of(survivors)


def test_a_table_without_a_date_is_refused():
    def undated(form, until):
        return load(form, until) | {"stocks": fc.Table(pd.DataFrame({"stock": STOCKS}), known_on="listed")}

    with pytest.raises(fc.FutureDataError, match="listed"):
        picks_of(undated)


# ------------------------------------------------------------------------------------------------ data that cannot be checked


@pytest.mark.parametrize(
    "when",
    [
        datetime(
            2022, 1, 3, 18, 30, tzinfo=UTC
        ),  # the stored stamp of 4 January's candle: it would look a day early
        datetime(2022, 1, 3, 9, 15),
        "2022-01-03",
        None,
        pd.NaT,
    ],
)
def test_days_must_be_plain_days(when):
    def other(form, until):
        return load(form, until) | {"news": fc.Table(pd.DataFrame({"on": [when]}), known_on="on")}

    with pytest.raises(fc.FutureDataError, match="plain days"):
        picks_of(other)


@pytest.mark.parametrize(
    "tables",
    [
        None,
        {},
        {"news": fc.Table(RAW, known_on="day")},
        {"prices": RAW},
        {"prices": fc.Table(RAW[RAW["day"] < DAYS[10]], known_on="day")},  # no decision day at all
        {"prices": fc.Table(RAW[RAW["day"] < DAYS[31]], known_on="day")},  # ends before the last decision day
    ],
)
def test_tables_that_cannot_be_used_are_refused(tables):
    with pytest.raises(fc.FutureDataError):
        picks_of(lambda _form, _until: tables)


def test_two_columns_with_one_name_are_refused_with_the_reason():
    def twice(form, until):
        prices = load(form, until)["prices"].rows
        return {"prices": fc.Table(pd.concat([prices, prices[["close"]]], axis=1), known_on="day")}

    with pytest.raises(fc.FutureDataError, match="same name"):
        picks_of(twice)


@pytest.mark.parametrize(
    "answer", [None, "AAA", [1], ["AAA", "AAA"], {"AAA": float("nan")}, {"AAA": "high"}, {1: 1.0}]
)
def test_answers_that_cannot_be_compared_are_refused(answer):
    with pytest.raises(fc.FutureDataError, match="must give stock names"):
        picks_of(pick=lambda _tables, _day, _form: answer)


def test_the_checked_days_cover_the_period():
    first, last = date(2022, 1, 1), date(2022, 12, 31)
    sample = fc.checked_days(first, last)
    assert (len(sample), sample[0], sample[-1]) == (fc.CHECKED_DAYS, first, last)
    assert fc.checked_days(first, date(2022, 1, 3)) == [first, date(2022, 1, 2), date(2022, 1, 3)]
