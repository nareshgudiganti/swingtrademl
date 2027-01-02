# ruff: noqa: E501 (long lines in messages)
"""No information from the future in a research test, checked automatically (V3-B-04 slice 3). RESEARCH-ONLY.

A test hands in two functions. `load(form, until)` gives its tables as they stood at the end of the day `until`; each table names
the column with the day on which a row became known. `pick(tables, day, form)` gives the stocks of one decision day.

`make_picks` then makes sure of this:
  - `pick` is only ever given rows known on its decision day, so it cannot read a later one
  - for ten days spread over the period the data is loaded as if it ended there, before anything later is loaded. What was known then
    must be the same in the whole data: a number worked out with later prices, a row dated too early or a stock list of survivors is not
  - the picks of those days are made a second time from that shorter data, latest day first, and must be the same: a hint in the order
    of rows or columns, or a `pick` that remembers other days, gives another answer
  - a training row is known only when its outcome is over, counted in trading days from the form's horizon
  - without any data there are no picks: a `pick` that opens its own data is caught

Limits. Only the ten days are checked: a leak in a few rows between them, such as one news day, is missed. It cannot see inside
`load`: a stored number that was worked out earlier with later prices, or a made-up "known" day, looks honest, and so
does one that `load` works out once from all the data and keeps. So load raw rows up to `until` and work numbers out from them. The trading days are those of `prices`, as given: a filled weekend makes an outcome look over too soon,
and a day left out is a day not tested. Nor does it see a saved model trained on later days, a `pick` that reads only part of its
data elsewhere, or outcomes in a table that does not say so (`decided_on`). No database, no network.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from numbers import Real
from typing import Any

import numpy as np
import pandas as pd

from swing_trade_ml.ml.signed_forms import Form

PRICES = "prices"  # the table whose days are the trading days
CHECKED_DAYS = 10  # each one loads the data once more; not every day is checked


class FutureDataError(RuntimeError):
    """The test uses information from the future, or it cannot be shown that it does not."""


@dataclass(frozen=True)
class Table:
    """Rows, and the column with the day on which each row became known (a plain day, India time)."""

    rows: pd.DataFrame
    known_on: str
    decided_on: str | None = (
        None  # for rows that hold an outcome, such as training rows: the column with the decision day
    )


Picks = tuple[str, ...] | dict[str, float]  # stock names in order, or a score for each
Load = Callable[[Form, date], Mapping[str, Table]]
Pick = Callable[[Mapping[str, pd.DataFrame], date, Form], Any]


@dataclass(frozen=True)
class _Known:
    table: Table
    days: np.ndarray  # the day on which each row became known

    def by(self, day: date) -> pd.DataFrame:
        return self.table.rows[self.days <= np.datetime64(day)].reset_index(drop=True)


def _plain_days(rows: pd.DataFrame, column: str, name: str) -> np.ndarray:
    if column not in rows.columns:
        raise FutureDataError(
            f"{name} has no column {column!r}, so nobody can say when its rows became known"
        )
    values = rows[column]
    if not pd.api.types.is_datetime64_dtype(values) and not all(type(v) is date for v in values):
        raise FutureDataError(f"{name}: {column} must hold plain days (no text, clock time or time zone)")
    days = pd.to_datetime(values).to_numpy(dtype="datetime64[ns]")
    whole = days.astype("datetime64[D]")
    if np.isnat(days).any() or (whole != days).any():
        raise FutureDataError(f"{name}: {column} must hold plain days, each one filled in")
    return whole


def _loaded(form: Form, load: Load, until: date, may_read: Callable[[date], None]) -> dict[str, _Known]:
    tables = load(form, until)
    if not isinstance(tables, Mapping) or PRICES not in tables:
        raise FutureDataError(f"load must give tables by name, one of them {PRICES!r}")
    out = {}
    for name, table in tables.items():
        if not isinstance(table, Table) or not isinstance(table.rows, pd.DataFrame):
            raise FutureDataError(f"{name} is not a Table")
        if not table.rows.columns.is_unique:
            raise FutureDataError(f"{name} holds two columns with the same name")
        out[name] = _Known(table, _plain_days(table.rows, table.known_on, name))
        if (out[name].days > np.datetime64(until)).any():
            raise FutureDataError(f"{name} holds rows from after {until}, the last day that was asked for")
    history = [k.days.min() for n, k in out.items() if len(k.days) and (n == PRICES or k.table.decided_on)]
    if history:
        may_read(min(history).astype(object))
    return out


def _plain(value: Any) -> Any:
    """A value without its type of column: a later gap turns true/false or whole numbers into another type."""
    return float(value) if isinstance(value, Real | np.bool_) else str(value)


def _fingerprints(rows: pd.DataFrame) -> np.ndarray:
    """One number per row, sorted: the order of rows and the type of a column do not matter."""
    plain = {}
    for column in sorted(rows.columns, key=str):
        values = rows[column]
        if pd.api.types.is_numeric_dtype(values):
            plain[str(column)] = values.to_numpy(dtype="float64", na_value=np.nan)
            continue
        simple = [None if gone else _plain(v) for v, gone in zip(values, values.isna(), strict=True)]
        if all(v is None or type(v) is float for v in simple):
            plain[str(column)] = np.array([np.nan if v is None else v for v in simple], dtype="float64")
        else:
            plain[str(column)] = np.array([repr(v) for v in simple], dtype=object)
    return np.sort(pd.util.hash_pandas_object(pd.DataFrame(plain), index=False).to_numpy())


def _same(one: pd.DataFrame, other: pd.DataFrame) -> bool:
    return set(one.columns) == set(other.columns) and np.array_equal(_fingerprints(one), _fingerprints(other))


def _check_outcomes(form: Form, name: str, known: _Known, trading_days: np.ndarray) -> None:
    decided = _plain_days(known.table.rows, known.table.decided_on, name)
    if (decided < trading_days[0]).any():
        raise FutureDataError(
            f"{name} holds decisions from before the first price, so their end is not known"
        )
    last = np.searchsorted(trading_days, decided, side="right") + form.horizon_days - 1
    over = last < len(trading_days)
    end = trading_days[np.minimum(last, len(trading_days) - 1)]
    if (~over | (known.days < end)).any():
        raise FutureDataError(
            f"{name} holds outcomes that were not finished on the day they are said to be known"
        )


def _picked(form: Form, pick: Pick, tables: Mapping[str, pd.DataFrame], day: date) -> Picks:
    got = pick(tables, day, form)
    if isinstance(got, Mapping) and all(
        isinstance(k, str) and isinstance(v, Real) and not isinstance(v, bool) and math.isfinite(v)
        for k, v in got.items()
    ):
        return {str(k): float(v) for k, v in sorted(got.items())}  # no hint in the order of equal scores
    if isinstance(got, list | tuple) and all(isinstance(k, str) for k in got) and len(set(got)) == len(got):
        return tuple(str(k) for k in got)
    raise FutureDataError(f"pick must give stock names, each once, or a number for each of the names ({day})")


def _agree(one: Picks, other: Picks) -> bool:
    """The same names in the same order, or the same scores up to the last digits (work shared over threads differs there)."""
    if isinstance(one, tuple) or isinstance(other, tuple):
        return one == other
    return one.keys() == other.keys() and all(
        math.isclose(one[k], other[k], rel_tol=1e-9, abs_tol=1e-12) for k in one
    )


def checked_days(first: date, last: date) -> list[date]:
    """Calendar days, evenly spread, the first and the last among them."""
    steps = np.unique(np.linspace(0, (last - first).days, CHECKED_DAYS).round().astype(int))
    return [first + timedelta(days=int(n)) for n in steps]


def make_picks(
    form: Form, load: Load, pick: Pick, until: date, *, may_read: Callable[[date], None] = lambda _first: None
) -> tuple[dict[date, Picks], dict[str, pd.DataFrame]]:
    """The picks of every trading day of the form, and the whole tables for the scoring. Refuses on any sign of the future.
    `may_read` is told the earliest day of the prices and outcomes, each time an earlier one turns up, and may refuse it."""
    told: list[date] = []

    def first_day_read(day: date) -> None:
        if not told or day < told[-1]:
            told.append(day)
            may_read(day)

    # The whole data comes last, so a `load` that keeps its first answer has not seen later days yet.
    shorter = {
        day: _loaded(form, load, day, first_day_read) for day in checked_days(form.first_day, form.last_day)
    }
    known = _loaded(form, load, until, first_day_read)
    trading_days = np.unique(known[PRICES].days)
    days = [d for d in trading_days.astype(object) if form.first_day <= d <= form.last_day]
    if not days or trading_days[-1] < np.datetime64(form.last_day):
        raise FutureDataError(f"the prices do not reach from {form.first_day} to {form.last_day}")
    for name, k in known.items():
        if k.table.decided_on is not None:
            _check_outcomes(form, name, k, trading_days)
    for day, then in shorter.items():
        if set(then) != set(known):
            raise FutureDataError(f"load gives other tables when everything after {day} is left out")
        for name, k in known.items():
            if not _same(k.by(day), then[name].table.rows):
                raise FutureDataError(
                    f"{name}: what was known on {day} changes when everything after that day is left out"
                )

    def view(tables: Mapping[str, _Known], day: date) -> dict[str, pd.DataFrame]:
        return {name: k.by(day) for name, k in tables.items()}

    picks = {day: _picked(form, pick, view(known, day), day) for day in days}
    for checked, then in reversed(shorter.items()):
        day = max((d for d in days if d <= checked), default=None)
        if day and not _agree(_picked(form, pick, view(then, day), day), picks[day]):
            raise FutureDataError(
                f"the picks of {day} are different the second time, from data that ends there: pick uses how the rows are arranged "
                "(sort them), remembers other days, or is not repeatable (set its seed)"
            )
    if _without_data(form, pick, known, days[-1]):
        raise FutureDataError("pick names stocks without any data, so it does not use the tables it is given")
    return picks, {name: k.table.rows for name, k in known.items()}


def _without_data(form: Form, pick: Pick, known: Mapping[str, _Known], day: date) -> Any:
    try:
        return pick({name: k.table.rows.iloc[:0].copy() for name, k in known.items()}, day, form)
    except Exception:  # noqa: BLE001 (no data is a good reason to fail)
        return None
