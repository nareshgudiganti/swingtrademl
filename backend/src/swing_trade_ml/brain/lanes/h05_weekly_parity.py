# ruff: noqa: E501  (long plain-English text)
"""Weekly train/serve parity report (#526 R1): does today's feature code still give each model the numbers it learnt on?

Read only. It runs this lane's parity check (`h05_parity.check_group`), which rebuilds a model's own training data with
today's code and compares each input with what the model's saved scaler remembers. That check holds TWO tables per
model and both are summarised here:

* `training_basis`: inputs rebuilt the way the model was trained (the old obv_slope formula). It is meant to pass.
  If it does not, we cannot even reproduce what the model learnt (wrong file, data or code change).
* `production_path`: inputs built the way the live code builds them today. Failing inputs here are the ones the
  model receives differently from how it learnt them (the known obv_slope case). The overall `ok` flag of the parity
  check only reads the first table, so reading `ok` alone would hide exactly this.

Only the three production models the h05 protocol pins are covered (`verify_models` checks them by id and file hash and
refuses when the feature code changed since the protocol froze it: that refusal is itself the finding). Any other
active model is listed as "not covered by this check". Nothing is ever "ok" without a positive read.

It lives in the lane because the code it runs lives here, and it imports nothing outside the lane's allowed set
(no services, workers, brokers or brain decision code). It writes one dated JSON file per week; the daily check reads
that file through `services/model_parity.py`, which never imports the lane. The weekly job is registered by
`workers/scheduler.py`. A time budget and a database advisory lock stop a long rebuild from overlapping itself. No
model, score, ledger, lane or decision row is touched.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from swing_trade_ml.core.enums import ModelStatus
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.db.models.ml import MLModel

log = get_logger(__name__)

LOCK_KEY = 7_300_526_001  # one Postgres advisory lock key for the weekly parity run
MAX_INPUTS_SHOWN = 5

# The report's words. `services/model_parity.py` keeps the same strings to read the file (it may not import the
# lane); tests/test_model_parity.py checks the two sets are equal.
MATCHES = "matches"
DIFFERS_SERVED = "differs_served"  # the live code builds some inputs differently from training
CANNOT_REPRODUCE = "cannot_reproduce"  # even the training-basis rebuild does not match the saved scaler
ORDER_DIFFERS = "order_differs"
NOT_CHECKED = "not_checked"
ERROR = "error"
CANNOT_VERIFY = "cannot_verify"  # report-level: the pinned models or the feature code did not verify
FILE_PREFIX = "model-parity-"


def _week(day: date) -> str:
    iso = day.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def report_path(directory: Path, day: date) -> Path:
    return directory / f"{FILE_PREFIX}{_week(day)}.json"


def _worst(inputs: list[dict]) -> list[dict]:
    return sorted(inputs, key=lambda i: -abs(float(i.get("mean_shift_sd", 0.0))))[:MAX_INPUTS_SHOWN]


def summarise_group(result: dict) -> dict[str, Any]:
    """One model's two tables and input order, as a small stored summary and one status word."""
    train = result.get("training_basis") or {}
    prod = result.get("production_path") or {}
    train_bad = list(train.get("inputs_failing") or [])
    prod_bad = list(prod.get("inputs_failing") or [])
    if not train.get("ok", False):
        status = CANNOT_REPRODUCE
    elif not result.get("order_matches_code", False):
        status = ORDER_DIFFERS
    elif not prod.get("ok", False):
        status = DIFFERS_SERVED
    else:
        status = MATCHES
    return {
        "status": status,
        "rows_compared": result.get("rows_compared"),
        "n_inputs": result.get("n_inputs"),
        "training_basis_failing": _worst(train_bad),
        "production_path_failing": _worst(prod_bad),
        "production_path_failing_count": len(prod_bad),
    }


def build_report(
    db: Session,
    today: date,
    *,
    verify: Callable[[Session], dict] | None = None,
    check_group: Callable[[Session, Any], dict] | None = None,
    budget_seconds: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """The weekly report. Never raises: a failure is part of the report."""
    from swing_trade_ml.brain.lanes import h05_models, h05_parity
    from swing_trade_ml.brain.lanes import h05_protocol as proto
    from swing_trade_ml.core.config import settings

    verify = verify or h05_models.verify_models
    check_group = check_group or h05_parity.check_group
    budget = float(settings.MODEL_PARITY_BUDGET_SECONDS if budget_seconds is None else budget_seconds)
    report: dict[str, Any] = {
        "day": today.isoformat(),
        "week": _week(today),
        "thresholds": {
            "mean_shift_sd_max": proto.PARITY_MEAN_SHIFT_MAX,
            "sd_ratio_band": list(proto.PARITY_SD_RATIO_BAND),
        },
        "groups": {},
        "other_active_models": _other_active(db, proto),
    }
    try:
        models = verify(db)
    except Exception as exc:  # noqa: BLE001 - a refusal to verify is the finding, not a crash
        report["status"] = CANNOT_VERIFY
        report["reason"] = f"{exc.__class__.__name__}: {str(exc)[:300]}"
        return report
    started = clock()
    for group, model in models.items():
        if clock() - started > budget:
            report["groups"][group] = {"status": NOT_CHECKED, "reason": "the time budget was used up"}
            continue
        try:
            report["groups"][group] = summarise_group(check_group(db, model))
        except Exception as exc:  # noqa: BLE001 - one model failing must not hide the others
            log.warning("model_parity.group_failed", group=group, error=exc.__class__.__name__)
            report["groups"][group] = {"status": ERROR, "reason": exc.__class__.__name__}
    report["status"] = "checked"
    return report


def _other_active(db: Session, proto: Any) -> list[str]:
    """Names of ACTIVE models this check does not cover (everything but the three pinned ids)."""
    try:
        pinned = {int(v["id"]) for v in proto.EXPECTED_MODELS.values()}
        rows = db.execute(select(MLModel.id, MLModel.name).where(MLModel.status == ModelStatus.ACTIVE)).all()
        return sorted({name for model_id, name in rows if model_id not in pinned})
    except Exception:  # noqa: BLE001
        return []


def run_weekly(
    db: Session, directory: Path, today: date, *, locked: bool | None = None, **kw: Any
) -> Path | None:
    """Write this week's file, once. None when it exists, when another run holds the lock, or when it could not
    be written. `locked` is for tests (None takes the real advisory lock)."""
    path = report_path(directory, today)
    if path.exists():
        return None
    got = (
        bool(db.scalar(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": LOCK_KEY}))
        if locked is None
        else locked
    )
    if not got:
        log.info("model_parity.skipped_locked")
        return None
    report = build_report(db, today, **kw)
    directory.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path


__all__ = ["build_report", "report_path", "run_weekly", "summarise_group"]
