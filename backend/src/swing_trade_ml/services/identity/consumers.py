# ruff: noqa: E501 (long explanatory lines)
"""Read-only adapters for consumers that hold a stock under a key `resolve` does not take (#389 slice 2).

Discover and Portfolio keep an `instrument_id`; the watchlist and Groww Tracker keep symbol text; the real and
weekly reports keep symbol text on fills and trades. Each adapter turns that key into the one `security_id`.
Nothing here writes, and none of it changes what a consumer shows: it only answers "which security is this?".
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainDecision, BrainHorizonDecision, BrainHorizonOutcome, BrainRun
from swing_trade_ml.db.models.identity import SecurityAlias, SecuritySymbol
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.trading import Position, Signal
from swing_trade_ml.services import identity as _identity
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


def symbols_on(db: Session, security_ids: Iterable[int], day: date, *, exchange: str = "NSE") -> dict[int, str]:
    """security_id -> the symbol it carried on `day` on one exchange, in ONE statement. A stock with no dated symbol
    covering that day is simply absent (never today's symbol guessed). Read-only."""
    ids = sorted(set(security_ids))
    if not ids:
        return {}
    rows = db.execute(
        select(SecuritySymbol.security_id, SecuritySymbol.symbol).where(
            SecuritySymbol.security_id.in_(ids),
            SecuritySymbol.exchange == exchange,
            SecuritySymbol.valid_from <= day,
            or_(SecuritySymbol.valid_to.is_(None), SecuritySymbol.valid_to >= day),
        )
    ).all()
    return dict(rows)


def security_for_instruments(db: Session, instrument_ids: Iterable[int]) -> dict[int, int | None]:
    """`security_for_instrument` for many instruments at once, in a FIXED number of statements (four, whatever the
    number of instruments) instead of several per instrument. The answer for each instrument is exactly the one
    `security_for_instrument` gives (the same rule, read in bulk): `resolve(token, symbol, exchange)` today, the
    stored link kept when it agrees, `None` when the stored link and the identifiers disagree. An unknown
    instrument id is `None`. Read-only. Used by the detailed positions read; the per-instrument form stays for
    every single-row caller and is what the tests compare this one against."""
    ids = sorted(set(instrument_ids))
    if not ids:
        return {}
    rows = db.execute(
        select(
            Instrument.id,
            Instrument.instrument_token,
            Instrument.tradingsymbol,
            Instrument.exchange,
            Instrument.security_id,
        ).where(Instrument.id.in_(ids))
    ).all()
    day = _identity._today()

    # The dated symbol history of every (exchange, symbol) asked for: one statement.
    wanted = {
        (r.exchange, sym) for r in rows if (sym := _identity.normalize_symbol(r.tradingsymbol)) is not None
    }
    history: dict[tuple[str, str], list[tuple[int, date, date | None]]] = {}
    for sid, exchange, symbol, v_from, v_to in db.execute(
        select(
            SecuritySymbol.security_id,
            SecuritySymbol.exchange,
            SecuritySymbol.symbol,
            SecuritySymbol.valid_from,
            SecuritySymbol.valid_to,
        ).where(
            SecuritySymbol.exchange.in_(sorted({e for e, _ in wanted})),
            SecuritySymbol.symbol.in_(sorted({s for _, s in wanted})),
        )
    ):
        if (exchange, symbol) in wanted:
            history.setdefault((exchange, symbol), []).append((sid, v_from, v_to))

    # A symbol with NO dated history at all falls back to its current instruments row (as `resolve` does). A symbol
    # that HAS history but not for today (another stock held it, or it starts later) is never guessed from the row.
    # (the next statement is asked even when nothing needs it, so the number of statements never depends on the data)
    needs_row = sorted(k for k in wanted if k not in history)
    row_token: dict[tuple[str, str], int] = {}
    for exchange, symbol, token in db.execute(
        select(Instrument.exchange, Instrument.tradingsymbol, Instrument.instrument_token).where(
            Instrument.exchange.in_(sorted({e for e, _ in needs_row})),
            Instrument.tradingsymbol.in_(sorted({s for _, s in needs_row})),
        )
    ):
        row_token.setdefault((exchange, symbol), token)

    # Every Kite token alias that is needed, in one statement.
    tokens = {t for r in rows if (t := _identity.normalize_token(r.instrument_token)) is not None}
    tokens |= {str(t) for t in row_token.values()}
    alias: dict[str, int] = dict(
        db.execute(
            select(SecurityAlias.external_id, SecurityAlias.security_id).where(
                SecurityAlias.provider == _identity.PROVIDER_KITE_TOKEN,
                SecurityAlias.external_id.in_(sorted(tokens)),
            )
        ).all()
    )

    def resolved(r) -> int | None:
        token = _identity.normalize_token(r.instrument_token)
        symbol = _identity.normalize_symbol(r.tradingsymbol)
        if token is None or symbol is None:
            return None
        found: set[int] = set()
        if token in alias:
            found.add(alias[token])
        key = (r.exchange, symbol)
        valid = [h for h in history.get(key, []) if h[1] <= day and (h[2] is None or h[2] >= day)]
        sid = max(valid, key=lambda h: h[1])[0] if valid else None
        if sid is None and key not in history and key in row_token:
            sid = alias.get(str(row_token[key]))
        if sid is not None:
            found.add(sid)
        return next(iter(found)) if len(found) == 1 else None

    out: dict[int, int | None] = dict.fromkeys(ids)
    for r in rows:
        found_id, stored = resolved(r), r.security_id
        if stored is not None and found_id is not None and stored != found_id:
            out[r.id] = None  # the stored link and the identifiers disagree: left for review, never guessed
        else:
            out[r.id] = stored if stored is not None else found_id
    return out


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
