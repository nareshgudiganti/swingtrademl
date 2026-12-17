# ruff: noqa: E501  (long plain-English text)
"""Train/serve evidence for the admin model screen (V2-M03-T03, slice 1). Read only.

Shows the newest of the three existing weekly reports, written by jobs that already run on Sundays:

- parity (`services/model_parity.py`): does today's code give the pinned models the numbers they learnt on?
- drift (`services/model_drift.py`): have the inputs of each active model moved from its reference data?
- training-basis drift (`services/model_basis_drift.py`): do the served inputs look like the model's own scaler?

Each report reads exactly one of four states, worst first:

- mismatch: the report found a difference, or a check failed;
- stale: the newest report is older than the daily check's "this week" limit (REPORT_MAX_AGE_DAYS);
- unavailable: no file, a damaged file, a date in the future, no model, or any model not checked;
- passing: a current report in which every listed model was checked and found fine.

Missing evidence is never passing. This module only reads files: it changes no model, feature, score, job or
decision, and it does not change what the daily check says.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from swing_trade_ml.services import model_basis_drift, model_drift, model_parity

IST = ZoneInfo("Asia/Kolkata")

PASSING = "passing"
MISMATCH = "mismatch"
STALE = "stale"
UNAVAILABLE = "unavailable"

PARITY_PASS = {model_parity.MATCHES}
PARITY_BAD = {
    model_parity.DIFFERS_SERVED,
    model_parity.CANNOT_REPRODUCE,
    model_parity.ORDER_DIFFERS,
    model_parity.ERROR,
}
DRIFT_PASS = {"ok"}
DRIFT_BAD = {"alarm", "error"}
BASIS_PASS = {model_basis_drift.OK}
BASIS_BAD = {model_basis_drift.FINDING}

REPORTS = (
    ("parity", "Parity: training vs today's code", model_parity._latest),
    ("drift", "Input drift (all live models)", model_drift._latest),
    ("basis_drift", "Training vs serving (inputs against what the model learnt)", model_basis_drift._latest),
)


def _model_state(status: Any, passing: set[str], bad: set[str]) -> str:
    if status in bad:
        return MISMATCH
    if status in passing:
        return PASSING
    return UNAVAILABLE  # not checked, no data, or a word this screen does not know


def _note(entry: dict) -> str:
    status = str(entry.get("status") or "no status")
    reason = entry.get("reason") or entry.get("error")
    return f"{status}: {reason}" if reason else status


def _models(key: str, report: dict) -> tuple[list[dict], str | None]:
    """Per-model rows from one report, and a whole-report failure message when there is one."""
    if key == "parity":
        if report.get("status") == model_parity.CANNOT_VERIFY:
            return (
                [],
                f"The production models could not be verified, so parity was not checked. {report.get('reason', '')}".strip(),
            )
        groups = report["groups"]
        rows = [
            {"name": name, "state": _model_state(g.get("status"), PARITY_PASS, PARITY_BAD), "note": _note(g)}
            for name, g in sorted(groups.items())
        ]
        rows += [
            {"name": str(name), "state": UNAVAILABLE, "note": "not covered by this check"}
            for name in report.get("other_active_models") or []
        ]
        return rows, None
    passing, bad = (DRIFT_PASS, DRIFT_BAD) if key == "drift" else (BASIS_PASS, BASIS_BAD)
    return [
        {"name": str(m.get("name")), "state": _model_state(m.get("status"), passing, bad), "note": _note(m)}
        for m in report["models"]
    ], None


def _written_at(path: Path, report: dict) -> tuple[str | None, str | None]:
    if report.get("generated_at"):
        return str(report["generated_at"]), "report"
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(), "file"
    except OSError:
        return None, None


def _one(key: str, title: str, latest: Any, directory: Path, now: datetime) -> dict[str, Any]:
    out: dict[str, Any] = {
        "key": key,
        "title": title,
        "state": UNAVAILABLE,
        "report_day": None,
        "written_at": None,
        "written_at_source": None,
        "file": None,
        "summary": "No report yet (the weekly check runs on Sundays).",
        "models": [],
    }
    found = latest(directory) if directory.is_dir() else None
    if found is None:
        return out
    path, report = found
    out["file"] = path.name
    try:
        if not isinstance(report, dict):
            raise ValueError("damaged")
        made = date.fromisoformat(report["day"])
        rows, failure = _models(key, report)
    except (KeyError, TypeError, ValueError, AttributeError):
        out["summary"] = f"The latest report ({path.name}) could not be read, so this is not checked."
        return out
    out["report_day"] = made.isoformat()
    out["written_at"], out["written_at_source"] = _written_at(path, report)
    out["models"] = rows
    age = (now.astimezone(IST).date() - made).days  # the writers stamp "day" with the IST date
    if age < 0:
        out["summary"] = f"The latest report is dated {made.isoformat()}, after today, so it is not trusted."
        return out
    if age > model_drift.REPORT_MAX_AGE_DAYS:
        out["state"] = STALE
        out["summary"] = (
            f"The latest report is from {made.isoformat()} ({age} days old): not this week. Its results are not current."
        )
        return out
    if failure:
        out["state"] = MISMATCH
        out["summary"] = failure
        return out
    states = [r["state"] for r in rows]
    passed = states.count(PASSING)
    if MISMATCH in states:
        out["state"] = MISMATCH
        out["summary"] = (
            f"{states.count(MISMATCH)} of {len(rows)} model(s) show a mismatch or a failed check. No trading change is made."
        )
    elif not rows:
        out["summary"] = "The report lists no model, so nothing was checked."
    elif passed == len(rows):
        out["state"] = PASSING
        out["summary"] = f"All {len(rows)} model(s) checked and fine."
    else:
        out["summary"] = f"Only {passed} of {len(rows)} model(s) were checked; the rest have no evidence."
    return out


def build(directory: Path, now: datetime) -> dict[str, Any]:
    """The three reports, in a fixed order. Reads at most one file per report."""
    return {
        "stale_after_days": model_drift.REPORT_MAX_AGE_DAYS,
        "reports": [_one(key, title, latest, directory, now) for key, title, latest in REPORTS],
    }


def unavailable(reason: str) -> dict[str, Any]:
    """All three reports as unavailable, when the reports could not be read at all."""
    return {
        "stale_after_days": model_drift.REPORT_MAX_AGE_DAYS,
        "reports": [
            {
                "key": key,
                "title": title,
                "state": UNAVAILABLE,
                "report_day": None,
                "written_at": None,
                "written_at_source": None,
                "file": None,
                "summary": f"The reports could not be read ({reason}).",
                "models": [],
            }
            for key, title, _ in REPORTS
        ],
    }


__all__ = ["MISMATCH", "PASSING", "STALE", "UNAVAILABLE", "build", "unavailable"]
