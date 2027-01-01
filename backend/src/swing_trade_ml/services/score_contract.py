"""V3-E-05: the facts every served score carries, and the one rule that may call it "validated".

Pure: no database, no clock, no score of its own. The caller passes what is stored and gets facts back.

Only the owner-approved list (`core/research_config.validated_models`, empty today) can make a score
"validated", with the match rule Brain ideas use (`recommendation_status.find_validated`). Past-test results
on file are information and decide nothing here. Anything unknown is sent as unknown and is "not_validated".

A new field is added beside the old ones. Removing or changing one needs a new CONTRACT_VERSION, and the old
version keeps working until every screen has moved (docs/architecture/STOCK-INTELLIGENCE-READ.md).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any

from swing_trade_ml.core import research_config
from swing_trade_ml.core.market_session import trading_days_between
from swing_trade_ml.core.research_config import ValidatedModel
from swing_trade_ml.services import recommendation_status as rs

CONTRACT_VERSION = 1

VALIDATED = "validated"
NOT_VALIDATED = "not_validated"
NOT_AS_OF = "NOT_AS_OF"
NO_SCORE = "NO_SCORE"
INCOMPLETE = "INCOMPLETE"

CURRENT, OLDER, EXPIRED, UNKNOWN = "current", "older", "expired", "unknown"


@dataclass(frozen=True, slots=True)
class Validation:
    status: str
    reason_code: str | None = None
    reason: str | None = None


def _no(code: str, reason: str) -> Validation:
    return Validation(NOT_VALIDATED, code, reason)


#: A past view: today's list says nothing about what was validated then.
PAST_VIEW = _no(NOT_AS_OF, "Whether the model was validated at that time is not recorded")
MISSING_SCORE = _no(NO_SCORE, "There is no score to validate")


def validate(
    model: Any | None,
    *,
    model_name: str | None,
    model_version: str | None,
    horizon_days: int | None,
    score_source: str | None,
    policy_code: str | None,
    target_pct: float | None,
    stop_pct: float | None,
    half_out_pct: float | None,
    validated: Iterable[ValidatedModel] | None = None,
) -> Validation:
    """Is this score validated? `model` is the registry row of the model that made it (None: not known); the
    rest is what is stored with the score. `score_source` is "model" only for the model's own score.
    `validated` is for tests: every surface uses the real list."""
    if horizon_days is None:
        return _no(rs.HORIZON_UNKNOWN, "The forecast horizon of this score was not recorded")
    if score_source != "model":
        return _no(rs.SCORE_NOT_FROM_MODEL, "This score did not come from the model alone")
    if model is None or not model_name or not model_version:
        return _no(rs.MODEL_UNKNOWN, "The model that produced this score is not recorded")
    if (model_name, model_version) != (model.name, model.version):
        return _no(rs.MODEL_UNKNOWN, "The score and the model registry name different models")
    if model.prediction_horizon_days != horizon_days:
        return _no(rs.HORIZON_MISMATCH, "The model forecasts another horizon than this score is shown for")
    entries = tuple(research_config.validated_models() if validated is None else validated)
    if not any(
        e.model_name == model.name
        and e.model_version == model.version
        and (e.model_id is None or e.model_id == model.id)
        for e in entries
    ):
        return _no(rs.MODEL_NOT_VALIDATED, f"{model.name} {model.version} has not been validated")
    entry = rs.find_validated_for_model(
        entries,
        model,
        horizon=horizon_days,
        policy_code=policy_code,
        target_pct=target_pct,
        stop_pct=stop_pct,
        half_out_pct=half_out_pct,
    )
    if entry is None:
        return _no(rs.POLICY_MISMATCH, "The model was validated for another trading rule")
    return Validation(VALIDATED)


def validate_score_only(
    model: Any | None,
    *,
    model_name: str | None,
    model_version: str | None,
    horizon_days: int | None,
    score_source: str | None,
) -> Validation:
    """`validate` for a stored score with no plan beside it (a ledger row), on its horizon's approved rule."""
    return validate(
        model,
        model_name=model_name,
        model_version=model_version,
        horizon_days=horizon_days,
        score_source=score_source,
        **rs.approved_plan(horizon_days),
    )


def _freshness(score_date: date | None, horizon_days: int | None, as_of: date) -> dict[str, Any]:
    if score_date is None:
        return {"state": UNKNOWN, "age_sessions": None}
    age = trading_days_between(score_date, as_of) if score_date < as_of else 0
    if age == 0:
        state = CURRENT
    elif horizon_days is None:
        state = UNKNOWN  # old, but whether its window is over cannot be said
    else:
        state = EXPIRED if age > horizon_days else OLDER
    return {"state": state, "age_sessions": age}


def score_facts(
    *,
    model_id: int | None,
    horizon_days: int | None,
    score_date: date | None,
    source: str | None,
    as_of: date,
    validation: Validation,
) -> dict[str, Any]:
    """The seven facts, always all present. A fact that is not recorded is null and named in `unknown`, and
    such a score is never "validated". `as_of` is the last closed session of the view."""
    known = {"model_id": model_id, "horizon_days": horizon_days, "score_date": score_date, "source": source}
    unknown = [name for name, value in known.items() if value is None]
    if unknown and validation.status == VALIDATED:
        validation = _no(INCOMPLETE, f"Not recorded with this score: {', '.join(unknown)}")
    return {
        "contract_version": CONTRACT_VERSION,
        **known,
        "freshness": _freshness(score_date, horizon_days, as_of),
        "validation_status": validation.status,
        "validation_reason_code": validation.reason_code,
        "validation_reason": validation.reason,
        "unknown": unknown,
    }
