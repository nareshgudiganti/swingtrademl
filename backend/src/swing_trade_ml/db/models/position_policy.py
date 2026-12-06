"""#697 L5: which policy and which score opened a position. A record only; trading code never reads it."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Float, ForeignKey, Integer, SmallInteger, String, func
from sqlalchemy.orm import Mapped, mapped_column

from swing_trade_ml.db.base import Base


class PositionPolicy(Base):
    """Written once, when a position is opened, and never updated.

    POSITION IDENTITY. A position is still one row per (mode, strategy, stock) while open; this table adds
    what opened it. A later buy into the same position changes nothing here. No row = not recorded (opened
    before L5, or the write failed); it is never backfilled or guessed. Any other NULL = not known.

    CAPITAL BOUNDARY. There is one account per mode. No column here is a budget: cash, slots, sector cap,
    drawdown halt and sizing are shared and do not look at a horizon. The duplicate-position check is per
    strategy, so two strategies can each hold the same stock.

    EXIT OWNERSHIP. Exits read the position's own `stop_loss`/`take_profit` (which trail and move) and the
    strategy's CURRENT params for the time limit and part-sale. The exit columns below are a snapshot of
    those at entry, for explaining later. Changing them changes nothing.
    """

    __tablename__ = "position_policies"

    position_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("positions.id", ondelete="CASCADE"), primary_key=True, autoincrement=False
    )
    strategy_type: Mapped[str] = mapped_column(String(32))
    # "bot" = exits are sold automatically; "owner" = exits only alert. As configured at entry.
    exit_owner: Mapped[str] = mapped_column(String(8))

    # Plain ids: the record outlives the rows it points at.
    signal_id: Mapped[int | None] = mapped_column(BigInteger)
    brain_run_id: Mapped[str | None] = mapped_column(String(40))
    brain_decision_id: Mapped[int | None] = mapped_column(BigInteger)
    evidence_class: Mapped[str | None] = mapped_column(String(24))  # recommendation | research_experiment

    # The score's identity, and the sessions it forecasts. Not the plan's horizon.
    model_id: Mapped[int | None] = mapped_column(Integer)
    model_name: Mapped[str | None] = mapped_column(String(128))
    model_version: Mapped[str | None] = mapped_column(String(64))
    score_horizon_days: Mapped[int | None] = mapped_column(SmallInteger)

    # The plan, only where one was decided (today: a Brain idea). Code only if the numbers match that policy.
    plan_horizon_days: Mapped[int | None] = mapped_column(SmallInteger)
    plan_policy_code: Mapped[str | None] = mapped_column(String(32))

    # Snapshot at entry. Percentages are fractions; the time limit is CALENDAR days.
    stop_price: Mapped[float | None] = mapped_column(Float)
    target_price: Mapped[float | None] = mapped_column(Float)
    scale_out_at_pct: Mapped[float | None] = mapped_column(Float)
    scale_out_fraction: Mapped[float] = mapped_column(Float)
    time_stop_days: Mapped[int] = mapped_column(Integer)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
