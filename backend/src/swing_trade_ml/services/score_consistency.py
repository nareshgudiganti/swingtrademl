"""INT-06: does one stock's score on one session agree across the ledger, the score line and the headline?

For a stock (`security_id`), one session and one horizon, the same score is read in three places:

* the ledger row: the newest revision in `score_ledger` for that session and horizon;
* the trail point: the day's point on the score line (`brain_score_trail.brain_trail`, the Brain's own line);
* the headline: what the owner's stock-intelligence read shows as the latest value (the Brain's per-horizon
  assessment, and the research record's latest score).

This module only LISTS disagreements. It never repairs a row and never writes; nothing in the brain, the risk
gate or an order path reads it. A mismatch is a finding for a person (or a nightly alert), not something to
auto-fix: the ledger is append-only on purpose.

The headline moves on every session, so it is compared only when its own session is the one asked about;
otherwise the check is listed as skipped, never as a pass or a failure.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainDecision
from swing_trade_ml.db.models.market import Candle, CandleArrival, CandleCorrection
from swing_trade_ml.services import source_freshness, stock_intelligence
from swing_trade_ml.services.brain_score_trail import brain_trail
from swing_trade_ml.services.identity import intelligence_reads, ledger

TOLERANCE = 1e-9
TRAIL_DAYS = 90

# Mismatch kinds, so a caller can count or alert on them.
VALUE_DIFFERS = "value_differs"
MISSING_TRAIL_POINT = "missing_trail_point"
MISSING_HEADLINE_LEDGER_ROW = "missing_ledger_row_for_headline"
# V2-M02-T04 D1: two stored revisions of the same ledger key disagree (a later correction changed the score).
REVISIONS_DIFFER = "revisions_differ"

# Evidence states (the words of `source_freshness`: stale, unavailable) plus the two a single row needs.
PRESENT = "present"
MISSING = "missing"
STALE = source_freshness.STALE
UNAVAILABLE = source_freshness.UNAVAILABLE
EVIDENCE_HORIZONS = (5, 10, 15)


@dataclass(frozen=True, slots=True)
class Mismatch:
    kind: str
    between: str  # which two places disagree, e.g. "ledger_vs_trail"
    horizon_days: int | None
    ledger_score: float | None
    other_score: float | None
    detail: str


@dataclass(frozen=True, slots=True)
class ScoreConsistency:
    security_id: int
    session_date: date
    horizon_days: int | None
    checked: tuple[str, ...]  # comparisons that were made
    skipped: tuple[str, ...]  # comparisons that could not be made, each with its reason
    mismatches: tuple[Mismatch, ...]

    @property
    def consistent(self) -> bool:
        return not self.mismatches


def _differs(a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return (a is None) != (b is None)
    return abs(a - b) > TOLERANCE


def _symbol_on(db: Session, security_id: int, day: date) -> str | None:
    from swing_trade_ml.services import identity

    ref = identity.get_ref(db, security_id, on_date=day)
    return ref.symbol if ref is not None else None


def _brain_row(
    db: Session,
    security_id: int,
    session_date: date,
    horizon_days: int | None,
    symbol: str | None,
    known_by: datetime | None,
):
    """The newest brain ledger row for the session and horizon, kept only when it is the idea's own score
    (the horizon its run's decision recorded), because the score line holds that one score per day."""
    rows = ledger.history(
        db,
        security_id,
        view="latest",
        horizon_days=horizon_days,
        source="brain",
        since=session_date,
        until=session_date,
        written_by=known_by,
    )
    rows = [r for r in rows if r.horizon_days == horizon_days]
    if not rows or symbol is None:
        return rows[-1] if rows else None
    row = max(rows, key=lambda r: r.id)
    decision = db.scalar(
        select(BrainDecision).where(
            BrainDecision.run_id == row.run_ref, BrainDecision.symbol == symbol, BrainDecision.kind == "idea"
        )
    )
    if decision is not None and decision.prediction_horizon_days != horizon_days:
        return None  # another horizon's score is not what the line shows
    return row


def check_stock_session(
    db: Session,
    security_id: int,
    session_date: date,
    horizon_days: int | None,
    *,
    now: datetime,
    known_by: datetime | None = None,
) -> ScoreConsistency:
    """Compare ledger row, trail point and headline for one stock, session and horizon. Read only.
    `known_by`: the ledger rows and the score line are read as they stood then (None: everything stored now).
    The headline is always as of `now`."""
    checked: list[str] = []
    skipped: list[str] = []
    found: list[Mismatch] = []
    symbol = _symbol_on(db, security_id, session_date)

    # --- Brain line: ledger row = trail point = Brain headline
    brain_row = _brain_row(db, security_id, session_date, horizon_days, symbol, known_by)
    if brain_row is None:
        skipped.append("brain: no brain ledger row for this session and horizon")
    else:
        if symbol is None:
            skipped.append("ledger_vs_trail: the stock had no symbol on that session")
        else:
            checked.append("ledger_vs_trail")
            point = next(
                (
                    p
                    for p in brain_trail(db, symbol, limit=TRAIL_DAYS, as_known_at=known_by)
                    if p["date"] == session_date.isoformat()
                ),
                None,
            )
            if point is None:
                found.append(
                    Mismatch(
                        MISSING_TRAIL_POINT,
                        "ledger_vs_trail",
                        horizon_days,
                        brain_row.score,
                        None,
                        f"ledger has a brain score for {session_date}; the score line has no point that day",
                    )
                )
            elif _differs(brain_row.score, point["score"]):
                found.append(
                    Mismatch(
                        VALUE_DIFFERS,
                        "ledger_vs_trail",
                        horizon_days,
                        brain_row.score,
                        point["score"],
                        f"ledger {brain_row.score} but the score line shows {point['score']}",
                    )
                )
        if horizon_days is None:
            skipped.append("ledger_vs_headline: the brain row has no horizon")
        else:
            block = _headline_block(db, security_id, horizon_days, now)
            brain = (block or {}).get("brain_latest")
            if brain is None or brain["session_date"] != session_date:
                skipped.append("ledger_vs_brain_headline: the headline is for another session")
            else:
                checked.append("ledger_vs_brain_headline")
                if _differs(brain_row.score, brain["score"]):
                    found.append(
                        Mismatch(
                            VALUE_DIFFERS,
                            "ledger_vs_brain_headline",
                            horizon_days,
                            brain_row.score,
                            brain["score"],
                            f"ledger {brain_row.score} but the stock read shows {brain['score']}",
                        )
                    )

    # --- Record line: ledger row = research record headline
    if horizon_days is None:
        skipped.append("record: no horizon given")
    else:
        block = _headline_block(db, security_id, horizon_days, now)
        latest = (block or {}).get("latest")
        if latest is None or latest["session_date"] != session_date:
            skipped.append("ledger_vs_record_headline: the headline is for another session")
        else:
            checked.append("ledger_vs_record_headline")
            model = latest.get("model") or {}
            rows = [
                r
                for r in ledger.history(
                    db,
                    security_id,
                    view="latest",
                    horizon_days=horizon_days,
                    since=session_date,
                    until=session_date,
                    written_by=known_by,
                )
                if r.source != "brain"
                and (r.model_name, r.model_version) == (model.get("name"), model.get("version"))
            ]
            if not rows:
                found.append(
                    Mismatch(
                        MISSING_HEADLINE_LEDGER_ROW,
                        "ledger_vs_record_headline",
                        horizon_days,
                        None,
                        latest["score"],
                        f"the stock read shows {latest['score']} but the ledger has no such row",
                    )
                )
            elif _differs(max(rows, key=lambda r: r.id).score, latest["score"]):
                row = max(rows, key=lambda r: r.id)
                found.append(
                    Mismatch(
                        VALUE_DIFFERS,
                        "ledger_vs_record_headline",
                        horizon_days,
                        row.score,
                        latest["score"],
                        f"ledger {row.score} but the stock read shows {latest['score']}",
                    )
                )
    return ScoreConsistency(
        security_id, session_date, horizon_days, tuple(checked), tuple(skipped), tuple(found)
    )


def _headline_block(db: Session, security_id: int, horizon_days: int, now: datetime) -> dict[str, Any] | None:
    detail = stock_intelligence.detail(
        db, security_id, now=now, include_research=True, horizons=[horizon_days], limit=1, known_by=now
    )
    return None if detail is None else detail["horizons"].get(str(horizon_days))


# ------------------------------------------------------------------------------------------------------------
# V2-M02-T04 D1: one evidence-completeness report for one stock and session. Descriptive only: it says which
# stored sources hold a row for that session, where each row came from and when it was written, and which
# stored records disagree. It never fills a gap, never turns a missing row into a number, and nothing decides
# from it.
# ------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EvidenceSource:
    source: str  # ledger | brain_decision | horizon_record | daily_bar | watchlist_snapshot
    state: str  # present | missing | stale | unavailable
    as_of: datetime | None  # the newest write/arrival time among the traced rows; None = not recorded
    detail: str
    trace: tuple[dict[str, Any], ...]  # one entry per stored row: table, key, time, time_kind


@dataclass(frozen=True, slots=True)
class EvidenceReport:
    security_id: int
    session_date: date
    horizon_days: int | None
    as_known_at: datetime | None
    basis: str  # says plainly whether the report is point-in-time or today's view
    sources: tuple[EvidenceSource, ...]
    contradictions: tuple[Mismatch, ...]
    skipped_comparisons: tuple[str, ...]  # each with its reason; never shown as a pass


def _newest(times: list[datetime | None]) -> datetime | None:
    known = [t for t in times if t is not None]
    return max(known) if known else None


def _ledger_source(db: Session, security_id: int, day: date, horizon_days, at) -> EvidenceSource:
    rows = ledger.history(
        db, security_id, view="latest", horizon_days=horizon_days, since=day, until=day, written_by=at
    )
    trace = tuple(
        {
            "table": "score_ledger",
            "key": r.id,
            "time": r.scored_at,
            "time_kind": "written_at",
            "source": r.source,
            "horizon_days": r.horizon_days,
            "revision": r.revision,
            "status": r.status,
        }
        for r in rows
    )
    as_of = _newest([r.scored_at for r in rows])
    if any(r.status == "scored" for r in rows):
        return EvidenceSource(
            "ledger", PRESENT, as_of, "A scored ledger row is stored for this session.", trace
        )
    if any(r.status in ("stale", "late") for r in rows):
        return EvidenceSource("ledger", STALE, as_of, "The ledger holds only a stale or late row.", trace)
    if rows:
        seen = ", ".join(sorted({r.status for r in rows}))
        return EvidenceSource(
            "ledger", MISSING, as_of, f"The ledger recorded no score (status: {seen}).", trace
        )
    return EvidenceSource("ledger", MISSING, None, "Not recorded: no ledger row for this session.", ())


def _decision_source(db: Session, security_id: int, day: date, horizon_days, at, book) -> EvidenceSource:
    horizons = [horizon_days] if horizon_days is not None else list(EVIDENCE_HORIZONS)
    rows = intelligence_reads.brain_assessments(
        db, [security_id], horizons, since=day, until=day, known_by=at, book=book
    )
    trace = tuple(
        {
            "table": intelligence_reads.BRAIN_DECISION_TABLE,
            "key": r.decision_id,
            "time": r.run_as_of,
            "time_kind": "run_as_of",
            "run_id": r.run_id,
            "horizon_days": r.horizon_days,
            "state": r.state,
        }
        for r in rows
    )
    if not rows:
        return EvidenceSource(
            "brain_decision", MISSING, None, "Not recorded: no Brain decision for this session.", ()
        )
    return EvidenceSource(
        "brain_decision", PRESENT, _newest([r.run_as_of for r in rows]), "A Brain decision is stored.", trace
    )


def _record_source(db: Session, security_id: int, day: date, horizon_days, at) -> EvidenceSource:
    # Read through the one stock intelligence read: the research records have their own door, and this module
    # is not one of its callers. `now` is the midnight after `day`, so the one-session window is that day
    # whatever the clock says; `known_by` limits the rows to those written by the asked time.
    detail = stock_intelligence.detail(
        db,
        security_id,
        now=datetime.combine(day + timedelta(days=1), time(), tzinfo=IST),
        include_research=True,
        horizons=None if horizon_days is None else [horizon_days],
        until=day,
        days=1,
        limit=stock_intelligence.MAX_LIST_ITEMS,
        known_by=at,
    )
    blocks = () if detail is None else detail["horizons"].values()
    rows = sorted(
        (i for b in blocks for i in b["record_history"] if i["session_date"] == day),
        key=lambda i: i["provenance"]["id"],
    )
    if not rows:
        return EvidenceSource(
            "horizon_record", MISSING, None, "Not recorded: no horizon record for this session.", ()
        )
    trace = tuple(
        {
            "table": r["provenance"]["table"],
            "key": r["provenance"]["id"],
            "time": r["provenance"]["scored_at"],
            "time_kind": "written_at",
            "horizon_days": r["horizon_days"],
            "revision": r["revision"],
        }
        for r in rows
    )
    return EvidenceSource(
        "horizon_record",
        PRESENT,
        _newest([t["time"] for t in trace]),
        "A horizon record is stored.",
        trace,
    )


def _bar_held(
    db: Session, instrument_id: int, ts: datetime, at: datetime | None
) -> tuple[bool, datetime | None]:
    """Was this daily bar held (at `at`), and when did it first reach us? Presence only, never a value. A bar
    that arrived after `at` was not held. With no arrival row, only a logged correction proves it was held."""
    key = (instrument_id, "day", ts)
    received = db.scalar(
        select(CandleArrival.received_at).where(
            CandleArrival.instrument_id == instrument_id,
            CandleArrival.interval == "day",
            CandleArrival.ts == ts,
        )
    )
    if at is None:
        return db.get(Candle, key) is not None, received
    if received is not None:
        if received > at:
            return False, received
        if db.get(Candle, key) is not None:
            return True, received
    corrected = db.scalar(
        select(CandleCorrection.id)
        .where(
            CandleCorrection.instrument_id == instrument_id,
            CandleCorrection.interval == "day",
            CandleCorrection.ts == ts,
        )
        .limit(1)
    )
    return corrected is not None, received


def _bar_source(db: Session, security_id: int, day: date, at: datetime | None) -> EvidenceSource:
    ids = intelligence_reads.instrument_ids_for(db, [security_id]).get(security_id, [])
    if not ids:
        return EvidenceSource(
            "daily_bar", UNAVAILABLE, None, "No price instrument is linked to this stock.", ()
        )
    ts = datetime.combine(day, time(), tzinfo=IST).astimezone(UTC)  # a daily bar is stamped IST midnight
    found: list[tuple[int, datetime | None]] = []
    for iid in ids:
        held, received = _bar_held(db, iid, ts, at)
        if held:
            found.append((iid, received))
    if found:
        trace = tuple(
            {
                "table": "candles",
                "key": f"{iid}/day/{ts.isoformat()}",
                "time": rec,
                "time_kind": "received_at",
            }
            for iid, rec in found
        )
        return EvidenceSource(
            "daily_bar", PRESENT, _newest([r for _, r in found]), "The day's price bar is stored.", trace
        )
    earlier = select(Candle.ts).where(Candle.instrument_id.in_(ids), Candle.interval == "day", Candle.ts < ts)
    if at is not None:  # only a bar known by then; an arrival not recorded is not evidence it was known
        earlier = earlier.join(
            CandleArrival,
            (CandleArrival.instrument_id == Candle.instrument_id)
            & (CandleArrival.interval == Candle.interval)
            & (CandleArrival.ts == Candle.ts),
        ).where(CandleArrival.received_at <= at)
    newest = db.scalar(earlier.order_by(Candle.ts.desc()).limit(1))
    latest_day = newest.astimezone(IST).date() if newest else None
    if source_freshness.classify_dated(latest_day, day, day) == STALE:
        return EvidenceSource(
            "daily_bar",
            STALE,
            None,
            f"No price bar for this session; the newest earlier bar is {latest_day}.",
            (),
        )
    return EvidenceSource("daily_bar", MISSING, None, "Not recorded: no price bar for this stock.", ())


def _snapshot_source(db: Session, security_id: int, day: date) -> EvidenceSource:
    symbol = _symbol_on(db, security_id, day)
    if symbol is None:
        return EvidenceSource(
            "watchlist_snapshot", UNAVAILABLE, None, "The stock had no symbol on that session.", ()
        )
    from swing_trade_ml.services.watchlist_snapshots import snapshot_date_on, watchlist_as_of

    snap_day = snapshot_date_on(db, day)
    if snap_day is None:
        return EvidenceSource(
            "watchlist_snapshot",
            MISSING,
            None,
            "Not recorded: no watchlist snapshot on or before the day.",
            (),
        )
    held = symbol in watchlist_as_of(db, day)
    # The table keeps the snapshot's day, not a write time: say so rather than invent one.
    trace = (
        {
            "table": "watchlist_snapshots",
            "key": snap_day.isoformat(),
            "time": None,
            "time_kind": "snapshot_date_only (write time not recorded)",
            "symbol": symbol,
            "stock_in_snapshot": held,
        },
    )
    if source_freshness.classify_dated(snap_day, day, day) == STALE:
        return EvidenceSource(
            "watchlist_snapshot",
            STALE,
            None,
            f"No snapshot for this day; the one used is from {snap_day}.",
            trace,
        )
    return EvidenceSource(
        "watchlist_snapshot", PRESENT, None, "The day's watchlist snapshot is stored.", trace
    )


def _revision_conflicts(db: Session, security_id: int, day: date, horizon_days, at) -> list[Mismatch]:
    groups: dict[tuple, list] = {}
    for r in ledger.history(
        db, security_id, view="all", horizon_days=horizon_days, since=day, until=day, written_by=at
    ):
        groups.setdefault((r.horizon_days, r.source, r.model_name, r.model_version), []).append(r)
    out: list[Mismatch] = []
    for (h, src, _name, _ver), rows in sorted(groups.items(), key=lambda kv: str(kv[0])):
        rows.sort(key=lambda r: r.revision)
        first, last = rows[0], rows[-1]
        if len(rows) > 1 and _differs(first.score, last.score):
            out.append(
                Mismatch(
                    REVISIONS_DIFFER,
                    "ledger_revisions",
                    h,
                    first.score,
                    last.score,
                    f"{src}: revision {first.revision} stored {first.score}; "
                    f"revision {last.revision} stored {last.score}",
                )
            )
    return out


def evidence_report(
    db: Session,
    security_id: int,
    session_date: date,
    horizon_days: int | None = None,
    *,
    as_known_at: datetime | None = None,
    book: str = "paper",
) -> EvidenceReport:
    """Which stored evidence exists for one stock and session, each row traced to its table, key and time, and
    which stored records disagree. Read only. With `as_known_at` (timezone-aware) every row is judged as it
    stood then (a row written later is `missing`); with none it is today's view and `basis` says so.
    `book` (default paper): only finished nightly runs of that book count as a decision; replay and why runs
    never do."""
    at = ledger.aware_cutoff(as_known_at, "as_known_at")
    sources = (
        _ledger_source(db, security_id, session_date, horizon_days, at),
        _decision_source(db, security_id, session_date, horizon_days, at, book),
        _record_source(db, security_id, session_date, horizon_days, at),
        _bar_source(db, security_id, session_date, at),
        _snapshot_source(db, security_id, session_date),
    )
    basis = (
        f"as known at {at.isoformat()}"
        if at is not None
        else "today's view of that session: rows written later are included"
    )
    check = check_stock_session(
        db, security_id, session_date, horizon_days, now=at or datetime.now(UTC), known_by=at
    )
    conflicts = (*check.mismatches, *_revision_conflicts(db, security_id, session_date, horizon_days, at))
    return EvidenceReport(
        security_id, session_date, horizon_days, at, basis, sources, tuple(conflicts), check.skipped
    )


__all__ = [
    "TOLERANCE",
    "EvidenceReport",
    "EvidenceSource",
    "Mismatch",
    "ScoreConsistency",
    "check_stock_session",
    "evidence_report",
]
