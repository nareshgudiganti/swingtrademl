"""#697 L5: write a new position's policy identity. Record only: see db/models/position_policy.py.

Nothing here places, sizes, stops or exits anything, and no failure here may stop an entry being booked.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.brain.horizons.policy import policy_for_rule
from swing_trade_ml.core.enums import PositionStatus
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.core.strategy_policy import exits_are_advisory
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.position_policy import PositionPolicy
from swing_trade_ml.db.models.trading import Position, Signal, Strategy
from swing_trade_ml.services import recommendation_status
from swing_trade_ml.services.exit_policy import exit_policy_for_strategy

log = get_logger(__name__)


def record(
    db: Session,
    position: Position,
    strategy: Strategy,
    instrument: Instrument,
    signal: Signal | None,
) -> None:
    """Add the identity row for a position that was just added to the session. The caller commits."""
    db.flush()  # the position's own errors surface exactly as they did before
    try:
        with db.begin_nested():  # a failure here undoes only this row
            exits = exit_policy_for_strategy(strategy)
            db.add(
                PositionPolicy(
                    position_id=position.id,
                    strategy_type=strategy.strategy_type,
                    exit_owner="owner" if exits_are_advisory(strategy) else "bot",
                    signal_id=signal.id if signal is not None else None,
                    stop_price=position.stop_loss,
                    target_price=position.take_profit,
                    scale_out_at_pct=exits.scale_out_at_pct,
                    scale_out_fraction=exits.scale_out_fraction,
                    time_stop_days=exits.time_stop_days,
                    **_evidence(db, strategy, instrument, signal),
                )
            )
    except Exception as exc:  # noqa: BLE001 - a missing record is acceptable, a lost position is not
        log.warning("position_policy.not_recorded", symbol=instrument.tradingsymbol, error=str(exc))


def _evidence(
    db: Session, strategy: Strategy, instrument: Instrument, signal: Signal | None
) -> dict[str, Any]:
    """The score and plan behind the signal. Only what was recorded; nothing is assumed."""
    if signal is None:
        return {}
    features = signal.features or {}
    if strategy.strategy_type == "brain":
        return _brain_evidence(db, instrument, features.get("brain_decision_id"))
    name, _, version = str(features.get("model") or "").rpartition(":")
    if not name or not version:
        return {}  # without a model, the signal's horizon is a setting, not a forecast
    # Only ml_swing puts the model's own horizon on the signal; long_term_value puts its setting there.
    horizon = signal.horizon_days if strategy.strategy_type == "ml_swing" else None
    return {"model_name": name, "model_version": version, "score_horizon_days": horizon}


def _brain_evidence(db: Session, instrument: Instrument, decision_id: int | None) -> dict[str, Any]:
    d = db.get(BrainDecision, decision_id) if decision_id is not None else None
    if d is None or d.kind != "idea" or d.symbol != instrument.tradingsymbol:
        return {}
    run = db.get(BrainRun, d.run_id)
    model, policy = recommendation_status.run_records(run)
    model = model or {}
    values = (policy or {}).get("values") or {}
    rule = policy_for_rule(
        d.horizon_days, values.get("target_pct"), values.get("stop_pct"), values.get("first_target_pct")
    )
    return {
        "brain_run_id": d.run_id,
        "brain_decision_id": d.id,
        "evidence_class": recommendation_status.classify_in_run(d, run).status,
        "model_id": d.model_id if d.model_id is not None else model.get("model_id"),
        "model_name": d.model_name or model.get("name"),
        "model_version": d.model_version or model.get("version"),
        "score_horizon_days": d.prediction_horizon_days,
        "plan_horizon_days": d.horizon_days,
        "plan_policy_code": rule.code if rule else None,
    }


def plan_horizon(db: Session, mode: str, symbol: str) -> dict[str, Any]:
    """A holding's own plan length in trading days, for DISPLAY only (nothing here sizes, stops or exits).

    Read from the record written when the Brain opened it. Anything else is "not recorded": no record, a
    position opened before L5, a plan that was never decided, or two open Brain positions in the same stock
    with different plans (which one is meant is not known). Never assumed to be 15."""
    days = set(
        db.scalars(
            select(PositionPolicy.plan_horizon_days)
            .join(Position, Position.id == PositionPolicy.position_id)
            .join(Instrument, Instrument.id == Position.instrument_id)
            .where(
                Position.mode == mode,
                Position.status == PositionStatus.OPEN,
                Instrument.tradingsymbol == symbol,
                PositionPolicy.strategy_type == "brain",
            )
        )
    )
    if len(days) == 1 and None not in days:
        return {"days": days.pop(), "recorded": True}
    return {"days": None, "recorded": False}


def scale_out_marks(db: Session, position_ids: list[int]) -> dict[int, float | None]:
    """The half-sale mark (fraction, 0.05 = +5%) each position stored at entry, for DISPLAY only (C4).

    A position with no record is simply absent: never guessed, never taken from the plan."""
    if not position_ids:
        return {}
    return dict(
        db.execute(
            select(PositionPolicy.position_id, PositionPolicy.scale_out_at_pct).where(
                PositionPolicy.position_id.in_(position_ids)
            )
        ).all()
    )
