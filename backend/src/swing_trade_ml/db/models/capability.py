"""The owner's capability settings (#335): global off-switches and per-plan grants.

Both tables start empty, and an empty table means "inherit": the registry defaults
(core/capabilities.py) and the plans the owner already saved (subscription_plans) decide, exactly
as before. Every change is written through services/capabilities.py together with one audit_log row.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, String, text
from sqlalchemy.orm import Mapped, mapped_column

from swing_trade_ml.db.base import Base, utcnow


class CapabilityOverride(Base):
    """An admin override: the capability is switched OFF for everyone. No row = inherit. An override can only
    narrow, so "off" is the only state stored."""

    __tablename__ = "capability_overrides"
    __table_args__ = (CheckConstraint("state = 'off'", name="ck_capability_overrides_state"),)

    capability_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    state: Mapped[str] = mapped_column(String(8))
    reason: Mapped[str | None] = mapped_column(String(200))
    updated_by: Mapped[str | None] = mapped_column(String(128))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), default=utcnow, onupdate=utcnow
    )


class PlanCapability(Base):
    """One plan's grant for one plan capability.

    No row = the plan's saved setting, else the registry default."""

    __tablename__ = "plan_capabilities"

    plan_key: Mapped[str] = mapped_column(String(16), primary_key=True)
    capability_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    allowed: Mapped[bool] = mapped_column(Boolean)
    reason: Mapped[str | None] = mapped_column(String(200))
    updated_by: Mapped[str | None] = mapped_column(String(128))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), default=utcnow, onupdate=utcnow
    )
