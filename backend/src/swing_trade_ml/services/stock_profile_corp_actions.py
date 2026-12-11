# ruff: noqa: E501 (long explanatory lines)
"""Corporate actions for one stock's profile (#390, INT-03 item 4; #464). Read only.

Lists the splits, bonuses, dividends and other actions known by the read time for this stock: the recent ones
(ex-date in the last ~6 months) and the upcoming ones (ex-date up to ~2 months ahead). Sources are the two stores
the system already has: the hand-entered `corporate_actions` rows and the NSE `upcoming_events` feed. A row counts
only if it was stored at or before the read time (no look-ahead). Dividends are listed only where someone entered
them: the NSE feed we store carries price-changing actions only, so "no dividend listed" is not "no dividend".

The price-history flag comes from the #464 helper (`adjusted_prices.load_adjusted_bars`, which uses the Part A
detector): a split or bonus whose price step is still raw in the stored candles and still inside the longest score
window (252 sessions) is flagged "price history not yet adjusted for a <kind> on <date>". Scores use the stored
(unadjusted) candles today, so that flag says the score inputs still carry the step. The helper's output is never
used for any score or price; this only reports. Writes nothing.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.db.models.corporate_actions import CorporateAction
from swing_trade_ml.db.models.feeds import UpcomingEvent
from swing_trade_ml.services import adjusted_prices
from swing_trade_ml.services.split_adjustment import UNADJUSTED, parse_event_ratio, ratio_from_action

log = get_logger(__name__)

RECENT_DAYS = 180
UPCOMING_DAYS = 60
NOT_ADJUSTED_NOTE = (
    "The stored prices still carry the drop from this action, so the scores built on them may be distorted "
    "until it leaves the score window. Nothing was changed."
)
DIVIDEND_NOTE = (
    "Dividends are listed only where one was entered by hand. The market feed we store does not carry dividends, "
    "so an empty list is not proof of none."
)
_KINDS = ("split", "bonus", "dividend", "rights", "demerger", "amalgamation", "consolidation")


def _kind_of_text(text: str) -> str:
    ratio = parse_event_ratio(text)
    if ratio is not None:
        return ratio.kind
    low = text.lower()
    return next((k for k in _KINDS if k in low), "other")


def _item(
    kind: str,
    ex: date,
    as_of: date,
    label: str | None,
    detail: str | None,
    source: str,
    verified: bool | None,
) -> dict[str, Any]:
    return {
        "kind": kind,
        "ex_date": ex.isoformat(),
        "when": "upcoming" if ex > as_of else "recent",
        "ratio_label": label,
        "detail": detail,
        "source": source,
        "verified": verified,
    }


def _items(db: Session, symbol: str, as_of: date, known_at: datetime) -> list[dict[str, Any]]:
    start, end = as_of - timedelta(days=RECENT_DAYS), as_of + timedelta(days=UPCOMING_DAYS)
    out: dict[tuple[str, date], dict[str, Any]] = {}
    for ev in db.execute(
        select(UpcomingEvent).where(
            UpcomingEvent.symbol == symbol,
            UpcomingEvent.kind == "corporate_action",
            UpcomingEvent.event_date >= start,
            UpcomingEvent.event_date <= end,
            UpcomingEvent.created_at <= known_at,
        )
    ).scalars():
        ratio = parse_event_ratio(ev.detail or "")
        kind = _kind_of_text(ev.detail or "")
        out[(kind, ev.event_date)] = _item(
            kind,
            ev.event_date,
            as_of,
            ratio.label if ratio else None,
            ev.detail or None,
            "upcoming_events",
            None,
        )
    for row in db.execute(  # a hand-entered record wins over the feed's text for the same action
        select(CorporateAction).where(
            CorporateAction.symbol == symbol,
            CorporateAction.ex_date >= start,
            CorporateAction.ex_date <= end,
            CorporateAction.created_at <= known_at,
        )
    ).scalars():
        ratio = ratio_from_action(row.kind, row.ratio_numerator, row.ratio_denominator)
        out[(row.kind, row.ex_date)] = _item(
            row.kind,
            row.ex_date,
            as_of,
            ratio.label if ratio else None,
            row.note,
            "corporate_actions",
            row.status == "VERIFIED",
        )
    return sorted(out.values(), key=lambda i: (i["ex_date"], i["kind"]))


def _flags(db: Session, symbol: str, as_of: date, known_at: datetime) -> list[dict[str, Any]]:
    history = adjusted_prices.load_adjusted_bars(db, symbol, as_of, known_at)
    flags = []
    for f in history.applied + history.skipped:
        if f.status != UNADJUSTED or not f.in_window:
            continue
        flags.append(
            {
                "kind": f.ratio.kind,
                "ex_date": f.ex_date.isoformat(),
                "ratio_label": f.ratio.label,
                "sessions_left_in_window": f.sessions_left,
                "text": f"Price history not yet adjusted for a {f.ratio.kind} on {f.ex_date.isoformat()}.",
                "note": NOT_ADJUSTED_NOTE,
            }
        )
    return sorted(flags, key=lambda x: x["ex_date"])


def block_for(db: Session, symbol: str | None, *, now: datetime, as_of: date) -> dict[str, Any]:
    """{status, items, price_history_flags, ...} for the stock, as of the read time `now` (`as_of` = last closed session)."""
    base: dict[str, Any] = {"as_of": as_of.isoformat(), "dividend_note": DIVIDEND_NOTE}
    if not symbol:
        return {
            **base,
            "status": "no_symbol",
            "items": [],
            "price_history_flags": [],
            "price_history_status": "unknown",
        }
    items = _items(db, symbol, as_of, now)
    try:
        with db.begin_nested():
            flags = _flags(db, symbol, as_of, now)
        price_status = "not_adjusted" if flags else "no_open_split"
    except Exception as exc:  # noqa: BLE001 - the list still stands; the flag is explicitly unknown
        log.warning("stock_profile_corp_actions.flag_unavailable", error_kind=type(exc).__name__)
        flags, price_status = [], "unknown"
    return {
        **base,
        "status": "listed" if items else "none_known",
        "items": items,
        "price_history_flags": flags,
        "price_history_status": price_status,
    }
