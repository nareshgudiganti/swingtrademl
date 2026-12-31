# ruff: noqa: E501 (long explanatory lines)
"""Bulk, read-only table reads for the stock intelligence read contract (#390 S4).

Docs: docs/architecture/STOCK-INTELLIGENCE-READ.md. Every function takes MANY stocks and answers with a fixed number
of SQL statements, so a screen that lists 200 stocks costs the same as one that lists 2. Nothing here writes, scores
or decides; a Brain assessment is only ever the row's own score (None stays None), and one horizon never stands in for
another.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import Integer, and_, case, cast, func, or_, select
from sqlalchemy.orm import Session, aliased

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import (
    BrainHorizonDecision,
    BrainHorizonExperience,
    BrainHorizonOutcome,
    BrainRun,
)
from swing_trade_ml.db.models.identity import Security, SecuritySymbol
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.services.identity import DEFAULT_EXCHANGE, SecurityRef

# Table names, kept here so the callers (which may not name these tables) can label where a Brain item came from.
BRAIN_DECISION_TABLE = "brain_horizon_decisions"
BRAIN_OUTCOME_TABLE = "brain_horizon_outcomes"
BRAIN_EXPERIENCE_TABLE = "brain_horizon_experience"


def refs_for(db: Session, security_ids: Iterable[int], on_date: date) -> dict[int, SecurityRef]:
    """`get_ref` for many stocks (two statements): the symbol each one carries on `on_date`."""
    ids = sorted(set(security_ids))
    if not ids:
        return {}
    securities = {s.id: s for s in db.scalars(select(Security).where(Security.id.in_(ids)))}
    symbols: dict[int, str] = {}
    for sid, symbol in db.execute(
        select(SecuritySymbol.security_id, SecuritySymbol.symbol)
        .where(
            SecuritySymbol.security_id.in_(ids),
            SecuritySymbol.exchange == DEFAULT_EXCHANGE,
            SecuritySymbol.valid_from <= on_date,
            (SecuritySymbol.valid_to.is_(None)) | (SecuritySymbol.valid_to >= on_date),
        )
        .order_by(SecuritySymbol.valid_from)  # the newest valid_from wins: it is written last
    ):
        symbols[sid] = symbol
    return {
        sid: SecurityRef(s.id, s.isin, s.name, DEFAULT_EXCHANGE, symbols.get(sid), s.status)
        for sid, s in securities.items()
    }


def symbol_history(
    db: Session, security_ids: Iterable[int], exchange: str = DEFAULT_EXCHANGE
) -> dict[int, list[tuple[str, date, date | None]]]:
    """Every symbol each stock has carried on `exchange`, as (symbol, valid_from, valid_to), oldest first. One
    statement; a stock with no symbol rows is absent. Read-only (the watchlist rename note, #476)."""
    ids = sorted(set(security_ids))
    if not ids:
        return {}
    out: dict[int, list[tuple[str, date, date | None]]] = {}
    for sid, symbol, valid_from, valid_to in db.execute(
        select(
            SecuritySymbol.security_id,
            SecuritySymbol.symbol,
            SecuritySymbol.valid_from,
            SecuritySymbol.valid_to,
        )
        .where(SecuritySymbol.security_id.in_(ids), SecuritySymbol.exchange == exchange)
        .order_by(SecuritySymbol.security_id, SecuritySymbol.valid_from)
    ):
        out.setdefault(sid, []).append((symbol, valid_from, valid_to))
    return out


def instrument_ids_for(db: Session, security_ids: Iterable[int]) -> dict[int, list[int]]:
    """security id -> its `instruments` rows: the stored link, else the symbol the stock carries (three statements
    at most). A stock with neither is absent from the answer."""
    ids = sorted(set(security_ids))
    out: dict[int, list[int]] = {}
    if not ids:
        return out
    for iid, sid in db.execute(
        select(Instrument.id, Instrument.security_id).where(Instrument.security_id.in_(ids))
    ):
        out.setdefault(sid, []).append(iid)
    unlinked = [s for s in ids if s not in out]
    if unlinked:
        names: dict[str, list[int]] = {}
        for sid, symbol in db.execute(
            select(SecuritySymbol.security_id, SecuritySymbol.symbol).where(
                SecuritySymbol.security_id.in_(unlinked), SecuritySymbol.exchange == DEFAULT_EXCHANGE
            )
        ):
            names.setdefault(symbol, []).append(sid)
        if names:
            for iid, symbol in db.execute(
                select(Instrument.id, Instrument.tradingsymbol).where(
                    Instrument.exchange == DEFAULT_EXCHANGE, Instrument.tradingsymbol.in_(list(names))
                )
            ):
                for sid in names[symbol]:
                    out.setdefault(sid, []).append(iid)
    return out


@dataclass(frozen=True)
class BrainAssessment:
    decision_id: int
    security_id: int
    session_date: date  # the session the run's decisions rest on (the Brain's own entry rule, as in S2)
    run_id: str
    run_as_of: datetime
    horizon_days: int
    state: str
    word: str | None
    score: float | None  # the decision's own score; None stays None
    score_source: str | None
    model_id: int | None
    model_name: str | None
    model_version: str | None
    policy_code: str | None
    target_pct: float | None
    stop_pct: float | None
    evidence_status: str | None  # the status stored beside the decision, never recomputed here
    outcome: dict[str, Any] | None  # the graded result in `brain_horizon_outcomes`, or None (not graded yet)


def _symbol_owners(db: Session, symbols: set[str]) -> dict[str, list[tuple[int, date, date | None]]]:
    owners: dict[str, list[tuple[int, date, date | None]]] = {}
    if symbols:
        for sid, symbol, v_from, v_to in db.execute(
            select(
                SecuritySymbol.security_id,
                SecuritySymbol.symbol,
                SecuritySymbol.valid_from,
                SecuritySymbol.valid_to,
            ).where(SecuritySymbol.exchange == DEFAULT_EXCHANGE, SecuritySymbol.symbol.in_(sorted(symbols)))
        ):
            owners.setdefault(symbol, []).append((sid, v_from, v_to))
    return owners


def _owner_on(owners: list[tuple[int, date, date | None]], day: date) -> int | None:
    """The security that carried the symbol on `day` (the newest valid_from, as `resolve` does)."""
    valid = [o for o in owners if o[1] <= day and (o[2] is None or o[2] >= day)]
    return max(valid, key=lambda o: o[1])[0] if valid else None


def ids_for_symbols(db: Session, symbols: Iterable[str], on_date: date) -> tuple[dict[str, int], list[str]]:
    """Screen symbols -> permanent ids as of `on_date`, in ONE statement (#390 S6). Same rule as `resolve`: the
    newest symbol row valid on the day. Returns (found, unresolved); a symbol is never guessed."""
    wanted = {s.strip().upper() for s in symbols if s and s.strip()}
    owners = _symbol_owners(db, wanted)
    found: dict[str, int] = {}
    for symbol in sorted(wanted):
        sid = _owner_on(owners.get(symbol, []), on_date)
        if sid is not None:
            found[symbol] = sid
    return found, sorted(wanted - set(found))


def _ist_day(column):
    return func.date(func.timezone("Asia/Kolkata", column))


def named_stocks(run):
    """SQL: the run's stored request names chosen stocks. A run without a stored request (scheduled, command line) is
    not "named": its scope is unknown."""
    symbols_json = run.request["symbols"]
    return case(
        (
            func.coalesce(func.jsonb_typeof(symbols_json), "null") == "array",
            func.jsonb_array_length(symbols_json) > 0,
        ),
        else_=False,
    )


def _not_yet_superseded(known_by: datetime):
    """V2-M02-T02 E1 follow-up m2: the run had not been superseded by `known_by`. A run still "done" now never was. A
    run "superseded" now was replaced when a newer full live nightly run of the same IST day and book finished
    (brain/service.py `_supersede_earlier`, at that run's store), so it still counts until such a run had finished."""
    newer = aliased(BrainRun)
    # A2 (review of #1160, M-1): service.py supersedes only on a FULL-list run. Scope is read from stored data only
    # (no migration): a queued run keeps `request["symbols"]` (an array = named stocks = partial; null or empty = a full
    # list, which replaces earlier runs whatever its size, as service.py does: Codex X1, 31 Dec); a run with no stored
    # request (CLI, scheduled job) counts as full only when its data manifest says it covered at least as many stocks as
    # the run it would replace. Named, smaller or unknown scope never supersedes: the older run then stays visible
    # (more rows, never future data).
    # m2 (review of #1162): an empty list is a FULL run in brain/service.py (`not symbols`): only a non-empty array is named.
    named = named_stocks(newer)
    # NULL (so not true) when no request is stored.
    stored_list = func.jsonb_typeof(newer.request["symbols"]).in_(("null", "array"))
    newer_count = cast(newer.context["data_manifest"]["universe_count"].astext, Integer)
    older_count = cast(BrainRun.context["data_manifest"]["universe_count"].astext, Integer)
    replaced_by_then = (
        select(newer.id)
        .where(
            newer.id != BrainRun.id,
            newer.book == BrainRun.book,
            newer.kind == "nightly",
            newer.live.is_(True),
            newer.status.in_(("done", "superseded")),
            ~named,
            # NULL (no manifest on either run) is not true: unknown scope never supersedes
            or_(stored_list, newer_count >= older_count),
            _ist_day(newer.as_of) == _ist_day(BrainRun.as_of),
            newer.finished_at > BrainRun.finished_at,
            newer.finished_at <= known_by,
        )
        .exists()
    )
    return or_(BrainRun.status == "done", ~replaced_by_then)


def brain_assessments(
    db: Session,
    security_ids: Iterable[int],
    horizons: Iterable[int],
    *,
    since: date,
    until: date,
    known_by: datetime | None = None,
    book: str | None = None,
) -> list[BrainAssessment]:
    """The Brain's per-horizon assessments of these stocks whose session is in [since, until], oldest first, with the
    graded outcome beside each one when it exists. Two or three statements whatever the number of stocks.

    V2-M02-T02 E1, both optional (None: today's behaviour). `known_by` limits WHEN: only runs finished by then count (a
    run still going, or with no recorded finish, is not known), and an outcome graded after it is left off (the
    assessment stays, with no outcome: never a guess). It does not limit WHICH runs: a replay or why run finished by
    then is still returned, so pass `book` for the finished live nightly runs of one book only (no replay, why,
    intraday or failed run, no other book). With both, a run is judged as it stood at `known_by`: one superseded later
    still counts before that, and the run that superseded it counts from its own finish. `book` alone keeps only the
    runs whose status is "done" now."""
    from swing_trade_ml.brain.horizon_outcomes import entry_session
    from swing_trade_ml.core.market_session import previous_trading_day
    from swing_trade_ml.services.identity.ledger import aware_cutoff

    aware_cutoff(known_by, "known_by")
    ids = set(security_ids)
    hs = sorted(set(horizons))
    if not ids or not hs:
        return []
    # every symbol these stocks ever carried, then (below) only the rows the dated history ties to THIS stock
    names = {
        symbol
        for (symbol,) in db.execute(
            select(SecuritySymbol.symbol).where(
                SecuritySymbol.security_id.in_(sorted(ids)), SecuritySymbol.exchange == DEFAULT_EXCHANGE
            )
        )
    }
    if not names:
        return []
    owners = _symbol_owners(db, names)
    floor = datetime.combine(since - timedelta(days=7), datetime.min.time(), tzinfo=IST)
    ceiling = datetime.combine(until + timedelta(days=8), datetime.min.time(), tzinfo=IST)
    graded = BrainHorizonOutcome.horizon_decision_id == BrainHorizonDecision.id
    if known_by is not None:  # in the join, so a later grade drops only the outcome, never the assessment
        graded = and_(graded, BrainHorizonOutcome.graded_at <= known_by)
    query = (
        select(BrainHorizonDecision, BrainRun.as_of, BrainHorizonOutcome)
        .join(BrainRun, BrainRun.id == BrainHorizonDecision.run_id)
        .outerjoin(BrainHorizonOutcome, graded)
        .where(
            BrainHorizonDecision.symbol.in_(sorted(names)),
            BrainHorizonDecision.horizon_days.in_(hs),
            BrainRun.as_of >= floor,
            BrainRun.as_of < ceiling,
        )
    )
    if (
        known_by is not None
    ):  # m1: known only once FINISHED by the cutoff; no recorded finish -> not known (owner m1-D)
        query = query.where(
            BrainRun.started_at <= known_by,
            BrainRun.as_of <= known_by,
            BrainRun.finished_at.is_not(None),
            BrainRun.finished_at <= known_by,
        )
    if book is not None:
        query = query.where(BrainRun.book == book, BrainRun.kind == "nightly", BrainRun.live.is_(True))
        if known_by is None:
            query = query.where(BrainRun.status == "done")
        else:  # m2: the run as it stood at known_by (no migration: only stored statuses and finish times)
            query = query.where(BrainRun.status.in_(("done", "superseded")), _not_yet_superseded(known_by))
    rows = db.execute(query.order_by(BrainRun.as_of, BrainHorizonDecision.id)).all()
    out: list[BrainAssessment] = []
    for dec, as_of, outcome in rows:
        sid = _owner_on(owners.get(dec.symbol, []), as_of.astimezone(IST).date())
        if sid is None or sid not in ids:
            continue
        session = previous_trading_day(entry_session(as_of))
        if not (since <= session <= until):
            continue
        stored = dec.score_evidence if isinstance(dec.score_evidence, dict) else None
        out.append(
            BrainAssessment(
                decision_id=dec.id,
                security_id=sid,
                session_date=session,
                run_id=dec.run_id,
                run_as_of=as_of,
                horizon_days=dec.horizon_days,
                state=dec.state,
                word=dec.word,
                score=dec.score,
                score_source=dec.score_source,
                model_id=dec.model_id,
                model_name=dec.model_name,
                model_version=dec.model_version,
                policy_code=dec.policy_code,
                target_pct=dec.target_pct,
                stop_pct=dec.stop_pct,
                evidence_status=None if stored is None else stored.get("status"),
                outcome=None
                if outcome is None
                else {
                    "id": outcome.id,
                    "status": outcome.status,
                    "rule_version": outcome.rule_version,
                    "entry_session": outcome.entry_session,
                    "exit_session": outcome.exit_session,
                    "exit_reason": outcome.exit_reason,
                    "label": outcome.label,
                    "gross_return": outcome.gross_return,
                    "net_return": outcome.net_return,
                    "note": outcome.note,
                },
            )
        )
    return out


def decided_horizons_for_run(db: Session, run_id: str) -> dict[str, list[int]]:
    """Symbol -> the horizons (5, 10, 15) the run judged and scored, for one run. One statement, read only; used by
    the daily brain check's score-consistency row (#865) so that check never reads the horizon table itself."""
    rows = db.execute(
        select(BrainHorizonDecision.symbol, BrainHorizonDecision.horizon_days).where(
            BrainHorizonDecision.run_id == run_id,
            BrainHorizonDecision.state == "decided",
            BrainHorizonDecision.score.is_not(None),
        )
    )
    found: dict[str, list[int]] = {}
    for symbol, horizon in rows:
        found.setdefault(symbol, []).append(horizon)
    return found


def experience_counts(
    db: Session, security_ids: Iterable[int], horizons: Iterable[int], *, as_of: date
) -> dict[tuple[int, int], int]:
    """(security id, horizon) -> how many graded past stock-days the Brain's case memory holds up to `as_of`
    (a pointer, not the cases). One symbol-history read and one grouped count."""
    ids = sorted(set(security_ids))
    hs = sorted(set(horizons))
    if not ids or not hs:
        return {}
    by_symbol: dict[str, list[int]] = {}
    for sid, symbol in db.execute(
        select(SecuritySymbol.security_id, SecuritySymbol.symbol).where(
            SecuritySymbol.security_id.in_(ids), SecuritySymbol.exchange == DEFAULT_EXCHANGE
        )
    ):
        by_symbol.setdefault(symbol, []).append(sid)
    if not by_symbol:
        return {}
    out: dict[tuple[int, int], int] = {}
    for symbol, horizon, n in db.execute(
        select(BrainHorizonExperience.symbol, BrainHorizonExperience.horizon_days, func.count())
        .where(
            BrainHorizonExperience.symbol.in_(sorted(by_symbol)),
            BrainHorizonExperience.horizon_days.in_(hs),
            BrainHorizonExperience.outcome_day <= as_of,
        )
        .group_by(BrainHorizonExperience.symbol, BrainHorizonExperience.horizon_days)
    ):
        for sid in by_symbol[symbol]:
            out[(sid, horizon)] = out.get((sid, horizon), 0) + n
    return out
