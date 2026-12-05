# ruff: noqa: E501 (long explanatory lines)
"""The 10-session and 15-session RESEARCH records, written from stored predictions (#352). Switched off.

The same hand-over as `services/horizon_nightly.py` (one stored prediction of a model of exactly this horizon becomes
one versioned `horizon_records` row), generalised to 10 and 15 sessions. The 5-session job is not touched.

Research only. 10D and 15D are research-only in `core/research_config.py`: the rows this job writes are stamped
`research_only = true` by the record writer (never by this job), so `product_records` never returns them, and no
customer screen or Brain decision may read them. It calls the workflow with `research_caller=True`, which is the only
way the workflow gives a 10D or 15D result a decision word. A test pins this file as one of the few allowed callers.

Rules, in plain words:
* Only a model trained for exactly this job's horizon is read (guard #385), and only an ACTIVE model whose registry role
  the horizon's policy accepts (`final`). A 5D model's prediction never becomes a 10D or 15D record.
* The model's own target and stop go into the workflow with the score, and the strict policy check is on
  (`require_policy_match=True`): a model trained for a different target or stop, or one with no recorded numbers, is
  stored as "No decision for this horizon" with the reason.
* A retry adds nothing; a re-scored prediction adds the next revision (record writer behaviour).
* It reads `predictions` and `ml_models` and writes only `horizon_records`. No orders, no Brain, no lane, no model.
* Score history (#352): while this horizon's switch is on, a record that carries a decision also appends the
  prediction's score to `score_ledger` (source `prediction`, its own `horizon_days`, the Path C recipe naming the
  model's horizon). "No decision" records are NOT put in the history (the model is off the horizon's policy, so its
  score is not a score for this horizon). A rerun is a no-op (the ledger's same-value-same-recipe rule). It never
  writes a 5-session row. The rows are research history only: the customer-facing ledger reader filters research
  horizons out (`favourite_state`), and the owner card is the one place they show.
* Not done here: the explicit no-data records the 5D job writes.

Each horizon has its own switch, `HORIZON10_NIGHTLY_ENABLED` and `HORIZON15_NIGHTLY_ENABLED` (both default false), and
registration does nothing unless its switch is on. Nothing is switched on anywhere; the owner decides.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any

from apscheduler.triggers.cron import CronTrigger
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.brain.horizons import NO_DECISION, ModelOutput, run_horizon
from swing_trade_ml.core.config import REPO_ROOT
from swing_trade_ml.core.enums import ModelStatus
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.core.market_session import IST, last_closed_trading_day
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.ml import MLModel, Prediction
from swing_trade_ml.services import horizon_nightly as five_day
from swing_trade_ml.services import horizon_records
from swing_trade_ml.services.identity import ledger, resolve

log = get_logger(__name__)

HORIZONS = (10, 15)
# After the 5-session job's passes (17:30, 19:30, 21:30 IST); later passes only fill what is missing.
SCHEDULE = {"day_of_week": "mon-fri", "hour": "17,19,21", "minute": 45}


def _settings_class(horizon: int) -> type[BaseSettings]:
    class _Settings(BaseSettings):
        model_config = SettingsConfigDict(
            env_file=(REPO_ROOT / ".env", REPO_ROOT / "backend" / ".env"),
            env_prefix=f"HORIZON{horizon}_NIGHTLY_",
            extra="ignore",
            case_sensitive=False,
        )

        ENABLED: bool = False

    _Settings.__name__ = f"Horizon{horizon}NightlySettings"
    return _Settings


_SETTINGS = {h: _settings_class(h) for h in HORIZONS}


def _check(horizon: int) -> None:
    if horizon not in HORIZONS:
        raise ValueError(f"the research hand-over covers {HORIZONS} sessions only, not {horizon}")


def enabled(horizon: int) -> bool:
    _check(horizon)
    return bool(_SETTINGS[horizon]().ENABLED)


def job_id(horizon: int) -> str:
    return f"horizon{horizon}_nightly"


def model_output(
    model: MLModel, prediction: Prediction, instrument: Instrument, session: date
) -> ModelOutput:
    """One stored prediction as the workflow's input, with the model's own horizon, role, target and stop."""
    return replace(
        five_day.model_output(model, prediction, instrument, session),
        model_target_pct=model.target_return_pct,
        model_stop_pct=model.stop_return_pct,
    )


def record_prediction(
    db: Session,
    horizon: int,
    prediction: Prediction,
    model: MLModel,
    instrument: Instrument,
    session: date,
    *,
    policies: Any = None,
) -> horizon_records.SaveResult | None:
    """Turn one stored prediction of a `horizon`-session model into its research record. None when the stock is not
    recognised or the model is not a `horizon`-session model. Never creates a stock, never writes another horizon."""
    _check(horizon)
    if model.prediction_horizon_days != horizon or model.id != prediction.model_id:
        return None
    security_id = resolve(
        db, token=instrument.instrument_token, symbol=instrument.tradingsymbol, on_date=session
    )
    if security_id is None:
        return None
    kwargs = {} if policies is None else {"policies": policies}
    record = run_horizon(
        horizon,
        [model_output(model, prediction, instrument, session)],
        session,
        five_day.sessions_from(session, horizon + 3),
        symbol=instrument.tradingsymbol,
        research_caller=True,  # research records only: stamped research_only by the writer
        require_policy_match=True,
        **kwargs,
    )
    if record.model_version is None:
        record = replace(record, model_name=model.name, model_version=model.version)
    result = horizon_records.save_record(
        db,
        record,
        security_id=security_id,
        model_id=model.id,
        scan_key=f"h{horizon}:{session}",
        run_ref=f"prediction:{prediction.id}",
        input_cutoff=prediction.ts,
    )
    if enabled(horizon) and record.decision != NO_DECISION:
        _append_score_history(db, horizon, prediction, model, security_id, session)
    return result


def _append_score_history(
    db: Session, horizon: int, prediction: Prediction, model: MLModel, security_id: int, session: date
) -> None:
    """Record the score in the append-only ledger under this horizon (#352). Record only; never raises into the job."""
    sha = (model.metrics or {}).get("artifact_sha256")
    recipe = ledger.path_c_recipe(
        {
            "model_id": model.id,
            "name": model.name,
            "version": model.version,
            "horizon_days": model.prediction_horizon_days,
            "artifact_sha256": sha,
        }
    )
    try:
        with db.begin_nested():
            ledger.append_score(
                db,
                security_id=security_id,
                session_date=session,
                source="prediction",
                score=prediction.probability,
                horizon_days=horizon,
                model_name=model.name,
                model_version=model.version,
                model_id=model.id,
                scan_key=f"h{horizon}:{session}",
                input_cutoff=prediction.ts,
                run_ref=f"prediction:{prediction.id}",
                recipe=recipe,
            )
    except Exception as exc:  # noqa: BLE001 - the history must never break the research record
        log.warning("horizon_research.ledger_failed", horizon=horizon, error_kind=type(exc).__name__)


def record_day(db: Session, horizon: int, session: date, *, policies: Any = None) -> five_day.DaySummary:
    """Write the research records of every `horizon`-session prediction made on one market session, by ACTIVE models
    only. Safe to run again. Does not commit."""
    _check(horizon)
    summary = five_day.DaySummary(session)
    start, end = five_day._day_bounds(session)
    rows = db.execute(
        select(Prediction, MLModel, Instrument)
        .join(MLModel, MLModel.id == Prediction.model_id)
        .join(Instrument, Instrument.id == Prediction.instrument_id)
        .where(
            Prediction.ts >= start,
            Prediction.ts < end,
            MLModel.prediction_horizon_days == horizon,
            MLModel.status == ModelStatus.ACTIVE,
        )
        .order_by(Prediction.model_id, Prediction.instrument_id, Prediction.ts)
    ).all()
    latest: dict[tuple[int, int], tuple[Prediction, MLModel, Instrument]] = {}
    for prediction, model, instrument in rows:  # the newest prediction of the session per model and stock
        latest[(model.id, instrument.id)] = (prediction, model, instrument)
    linked: dict[int, bool] = {}
    for prediction, model, instrument in latest.values():
        summary.predictions += 1
        if instrument.id not in linked:
            linked[instrument.id] = five_day._link(db, instrument, summary)
        if not linked[instrument.id]:
            continue
        result = record_prediction(db, horizon, prediction, model, instrument, session, policies=policies)
        if result is None:
            summary.unresolved += 1
        elif result.created:
            summary.recorded += 1
        else:
            summary.unchanged += 1
    if summary.predictions == 0:
        summary.zero_records = True
        log.warning("horizon_research.zero_records", horizon=horizon, session=str(session))
    return summary


def job_horizon_research_nightly(horizon: int, now: datetime | None = None) -> dict[str, Any] | None:
    """The nightly pass for the last closed session. Never raises into the worker."""
    from swing_trade_ml.db.session import session_scope

    try:
        session = last_closed_trading_day(now or datetime.now(UTC))
        with session_scope() as db:
            result = record_day(db, horizon, session).as_dict()
        log.info("horizon_research.nightly", horizon=horizon, **result)
        return result
    except Exception as exc:  # noqa: BLE001
        log.error("horizon_research.nightly_failed", horizon=horizon, error_kind=type(exc).__name__)
        return None


def _job_for(horizon: int):
    def job(now: datetime | None = None) -> dict[str, Any] | None:
        return job_horizon_research_nightly(horizon, now)

    job.__name__ = f"job_horizon{horizon}_nightly"
    return job


def register(target, horizon: int) -> bool:
    """Add this horizon's job to a scheduler ONLY when its switch is on. Returns whether it did."""
    if not enabled(horizon):
        return False
    target.add_job(
        _job_for(horizon),
        CronTrigger(timezone=IST, **SCHEDULE),
        id=job_id(horizon),
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    return True


def register_all(target) -> dict[int, bool]:
    return {h: register(target, h) for h in HORIZONS}
