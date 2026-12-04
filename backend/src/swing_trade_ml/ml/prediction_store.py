"""Store a prediction without silently overwriting an earlier one (#616 row 7, Option R).

`ml/predict.py` is pinned by the h05 lane, so its `_upsert_prediction` (ON CONFLICT DO UPDATE) stays as it is
for now; the watchlist scan uses this writer instead. On a re-score of the same bar (model, stock, candle):

* no row yet: insert it, and revision 1 beside it;
* same values (and same recipe): nothing is written;
* a different value, or a different recipe: a new `prediction_revisions` row is appended (never edited). The
  `predictions` row (what every reader shows) is refreshed in place ONLY while it has no outcome
  (`evaluated_at IS NULL`). Once it has an outcome it is never changed; the later score is still logged.

The recipe is an optional dict built elsewhere (#616 row 1); it is stored untouched. `recipe_id` is read from
`recipe["recipe_id"]` when present. No recipe means "recipe not recorded" (NULL).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from swing_trade_ml.db.models.ml import MLModel, Prediction, PredictionRevision


class StoreOutcome(StrEnum):
    INSERTED = "inserted"  # first score of this bar
    UNCHANGED = "unchanged"  # identical re-score: nothing written
    REFRESHED = "refreshed"  # revision appended and the current row updated (no outcome yet)
    LOGGED_ONLY = "logged_only"  # revision appended; the current row has an outcome and stays as it was
    RECIPE_ONLY = "recipe_only"  # same score, different recipe: revision appended, current row already equal


def _recipe_id(recipe: dict[str, Any] | None) -> str | None:
    value = recipe.get("recipe_id") if recipe else None
    return str(value) if value else None


def _revision_from_row(
    row: Prediction, revision: int, supersedes_id: int | None, horizon_days: int
) -> PredictionRevision:
    """A revision that records exactly what a `predictions` row holds (recipe not recorded)."""
    return PredictionRevision(
        model_id=row.model_id,
        instrument_id=row.instrument_id,
        ts=row.ts,
        revision=revision,
        predicted_class=row.predicted_class,
        probability=row.probability,
        price_at_prediction=row.price_at_prediction,
        features=row.features,
        label_kind=row.label_kind,
        supersedes_id=supersedes_id,
        horizon_days=horizon_days,
    )


def store_prediction(
    db: Session,
    model: MLModel,
    result: Any,
    recipe: dict[str, Any] | None = None,
    bar_final: bool | None = None,
) -> StoreOutcome:
    """Write one `predict.PredictionResult`. The caller commits."""
    new = {
        "predicted_class": result.predicted_class,
        "probability": result.probability,
        "price_at_prediction": result.price,
        "features": result.features,
        "label_kind": model.label_kind,
    }
    recipe_id = _recipe_id(recipe)
    horizon = model.prediction_horizon_days  # copied now: the model row can change later
    if bar_final is None and recipe and isinstance(recipe.get("bar_final"), bool):
        bar_final = recipe["bar_final"]  # InputRecipe.to_dict() carries it
    key = {"model_id": model.id, "instrument_id": result.instrument_id, "ts": result.ts}

    inserted = db.execute(
        pg_insert(Prediction).values(**key, **new).on_conflict_do_nothing().returning(Prediction.id)
    ).first()
    if inserted is not None:
        db.add(
            PredictionRevision(
                **key,
                revision=1,
                **new,
                recipe_id=recipe_id,
                recipe=recipe,
                bar_final=bar_final,
                horizon_days=horizon,
            )
        )
        return StoreOutcome.INSERTED

    # Lock the current row so two concurrent scans of one bar are applied one after the other.
    row = db.execute(
        select(Prediction)
        .where(Prediction.model_id == model.id)
        .where(Prediction.instrument_id == result.instrument_id)
        .where(Prediction.ts == result.ts)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one()
    same_score = _same(row, new)

    revisions = list(
        db.execute(
            select(PredictionRevision).where(
                PredictionRevision.model_id == model.id,
                PredictionRevision.instrument_id == result.instrument_id,
                PredictionRevision.ts == result.ts,
            )
        )
        .scalars()
        .all()
    )
    if not revisions:
        if same_score and recipe_id is None:
            return StoreOutcome.UNCHANGED  # nothing to add to a row that pre-dates the log
        # The row pre-dates the log: seed revision 1 from what it holds now, before anything changes it.
        seed = _revision_from_row(row, 1, None, horizon)
        db.add(seed)
        db.flush()
        revisions = [seed]

    latest = max(revisions, key=lambda r: r.revision)
    if same_score and latest.recipe_id == recipe_id:
        return StoreOutcome.UNCHANGED

    db.add(
        PredictionRevision(
            **key,
            revision=latest.revision + 1,
            **new,
            recipe_id=recipe_id,
            recipe=recipe,
            supersedes_id=latest.id,
            bar_final=bar_final,
            horizon_days=horizon,
        )
    )
    if same_score:
        return StoreOutcome.RECIPE_ONLY
    # The guard: the update itself carries "no outcome yet", so a row evaluated meanwhile is untouched.
    refreshed = db.execute(
        update(Prediction).where(Prediction.id == row.id, Prediction.evaluated_at.is_(None)).values(**new)
    )
    return StoreOutcome.REFRESHED if refreshed.rowcount else StoreOutcome.LOGGED_ONLY


def _same(row: Prediction, new: dict[str, Any]) -> bool:
    return (
        row.predicted_class == new["predicted_class"]
        and row.probability == new["probability"]
        and row.price_at_prediction == new["price_at_prediction"]
        and (row.features or {}) == (new["features"] or {})
        and row.label_kind == new["label_kind"]
    )
