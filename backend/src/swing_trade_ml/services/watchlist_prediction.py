"""Watchlist prediction that skips stocks with a stale or missing newest daily bar (#353).

A wrapper beside `ml/predict.py`, which stays untouched (the h05 lane pins its exact contents). The loop
mirrors `predict_watchlist`, adding one check per stock before it is scored; `predict_instrument` is
reused as it is. The result is stored by `ml/prediction_store.py` (#616): a re-score of the same bar
appends a revision and never overwrites a row that has an outcome, instead of
`predict._upsert_prediction`'s silent overwrite.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.ml import predict, prediction_store, real_question
from swing_trade_ml.ml.registry import get_active_model
from swing_trade_ml.services import bar_gate

log = get_logger(__name__)


def predict_watchlist_fresh(
    db: Session,
    model_name: str | None = "swing_classifier",
    interval: str = "day",
    persist: bool = True,
    skipped: list[str] | None = None,
    now: datetime | None = None,
    recipe: dict[str, Any] | None = None,
) -> list[predict.PredictionResult]:
    """Like `predict_watchlist`, but a stock whose newest daily bar is stale or missing gets no new
    prediction. Each skip is logged and appended to `skipped` (when given) as "SYMBOL: reason".
    `recipe` (optional, built by the caller) is stored untouched with each score; None = not recorded."""
    model = get_active_model(db, real_question.resolve_model_name(model_name))
    if model is None:
        log.warning("predict.no_active_model")
        return []

    instruments = list(
        db.execute(
            select(Instrument)
            .where(Instrument.is_watchlisted.is_(True), Instrument.is_active.is_(True))
            .order_by(Instrument.id)  # fixed lock order: concurrent batches cannot deadlock on row locks
        )
        .scalars()
        .all()
    )
    now = now or datetime.now(UTC)
    results: list[predict.PredictionResult] = []
    for inst in instruments:
        if interval == "day":  # only daily bars are judged by the freshness contract
            try:
                with db.begin_nested():  # a failing query must not poison the batch's transaction
                    newest = db.execute(
                        select(func.max(Candle.ts)).where(
                            Candle.instrument_id == inst.id, Candle.interval == interval
                        )
                    ).scalar()
                reason = bar_gate.skip_reason(bar_gate.ist_day(newest) if newest is not None else None, now)
            except Exception as exc:  # noqa: BLE001 - one bad symbol must not abort the batch
                log.error("predict.freshness_check_failed", symbol=inst.tradingsymbol, error=str(exc))
                reason = "Not scored: freshness check failed."
            if reason:
                log.warning("predict.stale_bar_skipped", symbol=inst.tradingsymbol, reason=reason)
                if skipped is not None:
                    skipped.append(f"{inst.tradingsymbol}: {reason}")
                continue
        try:
            result = predict.predict_instrument(db, inst, model, interval)
        except Exception as exc:  # noqa: BLE001 — one bad symbol must not abort the scan
            log.error("predict.failed", symbol=inst.tradingsymbol, error=str(exc))
            continue
        if result is None:
            continue
        results.append(result)
        if persist:
            prediction_store.store_prediction(db, model, result, recipe=recipe)

    if persist:
        db.commit()
    log.info(
        "predict.batch_done",
        model=model.name,
        scored=len(results),
        skipped=len(skipped or []),
        total=len(instruments),
    )
    return sorted(results, key=lambda r: r.probability, reverse=True)
