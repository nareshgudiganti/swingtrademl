# ruff: noqa: E501 (long plain-English text)
"""The 15:45 scan's "not scored, and why" record (V2-M01-T03 S2).

After the scan has finished all its trading work, this writes one add-only score-ledger row (source `v1_scan`, the
scan's own key `v1:<session>`) for each stock of an active model strategy's universe that has no score for the session:
`stale` (newest price bar older than the session), `missing` (no price history at all) or `no_score` (a current stock the
model gave no score, with the history count when that is the reason). Before this, such a stock left no trace.

Rules (owner, 22 Dec 2026):
* Additive and forward-only: only the session being scanned, never a backfill, no migration (existing table and
  columns), a changed answer is the ledger's next revision, a retry is a no-op.
* Changes no score, signal, order, position or scan decision. It runs after the strategies, the tester and tracker
  scoring, and the scan record. It never raises into the scan (`record_unscored_safely`).
* The universe is each strategy's own (`engine.eligible_instruments`, the function the scan itself uses) and the strategies
  are chosen by the same rule as `engine.run_all_active` (pinned by a test). It only reads the frozen engine.
* No stock identity is ever created here (a stock without one is counted and left alone).
"""

from __future__ import annotations

import contextlib
from collections import Counter
from datetime import date, datetime
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from swing_trade_ml.brokers import get_broker
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.core.strategy_policy import NON_SCAN_STRATEGY_TYPES, STAGED_TYPES
from swing_trade_ml.db.models.market import Candle
from swing_trade_ml.db.models.trading import Strategy
from swing_trade_ml.ml import real_question
from swing_trade_ml.ml.registry import get_active_model
from swing_trade_ml.services import engine
from swing_trade_ml.services.identity import consumers, ledger
from swing_trade_ml.strategies import get_strategy

log = get_logger(__name__)

SOURCE = "v1_scan"
MODEL_STRATEGY_TYPE = "ml_swing"  # the scan strategy that produces model scores
STATEMENT_TIMEOUT = "10s"


def scanned_strategies(db: Session) -> list[Strategy]:
    """The strategies `engine.run_all_active` scans (same rule; pinned by test_scan_unscored_evidence)."""
    mode = get_broker().mode
    return list(
        db.execute(
            select(Strategy).where(
                Strategy.is_active.is_(True),
                Strategy.strategy_type.not_in(sorted(STAGED_TYPES | NON_SCAN_STRATEGY_TYPES)),
                (Strategy.mode == mode)
                | (Strategy.execution_mode == "advisory")
                | (Strategy.strategy_type == "long_term_value"),
            )
        )
        .scalars()
        .all()
    )


def _newest_and_count(db: Session, instrument_ids: list[int]) -> dict[int, tuple[date | None, int]]:
    out: dict[int, tuple[date | None, int]] = {}
    for iid, newest, n in db.execute(
        select(Candle.instrument_id, func.max(Candle.ts), func.count())
        .where(Candle.interval == "day", Candle.instrument_id.in_(instrument_ids))
        .group_by(Candle.instrument_id)
    ):
        out[iid] = (newest.astimezone(IST).date(), int(n))
    return out


def _why(session: date, newest: date | None, bars: int, needed: int) -> tuple[str, str, str]:
    """(ledger status, reason code, plain-English note) for a stock with no score this session."""
    if newest is None:
        return "missing", "no_price", "not scored: no price history for this stock"
    if newest < session:
        return (
            "stale",
            "stale_bar",
            f"not scored: newest price bar is from {newest}, older than the {session} session",
        )
    if bars < needed:
        return "no_score", "short_history", f"not scored: only {bars} price bars, the model needs {needed}"
    return (
        "no_score",
        "no_score",
        "not scored: the model gave no score for this stock (its inputs were incomplete or the check failed)",
    )


def record_unscored(db: Session, session: date, now: datetime | None = None) -> dict[str, Any]:
    """Write the gap rows for `session`; returns counts. Does not commit. May raise: use `record_unscored_safely`."""
    report: dict[str, Any] = {"ok": True, "session": session.isoformat(), "written": 0, "no_identity": 0,
                              "reasons": Counter(), "strategies": 0}  # fmt: skip
    seen: set[tuple[int, str, str]] = set()
    for strategy in scanned_strategies(db):
        if strategy.strategy_type != MODEL_STRATEGY_TYPE:
            continue
        impl = get_strategy(strategy)
        model = get_active_model(db, real_question.resolve_model_name(impl.params.get("model_name")))
        if model is None:
            continue
        report["strategies"] += 1
        instruments = engine.eligible_instruments(db, strategy)
        if not instruments:
            continue
        ids = [i.id for i in instruments]
        securities = consumers.security_for_instruments(db, ids)
        sec_by_instrument = {i: s for i, s in securities.items() if s is not None}
        report["no_identity"] += sum(1 for i in ids if securities.get(i) is None)
        states = ledger.session_state(
            db, sec_by_instrument.values(), session, horizon_days=model.prediction_horizon_days,
            source=SOURCE, model_name=model.name,
        )  # fmt: skip
        facts = _newest_and_count(db, ids)
        for inst_id, sec_id in sec_by_instrument.items():
            if states.get(sec_id) is not None:  # scored, or already a recorded gap: leave it
                continue
            key = (sec_id, model.name, model.version)
            if key in seen:
                continue
            seen.add(key)
            newest, bars = facts.get(inst_id, (None, 0))
            status, code, note = _why(session, newest, bars, impl.min_bars_required())
            result = ledger.append_missing(
                db, security_id=sec_id, session_date=session, source=SOURCE, reason=note,
                horizon_days=model.prediction_horizon_days, model_name=model.name, model_version=model.version,
                scan_key=f"v1:{session.isoformat()}", status=status,
            )  # fmt: skip
            report["reasons"][code] += 1
            report["written"] += 1 if result.created else 0
    report["reasons"] = dict(report["reasons"])
    return report


def record_unscored_safely(db: Session, session: date, now: datetime | None = None) -> dict[str, Any]:
    """`record_unscored` inside a savepoint and a short statement timeout; commits on success; NEVER raises.
    On any failure it rolls its own work back, logs only the error kind, and returns `{"ok": False}`."""
    try:
        with db.begin_nested():
            db.execute(text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"))
            report = record_unscored(db, session, now)
        db.commit()
        log.info(
            "scan_gaps.recorded",
            session=report["session"],
            written=report["written"],
            reasons=report["reasons"],
        )
        return report
    except Exception as exc:  # noqa: BLE001 - an evidence feature must never stop or change the scan
        log.warning("scan_gaps.failed", error_kind=type(exc).__name__)
        with contextlib.suppress(Exception):
            db.rollback()
        return {"ok": False, "session": session.isoformat(), "written": 0, "error_kind": type(exc).__name__}
