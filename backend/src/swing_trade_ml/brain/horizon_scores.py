"""#697 L2: each horizon's own score, from a model of exactly that horizon. Only with BRAIN_MULTI_HORIZON on.

A stock's model for a horizon is the one ACTIVE model that forecasts that many sessions and was trained
on that stock. None, or more than one, means no score: nothing is borrowed from another horizon or another
stock's model, and a model that is not ACTIVE (research) is never used. Scoring is `ml/scoring.score_stock`,
bounded by the run's as_of. Live runs only (see `DatedReader.horizon_scores`): today's active model has
learnt from days a replayed date could not know.

The answers go to `ctx.horizon_opinions` only, never to `ctx.opinions`, so the experiment cannot see them.
On a live run they are final for the horizon records: where this reader has no score the horizon is "missing",
whatever the experiment's fallback or M06 scored.
The horizon judge (brain/horizon_judge.py) still decides whether a score may decide anything. Nothing is
written, activated or trained here.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from contextlib import nullcontext
from dataclasses import replace
from datetime import date, datetime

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

# Marks an opinion in `ctx.horizon_opinions` as this reader's answer for that stock and horizon: the horizon
# judge then uses it alone. Without a probability it means "no score".
OWN_SCORE = "horizon-reader"


def _active_models(db: Session) -> list[MLModel]:
    return list(
        db.scalars(
            select(MLModel)
            .where(MLModel.status == ModelStatus.ACTIVE, MLModel.prediction_horizon_days.in_(HORIZONS))
            .order_by(MLModel.id)
        )
    )


def _file_is_the_recorded_one(model: MLModel) -> bool:
    """A score is stored under the row's identity, so only a file matching its recorded hash is scored. No
    recorded hash (models trained before 2026-11-18), no file, or a changed or unreadable one: no score."""
    from swing_trade_ml.ml.registry import artifact_sha256

    recorded = (model.metrics or {}).get("artifact_sha256")
    if not model.artifact_path or not isinstance(recorded, str):
        return False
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


# What the reader knows about each model it scored with (file hash, inputs fingerprint), keyed by the identity
# every opinion and record carries (id, name, version). The contracts have no field for the hash and are
# frozen for the trial, so the horizon judge reads it back from here. Written only for a model whose file
# matched its recorded hash; a model with no recorded hash never scores, so never appears.
# One run's worth: `score()` empties all three tables first, and the judge reads them only for an opinion this
# reader answered in the same run (OWN_SCORE), so a replay or a later run never inherits an entry.
_SCORED_BY: dict[tuple[int, str, str], dict] = {}
_SCORED_BAR: dict[tuple[str, int], date] = {}  # (symbol, horizon) -> IST day of the bar that was scored
_REFUSED_WHY: dict[tuple[str, int], str] = {}  # (symbol, horizon) -> why a stale stock got no score


def scored_by(model_id: int | None, name: str | None, version: str | None) -> dict | None:
    """The full identity (`score_evidence.model_identity`) of a model this reader scored with, or None."""
    return _SCORED_BY.get((model_id, name, version))


def scored_bar(symbol: str, horizon: int) -> date | None:
    """The day of the newest daily bar this run's score for (symbol, horizon) was computed from."""
    return _SCORED_BAR.get((symbol, horizon))


def _opinion(symbol: str, model: MLModel, probability: float) -> c.Opinion:
    from swing_trade_ml.brain import score_evidence

    horizon = model.prediction_horizon_days
    _SCORED_BY[model.id, model.name, model.version] = score_evidence.model_identity(model)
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


def _score_with(db: Session, model: MLModel, instruments: list[Instrument], as_of: datetime):
    """One model over its stocks. A stock that cannot be scored is left out."""
    from swing_trade_ml.ml import scoring  # late: the switched-off path never loads it

    for instrument in instruments:
        try:
            with db.begin_nested():
                result = scoring.score_stock(db, instrument, model, as_of=as_of)
        except Exception as exc:  # noqa: BLE001 - no score for this one, never a failed run
            log.warning(
                "brain.horizon_scores.failed",
                symbol=instrument.tradingsymbol,
                horizon=model.prediction_horizon_days,
                error=str(exc),
            )
            continue
        if isinstance(result, scoring.ScoreResult):
            # The app's own stale-bar rule (#353, services/bar_gate.py): a score computed from an old bar is
            # not today's picture. No new limit is invented here.
            from swing_trade_ml.services import bar_gate

            bar_day = bar_gate.ist_day(result.ts)
            why = bar_gate.skip_reason(bar_day, as_of)
            symbol, horizon = instrument.tradingsymbol, model.prediction_horizon_days
            if why is not None:
                _REFUSED_WHY[symbol, horizon] = (
                    f"No {horizon}-session score: its newest price is stale. {why}"
                )
                continue
            _SCORED_BAR[symbol, horizon] = bar_day
            yield _opinion(symbol, model, result.probability)


def score(
    db: Session,
    instrument_for: Callable[[str], Instrument | None],
    symbols: Iterable[str],
    as_of: datetime,
) -> tuple[c.Opinion, ...]:
    """One opinion per stock and horizon that has its own model and enough data. Read-only. Model by model,
    each released before the next is loaded (production memory is tight)."""
    from swing_trade_ml.ml import scoring

    started = time.perf_counter()
    symbols = tuple(symbols)
    _SCORED_BY.clear()
    _SCORED_BAR.clear()
    _REFUSED_WHY.clear()
    work: dict[int, tuple[MLModel, list[str]]] = {}
    for (symbol, _), model in _models_by_stock(db, set(symbols)).items():
        work.setdefault(model.id, (model, []))[1].append(symbol)
    out: list[c.Opinion] = []
    for _, (model, stocks) in sorted(work.items()):
        if not _file_is_the_recorded_one(model):
            log.warning("brain.horizon_scores.model_file_refused", model=model.name)
            continue
        instruments = [i for i in (instrument_for(s) for s in sorted(stocks)) if i is not None]
        scoring.clear_cache()
        try:
            out.extend(_score_with(db, model, instruments, as_of))
        finally:
            scoring.clear_cache()
    log.info(
        "brain.horizon_scores.done",
        scored=len(out),
        stocks=len(symbols),
        ms=int((time.perf_counter() - started) * 1000),
    )
    return tuple(out)


def _refused(symbol: str, horizon: int, why: str | None = None) -> c.Opinion:
    """The reader's "no score" answer. It holds the horizon's place, so no other score can stand in."""
    return c.Opinion(
        source="model",
        symbol=symbol,
        stance=0.0,
        confidence=0.0,
        horizon_days=horizon,
        evidence=OWN_SCORE,
        reasons=(why or f"No {horizon}-session score for this stock.",),
    )


def attach(ctx) -> None:
    """Give every idea and horizon the reader's own answer, a score or "none", ahead of the reasoning step.
    Never raises. Live runs only: a replay keeps what it had before (its as-of model)."""
    provider = getattr(ctx.reader, "horizon_scores", None)
    if provider is None or not ctx.request.multi_horizon or not ctx.request.live:
        return
    held = {h.symbol for h in ctx.holdings}
    symbols = tuple(s for s in ctx.request.universe if s not in held)
    try:
        db = getattr(ctx.reader, "db", None)
        with db.begin_nested() if db is not None else nullcontext():
            opinions = provider(symbols)
    except Exception as exc:  # noqa: BLE001
        log.warning("brain.horizon_scores.not_read", run_id=ctx.request.run_id, error=str(exc))
        opinions = ()
    answered: dict[tuple[str, int | None], c.Opinion] = {}
    for o in opinions:
        try:
            c.validate_record(o)
        except c.ContractError as exc:
            log.warning("brain.horizon_scores.invalid", symbol=o.symbol, error=str(exc))
            continue
        answered[(o.symbol, o.horizon_days)] = replace(o, evidence=OWN_SCORE)
    for symbol in symbols:
        for horizon in HORIZONS:
            answer = answered.get((symbol, horizon)) or _refused(
                symbol, horizon, _REFUSED_WHY.get((symbol, horizon))
            )
            ctx.horizon_opinions[("model", symbol, horizon)] = answer
