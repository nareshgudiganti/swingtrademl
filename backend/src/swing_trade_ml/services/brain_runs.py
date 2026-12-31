"""The one reading of "the Brain run that counts" (V3-D-03). Read only.

A run counts when it is a finished live nightly run of the book the caller names. The newest is the one
started last, as in trading. Its day is the Indian calendar day it was made for (`as_of`), never the day it
was started. Where no such run exists the answer is none: a nearby day, a replay or another kind of run never
stands in for it.

The trading files keep their own copy of this rule (strategies/brain.py `todays_run`, services/risk.py
`brain_banner`, brain_golive/approvals.py); tests/test_brain_runs.py proves that they agree with this one.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from sqlalchemy import Select, select, tuple_
from sqlalchemy.orm import Session

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainRun
from swing_trade_ml.services.identity.intelligence_reads import _ist_day, _not_yet_superseded, named_stocks
from swing_trade_ml.services.identity.ledger import aware_cutoff

NEWEST_FIRST = (BrainRun.started_at.desc(), BrainRun.id.desc())


def run_day(run: BrainRun) -> date:
    return run.as_of.astimezone(IST).date()


def _day_start(day: date) -> datetime:
    return datetime.combine(day, time(0, 0), tzinfo=IST)


def _counting(book: str, known_by: datetime | None = None) -> Select[tuple[BrainRun]]:
    """The runs that count, or with `known_by` those that counted then: finished by that time, and not yet
    replaced by a newer full night that had finished too."""
    query = select(BrainRun).where(BrainRun.kind == "nightly", BrainRun.live.is_(True), BrainRun.book == book)
    if known_by is None:
        return query.where(BrainRun.status == "done")
    aware_cutoff(known_by, "known_by")
    return query.where(
        BrainRun.status.in_(("done", "superseded")),
        BrainRun.finished_at <= known_by,
        _not_yet_superseded(known_by),
    )


def newest(db: Session, book: str) -> BrainRun | None:
    return db.scalars(_counting(book).order_by(*NEWEST_FIRST).limit(1)).first()


def newest_full(db: Session, book: str) -> BrainRun | None:
    """For health checks only: the newest run that counts and is not known to cover only chosen stocks. A run
    for one stock says nothing about the scheduled night. Scheduled runs store no request, so an unknown scope
    is kept."""
    query = _counting(book).where(~named_stocks(BrainRun))
    return db.scalars(query.order_by(*NEWEST_FIRST).limit(1)).first()


def newest_known_by(db: Session, book: str, at: datetime) -> BrainRun | None:
    """The newest run as it stood at the past time `at`."""
    return db.scalars(_counting(book, at).order_by(*NEWEST_FIRST).limit(1)).first()


def by_day(
    db: Session, start: date, end: date, book: str, *, known_by: datetime | None = None
) -> dict[date, BrainRun]:
    """The run of each day in [start, end], oldest day first; a day without a run is left out."""
    runs = db.scalars(
        _counting(book, known_by)
        .where(BrainRun.as_of >= _day_start(start), BrainRun.as_of < _day_start(end + timedelta(days=1)))
        .order_by(BrainRun.started_at, BrainRun.id)
    )
    latest = {run_day(r): r for r in runs}  # a later run of the same day replaces an earlier one
    return dict(sorted(latest.items()))


def for_day(db: Session, day: date, book: str) -> BrainRun | None:
    return by_day(db, day, day, book).get(day)


def previous(db: Session, run: BrainRun) -> BrainRun | None:
    """The run of the newest earlier day, in the same book: the night to compare `run` with."""
    return db.scalars(
        _counting(run.book)
        .where(BrainRun.as_of < _day_start(run_day(run)))
        .order_by(_ist_day(BrainRun.as_of).desc(), *NEWEST_FIRST)
        .limit(1)
    ).first()


def is_current(db: Session, run: BrainRun) -> bool:
    """A finished live run of any kind with no newer night in its book: a fresh "why" answer is current."""
    if not run.live or run.status != "done":
        return False
    newer = _counting(run.book).where(
        tuple_(BrainRun.started_at, BrainRun.id) > tuple_(run.started_at, run.id)
    )
    return db.scalars(newer.limit(1)).first() is None


def scope(run: BrainRun) -> str:
    """Was it a run of all stocks ("full") or of chosen ones ("named")? Read from the request a queued run
    stores; scheduled and command-line runs store none, so theirs is "unknown". A label only: it never changes
    which run counts."""
    request = run.request or {}
    if "symbols" not in request:
        return "unknown"
    symbols = request["symbols"]
    if not symbols:
        return "full"
    return "named" if isinstance(symbols, list) else "unknown"


def ref(run: BrainRun) -> dict:
    """What a screen is told about the run behind its figures."""
    return {
        "run_id": run.id,
        "run_day": run_day(run).isoformat(),
        "as_of": run.as_of,
        "book": run.book,
        "kind": run.kind,
        "scope": scope(run),
    }
