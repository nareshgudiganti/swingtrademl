"""One point-in-time eligibility step for the brain's universe (#770, Service 1 gap 4).

For one moment (`as_of`, live or replay), which stocks the brain may consider for a new idea, and a plain
reason code for each one it may not. Today these gates are spread over several places; this step reads them
in one go:

1. The universe (`DatedReader.universe()`): the watchlist (a replay uses that day's snapshot) plus every
   stock version 1's active auto strategies scan. A scanned symbol that is not listed, or no longer trades,
   is left out.
2. A price on or before `as_of` (M07 refuses a liked stock with none: "NO_PRICE").
3. Fresh, believable prices (M01's `assess_bars`; M07 refuses a stock that is not fresh: "DATA").
4. The exchange's watch list and the results / corporate-action windows (M13's calendar; M08 turns these
   into AVOID for a new idea).

Read-only and bounded by `as_of`: every read goes through `DatedReader`, and each gate is the brain's own
function, imported, never copied, so the answer cannot drift from what the brain does. It decides nothing
about trades (Service 1 prepares data; the Brain decides) and writes nothing. KNOWN: `DatedReader.action_days`
has no `as_of` bound yet (#464 D3, owner decision pending), so a corporate action stored after a replay can
excuse a price jump.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.brain.modules.m01_quality.quality import assess_bars, expected_bar_day
from swing_trade_ml.brain.modules.m08_decide.rules import AVOID_SITUATIONS
from swing_trade_ml.brain.modules.m13_news.calendar import read_calendar
from swing_trade_ml.brain.reader import IST, DatedReader
from swing_trade_ml.brain.universe import _strategy_scan_symbols
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.services.strategy_symbol_snapshots import strategy_symbols_as_of
from swing_trade_ml.services.watchlist_snapshots import watchlist_as_of


class Reason(StrEnum):
    """Why a stock is not eligible for a new idea, in the order the brain applies the gates."""

    UNKNOWN_STOCK = "UNKNOWN_STOCK"
    LISTING_INACTIVE = "LISTING_INACTIVE"
    NO_PRICE = "NO_PRICE"
    DATA_NOT_FRESH = "DATA_NOT_FRESH"
    EXCHANGE_WATCH_LIST = "EXCHANGE_WATCH_LIST"
    EVENT_WINDOW = "EVENT_WINDOW"


REASON_TEXT: dict[Reason, str] = {
    Reason.UNKNOWN_STOCK: "A strategy lists this symbol, but it is not in the stock list.",
    Reason.LISTING_INACTIVE: "This listing no longer trades.",
    Reason.NO_PRICE: "There is no price for this stock yet, so it cannot be sized.",
    Reason.DATA_NOT_FRESH: "Its prices are old, incomplete or look wrong, so they are not trusted today.",
    Reason.EXCHANGE_WATCH_LIST: "The exchange has it on its extra-watch list, so the brain stays away.",
    Reason.EVENT_WINDOW: "Results or a share-price reset are close, so the brain avoids new trades.",
}

_OUTSIDE_UNIVERSE = {Reason.UNKNOWN_STOCK, Reason.LISTING_INACTIVE}


@dataclass(frozen=True, slots=True)
class StockEligibility:
    symbol: str
    reasons: tuple[Reason, ...] = ()
    details: tuple[str, ...] = ()  # the gates' own plain sentences

    @property
    def eligible(self) -> bool:
        return not self.reasons


@dataclass(frozen=True, slots=True)
class UniverseEligibility:
    as_of: datetime
    live: bool
    stocks: tuple[StockEligibility, ...]

    @property
    def eligible(self) -> tuple[str, ...]:
        return tuple(s.symbol for s in self.stocks if s.eligible)

    @property
    def refused(self) -> tuple[StockEligibility, ...]:
        return tuple(s for s in self.stocks if not s.eligible)


def _followed(db: Session, reader: DatedReader) -> set[str]:
    """Every symbol the universe draws from that moment: the watchlist (the snapshot for a replay, which holds
    only active stocks, so live reads the same) and the v1 scan lists (a replay: the dated record, once it
    starts)."""
    scanned = None
    if reader.live:
        watch = db.scalars(
            select(Instrument.tradingsymbol).where(
                Instrument.is_watchlisted.is_(True), Instrument.is_active.is_(True)
            )
        )
    else:
        day = reader.as_of.astimezone(IST).date()
        watch = watchlist_as_of(db, day)
        scanned = strategy_symbols_as_of(db, day)
    return {*watch, *(_strategy_scan_symbols(db) if scanned is None else scanned)}


def _listing_reason(db: Session, symbols: set[str]) -> dict[str, Reason]:
    """Why each symbol outside the universe is outside it: not listed at all, or no active listing."""
    listed = set(db.scalars(select(Instrument.tradingsymbol).where(Instrument.tradingsymbol.in_(symbols))))
    return {s: Reason.LISTING_INACTIVE if s in listed else Reason.UNKNOWN_STOCK for s in symbols}


def _gates(reader: DatedReader, symbol: str, expected, actions, calendar_rows, day) -> StockEligibility:
    reasons: list[Reason] = []
    details: list[str] = []
    bars = reader.recent_bars(symbol)
    if bars.empty:
        reasons.append(Reason.NO_PRICE)
        details.append("No price data for this stock.")
    else:
        quality = assess_bars(symbol, bars, expected, actions.get(symbol, set()), as_of=reader.as_of)
        if not quality.fresh:
            reasons.append(Reason.DATA_NOT_FRESH)
            details.extend(quality.issues or (f"Quality score {quality.score:.2f}.",))
    events, restrictions = calendar_rows
    calendar = read_calendar(symbol, day, events, restrictions)
    if calendar.restrictions:
        reasons.append(Reason.EXCHANGE_WATCH_LIST)
        details.append(f"On the exchange's watch list ({', '.join(calendar.restrictions)}).")
    windows = [s for s in calendar.situations if s.label in AVOID_SITUATIONS]
    if windows:
        reasons.append(Reason.EVENT_WINDOW)
        details.extend(s.evidence[0] if s.evidence else s.label.capitalize() for s in windows)
    return StockEligibility(symbol=symbol, reasons=tuple(reasons), details=tuple(details))


def universe_eligibility(db: Session, as_of: datetime, *, live: bool) -> UniverseEligibility:
    """Every stock the universe draws from at `as_of`, each eligible or with its reasons, sorted by symbol."""
    reader = DatedReader(db, as_of, live)
    universe = tuple(reader.universe())
    outside = _followed(db, reader) - set(universe)
    stocks = [
        StockEligibility(symbol=s, reasons=(r,), details=(REASON_TEXT[r],))
        for s, r in _listing_reason(db, outside).items()
    ]
    if universe:
        day = as_of.astimezone(IST).date()
        expected = expected_bar_day(as_of)
        actions = reader.action_days()
        calendar_rows = (reader.event_rows(universe), reader.restriction_rows(universe))
        stocks.extend(_gates(reader, s, expected, actions, calendar_rows, day) for s in universe)
    return UniverseEligibility(as_of=as_of, live=live, stocks=tuple(sorted(stocks, key=lambda s: s.symbol)))


def stock_eligibility(db: Session, as_of: datetime, symbol: str, *, live: bool) -> StockEligibility | None:
    """One stock's answer from the same gates, for a stock page. None when neither the watchlist nor any scan
    list follows the symbol at `as_of`: the brain does not look at it, so "eligible" would say too much.

    Read-only and display only. The brain does not call this (its own modules still decide, #770)."""
    reader = DatedReader(db, as_of, live)
    symbol = symbol.upper()
    if symbol in set(reader.universe()):
        rows = (reader.event_rows([symbol]), reader.restriction_rows([symbol]))
        return _gates(
            reader, symbol, expected_bar_day(as_of), reader.action_days(), rows, as_of.astimezone(IST).date()
        )
    if symbol in _followed(db, reader):
        reason = _listing_reason(db, {symbol})[symbol]
        return StockEligibility(symbol=symbol, reasons=(reason,), details=(REASON_TEXT[reason],))
    return None
