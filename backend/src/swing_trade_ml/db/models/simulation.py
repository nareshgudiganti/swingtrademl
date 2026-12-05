# ruff: noqa: E501 (long explanatory lines)
"""Persistence for the research paper simulation (#321, #379): synthetic portfolios, their daily ledger rows, fills,
exits, blocked decisions and the rules that were NOT applied.

Everything in these tables is SYNTHETIC. There is no `user_id` anywhere and no foreign key to a user or an account:
a simulated portfolio belongs to a fictional persona key (`syn-001`), never to a real person, so no customer screen
can reach it. `synthetic` is stamped true and the database refuses anything else. The only code that WRITES these
tables is `simulation/store.py`, the only code that imports these models. They are read by the store and by
`services/paper_observatory.py` (the owner's read-only page, through reflected tables and SELECTs only). A test pins
both rules.

Every row that came from a decision carries the permanent stock id (`security_id`, #389), what it was decided from
(exactly one of: the horizon record, `horizon_record_id`, #387; the stored prediction with its provenance class,
`prediction_id`, #284; or, for momentum, which has neither, the rule reference `rule_ref`), the policy and the rule
version, so a result traces stock -> record, prediction or rule -> policy and rule version -> simulated fill.

The schema is versioned (`sim_runs.schema_version`). Nothing here is read by trading, sizing, exits, orders or the
brain, and no job writes to it yet.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from swing_trade_ml.db.base import Base

SCHEMA_VERSION = 1
POLICIES = ("momentum", "model_only", "brain_filtered")
# Every fill, exit and block traces somewhere: momentum to the rule and version that made the pick, the other policies to
# the horizon record they were decided from (and to nothing else).
# Since simulation03 a non-momentum row may cite a stored prediction (`prediction_id`, the Brain-plan runs) instead of a
# horizon record: exactly one of the two. A row that cites a prediction names its provenance class.
TRACE_CHECK = (
    "(policy = 'momentum' AND rule_ref IS NOT NULL AND prediction_id IS NULL) "
    "OR (policy <> 'momentum' AND rule_ref IS NULL "
    "AND (horizon_record_id IS NOT NULL) <> (prediction_id IS NOT NULL))"
)
PROVENANCE = ("original_stored", "unverified", "post_training_replay", "reconstructed", "forward_paper")
PROVENANCE_CHECK = (
    "provenance IS NULL OR provenance IN "
    "('original_stored','unverified','post_training_replay','reconstructed','forward_paper')"
)
PREDICTION_PROVENANCE_CHECK = "prediction_id IS NULL OR provenance IS NOT NULL"
MODE_SOURCE_CHECK = "IN ('recorded','derived','unknown','')"
BLOCK_CAUSES = ("brain_word", "risk_gate", "account_rule", "")


class SimRun(Base):
    """One simulation run: one rule version over one set of sessions. A run never mixes rule versions."""

    __tablename__ = "sim_runs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_key: Mapped[str] = mapped_column(String(64), unique=True)
    schema_version: Mapped[int] = mapped_column(SmallInteger, default=SCHEMA_VERSION, server_default="1")
    rule_version: Mapped[str] = mapped_column(String(32))  # for example hz-rules-v1:5D
    research_config_version: Mapped[str] = mapped_column(String(32))
    research_only: Mapped[bool] = mapped_column(Boolean)
    horizon_days: Mapped[int] = mapped_column(SmallInteger)
    # Momentum's declared universe: the security ids (sorted JSON list) and its sha256, so the run can be reproduced.
    momentum_universe: Mapped[str | None] = mapped_column(Text)
    momentum_universe_sha256: Mapped[str | None] = mapped_column(String(64))
    synthetic: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    first_session: Mapped[date | None] = mapped_column(Date)
    last_session: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # simulation03 (#284 G10): which policy and model made the run, and what kind of window it is. NULL on runs stored
    # before it (and on runs that do not name them).
    policy_version: Mapped[str | None] = mapped_column(String(32))
    prediction_horizon_days: Mapped[int | None] = mapped_column(SmallInteger)
    holding_period_sessions: Mapped[int | None] = mapped_column(SmallInteger)
    model_id: Mapped[int | None] = mapped_column(
        BigInteger
    )  # ml_models.id, no foreign key (research isolation)
    model_name: Mapped[str | None] = mapped_column(String(128))
    model_version: Mapped[str | None] = mapped_column(String(32))
    model_role: Mapped[str | None] = mapped_column(String(8))
    model_train_end: Mapped[date | None] = mapped_column(Date)
    run_kind: Mapped[str | None] = mapped_column(String(12))  # historical | forward
    limitations: Mapped[list | None] = mapped_column(
        JSONB
    )  # plain-English replay limitations (spec section 9)
    mode_source_counts: Mapped[dict | None] = mapped_column(JSONB)  # recorded / derived / unknown sessions
    provenance_counts: Mapped[dict | None] = mapped_column(JSONB)  # provenance class -> decisions

    __table_args__ = (
        CheckConstraint("horizon_days IN (5, 10, 15)", name="ck_sim_runs_horizon"),
        CheckConstraint("synthetic", name="ck_sim_runs_synthetic"),
        CheckConstraint(
            "run_kind IS NULL OR run_kind IN ('historical','forward')", name="ck_sim_runs_run_kind"
        ),
    )


class SimPortfolio(Base):
    """One of the 100 fictional portfolios of a run (99 compared, 1 validation)."""

    __tablename__ = "sim_portfolios"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("sim_runs.id", ondelete="RESTRICT"), index=True)
    persona_key: Mapped[str] = mapped_column(String(16))
    setup_key: Mapped[str] = mapped_column(String(16))
    policy: Mapped[str] = mapped_column(String(16))
    balance_inr: Mapped[int] = mapped_column(BigInteger)
    start_offset: Mapped[int] = mapped_column(SmallInteger)
    counts_in_comparison: Mapped[bool] = mapped_column(Boolean)  # False for the validation portfolio only
    rule_version: Mapped[str] = mapped_column(String(32))
    research_only: Mapped[bool] = mapped_column(Boolean)
    synthetic: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("run_id", "persona_key", name="uq_sim_portfolios_persona"),
        # at most one validation portfolio per run, and it is the only one outside the comparison
        Index(
            "uq_sim_portfolios_one_validation",
            "run_id",
            unique=True,
            postgresql_where=text("NOT counts_in_comparison"),
        ),
        CheckConstraint(
            "policy IN ('momentum','model_only','brain_filtered')", name="ck_sim_portfolios_policy"
        ),
        CheckConstraint("balance_inr > 0", name="ck_sim_portfolios_balance"),
        CheckConstraint("start_offset >= 0", name="ck_sim_portfolios_offset"),
        CheckConstraint("synthetic", name="ck_sim_portfolios_synthetic"),
    )


class SimNotApplied(Base):
    """An app rule this portfolio's run did NOT apply, stated in words, so nothing claims it was applied."""

    __tablename__ = "sim_not_applied"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    portfolio_id: Mapped[int] = mapped_column(
        ForeignKey("sim_portfolios.id", ondelete="RESTRICT"), index=True
    )
    rule_text: Mapped[str] = mapped_column(String(255))

    __table_args__ = (UniqueConstraint("portfolio_id", "rule_text", name="uq_sim_not_applied"),)


class SimDay(Base):
    """One portfolio's closing state for one session: cash, equity and whether the drawdown halt was on."""

    __tablename__ = "sim_days"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    portfolio_id: Mapped[int] = mapped_column(ForeignKey("sim_portfolios.id", ondelete="RESTRICT"))
    session_date: Mapped[date] = mapped_column(Date)
    cash: Mapped[float] = mapped_column(Float)
    equity: Mapped[float] = mapped_column(Float)
    halted: Mapped[bool] = mapped_column(Boolean)
    market_mode: Mapped[str] = mapped_column(String(24), default="", server_default="")
    rule_version: Mapped[str] = mapped_column(String(32))
    research_only: Mapped[bool] = mapped_column(Boolean)
    # where `market_mode` came from: recorded | derived | unknown, '' when the run gave no source (simulation03)
    market_mode_source: Mapped[str] = mapped_column(String(12), default="", server_default="")
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("portfolio_id", "session_date", name="uq_sim_days_key"),
        CheckConstraint("cash >= 0", name="ck_sim_days_cash_not_negative"),
        CheckConstraint(f"market_mode_source {MODE_SOURCE_CHECK}", name="ck_sim_days_mode_source"),
    )


class SimFill(Base):
    """A simulated buy. `horizon_record_id` is the recommendation it was decided from (empty for momentum)."""

    __tablename__ = "sim_fills"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    portfolio_id: Mapped[int] = mapped_column(ForeignKey("sim_portfolios.id", ondelete="RESTRICT"))
    session_date: Mapped[date] = mapped_column(Date)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id", ondelete="RESTRICT"), index=True)
    symbol: Mapped[str] = mapped_column(String(64))  # display only
    horizon_record_id: Mapped[int | None] = mapped_column(
        ForeignKey("horizon_records.id", ondelete="RESTRICT"), index=True
    )
    rule_ref: Mapped[str | None] = mapped_column(
        String(64)
    )  # momentum: rule name and version, in place of a record
    policy: Mapped[str] = mapped_column(String(16))
    rule_version: Mapped[str] = mapped_column(String(32))
    qty: Mapped[int] = mapped_column(Integer)
    price: Mapped[float] = mapped_column(Float)
    charges: Mapped[float] = mapped_column(Float)
    cost: Mapped[float] = mapped_column(Float)
    # simulation03: the stored prediction the row was decided from (no foreign key: research isolation, and
    # predictions may be pruned) and its provenance class. `created_at` is NULL on rows stored before simulation03.
    prediction_id: Mapped[int | None] = mapped_column(BigInteger)
    provenance: Mapped[str | None] = mapped_column(String(24))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("portfolio_id", "session_date", "security_id", name="uq_sim_fills_key"),
        CheckConstraint("qty > 0", name="ck_sim_fills_qty"),
        CheckConstraint("policy IN ('momentum','model_only','brain_filtered')", name="ck_sim_fills_policy"),
        CheckConstraint(TRACE_CHECK, name="ck_sim_fills_trace"),
        CheckConstraint(PROVENANCE_CHECK, name="ck_sim_fills_provenance"),
        CheckConstraint(PREDICTION_PROVENANCE_CHECK, name="ck_sim_fills_prediction_provenance"),
    )


class SimExit(Base):
    """A simulated sale (stop, half-out, target or horizon), tied to the record its buy came from."""

    __tablename__ = "sim_exits"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    portfolio_id: Mapped[int] = mapped_column(ForeignKey("sim_portfolios.id", ondelete="RESTRICT"))
    session_date: Mapped[date] = mapped_column(Date)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id", ondelete="RESTRICT"), index=True)
    symbol: Mapped[str] = mapped_column(String(64))
    horizon_record_id: Mapped[int | None] = mapped_column(
        ForeignKey("horizon_records.id", ondelete="RESTRICT")
    )
    rule_ref: Mapped[str | None] = mapped_column(String(64))
    policy: Mapped[str] = mapped_column(String(16))
    rule_version: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(String(12))
    qty: Mapped[int] = mapped_column(Integer)
    price: Mapped[float] = mapped_column(Float)
    proceeds: Mapped[float] = mapped_column(Float)
    stale: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # simulation03: the stored prediction the row was decided from (no foreign key: research isolation, and
    # predictions may be pruned) and its provenance class. `created_at` is NULL on rows stored before simulation03.
    prediction_id: Mapped[int | None] = mapped_column(BigInteger)
    provenance: Mapped[str | None] = mapped_column(String(24))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("portfolio_id", "session_date", "security_id", "reason", name="uq_sim_exits_key"),
        CheckConstraint("qty > 0", name="ck_sim_exits_qty"),
        CheckConstraint("reason IN ('stop','half_out','target','horizon')", name="ck_sim_exits_reason"),
        CheckConstraint(TRACE_CHECK, name="ck_sim_exits_trace"),
        CheckConstraint(PROVENANCE_CHECK, name="ck_sim_exits_provenance"),
        CheckConstraint(PREDICTION_PROVENANCE_CHECK, name="ck_sim_exits_prediction_provenance"),
    )


class SimBlock(Base):
    """A pick that was NOT bought, with the plain reason. `seq` is its order within the day."""

    __tablename__ = "sim_blocks"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    portfolio_id: Mapped[int] = mapped_column(ForeignKey("sim_portfolios.id", ondelete="RESTRICT"))
    session_date: Mapped[date] = mapped_column(Date)
    seq: Mapped[int] = mapped_column(SmallInteger)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id", ondelete="RESTRICT"), index=True)
    symbol: Mapped[str] = mapped_column(String(64))
    horizon_record_id: Mapped[int | None] = mapped_column(
        ForeignKey("horizon_records.id", ondelete="RESTRICT")
    )
    rule_ref: Mapped[str | None] = mapped_column(String(64))
    policy: Mapped[str] = mapped_column(String(16))
    rule_version: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(String(255))
    # simulation03: the stored prediction the row was decided from (no foreign key: research isolation, and
    # predictions may be pruned) and its provenance class. `created_at` is NULL on rows stored before simulation03.
    prediction_id: Mapped[int | None] = mapped_column(BigInteger)
    provenance: Mapped[str | None] = mapped_column(String(24))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # who held the pick back: the Brain's word, M07's risk gate, or the simulated account's own rules ('' = not
    # recorded, rows stored before simulation03)
    cause: Mapped[str] = mapped_column(String(12), default="", server_default="")

    __table_args__ = (
        UniqueConstraint("portfolio_id", "session_date", "seq", name="uq_sim_blocks_key"),
        CheckConstraint(TRACE_CHECK, name="ck_sim_blocks_trace"),
        CheckConstraint(PROVENANCE_CHECK, name="ck_sim_blocks_provenance"),
        CheckConstraint(PREDICTION_PROVENANCE_CHECK, name="ck_sim_blocks_prediction_provenance"),
        CheckConstraint("cause IN ('brain_word','risk_gate','account_rule','')", name="ck_sim_blocks_cause"),
    )


class SimMark(Base):
    """An open position at the close of a session, marked at the last close (stale when there was no bar)."""

    __tablename__ = "sim_marks"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    portfolio_id: Mapped[int] = mapped_column(ForeignKey("sim_portfolios.id", ondelete="RESTRICT"))
    session_date: Mapped[date] = mapped_column(Date)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id", ondelete="RESTRICT"), index=True)
    symbol: Mapped[str] = mapped_column(String(64))
    qty: Mapped[int] = mapped_column(Integer)
    mark: Mapped[float] = mapped_column(Float)
    value: Mapped[float] = mapped_column(Float)
    half_done: Mapped[bool] = mapped_column(Boolean)
    stale: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("portfolio_id", "session_date", "security_id", name="uq_sim_marks_key"),
        CheckConstraint("qty > 0", name="ck_sim_marks_qty"),
    )


class SimNotRanked(Base):
    """A stock the run declared for Momentum that was NOT ranked, with the plain reason (for example "no stored prices in
    window"). Written once per run and stock, so a declared stock is never silently dropped."""

    __tablename__ = "sim_not_ranked"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("sim_runs.id", ondelete="RESTRICT"), index=True)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id", ondelete="RESTRICT"), index=True)
    reason: Mapped[str] = mapped_column(String(255))

    __table_args__ = (UniqueConstraint("run_id", "security_id", name="uq_sim_not_ranked_key"),)


class SimBrainDay(Base):
    """The replayed Brain's day for one Brain-filtered portfolio (simulation03, #284 G10): its own banner, where the
    governing market mode came from, the ideas M07 approved (in its order), every idea held back with the cause and the
    Brain's reason, and the modules whose fallback answered. Written by `simulation/store.py` only."""

    __tablename__ = "sim_brain_days"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    portfolio_id: Mapped[int] = mapped_column(ForeignKey("sim_portfolios.id", ondelete="RESTRICT"))
    session_date: Mapped[date] = mapped_column(Date)
    banner: Mapped[str] = mapped_column(String(24))
    mode_source: Mapped[str] = mapped_column(String(12), default="", server_default="")
    approved: Mapped[list] = mapped_column(JSONB)
    held_back: Mapped[list] = mapped_column(JSONB)
    dropped: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("portfolio_id", "session_date", name="uq_sim_brain_days_key"),
        CheckConstraint(f"mode_source {MODE_SOURCE_CHECK}", name="ck_sim_brain_days_mode_source"),
    )


# The tables of migration simulation01. The ones added by simulation02 and simulation03 are listed apart.
SIM_TABLES_02 = ("sim_not_ranked",)
SIM_TABLES_03 = ("sim_brain_days",)

SIM_TABLES = (
    "sim_runs",
    "sim_portfolios",
    "sim_not_applied",
    "sim_days",
    "sim_fills",
    "sim_exits",
    "sim_blocks",
    "sim_marks",
)
