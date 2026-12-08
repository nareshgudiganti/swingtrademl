"""The data sources the brain checks for freshness, besides prices.

This is the connector contract from the build book, kept as small as it can
be: a source has a plain name and a way to ask "what is the newest day you
have, up to this moment?". Adding a new source (a licensed news feed, say)
means adding one entry here; no brain step changes. Fetching and storing stay
with v1's ingestion jobs.

Every source is bounded by the run date at construction (#259 g4): a connector that answers with a day
AFTER the day it was asked about breaks the contract, so that day is not trusted and reads as "no usable
day", like an empty feed. Caution only: it can make a feed look worse, never fresher. `connector_status`
says why in plain words.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.db.models.feeds import BlockDeal, DailyDelivery, InstitutionalFlow

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class FeedSource:
    name: str
    latest: Callable[[Session, date], date | None]  # newest day on or before the given day (bounded below)
    reported: Callable[[Session, date], date | None] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        raw = getattr(self.latest, "reported", self.latest)  # rebuilding from a bounded source: bound once
        name = self.name

        def bounded(db: Session, upto: date) -> date | None:
            day = raw(db, upto)
            if day is not None and day > upto:
                log.warning("connector.day_after_run_date", feed=name, reported=str(day), run_date=str(upto))
                return None
            return day

        bounded.reported = raw  # type: ignore[attr-defined]
        object.__setattr__(self, "reported", raw)
        object.__setattr__(self, "latest", bounded)


def _latest(column) -> Callable[[Session, date], date | None]:
    def query(db: Session, upto: date) -> date | None:
        return db.execute(select(func.max(column)).where(column <= upto)).scalar_one_or_none()

    return query


FEEDS: tuple[FeedSource, ...] = (
    FeedSource("delivery", _latest(DailyDelivery.trade_date)),
    FeedSource("bulk and block deals", _latest(BlockDeal.trade_date)),
    FeedSource("FII/DII flows", _latest(InstitutionalFlow.trade_date)),
)


def connector_status(db: Session, upto: date) -> list[dict]:
    """Latest day each side feed has data, up to ``upto`` (Service 1 #10 lite)."""
    out: list[dict] = []
    for feed in FEEDS:
        latest = feed.latest(db, upto)
        row: dict = {"name": feed.name, "latest": latest.isoformat() if latest else None}
        if latest is None:
            claimed = feed.reported(db, upto)
            if claimed is not None and claimed > upto:
                row["note"] = (
                    f"It reported {claimed:%d %b %Y}, after the run date ({upto:%d %b %Y}), "
                    "so that day is not trusted."
                )
        out.append(row)
    return out


def feed_readiness(db: Session, symbols: tuple[str, ...], upto: date) -> dict[str, str]:
    """Per-symbol READY / PARTIAL for brain health (prices assumed if in universe)."""
    feeds_ok = all(feed.latest(db, upto) is not None for feed in FEEDS)
    base = "READY" if feeds_ok else "PARTIAL"
    return dict.fromkeys(symbols, base)
