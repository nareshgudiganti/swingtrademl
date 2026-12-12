# ruff: noqa: E501  (long plain-English text)
"""Weekly train/serve parity (#526 R1), the daily-check side: reads the newest weekly parity file.

The weekly file is written by the h05 lane's `brain/lanes/h05_weekly_parity.py` (registered by
`workers/scheduler.py`), because the parity check it runs lives in that lane. This module only reads that file and
never imports the lane (the lane-isolation guards in tests/test_h05_service.py and tests/test_horizon_research_gate.py
keep it that way). The status words below are the same strings the lane writes; tests/test_model_parity.py checks
they stay equal.

What the row says: a served difference (inputs the model receives differently from how it learnt them, the known
obv_slope case), a training rebuild that does not match, a different input order, or a refusal to verify the pinned
models is a warning. Every pinned model matching is the only "ok". No file, an old, stale or damaged file, or a model
that was not checked never reads "ok". Message only: no model, score, decision or trade changes.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

from swing_trade_ml.services.model_drift import REPORT_MAX_AGE_DAYS, REPORT_STALE_DAYS

CHECK_NAME = "Model parity (training vs today's code)"

MATCHES = "matches"
DIFFERS_SERVED = "differs_served"
CANNOT_REPRODUCE = "cannot_reproduce"
ORDER_DIFFERS = "order_differs"
NOT_CHECKED = "not_checked"
ERROR = "error"
CANNOT_VERIFY = "cannot_verify"
FILE_PREFIX = "model-parity-"


def _latest(directory: Path) -> tuple[Path, dict | None] | None:
    for path in sorted(directory.glob(f"{FILE_PREFIX}*.json"), reverse=True):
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


__all__ = ["CHECK_NAME", "check_model_parity"]
