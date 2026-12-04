"""Why a stock has no score (#618, #325 P6): one small fixed vocabulary, read from facts we already record.

Display only. Nothing here decides WHETHER a stock is scored; it only explains, afterwards, why a score is
missing. It reads: the text the brain stored on the decision, the stock's stored daily bars (how many, how
fresh, as of the run) and whether a model is active. It never recomputes features, never calls the model
and writes nothing.

A reason is returned only when a recorded fact proves it. Anything else is `unknown`: we never guess.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from swing_trade_ml.core import bar_freshness as bf
from swing_trade_ml.db.models.market import Candle, Instrument

TOO_LITTLE_HISTORY = "too_little_history"
MISSING_INPUT = "missing_input"
STALE_BAR = "stale_bar"
MISSING_BAR = "missing_bar"
NO_MODEL_FOR_GROUP = "no_model_for_group"
NOT_CHECKED_BY_BRAIN = "not_checked_by_brain"
UNKNOWN = "unknown"

#: Plain English for each code. The screens show this text as it is.
REASON_TEXT: dict[str, str] = {
    TOO_LITTLE_HISTORY: (
        "Not enough price history yet. The model needs about a year of daily prices for a stock."
    ),
    MISSING_INPUT: "A number the model needs for this stock was missing or unusable today.",
    STALE_BAR: "This stock's latest daily prices are out of date, so it was not scored.",
    MISSING_BAR: "No daily prices are on file for this stock.",
    NO_MODEL_FOR_GROUP: "There is no active model for this stock right now.",
    NOT_CHECKED_BY_BRAIN: "The brain did not check this stock on its last run.",
    UNKNOWN: "No score today. The reason was not recorded.",
}

#: Daily bars the served model (model 2) needs: its 252-bar high is the longest look-back (#272 s8).
#: `ml/predict.py` asks for 220, the v1 strategy for 260; those paths are sealed, this only explains.
MODEL_WARMUP_BARS = 252
#: The model the brain scores with (brain/reader.py FALLBACK_MODEL_NAME), restated so this stays display-only.
SCORING_MODEL_NAME = "swing_classifier"

# Texts the brain's decide step stores when it has no score (brain/modules/m08_decide/module.py).
_STORED_NO_PRICE = "No price data for this stock yet."
_STORED_UNUSABLE = "The model score for this stock is not a usable number today."


def reason(code: str) -> dict[str, str]:
    """The `{code, text}` pair an API sends. An unlisted code becomes `unknown`."""
    if code not in REASON_TEXT:
        code = UNKNOWN
    return {"code": code, "text": REASON_TEXT[code]}


def from_stored_reasons(reasons: Iterable[str] | None) -> str | None:
    """A code when the decision's own stored text names the cause exactly, else None."""
    texts = {str(r).strip() for r in (reasons or [])}
    if _STORED_NO_PRICE in texts:
        return MISSING_BAR
    if _STORED_UNUSABLE in texts:
        return MISSING_INPUT
    return None


def bar_facts(db: Session, symbols: Sequence[str], as_of: datetime) -> dict[str, tuple[int, datetime | None]]:
    """Per symbol, the number of stored daily bars up to `as_of` and the newest one. One query."""
    wanted = sorted({s.upper() for s in symbols})
    if not wanted:
        return {}
    rows = db.execute(
        select(Instrument.tradingsymbol, func.count(Candle.ts), func.max(Candle.ts))
        .join(Candle, Candle.instrument_id == Instrument.id)
        .where(Instrument.tradingsymbol.in_(wanted), Candle.interval == "day", Candle.ts <= as_of)
        .group_by(Instrument.tradingsymbol)
    ).all()
    return {sym: (int(n), newest) for sym, n, newest in rows}


def _model_is_active(db: Session) -> bool:
    from swing_trade_ml.ml.registry import get_active_model

    return get_active_model(db, SCORING_MODEL_NAME) is not None


def code_from_bars(count: int, newest: datetime | None, as_of: datetime, *, model_active: bool) -> str:
    """The cause the stored bars and model registry prove, else `unknown`."""
    if count == 0 or newest is None:
        return MISSING_BAR
    if count < MODEL_WARMUP_BARS:
        return TOO_LITTLE_HISTORY
    freshness = bf.assess(newest.astimezone(bf.ms.IST).date(), as_of)
    if freshness.status in (bf.BarStatus.STALE, bf.BarStatus.MISSING):
        return STALE_BAR
    if not model_active:
        return NO_MODEL_FOR_GROUP
    return UNKNOWN


def for_decisions(
    db: Session,
    items: Iterable[tuple[str, Sequence[str] | None]],
    as_of: datetime,
) -> dict[str, dict[str, str]]:
    """`{symbol: {code, text}}` for stocks whose decision carries no score.

    `items` is (symbol, the decision's stored reasons). One query for the bars, one for the model."""
    items = list(items)
    out: dict[str, dict[str, str]] = {}
    pending: list[str] = []
    for symbol, stored in items:
        code = from_stored_reasons(stored)
        if code is not None:
            out[symbol] = reason(code)
        else:
            pending.append(symbol)
    if pending:
        facts = bar_facts(db, pending, as_of)
        model_active = _model_is_active(db)
        for symbol in pending:
            count, newest = facts.get(symbol.upper(), (0, None))
            out[symbol] = reason(code_from_bars(count, newest, as_of, model_active=model_active))
    return out


def for_decision(db: Session, symbol: str, stored: Sequence[str] | None, as_of: datetime) -> dict[str, str]:
    return for_decisions(db, [(symbol, stored)], as_of)[symbol]


def not_checked_by_brain() -> dict[str, str]:
    return reason(NOT_CHECKED_BY_BRAIN)
