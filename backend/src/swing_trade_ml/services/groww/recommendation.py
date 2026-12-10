"""Which app recommendation a Groww buy followed (#630, timing fixed in #687). Display only.

A recommendation counts only if it was PUBLISHED BEFORE the trade executed. The Brain's nightly run finishes
around 15:50 to 16:05 IST and its ideas are for the next session, so a 16:05 idea can never explain a 10:00
buy. A trade that carries only a date (no clock time) is judged as if it happened at the market open
(09:15 IST) of that day: only advice already out before the open can have led to it.

The advice must also be recent: the latest TRADE idea or BUY signal published within the 5 trading days up to
the trade. Three answers for a buy:
- linked      an eligible recommendation was out (its ids are kept);
- unlinked    none was: nothing recommended it yet, it was too old, or it came out only after the trade;
- unresolved  not enough evidence (stock not matched, or an earlier buy already used the advice).

The tracker row keeps its older words (followed / own_pick / unknown). Does not commit.
"""

from __future__ import annotations

from collections.abc import Hashable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from swing_trade_ml.core import market_session
from swing_trade_ml.core.enums import SignalType
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.groww import (
    REC_LINKED,
    REC_UNLINKED,
    REC_UNRESOLVED,
    SIDE_BUY,
    GrowwFill,
)
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.trading import Signal
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem

WINDOW_TRADING_DAYS = 5
FOLLOWED = "followed"
OWN_PICK = "own_pick"
UNKNOWN = "unknown"
MARKET_OPEN = time(9, 15)

# Reasons (plain English for the screen).
R_NONE = "no_recommendation"
R_EXPIRED = "expired"
R_AFTER = "published_after_trade"
R_NO_STOCK = "stock_not_matched"
R_EXISTING_LOT = "existing_lot"
REASON_TEXT = {
    R_NONE: "The app had not recommended this stock in the 5 trading days before the buy.",
    R_EXPIRED: "The app's advice for this stock was more than 5 trading days old when you bought.",
    R_AFTER: "The app's advice for this stock came out only after you bought.",
    R_NO_STOCK: "This Groww stock is not matched to a stock in the app yet.",
    R_EXISTING_LOT: "You had already bought after that advice came out, so this buy cannot be tied to it.",
}


@dataclass(frozen=True)
class Found:
    state: str  # linked | unlinked | unresolved
    reason: str | None = None
    brain_decision_id: int | None = None
    signal_id: int | None = None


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


def cutoff(executed_at: datetime, time_known: bool) -> datetime:
    """The moment advice must predate: the execution time, or 09:15 IST when only the date is known."""
    local = executed_at.astimezone(IST)
    return local if time_known else datetime.combine(local.date(), MARKET_OPEN, tzinfo=IST)


def _published(run_col_finished, run_col_started):
    return func.coalesce(run_col_finished, run_col_started)


def _latest_idea(db: Session, symbol: str, start: datetime, end: datetime) -> int | None:
    published = _published(BrainRun.finished_at, BrainRun.started_at)
    return db.scalar(
        select(BrainDecision.id)
        .join(BrainRun, BrainRun.id == BrainDecision.run_id)
        .where(
            BrainDecision.symbol == symbol,
            BrainDecision.kind == "idea",
            BrainDecision.word == "TRADE",
            BrainRun.status == "done",
            published >= start,
            published < end,
        )
        .order_by(published.desc(), BrainDecision.id.desc())
        .limit(1)
    )


def _latest_signal(db: Session, symbol: str, start: datetime, end: datetime) -> int | None:
    return db.scalar(
        select(Signal.id)
        .join(Instrument, Instrument.id == Signal.instrument_id)
        .where(
            func.upper(Instrument.tradingsymbol) == symbol.upper(),
            Signal.signal_type == SignalType.BUY.value,
            Signal.created_at >= start,
            Signal.created_at < end,
        )
        .order_by(Signal.created_at.desc(), Signal.id.desc())
        .limit(1)
    )


def research_label(db: Session, brain_decision_id: int | None, signal_id: int | None) -> dict:
    """How to word a stored link (#697). The link itself is portfolio history and is kept whatever the
    idea was. `research_experiment` is true when everything linked is a research experiment: such a link is
    never worded as following a recommendation. A signal of another strategy is that strategy's own advice."""
    from swing_trade_ml.services import recommendation_status as rs

    statuses = []
    if brain_decision_id is not None:
        decision = db.get(BrainDecision, brain_decision_id)
        statuses.append(rs.classify_with_db(db, decision) if decision is not None else rs.unclassified())
    if signal_id is not None:
        signal = db.get(Signal, signal_id)
        statuses.append(rs.classify_signal(db, signal.features) if signal is not None else rs.unclassified())
    research = bool(statuses) and all(s is not None and s.status == rs.RESEARCH_EXPERIMENT for s in statuses)
    return {"research_experiment": research, "research_label": rs.RESEARCH_SHORT if research else None}


def find_many(
    db: Session, requests: Sequence[tuple[Hashable, str, datetime, bool]]
) -> dict[Hashable, Found]:
    """`find` for many buys at once: (key, symbol, executed_at, time_known) -> key -> Found. Two reads however
    many requests (the TRADE ideas and the BUY signals of all the symbols), then each request is answered in
    Python by the same window, newest-first order and "why not" rules."""
    if not requests:
        return {}
    symbols = {symbol for _k, symbol, _t, _known in requests}
    published = _published(BrainRun.finished_at, BrainRun.started_at)
    ideas: dict[str, list[tuple[datetime, int]]] = {}
    for symbol, when, idea_id in db.execute(
        select(BrainDecision.symbol, published, BrainDecision.id)
        .join(BrainRun, BrainRun.id == BrainDecision.run_id)
        .where(
            BrainDecision.symbol.in_(symbols),
            BrainDecision.kind == "idea",
            BrainDecision.word == "TRADE",
            BrainRun.status == "done",
        )
    ):
        ideas.setdefault(symbol, []).append((when, idea_id))
    signals: dict[str, list[tuple[datetime, int]]] = {}
    for symbol, when, signal_id in db.execute(
        select(func.upper(Instrument.tradingsymbol), Signal.created_at, Signal.id)
        .join(Instrument, Instrument.id == Signal.instrument_id)
        .where(
            func.upper(Instrument.tradingsymbol).in_({s.upper() for s in symbols}),
            Signal.signal_type == SignalType.BUY.value,
        )
    ):
        signals.setdefault(symbol, []).append((when, signal_id))

    def latest(items: list[tuple[datetime, int]], start: datetime, end: datetime) -> int | None:
        inside = [x for x in items if x[0] is not None and start <= x[0] < end]
        return max(inside)[1] if inside else None  # newest first, then the highest id

    far_past = datetime(2000, 1, 1, tzinfo=IST)
    out: dict[Hashable, Found] = {}
    for key, symbol, executed_at, time_known in requests:
        stop = cutoff(executed_at, time_known)
        start, _ = window(stop.date())
        mine, sigs = ideas.get(symbol, []), signals.get(symbol.upper(), [])
        idea, signal = latest(mine, start, stop), latest(sigs, start, stop)
        if idea is not None or signal is not None:
            out[key] = Found(REC_LINKED, None, idea, signal)
        elif latest(mine, far_past, start) or latest(sigs, far_past, start):
            out[key] = Found(REC_UNLINKED, R_EXPIRED)
        else:
            far_future = stop + timedelta(days=366)
            after = latest(mine, stop, far_future) or latest(sigs, stop, far_future)
            out[key] = Found(REC_UNLINKED, R_AFTER if after else R_NONE)
    return out


def find(db: Session, symbol: str, executed_at: datetime, time_known: bool) -> Found:
    """The recommendation (if any) that was out before a buy of `symbol` executed at `executed_at`."""
    return find_many(db, [(0, symbol, executed_at, time_known)])[0]


def _symbol_for_isin(db: Session, isin: str) -> str | None:
    return db.scalar(
        select(UserWatchlistItem.symbol)
        .where(UserWatchlistItem.groww_isin == isin)
        .order_by(UserWatchlistItem.id)
        .limit(1)
    )


def _group_start(db: Session, fill: GrowwFill) -> datetime:
    """Start of the order a fill belongs to: partial fills of one order share its first fill's time, so a
    later fill can never move the link to advice published between the first and the last fill."""
    if fill.groww_order_id:
        same = [GrowwFill.groww_order_id == fill.groww_order_id]
    else:
        same = [GrowwFill.trade_date == fill.trade_date, GrowwFill.groww_order_id.is_(None)]
    first = db.scalar(
        select(func.min(GrowwFill.traded_at)).where(
            GrowwFill.isin == fill.isin, GrowwFill.side == SIDE_BUY, *same
        )
    )
    return min(first, fill.traded_at) if first is not None else fill.traded_at


def link_fill(db: Session, fill: GrowwFill, symbol: str | None = None) -> Found:
    """The advice link of one buy fill. Stored on the fill by the caller (see `store_link`)."""
    if fill.side != SIDE_BUY:
        return Found(REC_UNLINKED, R_NONE)
    symbol = symbol or _symbol_for_isin(db, fill.isin)
    if symbol is None:
        return Found(REC_UNRESOLVED, R_NO_STOCK)
    start_at = _group_start(db, fill)
    found = find(db, symbol, start_at, fill.time_known)
    if found.state != REC_LINKED:
        return found
    # An earlier buy of the same stock (a different order) that the same advice was out for: this buy may
    # be adding to a lot, not following the advice. Not enough evidence to say: unresolved.
    prior = db.scalar(
        select(GrowwFill)
        .where(
            GrowwFill.isin == fill.isin,
            GrowwFill.side == SIDE_BUY,
            GrowwFill.traded_at < start_at,
            GrowwFill.groww_order_id.is_distinct_from(fill.groww_order_id),
        )
        .order_by(GrowwFill.traded_at.desc())
        .limit(1)
    )
    if prior is not None:
        before = find(db, symbol, prior.traded_at, prior.time_known)
        same_idea = (
            found.brain_decision_id is not None and before.brain_decision_id == found.brain_decision_id
        )
        same_signal = found.signal_id is not None and before.signal_id == found.signal_id
        if before.state == REC_LINKED and (same_idea or same_signal):
            return Found(REC_UNRESOLVED, R_EXISTING_LOT)
    return found


def store_link(fill: GrowwFill, found: Found) -> None:
    fill.rec_state = found.state
    fill.rec_reason = found.reason
    fill.rec_brain_decision_id = found.brain_decision_id
    fill.rec_signal_id = found.signal_id


def _buy_fill_time(db: Session, item: UserWatchlistItem) -> tuple[datetime, bool]:
    """When the item's buy executed, if a stored buy fill of its stock on the buy date says so; otherwise the
    buy date alone (judged at the open)."""
    day = item.added_at.astimezone(IST).date()
    if item.groww_isin:
        fill = db.scalar(
            select(GrowwFill)
            .where(
                GrowwFill.isin == item.groww_isin,
                GrowwFill.side == SIDE_BUY,
                GrowwFill.trade_date == day,
                GrowwFill.time_known.is_(True),
            )
            .order_by(GrowwFill.traded_at)
            .limit(1)
        )
        if fill is not None:
            return fill.traded_at, True
    return datetime.combine(day, time.min, tzinfo=IST), False


def link(db: Session, item: UserWatchlistItem) -> None:
    if not item.buy_date_known:
        item.rec_brain_decision_id = None
        item.rec_signal_id = None
        item.rec_state = UNKNOWN
        return
    executed_at, known = _buy_fill_time(db, item)
    found = find(db, item.symbol, executed_at, known)
    item.rec_brain_decision_id = found.brain_decision_id
    item.rec_signal_id = found.signal_id
    item.rec_state = FOLLOWED if found.state == REC_LINKED else OWN_PICK
