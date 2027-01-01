"""Strategy CRUD, activation, and manual scan triggering."""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select

from swing_trade_ml.api.deps import DbSession, Principal, PrincipalDep, get_principal
from swing_trade_ml.brokers import get_broker
from swing_trade_ml.core.enums import PositionStatus
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.core.strategy_policy import (
    creates_owner_private_strategy,
    is_staged,
    requires_advisory,
    validate_execution_mode,
)
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.trading import Position, Signal, Strategy
from swing_trade_ml.schemas import (
    MessageResponse,
    ScanResponse,
    SignalOut,
    StrategyCreate,
    StrategyOut,
    StrategyTypeInfo,
    StrategyUpdate,
)
from swing_trade_ml.services import brain_score_privacy, engine, public_verdict, recommendation_status
from swing_trade_ml.services import portfolio as portfolio_service
from swing_trade_ml.services.identity.consumers import security_for_instruments
from swing_trade_ml.services.plans import owner_private_strategy_ids
from swing_trade_ml.strategies import STRATEGY_REGISTRY
from swing_trade_ml.strategies.tier import cap_tier
from swing_trade_ml.workers import jobs as scan_jobs

log = get_logger(__name__)

router = APIRouter(prefix="/strategies", tags=["strategies"])

# A strategy needs this many all-time closed trades before it's eligible to
# be recommended — fewer than this and win rate is noise, not signal.
MIN_TRADES_FOR_RECOMMENDATION = 10
# The 90-day window is only trusted for ranking once it has this many trades
# of its own; below that, all-time win rate is the fairer comparison.
MIN_TRADES_FOR_90D_WINDOW = 3
# Only ml_swing strategies running in "auto" mode compete for the
# recommendation — advisory strategies like real_trading track personal
# holdings, not a switchable trading approach.
RECOMMENDABLE_STRATEGY_TYPE = "ml_swing"
RECOMMENDABLE_EXECUTION_MODE = "auto"


@router.get("/types", response_model=list[StrategyTypeInfo])
def list_strategy_types() -> list[StrategyTypeInfo]:
    """Available strategy implementations and their tunable parameters."""
    return [
        StrategyTypeInfo(
            strategy_type=cls.strategy_type,
            display_name=cls.display_name or cls.strategy_type,
            description=cls.description,
            default_params=cls.default_params,
        )
        for cls in STRATEGY_REGISTRY.values()
    ]


def _kept_from(db: DbSession, principal: Principal) -> set[int]:
    """The strategies a service key may not read: the owner's private ones (My Holdings, hand trading)."""
    return owner_private_strategy_ids(db) if principal.service_scope is not None else set()


@router.get("/performance", response_model=dict)
def strategy_performance(db: DbSession, principal: PrincipalDep) -> dict[str, Any]:
    """Per-strategy win rate over three windows, plus a deterministic
    recommendation — the data behind the Strategies tab's cards. See
    docs/superpowers/specs/2026-09-14-strategies-tab-design.md §5b.
    """
    kept = _kept_from(db, principal)
    strategies = [s for s in db.scalars(select(Strategy).order_by(Strategy.name)) if s.id not in kept]
    now = datetime.now(UTC)
    since_30d = now - timedelta(days=30)
    since_90d = now - timedelta(days=90)

    rows: list[dict[str, Any]] = []
    for strategy in strategies:
        model_name = strategy.params.get("model_name") if strategy.params else None
        open_positions = db.execute(
            select(func.count(Position.id)).where(
                Position.strategy_id == strategy.id, Position.status == PositionStatus.OPEN
            )
        ).scalar_one()
        rows.append(
            {
                "id": strategy.id,
                "name": strategy.name,
                "strategy_type": strategy.strategy_type,
                "execution_mode": strategy.execution_mode,
                "cap_tier": cap_tier(model_name),
                "is_active": strategy.is_active,
                "universe_size": len(engine.eligible_instruments(db, strategy)),
                "open_positions": open_positions,
                "windows": {
                    "last_30d": portfolio_service.strategy_performance_stats(db, strategy.id, since=since_30d),
                    "last_90d": portfolio_service.strategy_performance_stats(db, strategy.id, since=since_90d),
                    "all_time": portfolio_service.strategy_performance_stats(db, strategy.id),
                },
            }
        )

    def _rank_key(row: dict[str, Any]) -> tuple[float, float, float]:
        w90 = row["windows"]["last_90d"]
        primary = w90 if w90["trades"] >= MIN_TRADES_FOR_90D_WINDOW else row["windows"]["all_time"]
        return (primary["win_rate"], primary["profit_factor"], primary["net_pnl"])

    eligible = [
        row
        for row in rows
        if row["is_active"]
        and row["strategy_type"] == RECOMMENDABLE_STRATEGY_TYPE
        and row["execution_mode"] == RECOMMENDABLE_EXECUTION_MODE
        and row["windows"]["all_time"]["trades"] >= MIN_TRADES_FOR_RECOMMENDATION
    ]

    recommended_id: int | None = None
    if eligible:
        best = max(eligible, key=_rank_key)
        recommended_id = best["id"]
        w90 = best["windows"]["last_90d"]
        used_90d = w90["trades"] >= MIN_TRADES_FOR_90D_WINDOW
        primary = w90 if used_90d else best["windows"]["all_time"]
        window_label = "the last 90 days" if used_90d else "all time"
        reason = (
            f"{best['name']}: best win rate ({primary['win_rate']:.0%}) over {window_label} "
            f"among strategies with at least {MIN_TRADES_FOR_RECOMMENDATION} closed trades."
        )
    else:
        candidates = [
            row
            for row in rows
            if row["is_active"]
            and row["strategy_type"] == RECOMMENDABLE_STRATEGY_TYPE
            and row["execution_mode"] == RECOMMENDABLE_EXECUTION_MODE
        ]
        closest = max(candidates, key=lambda r: r["windows"]["all_time"]["trades"], default=None)
        if closest is not None and closest["windows"]["all_time"]["trades"] > 0:
            have = closest["windows"]["all_time"]["trades"]
            need = MIN_TRADES_FOR_RECOMMENDATION - have
            reason = (
                f"{closest['name']} is closest with {have} closed trade{'s' if have != 1 else ''} — "
                f"{need} more needed before a recommendation."
            )
        else:
            reason = "Not enough closed trades yet to recommend a strategy."

    return {"strategies": rows, "recommended_strategy_id": recommended_id, "recommendation_reason": reason}


@router.get("", response_model=list[StrategyOut])
def list_strategies(db: DbSession, principal: PrincipalDep, active_only: bool = False) -> list[Strategy]:
    stmt = select(Strategy).order_by(Strategy.created_at.desc())
    if active_only:
        stmt = stmt.where(Strategy.is_active.is_(True))
    kept = _kept_from(db, principal)
    return [s for s in db.scalars(stmt) if s.id not in kept]


#: Strategy params that pick which model serves its signals; changing one re-points the served model (#328)
MODEL_SELECTOR_KEYS = ("model_name", "model_id", "model_version")


def _selector_changes(before: dict | None, after: dict | None) -> dict[str, tuple[Any, Any]]:
    before, after = before or {}, after or {}
    return {k: (before.get(k), after.get(k)) for k in MODEL_SELECTOR_KEYS if before.get(k) != after.get(k)}


def _approve_selector_change(
    db: DbSession, strategy: Strategy, changed: dict, principal: Principal, approval_id: int | None
) -> None:
    """A model selector change needs the signed-in designated owner and a recorded approval for exactly
    this strategy and model name; it is spent and audited here (committed with the change)."""
    from swing_trade_ml.core.release_switches import promotion_refusal
    from swing_trade_ml.ml import promotion

    if refusal := promotion_refusal():
        raise HTTPException(status.HTTP_403_FORBIDDEN, refusal)
    try:
        promotion.signed_in_owner(principal)
    except promotion.PromotionError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    if set(changed) != {"model_name"} or not isinstance(changed["model_name"][1], str):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Only params.model_name can be re-pointed, to a named model."
        )
    try:
        promotion.approve_strategy_model(
            db,
            approval_id,
            strategy_id=strategy.id,
            model_name=changed["model_name"][1],
            before=changed["model_name"][0],
            invoked_by="api",
        )
    except promotion.PromotionError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


@router.post("", response_model=StrategyOut, status_code=status.HTTP_201_CREATED)
def create_strategy(payload: StrategyCreate, db: DbSession) -> Strategy:
    if payload.strategy_type not in STRATEGY_REGISTRY:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Unknown strategy_type '{payload.strategy_type}'. "
            f"Available: {sorted(STRATEGY_REGISTRY)}",
        )
    defaults = getattr(STRATEGY_REGISTRY[payload.strategy_type], "default_params", None) or {}
    if _selector_changes(defaults, {**defaults, **(payload.params or {})}):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "A new strategy starts on its default model. To point it at another model, create it, record "
            "the owner's approval, then PATCH params.model_name with that approval id (#328).",
        )
    if db.execute(select(Strategy).where(Strategy.name == payload.name)).scalar_one_or_none():
        raise HTTPException(status.HTTP_409_CONFLICT, f"Strategy '{payload.name}' already exists")

    if requires_advisory(payload.strategy_type) and "execution_mode" not in payload.model_fields_set:
        payload.execution_mode = "advisory"
    try:
        validate_execution_mode(payload.strategy_type, payload.execution_mode)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    fields = payload.model_dump(exclude={"mode"})
    # An advisory strategy never places a broker order, so letting it declare
    # its own mode (e.g. "live" to track real trades made manually) carries
    # none of the risk that motivates pinning "auto" strategies to the
    # broker's current mode below.
    resolved_mode = payload.mode if (payload.mode and payload.execution_mode == "advisory") else get_broker().mode

    strategy = Strategy(
        **fields,
        # Member-facing unless it is a hand book or a hand-recorded live book. An unknown
        # type was already refused above, so only registered kinds reach here.
        owner_private=creates_owner_private_strategy(
            payload.name, payload.strategy_type, payload.execution_mode, resolved_mode
        ),
        # Bound to the current mode at creation, so a strategy made during the
        # paper phase does not start trading the moment live mode is enabled.
        mode=resolved_mode,
        is_active=False,
    )
    db.add(strategy)
    db.commit()
    db.refresh(strategy)
    return strategy


@router.get("/{strategy_id}", response_model=StrategyOut)
def get_strategy_by_id(strategy_id: int, db: DbSession, principal: PrincipalDep) -> Strategy:
    strategy = db.get(Strategy, strategy_id)
    if strategy is None or strategy_id in _kept_from(db, principal):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Strategy not found")
    return strategy


@router.patch("/{strategy_id}", response_model=StrategyOut)
def update_strategy(
    strategy_id: int,
    payload: StrategyUpdate,
    db: DbSession,
    principal: Annotated[Principal, Depends(get_principal)],
    approval_id: int | None = None,
) -> Strategy:
    strategy = db.get(Strategy, strategy_id)
    if strategy is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Strategy not found")

    changes = payload.model_dump(exclude_unset=True)
    if "params" in changes and (changed := _selector_changes(strategy.params, changes["params"])):
        _approve_selector_change(db, strategy, changed, principal, approval_id)
    try:
        validate_execution_mode(strategy.strategy_type, changes.get("execution_mode", strategy.execution_mode))
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    for field, value in changes.items():
        setattr(strategy, field, value)
    db.commit()
    if changes.get("is_active") is False:
        _brain_switched_off(db, strategy)
    db.refresh(strategy)
    return strategy


def _brain_switched_off(db: DbSession, strategy: Strategy) -> None:
    """Switching the brain strategy off also puts its stage back to practice
    (M18), so switching it on again never resumes buying silently."""
    if is_staged(strategy):
        from swing_trade_ml.services.brain_golive import stage

        try:
            stage.brain_strategy_switched_off(db)
        except Exception:  # the strategy is already off; never fail the switch-off
            db.rollback()
            log.exception("brain_golive.stage.switch_off_reset_failed", strategy_id=strategy.id)


@router.delete("/{strategy_id}", response_model=MessageResponse)
def delete_strategy(strategy_id: int, db: DbSession) -> MessageResponse:
    strategy = db.get(Strategy, strategy_id)
    if strategy is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Strategy not found")
    if strategy.is_active:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Deactivate the strategy before deleting it"
        )
    # V2-M01-T03 G11: signals cascade with their strategy in the database, so deleting one would erase every
    # decision it ever made. Refuse instead (the schema is unchanged); deactivating keeps the history.
    if db.scalar(select(Signal.id).where(Signal.strategy_id == strategy.id).limit(1)) is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This strategy has past trade signals, so it can't be deleted. "
            "Deactivate it instead; its history is kept.",
        )
    db.delete(strategy)
    db.commit()
    return MessageResponse(message=f"Deleted strategy '{strategy.name}'")


@router.post("/{strategy_id}/activate", response_model=StrategyOut)
def activate(strategy_id: int, db: DbSession) -> Strategy:
    strategy = db.get(Strategy, strategy_id)
    if strategy is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Strategy not found")
    strategy.is_active = True
    db.commit()
    db.refresh(strategy)
    return strategy


@router.post("/{strategy_id}/deactivate", response_model=StrategyOut)
def deactivate(strategy_id: int, db: DbSession) -> Strategy:
    strategy = db.get(Strategy, strategy_id)
    if strategy is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Strategy not found")
    strategy.is_active = False
    db.commit()
    _brain_switched_off(db, strategy)
    db.refresh(strategy)
    return strategy


@router.post("/{strategy_id}/scan", response_model=ScanResponse)
def scan_one(strategy_id: int, db: DbSession, interval: str = "day") -> ScanResponse:
    """Run one strategy immediately.

    Synchronous on purpose: a manual scan is how a strategy gets tested, and
    the caller wants the result rather than a job id.

    Under the daily scan's safeguards (#316): never alongside another scan, not before the
    session's prices are in, and never for an active strategy (the daily scan scores it, so a
    run by hand would duplicate its signals). 409 with the reason otherwise.
    """
    strategy = db.get(Strategy, strategy_id)
    if strategy is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Strategy not found")
    try:
        scan = scan_jobs.run_manual_strategy_scan(db, strategy, interval)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    if scan.result is None:
        raise HTTPException(status.HTTP_409_CONFLICT, scan.message)
    return ScanResponse(**asdict(scan.result))


@router.post("/scan-all", response_model=ScanResponse)
def scan_all(interval: str = "day") -> ScanResponse:
    """Run the day's scan now instead of waiting for the scheduled time.

    It is the scheduled scan itself (#316): one at a time, only once the session's prices
    are in, and at most once per session. 409 with the reason when it did not run.
    """
    if interval != "day":
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Only the daily scan can be started by hand"
        )
    scan = scan_jobs.run_manual_scan()
    if scan.result is None:
        if scan.outcome == "error":
            raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, scan.message)
        raise HTTPException(status.HTTP_409_CONFLICT, scan.message)
    return ScanResponse(**asdict(scan.result))


@router.get("/{strategy_id}/signals", response_model=list[SignalOut])
def strategy_signals(
    strategy_id: int, db: DbSession, principal: PrincipalDep, limit: int = Query(100, le=500)
) -> list[dict]:
    """Symbol-resolved so a caller (e.g. the Suggestions page, which groups
    by cap-tier strategy) never needs a second round-trip to name a row."""
    if strategy_id in _kept_from(db, principal):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Strategy not found")
    if not principal.is_owner and brain_score_privacy.is_brain_strategy(db.get(Strategy, strategy_id)):
        return []  # V3-E-06: the Brain's rows are saved best score first, so even their order tells
    rows = db.execute(
        select(Signal, Instrument.tradingsymbol, Instrument.name)
        .join(Instrument, Instrument.id == Signal.instrument_id)
        .where(Signal.strategy_id == strategy_id)
        .order_by(Signal.generated_at.desc())
        .limit(limit)
    ).all()
    cache: dict = {}
    stock_ids = security_for_instruments(db, {r[0].instrument_id for r in rows})  # INT-02, additive
    return [
        {
            "id": signal.id,
            "strategy_id": signal.strategy_id,
            "instrument_id": signal.instrument_id,
            "security_id": stock_ids.get(signal.instrument_id),
            "tradingsymbol": tradingsymbol,
            "name": name,
            "signal_type": signal.signal_type,
            "mode": signal.mode,
            "price": signal.price,
            "confidence": signal.confidence,
            "stop_loss": signal.stop_loss,
            "take_profit": signal.take_profit,
            "reason": signal.reason,
            **recommendation_status.signal_fields(db, signal, cache),  # quantity, features, recommendation
            "was_executed": signal.was_executed,
            "rejection_reason": signal.rejection_reason
            if principal.is_owner
            else public_verdict.without_pause_reason(signal.rejection_reason),
            "advisory_only": signal.advisory_only,
            "generated_at": signal.generated_at,
            # #536 provenance already stored on the row; None = not recorded (never guessed).
            "model_id": signal.model_id,
            "model_version": signal.model_version,
            "run_id": signal.run_id,
            "horizon_days": signal.horizon_days,
        }
        for signal, tradingsymbol, name in rows
    ]
