"""Which app recommendation a Groww buy followed (#630, D6 A modified). Display and bookkeeping only.

Saved on the tracker row when the buy date is known: the latest Brain TRADE idea and the latest BUY signal
for the stock dated within the 5 trading days up to the buy date. Either one makes the buy "followed";
neither makes it "own_pick". An unknown buy date gives "unknown" (no window to look in). Does not commit.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from swing_trade_ml.core import market_session
from swing_trade_ml.core.enums import SignalType
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.trading import Signal
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem

WINDOW_TRADING_DAYS = 5
FOLLOWED = "followed"
OWN_PICK = "own_pick"
UNKNOWN = "unknown"


def window(buy_date: date) -> tuple[datetime, datetime]:
    """[start, end) in IST: from the start of the 5th trading day back (the buy day counts as one) to the end
    of the buy date."""
    start = buy_date
    for _ in range(WINDOW_TRADING_DAYS - 1):
        start = market_session.previous_trading_day(start)
    return (
        datetime.combine(start, time.min, tzinfo=IST),
        datetime.combine(buy_date + timedelta(days=1), time.min, tzinfo=IST),
    )


def link(db: Session, item: UserWatchlistItem) -> None:
    if not item.buy_date_known:
        item.rec_brain_decision_id = None
        item.rec_signal_id = None
        item.rec_state = UNKNOWN
        return
    start, end = window(item.added_at.astimezone(IST).date())
    idea = db.scalar(
        select(BrainDecision.id)
        .join(BrainRun, BrainRun.id == BrainDecision.run_id)
        .where(
            BrainDecision.symbol == item.symbol,
            BrainDecision.kind == "idea",
            BrainDecision.word == "TRADE",
            BrainRun.status == "done",
            BrainRun.as_of >= start,
            BrainRun.as_of < end,
        )
        .order_by(BrainRun.as_of.desc(), BrainDecision.id.desc())
        .limit(1)
    )
    signal = db.scalar(
        select(Signal.id)
        .join(Instrument, Instrument.id == Signal.instrument_id)
        .where(
            func.upper(Instrument.tradingsymbol) == item.symbol.upper(),
            Signal.signal_type == SignalType.BUY.value,
            Signal.created_at >= start,
            Signal.created_at < end,
        )
        .order_by(Signal.created_at.desc(), Signal.id.desc())
        .limit(1)
    )
    item.rec_brain_decision_id = idea
    item.rec_signal_id = signal
    item.rec_state = FOLLOWED if idea is not None or signal is not None else OWN_PICK
