"""Writes and reads the permanent scan-attempt record (V2-M01-T03 S3).

Written BESIDE the scan, never part of it: each write uses its own short transaction (on the caller's
database, never in the caller's session), has a lock and statement timeout, and never raises. A failed
write is logged and the scan carries on. Forward only: nothing is backfilled.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.db.models.scan_attempt import ScanAttemptRow
from swing_trade_ml.services import engine, scan_gaps, support_bundle

log = get_logger(__name__)

TIMEOUT = "5s"
_SETTINGS = (
    "id",
    "name",
    "strategy_type",
    "mode",
    "execution_mode",
    "params",
    "allow_pyramiding",
    "max_positions",
    "capital_allocation",
    "stop_loss_pct",
    "take_profit_pct",
    "max_daily_buys",
)
_COUNTS = ("strategies_run", "instruments_evaluated", "signals_generated", "buys", "exits", "executed")


def snapshot_inputs(db: Session) -> dict[str, Any]:
    """The settings and symbol list of every strategy the scan runs, the stocks each covers, and their hash.
    Deterministic: the same settings and stocks give the same hash, whatever order they are listed in."""
    strategies: list[dict[str, Any]] = []
    stocks: set[str] = set()
    for s in sorted(scan_gaps.scanned_strategies(db), key=lambda s: s.id):
        universe = sorted(i.tradingsymbol for i in engine.eligible_instruments(db, s))
        stocks.update(universe)
        strategies.append(
            {
                **{k: getattr(s, k) for k in _SETTINGS},
                "symbols": sorted(s.symbols or []),
                "universe": universe,
            }
        )
    canonical = json.dumps(strategies, sort_keys=True, separators=(",", ":"), default=str)
    return {
        # Round-tripped so the stored copy is exactly what was hashed.
        "strategies": json.loads(canonical),
        "universe_count": len(stocks),
        "settings_hash": hashlib.sha256(canonical.encode()).hexdigest(),
    }


def _own_session(db: Session) -> Session:
    # A separate transaction on the same database. (If the bind is already inside a transaction, as in tests,
    # this is a savepoint.) Nothing here can commit, roll back or expire anything in the caller's session.
    return Session(bind=db.get_bind(), join_transaction_mode="create_savepoint")


def snapshot_inputs_safely(db: Session) -> dict[str, Any] | None:
    """`snapshot_inputs` in its own transaction; None (recorded as "not recorded") if it cannot be read."""
    try:
        with _own_session(db) as own, own.begin():
            own.execute(text(f"SET LOCAL statement_timeout = '{TIMEOUT}'"))
            return snapshot_inputs(own)
    except Exception as exc:  # noqa: BLE001 - a record must never stop or change the scan
        log.warning("scan_attempts.snapshot_failed", error_kind=type(exc).__name__)
        return None


def _insert(db: Session, row: ScanAttemptRow) -> None:
    with _own_session(db) as own, own.begin():
        own.execute(text(f"SET LOCAL statement_timeout = '{TIMEOUT}'"))
        own.execute(text(f"SET LOCAL lock_timeout = '{TIMEOUT}'"))
        own.add(row)


def record_safely(
    db: Session,
    *,
    target_session: date,
    triggered_by: str,
    state: str,
    attempt_no: int | None = None,
    started_at: datetime | None = None,
    inputs: dict[str, Any] | None = None,
    result: engine.ScanResult | None = None,
    prices_ready: bool | None = None,
    waiting_reason: str | None = None,
    error_kind: str | None = None,
) -> bool:
    """Add one row. Returns whether it was written; NEVER raises."""
    try:
        counts: dict[str, Any] = {}
        if result is not None:
            counts = {k: getattr(result, k) for k in _COUNTS}
            counts["error_count"] = len(result.errors)
            counts["skipped"] = list(result.skipped)
        row = ScanAttemptRow(
            target_session=target_session,
            scan_key=f"v1:{target_session.isoformat()}",
            triggered_by=triggered_by[:16],
            attempt_no=attempt_no,
            state=state,
            started_at=started_at,
            app_commit=support_bundle._commit_section()["sha"],
            prices_ready=prices_ready,
            waiting_reason=waiting_reason,
            error_kind=error_kind[:80] if error_kind else None,
            **(inputs or {}),
            **counts,
        )
        _insert(db, row)
        return True
    except Exception as exc:  # noqa: BLE001 - a record must never stop or change the scan
        log.warning("scan_attempts.write_failed", state=state, error_kind=type(exc).__name__)
        return False


def session_rows(db: Session, day: date) -> list[ScanAttemptRow]:
    """The stored rows of one session, oldest first."""
    return list(
        db.scalars(
            select(ScanAttemptRow).where(ScanAttemptRow.target_session == day).order_by(ScanAttemptRow.id)
        )
    )


def storage(db: Session) -> tuple[int, int]:
    """(rows, bytes on disk including indexes) of the record, for storage monitoring. Never breaks the
    caller's transaction: a failure is rolled back to a savepoint and raised."""
    with db.begin_nested():
        rows, size = db.execute(
            text("SELECT count(*), pg_total_relation_size('scan_attempts') FROM scan_attempts")
        ).one()
    return int(rows), int(size)
