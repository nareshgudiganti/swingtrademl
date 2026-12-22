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


UNKNOWN_SPLIT_NOTE = {"state": "unknown", "ex_date": None, "ratio": None, "sessions_left": None, "text": None}
_SPLIT_STATE = {"not_adjusted": "unadjusted_split", "no_open_split": "ok"}


def split_note_from_block(block: dict[str, Any] | None) -> dict[str, Any]:
    """The data checks' split note, derived from the profile's own corporate-actions block (#860), so the two can
    never disagree: one read, one wording. Display only (#464 step 0).

    state: "unadjusted_split" (a recorded split or bonus whose step is still raw in the stored prices and inside
    the longest input window) | "ok" (none is in that state) | "unknown" (the block could not say: no symbol, or the
    read failed). Unknown is never shown as ok. `text` is the block's own sentence."""
    status = (block or {}).get("price_history_status")
    state = _SPLIT_STATE.get(status or "", "unknown")
    if state != "unadjusted_split":
        return {**UNKNOWN_SPLIT_NOTE, "state": state}
    flags = (block or {}).get("price_history_flags") or []
    if not flags:  # a status that names a flag the block does not carry: say nothing definite
        return dict(UNKNOWN_SPLIT_NOTE)
    f = max(flags, key=lambda x: x["ex_date"])  # the most recent open split or bonus
    return {
        "state": state,
        "ex_date": f["ex_date"],
        "ratio": f.get("ratio_label"),
        "sessions_left": f.get("sessions_left_in_window"),
        "text": f.get("text"),
    }


def score_gap_for(db: Session, symbol: str | None, session: date) -> dict[str, str] | None:
    """Why the stock has no stored 5-day score, as of the profile's own session (V2-M01-T05 slice 1). Owner only.

    Reuses `no_score_reason`: a reason is named only when the stored bars prove it (no bar, too little history),
    else `unknown`, with a stale newest bar as an `observed` note and never as the cause. `model_active=None`: the
    registry is read as of now and cannot speak for a past session, so this never claims "no active model". Bars
    are read up to the end of the session only (no look-ahead). None when it could not be read: not available."""
    if not symbol:
        return None
    try:
        from swing_trade_ml.services import no_score_reason as nsr

        moment = _moment(session)
        with db.begin_nested():
            count, newest = nsr.bar_facts(db, [symbol], moment).get(symbol.upper(), (0, None))
        return nsr.code_from_bars(count, newest, moment, model_active=None)
    except Exception as exc:  # noqa: BLE001 - a display part must never break the profile
        log.warning("stock_data_checks.score_gap_unavailable", error_kind=type(exc).__name__)
        return None


def corrections_for(db: Session, symbol: str | None, session: date, now: datetime) -> dict[str, Any] | None:
    """Whether a stored price bar of this stock was CHANGED after we stored it (V2-M01-T05 slice 2). Owner only.

    One price source, so the honest "conflict" is a change over time, recorded in `candle_corrections`. Shown for the
    last 20 trading sessions up to the profile's session, and only changes recorded by the request time (`now`): a
    later change never appears. `none_on_record` means none is on record (rows exist only since the table was added),
    never "none ever". None when it could not be read: not available, and the profile survives."""
    if not symbol:
        return None
    try:
        from swing_trade_ml.services import admin_candle_log as acl

        with db.begin_nested():
            found = acl.stock_corrections(db, symbol, session_day=session, known_by=now)
        items = [{k: v for k, v in r.items() if k not in ("id", "symbol")} for r in found["rows"][:3]]
        if not found["count"]:
            return {"state": "none_on_record", "count": 0}
        return {"state": "changed", "count": found["count"], "newest": items[0] if items else None, "items": items}
    except Exception as exc:  # noqa: BLE001 - a display part must never break the profile
        log.warning("stock_data_checks.corrections_unavailable", error_kind=type(exc).__name__)
        return None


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
    """{session, data_quality, eligibility, split_note}: each part None when it could not be read (nothing is
    guessed). The split note starts "unknown"; the profile fills it from its corporate-actions block."""
    out: dict[str, Any] = {
        "session": session.isoformat(),
        "data_quality": None,
        "eligibility": None,
        "split_note": dict(UNKNOWN_SPLIT_NOTE),
    }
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
