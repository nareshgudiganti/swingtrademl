# ruff: noqa: E501  (long plain-English text)
"""Weekly train/serve parity (#526 R1): does today's feature code still give each model the numbers it learnt on?

Read only. It wraps the h05 lane's parity check (`brain/lanes/h05_parity.py`), which rebuilds a model's own training
data with today's code and compares each input with what the model's saved scaler remembers. That check holds TWO
tables per model and both are read here:

* `training_basis`: inputs rebuilt the way the model was trained (the old obv_slope formula). It is meant to pass.
  If it does not, we cannot even reproduce what the model learnt (wrong file, data or code change).
* `production_path`: inputs built the way the live code builds them today. Failing inputs here are the ones the
  model receives differently from how it learnt them (the known obv_slope case). The overall `ok` flag of the h05
  report only reads the first table, so reading `ok` alone would hide exactly this.

Only the three production models the h05 protocol pins are covered (`verify_models` checks them by id and file hash and
refuses when the feature code changed since the protocol froze it: that refusal is itself shown as a finding). Any other
active model reads "not covered by this check". Nothing is ever "ok" without a positive read.

Weekly, once: one dated JSON file in the report folder (like `services/model_drift.py`), a time budget and a database
advisory lock so a long rebuild cannot overlap itself. No model, score, ledger or decision row is touched.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.services.model_drift import REPORT_MAX_AGE_DAYS, REPORT_STALE_DAYS, _week

log = get_logger(__name__)

CHECK_NAME = "Model parity (training vs today's code)"
LOCK_KEY = 7_300_526_001  # one Postgres advisory lock key for the weekly parity run
MAX_INPUTS_SHOWN = 5

MATCHES = "matches"
DIFFERS_SERVED = "differs_served"  # the live code builds some inputs differently from training
CANNOT_REPRODUCE = "cannot_reproduce"  # even the training-basis rebuild does not match the saved scaler
ORDER_DIFFERS = "order_differs"
NOT_CHECKED = "not_checked"
ERROR = "error"
CANNOT_VERIFY = "cannot_verify"  # report-level: the pinned models or the feature code did not verify


def report_path(directory: Path, day: date) -> Path:
    return directory / f"model-parity-{_week(day)}.json"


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
        from swing_trade_ml.services import model_drift

        pinned = {int(v["id"]) for v in proto.EXPECTED_MODELS.values()}
        return sorted(m.name for m in model_drift.active_models(db) if m.id not in pinned)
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


def _latest(directory: Path) -> tuple[Path, dict | None] | None:
    for path in sorted(directory.glob("model-parity-*.json"), reverse=True):
        try:
            return path, json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return path, None
    return None


def _inputs_text(rows: list[dict]) -> str:
    return ", ".join(
        f"{r.get('input')} ({float(r.get('mean_shift_sd', 0)):+.1f} standard deviations, spread {float(r.get('sd_ratio', 0)):.2f}x)"
        for r in rows
    )


def check_model_parity(now: datetime) -> dict[str, Any]:
    """The daily-check row. Reads one small file. Never ok when nothing was checked."""
    from swing_trade_ml.core.config import settings
    from swing_trade_ml.services.brain_weekly_health import _check

    found = _latest(Path(settings.RELIABILITY_REPORT_DIR))
    if found is None:
        return _check(CHECK_NAME, True, "No parity report yet (the weekly check runs on Sundays).", "info")
    path, report = found
    try:
        if report is None:
            raise ValueError("damaged")
        made = date.fromisoformat(report["day"])
        status = report["status"]
        groups = report.get("groups") or {}
    except (KeyError, TypeError, ValueError):
        detail = f"The latest parity report ({path.name}) could not be read, so parity is not checked."
        return _check(CHECK_NAME, False, detail, "warn")
    age = (now.date() - made).days
    if age > REPORT_STALE_DAYS:
        detail = (
            f"The weekly parity check has not run for over two weeks (the latest is from {made.isoformat()})."
        )
        return _check(CHECK_NAME, False, detail, "warn")
    if age > REPORT_MAX_AGE_DAYS:
        return _check(
            CHECK_NAME, True, f"The latest parity check is from {made.isoformat()}: not this week.", "info"
        )
    if status == CANNOT_VERIFY:
        detail = (
            "The production models could not be verified, so parity is not checked. "
            f"{report.get('reason', '')} The feature code or a model file may have changed."
        )
        return _check(CHECK_NAME, False, detail.strip(), "warn")
    notes = []
    bad = False
    for name, g in sorted(groups.items()):
        s = g.get("status")
        if s == CANNOT_REPRODUCE:
            bad = True
            notes.append(
                f"{name}: today's code cannot reproduce what the model learnt "
                f"({_inputs_text(g.get('training_basis_failing') or [])})."
            )
        elif s == ORDER_DIFFERS:
            bad = True
            notes.append(f"{name}: the model's inputs are in a different order from the code.")
        elif s == DIFFERS_SERVED:
            bad = True
            n = g.get("production_path_failing_count") or 0
            notes.append(
                f"{name}: {n} input(s) reach the model differently from how it learnt them: "
                f"{_inputs_text(g.get('production_path_failing') or [])}."
            )
        elif s in (NOT_CHECKED, ERROR):
            notes.append(f"{name}: not checked ({g.get('reason', 'unknown reason')}).")
    others = report.get("other_active_models") or []
    tail = f" Other active models are not covered by this check: {', '.join(others)}." if others else ""
    if bad:
        return _check(
            CHECK_NAME,
            False,
            " ".join(notes) + " A look is needed. No trading change is made." + tail,
            "warn",
        )
    ok_groups = [n for n, g in groups.items() if g.get("status") == MATCHES]
    if notes or not groups or len(ok_groups) != len(groups):
        detail = " ".join(notes) or "No production model could be checked this week."
        return _check(CHECK_NAME, False, detail + tail, "info")
    detail = f"Today's code gives {', '.join(sorted(ok_groups))} the numbers they learnt on (checked {made.isoformat()})."
    return _check(CHECK_NAME, True, detail + tail)


__all__ = ["CHECK_NAME", "build_report", "check_model_parity", "run_weekly"]
