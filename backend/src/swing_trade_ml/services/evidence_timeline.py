"""V2-M02-T05 F1: one stock's dated evidence as ONE list, in time order.

A pure composition: every event comes from `stock_intelligence.detail` (the research record, score and Brain
history lists it already builds, with its owner and member rules), the stock's symbol history, and, only
when a cutoff is given, the later revisions of a day's score. No write, no clock (the caller passes `now`),
nothing scored, decided or filled in. A time that was not stored is left empty and said so, never guessed.

"Today's view" is what was known at `now`: it is read with `now` as the written-by cutoff, so the Brain
lines are only ever the finished live nightly runs of the asked book.
"""

from __future__ import annotations

from datetime import date, datetime
from itertools import pairwise
from typing import Any

from sqlalchemy.orm import Session

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.services import stock_intelligence as si
from swing_trade_ml.services.identity import intelligence_reads, ledger

NO_TIME = "time written: not in this read"


def _event(
    session_date: date,
    known_at: datetime | None,
    kind: str,
    horizon_days: int | None,
    source: str,
    trace: dict[str, Any],
    text: str,
) -> dict[str, Any]:
    return {
        "session_date": session_date,
        "known_at": known_at,
        "kind": kind,
        "horizon_days": horizon_days,
        "source": source,
        "trace": trace,
        "text": text if known_at is not None else f"{text} ({NO_TIME})",
    }


def _from_item(item: dict[str, Any], kind: str, text: str) -> dict[str, Any]:
    """An event from one `detail` list item (or a score-ledger item of the same shape)."""
    trace = dict(item["provenance"])
    return _event(
        item["session_date"],
        trace.pop("scored_at", None),
        kind,
        item["horizon_days"],
        item["source"],
        trace,
        text,
    )


def _record_text(item: dict[str, Any]) -> str:
    text = f"{item['horizon_days']}-day research record"
    if item["decision"] is not None:  # `detail` leaves it out for a reader who may not see it
        text += f": {item['decision']}"
    state = item.get("lifecycle", {}).get("state")
    return text if state is None else f"{text}, state now {state}"


def _score_text(item: dict[str, Any], kind: str) -> str:
    value = item["status"] if item["score"] is None else f"{item['score']:.4f}"
    what = "score corrected to" if kind == "score_corrected" else "score"
    return f"{item['horizon_days']}-day {what} {value} ({item['ledger_source']}, revision {item['revision']})"


def _brain_text(item: dict[str, Any]) -> str:
    score = "no score" if item["score"] is None else f"score {item['score']:.4f}"
    return f"{item['horizon_days']}-day Brain assessment: {item['word'] or item['state']}, {score}"


def _renames(db: Session, security_id: int, since: date, until: date) -> list[dict[str, Any]]:
    history = intelligence_reads.symbol_history(db, [security_id]).get(security_id, [])
    return [
        _event(
            start,
            None,
            "renamed",
            None,
            "symbol_history",
            {"from": old, "to": new},
            f"Renamed from {old} to {new}",
        )
        for (old, _, _), (new, start, _) in pairwise(history)
        if old != new and since <= start <= until
    ]


def _order(e: dict[str, Any]) -> tuple:
    at = e["known_at"]
    return (
        e["session_date"],
        at is None,
        at.timestamp() if at is not None else 0.0,
        e["source"],
        e["trace"].get("id", 0),
        e["trace"].get("to", ""),
    )


def timeline(
    db: Session,
    security_id: int,
    *,
    now: datetime,
    owner: bool,
    as_known_at: datetime | None = None,
    book: str = "paper",
    since: date | None = None,
    until: date | None = None,
) -> dict[str, Any] | None:
    """One stock's evidence events, oldest first; None when the stock is not known. `as_known_at` must carry a
    time zone. `owner` False is a member's view: `detail`'s member rules, so the 5-day line only and no Brain
    line."""
    ledger.aware_cutoff(as_known_at, "as_known_at")
    at = as_known_at or now
    found = si.detail(
        db,
        security_id,
        now=at,
        known_by=at,
        book=book,
        include_research=owner,
        since=since,
        until=until,
        limit=si.MAX_LIST_ITEMS,
    )
    if found is None:
        return None
    start, end = found["window"]["since"], found["window"]["until"]
    past = si._Evidence(db, set(), historical=True)  # a past view: nothing of today is read
    truncated = False
    events: list[dict[str, Any]] = []
    for horizon, block in found["horizons"].items():
        truncated = truncated or block["truncated"]
        events += [_from_item(i, "research_record", _record_text(i)) for i in block["record_history"]]
        events += [_from_item(i, "brain_assessment", _brain_text(i)) for i in block.get("brain_history", [])]
        scores = block["score_history"]  # the newest revision of each score
        if as_known_at is not None:  # every revision written by then, so a correction is its own event
            rows = ledger.history(
                db,
                security_id,
                view="all",
                horizon_days=int(horizon),
                since=start,
                until=end,
                written_by=as_known_at,
            )
            rows = si._visible_scores(rows, owner)  # as in `detail`: Brain scores are owner-only
            truncated = truncated or len(rows) > si.MAX_LIST_ITEMS
            scores = [si._ledger_item(r, past, end) for r in rows[-si.MAX_LIST_ITEMS :]]
        for item in scores:
            kind = "score_corrected" if as_known_at is not None and item["revision"] > 1 else "score"
            events.append(_from_item(item, kind, _score_text(item, kind)))
    # a rename effective on the day asked about is after the last closed session, so up to that day, and never
    # past it: a later `until` must not show a rename that takes effect after the cutoff
    today = at.astimezone(IST).date()
    events += _renames(db, security_id, start, today if until is None else min(until, today))
    return {
        "security_id": security_id,
        "symbol": found["identity"]["symbol"],
        "basis": "today's view"
        if as_known_at is None
        else f"as known at {as_known_at.astimezone(IST).isoformat()}",
        "book": book,
        "audience": found["audience"],
        "window": {"since": start, "until": end},
        "truncated": truncated,
        "events": sorted(events, key=_order),
    }
