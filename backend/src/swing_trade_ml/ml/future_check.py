# ruff: noqa: E501 (long lines in messages)
"""No information from the future in a research test, checked automatically (V3-B-04 slice 3). RESEARCH-ONLY.

A test hands in two functions. `load(form, until)` gives its tables as they stood at the end of the day `until`; each table names
the column with the day on which a row became known. `pick(tables, day, form)` gives the stocks of one decision day.

`make_picks` then makes sure of this:
  - `pick` is only ever given rows known on its decision day, so it cannot read a later one
  - for a sample of days the data is loaded again with everything after that day left out. What was known then must be the same:
    a number worked out with later prices, a row dated too early or a stock list of survivors changes, and is caught
  - the picks of those days are made a second time, latest day first: a `pick` that remembers later days gives another answer
  - a training row is known only when its outcome is over, counted in trading days from the form's horizon
  - without any data there are no picks: a `pick` that opens its own data is caught

Limits. It cannot see inside `load`: a stored number that was worked out earlier with later prices, or a made-up "known" day, looks
honest. So load raw rows and work numbers out from them. Nor does it see a saved model trained on later days, a `pick` that reads
only part of its data elsewhere, or outcomes in a table that does not say so (`decided_on`). No database, no network.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from numbers import Real
from typing import Any

import numpy as np
import pandas as pd

from swing_trade_ml.ml.signed_forms import Form

PRICES = "prices"  # the table whose days are the trading days
CHECKED_DAYS = 10  # each one loads the data once more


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


def _loaded(form: Form, load: Load, until: date) -> dict[str, _Known]:
    tables = load(form, until)
    if not isinstance(tables, Mapping) or PRICES not in tables:
        raise FutureDataError(f"load must give tables by name, one of them {PRICES!r}")
    out = {}
    for name, table in tables.items():
        if not isinstance(table, Table) or not isinstance(table.rows, pd.DataFrame):
            raise FutureDataError(f"{name} is not a Table")
        out[name] = _Known(table, _plain_days(table.rows, table.known_on, name))
        if (out[name].days > np.datetime64(until)).any():
            raise FutureDataError(f"{name} holds rows from after {until}, the last day that was asked for")
    return out


def _fingerprints(rows: pd.DataFrame) -> np.ndarray:
    """One number per row, sorted: the order of rows and the type of a number do not matter."""
    plain = {}
    for column in sorted(rows.columns, key=str):
        values = rows[column]
        if values.isna().all():
            plain[str(column)] = np.zeros(len(rows))
        elif pd.api.types.is_numeric_dtype(values):
            plain[str(column)] = values.to_numpy(dtype="float64", na_value=np.nan)
        else:
            plain[str(column)] = values.astype(str).to_numpy(dtype=object)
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
        type(k) is str and isinstance(v, Real) and not isinstance(v, bool) and math.isfinite(v)
        for k, v in got.items()
    ):
        return {k: float(v) for k, v in got.items()}
    if isinstance(got, list | tuple) and all(type(k) is str for k in got) and len(set(got)) == len(got):
        return tuple(got)
    raise FutureDataError(f"pick must give stock names, each once, or a number for each of the names ({day})")


def checked_days(days: list[date]) -> list[date]:
    """Evenly spread, the first and the last among them."""
    return [days[i] for i in np.unique(np.linspace(0, len(days) - 1, CHECKED_DAYS).round().astype(int))]


def make_picks(
    form: Form, load: Load, pick: Pick, until: date
) -> tuple[dict[date, Picks], dict[str, pd.DataFrame]]:
    """The picks of every trading day of the form, and the whole tables for the scoring. Refuses on any sign of the future."""
    known = _loaded(form, load, until)
    trading_days = np.unique(known[PRICES].days)
    days = [d for d in trading_days.astype(object) if form.first_day <= d <= form.last_day]
    if not days:
        raise FutureDataError(f"there are no prices from {form.first_day} to {form.last_day}")
    for name, k in known.items():
        if k.table.decided_on is not None:
            _check_outcomes(form, name, k, trading_days)

    def view(day: date) -> dict[str, pd.DataFrame]:
        return {name: k.by(day) for name, k in known.items()}

    picks = {day: _picked(form, pick, view(day), day) for day in days}
    for day in reversed(checked_days(days)):
        then = _loaded(form, load, day)
        if set(then) != set(known):
            raise FutureDataError(f"load gives other tables when everything after {day} is left out")
        for name, k in known.items():
            if not _same(k.by(day), then[name].table.rows):
                raise FutureDataError(
                    f"{name}: what was known on {day} changes when everything after that day is left out"
                )
        if _picked(form, pick, view(day), day) != picks[day]:
            raise FutureDataError(
                f"the picks of {day} are different the second time: pick remembers other days, or it is not repeatable (set its seed)"
            )
    if _without_data(form, pick, known, days[-1]):
        raise FutureDataError("pick names stocks without any data, so it does not use the tables it is given")
    return picks, {name: k.table.rows for name, k in known.items()}


def _without_data(form: Form, pick: Pick, known: Mapping[str, _Known], day: date) -> Any:
    try:
        return pick({name: k.table.rows.iloc[:0].copy() for name, k in known.items()}, day, form)
    except Exception:  # noqa: BLE001 (no data is a good reason to fail)
        return None
