# ruff: noqa: E501 (long explanatory lines)
"""Daily intelligence links (#390 S2): read-only joins between records that already exist.

Docs: docs/architecture/STOCK-DAILY-INTELLIGENCE.md. Nothing here writes, scores, ranks or decides.

* `link_horizon_decision`: a Brain per-horizon assessment (`brain_horizon_decisions`) -> its stock, its session, its
  scan key, and the ledger / horizon-record rows of the SAME stock, session and horizon. A row of another horizon
  never stands in, and the Brain's score is only ever the decision's own `score` (None stays None).
* `daily_coverage`: for one session and horizon, what became of every followed stock (scored / stale / missing /
  unresolved), the same rule the scan record uses (services/scan_rank_writer.py).
* `check_position_provenance`: do the signal and Brain decision (`brain_decisions.id`) a position's policy points at belong to the
  position's own stock? A mismatch is reported as "disagree", never accepted.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.db.models.brain import BrainHorizonDecision, BrainRun
from swing_trade_ml.db.models.identity import ScoreLedger
from swing_trade_ml.db.models.position_policy import PositionPolicy
from swing_trade_ml.db.models.scan import ScanRunRow
from swing_trade_ml.services import horizon_records
from swing_trade_ml.services.identity import consumers, ledger, resolve

SCORED, STALE, MISSING, UNRESOLVED = "scored", "stale", "missing", "unresolved"
AGREE, DISAGREE, NOT_RECORDED, UNKNOWN = "agree", "disagree", "not_recorded", "unknown"


def scan_key(horizon: int, session: date) -> str:
    """The key the daily scan writers use (`h5:2026-11-26`)."""
    return f"h{horizon}:{session}"


def decision_session(db: Session, run_id: str) -> date | None:
    """The market session a Brain run's decisions rest on: the session before the one the run would trade on.
    This is the Brain's own outcome rule (`brain.horizon_outcomes.entry_session`), reused, not a second one."""
    from swing_trade_ml.brain.horizon_outcomes import entry_session
    from swing_trade_ml.core.market_session import previous_trading_day

    as_of = db.scalar(select(BrainRun.as_of).where(BrainRun.id == run_id))
    return None if as_of is None else previous_trading_day(entry_session(as_of))


@dataclass(frozen=True)
class DecisionLink:
    decision_id: int
    run_id: str
    symbol: str
    horizon_days: int
    state: str
    word: str | None
    brain_score: float | None  # the decision's own score; None when the Brain recorded only a word or a state
    security_id: int | None
    session_date: date | None
    scan_key: str | None
    scan_run_id: int | None  # the scan_runs row of this horizon and session, when the scan record exists
    ledger_rows: list[ScoreLedger] = field(default_factory=list)  # newest revision of each key
    horizon_records: list[Any] = field(default_factory=list)  # newest revision of each key


def scan_run_for(db: Session, key: str, horizon: int) -> ScanRunRow | None:
    """The newest recorded pass of a scan (`scan_runs` is unique on key + horizon + pass)."""
    return db.scalars(
        select(ScanRunRow)
        .where(ScanRunRow.scan_key == key, ScanRunRow.horizon_days == horizon)
        .order_by(ScanRunRow.pass_no.desc())
        .limit(1)
    ).first()


def link_horizon_decision(db: Session, decision_id: int) -> DecisionLink | None:
    """None when the decision does not exist. A stock or session that cannot be resolved leaves those fields None
    and finds no rows: nothing is guessed."""
    dec = db.get(BrainHorizonDecision, decision_id)
    if dec is None:
        return None
    security_id = consumers.security_for_horizon_decision(db, decision_id)
    session = decision_session(db, dec.run_id)
    base = {
        "decision_id": dec.id,
        "run_id": dec.run_id,
        "symbol": dec.symbol,
        "horizon_days": dec.horizon_days,
        "state": dec.state,
        "word": dec.word,
        "brain_score": dec.score,
    }
    if security_id is None or session is None:
        return DecisionLink(
            **base, security_id=security_id, session_date=session, scan_key=None, scan_run_id=None
        )
    key = scan_key(dec.horizon_days, session)
    run = scan_run_for(db, key, dec.horizon_days)
    # exactly this horizon: `history` filters on it, so NULL-horizon rows never match
    ledger_rows = ledger.history(
        db, security_id, view="latest", horizon_days=dec.horizon_days, since=session, until=session
    )
    # horizon records are read only through their own service (tests/test_horizon_research_gate.py)
    records = horizon_records.records_for(
        db, security_id, view="latest", horizon_days=dec.horizon_days, since=session, until=session
    )
    return DecisionLink(
        **base,
        security_id=security_id,
        session_date=session,
        scan_key=key,
        scan_run_id=None if run is None else run.id,
        ledger_rows=ledger_rows,
        horizon_records=records,
    )


# ---------------------------------------------------------------------------------------------- coverage


@dataclass(frozen=True)
class CoverageEntry:
    instrument_id: int
    symbol: str
    security_id: int | None
    state: str  # scored | stale | missing | unresolved
    record_id: int | None = None


def daily_coverage(db: Session, session: date, horizon: int) -> dict[int, CoverageEntry]:
    """Every followed stock (the scan's own universe) -> what became of it for this session and horizon.
    scored = a horizon record with a score and a decision; stale = its newest daily bar is older than the session;
    missing = a fresh bar but no score (or no model for the horizon); unresolved = no stock identity."""
    from swing_trade_ml.services.scan_rank_writer import _followed, _last_candle_dates

    followed = _followed(db)
    last = _last_candle_dates(db, [i.id for i in followed])
    out: dict[int, CoverageEntry] = {}
    for inst in followed:
        sid = resolve(db, token=str(inst.instrument_token))
        if sid is None:
            out[inst.id] = CoverageEntry(inst.id, inst.tradingsymbol, None, UNRESOLVED)
            continue
        rows = horizon_records.records_for(
            db, sid, view="latest", horizon_days=horizon, since=session, until=session
        )
        scored = [r for r in rows if r.score is not None and r.decision != "NO_DECISION"]
        if scored:
            out[inst.id] = CoverageEntry(inst.id, inst.tradingsymbol, sid, SCORED, scored[0].id)
        elif last.get(inst.id) is None or last[inst.id] < session:
            out[inst.id] = CoverageEntry(inst.id, inst.tradingsymbol, sid, STALE)
        else:
            out[inst.id] = CoverageEntry(inst.id, inst.tradingsymbol, sid, MISSING)
    return out


# ------------------------------------------------------------------------------------ position provenance


@dataclass(frozen=True)
class ProvenanceCheck:
    position_id: int
    position_security_id: int | None
    signal: str  # agree | disagree | not_recorded | unknown
    brain_decision: str
    result: str  # disagree if either disagrees; agree if one agrees and none disagrees; else unknown


def _compare(position_sid: int | None, other_sid: int | None, recorded: bool) -> str:
    if not recorded:
        return NOT_RECORDED
    if position_sid is None or other_sid is None:
        return UNKNOWN  # the pointed-at row is gone or cannot be tied to a stock: never read as agreement
    return AGREE if position_sid == other_sid else DISAGREE


def check_position_provenance(db: Session, position_id: int) -> ProvenanceCheck | None:
    """None when the position has no policy row. Read-only; changes nothing about the position."""
    policy = db.get(PositionPolicy, position_id)
    if policy is None:
        return None
    mine = consumers.security_for_position(db, position_id)
    signal = _compare(
        mine,
        None if policy.signal_id is None else consumers.security_for_signal(db, policy.signal_id),
        policy.signal_id is not None,
    )
    brain = _compare(
        mine,
        None
        if policy.brain_decision_id is None
        else consumers.security_for_brain_decision(db, policy.brain_decision_id),
        policy.brain_decision_id is not None,
    )
    checked = (signal, brain)
    result = (
        DISAGREE if DISAGREE in checked else AGREE if AGREE in checked and UNKNOWN not in checked else UNKNOWN
    )
    return ProvenanceCheck(position_id, mine, signal, brain, result)
