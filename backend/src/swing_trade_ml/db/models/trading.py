"""Trading domain: strategies, signals, orders, positions, trades, equity curve.

Every table here carries a `mode` column ("paper" or "live"). Paper and live
records share the same schema and the same code paths, so the day the switch is
flipped nothing about the logic changes — only which broker fills the order.
Queries always filter on `mode` so six months of paper results never pollute
live P&L, and the paper track record stays queryable afterwards.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import true as sa_true

from swing_trade_ml.core.enums import (
    OrderStatus,
    OrderType,
    PositionStatus,
    ProductType,
    SignalType,
    TradingMode,
)
from swing_trade_ml.db.base import Base, TimestampMixin


class Strategy(Base, TimestampMixin):
    """A configured strategy instance.

    `strategy_type` selects the implementation from the strategy registry;
    `params` holds that implementation's tunables as JSON so adding a knob to a
    strategy needs no migration.
    """

    __tablename__ = "strategies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    description: Mapped[str | None] = mapped_column(Text)

    # Key into the STRATEGY_REGISTRY, e.g. "sma_crossover" | "ml_swing"
    strategy_type: Mapped[str] = mapped_column(String(64), index=True)
    params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=True)

    is_active: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    mode: Mapped[str] = mapped_column(String(8), default=TradingMode.PAPER, index=True)

    # "auto" places real (paper/live) orders as today; "advisory" only ever
    # notifies with a recommendation — see services/execution.py. Never
    # auto-executed regardless of mode once set to advisory.
    execution_mode: Mapped[str] = mapped_column(String(16), server_default="auto", default="auto", index=True)

    # The owner's own book (real holdings, manual paper testing) or a strategy nobody has
    # classified yet. A plan member never sees an owner-private strategy's signals. Safe
    # default: unclassified = private until reviewed, so every creation path sets this
    # explicitly (False for member-facing brain / model / rule strategies).
    owner_private: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=sa_true(), nullable=False
    )

    # Opt-in: add another tranche to an already-open, currently-profitable
    # position instead of rejecting the entry outright. See services/risk.py
    # open_exposure_value().
    allow_pyramiding: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), default=False)

    # Empty means "every watchlisted instrument"
    symbols: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=True)

    # Per-strategy risk overrides; fall back to global settings when null
    max_positions: Mapped[int | None] = mapped_column(Integer)
    capital_allocation: Mapped[float | None] = mapped_column(Float)
    stop_loss_pct: Mapped[float | None] = mapped_column(Float)
    take_profit_pct: Mapped[float | None] = mapped_column(Float)
    # Caps how many NEW entries a scan acts on, ranked by confidence, even
    # when more position slots are free — null means uncapped (only
    # max_positions governs). See services/risk.rank_buy_candidates().
    max_daily_buys: Mapped[int | None] = mapped_column(Integer)

    signals: Mapped[list[Signal]] = relationship(back_populates="strategy")
    positions: Mapped[list[Position]] = relationship(back_populates="strategy")

    def __repr__(self) -> str:
        return f"<Strategy {self.name} type={self.strategy_type} active={self.is_active}>"


class Signal(Base, TimestampMixin):
    """A BUY/SELL/HOLD/EXIT recommendation produced by one strategy evaluation.

    Signals are recorded whether or not they are acted on. That is the point of
    the paper phase: a rejected signal (risk limit, low confidence) is as
    informative as an executed one when judging the strategy later.
    """

    __tablename__ = "signals"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    strategy_id: Mapped[int] = mapped_column(ForeignKey("strategies.id", ondelete="CASCADE"), index=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id", ondelete="CASCADE"), index=True)

    signal_type: Mapped[str] = mapped_column(String(8), default=SignalType.HOLD, index=True)
    mode: Mapped[str] = mapped_column(String(8), default=TradingMode.PAPER, index=True)

    price: Mapped[float] = mapped_column(Float)
    # Model probability (ml strategies) or a rule-based score in [0, 1]
    confidence: Mapped[float | None] = mapped_column(Float)

    suggested_quantity: Mapped[int | None] = mapped_column(Integer)
    stop_loss: Mapped[float | None] = mapped_column(Float)
    take_profit: Mapped[float | None] = mapped_column(Float)

    # Human-readable rationale — what the dashboard and Telegram message show
    reason: Mapped[str | None] = mapped_column(Text)
    # Indicator values / feature vector at signal time, for later post-mortems
    features: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=True)

    was_executed: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    rejection_reason: Mapped[str | None] = mapped_column(Text)

    # True when this was a recommendation only (strategy.execution_mode ==
    # "advisory") — distinct from a rejection: nothing blocked it, it just
    # wasn't auto-acted on. was_executed stays False either way.
    advisory_only: Mapped[bool] = mapped_column(
        Boolean, server_default=text("false"), default=False, index=True
    )

    # Outcome scoring — see ml/predict.py::evaluate_pending_signals. Only
    # signals with both stop_loss and take_profit set are ever scored;
    # horizon_days is copied from the model/strategy at generation time so
    # scoring stays correct even after the active model later changes.
    horizon_days: Mapped[int | None] = mapped_column(Integer)
    # Which model and run made this signal (#387). Nullable on purpose: rows written before these columns existed
    # stay NULL (unknown) and are never filled in by guess; a writer that knows them sets them.
    model_id: Mapped[int | None] = mapped_column(Integer)
    model_version: Mapped[str | None] = mapped_column(String(64))
    run_id: Mapped[str | None] = mapped_column(String(64))
    outcome: Mapped[str | None] = mapped_column(String(24), index=True)
    outcome_pct: Mapped[float | None] = mapped_column(Float)
    outcome_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)

    # One scan decision = one row (#360): strategy, stock, mode, type, horizon and trading session. NULL on rows
    # written before this column existed (never backfilled, never touched); the unique index below ignores them.
    signal_key: Mapped[str | None] = mapped_column(String(96))

    strategy: Mapped[Strategy] = relationship(back_populates="signals")
    instrument: Mapped[Any] = relationship("Instrument")
    orders: Mapped[list[Order]] = relationship(back_populates="signal")

    __table_args__ = (
        Index("ix_signals_scan", "mode", "signal_type", "generated_at"),
        Index(
            "uq_signals_signal_key",
            "signal_key",
            unique=True,
            postgresql_where=text("signal_key IS NOT NULL"),
        ),
    )

    def __repr__(self) -> str:
        return f"<Signal {self.signal_type} instrument={self.instrument_id} conf={self.confidence}>"


class Order(Base, TimestampMixin):
    """An order request and its lifecycle.

    In paper mode `broker_order_id` is a synthetic `PAPER-…` id; in live mode it
    is Zerodha's real order id. Everything else is identical.
    """

    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    signal_id: Mapped[int | None] = mapped_column(ForeignKey("signals.id", ondelete="SET NULL"), index=True)
    strategy_id: Mapped[int | None] = mapped_column(
        ForeignKey("strategies.id", ondelete="SET NULL"), index=True
    )
    position_id: Mapped[int | None] = mapped_column(
        ForeignKey("positions.id", ondelete="SET NULL"), index=True
    )
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id", ondelete="CASCADE"), index=True)

    broker_order_id: Mapped[str | None] = mapped_column(String(64), index=True)
    mode: Mapped[str] = mapped_column(String(8), default=TradingMode.PAPER, index=True)

    transaction_type: Mapped[str] = mapped_column(String(8))  # TransactionType
    order_type: Mapped[str] = mapped_column(String(8), default=OrderType.MARKET)
    product: Mapped[str] = mapped_column(String(8), default=ProductType.CNC)

    quantity: Mapped[int] = mapped_column(Integer)
    filled_quantity: Mapped[int] = mapped_column(Integer, default=0)
    price: Mapped[float | None] = mapped_column(Float)  # limit price, if any
    trigger_price: Mapped[float | None] = mapped_column(Float)  # for SL orders
    average_price: Mapped[float | None] = mapped_column(Float)  # realised fill price

    status: Mapped[str] = mapped_column(String(16), default=OrderStatus.PENDING, index=True)
    status_message: Mapped[str | None] = mapped_column(Text)

    # Why this exit was placed (ExitReason), stamped at placement on SELL
    # orders only. A live sell is finished later by reconciliation, which has
    # no other way back to the decision that placed it — without this every
    # reconciled exit was recorded as MANUAL, making a stop-loss, a target hit
    # and a time stop indistinguishable afterwards. Null on entries, and on a
    # sell the user initiated themselves, which genuinely is manual.
    exit_reason: Mapped[str | None] = mapped_column(String(24))

    # Simulated (paper) or actual (live) costs, so paper P&L stays honest
    brokerage: Mapped[float] = mapped_column(Float, default=0.0)
    taxes: Mapped[float] = mapped_column(Float, default=0.0)
    slippage: Mapped[float] = mapped_column(Float, default=0.0)

    placed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    filled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    signal: Mapped[Signal | None] = relationship(back_populates="orders")
    instrument: Mapped[Any] = relationship("Instrument")

    @property
    def total_cost(self) -> float:
        return self.brokerage + self.taxes

    def __repr__(self) -> str:
        return f"<Order {self.transaction_type} {self.quantity} inst={self.instrument_id} {self.status}>"


class Position(Base, TimestampMixin):
    """An open or closed holding.

    A swing position is opened by one entry order and closed by an exit order
    days later — or, for a strategy that books partial profit, by two exits —
    so it holds both sides plus the live mark-to-market fields the dashboard
    reads.
    """

    __tablename__ = "positions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    strategy_id: Mapped[int | None] = mapped_column(
        ForeignKey("strategies.id", ondelete="SET NULL"), index=True
    )
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id", ondelete="CASCADE"), index=True)

    mode: Mapped[str] = mapped_column(String(8), default=TradingMode.PAPER, index=True)
    status: Mapped[str] = mapped_column(String(8), default=PositionStatus.OPEN, index=True)

    # Shares CURRENTLY HELD while the position is open. A partial exit
    # (ExitReason.SCALE_OUT) reduces this in place; once the position is
    # closed it is restored to initial_quantity, so a closed row means "how
    # big this position was", exactly as every closed row before partial
    # exits existed did.
    #
    # Deliberately not a separate `quantity_remaining` column: cash
    # (brokers/paper.py get_available_cash), mark-to-market, holdings value,
    # pyramiding exposure (services/risk.py open_exposure_value) and the
    # Positions page all read `quantity` as "what is held right now". Keeping
    # that meaning leaves every one of them correct without a change, where a
    # new column would have to be threaded through each — and any reader
    # missed would silently value shares that were already sold.
    quantity: Mapped[int] = mapped_column(Integer)
    # Shares bought at entry, frozen. Null only on rows written before partial
    # exits existed and not yet backfilled (the migration backfills them).
    initial_quantity: Mapped[int | None] = mapped_column(Integer)
    # Set once the first-target partial sale has filled. It is the
    # "scale out once only" marker: check_exits never scales out a position
    # that already carries it.
    scaled_out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    entry_price: Mapped[float] = mapped_column(Float)
    entry_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)

    exit_price: Mapped[float | None] = mapped_column(Float)
    exit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    exit_reason: Mapped[str | None] = mapped_column(String(24))  # ExitReason

    # The ACTIVE stop — checked by check_exits(), and ratcheted upward as
    # highest_price advances (see services/execution.py's trail_stop()).
    stop_loss: Mapped[float | None] = mapped_column(Float)
    take_profit: Mapped[float | None] = mapped_column(Float)
    # Highest close seen since entry — the anchor for a trailing stop
    highest_price: Mapped[float | None] = mapped_column(Float)
    # The ATR-based distance the strategy set at entry, frozen. The trail
    # needs this as a fixed reference: once stop_loss itself starts moving,
    # "how far below the high should this trail" can't be recovered from it
    # alone.
    initial_stop_loss: Mapped[float | None] = mapped_column(Float)

    # The model's confidence at entry, and the most recent value seen since —
    # neither the stop-loss nor the target reacts to the thesis itself
    # weakening, only to price. See services/execution.py's confidence-decay
    # check: an early warning when confidence falls meaningfully below entry
    # without yet reaching the strategy's hard exit_confidence.
    entry_confidence: Mapped[float | None] = mapped_column(Float)
    last_confidence: Mapped[float | None] = mapped_column(Float)
    # Set the first time a decay alert fires, cleared again if confidence
    # recovers — so a fresh decline can alert again rather than staying
    # permanently silenced by one earlier warning.
    confidence_alert_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Refreshed by the mark-to-market job while the position is open
    current_price: Mapped[float | None] = mapped_column(Float)
    unrealized_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    # Net P&L banked so far, summed across every exit (a scaled-out position
    # has two). Null until the first exit.
    realized_pnl: Mapped[float | None] = mapped_column(Float)
    # While OPEN: the entry-side charges still attributable to the shares
    # held — a partial exit moves its pro-rata share onto that slice's Trade.
    # The paper cash ledger depends on exactly this meaning (locked capital =
    # entry_price * quantity + total_charges). Once CLOSED: every charge the
    # position ever paid, entry and all exits.
    total_charges: Mapped[float] = mapped_column(Float, default=0.0)

    # Set the first time check_exits() alerts on a triggered stop/target for
    # an advisory-mode position, so the 60s job sends exactly one alert
    # instead of re-notifying every minute until the user confirms the exit.
    advisory_alert_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Claimed just before a sell is sent, cleared when it settles — the latch
    # that makes selling the same shares twice impossible. Two things can
    # decide to exit one position: our own 60-second loop, and (once broker
    # stops exist) the broker. Timestamp rather than a boolean so a crash
    # between claiming and selling expires instead of stranding the position
    # below its stop forever — see execution.EXIT_CLAIM_TTL.
    exit_in_progress_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # The stop the BROKER holds for this position, once that exists (Zerodha
    # GTT). Today the stop-loss is only a comparison inside a job that runs
    # once a minute, so a gap while nothing of ours is running is unprotected;
    # these record the standing instruction that closes it. Written by nothing
    # yet — they ship with the same migration as the columns above so the
    # table is altered once rather than twice.
    broker_stop_id: Mapped[str | None] = mapped_column(String(64), index=True)
    broker_stop_trigger: Mapped[float | None] = mapped_column(Float)
    # Kept separately from `quantity`: a partial exit changes what we hold
    # without the broker's stop knowing, and the difference is exactly the
    # dangerous case — a stop still covering more shares than are left.
    broker_stop_qty: Mapped[int | None] = mapped_column(Integer)
    # NONE | ACTIVE | TRIGGERED | FAILED | CANCELLED — brokers.base's
    # BrokerStopState, stored as a plain string (importing that here would
    # close an import cycle through brokers/__init__).
    broker_stop_state: Mapped[str] = mapped_column(
        String(16), default="NONE", server_default="NONE", index=True
    )
    # Why placing or modifying the stop failed. A stop we believe is protecting
    # a position but isn't must be visible, not swallowed.
    broker_stop_error: Mapped[str | None] = mapped_column(Text)
    broker_stop_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    notes: Mapped[str | None] = mapped_column(Text)

    strategy: Mapped[Strategy | None] = relationship(back_populates="positions")
    instrument: Mapped[Any] = relationship("Instrument")

    __table_args__ = (Index("ix_positions_open", "mode", "status", "instrument_id"),)

    @property
    def invested_value(self) -> float:
        return self.entry_price * self.quantity

    @property
    def holding_days(self) -> int:
        end = self.exit_at or datetime.now(self.entry_at.tzinfo)
        return (end - self.entry_at).days

    def __repr__(self) -> str:
        return f"<Position inst={self.instrument_id} qty={self.quantity} {self.status}>"


class Trade(Base, TimestampMixin):
    """A completed round trip — the immutable record used for performance stats.

    Written once per EXIT: a position closed in one go writes one row, a
    scaled-out position writes one for the slice sold at the first target and
    another at the final close. Each row carries its own share of the entry
    charges, so summing rows never double-counts them. Positions get mutated (marked to
    market, stops trailed); this table never does, so backtest-style analytics
    read from a stable source.
    """

    __tablename__ = "trades"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    position_id: Mapped[int | None] = mapped_column(
        ForeignKey("positions.id", ondelete="SET NULL"), index=True
    )
    strategy_id: Mapped[int | None] = mapped_column(
        ForeignKey("strategies.id", ondelete="SET NULL"), index=True
    )
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id", ondelete="CASCADE"), index=True)

    mode: Mapped[str] = mapped_column(String(8), default=TradingMode.PAPER, index=True)
    symbol: Mapped[str] = mapped_column(String(64), index=True)  # denormalised for fast reporting

    quantity: Mapped[int] = mapped_column(Integer)
    entry_price: Mapped[float] = mapped_column(Float)
    exit_price: Mapped[float] = mapped_column(Float)
    entry_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    exit_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    holding_days: Mapped[int] = mapped_column(Integer, default=0)

    gross_pnl: Mapped[float] = mapped_column(Float)
    charges: Mapped[float] = mapped_column(Float, default=0.0)
    net_pnl: Mapped[float] = mapped_column(Float)
    return_pct: Mapped[float] = mapped_column(Float)

    exit_reason: Mapped[str | None] = mapped_column(String(24))
    is_win: Mapped[bool] = mapped_column(Boolean, index=True)

    def __repr__(self) -> str:
        return f"<Trade {self.symbol} pnl={self.net_pnl:.2f} ({self.return_pct:.2%})>"


class PositionScore(Base, TimestampMixin):
    """One day's strength score for one held position.

    The Positions page used to keep only the entry score and the latest one, so
    "91 -> 89 -> 80 -> 70 -> 50" could not be shown. One row per position per
    IST day: a second scan the same day replaces that day's row. A day with no
    scan simply has no row — the trail shows a gap, never yesterday's number.
    """

    __tablename__ = "position_score_history"
    __table_args__ = (UniqueConstraint("position_id", "as_of", name="uq_position_score_day"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    position_id: Mapped[int] = mapped_column(
        ForeignKey("positions.id", ondelete="CASCADE"), index=True
    )
    as_of: Mapped[date] = mapped_column(Date)
    score: Mapped[float] = mapped_column(Float)
    # strong | easing | weak — see services/score_history.py
    band: Mapped[str] = mapped_column(String(8))
    # Which model produced it, so a retrain shows up as a break in the trail
    # rather than a fake cliff.
    model_version: Mapped[str | None] = mapped_column(String(64))
    # A "score is falling" message already went out for this day.
    alerted: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), default=False)


class StockScore(Base, TimestampMixin):
    """One day's strength score for one stock, held or not.

    Same idea as PositionScore but per stock, so the stock page can show the
    trail for anything on the watchlist. One row per stock per model per IST day (a
    second scan by the same model replaces it); a day with no scan has no row, never a copy.
    """

    __tablename__ = "stock_score_history"
    __table_args__ = (
        UniqueConstraint("instrument_id", "as_of", "model_name", name="uq_stock_score_day_model"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(
        ForeignKey("instruments.id", ondelete="CASCADE"), index=True
    )
    as_of: Mapped[date] = mapped_column(Date)
    score: Mapped[float] = mapped_column(Float)
    # strong | easing | weak — see services/score_history.py
    band: Mapped[str] = mapped_column(String(8))
    model_version: Mapped[str | None] = mapped_column(String(64))
    # The model's name without its version ("swing_classifier"): one trail line per model, so a
    # different model's score can never be drawn as this stock's own change.
    model_name: Mapped[str] = mapped_column(String(64), default="", server_default="")


class PortfolioSnapshot(Base, TimestampMixin):
    """Daily equity-curve point.

    Drawdown and Sharpe cannot be reconstructed from trades alone — they need
    the value of the portfolio on days when nothing traded. One row per day per
    mode gives the dashboard its equity chart directly.
    """

    __tablename__ = "portfolio_snapshots"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    mode: Mapped[str] = mapped_column(String(8), default=TradingMode.PAPER, index=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)

    cash: Mapped[float] = mapped_column(Float)
    holdings_value: Mapped[float] = mapped_column(Float)
    total_value: Mapped[float] = mapped_column(Float)

    realized_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    unrealized_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    day_pnl: Mapped[float] = mapped_column(Float, default=0.0)

    open_positions: Mapped[int] = mapped_column(Integer, default=0)
    # Running peak of total_value, so drawdown is a subtraction not a window scan
    peak_value: Mapped[float] = mapped_column(Float, default=0.0)
    drawdown_pct: Mapped[float] = mapped_column(Float, default=0.0)

    __table_args__ = (Index("ix_snapshots_mode_ts", "mode", "ts"),)

    def __repr__(self) -> str:
        return f"<PortfolioSnapshot {self.mode} {self.ts:%Y-%m-%d} value={self.total_value:.2f}>"


class CapitalDeposit(Base, TimestampMixin):
    """Money the owner added to the paper account after it was first funded.

    The first funding is the PAPER_STARTING_CAPITAL setting; every later top-up is a row here.
    It keeps a top-up from being read as profit: cash grows by the amount, while day P&L,
    returns and the drawdown peak all take it out (services/capital.py).
    """

    __tablename__ = "capital_deposits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mode: Mapped[str] = mapped_column(String(8), default=TradingMode.PAPER, index=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    amount: Mapped[float] = mapped_column(Float)
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)

    def __repr__(self) -> str:
        return f"<CapitalDeposit {self.mode} {self.ts:%Y-%m-%d} ₹{self.amount:,.0f}>"
