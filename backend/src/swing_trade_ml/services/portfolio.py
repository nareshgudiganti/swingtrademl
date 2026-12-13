"""Portfolio valuation, mark-to-market, and performance statistics."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from itertools import pairwise
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from swing_trade_ml.brokers import get_broker, paper_broker
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import PositionStatus, TradingMode
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.core.strategy_policy import NON_SCAN_STRATEGY_TYPES, outside_tester_book
from swing_trade_ml.db.models.market import Instrument, Quote
from swing_trade_ml.db.models.trading import PortfolioSnapshot, Position, Strategy, Trade
from swing_trade_ml.services import capital
from swing_trade_ml.services import report_metrics as rm

log = get_logger(__name__)

TRADING_DAYS_PER_YEAR = 252

# Trial boundaries are dates on the Indian trading calendar, so "from the 28th"
# has to mean midnight IST, not midnight UTC — the latter would pull in the
# final 5.5 hours of the 27th.
IST = ZoneInfo("Asia/Kolkata")

# The advisory strategy that hand-bought Zerodha shares are tracked under —
# the "My Holdings" book. It is always stored as mode="live", so anything
# that reports on the bot's OWN book has to exclude it by strategy rather
# than trusting the mode filter, or the two merge the day the bot goes live.
REAL_TRADING_STRATEGY_NAME = "real_trading"

_HAND_BOOK_STRATEGY_NAMES = (REAL_TRADING_STRATEGY_NAME, "tester_paper")


def exclude_real_trading(strategy_id_col: Any) -> Any:
    """A WHERE clause keeping only the bot's own rows. Rows with no strategy
    at all are the bot's: only `real_trading` marks a row as hand-bought."""
    real_ids = select(Strategy.id).where(Strategy.name == REAL_TRADING_STRATEGY_NAME)
    return or_(strategy_id_col.is_(None), strategy_id_col.not_in(real_ids))


def exclude_hand_books(strategy_id_col: Any) -> Any:
    """Bot book only — excludes My Holdings and manual paper testing."""
    excluded = select(Strategy.id).where(Strategy.name.in_(_HAND_BOOK_STRATEGY_NAMES))
    return or_(strategy_id_col.is_(None), strategy_id_col.not_in(excluded))


def open_positions_by_book(db: Session) -> dict[str, int]:
    """Open positions per book. The three books never mix: the bot's own book, the manual
    Testing (paper) book, and real Zerodha holdings tracked under `real_trading`."""

    def count(*where: Any) -> int:
        return int(
            db.execute(
                select(func.count(Position.id))
                .outerjoin(Strategy, Strategy.id == Position.strategy_id)
                .where(Position.status == PositionStatus.OPEN, *where)
            ).scalar_one()
        )

    is_testing = Strategy.strategy_type.in_(sorted(NON_SCAN_STRATEGY_TYPES))
    is_real = Strategy.name == REAL_TRADING_STRATEGY_NAME
    return {
        "bot": count(or_(Strategy.id.is_(None), ~(is_testing | is_real))),
        "testing": count(is_testing),
        "real": count(is_real),
    }


def portfolio_value_and_cash(
    db: Session, mode: str, *, bot_book_only: bool = False
) -> tuple[float, float]:
    """(total portfolio value, available cash).

    In paper mode both come from the simulated ledger; in live mode cash comes
    from the broker's real margin and holdings are valued at last price.

    Live-mode cash always reads real Kite margins directly — not through
    get_broker(), which only returns the Kite broker once the app's own
    TRADING_MODE is switched to live. A live-mode *advisory* strategy (real
    trades made manually, tracked for confidence/exposure only — never
    auto-executed) still needs its real cash figure while the app itself is
    still in the paper phase, so this can't wait on that global toggle.
    """
    stmt = select(Position).where(
        Position.mode == mode,
        Position.status == PositionStatus.OPEN,
        outside_tester_book(Position.strategy_id),
    )
    if bot_book_only:
        stmt = stmt.where(exclude_hand_books(Position.strategy_id))
    open_positions = list(db.execute(stmt).scalars().all())
    holdings_value = sum(
        (p.current_price or p.entry_price) * p.quantity for p in open_positions
    )

    if mode == TradingMode.PAPER:
        cash = paper_broker.get_available_cash(db)
    else:
        from swing_trade_ml.brokers.kite import kite_broker

        try:
            kite_broker.load_session(db)
            cash = kite_broker.get_margins(db).available_cash
        except Exception as exc:  # noqa: BLE001
            log.error("portfolio.margins_failed", error=str(exc))
            cash = 0.0

        # Money committed to a buy the broker has accepted but not yet filled
        # is not spendable, and Kite's margin figure can still show it as
        # available for a moment. Counting it twice is what let the rest of a
        # scan keep buying past the cash floor.
        from swing_trade_ml.services.risk import in_flight_buy_holdings

        cash -= sum(h.value for h in in_flight_buy_holdings(db, mode))

    return holdings_value + cash, cash


# A reading this far above the previous one cannot raise a position's highest
# price at once (it can still be shown). One wild reading (APOLLOHOSP near 8870
# on a day that never passed 8100) raised the highest price, which trailed the
# stop above the market and sold a healthy position. A real jump counts as
# soon as the next reading holds it, because that reading is compared with
# this one.
MAX_TICK_JUMP = 0.10


def record_price(position: Position, price: float) -> None:
    """Store the latest price, the unrealised profit and, when it is a believable
    new high, the highest price the trailing stop is measured from."""
    previous = position.current_price or position.entry_price
    position.current_price = price
    position.unrealized_pnl = (price - position.entry_price) * position.quantity
    believable = price <= previous * (1 + MAX_TICK_JUMP)
    if position.highest_price is None:
        position.highest_price = price if believable else max(previous, position.entry_price)
    elif price > position.highest_price and believable:
        position.highest_price = price


def mark_to_market(db: Session, mode: str | None = None) -> int:
    """Refresh `current_price` and unrealised P&L on open positions.

    Reads the cached `quotes` table rather than calling the broker: this runs
    frequently, and one bulk read beats N network calls.

    Positions belonging to an advisory strategy are marked regardless of the
    mode filter, matching what execution.check_exits already does. Without it
    a live-mode advisory book — real Zerodha holdings tracked here — is
    invisible while the broker sits in paper, so current_price never moves off
    the entry price and every one of those positions reads as exactly flat no
    matter what the market does. An explicit `mode` argument still narrows to
    that mode alone, for callers that genuinely mean one book.
    """
    broker_mode = mode or get_broker().mode
    scope = Position.mode == broker_mode
    if mode is None:
        scope = or_(
            scope,
            Position.strategy_id.in_(
                select(Strategy.id).where(Strategy.execution_mode == "advisory")
            ),
        )
    positions = list(
        db.execute(select(Position).where(scope, Position.status == PositionStatus.OPEN))
        .scalars()
        .all()
    )
    if not positions:
        return 0

    quotes = {
        row.instrument_id: row.last_price
        for row in db.execute(
            select(Quote).where(Quote.instrument_id.in_([p.instrument_id for p in positions]))
        ).scalars()
    }

    updated = 0
    for position in positions:
        price = quotes.get(position.instrument_id)
        if price is None:
            continue
        record_price(position, price)
        updated += 1

    if updated:
        db.commit()
    return updated


def take_snapshot(db: Session, mode: str | None = None) -> PortfolioSnapshot:
    """Write today's equity-curve point.

    Upserts on the calendar date so re-running the job replaces rather than
    duplicates the day's row.
    """
    mode = mode or get_broker().mode
    now = datetime.now(UTC)

    total_value, cash = portfolio_value_and_cash(db, mode)
    holdings_value = total_value - cash

    open_positions = list(
        db.execute(
            select(Position).where(
                Position.mode == mode,
                Position.status == PositionStatus.OPEN,
                outside_tester_book(Position.strategy_id),
            )
        )
        .scalars()
        .all()
    )
    unrealized = sum(p.unrealized_pnl for p in open_positions)
    realized = float(
        db.execute(
            select(func.coalesce(func.sum(Trade.net_pnl), 0.0)).where(Trade.mode == mode)
        ).scalar_one()
    )

    previous = db.execute(
        select(PortfolioSnapshot)
        .where(PortfolioSnapshot.mode == mode)
        .order_by(PortfolioSnapshot.ts.desc())
        .limit(1)
    ).scalar_one_or_none()

    # Money the owner added since the last snapshot raised the account value without being profit,
    # so it comes off the day's P&L and lifts the peak by the same amount (services/capital.py).
    deposits = _deposits(db, mode)
    starting = (
        settings.PAPER_STARTING_CAPITAL + sum(a for _, a in deposits)
        if mode == TradingMode.PAPER
        else total_value
    )
    flow = capital.added_between(deposits, previous.ts, now) if previous else 0.0
    day_pnl = total_value - previous.total_value - flow if previous else total_value - starting
    if trial_start(mode) is not None:
        # The stored peak_value of earlier rows carries the replaced run's high
        # (see drawdown_peak), so the trial's peak is rebuilt from its values.
        prior_peak = drawdown_peak(db, mode)
        peak = max(total_value, prior_peak if prior_peak is not None else starting)
    else:
        peak = max(total_value, previous.peak_value + flow if previous else starting)
    drawdown = (peak - total_value) / peak if peak else 0.0

    today = now.date()
    existing = None
    if previous and previous.ts.date() == today:
        existing = previous

    if existing:
        # Moved to now so a top-up made after the row was first written is counted once, not twice.
        existing.ts = now
        existing.cash = cash
        existing.holdings_value = holdings_value
        existing.total_value = total_value
        existing.realized_pnl = realized
        existing.unrealized_pnl = unrealized
        existing.day_pnl = day_pnl
        existing.open_positions = len(open_positions)
        existing.peak_value = peak
        existing.drawdown_pct = drawdown
        snapshot = existing
    else:
        snapshot = PortfolioSnapshot(
            mode=mode,
            ts=now,
            cash=cash,
            holdings_value=holdings_value,
            total_value=total_value,
            realized_pnl=realized,
            unrealized_pnl=unrealized,
            day_pnl=day_pnl,
            open_positions=len(open_positions),
            peak_value=peak,
            drawdown_pct=drawdown,
        )
        db.add(snapshot)

    db.commit()
    db.refresh(snapshot)
    log.info(
        "portfolio.snapshot",
        mode=mode,
        total_value=round(total_value, 2),
        drawdown=round(drawdown, 4),
    )
    return snapshot


def _deposits(db: Session, mode: str) -> list[tuple[datetime, float]]:
    """Top-ups to the paper account. Live money is the broker's own figure, so it has none here."""
    return capital.list_deposits(db, mode) if mode == TradingMode.PAPER else []


def trial_start(mode: str) -> datetime | None:
    """When the current clean paper trial opened, or None to measure all-time.

    Paper figures exist to answer one question — is the bot working *now* —
    and averaging in a run whose sizing, slot allocation and entry rules have
    since been replaced answers a question nobody asked. Live figures are
    never windowed: real money has no restarts.
    """
    if mode != TradingMode.PAPER or settings.PAPER_TRIAL_START_DATE is None:
        return None
    return datetime.combine(settings.PAPER_TRIAL_START_DATE, time.min, tzinfo=IST)


def before_trial_label(mode: str) -> str | None:
    """'Before the clean trial (28 Sep 2026)', or None when no trial boundary applies.

    Snapshots older than the boundary come from a paper record that measured a replaced
    system (its drawdown can be huge). Any display that still includes them says so."""
    boundary = trial_start(mode)
    if boundary is None:
        return None
    return f"Before the clean trial ({boundary.day} {boundary:%b %Y})"


def _opening_equity(db: Session, mode: str, since: datetime, fallback: float) -> float:
    """What the account was worth when the trial opened — the last snapshot
    before the boundary, so a windowed return measures the trial rather than
    every rupee made or lost since the account was funded.

    Falls back when the trial predates the equity curve (a fresh database, or
    a boundary set before the first snapshot), where the account's original
    funding IS its opening equity.
    """
    opening = db.execute(
        select(PortfolioSnapshot.total_value)
        .where(PortfolioSnapshot.mode == mode, PortfolioSnapshot.ts < since)
        .order_by(PortfolioSnapshot.ts.desc())
        .limit(1)
    ).scalar_one_or_none()
    return float(opening) if opening is not None else fallback


def _trial_peak(db: Session, mode: str, since: datetime, until: datetime | None = None) -> float | None:
    """The high-water mark of a trial: the equity it opened with, or any
    higher value recorded from `since` (up to `until`, when given). None when
    there is no snapshot at all to take a peak from."""
    # Every point is restated to today's capital, so a top-up neither creates nor hides a drawdown.
    deposits = _deposits(db, mode)
    opening = db.execute(
        select(PortfolioSnapshot.ts, PortfolioSnapshot.total_value)
        .where(PortfolioSnapshot.mode == mode, PortfolioSnapshot.ts < since)
        .order_by(PortfolioSnapshot.ts.desc())
        .limit(1)
    ).first()
    stmt = select(PortfolioSnapshot.ts, PortfolioSnapshot.total_value).where(
        PortfolioSnapshot.mode == mode, PortfolioSnapshot.ts >= since
    )
    if until is not None:
        stmt = stmt.where(PortfolioSnapshot.ts < until)
    rows = list(db.execute(stmt).all())
    if opening is not None:
        rows.append(opening)
    values = [capital.restate(float(v), ts, deposits) for ts, v in rows]
    return max(values) if values else None


def drawdown_peak(db: Session, mode: str) -> float | None:
    """The peak the 15% drawdown halt measures from.

    During a paper trial it is the trial's own high-water mark. Stored
    `peak_value` cannot be used for that: every row carries forward the
    highest value ever seen, so a trial opened ₹20K below the old run's
    ₹10,00,000 high would start life 2% "in drawdown" and halt 2% early.
    Outside a trial (live, or the setting cleared) it is the stored peak, as
    before."""
    since = trial_start(mode)
    if since is None:
        deposits = _deposits(db, mode)
        rows = db.execute(
            select(PortfolioSnapshot.ts, PortfolioSnapshot.peak_value).where(
                PortfolioSnapshot.mode == mode
            )
        ).all()
        peak = max((capital.restate(float(pv), ts, deposits) for ts, pv in rows if pv), default=0.0)
        return peak or None
    return _trial_peak(db, mode, since)


def _running_drawdowns(values: list[float], seed: float | None) -> list[float]:
    """Drawdown of each value from the running peak, starting from `seed`."""
    peak = seed or 0.0
    out = []
    for v in values:
        peak = max(peak, v)
        out.append((peak - v) / peak if peak else 0.0)
    return out


def closed_block_for(db: Session, trades: list[Trade]) -> dict[str, Any]:
    """`report_metrics.closed_block` for these closed trades, with each stock's permanent id (INT-02)."""
    from swing_trade_ml.services.identity.consumers import security_for_instruments

    ids = security_for_instruments(db, {t.instrument_id for t in trades})
    return rm.closed_block([(t.symbol, ids.get(t.instrument_id), t.net_pnl, bool(t.is_win)) for t in trades])


def performance_stats(
    db: Session,
    mode: str | None = None,
    *,
    bot_book_only: bool = False,
    all_time: bool = False,
) -> dict[str, Any]:
    """Aggregate performance over all closed trades plus the equity curve.

    This is the report the six-month paper phase is run to produce — the basis
    for deciding whether to go live at all.

    `bot_book_only` drops the hand-bought "My Holdings" rows, so the figures
    describe what the bot itself did. In paper mode that changes nothing (the
    My Holdings book is live), but once the bot is live it is the difference
    between "how is the bot doing" and "how is the account doing".

    One exception: the snapshot-derived stats at the bottom (drawdown, day
    P&L, Sharpe/Sortino) stay account-wide either way, because a snapshot
    stores one total per mode and has no column to split the books by. They
    would need a per-book snapshot row to honour this flag.

    Paper figures cover the current trial only (see trial_start) — closed
    trades, drawdown and the risk ratios alike, so every number on the page
    describes the same period. `all_time=True` restores the full record.
    Open positions are never windowed: what the account holds right now is
    the same fact whenever the trial began.

    What the trial window bounds in SQL: the closed trades (`exit_at >= since`) and the equity snapshots.
    What is read in full on purpose: the top-ups (`_deposits`: the opening equity needs every top-up made
    before the trial, and the money-in figure needs the ones since), the single last snapshot before the trial
    (a LIMIT 1 query, the opening equity) and the open positions (a state, not a date). Cutting any of these
    at the trial start would change a displayed number.
    """
    mode = mode or get_broker().mode
    since = None if all_time else trial_start(mode)

    # The manual testing book has its own capital and its own summary
    # (book=tester), so it is never part of the account's figures.
    trades_stmt = (
        select(Trade)
        .where(Trade.mode == mode, outside_tester_book(Trade.strategy_id))
        .order_by(Trade.exit_at)
    )
    positions_stmt = select(Position).where(
        Position.mode == mode,
        Position.status == PositionStatus.OPEN,
        outside_tester_book(Position.strategy_id),
    )
    if since is not None:
        trades_stmt = trades_stmt.where(Trade.exit_at >= since)
    if bot_book_only:
        trades_stmt = trades_stmt.where(exclude_hand_books(Trade.strategy_id))
        positions_stmt = positions_stmt.where(exclude_hand_books(Position.strategy_id))

    trades = list(db.execute(trades_stmt).scalars().all())
    total_value, cash = portfolio_value_and_cash(db, mode, bot_book_only=bot_book_only)
    open_positions = list(db.execute(positions_stmt).scalars().all())

    deposits = _deposits(db, mode)
    starting = settings.PAPER_STARTING_CAPITAL if mode == TradingMode.PAPER else total_value
    if since is not None:
        # Top-ups made before the trial opened are already inside the opening equity.
        starting = _opening_equity(
            db, mode, since, starting + sum(a for t, a in deposits if t <= since)
        )
        added = capital.added_since(deposits, since)
    else:
        added = sum(a for _, a in deposits)
    money_in = starting + added
    unrealized = sum(p.unrealized_pnl for p in open_positions)
    realized = rm.total(t.net_pnl for t in trades)

    stats: dict[str, Any] = {
        "mode": mode,
        # Named so the UI can say WHICH period these figures cover instead of
        # implying they are all-time. None means they genuinely are.
        "measured_since": since.date().isoformat() if since else None,
        "starting_capital": starting,
        # Top-ups since the figures began; they are never counted as profit.
        "money_added": added,
        "money_in": money_in,
        "total_value": total_value,
        "cash": cash,
        "holdings_value": total_value - cash,
        "realized_pnl": realized,
        "unrealized_pnl": unrealized,
        "total_pnl": realized + unrealized,
        # Profit divided by all the money put in (a late top-up dilutes it).
        "total_return_pct": (total_value / money_in - 1) if money_in else 0.0,
        "open_positions": len(open_positions),
        "total_trades": len(trades),
    }

    if trades:
        # Wins come from each trade's stored win flag; every other trade, a zero one included, is "not a win"
        # (report_metrics names how the other report paths treat zero).
        wl = rm.win_loss([t.net_pnl for t in trades], [t.is_win for t in trades])

        stats |= {
            "winning_trades": wl.wins,
            "losing_trades": wl.not_wins,
            "win_rate": wl.win_rate,
            "avg_win": wl.avg_win,
            "avg_loss": wl.avg_loss,
            "largest_win": wl.largest_win,
            "largest_loss": wl.largest_loss,
            # Gross profit per rupee of gross loss. Above 1.5 is a genuinely
            # tradeable edge; below 1.0 the strategy loses money by definition.
            "profit_factor": wl.profit_factor,
            "avg_holding_days": rm.mean_numpy([t.holding_days for t in trades]),
            "avg_return_pct": rm.mean_numpy([t.return_pct for t in trades]),
            "total_charges": rm.total(t.charges for t in trades),
            "expectancy": realized / len(trades),
        }
    else:
        stats |= {
            "winning_trades": 0, "losing_trades": 0, "win_rate": 0.0,
            "avg_win": 0.0, "avg_loss": 0.0, "profit_factor": 0.0,
            "avg_holding_days": 0.0, "avg_return_pct": 0.0,
            "total_charges": 0.0, "expectancy": 0.0,
        }

    stats["closed"] = closed_block_for(db, trades)  # the one closed-trades block; legacy fields stay

    snapshots_stmt = (
        select(PortfolioSnapshot)
        .where(PortfolioSnapshot.mode == mode)
        .order_by(PortfolioSnapshot.ts)
    )
    if since is not None:
        # The trial's own equity curve: a drawdown or Sharpe measured across
        # the boundary would describe the replaced system, not this one. Early
        # in a trial this leaves too few points to compute them at all, which
        # the `len(snapshots) > 1` branch below already reports as zeros —
        # honest, where a carried-over number would not be.
        snapshots_stmt = snapshots_stmt.where(PortfolioSnapshot.ts >= since)
    snapshots = list(db.execute(snapshots_stmt).scalars().all())
    if len(snapshots) > 1:
        values = np.array([s.total_value for s in snapshots], dtype=float)
        # Each step's return leaves out the money added during that step.
        flows = np.array(
            [capital.added_between(deposits, a.ts, b.ts) for a, b in pairwise(snapshots)], dtype=float
        )
        daily_returns = (values[1:] - flows) / values[:-1] - 1
        # The fair measure of the bot itself: steps chained, so a top-up cannot change it.
        stats["time_weighted_return_pct"] = float(
            capital.time_weighted_return([(s.ts, s.total_value) for s in snapshots], deposits)
        )
        if since is not None:
            # Rebuilt from the trial's own values: stored drawdown_pct was
            # measured against the replaced run's peak.
            drawdowns = _running_drawdowns(
                [capital.restate(s.total_value, s.ts, deposits) for s in snapshots],
                _trial_peak(db, mode, since, until=since),
            )
        else:
            drawdowns = [s.drawdown_pct for s in snapshots]
        stats["max_drawdown_pct"] = float(max(drawdowns))
        stats["current_drawdown_pct"] = float(drawdowns[-1])
        boundary = trial_start(mode)
        if since is None and boundary is not None:
            # All-time view: the figure above includes the replaced run, so label it, and
            # also give the clean trial's own worst fall (rebuilt from the trial's values).
            trial_values = [
                capital.restate(s.total_value, s.ts, deposits) for s in snapshots if s.ts >= boundary
            ]
            trial_peak = _trial_peak(db, mode, boundary, until=boundary)
            stats["max_drawdown_since_trial_pct"] = float(
                max(_running_drawdowns(trial_values, trial_peak), default=0.0)
            )
            stats["max_drawdown_label"] = (
                f"Includes history before the clean trial ({boundary.day} {boundary:%b %Y})"
            )
        stats["day_pnl"] = float(snapshots[-1].day_pnl)
        stats["day_pnl_pct"] = (
            float(snapshots[-1].day_pnl / snapshots[-2].total_value)
            if snapshots[-2].total_value
            else 0.0
        )

        std = daily_returns.std()
        # Annualised Sharpe, risk-free rate assumed zero. Over a six-month paper
        # run this is indicative only — the sample is too short to be a
        # statistically sound estimate.
        stats["sharpe_ratio"] = (
            float(daily_returns.mean() / std * np.sqrt(TRADING_DAYS_PER_YEAR)) if std else 0.0
        )
        downside = daily_returns[daily_returns < 0]
        stats["sortino_ratio"] = (
            float(daily_returns.mean() / downside.std() * np.sqrt(TRADING_DAYS_PER_YEAR))
            if len(downside) and downside.std()
            else 0.0
        )
    else:
        stats |= {
            "max_drawdown_pct": 0.0, "current_drawdown_pct": 0.0,
            "day_pnl": 0.0, "day_pnl_pct": 0.0, "time_weighted_return_pct": 0.0,
            "sharpe_ratio": 0.0, "sortino_ratio": 0.0,
        }

    stats["top_movers"] = sorted(
        (
            {
                "symbol": (db.get(Instrument, p.instrument_id) or Instrument()).tradingsymbol,
                "pnl": p.unrealized_pnl,
                "pnl_pct": (
                    (p.current_price or p.entry_price) / p.entry_price - 1 if p.entry_price else 0.0
                ),
            }
            for p in open_positions
        ),
        key=lambda d: abs(d["pnl"]),
        reverse=True,
    )

    return stats


def strategy_performance_stats(
    db: Session, strategy_id: int, since: datetime | None = None
) -> dict[str, Any]:
    """Win rate / profit factor / net P&L for one strategy's closed trades —
    the per-strategy counterpart to performance_stats() above, which is
    scoped by broker mode instead. Powers the Strategies tab's win-rate cards
    and the by-strategy Reports breakdown. `since` restricts to trades closed
    on/after that timestamp; omit for all-time.
    """
    stmt = select(Trade).where(Trade.strategy_id == strategy_id)
    if since is not None:
        stmt = stmt.where(Trade.exit_at >= since)
    trades = list(db.execute(stmt).scalars().all())

    if not trades:
        return {"trades": 0, "win_rate": 0.0, "profit_factor": 0.0, "net_pnl": 0.0}

    wl = rm.win_loss([t.net_pnl for t in trades], [t.is_win for t in trades])

    return {
        "trades": len(trades),
        "win_rate": wl.win_rate,
        "profit_factor": wl.profit_factor,
        "net_pnl": rm.total(t.net_pnl for t in trades),
    }


def recent_post_exit_watch(db: Session, mode: str, lookback_days: int = 21) -> list[dict[str, Any]]:
    """Trades closed recently, with how far the stock has moved since we sold.

    Feeds the daily Telegram digest so "did we exit too early or was it the
    right call" can be watched every day without opening the app — pushed
    instead of only pulled from the Trades page's post-exit columns. A row
    stays in the digest either while it's fresh (first week after the sell,
    so a same-day exit like GVT&D shows up immediately) or once it's moved
    enough to be worth flagging (5%+ either way); quiet, unremarkable older
    exits age out rather than cluttering every day's message.
    """
    cutoff = datetime.now(UTC) - timedelta(days=lookback_days)
    trades = list(
        db.execute(
            select(Trade)
            .where(Trade.mode == mode, Trade.exit_at >= cutoff)
            .order_by(Trade.exit_at.desc())
        )
        .scalars()
        .all()
    )
    if not trades:
        return []

    instrument_ids = {t.instrument_id for t in trades}
    live_prices = {
        q.instrument_id: q.last_price
        for q in db.execute(
            select(Quote).where(Quote.instrument_id.in_(instrument_ids))
        ).scalars()
    }

    from swing_trade_ml.db.models.market import Candle

    rows: list[dict[str, Any]] = []
    now = datetime.now(UTC)
    for t in trades:
        price = live_prices.get(t.instrument_id)
        if price is None:
            price = db.execute(
                select(Candle.close)
                .where(Candle.interval == "day", Candle.instrument_id == t.instrument_id)
                .order_by(Candle.ts.desc())
                .limit(1)
            ).scalar_one_or_none()
        if price is None or not t.exit_price:
            continue

        change_pct = (price - t.exit_price) / t.exit_price
        days_since_exit = (now - t.exit_at).days
        if days_since_exit > 7 and abs(change_pct) < 0.05:
            continue

        rows.append(
            {
                "symbol": t.symbol,
                "exit_price": t.exit_price,
                "exit_reason": t.exit_reason,
                "current_price": price,
                "change_pct": change_pct,
                "days_since_exit": days_since_exit,
            }
        )

    rows.sort(key=lambda r: abs(r["change_pct"]), reverse=True)
    return rows


def equity_curve(
    db: Session, mode: str | None = None, days: int = 180, *, all_time: bool = False
) -> list[dict[str, Any]]:
    """The equity chart's points, newest `days` first.

    Clipped to the current paper trial unless `all_time`, so the chart starts
    where the reported return starts instead of showing a climb and fall that
    belong to a replaced system.
    """
    mode = mode or get_broker().mode
    since = datetime.now(UTC) - timedelta(days=days)
    boundary = None if all_time else trial_start(mode)
    if boundary is not None:
        since = max(since, boundary)
    snapshots = list(
        db.execute(
            select(PortfolioSnapshot)
            .where(PortfolioSnapshot.mode == mode, PortfolioSnapshot.ts >= since)
            .order_by(PortfolioSnapshot.ts)
        )
        .scalars()
        .all()
    )
    trial_boundary = trial_start(mode)
    if boundary is not None:
        # Same rebuild as performance_stats: seed with the trial's peak up to
        # the first point shown, so a shorter `days` window agrees too.
        drawdowns = _running_drawdowns(
            [s.total_value for s in snapshots], _trial_peak(db, mode, boundary, until=since)
        )
    elif trial_boundary is not None:
        # All-time view: points before the trial keep their stored drawdown (labelled
        # `before_trial` below); points from the trial on are measured from the trial's own peak.
        drawdowns = []
        trial_vals = [s.total_value for s in snapshots if s.ts >= trial_boundary]
        rebuilt = iter(
            _running_drawdowns(trial_vals, _trial_peak(db, mode, trial_boundary, until=trial_boundary))
        )
        for s in snapshots:
            drawdowns.append(next(rebuilt) if s.ts >= trial_boundary else s.drawdown_pct)
    else:
        drawdowns = [s.drawdown_pct for s in snapshots]
    return [
        {
            "date": s.ts.date().isoformat(),
            "total_value": s.total_value,
            "cash": s.cash,
            "holdings_value": s.holdings_value,
            "day_pnl": s.day_pnl,
            "drawdown_pct": dd,
            "open_positions": s.open_positions,
            "before_trial": trial_boundary is not None and s.ts < trial_boundary,
        }
        for s, dd in zip(snapshots, drawdowns, strict=True)
    ]
