"""Read-only "value as known at time T" for one daily bar, and a lineage check of its history.

V2-M01-T02 slice N1 (owner-approved 21 Dec 2026). Built only from tables that already exist:
`candle_arrivals` (when a bar first reached us), `candle_corrections` (every overwrite, old and new values)
and `candles` (the current row). Nothing here writes, and nothing in scoring, trading or the Brain calls it:
it is for tests, admin views and audits.

Known-at rule: a value first known after the asked time stays hidden. A late arrival, a correction, or a
bar loaded by a backfill is never let through because of a label. A bar with no arrival row has an UNKNOWN
arrival; it is never reported as "known since forever".
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from itertools import pairwise
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.db.models.market import Candle, CandleArrival, CandleCorrection

IST = ZoneInfo("Asia/Kolkata")

KNOWN = "known"
NOT_YET_ARRIVED = "not_yet_arrived"
ARRIVAL_UNKNOWN = "arrival_unknown"

# Lineage kinds. "info" is reported but is not a fault; "break" means the history is not self-consistent.
INFO = "info"
BREAK = "break"
# This many bars of one instrument arriving at the very same instant is a re-fetch or backfill,
# not a first arrival.
REFETCH_MIN_BARS = 5


@dataclass(frozen=True)
class BarValues:
    open: float
    high: float
    low: float
    close: float
    volume: int


@dataclass(frozen=True)
class BarAsKnown:
    state: str  # known | not_yet_arrived | arrival_unknown
    values: BarValues | None  # None: nothing is known to have been held at that time
    versions_seen: int  # corrections known at or before the asked time


@dataclass(frozen=True)
class Break:
    kind: str  # first_value_not_retained | chain | tail | order | orphan | refetch_instant
    severity: str  # info | break
    detail: str


def daily_bar_ts(d: date) -> datetime:
    """The key of a daily bar: IST midnight of that IST date, as UTC (18:30 UTC the previous day)."""
    return datetime(d.year, d.month, d.day, tzinfo=IST).astimezone(UTC)


def _aware(at: datetime) -> datetime:
    if at.tzinfo is None:
        raise ValueError("`at` must be timezone-aware; a naive time would be read in the machine's own zone")
    return at.astimezone(UTC)


def _old(c: CandleCorrection) -> BarValues:
    return BarValues(c.old_open, c.old_high, c.old_low, c.old_close, c.old_volume)


def _new(c: CandleCorrection) -> BarValues:
    return BarValues(c.new_open, c.new_high, c.new_low, c.new_close, c.new_volume)


def _stored(c: Candle) -> BarValues:
    return BarValues(c.open, c.high, c.low, c.close, c.volume)


def _corrections(db: Session, instrument_id: int, interval: str, ts: datetime) -> list[CandleCorrection]:
    return list(
        db.execute(
            select(CandleCorrection)
            .where(
                CandleCorrection.instrument_id == instrument_id,
                CandleCorrection.interval == interval,
                CandleCorrection.ts == ts,
            )
            .order_by(CandleCorrection.corrected_at, CandleCorrection.id)
        ).scalars()
    )


def bar_known_at(db: Session, instrument_id: int, interval: str, ts: datetime) -> datetime | None:
    """When the bar first reached us, or None (arrival unknown: never "always known")."""
    return db.execute(
        select(CandleArrival.received_at).where(
            CandleArrival.instrument_id == instrument_id,
            CandleArrival.interval == interval,
            CandleArrival.ts == ts,
        )
    ).scalar_one_or_none()


def bar_as_known(
    db: Session,
    instrument_id: int,
    interval: str,
    ts: datetime,
    at: datetime,
    *,
    as_stored: bool = False,
) -> BarAsKnown:
    """The bar as the system held it at time `at`.

    - Arrival after `at`: `not_yet_arrived`, no values.
    - Otherwise the values are the `old_*` of the earliest correction made after `at`; else the `new_*` of the
      last correction made at or before `at`; the stored row only when the bar has no correction at all (the
      stored row may have been changed out of band after `at`, so it is never trusted past a logged version).
    - No arrival row: `arrival_unknown`. The correction log still proves the values before a later
      correction, and the version a correction at or before `at` produced. With no log evidence the
      stored row is shown only when `as_stored=True` ("as stored" view); it is not evidence of what was held
      at `at`. With a later correction the values are those "held at some time before the correction", not
      proven to be held at `at` itself.
    """
    at = _aware(at)
    received = bar_known_at(db, instrument_id, interval, ts)
    if received is not None and _aware(received) > at:
        return BarAsKnown(NOT_YET_ARRIVED, None, 0)

    corrections = _corrections(db, instrument_id, interval, ts)
    seen = [c for c in corrections if _aware(c.corrected_at) <= at]
    later = [c for c in corrections if _aware(c.corrected_at) > at]
    state = KNOWN if received is not None else ARRIVAL_UNKNOWN

    if later:  # the earliest later correction holds the value as it stood at `at`
        return BarAsKnown(state, _old(later[0]), len(seen))
    if seen:  # the last logged version known by `at`; the stored row may have changed after `at`
        return BarAsKnown(state, _new(seen[-1]), len(seen))
    stored = db.get(Candle, (instrument_id, interval, ts))
    if stored is not None and (received is not None or as_stored):
        return BarAsKnown(state, _stored(stored), 0)
    return BarAsKnown(state, None, 0)


def lineage_check(db: Session, instrument_id: int, interval: str, ts: datetime) -> list[Break]:
    """Is one bar's history self-consistent? Rules: T02 audit section 5. Reports; never repairs."""
    out: list[Break] = []
    corrections = _corrections(db, instrument_id, interval, ts)
    stored = db.get(Candle, (instrument_id, interval, ts))
    received = bar_known_at(db, instrument_id, interval, ts)

    if corrections:
        out.append(
            Break(
                "first_value_not_retained",
                INFO,
                "the first stored value is not kept; the first old value cannot be checked",
            )
        )
        for prev, nxt in pairwise(corrections):
            if _old(nxt) != _new(prev):
                out.append(
                    Break(
                        "chain",
                        BREAK,
                        f"correction {nxt.id} starts from a value that correction {prev.id} did not produce",
                    )
                )
        if stored is None:
            out.append(Break("orphan", BREAK, "corrections exist for a bar that is not in candles"))
        elif _stored(stored) != _new(corrections[-1]):
            out.append(Break("tail", BREAK, "the stored bar differs from the last correction's new values"))
        if received is not None:
            early = [c.id for c in corrections if _aware(c.corrected_at) <= _aware(received)]
            if early:
                out.append(Break("order", BREAK, f"corrections {early} are not later than the arrival"))

    if received is not None:
        same = db.execute(
            select(CandleArrival.ts).where(
                CandleArrival.instrument_id == instrument_id,
                CandleArrival.interval == interval,
                CandleArrival.received_at == received,
            )
        ).all()
        if len(same) >= REFETCH_MIN_BARS:
            out.append(
                Break(
                    "refetch_instant",
                    INFO,
                    f"{len(same)} bars share this arrival instant: a re-fetch or backfill",
                )
            )
    return out


__all__: Sequence[str] = (
    "ARRIVAL_UNKNOWN",
    "BREAK",
    "INFO",
    "KNOWN",
    "NOT_YET_ARRIVED",
    "REFETCH_MIN_BARS",
    "BarAsKnown",
    "BarValues",
    "Break",
    "bar_as_known",
    "bar_known_at",
    "daily_bar_ts",
    "lineage_check",
)
