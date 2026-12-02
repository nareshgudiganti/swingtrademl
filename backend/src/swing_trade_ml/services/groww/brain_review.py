"""The Brain's daily review of the owner's Groww holdings (#388 phase 2). Display only.

Runs the Brain's own holdings check (the unchanged runner, the same holdings-only steps it runs for
the bot every 15 minutes) with a reader that returns the Groww holdings instead of the bot's
positions and no account numbers. The run sits inside a savepoint that is always rolled back, so
nothing it touched can persist; only the holding decisions are copied into `groww_brain_reviews`.
Nothing here writes a Brain run, places an order, sends an alert or changes a tracker row.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

import swing_trade_ml.brain.modules  # noqa: F401 - registers the installed modules
from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.module import REGISTRY, Step
from swing_trade_ml.brain.modules.m08_decide.policy import DEFAULT_POLICY
from swing_trade_ml.brain.reader import IST, DatedReader
from swing_trade_ml.brain.runner import execute
from swing_trade_ml.brain.service import load_modes
from swing_trade_ml.core import market_session
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.db.models.groww import HELD
from swing_trade_ml.db.models.groww_review import GrowwBrainReview
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem, UserWatchlistSale

log = get_logger(__name__)

NO_VIEW_REASON = "No Brain view yet: the Brain had no price for this stock for that day."
UNFINISHED_REASON = "No Brain view today: the Brain's review step did not finish."
# The run's book name. The reader supplies the Groww holdings whatever this says, but the Brain's
# risk gate (M07) reads the account of this book directly, and any non-paper book would ask Kite for
# live margins. "paper" keeps that read on the local paper account: no broker call, and the gate has
# no new ideas to judge in a holdings-only run anyway.
BOOK = "paper"


def groww_holdings(
    db: Session, user_id: int, session: date | None = None
) -> list[tuple[int, date, c.Holding]]:
    """(tracker row id, buy date, the Brain's view of the holding) for every held Groww stock.

    Ordered by symbol. Levels are the Brain's own plan (DEFAULT_POLICY) from the buy price; "half
    already sold" is a recorded sale of the stock with the same buy date, made on or before
    `session` (any date when None)."""
    rows = db.scalars(
        select(UserWatchlistItem)
        .where(
            UserWatchlistItem.user_id == user_id,
            UserWatchlistItem.held_state == HELD,
            UserWatchlistItem.removed_at.is_(None),
            UserWatchlistItem.buy_price > 0,
            UserWatchlistItem.quantity > 0,
        )
        .order_by(UserWatchlistItem.symbol, UserWatchlistItem.id)
    ).all()
    sold = set(
        db.execute(
            select(UserWatchlistSale.symbol, UserWatchlistSale.bought_on).where(
                UserWatchlistSale.user_id == user_id,
                True if session is None else UserWatchlistSale.sold_on <= session,
            )
        ).all()
    )
    out = []
    for r in rows:
        bought = r.added_at.astimezone(IST).date()
        price = float(r.buy_price)
        holding = c.Holding(
            symbol=r.symbol,
            qty=int(r.quantity),
            avg_price=price,
            stop=price * (1 - DEFAULT_POLICY.stop_pct),
            target=price * (1 + DEFAULT_POLICY.target_pct),
            scaled_out=(r.symbol, bought) in sold,
            opened_on=bought,
        )
        out.append((r.id, bought, holding))
    return out


class GrowwBookReader(DatedReader):
    """The Brain's reader with the Groww holdings in place of the bot's positions and no account
    numbers (Groww cash and drawdown are unknown, so the Brain's fallback is cautious)."""

    def __init__(self, db: Session, *, as_of: datetime, holdings: tuple[c.Holding, ...]) -> None:
        super().__init__(db, as_of=as_of, live=True)
        self._groww = holdings

    def holdings(self, book: str) -> tuple[c.Holding, ...]:
        return self._groww

    def portfolio_numbers(self, book: str) -> dict | None:
        return None


def review_holdings(db: Session, user_id: int, now: datetime | None = None) -> int:
    """Review every held Groww stock for this market session. Returns rows written; never raises.

    Nothing held, or not a trading day: nothing runs. A failed run stores nothing (earlier days
    stay). The session is the last closed trading day. A stock is judged only from that session's
    own price and only when the Brain's decision step itself ran; otherwise it is stored without a
    word (NO_VIEW_REASON / UNFINISHED_REASON)."""
    now = now or datetime.now(UTC)
    if not market_session.is_trading_day(now.astimezone(IST).date()):
        return 0
    session = market_session.last_closed_trading_day(now)
    held = groww_holdings(db, user_id, session)
    if not held:
        return 0
    request = c.RunRequest(
        run_id=f"groww-review-{uuid4().hex[:12]}",
        kind="intraday",
        as_of=now,
        universe=(),
        book=BOOK,
        live=True,
    )
    reader = GrowwBookReader(db, as_of=now, holdings=tuple(h for _, _, h in held))
    try:
        savepoint = db.begin_nested()
        try:
            ctx = execute(request, reader, REGISTRY, load_modes(db))
        finally:
            savepoint.rollback()  # whatever the run touched is never kept
    except Exception as exc:  # noqa: BLE001 - a display feature must never break the scheduler
        log.warning("groww.brain_review.failed", error=type(exc).__name__)
        return 0
    # A word counts only if the decision module itself ran (otherwise the decide fallback fills in a
    # placeholder HOLD) and the stock's price is this session's own (a missing price gets the
    # Brain's fallback MONITOR, an older one would be stamped as today).
    decided = any(e.step == Step.DECIDE.value and e.status == "used" for e in ctx.trace)
    today = session.isoformat()
    decisions = {
        d.symbol: d
        for d in ctx.decisions.values()
        if decided
        and d.kind == "holding"
        and d.symbol in ctx.snapshots
        and ctx.snapshots[d.symbol].as_of == today
    }
    no_view = NO_VIEW_REASON if decided else UNFINISHED_REASON
    market_mode = ctx.banner.mode.value if ctx.banner is not None else None
    fell_back = sorted({e.step for e in ctx.trace if e.module_id == "fallback"})
    try:
        for item_id, bought, holding in held:
            d = decisions.get(holding.symbol)
            values = {
                "user_id": user_id,
                "item_id": item_id,
                "symbol": holding.symbol,
                "buy_date": bought,
                "session_date": session,
                "word": d.word.value if d is not None else None,
                "reasons": list(d.reasons) if d is not None else [no_view],
                "market_mode": market_mode,
                "fell_back": fell_back,
            }
            update = {
                k: values[k] for k in ("symbol", "buy_date", "word", "reasons", "market_mode", "fell_back")
            }
            db.execute(
                pg_insert(GrowwBrainReview)
                .values(**values)
                .on_conflict_do_update(constraint="uq_groww_brain_reviews_item_session", set_=update)
            )
        db.commit()
    except Exception as exc:  # noqa: BLE001
        log.warning("groww.brain_review.store_failed", error=type(exc).__name__)
        db.rollback()
        return 0
    log.info(
        "groww.brain_review.done",
        stocks=len(held),
        judged=sum(1 for _, _, h in held if h.symbol in decisions),
    )
    return len(held)
