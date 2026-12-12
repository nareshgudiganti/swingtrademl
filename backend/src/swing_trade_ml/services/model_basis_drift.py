# ruff: noqa: E501  (long plain-English text)
"""Training-basis drift (#526 R2): are the numbers a model is fed each day like the numbers it learnt on?

Read only. The existing weekly drift check (`services/model_drift.py` -> `brain/modules/m09_learn/drift.py`) rebuilds
its reference by running TODAY'S feature code on the model's training window, so a feature-code change after training
shows up in the reference and the recent data alike and the check cannot see it. This check uses the model's own
saved scaler instead: `scaler.mean_` and `scaler.scale_` are exactly what the model learnt each input to look like.
Recent served values come from the stored daily feature snapshots (what the Brain computed for each stock and day).

Per input: shift = (recent mean - learnt mean) / learnt spread, and ratio = recent spread / learnt spread. A stock-level
input outside the proposed bands is a finding. An input that has the same value for every stock on a day (the market's
situation: VIX, breadth, index trend) is a market input: it is shown with its numbers but never raises a warning alone,
because a real market move is expected to shift it.

Every model reads one of: ok, finding, not comparable, not enough days, not checked. Never ok without a positive read.
Weekly, once, one dated JSON file; it does not write any model, score, ledger or decision row.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.services.model_drift import REPORT_MAX_AGE_DAYS, REPORT_STALE_DAYS, _week

log = get_logger(__name__)

CHECK_NAME = "Training vs serving (inputs against what the model learnt)"
LOCK_KEY = 7_300_526_002
MIN_COMPARABLE_SHARE = 0.8
MAX_INPUTS_SHOWN = 5

OK = "ok"
FINDING = "finding"
NOT_COMPARABLE = "not_comparable"
NOT_ENOUGH_DAYS = "not_enough_days"
NOT_CHECKED = "not_checked"


def report_path(directory: Path, day: date) -> Path:
    return directory / f"model-basis-drift-{_week(day)}.json"


def _bands() -> tuple[float, float, float]:
    from swing_trade_ml.core.config import settings

    return settings.MODEL_BASIS_SHIFT_SD, settings.MODEL_BASIS_RATIO_LOW, settings.MODEL_BASIS_RATIO_HIGH


def compare_inputs(
    frame: pd.DataFrame,
    names: list[str],
    mean: np.ndarray,
    scale: np.ndarray,
    *,
    bands: tuple[float, float, float] | None = None,
    day_col: str = "bar_date",
) -> dict[str, Any]:
    """Pure. `frame` has one row per stock and bar date, one column per input, plus `day_col`.

    Returns comparable and total input counts, stock-level findings and market inputs, each with shift and ratio."""
    shift_max, ratio_lo, ratio_hi = bands or _bands()
    stock_rows: list[dict[str, Any]] = []
    market_rows: list[dict[str, Any]] = []
    comparable = 0
    for i, name in enumerate(names):
        if name not in frame.columns or not float(scale[i]) > 0 or not np.isfinite(float(scale[i])):
            continue
        col = pd.to_numeric(frame[name], errors="coerce")
        values = col.dropna()
        if len(values) < 2:
            continue
        comparable += 1
        # A market input has one value per day: every stock on a day carries the same number.
        per_day = frame.assign(_v=col).dropna(subset=["_v"]).groupby(day_col)["_v"].nunique()
        is_market = bool(len(per_day) and (per_day <= 1).mean() >= 0.9)
        if is_market:
            series = frame.assign(_v=col).dropna(subset=["_v"]).drop_duplicates(subset=[day_col])["_v"]
            shift = (float(series.mean()) - float(mean[i])) / float(scale[i])
            market_rows.append({"input": name, "mean_shift_sd": round(shift, 3), "days": len(series)})
            continue
        shift = (float(values.mean()) - float(mean[i])) / float(scale[i])
        ratio = float(values.std(ddof=0)) / float(scale[i])
        row = {"input": name, "mean_shift_sd": round(shift, 3), "sd_ratio": round(ratio, 3)}
        if abs(shift) > shift_max or not (ratio_lo <= ratio <= ratio_hi):
            stock_rows.append(row)
    stock_rows.sort(key=lambda r: -abs(r["mean_shift_sd"]))
    market_rows.sort(key=lambda r: -abs(r["mean_shift_sd"]))
    return {
        "comparable": comparable,
        "total": len(names),
        "stock_findings": stock_rows,
        "market_inputs": [r for r in market_rows if abs(r["mean_shift_sd"]) > shift_max],
    }


def recent_frame(db: Session, last_dates: int) -> tuple[pd.DataFrame, list[date]]:
    """Feature snapshots (current feature-set version) of the newest `last_dates` bar dates, one row per stock and day."""
    from swing_trade_ml.brain.modules.m02_perception.snapshot import feature_set_version
    from swing_trade_ml.db.models.brain import FeatureSnapshot

    version = feature_set_version()
    dates = sorted(
        db.execute(
            select(FeatureSnapshot.bar_date)
            .where(FeatureSnapshot.feature_set_version == version)
            .distinct()
            .order_by(FeatureSnapshot.bar_date.desc())
            .limit(last_dates)
        ).scalars()
    )
    if not dates:
        return pd.DataFrame(), []
    rows = db.execute(
        select(FeatureSnapshot.symbol, FeatureSnapshot.bar_date, FeatureSnapshot.features).where(
            FeatureSnapshot.feature_set_version == version, FeatureSnapshot.bar_date.in_(dates)
        )
    ).all()
    records = []
    for symbol, bar_date, feats in rows:
        row = dict(feats) if isinstance(feats, (dict, list)) else {}
        row["symbol"], row["bar_date"] = symbol, bar_date
        records.append(row)
    return pd.DataFrame.from_records(records), dates


def backtest(
    frame: pd.DataFrame,
    dates: list[date],
    bundle: dict,
    *,
    window_days: int = 20,
    step_days: int = 5,
    min_days: int = 15,
) -> list[dict[str, Any]]:
    """Read only. How often the proposed bands would have fired, window by window, on stored snapshot history: the
    calibration step the design asks for before R2 may raise a warning. Pure over a frame (no database)."""
    names = list(bundle["feature_names"])
    mean, scale = (
        np.asarray(bundle["scaler"].mean_, dtype=float),
        np.asarray(bundle["scaler"].scale_, dtype=float),
    )
    out = []
    ordered = sorted(dates)
    for end in range(min_days, len(ordered) + 1, step_days):
        window = ordered[max(0, end - window_days) : end]
        if len(window) < min_days:
            continue
        sub = frame[frame["bar_date"].isin(window)]
        res = compare_inputs(sub, names, mean, scale)
        out.append(
            {
                "from": window[0].isoformat(),
                "to": window[-1].isoformat(),
                "days": len(window),
                "comparable": res["comparable"],
                "total": res["total"],
                "stock_findings": len(res["stock_findings"]),
                "worst_stock_inputs": [
                    (r["input"], r["mean_shift_sd"], r["sd_ratio"]) for r in res["stock_findings"][:3]
                ],
                "market_inputs_away": len(res["market_inputs"]),
            }
        )
    return out


def _model_result(
    model: Any, frame: pd.DataFrame, dates: list[date], loader: Callable[[Any], dict]
) -> dict[str, Any]:
    from swing_trade_ml.core.config import settings

    base = {"id": getattr(model, "id", None), "name": model.name, "version": model.version}
    if len(dates) < settings.MODEL_BASIS_MIN_DAYS:
        return {
            **base,
            "status": NOT_ENOUGH_DAYS,
            "days_used": len(dates),
            "reason": f"only {len(dates)} day(s) of stored inputs",
        }
    try:
        bundle = loader(model)
        names = list(bundle["feature_names"])
        scaler = bundle["scaler"]
        mean, scale = np.asarray(scaler.mean_, dtype=float), np.asarray(scaler.scale_, dtype=float)
        if len(mean) != len(names) or len(scale) != len(names):
            raise ValueError("scaler does not match the input list")
    except Exception as exc:  # noqa: BLE001 - one model's file failing must not hide the others
        return {
            **base,
            "status": NOT_CHECKED,
            "reason": f"the model file could not be read ({exc.__class__.__name__})",
        }
    result = compare_inputs(frame, names, mean, scale)
    out = {
        **base,
        "days_used": len(dates),
        "first_day": dates[0].isoformat(),
        "last_day": dates[-1].isoformat(),
        "rows": len(frame),
        "comparable": result["comparable"],
        "total": result["total"],
        "market_inputs": result["market_inputs"][:MAX_INPUTS_SHOWN],
    }
    if result["total"] == 0 or result["comparable"] / result["total"] < MIN_COMPARABLE_SHARE:
        return {
            **out,
            "status": NOT_COMPARABLE,
            "reason": f"only {result['comparable']} of {result['total']} inputs are in the stored snapshots",
        }
    out["stock_findings"] = result["stock_findings"][:MAX_INPUTS_SHOWN]
    out["stock_findings_count"] = len(result["stock_findings"])
    return {**out, "status": FINDING if result["stock_findings"] else OK}


def build_report(
    db: Session,
    today: date,
    *,
    models: list[Any] | None = None,
    loader: Callable[[Any], dict] | None = None,
    frame_and_dates: tuple[pd.DataFrame, list[date]] | None = None,
    budget_seconds: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    from swing_trade_ml.core.config import settings
    from swing_trade_ml.ml import registry
    from swing_trade_ml.services import model_drift

    loader = loader or registry.load_model_artifact
    if models is None:
        models = model_drift.active_models(db)
    frame, dates = (
        frame_and_dates if frame_and_dates is not None else recent_frame(db, settings.MODEL_BASIS_WINDOW_DAYS)
    )
    budget = float(300 if budget_seconds is None else budget_seconds)
    shift_max, ratio_lo, ratio_hi = _bands()
    report: dict[str, Any] = {
        "day": today.isoformat(),
        "week": _week(today),
        "bands": {"mean_shift_sd_max": shift_max, "sd_ratio_band": [ratio_lo, ratio_hi]},
        "models": [],
    }
    started = clock()
    for model in models:
        if clock() - started > budget:
            report["models"].append(
                {
                    "id": model.id,
                    "name": model.name,
                    "version": model.version,
                    "status": NOT_CHECKED,
                    "reason": "the time budget was used up",
                }
            )
            continue
        try:
            report["models"].append(_model_result(model, frame, dates, loader))
        except Exception as exc:  # noqa: BLE001
            report["models"].append(
                {
                    "id": getattr(model, "id", None),
                    "name": model.name,
                    "version": model.version,
                    "status": NOT_CHECKED,
                    "reason": exc.__class__.__name__,
                }
            )
    return report


def run_weekly(
    db: Session, directory: Path, today: date, *, locked: bool | None = None, **kw: Any
) -> Path | None:
    """Write this week's file once. None when it exists, when another run holds the lock or on no models."""
    path = report_path(directory, today)
    if path.exists():
        return None
    got = (
        bool(db.scalar(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": LOCK_KEY}))
        if locked is None
        else locked
    )
    if not got:
        return None
    report = build_report(db, today, **kw)
    directory.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path


def _latest(directory: Path) -> tuple[Path, dict | None] | None:
    for path in sorted(directory.glob("model-basis-drift-*.json"), reverse=True):
        try:
            return path, json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return path, None
    return None


def _plain(name: str) -> str:
    from swing_trade_ml.brain.modules.m09_learn.drift import _plain_feature_name

    return _plain_feature_name(name)


def _inputs_text(rows: list[dict]) -> str:
    return ", ".join(
        f"{_plain(r['input'])} ({r['mean_shift_sd']:+.1f} standard deviations, spread {r.get('sd_ratio', 0):.2f}x)"
        for r in rows
    )


def check_model_basis_drift(now: datetime) -> dict[str, Any]:
    """The daily-check row. Reads one small file. Never ok when nothing was compared."""
    from swing_trade_ml.core.config import settings
    from swing_trade_ml.services.brain_weekly_health import _check

    found = _latest(Path(settings.RELIABILITY_REPORT_DIR))
    if found is None:
        return _check(CHECK_NAME, True, "No report yet (the weekly check runs on Sundays).", "info")
    path, report = found
    try:
        if report is None:
            raise ValueError("damaged")
        made = date.fromisoformat(report["day"])
        models = report["models"]
    except (KeyError, TypeError, ValueError):
        return _check(
            CHECK_NAME,
            False,
            f"The latest report ({path.name}) could not be read, so this is not checked.",
            "warn",
        )
    age = (now.date() - made).days
    if age > REPORT_STALE_DAYS:
        return _check(
            CHECK_NAME,
            False,
            f"The weekly check has not run for over two weeks (the latest is from {made.isoformat()}).",
            "warn",
        )
    if age > REPORT_MAX_AGE_DAYS:
        return _check(
            CHECK_NAME, True, f"The latest check is from {made.isoformat()}: not this week.", "info"
        )
    findings = [m for m in models if m.get("status") == FINDING]
    ok = [m for m in models if m.get("status") == OK]
    other = [m for m in models if m.get("status") not in (FINDING, OK)]
    parts = []
    for m in findings:
        extra = (
            f" and {m['stock_findings_count'] - len(m['stock_findings'])} more"
            if m.get("stock_findings_count", 0) > len(m["stock_findings"])
            else ""
        )
        parts.append(
            f"{m['name']}: {m['stock_findings_count']} of {m['total']} inputs differ from what it learnt: {_inputs_text(m['stock_findings'])}{extra}."
        )
    for m in other:
        parts.append(f"{m['name']}: not compared ({m.get('reason', m.get('status'))}).")
    market = sorted(
        {
            f"{_plain(r['input'])} ({r['mean_shift_sd']:+.1f} SD)"
            for m in models
            for r in m.get("market_inputs", [])
        }
    )
    tail = (
        f" Market inputs away from training (a market move, not a fault): {', '.join(market[:MAX_INPUTS_SHOWN])}."
        if market
        else ""
    )
    if findings:
        return _check(
            CHECK_NAME,
            False,
            " ".join(parts) + " A look is needed. No trading change is made." + tail,
            "warn",
        )
    if not ok:
        return _check(
            CHECK_NAME, False, " ".join(parts) or "No model could be compared this week." + tail, "info"
        )
    days = max(m.get("days_used", 0) for m in ok)
    detail = f"{', '.join(m['name'] for m in ok)}: inputs look like what the model learnt on ({days} days compared, checked {made.isoformat()})."
    if other:
        return _check(CHECK_NAME, False, detail + " " + " ".join(parts) + tail, "info")
    return _check(CHECK_NAME, True, detail + tail)


__all__ = ["CHECK_NAME", "build_report", "check_model_basis_drift", "compare_inputs", "run_weekly"]
