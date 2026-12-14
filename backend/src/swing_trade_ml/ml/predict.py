"""Inference and prediction scoring.

The loaded artifact is cached per (model_id, artifact_path): deserialising a
few hundred trees on every instrument in the watchlist would dominate the scan.
Keying on the path as well means a re-trained artifact under the same id still
invalidates the entry.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from swing_trade_ml.core import market_session
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.ml import MLModel, Prediction
from swing_trade_ml.db.models.trading import Signal
from swing_trade_ml.ml import real_question
from swing_trade_ml.ml.dataset import load_candles
from swing_trade_ml.ml.features import build_features
from swing_trade_ml.ml.market_context import (
    load_index_candles,
    load_market_breadth,
    load_sector_candles,
    load_vix_candles,
)
from swing_trade_ml.ml.registry import get_active_model, load_artifact
from swing_trade_ml.ml.sector_map import get_sector_index

log = get_logger(__name__)

_artifact_cache: dict[tuple[int, str], dict[str, Any]] = {}


def _get_bundle(model: MLModel) -> dict[str, Any]:
    key = (model.id, model.artifact_path or "")
    if key not in _artifact_cache:
        if not model.artifact_path:
            raise ValueError(f"Model {model.name}:{model.version} has no artifact")
        _artifact_cache[key] = load_artifact(model.artifact_path)
        log.info("model.artifact.loaded", name=model.name, version=model.version)
    return _artifact_cache[key]


def clear_cache() -> None:
    _artifact_cache.clear()


@dataclass(slots=True)
class PredictionResult:
    instrument_id: int
    symbol: str
    probability: float
    predicted_class: int
    price: float
    ts: datetime
    features: dict[str, float]


def predict_instrument(
    db: Session, instrument: Instrument, model: MLModel, interval: str = "day"
) -> PredictionResult | None:
    """Score the most recent bar. Returns None when features are not ready.

    Requesting 400 bars covers the 252-period 52-week high with headroom, so
    the newest row has every indicator populated.
    """
    df = load_candles(db, instrument.id, interval, limit=400)
    if len(df) < 220:
        log.debug("predict.insufficient_history", symbol=instrument.tradingsymbol, rows=len(df))
        return None

    bundle = _get_bundle(model)
    feature_names: list[str] = bundle["feature_names"]

    index_df = load_index_candles(db, interval)
    sector_df = load_sector_candles(db, get_sector_index(instrument.tradingsymbol), interval)
    vix_df = load_vix_candles(db, interval)
    breadth_df = load_market_breadth(db, interval)
    featured = build_features(df, index_df, sector_df, vix_df, breadth_df)
    row = featured.iloc[[-1]]
    x = row[feature_names]
    if x.isna().to_numpy().any():
        # Indicators still warming up. Imputing here would feed the model a
        # vector unlike anything it trained on, so skip the instrument instead.
        log.debug("predict.nan_features", symbol=instrument.tradingsymbol)
        return None

    x_scaled = bundle["scaler"].transform(x.to_numpy(dtype=np.float64))
    estimator = bundle["estimator"]

    if hasattr(estimator, "predict_proba"):
        probability = float(estimator.predict_proba(x_scaled)[0, 1])
    else:
        probability = float(estimator.predict(x_scaled)[0])

    ts = pd.Timestamp(row["ts"].iloc[0]).to_pydatetime()
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)

    return PredictionResult(
        instrument_id=instrument.id,
        symbol=instrument.tradingsymbol,
        probability=probability,
        predicted_class=int(probability >= 0.5),
        price=float(row["close"].iloc[0]),
        ts=ts,
        features={k: float(v) for k, v in x.iloc[0].items()},
    )


def predict_watchlist(
    db: Session, model_name: str | None = "swing_classifier", interval: str = "day", persist: bool = True
) -> list[PredictionResult]:
    """Score every watchlisted instrument with the active model.

    Defaults to "swing_classifier" rather than None, because the watchlist IS
    the large-cap universe by definition — falling through to "whichever
    model was most recently activated across every strategy" silently let a
    mid-cap or small-cap promotion shadow this for over a week (see Aug 12
    incident). Pass model_name=None explicitly if that global-latest lookup
    is ever genuinely wanted.
    """
    model = get_active_model(db, real_question.resolve_model_name(model_name))
    if model is None:
        log.warning("predict.no_active_model")
        return []

    instruments = list(
        db.execute(
            select(Instrument).where(
                Instrument.is_watchlisted.is_(True), Instrument.is_active.is_(True)
            )
        )
        .scalars()
        .all()
    )

    results: list[PredictionResult] = []
    for inst in instruments:
        try:
            result = predict_instrument(db, inst, model, interval)
        except Exception as exc:  # noqa: BLE001 — one bad symbol must not abort the scan
            log.error("predict.failed", symbol=inst.tradingsymbol, error=str(exc))
            continue
        if result is None:
            continue
        results.append(result)

        if persist:
            _upsert_prediction(db, model, result)

    if persist:
        db.commit()

    log.info("predict.batch_done", model=model.name, scored=len(results), total=len(instruments))
    return sorted(results, key=lambda r: r.probability, reverse=True)


def _upsert_prediction(db: Session, model: MLModel, result: PredictionResult) -> None:
    """Idempotent per (model, instrument, bar) so re-running a scan the same day
    updates rather than duplicating.

    A real database-level upsert, not a Python check-then-insert — the
    latter raced two concurrent callers (e.g. the scheduled scan and a
    manual "Refresh now" click landing close together): both would see "no
    existing row" before either committed, both would try to INSERT, and
    whichever committed second crashed the whole batch on the unique
    constraint instead of just updating. ON CONFLICT is atomic at the
    database level, so this can't happen regardless of what else is
    writing predictions at the same time.
    """
    stmt = pg_insert(Prediction).values(
        model_id=model.id,
        instrument_id=result.instrument_id,
        ts=result.ts,
        predicted_class=result.predicted_class,
        probability=result.probability,
        price_at_prediction=result.price,
        features=result.features,
        label_kind=model.label_kind,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[Prediction.model_id, Prediction.instrument_id, Prediction.ts],
        set_={
            "predicted_class": stmt.excluded.predicted_class,
            "probability": stmt.excluded.probability,
            "price_at_prediction": stmt.excluded.price_at_prediction,
            "features": stmt.excluded.features,
            "label_kind": stmt.excluded.label_kind,
        },
    )
    db.execute(stmt)


def barrier_outcome_at_horizon(
    db: Session,
    instrument_id: int,
    ts: datetime,
    entry_price: float,
    horizon_days: int,
    target_return: float,
    stop_return: float,
    interval: str = "day",
    now: datetime | None = None,
) -> tuple[bool, float] | None:
    """Resolve a barrier prediction from the bars that followed it.

    Returns `(reached_target, realised_return)`, or None while the outcome is
    still unknowable.

    Two things distinguish this from `forward_return_at_horizon`:

    * It reads **high and low**, not just the close, because the question is
      which side was touched first — the whole point of a barrier label.
    * It counts **trading bars**, not calendar days. `build_label` measures
      its horizon in bars, so the evaluator must too, or a model would be
      scored against a different window than it was trained on. (Note
      `evaluate_pending_signals` still measures in calendar days; the two
      are genuinely different windows and should not be conflated.)

    The same-bar tie goes to the stop, matching `build_label` and
    `evaluate_pending_signals`: a daily bar cannot say which side was hit
    first, so the pessimistic reading wins.
    """
    if entry_price <= 0:
        return None

    upper = entry_price * (1.0 + target_return)
    lower = entry_price * (1.0 - stop_return)

    candles = list(
        db.execute(
            select(Candle)
            .where(
                Candle.instrument_id == instrument_id,
                Candle.interval == interval,
                Candle.ts > ts,
            )
            .order_by(Candle.ts.asc())
            .limit(horizon_days)
        ).scalars().all()
    )

    for candle in candles:
        if candle.low <= lower:
            return False, (lower - entry_price) / entry_price
        if candle.high >= upper:
            return True, (upper - entry_price) / entry_price

    if len(candles) < horizon_days:
        # The window has not filled yet. Guard against waiting forever on a
        # delisted or gappy instrument: once well past the calendar
        # equivalent, settle with what actually traded rather than leaving
        # the row pending for good.
        moment = now or datetime.now(UTC)
        if not candles or moment < ts + timedelta(days=horizon_days * 2 + 10):
            return None

    return False, (candles[-1].close - entry_price) / entry_price


def evaluate_pending_predictions(db: Session, interval: str = "day") -> int:
    """Score past predictions whose horizon has now elapsed.

    This is the honest measure of the model: out-of-sample accuracy on calls it
    actually made, not on a held-out split from training time. It is what the
    six-month paper phase exists to accumulate.
    """
    now = datetime.now(UTC)
    evaluated = 0

    pending = list(
        db.execute(
            select(Prediction).where(Prediction.evaluated_at.is_(None)).order_by(Prediction.ts)
        )
        .scalars()
        .all()
    )

    for pred in pending:
        model = db.get(MLModel, pred.model_id)
        if model is None:
            continue

        # Branch on the ROW's recorded question, not the model's current one.
        # The row is the authoritative record of what was asked at the time;
        # scoring a barrier prediction with the endpoint rule would mark a
        # trade correct that had already been stopped out.
        if pred.label_kind == "barrier" and model.stop_return_pct is not None:
            resolved = barrier_outcome_at_horizon(
                db, pred.instrument_id, pred.ts, pred.price_at_prediction,
                model.prediction_horizon_days, model.target_return_pct,
                model.stop_return_pct, interval, now,
            )
            if resolved is None:
                continue
            reached_target, actual_return = resolved
            pred.was_correct = reached_target == bool(pred.predicted_class)
        else:
            actual_return = forward_return_at_horizon(
                db, pred.instrument_id, pred.ts, pred.price_at_prediction,
                model.prediction_horizon_days, interval, now,
            )
            if actual_return is None:
                continue
            pred.was_correct = (
                actual_return >= model.target_return_pct
            ) == bool(pred.predicted_class)

        pred.actual_return = actual_return
        pred.evaluated_at = now
        evaluated += 1

    if evaluated:
        db.commit()
        log.info("predict.evaluated", count=evaluated)
    return evaluated


_IST = ZoneInfo("Asia/Kolkata")


def trading_horizon_end(generated_at: datetime, horizon_days: int) -> datetime:
    """The end (IST) of the `horizon_days`-th trading day after a signal's own day.

    A signal's horizon is trading sessions, the same unit as the training label
    (`build_label`) and M09's outcome scorer. Adding calendar days instead ended a
    15-day idea after about 10 sessions and scored it "expired" too early.
    """
    day = generated_at.astimezone(_IST).date()
    for _ in range(horizon_days):
        day = market_session.next_trading_day(day)
    return datetime.combine(day, time(23, 59), tzinfo=_IST)


def _horizon_bars_complete(generated_at: datetime, horizon_days: int, candles: list[Candle]) -> bool:
    """True when a daily bar exists for every trading day of the horizon (the same days
    `trading_horizon_end` counts). Daily candles are stamped IST midnight, so compare IST dates."""
    have = {c.ts.astimezone(_IST).date() for c in candles}
    day = generated_at.astimezone(_IST).date()
    for _ in range(horizon_days):
        day = market_session.next_trading_day(day)
        if day not in have:
            return False
    return True


def evaluate_pending_signals(db: Session, interval: str = "day", now: datetime | None = None) -> int:
    """Score every not-yet-scored Signal that has a stop/target against real
    intraday price action — target hit, stop hit, or expired with no hit by
    its own horizon. See docs/superpowers/specs/2026-09-12-signal-track-record-design.md
    §6. Unlike evaluate_pending_predictions, this checks candle high/low, not
    close — a stop or target order triggers intraday, and close-only scoring
    would misrepresent what a real order does.
    """
    now = now or datetime.now(UTC)
    scored = 0

    pending = list(
        db.execute(
            select(Signal).where(
                Signal.outcome.is_(None),
                Signal.stop_loss.isnot(None),
                Signal.take_profit.isnot(None),
                Signal.horizon_days.isnot(None),
            )
        ).scalars().all()
    )

    for sig in pending:
        horizon_end = trading_horizon_end(sig.generated_at, sig.horizon_days)

        candles = list(
            db.execute(
                select(Candle)
                .where(
                    Candle.instrument_id == sig.instrument_id,
                    Candle.interval == interval,
                    Candle.ts > sig.generated_at,
                    Candle.ts <= min(now, horizon_end),
                )
                .order_by(Candle.ts.asc())
            ).scalars().all()
        )

        hit = False
        for candle in candles:
            stop_touched = candle.low <= sig.stop_loss
            target_touched = candle.high >= sig.take_profit
            if stop_touched:
                sig.outcome = "STOP_LOSS_HIT"
                sig.outcome_pct = (sig.stop_loss - sig.price) / sig.price
                sig.outcome_at = candle.ts
                hit = True
                break
            if target_touched:
                sig.outcome = "TARGET_HIT"
                sig.outcome_pct = (sig.take_profit - sig.price) / sig.price
                sig.outcome_at = candle.ts
                hit = True
                break

        if hit:
            scored += 1
            continue

        if now < horizon_end + timedelta(days=2):
            continue  # horizon hasn't elapsed yet — stays open

        if interval == "day" and not _horizon_bars_complete(sig.generated_at, sig.horizon_days, candles):
            # #948 (owner rule 2026-12-13): a bar is missing inside the horizon, so the time exit is not
            # known. Leave the outcome empty: an ungraded idea never counts as finished (M18 30-idea gate).
            continue

        actual_return = forward_return_at_horizon(
            db, sig.instrument_id, sig.generated_at, sig.price, sig.horizon_days, interval, now,
            horizon_end=horizon_end,
        )
        if actual_return is None:
            continue  # no candle data past the horizon yet — stays open

        sig.outcome = "EXPIRED_NO_HIT"
        sig.outcome_pct = actual_return
        sig.outcome_at = horizon_end
        scored += 1

    if scored:
        db.commit()
        log.info("predict.signals_evaluated", count=scored)
    return scored


def forward_return_at_horizon(
    db: Session,
    instrument_id: int,
    ts: datetime,
    price_at_ts: float,
    horizon_days: int,
    interval: str = "day",
    now: datetime | None = None,
    horizon_end: datetime | None = None,
) -> float | None:
    """Actual return from ts to ts+horizon_days, or None if that much time
    (plus a trading-day buffer) hasn't elapsed yet, or no candle exists near
    the horizon end. Calendar days overshoot trading days, so the nearest bar
    within a 4-day window past the horizon is used rather than an exact date
    match. Shared by evaluate_pending_predictions (which locks a prediction's
    outcome in at the model's own trained horizon, once) and
    accuracy_at_horizon (which asks "what if" at an arbitrary horizon,
    read-only, as many times as asked).
    """
    now = now or datetime.now(UTC)
    # A caller that counts the horizon in trading days passes the end itself.
    # The calendar-day path overshoots, so it looks up to 4 days past the end for the nearest bar;
    # an exact trading-day end needs no such slack and must not read a bar after it.
    slack = timedelta(days=4) if horizon_end is None else timedelta(0)
    horizon_end = horizon_end or ts + timedelta(days=horizon_days)
    if now < horizon_end + timedelta(days=2):
        return None

    future = db.execute(
        select(Candle.close)
        .where(
            Candle.instrument_id == instrument_id,
            Candle.interval == interval,
            Candle.ts > ts,
            Candle.ts <= horizon_end + slack,
        )
        .order_by(Candle.ts.desc())
        .limit(1)
    ).scalar_one_or_none()
    if future is None:
        return None
    return float(future) / price_at_ts - 1


@dataclass(slots=True)
class HorizonAccuracy:
    horizon_days: int
    target_return: float
    total_predictions: int
    evaluable: int
    correct: int
    accuracy: float
    avg_actual_return: float


def accuracy_at_horizon(
    db: Session,
    horizon_days: int,
    target_return: float | None = None,
    model_id: int | None = None,
    interval: str = "day",
) -> HorizonAccuracy:
    """Re-score every prediction a model has made against an arbitrary
    horizon, entirely read-only — nothing is written to the predictions
    table. This answers "would this model have looked accurate if we'd
    judged it on X days instead of the horizon it was trained for", using
    the same forward-return lookup evaluate_pending_predictions uses to lock
    in the real (permanent) outcome at the model's own horizon.
    """
    model = db.get(MLModel, model_id) if model_id else get_active_model(db)
    if model is None:
        raise ValueError("No model to evaluate")
    target_return = model.target_return_pct if target_return is None else target_return

    predictions = list(
        db.execute(select(Prediction).where(Prediction.model_id == model.id)).scalars().all()
    )
    now = datetime.now(UTC)

    evaluable = 0
    correct = 0
    returns: list[float] = []
    for pred in predictions:
        actual_return = forward_return_at_horizon(
            db, pred.instrument_id, pred.ts, pred.price_at_prediction, horizon_days, interval, now
        )
        if actual_return is None:
            continue
        evaluable += 1
        returns.append(actual_return)
        if (actual_return >= target_return) == bool(pred.predicted_class):
            correct += 1

    return HorizonAccuracy(
        horizon_days=horizon_days,
        target_return=target_return,
        total_predictions=len(predictions),
        evaluable=evaluable,
        correct=correct,
        accuracy=(correct / evaluable) if evaluable else 0.0,
        avg_actual_return=(sum(returns) / len(returns)) if returns else 0.0,
    )
