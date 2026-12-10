# ruff: noqa: E501 (long explanatory lines)
"""Two read-only data checks shown on the owner's stock profile (item 7): how trustworthy the stock's price data
is, split into named parts (#771), and whether the brain would consider the stock for a new idea (#770).

Both are worked out as of the SAME session as the profile (its last closed trading day, at the end of that day),
so the numbers and the words describe one moment. Display only: nothing here decides a trade, and the brain does
not call this (its own modules still decide). Each part is built on its own; a part that cannot be read is
`None` and the screen says "not available", never a guess and never "fine".
"""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

from sqlalchemy.orm import Session

from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.core.market_session import IST

log = get_logger(__name__)

NOT_FOLLOWED_TEXT = (
    "It is not on the watchlist or on any strategy's scan list for that day, so the brain does not look at it."
)


def _moment(session: date) -> datetime:
    return datetime.combine(session, time(18, 30), tzinfo=IST)


def _quality(db: Session, symbol: str, moment: datetime) -> dict[str, Any] | None:
    from swing_trade_ml.brain.reader import DatedReader
    from swing_trade_ml.services import data_quality_breakdown as dq

    return dq.breakdown_at(DatedReader(db, as_of=moment, live=False), symbol, moment).as_dict()


def _eligibility(db: Session, symbol: str, moment: datetime) -> dict[str, Any]:
    from swing_trade_ml.services import universe_eligibility as ue

    found = ue.stock_eligibility(db, moment, symbol, live=False)
    if found is None:
        return {"status": "not_followed", "reasons": [], "details": [NOT_FOLLOWED_TEXT]}
    return {
        "status": "eligible" if found.eligible else "not_eligible",
        "reasons": [{"code": str(r), "text": ue.REASON_TEXT[r]} for r in found.reasons],
        "details": list(found.details),
    }


def checks_for(db: Session, symbol: str | None, session: date) -> dict[str, Any]:
    """{session, data_quality, eligibility}: each part None when it could not be read (nothing is guessed)."""
    out: dict[str, Any] = {"session": session.isoformat(), "data_quality": None, "eligibility": None}
    if not symbol:
        return out
    moment = _moment(session)
    for key, fn in (("data_quality", _quality), ("eligibility", _eligibility)):
        try:
            with db.begin_nested():
                out[key] = fn(db, symbol.upper(), moment)
        except Exception as exc:  # noqa: BLE001 - a display part must never break the profile
            log.warning("stock_data_checks.part_unavailable", part=key, error_kind=type(exc).__name__)
    return out
