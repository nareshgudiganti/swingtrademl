"""Daily marks for held Groww stocks (#630): one row per stock and market session with its close, the shares
held, the model score and the Brain's word, saved from the first day so later reports can show how each
holding's evidence moved. Display and bookkeeping only; never an order, alert or row change.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import structlog
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from swing_trade_ml.core import market_session
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.groww import HELD, GrowwDailyMark
from swing_trade_ml.db.models.groww_review import GrowwBrainReview
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.trading import StockScore
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem
from swing_trade_ml.services import score_history

log = structlog.get_logger(__name__)


def _close(db: Session, instrument_id: int, session: date) -> float | None:
    start = datetime.combine(session, time.min, tzinfo=IST)
    return db.scalar(
        select(Candle.close)
        .where(
            Candle.instrument_id == instrument_id,
            Candle.interval == "day",
            Candle.ts >= start,
            Candle.ts < start + timedelta(days=1),
        )
        .limit(1)
    )


def _score(db: Session, instrument_id: int, session: date) -> tuple[float | None, str | None]:
    """The session's score from the one model the tracker draws for this stock (no older day is copied)."""
    rows = list(
        db.scalars(
            select(StockScore)
            .where(StockScore.instrument_id == instrument_id, StockScore.as_of <= session)
            .where(StockScore.as_of >= session - timedelta(days=30))
            .order_by(StockScore.as_of)
        )
    )
    same_day = [r for r in score_history.one_model_rows(rows) if r.as_of == session]
    return (same_day[-1].score, same_day[-1].model_name) if same_day else (None, None)


def record_daily_marks(db: Session, user_id: int, now: datetime | None = None) -> int:
    """Write (or rewrite) today's mark for every held Groww stock. Returns rows written; never raises."""
    now = now or datetime.now(UTC)
    if not market_session.is_trading_day(now.astimezone(IST).date()):
        return 0
    session = market_session.last_closed_trading_day(now)
    try:
        items = db.scalars(
            select(UserWatchlistItem).where(
                UserWatchlistItem.user_id == user_id,
                UserWatchlistItem.held_state == HELD,
                UserWatchlistItem.removed_at.is_(None),
                UserWatchlistItem.groww_isin.is_not(None),
            )
        ).all()
        if not items:
            return 0
        inst = dict(
            db.execute(
                select(Instrument.tradingsymbol, Instrument.id).where(
                    Instrument.exchange == "NSE", Instrument.tradingsymbol.in_([i.symbol for i in items])
                )
            ).all()
        )
        words = dict(
            db.execute(
                select(GrowwBrainReview.item_id, GrowwBrainReview.word)
                .where(GrowwBrainReview.item_id.in_([i.id for i in items]))
                .where(GrowwBrainReview.session_date == session)
            ).all()
        )
        for item in items:
            iid = inst.get(item.symbol)
            close = _close(db, iid, session) if iid is not None else None
            score, model = _score(db, iid, session) if iid is not None else (None, None)
            values = {
                "user_id": user_id,
                "item_id": item.id,
                "symbol": item.symbol,
                "session_date": session,
                "close": close,
                "quantity": item.quantity,
                "model_score": score,
                "model_name": model,
                "brain_word": words.get(item.id),
            }
            update = {k: v for k, v in values.items() if k not in ("user_id", "item_id", "session_date")}
            db.execute(
                pg_insert(GrowwDailyMark)
                .values(**values)
                .on_conflict_do_update(constraint="uq_groww_daily_marks_item_session", set_=update)
            )
        db.commit()
    except Exception as exc:  # noqa: BLE001 - bookkeeping must never break the scheduler
        log.warning("groww.daily_marks.failed", error=type(exc).__name__)
        db.rollback()
        return 0
    log.info("groww.daily_marks.done", stocks=len(items))
    return len(items)
