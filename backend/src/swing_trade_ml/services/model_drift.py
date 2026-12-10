"""Model drift for EVERY active model, weekly, shown in the daily check (#526).

`m09_learn/drift.py` can compare today's inputs with what a model learnt on, but the weekly learning
run only asks it about `swing_classifier`, so the mid and small cap models were never checked. This
service asks the same `drift_report` about each ACTIVE model, writes the answer as one dated file per
week (next to the weekly reliability report) and gives the daily check one row that reads the newest
file.

Message only: it never changes a decision, a threshold or a model, and it calls `drift_report` without
editing the trial-frozen drift module. A model with no recent history reads "no data", never "fine".
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import ModelStatus
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.services.brain_weekly_health import DRIFT_ALARM_PSI

CHECK_NAME = "Model drift (all live models)"
#: A report older than this is "not this week": the check says so instead of repeating old news.
REPORT_MAX_AGE_DAYS = 9
#: Two missed Sundays: past this the weekly job has plainly stopped: a warning, not "not this week".
REPORT_STALE_DAYS = 14


def _week(day: date) -> str:
    iso = day.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def report_path(directory: Path, day: date) -> Path:
    return directory / f"model-drift-{_week(day)}.json"


def active_models(db: Session) -> list[MLModel]:
    """One row per model name: the newest ACTIVE version of each."""
    rows = db.execute(
        select(MLModel).where(MLModel.status == ModelStatus.ACTIVE).order_by(MLModel.name, MLModel.id.desc())
    ).scalars()
    seen: dict[str, MLModel] = {}
    for model in rows:
        seen.setdefault(model.name, model)
    return list(seen.values())


def _one(db: Session, model: MLModel) -> dict[str, Any]:
    from swing_trade_ml.brain.modules.m09_learn import drift as drift_mod

    entry: dict[str, Any] = {"name": model.name, "version": model.version}
    try:
        found = drift_mod.drift_report(db, model.name)
    except Exception as exc:  # noqa: BLE001 - one model's error must not hide the others
        return {**entry, "status": "error", "error": exc.__class__.__name__, "alarms": []}
    if not found:
        return {**entry, "status": "no_data", "alarms": []}
    alarms = [
        {"feature": d["feature"], "psi": round(float(d["psi"]), 3)}
        for d in found
        if (d.get("psi") or 0) >= DRIFT_ALARM_PSI
    ]
    return {**entry, "status": "alarm" if alarms else "ok", "alarms": alarms}


def scan_models(db: Session, today: date) -> dict[str, Any]:
    """Drift for every active model. Read only."""
    return {
        "week": _week(today),
        "day": today.isoformat(),
        "generated_at": datetime.now(UTC).isoformat(),
        "threshold": DRIFT_ALARM_PSI,
        "models": [_one(db, m) for m in active_models(db)],
    }


def run_weekly(db: Session, directory: Path, today: date) -> Path | None:
    """Write this week's file, once. None when it already exists (a rerun redoes nothing)."""
    path = report_path(directory, today)
    if path.exists():
        return None
    result = scan_models(db, today)
    directory.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return path


def _latest(directory: Path) -> tuple[Path, dict | None] | None:
    """The newest weekly file and its content; the content is None when that file is damaged."""
    for path in sorted(directory.glob("model-drift-*.json"), reverse=True):
        try:
            return path, json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return path, None
    return None


def check_model_drift(now: datetime) -> dict[str, Any]:
    """The daily-check row. Quiet only when something was really checked and found fine: a drift above the
    level, a model whose check failed, or a report that cannot be read is a warning; no report yet, an old
    one up to two weeks old, or no model with enough history is information. A report older than two weeks
    is a warning (the weekly job has stopped). Never "ok" when nothing was checked."""
    from swing_trade_ml.brain.modules.m09_learn.drift import _plain_feature_name
    from swing_trade_ml.services.brain_weekly_health import _check

    found = _latest(Path(settings.RELIABILITY_REPORT_DIR))
    if found is None:
        return _check(
            CHECK_NAME, True, "No model drift report yet (the weekly check runs on Sundays).", "info"
        )
    path, report = found
    try:
        if report is None:
            raise ValueError("damaged")
        made = date.fromisoformat(report["day"])
        models = report["models"]
    except (KeyError, TypeError, ValueError):
        detail = (
            f"The latest drift report ({path.name}) could not be read, so drift is not checked. "
            "Look at the Sunday drift job."
        )
        return _check(CHECK_NAME, False, detail, "warn")
    age = (now.date() - made).days
    if age > REPORT_STALE_DAYS:
        detail = (
            f"The weekly drift check hasn't run for over two weeks (the latest is from {made.isoformat()}). "
            "Look at the Sunday drift job."
        )
        return _check(CHECK_NAME, False, detail, "warn")
    if age > REPORT_MAX_AGE_DAYS:
        detail = f"The latest drift check is from {made.isoformat()}: not this week."
        return _check(CHECK_NAME, True, detail, "info")
    alarmed = [m for m in models if m.get("status") == "alarm"]
    errored = [m["name"] for m in models if m.get("status") == "error"]
    checked = [m["name"] for m in models if m.get("status") == "ok"]
    no_data = [m["name"] for m in models if m.get("status") == "no_data"]
    if alarmed or errored:
        parts = []
        for m in alarmed:
            top = max(m["alarms"], key=lambda a: a["psi"])
            more = f" and {len(m['alarms']) - 1} more input(s)" if len(m["alarms"]) > 1 else ""
            parts.append(
                f"{m['name']}: {_plain_feature_name(top['feature'])} has moved a lot compared with its "
                f"reference data (stability index {top['psi']:.2f}){more}."
            )
        if len(errored) == 1:
            parts.append(f"The drift check failed for {errored[0]}, so it is not checked.")
        elif errored:
            parts.append(f"The drift check failed for {', '.join(errored)}, so they are not checked.")
        detail = " ".join(parts) + " A look is needed. No trading change is made."
        return _check(CHECK_NAME, False, detail, "warn")
    if not checked:
        listed = f" (no recent history for {', '.join(no_data)})" if no_data else ""
        return _check(
            CHECK_NAME, True, f"No live model could be checked for drift this week{listed}.", "info"
        )
    detail = f"No drift above {DRIFT_ALARM_PSI:g} for {', '.join(checked)} (checked {made.isoformat()})."
    if no_data:
        detail += f" Not checked (no recent history): {', '.join(no_data)}."
    return _check(CHECK_NAME, True, detail)


__all__ = ["CHECK_NAME", "check_model_drift", "run_weekly", "scan_models"]
