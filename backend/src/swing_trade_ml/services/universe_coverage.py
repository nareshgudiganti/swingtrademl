# ruff: noqa: E501 (plain-English text)
"""A read-only report of the brain's universe on a past day, and how well the bars cover it.

V2-M01-T07 slice S1 (owner-approved 22 Dec 2026). For one day it answers: which stocks were in the universe, how old
the watchlist snapshot behind it is, which stocks are there only because of a strategy list (the dated record of
that day, slice S3, or TODAY's list for days before the record starts, which is hindsight), which
snapshot symbols no longer match a stock row (a rename or a removal), where each stock's bars start and stop, which
sessions are missing, and which bars reached us only after the asked time.

It checks and describes; it decides nothing and repairs nothing. The universe is `brain_universe(db, as_of=day)`
itself (called, not copied), so the report cannot drift from what the brain does. Only SELECTs run. Nothing in the
app imports this module: it is for tests, audits and later admin views.

Known-at rule (as in `services/candle_asof.py`): a bar first known after `known_at` stays hidden and is reported as
late, never counted as present. A bar with no arrival row has an unknown arrival and is counted as present (every bar
stored before arrivals were recorded is in that state); `arrival_times` reads the same table `bar_known_at` reads.
Holiday status is the recorded one (`core/holidays.CALENDAR_YEARS`): a "missing" session is missing per that list.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from swing_trade_ml.brain.universe import _strategy_scan_symbols, brain_universe
from swing_trade_ml.core import holidays as holiday_status
from swing_trade_ml.core import market_session as clock
from swing_trade_ml.db.models.market import Candle, CandleArrival, Instrument, WatchlistSnapshot
from swing_trade_ml.services import identity
from swing_trade_ml.services.candle_asof import daily_bar_ts
from swing_trade_ml.services.strategy_symbol_snapshots import strategy_record_date, strategy_symbols_as_of
from swing_trade_ml.services.watchlist_snapshots import watchlist_as_of

IST = clock.IST
DEFAULT_WINDOW_SESSIONS = 10


class Finding(StrEnum):
    NO_UNIVERSE_RECORDED = "NO_UNIVERSE_RECORDED"
    SNAPSHOT_OLD = "SNAPSHOT_OLD"
    STRATEGY_ONLY = "STRATEGY_ONLY"  # from today's list: hindsight
    STRATEGY_RECORDED = "STRATEGY_RECORDED"  # from the list recorded then
    STRATEGY_SYMBOLS_AS_OF_TODAY = "STRATEGY_SYMBOLS_AS_OF_TODAY"
    STRATEGY_RECORD_OLD = "STRATEGY_RECORD_OLD"
    SYMBOL_NOT_FOUND = "SYMBOL_NOT_FOUND"
    SYMBOL_RENAMED = "SYMBOL_RENAMED"
    LISTING_INACTIVE = "LISTING_INACTIVE"
    NOT_YET_TRADING = "NOT_YET_TRADING"
    NO_BARS_AFTER = "NO_BARS_AFTER"
    MISSING_SESSION = "MISSING_SESSION"
    BAR_KNOWN_LATE = "BAR_KNOWN_LATE"
    CALENDAR_UNCONFIRMED = "CALENDAR_UNCONFIRMED"


FINDING_TEXT: dict[Finding, str] = {
    Finding.NO_UNIVERSE_RECORDED: "No watchlist was recorded on or before this day, so only the strategy lists count.",
    Finding.SNAPSHOT_OLD: "The watchlist used is from an earlier day: nothing was recorded on this one.",
    Finding.STRATEGY_ONLY: (
        "This stock is here only because a strategy lists it today, not because the watchlist held it then."
    ),
    Finding.STRATEGY_RECORDED: (
        "This stock is here because a strategy listed it then, not because the watchlist held it."
    ),
    Finding.STRATEGY_SYMBOLS_AS_OF_TODAY: (
        "Strategy symbols as of today: no strategy list was recorded on or before this day (hindsight)."
    ),
    Finding.STRATEGY_RECORD_OLD: "The strategy lists used are from an earlier day: none were recorded on this one.",
    Finding.SYMBOL_NOT_FOUND: "The watchlist held this symbol, but no stock has it now, so the brain skips it.",
    Finding.SYMBOL_RENAMED: "The stock-identity history shows this stock now trades under another symbol.",
    Finding.LISTING_INACTIVE: "The watchlist held this symbol, but the stock is marked as no longer active.",
    Finding.NOT_YET_TRADING: "There is no price on or before this day.",
    Finding.NO_BARS_AFTER: "The prices stop: there is no bar after the last date shown.",
    Finding.MISSING_SESSION: "There is no price for a trading day between its first and last bar.",
    Finding.BAR_KNOWN_LATE: "A price for a trading day reached us only after the asked time, so it is not counted.",
    Finding.CALENDAR_UNCONFIRMED: (
        "The holiday list for this year is not confirmed with NSE, so a missing day may really be a holiday."
    ),
}


@dataclass(frozen=True)
class StockCoverage:
    symbol: str
    in_universe: bool
    in_snapshot: bool
    first_bar: date | None  # first bar known by `known_at`, on or before the day
    last_bar: date | None
    missing_sessions: tuple[date, ...]
    late_sessions: tuple[date, ...]
    findings: tuple[Finding, ...]
    details: tuple[str, ...]


@dataclass(frozen=True)
class DayCoverage:
    day: date
    known_at: datetime
    sessions: tuple[date, ...]  # the window, oldest first
    snapshot_date: date | None
    snapshot_age_sessions: int | None
    strategy_record_date: date | None  # the dated strategy record used; None: today's lists (hindsight)
    universe: tuple[str, ...]  # exactly brain_universe(db, as_of=day)
    stocks: tuple[StockCoverage, ...]
    findings: tuple[Finding, ...]  # about the report as a whole


def end_of_day(day: date) -> datetime:
    return datetime.combine(day, time(23, 59, 59), tzinfo=IST)


def session_window(day: date, count: int = DEFAULT_WINDOW_SESSIONS) -> tuple[date, ...]:
    """The last `count` trading days up to and including `day` (the one before, when `day` is not a trading day)."""
    last = day if clock.is_trading_day(day) else clock.previous_trading_day(day)
    out = [last]
    while len(out) < count:
        out.append(clock.previous_trading_day(out[-1]))
    return tuple(reversed(out))


def snapshot_date_on(db: Session, day: date) -> date | None:
    return db.execute(
        select(func.max(WatchlistSnapshot.snapshot_date)).where(WatchlistSnapshot.snapshot_date <= day)
    ).scalar_one_or_none()


def snapshot_age_sessions(snapshot_date: date | None, day: date) -> int | None:
    """Trading days between the snapshot used and `day` (0: recorded that day). None when there is none."""
    return None if snapshot_date is None else clock.trading_days_between(snapshot_date, day)


def strategy_only_symbols(
    universe: tuple[str, ...], snapshot: tuple[str, ...], strategy: tuple[str, ...]
) -> set[str]:
    """Universe members that come only from the strategy lists, not from the watchlist snapshot."""
    return set(universe) & set(strategy) - set(snapshot)


def arrival_times(
    db: Session, instrument_ids: list[int], first: date, last: date
) -> dict[tuple[int, date], datetime]:
    """When each daily bar first reached us, keyed by (instrument id, IST session). A bar with no arrival row is absent
    (arrival unknown). The same table and rule as `candle_asof.bar_known_at`, read in one query."""
    if not instrument_ids:
        return {}
    rows = db.execute(
        select(CandleArrival.instrument_id, CandleArrival.ts, CandleArrival.received_at).where(
            CandleArrival.instrument_id.in_(instrument_ids),
            CandleArrival.interval == "day",
            CandleArrival.ts >= daily_bar_ts(first),
            CandleArrival.ts <= daily_bar_ts(last),
        )
    ).all()
    return {(iid, ts.astimezone(IST).date()): received for iid, ts, received in rows}


def _known(received: Any, known_at: datetime) -> bool:
    return received is None or received <= known_at


def _instruments(db: Session, symbols: set[str]) -> dict[str, Instrument]:
    """The first stock row per symbol, as `DatedReader` picks it (lowest id)."""
    out: dict[str, Instrument] = {}
    for inst in db.execute(
        select(Instrument).where(Instrument.tradingsymbol.in_(symbols)).order_by(Instrument.id)
    ).scalars():
        out.setdefault(inst.tradingsymbol, inst)
    return out


def _bar_span(db: Session, ids: list[int], day: date, known_at: datetime) -> dict[int, tuple[date, date]]:
    """First and last bar date known by `known_at`, on or before `day`, per instrument."""
    if not ids:
        return {}
    rows = db.execute(
        select(Candle.instrument_id, func.min(Candle.ts), func.max(Candle.ts))
        .outerjoin(
            CandleArrival,
            and_(
                CandleArrival.instrument_id == Candle.instrument_id,
                CandleArrival.interval == Candle.interval,
                CandleArrival.ts == Candle.ts,
            ),
        )
        .where(
            Candle.instrument_id.in_(ids),
            Candle.interval == "day",
            Candle.ts <= end_of_day(day),
            or_(CandleArrival.received_at.is_(None), CandleArrival.received_at <= known_at),
        )
        .group_by(Candle.instrument_id)
    ).all()
    return {iid: (lo.astimezone(IST).date(), hi.astimezone(IST).date()) for iid, lo, hi in rows}


def _window_bars(db: Session, ids: list[int], sessions: tuple[date, ...]) -> dict[int, set[date]]:
    out: dict[int, set[date]] = {i: set() for i in ids}
    if not ids:
        return out
    rows = db.execute(
        select(Candle.instrument_id, Candle.ts).where(
            Candle.instrument_id.in_(ids),
            Candle.interval == "day",
            Candle.ts >= daily_bar_ts(sessions[0]),
            Candle.ts <= daily_bar_ts(sessions[-1]),
        )
    ).all()
    for iid, ts in rows:
        out[iid] = out[iid] | {ts.astimezone(IST).date()}
    return out


def _stock(
    symbol: str,
    inst: Instrument | None,
    *,
    in_universe: bool,
    in_snapshot: bool,
    strategy_only: Finding | None,
    renamed_to: str | None,
    span: tuple[date, date] | None,
    on_window: set[date],
    late: set[date],
    sessions: tuple[date, ...],
    known_at: datetime,
    with_bars: bool = False,
) -> StockCoverage:
    findings: list[Finding] = []
    details: list[str] = []

    def note(f: Finding, extra: str = "") -> None:
        findings.append(f)
        details.append(FINDING_TEXT[f] + (f" {extra}" if extra else ""))

    first = last = None
    missing: tuple[date, ...] = ()
    if strategy_only:
        note(strategy_only)
    if in_snapshot and not in_universe:
        if inst is None:
            note(Finding.SYMBOL_NOT_FOUND)
        else:
            note(Finding.LISTING_INACTIVE)
        if renamed_to:
            note(Finding.SYMBOL_RENAMED, f"It is now {renamed_to}.")
    # `with_bars`: a single-stock read asks for the bar facts whatever the universe says
    if in_universe or with_bars:
        if span is None:
            note(Finding.NOT_YET_TRADING)
        else:
            first, last = span
            missing = tuple(s for s in sessions if first < s < last and s not in on_window and s not in late)
            # a session that had not closed by `known_at` is not yet due, so its missing bar is not a stop
            tail = [s for s in sessions if s > last and s not in late and end_of_day(s) <= known_at]
            if missing:
                note(Finding.MISSING_SESSION, "Missing: " + ", ".join(d.isoformat() for d in missing) + ".")
            if tail:
                note(Finding.NO_BARS_AFTER, f"Last bar: {last.isoformat()}.")
        if late:
            note(Finding.BAR_KNOWN_LATE, "Late: " + ", ".join(d.isoformat() for d in sorted(late)) + ".")
    return StockCoverage(
        symbol=symbol,
        in_universe=in_universe,
        in_snapshot=in_snapshot,
        first_bar=first,
        last_bar=last,
        missing_sessions=missing,
        late_sessions=tuple(sorted(late)),
        findings=tuple(findings),
        details=tuple(details),
    )


def _strategy_lists(db: Session, day: date) -> tuple[tuple[str, ...], Finding]:
    """The strategy symbols `brain_universe(as_of=day)` uses, and what to say about a stock that only they bring."""
    recorded = strategy_symbols_as_of(db, day)
    if recorded is None:
        return _strategy_scan_symbols(db), Finding.STRATEGY_ONLY
    return recorded, Finding.STRATEGY_RECORDED


def _report_findings(
    db: Session, day: date, sessions: tuple[date, ...], record_day: date | None
) -> tuple[date | None, int | None, list[Finding]]:
    snap_day = snapshot_date_on(db, day)
    age = snapshot_age_sessions(snap_day, day)
    report: list[Finding] = []
    if snap_day is None:
        report.append(Finding.NO_UNIVERSE_RECORDED)
    elif age:
        report.append(Finding.SNAPSHOT_OLD)
    if record_day is None:
        report.append(Finding.STRATEGY_SYMBOLS_AS_OF_TODAY)
    elif clock.trading_days_between(record_day, day):
        report.append(Finding.STRATEGY_RECORD_OLD)
    # every calendar year the window touches, not only the day's own (a window at a year-end reaches into the last one)
    if any(
        holiday_status.year_status(y) != holiday_status.CONFIRMED
        for y in {day.year, *(s.year for s in sessions)}
    ):
        report.append(Finding.CALENDAR_UNCONFIRMED)
    return snap_day, age, report


@dataclass(frozen=True)
class StockView:
    """One stock's coverage on a day (V2-M01-T06): the same facts and findings as one entry of `universe_coverage`,
    found through the stock's instrument rows (so a rename keeps its bars), plus the snapshot facts and the
    arrival time of its newest known bar."""

    stock: StockCoverage
    sessions: tuple[date, ...]
    snapshot_date: date | None
    snapshot_age_sessions: int | None
    findings: tuple[Finding, ...]  # about the day: no universe recorded, old records, unconfirmed calendar
    last_bar_received_at: datetime | None  # None: the newest known bar has no arrival row (arrival unknown)
    strategy_record_date: date | None  # as in `DayCoverage`


def stock_coverage(
    db: Session,
    symbol: str,
    day: date,
    *,
    instrument_ids: list[int],
    window_sessions: int = DEFAULT_WINDOW_SESSIONS,
    known_at: datetime | None = None,
) -> StockView:
    """One stock's coverage on `day`, as known at `known_at` (default: the end of `day`, IST). `instrument_ids` are the
    stock's `instruments` rows (from the identity read, not from the symbol), so bars stored under an earlier symbol
    still count. Read only; the same known-at rule as `universe_coverage`."""
    known_at = known_at or end_of_day(day)
    sessions = session_window(day, window_sessions)
    symbol = symbol.upper()
    universe = tuple(brain_universe(db, as_of=day))
    snapshot = watchlist_as_of(db, day)
    strategy, strategy_finding = _strategy_lists(db, day)
    only_strategy = strategy_only_symbols(universe, snapshot, strategy)
    ids = list(instrument_ids)
    spans = list(_bar_span(db, ids, day, known_at).values())
    span = (min(lo for lo, _ in spans), max(hi for _, hi in spans)) if spans else None
    by_id = _window_bars(db, ids, sessions)
    present = set().union(*by_id.values()) if by_id else set()
    arrivals = arrival_times(db, ids, sessions[0], sessions[-1])
    late = {
        s
        for iid in ids
        for s in sessions
        if s in by_id.get(iid, set())
        and (received := arrivals.get((iid, s))) is not None
        and not _known(received, known_at)
    }
    newest = None
    if span is not None:
        # only arrivals known by `known_at`: another instrument row's later copy of the same day must not leak in
        got = [
            r
            for (_iid, d), r in arrival_times(db, ids, span[1], span[1]).items()
            if d == span[1] and r is not None and _known(r, known_at)
        ]
        newest = min(got) if got else None
    inst = db.get(Instrument, ids[0]) if ids else None
    stock = _stock(
        symbol,
        inst,
        in_universe=symbol in universe,
        in_snapshot=symbol in snapshot,
        strategy_only=strategy_finding if symbol in only_strategy else None,
        renamed_to=None,
        span=span,
        on_window=present,
        late=late,
        sessions=sessions,
        known_at=known_at,
        with_bars=True,
    )
    record_day = strategy_record_date(db, day)
    snap_day, age, report = _report_findings(db, day, sessions, record_day)
    return StockView(stock, sessions, snap_day, age, tuple(report), newest, record_day)


def universe_coverage(
    db: Session,
    day: date,
    *,
    window_sessions: int = DEFAULT_WINDOW_SESSIONS,
    known_at: datetime | None = None,
) -> DayCoverage:
    """The universe on `day` and its bar coverage over the last `window_sessions` sessions, as known at `known_at`
    (default: the end of `day`, IST). Read only."""
    known_at = known_at or end_of_day(day)
    sessions = session_window(day, window_sessions)
    universe = tuple(brain_universe(db, as_of=day))
    snapshot = watchlist_as_of(db, day)
    strategy, strategy_finding = _strategy_lists(db, day)
    only_strategy = strategy_only_symbols(universe, snapshot, strategy)
    symbols = set(universe) | set(snapshot)
    instruments = _instruments(db, symbols)
    ids = [instruments[s].id for s in universe if s in instruments]
    spans = _bar_span(db, ids, day, known_at)
    on_window = _window_bars(db, ids, sessions)
    arrivals = arrival_times(db, ids, sessions[0], sessions[-1])

    stocks = []
    for symbol in sorted(symbols):
        inst = instruments.get(symbol)
        in_universe = symbol in universe
        renamed_to = None
        if symbol in snapshot and not in_universe:
            sid = identity.resolve(db, symbol=symbol, on_date=day)
            ref = identity.get_ref(db, sid) if sid is not None else None
            if ref is not None and ref.symbol != symbol:
                renamed_to = ref.symbol
        iid = inst.id if inst is not None else None
        late = {
            s
            for s in sessions
            if iid is not None
            and in_universe
            and s in on_window.get(iid, set())
            and (received := arrivals.get((iid, s))) is not None
            and not _known(received, known_at)
        }
        stocks.append(
            _stock(
                symbol,
                inst,
                in_universe=in_universe,
                in_snapshot=symbol in snapshot,
                strategy_only=strategy_finding if symbol in only_strategy else None,
                renamed_to=renamed_to,
                span=spans.get(iid) if iid is not None else None,
                on_window=on_window.get(iid, set()) if iid is not None else set(),
                late=late,
                sessions=sessions,
                known_at=known_at,
            )
        )

    record_day = strategy_record_date(db, day)
    snap_day, age, report = _report_findings(db, day, sessions, record_day)
    return DayCoverage(
        day=day,
        known_at=known_at,
        sessions=sessions,
        snapshot_date=snap_day,
        snapshot_age_sessions=age,
        strategy_record_date=record_day,
        universe=universe,
        stocks=tuple(stocks),
        findings=tuple(report),
    )


def universe_coverage_window(db: Session, first: date, last: date, **kw: Any) -> tuple[DayCoverage, ...]:
    """One report per trading day from `first` to `last`."""
    out, d = [], first
    while d <= last:
        if clock.is_trading_day(d):
            out.append(universe_coverage(db, d, **kw))
        d += timedelta(days=1)
    return tuple(out)
