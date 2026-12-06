# ruff: noqa: E501 (long explanatory lines)
"""S3 (#390): the lifecycle of one research observation (a `horizon_records` row), derived on read.

Each row (stock, session, horizon, model, revision) has its own window: the session after its input session is
holding session 1 and the horizon-th session after the input session is its due session. A new daily row is a
different row with a different window, so it can never reset or overwrite another one. Tracking needs no position
and no broker holding.

Nothing here is stored. The state is worked out from the row, the app's trading calendar and the v1 daily candles,
graded by the SAME rule as the Brain's L3 outcomes (`brain/horizons/evaluate.evaluate_record` and
`brain/horizon_outcomes.exit_price`), so there is no second rule. A pure read: no writes, no commits, no clock
(the caller passes the last CLOSED session). 10D and 15D rows stay `research_only`: this module never turns one
into a recommendation, it only reports where its window stands.

States: created (the input session is the latest closed one), pending (window not started), in_progress (some
sessions elapsed, or all elapsed but a candle has not arrived), completed (window elapsed, outcome computable),
insufficient (a needed candle is missing or unusable), missing_evidence (no model, no decision or no plan).
`outcome_recorded` is reserved: no outcome store is keyed to `horizon_records` yet, so it is never returned.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.brain.horizon_outcomes import _sessions, exit_price
from swing_trade_ml.brain.horizons.evaluate import Bar, evaluate_record
from swing_trade_ml.brain.horizons.workflow import NO_DECISION, HorizonRecord
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.services import horizon_records
from swing_trade_ml.services.identity import get_ref, intelligence_reads

STATES = (
    "created",
    "pending",
    "in_progress",
    "completed",
    "outcome_recorded",
    "insufficient",
    "missing_evidence",
)


@dataclass(frozen=True)
class Lifecycle:
    record_id: int
    security_id: int
    session_date: date
    horizon_days: int
    model_id: int | None
    model_version: str
    revision: int
    research_only: bool
    state: str
    due_session: date  # from the trading calendar (the stored value is kept as `recorded_due_session`)
    recorded_due_session: date | None
    sessions_elapsed: int
    entry_session: date | None = None
    entry_price: float | None = None
    exit_reason: str | None = None
    exit_session: date | None = None
    exit_price: float | None = None
    gross_return: float | None = None
    label: int | None = None
    note: str = ""


def _instrument_ids(db: Session, security_id: int, session_date: date) -> list[int]:
    """The stock's instrument rows: the stored link, else the symbol the stock had on the session."""
    ids = list(db.scalars(select(Instrument.id).where(Instrument.security_id == security_id)))
    if ids:
        return ids
    ref = get_ref(db, security_id, on_date=session_date)
    if ref is None or not ref.symbol:
        return []
    return list(db.scalars(select(Instrument.id).where(Instrument.tradingsymbol == ref.symbol)))


def _bars(db: Session, instrument_ids: list[int], upto: date) -> dict[date, Bar]:
    if not instrument_ids:
        return {}
    ceiling = datetime.combine(upto + timedelta(days=1), time(0, 0), tzinfo=IST)
    rows = db.execute(
        select(Candle.ts, Candle.open, Candle.high, Candle.low, Candle.close)
        .where(Candle.instrument_id.in_(instrument_ids), Candle.interval == "day", Candle.ts < ceiling)
        .order_by(Candle.ts.asc())
    ).all()
    return {ts.astimezone(IST).date(): tuple(float(p) for p in prices) for ts, *prices in rows}


def lifecycle_of(db: Session, row: Any, as_of: date, bars: dict[date, Bar] | None = None) -> Lifecycle:
    """Where one observation stands as of the CLOSED session `as_of`. Pure read."""
    sessions = _sessions(row.session_date, row.horizon_days)
    due = sessions[-1]
    elapsed = sum(1 for d in sessions[1:] if d <= as_of)

    def out(state: str, **kw: Any) -> Lifecycle:
        return Lifecycle(
            record_id=row.id,
            security_id=row.security_id,
            session_date=row.session_date,
            horizon_days=row.horizon_days,
            model_id=row.model_id,
            model_version=row.model_version,
            revision=row.revision,
            research_only=row.research_only,
            state=state,
            due_session=due,
            recorded_due_session=row.evaluation_due_session,
            sessions_elapsed=elapsed,
            **kw,
        )

    if row.model_id is None or not row.model_name:
        return out("missing_evidence", note="no model scored this observation")
    if row.decision == NO_DECISION:
        return out("missing_evidence", note=row.reason)
    if not row.target_pct or not row.stop_pct:
        return out("missing_evidence", note="the observation carries no plan (target and stop)")

    if bars is None:
        bars = _bars(db, _instrument_ids(db, row.security_id, row.session_date), as_of)
    record = HorizonRecord(
        decision_horizon=row.horizon_days,
        symbol="",  # the rule never reads the symbol
        input_session=row.session_date,
        evaluation_due_session=None,
        decision=row.decision,
        reason=row.reason,
        target_pct=row.target_pct,
        stop_pct=row.stop_pct,
    )
    result = evaluate_record(record, sessions, bars, as_of=as_of)
    kept = {"entry_session": result.entry_session, "entry_price": result.entry_price, "note": result.note}
    if result.status == "unmeasurable":
        return out("insufficient", **kept)
    if result.status == "complete":
        opened, _, _, close = bars[result.exit_session]
        price = exit_price(
            result.entry_price, opened, close, result.exit_reason, row.target_pct, row.stop_pct
        )
        return out(
            "completed",
            **kept | {"note": ""},
            exit_reason=result.exit_reason,
            exit_session=result.exit_session,
            exit_price=price,
            gross_return=price / result.entry_price - 1,
            label=result.label,
        )
    if as_of <= row.session_date:
        return out("created", **kept)
    return out("in_progress" if elapsed else "pending", **kept)


def lifecycles_for(
    db: Session,
    security_id: int,
    as_of: date,
    *,
    horizon_days: int | None = None,
    view: str = "all",
) -> list[Lifecycle]:
    """Every observation of one stock, each with its own state (all revisions by default; a revision keeps its
    own window). Reads rows through the horizon records service; candles are read once."""
    rows = horizon_records.records_for(db, security_id, view=view, horizon_days=horizon_days, until=as_of)
    if not rows:
        return []
    bars = _bars(db, _instrument_ids(db, security_id, rows[0].session_date), as_of)
    return [lifecycle_of(db, r, as_of, bars) for r in rows]


def lifecycles_for_rows(db: Session, rows: list[Any], as_of: date) -> dict[int, Lifecycle]:
    """record id -> lifecycle, for rows of MANY stocks, with a fixed number of statements (#390 S4): one instrument
    read (plus one fallback pair for a stock with no stored link) and one candle read bounded below by the oldest
    row's session. The same rule as `lifecycle_of`; the stock's candles are shared by all of its rows."""
    if not rows:
        return {}
    by_stock = intelligence_reads.instrument_ids_for(db, {r.security_id for r in rows})
    wanted = sorted({i for ids in by_stock.values() for i in ids})
    floor = datetime.combine(min(r.session_date for r in rows) - timedelta(days=1), time(0, 0), tzinfo=IST)
    ceiling = datetime.combine(as_of + timedelta(days=1), time(0, 0), tzinfo=IST)
    per_instrument: dict[int, dict[date, Bar]] = {}
    if wanted:
        for iid, ts, *prices in db.execute(
            select(Candle.instrument_id, Candle.ts, Candle.open, Candle.high, Candle.low, Candle.close)
            .where(
                Candle.instrument_id.in_(wanted),
                Candle.interval == "day",
                Candle.ts >= floor,
                Candle.ts < ceiling,
            )
            .order_by(Candle.ts.asc())
        ):
            per_instrument.setdefault(iid, {})[ts.astimezone(IST).date()] = tuple(float(p) for p in prices)
    out: dict[int, Lifecycle] = {}
    for r in rows:
        bars: dict[date, Bar] = {}
        for iid in by_stock.get(r.security_id, []):
            bars.update(per_instrument.get(iid, {}))
        out[r.id] = lifecycle_of(db, r, as_of, bars)
    return out
