# ruff: noqa: E501 (long explanatory lines)
"""Read-only adapters for consumers that hold a stock under a key `resolve` does not take (#389 slice 2).

Discover and Portfolio keep an `instrument_id`; the watchlist and Groww Tracker keep symbol text; the real and
weekly reports keep symbol text on fills and trades. Each adapter turns that key into the one `security_id`.
Nothing here writes, and none of it changes what a consumer shows: it only answers "which security is this?".
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainDecision, BrainHorizonDecision, BrainHorizonOutcome, BrainRun
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.trading import Position, Signal
from swing_trade_ml.services.identity import resolve


def security_for_instrument(db: Session, instrument_id: int) -> int | None:
    """Discover, Portfolio (a position's `instrument_id`) and every table keyed on `instruments.id`."""
    row = db.execute(
        select(
            Instrument.instrument_token, Instrument.tradingsymbol, Instrument.exchange, Instrument.security_id
        ).where(Instrument.id == instrument_id)
    ).one_or_none()
    if row is None:
        return None
    token, symbol, exchange, stored = row
    # Token and symbol must agree: if they name different securities the answer is None, never the token's.
    found = resolve(db, token=token, symbol=symbol, exchange=exchange)
    if stored is not None and found is not None and stored != found:
        return None  # the stored link and the identifiers disagree: left for review, never guessed
    return stored if stored is not None else found


def security_for_symbol(
    db: Session, symbol: str, *, on: date | datetime | None = None, exchange: str = "NSE"
) -> int | None:
    """Watchlist and Groww Tracker rows, fills, trades: symbol text, read as it was on the day the row refers
    to (a datetime is read as that IST day). A row written under an old symbol resolves through the rename."""
    day = on.astimezone(IST).date() if isinstance(on, datetime) else on
    return resolve(db, symbol=symbol, exchange=exchange, on_date=day)


def security_for_position(db: Session, position_id: int) -> int | None:
    """A position (and so its `position_policies` row, which shares the position id) -> its stock."""
    instrument_id = db.scalar(select(Position.instrument_id).where(Position.id == position_id))
    return None if instrument_id is None else security_for_instrument(db, instrument_id)


def security_for_brain_symbol(db: Session, run_id: str, symbol: str) -> int | None:
    """Brain tables keep symbol text with a run id: read the symbol as it was on the run's own IST day."""
    as_of = db.scalar(select(BrainRun.as_of).where(BrainRun.id == run_id))
    return None if as_of is None else security_for_symbol(db, symbol, on=as_of)


def security_for_horizon_decision(db: Session, decision_id: int) -> int | None:
    """`brain_horizon_decisions` (run_id + symbol + horizon) -> its stock."""
    row = db.execute(
        select(BrainHorizonDecision.run_id, BrainHorizonDecision.symbol).where(
            BrainHorizonDecision.id == decision_id
        )
    ).one_or_none()
    return None if row is None else security_for_brain_symbol(db, row[0], row[1])


def security_for_horizon_outcome(db: Session, outcome_id: int) -> int | None:
    """A graded outcome has no stock of its own: it is its decision's stock (`horizon_decision_id`)."""
    decision_id = db.scalar(
        select(BrainHorizonOutcome.horizon_decision_id).where(BrainHorizonOutcome.id == outcome_id)
    )
    return None if decision_id is None else security_for_horizon_decision(db, decision_id)


def security_for_signal(db: Session, signal_id: int) -> int | None:
    """A research signal (`signals.id`) -> its stock, through the signal's own instrument."""
    instrument_id = db.scalar(select(Signal.instrument_id).where(Signal.id == signal_id))
    return None if instrument_id is None else security_for_instrument(db, instrument_id)


def security_for_signal_key(db: Session, signal_key: str) -> int | None:
    """`signals.signal_key` (`<strategy>:<instrument>:<mode>:<type>:<horizon>:<session>`, services/execution.py)
    -> its stock. The instrument written into the key must be the signal's own `instrument_id`; if they differ the
    answer is None (a key that names one stock on a row of another is never trusted)."""
    row = db.execute(select(Signal.instrument_id).where(Signal.signal_key == signal_key)).one_or_none()
    if row is None:
        return None
    parts = signal_key.split(":")
    if len(parts) < 2 or not parts[1].isdigit() or int(parts[1]) != row[0]:
        return None
    return security_for_instrument(db, row[0])


def security_for_brain_decision(db: Session, decision_id: int) -> int | None:
    """`brain_decisions` (run_id + symbol; the id a position policy and a signal's features call
    `brain_decision_id`) -> its stock. Not the per-horizon table: that one is `security_for_horizon_decision`."""
    row = db.execute(
        select(BrainDecision.run_id, BrainDecision.symbol).where(BrainDecision.id == decision_id)
    ).one_or_none()
    return None if row is None else security_for_brain_symbol(db, row[0], row[1])
