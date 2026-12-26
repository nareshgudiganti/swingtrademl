"""Fictional universe records for the V2-M01-T07 D2 rule: what makes a past session validated research."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from swing_trade_ml.db.models.market import WatchlistSnapshot
from swing_trade_ml.db.models.strategy_symbols import StrategySymbolSnapshot

IST = ZoneInfo("Asia/Kolkata")


def watchlist_record(db, day: date, symbol: str = "RVSTOCK") -> None:
    db.add(WatchlistSnapshot(snapshot_date=day, symbol=symbol))


def strategy_record(db, day: date, *, written: date | None = None) -> None:
    at = datetime.combine(written or day, time(17, 0), tzinfo=IST)
    db.add(StrategySymbolSnapshot(snapshot_date=day, strategies=[], recorded_at=at))


def cover(db, *days: date, symbols: tuple[str, ...] = ("RVSTOCK",)) -> None:
    """Both records for each day: same-session universe coverage. `symbols` is the watchlist of the day."""
    for day in days:
        for symbol in symbols:
            watchlist_record(db, day, symbol)
        strategy_record(db, day)
    db.flush()


def cover_range(db, first: date, last: date) -> None:
    cover(db, *[first + timedelta(days=n) for n in range((last - first).days + 1)])
