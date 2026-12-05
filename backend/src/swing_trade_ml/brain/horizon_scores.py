"""#697 L2: each horizon's own score, from a model of exactly that horizon. Only with BRAIN_MULTI_HORIZON on.

A stock's model for a horizon is the one ACTIVE model that forecasts that many sessions and was trained
on that stock. None, or more than one, means no score: nothing is borrowed from another horizon or another
stock's model, and a model that is not ACTIVE (research) is never used. Scoring is `ml/scoring.score_stock`,
bounded by the run's as_of. Live runs only (see `DatedReader.horizon_scores`): today's active model has
learnt from days a replayed date could not know.

The scores go to `ctx.horizon_opinions` only, never to `ctx.opinions`, so the experiment cannot see them.
The horizon judge (brain/horizon_judge.py) still decides whether a score may decide anything. Nothing is
written, activated or trained here.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from contextlib import nullcontext
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.horizons.policy import HORIZONS
from swing_trade_ml.brain.score_wording import RANK_NOTE, pts
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import ModelStatus
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.ml import MLModel

log = get_logger(__name__)


def _active_models(db: Session) -> list[MLModel]:
    return list(
        db.scalars(
            select(MLModel)
            .where(MLModel.status == ModelStatus.ACTIVE, MLModel.prediction_horizon_days.in_(HORIZONS))
            .order_by(MLModel.id)
        )
    )


def _file_is_the_recorded_one(model: MLModel) -> bool:
    """A score is stored under the row's identity, so a changed or unreadable file gives no score."""
    from swing_trade_ml.ml.registry import artifact_sha256

    recorded = (model.metrics or {}).get("artifact_sha256")
    if not model.artifact_path:
        return False
    if not isinstance(recorded, str):
        return True  # models trained before 2026-11-18 recorded no hash
    try:
        return artifact_sha256(model.artifact_path) == recorded
    except OSError:
        return False


def _models_by_stock(db: Session, symbols: set[str]) -> dict[tuple[str, int], MLModel]:
    """(symbol, horizon) -> its one model. Pairs with no model or several are absent."""
    found: dict[tuple[str, int], list[MLModel]] = {}
    for model in _active_models(db):
        trained_on = symbols & {s.upper() for s in model.training_symbols or []}
        for symbol in trained_on:
            found.setdefault((symbol, model.prediction_horizon_days), []).append(model)
    return {key: models[0] for key, models in found.items() if len(models) == 1}


def _opinion(symbol: str, model: MLModel, probability: float) -> c.Opinion:
    horizon = model.prediction_horizon_days
    # The plain buy level: the learned one (M09) belongs to the experiment's model only.
    threshold = settings.ML_MIN_CONFIDENCE
    return c.Opinion(
        source="model",
        symbol=symbol,
        stance=max(-1.0, min(1.0, 2 * probability - 1)),
        confidence=min(1.0, abs(2 * probability - 1)),
        probability=probability,
        threshold=threshold,
        horizon_days=horizon,
        model_id=model.id,
        model_name=model.name,
        model_version=model.version,
        label_kind=model.label_kind,
        target_pct=model.target_return_pct,
        stop_pct=model.stop_return_pct,
        reasons=(
            f"{model.name} {model.version} scores this stock {pts(probability)} out of 100 on its "
            f"{horizon}-day ranking; its buy level is {pts(threshold)}. This is {RANK_NOTE}.",
        ),
    )


def score(
    db: Session,
    instrument_for: Callable[[str], Instrument | None],
    symbols: Iterable[str],
    as_of: datetime,
) -> tuple[c.Opinion, ...]:
    """One opinion per stock and horizon that has its own model and enough data. Read-only. A stock or model
    that cannot be scored is left out (the horizon record then says "missing")."""
    from swing_trade_ml.ml import scoring  # late: the switched-off path never loads it

    started = time.perf_counter()
    symbols = tuple(symbols)
    chosen = _models_by_stock(db, set(symbols))
    usable: dict[int, bool] = {}
    out: list[c.Opinion] = []
    try:
        for symbol in symbols:
            instrument = None
            for horizon in HORIZONS:
                model = chosen.get((symbol, horizon))
                if model is None:
                    continue
                if model.id not in usable:
                    usable[model.id] = _file_is_the_recorded_one(model)
                    if not usable[model.id]:
                        log.warning("brain.horizon_scores.model_file_refused", model=model.name)
                instrument = instrument or instrument_for(symbol)
                if not usable[model.id] or instrument is None:
                    continue
                try:
                    with db.begin_nested():
                        result = scoring.score_stock(db, instrument, model, as_of=as_of)
                except Exception as exc:  # noqa: BLE001 - no score for this one, never a failed run
                    log.warning(
                        "brain.horizon_scores.failed", symbol=symbol, horizon=horizon, error=str(exc)
                    )
                    continue
                if isinstance(result, scoring.ScoreResult):
                    out.append(_opinion(symbol, model, result.probability))
    finally:
        scoring.clear_cache()  # model files are not kept between runs (production memory is tight)
    log.info(
        "brain.horizon_scores.done",
        scored=len(out),
        stocks=len(symbols),
        ms=int((time.perf_counter() - started) * 1000),
    )
    return tuple(out)


def attach(ctx) -> None:
    """Put each idea's own-horizon scores on the context, ahead of the reasoning step. Never raises."""
    provider = getattr(ctx.reader, "horizon_scores", None)
    if provider is None or not ctx.request.multi_horizon:
        return
    try:
        held = {h.symbol for h in ctx.holdings}
        db = getattr(ctx.reader, "db", None)
        with db.begin_nested() if db is not None else nullcontext():
            opinions = provider(tuple(s for s in ctx.request.universe if s not in held))
    except Exception as exc:  # noqa: BLE001
        log.warning("brain.horizon_scores.not_read", run_id=ctx.request.run_id, error=str(exc))
        return
    for o in opinions:
        try:
            c.validate_record(o)
        except c.ContractError as exc:
            log.warning("brain.horizon_scores.invalid", symbol=o.symbol, error=str(exc))
            continue
        ctx.horizon_opinions.setdefault((o.source, o.symbol, o.horizon_days), o)
