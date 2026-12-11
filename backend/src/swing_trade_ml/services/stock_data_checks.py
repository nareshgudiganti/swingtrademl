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

NOT_FOLLOWED_TEXT = "It is not on the watchlist or on any strategy's scan list for that day, so the brain does not look at it."


def _moment(session: date) -> datetime:
    return datetime.combine(session, time(18, 30), tzinfo=IST)


def _quality(db: Session, symbol: str, moment: datetime) -> dict[str, Any] | None:
    from swing_trade_ml.brain.reader import DatedReader
    from swing_trade_ml.services import data_quality_breakdown as dq

    found = dq.breakdown_at(DatedReader(db, as_of=moment, live=False), symbol, moment)
    if found.no_bars:
        # No price bar at all is a missing read, never a score of 0 (a stale stock still has its real score).
        return None
    return found.as_dict()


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


def _split_note(db: Session, symbol: str, moment: datetime) -> dict[str, Any]:
    """Whether the stored price history still carries a split or bonus step nobody adjusted for (#464 Part A
    detector, read only). Display only: nothing here changes a score, a decision or an order.

    state: "unadjusted_split" (a recorded split or bonus whose step is still in the stored prices and inside the
    longest input window: recent score changes around it may not be real) | "ok" (no recorded split or bonus is
    in that state) | "unknown" (one was recorded but could not be checked: no prices on both sides, or the move
    does not match the ratio). A read that fails is "unknown" too, never "ok"."""
    from swing_trade_ml.services import split_adjustment as sa

    findings = sa.find_split_steps(db, moment.astimezone(IST).date(), symbol_only=symbol)
    live = [f for f in findings if f.status == sa.UNADJUSTED and f.in_window]
    if live:
        f = max(live, key=lambda x: x.ex_date)
        return {
            "state": "unadjusted_split",
            "ex_date": f.ex_date.isoformat(),
            "ratio": f.ratio.label,
            "sessions_left": f.sessions_left,
            "text": f.message,
        }
    if any(f.status in (sa.UNCLEAR, sa.NO_PRICES) for f in findings):
        return {"state": "unknown", "ex_date": None, "ratio": None, "sessions_left": None, "text": None}
    return {"state": "ok", "ex_date": None, "ratio": None, "sessions_left": None, "text": None}


UNKNOWN_SPLIT_NOTE = {"state": "unknown", "ex_date": None, "ratio": None, "sessions_left": None, "text": None}
NOT_COVERED = "not_covered"


def member_view(checks: dict[str, Any]) -> dict[str, Any]:
    """The member version (D16): only the named parts, the one-word eligibility result and, when a rule fails, its plain reason, built from a fixed list
    of fields. No raw `details[]`, and a stock the brain does not scan is "not covered", with no
    hint of how stocks are chosen."""
    q = checks.get("data_quality")
    e = checks.get("eligibility")
    out: dict[str, Any] = {
        "session": checks.get("session"),
        "audience": "member",
        "data_quality": None,
        "eligibility": None,
        "split_note": checks.get("split_note"),
    }
    if q:
        out["data_quality"] = {
            "symbol": q.get("symbol"),
            "as_of": q.get("as_of"),
            "score": q.get("score"),
            "fresh": q.get("fresh"),
            "last_bar_date": q.get("last_bar_date"),
            "components": [
                {"name": c.get("name"), "score": c.get("score"), "ok": c.get("ok")}
                for c in q.get("components", [])
            ],
        }
    if e:
        status = NOT_COVERED if e.get("status") == "not_followed" else e.get("status")
        out["eligibility"] = {"status": status}
        if status == "not_eligible":  # data is there but a rule fails: the plain reason, not the raw details
            out["eligibility"]["reasons"] = [
                {"code": r.get("code"), "text": r.get("text")} for r in e.get("reasons", [])
            ]
    return out


def checks_for(db: Session, symbol: str | None, session: date) -> dict[str, Any]:
    """{session, data_quality, eligibility, split_note}: each part None (the split note: "unknown") when it
    could not be read (nothing is guessed, and a failed read is never "ok")."""
    out: dict[str, Any] = {
        "session": session.isoformat(),
        "data_quality": None,
        "eligibility": None,
        "split_note": dict(UNKNOWN_SPLIT_NOTE),
    }
    if not symbol:
        return out
    moment = _moment(session)
    for key, fn in (("data_quality", _quality), ("eligibility", _eligibility), ("split_note", _split_note)):
        try:
            with db.begin_nested():
                out[key] = fn(db, symbol.upper(), moment)
        except Exception as exc:  # noqa: BLE001 - a display part must never break the profile
            log.warning("stock_data_checks.part_unavailable", part=key, error_kind=type(exc).__name__)
    return out
