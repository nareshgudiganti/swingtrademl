# ruff: noqa: E501, N818 (long explanatory lines; VersionConflict / InvalidChange read better without an Error suffix)
"""Model registry, phase 1: a read view over models the app already has, plus the owner's research notes.

Reads `ml_models` and `strategies`; the only write is `update_slot`, which touches `model_research_slots`
and the audit log. It imports nothing from the brain, from model training or from model activation, and
nothing in the brain, strategies, ml or workers imports it.

Honesty rules, each covered by a test:
- A model sits in a slot only when its name is on the verified list below AND its horizon is 5, 10 or 15.
  Everything else is Unassigned. A name is never guessed into a cap group.
- Registry status (the `ml_models` row) and strategy usage (which active strategies load it) are two separate
  facts. An ACTIVE row does not imply a strategy uses it.
- Only stored provenance is shown. A value that is not stored is "Unknown", never invented, and the model
  file is never read or hashed here.
- A metric nobody measured is None ("Not measured"), never 0.
"""

from __future__ import annotations

import hashlib
import json
import math
import statistics
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import case, distinct, func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from swing_trade_ml.core import market_session
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.plans import BASE_MODEL
from swing_trade_ml.db.base import utcnow
from swing_trade_ml.db.models.ml import MLModel, Prediction
from swing_trade_ml.db.models.registry import ModelResearchSlot
from swing_trade_ml.db.models.session import User
from swing_trade_ml.db.models.trading import Strategy
from swing_trade_ml.ml.real_question import resolve_model_name
from swing_trade_ml.services import audit
from swing_trade_ml.services.feature_glossary import describe_inputs
from swing_trade_ml.services.lane_slots import HORIZONS, TIERS, fold_name_pattern, prefix_table

#: The only model names mapped to a cap group. Exact matches; no suffix guessing.
VERIFIED_NAMES: dict[str, str] = {
    "swing_classifier": "large",
    "swing_classifier_midcap": "midcap",
    "swing_classifier_smallcap": "smallcap",
}

#: Descriptive labels. None of them means validated, and none of them starts or enables anything.
RESEARCH_STATUSES = ("not_started", "researching", "paused", "dropped")
MAX_NOTE = 2000
MAX_PRIORITY = 9

NOT_MEASURED = "Not measured"


class VersionConflict(Exception):
    """The slot changed since the caller read it."""

    def __init__(self, current: dict[str, Any]):
        super().__init__("slot changed")
        self.current = current


class InvalidChange(ValueError):
    pass


def slot_key(horizon: int, tier: str) -> str:
    return f"{horizon}d-{tier}"


def slot_for(name: str | None, horizon: int | None) -> str | None:
    """The slot a model belongs to, or None (Unassigned). Strict: exact verified name and a known horizon."""
    if horizon not in HORIZONS or not name:
        return None
    if name in VERIFIED_NAMES:
        return slot_key(horizon, VERIFIED_NAMES[name])
    for prefix, lane_horizon, tier in prefix_table():  # the lane families come from services/lane_slots.py
        if name.startswith(prefix) and horizon == lane_horizon:
            return slot_key(horizon, tier)
    return None


#: Model roles (ml_models.model_role). Only "final" (frozen after a passed history test) may be scored by a shadow lane.
ROLES: tuple[str, ...] = ("fold", "final", "prod")


def role_of(m: Any) -> dict[str, Any]:
    """The model's role for display and eligibility. A stored role wins; an unmarked fold-style name is shown as
    "fold" (derived, display only); everything else unmarked is "unmarked". Read-only, never writes."""
    stored = getattr(m, "model_role", None)
    if stored in ROLES:
        return {"role": stored, "recorded": True}
    if fold_name_pattern().match(getattr(m, "name", "") or ""):
        return {"role": "fold", "recorded": False}
    return {"role": "unmarked", "recorded": False}


def _fingerprint(values: list[Any]) -> str | None:
    if not values:
        return None
    return hashlib.sha256(json.dumps(values, separators=(",", ":")).encode()).hexdigest()


def calibration_status(metrics: Any) -> str:
    """Calibrated only when the training run recorded it. A model with no recorded metrics is Unknown."""
    if not isinstance(metrics, dict) or not metrics:
        return "Unknown"
    return "Calibrated" if metrics.get("calibration") else "No calibration recorded"


def _str_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def row_card(metrics: dict[str, Any]) -> dict[str, Any] | None:
    """The model card kept in the row (`metrics["card"]`, written by ml/train.py), read-only (V2-M03-T04 G1).

    None when the row holds no card; a card kept in a sidecar file is read by `sidecar_card` and passed through
    here too, so both sources show the same fields. A stored value of the wrong type is None, never guessed.
    """
    card = metrics.get("card")
    if not isinstance(card, dict):
        return None
    git = card.get("git") if isinstance(card.get("git"), dict) else {}
    training = card.get("training") if isinstance(card.get("training"), dict) else {}
    libs = card.get("libraries")
    seed = training.get("seed")
    dirty = git.get("dirty")
    return {
        "git_sha": _str_or_none(git.get("sha")),
        "git_dirty": dirty if isinstance(dirty, bool) else None,
        "feature_code_sha256": _str_or_none(card.get("feature_code_sha256")),
        # A library that was not installed is stored as None and shown so; any other non-text value is dropped.
        "libraries": (
            {k: v for k, v in libs.items() if isinstance(k, str) and (v is None or isinstance(v, str))}
            if isinstance(libs, dict)
            else None
        ),
        "seed": seed if isinstance(seed, int) and not isinstance(seed, bool) else None,
    }


CARD_SUFFIX = ".card.json"  # brain/card_trainers.py writes `<model file>.card.json` beside the model file
MAX_CARD_BYTES = 64 * 1024  # a real card is about 2 KB; anything bigger is not read


def sidecar_card(m: MLModel) -> dict[str, Any] | None:
    """The card kept beside the model file (V2-M03-T04 S-B), for a model whose row holds none. Read only.

    Returns the card as stored, or None ("Not recorded") for anything not safe or not usable: no artifact path, no
    file, a symlink, a path that resolves outside the model folder (`MODEL_ARTIFACT_DIR`), not a regular file, over
    64 KB, not valid JSON, not a JSON object, or a card that names a different model name or version. It never raises.
    The model file itself is not opened or hashed.
    """
    path = m.artifact_path
    if not isinstance(path, str) or not path:
        return None
    try:
        root = Path(settings.MODEL_ARTIFACT_DIR).resolve()
        artifact = Path(path)
        side = artifact.with_name(artifact.name + CARD_SUFFIX)
        if side.is_symlink():
            return None
        real = side.resolve(strict=True)
        if not real.is_relative_to(root) or not real.is_file() or real.stat().st_size > MAX_CARD_BYTES:
            return None
        with real.open("rb") as fh:
            raw = fh.read(MAX_CARD_BYTES + 1)
        if len(raw) > MAX_CARD_BYTES:
            return None
        card = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, RuntimeError):  # missing, unreadable, bad JSON or encoding, loop in the path
        return None
    if not isinstance(card, dict):
        return None
    named = card.get("model")
    if isinstance(named, dict) and (
        ("name" in named and named["name"] != m.name) or ("version" in named and named["version"] != m.version)
    ):
        return None  # a card for another model
    return card


WILSON_Z = 1.96  # 95% interval


def _num(value: Any) -> float | None:
    """A finite real number, else None. A bool is not a number."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:  # an int too large for a float
        return None


def _count(value: Any) -> int | None:
    """A whole, non-negative count, else None."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def wilson_interval(p: float | None, n: int | None) -> dict[str, float] | None:
    """95% Wilson score interval for a proportion `p` seen over `n` cases. None when either is missing,
    `n` is not above zero or `p` is outside 0..1. Shows how wide the doubt is; it is not a forecast."""
    if p is None or n is None or n <= 0 or not 0.0 <= p <= 1.0:
        return None
    z2 = WILSON_Z**2
    centre = (p + z2 / (2 * n)) / (1 + z2 / n)
    half = WILSON_Z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return {"low": max(0.0, centre - half), "high": min(1.0, centre + half)}


# V2-M03-T02 live record (owner-approved 22 Dec, minimum 20 distinct prediction days). Read only: one grouped SELECT over
# `predictions` (graded rows) and one over the rows still waiting. Nothing is graded, scored, trained or written here.
LIVE_MIN_DAYS = 20
_IST = ZoneInfo("Asia/Kolkata")


def _horizon_end(day: date, horizon_days: int) -> datetime:
    """The end (IST) of the `horizon_days`-th trading day after `day`: the same session count `ml/predict.py:
    trading_horizon_end` uses, kept here so this file does not depend on that pinned module. It is a "waiting" test
    only: the grader itself waits for the horizon's price bars, and a barrier row can be graded early."""
    for _ in range(horizon_days):
        day = market_session.next_trading_day(day)
    return datetime.combine(day, time(23, 59), tzinfo=_IST)


def _share(k: int, n: int, days: int) -> dict[str, Any]:
    """k of n, the share (None when n is 0: "Not recorded", never 0%) and the 95% range, shown only from LIVE_MIN_DAYS days."""
    share = k / n if n else None
    shown = days >= LIVE_MIN_DAYS
    return {"n": n, "k": k, "share": share, "range": wilson_interval(share, n) if shown else None}


def live_records(db: Session, models: list[MLModel], now: datetime | None = None) -> dict[int, dict[str, Any]]:
    """Per model id: its graded live calls and its not-yet-graded calls, split by `label_kind` (barrier and endpoint
    answers are never pooled). A model with no prediction rows is absent (the page says "Not recorded").

    Cost: both reads are grouped in the database, so they return a few rows per model (graded: per label kind; waiting:
    per label kind and prediction day), not one row per call. `predictions.model_id` is indexed; the unevaluated set
    is normally small because the grader clears each row once its horizon's bars exist."""
    now = now or datetime.now(UTC)
    ids = [m.id for m in models]
    if not ids:
        return {}
    day = func.date(func.timezone("Asia/Kolkata", Prediction.ts))
    yes = Prediction.predicted_class == 1
    graded_rows = db.execute(
        select(
            Prediction.model_id,
            Prediction.label_kind,
            func.count(),
            func.coalesce(func.sum(case((Prediction.was_correct.is_(True), 1), else_=0)), 0),
            func.count(distinct(day)),
            func.coalesce(func.sum(case((yes, 1), else_=0)), 0),
            func.coalesce(func.sum(case((yes & Prediction.was_correct.is_(True), 1), else_=0)), 0),
            func.count(distinct(case((yes, day)))),
        )
        .where(Prediction.model_id.in_(ids), Prediction.evaluated_at.is_not(None))
        .group_by(Prediction.model_id, Prediction.label_kind)
    ).all()
    pending_rows = db.execute(
        select(Prediction.model_id, Prediction.label_kind, day, func.count())
        .where(Prediction.model_id.in_(ids), Prediction.evaluated_at.is_(None))
        .group_by(Prediction.model_id, Prediction.label_kind, day)
    ).all()
    horizon = {m.id: m.prediction_horizon_days for m in models}
    groups: dict[int, dict[str, dict[str, Any]]] = {}

    def group(model_id: int, kind: str | None) -> dict[str, Any]:
        return groups.setdefault(model_id, {}).setdefault(
            kind or "endpoint",
            {"graded": 0, "matched": 0, "days": 0, "yes": 0, "yes_reached": 0, "yes_days": 0, "waiting": 0, "ended_not_graded": 0},
        )

    for model_id, kind, n, matched, days, yes_n, yes_ok, yes_days in graded_rows:
        g = group(model_id, kind)
        g.update(graded=int(n), matched=int(matched), days=int(days), yes=int(yes_n), yes_reached=int(yes_ok), yes_days=int(yes_days))
    for model_id, kind, d, n in pending_rows:
        g = group(model_id, kind)
        h = horizon.get(model_id)
        d = d if isinstance(d, date) else date.fromisoformat(str(d))
        # The horizon end is counted in trading sessions (see `_horizon_end`).
        if h is not None and now < _horizon_end(d, h):
            g["waiting"] += int(n)
        else:
            g["ended_not_graded"] += int(n)
    out: dict[int, dict[str, Any]] = {}
    for model_id, kinds in groups.items():
        out[model_id] = {
            "min_days": LIVE_MIN_DAYS,
            "groups": [
                {
                    "label_kind": kind,
                    "graded": g["graded"],
                    "days": g["days"],
                    "matched": _share(g["matched"], g["graded"], g["days"]),
                    "yes_calls": {**_share(g["yes_reached"], g["yes"], g["yes_days"]), "days": g["yes_days"]},
                    "range_shown": g["days"] >= LIVE_MIN_DAYS,
                    "waiting": g["waiting"],
                    "ended_not_graded": g["ended_not_graded"],
                }
                for kind, g in sorted(kinds.items())
            ],
        }
    return out


# V2-M03-T02 slice 2: tell a measured AUC or precision from the fill-in value a trainer stores when it cannot measure
# one. ml/train.py:fit_and_score stores AUC 0.5 when the test set has one outcome, precision 0.0 when the model made
# no positive call (zero_division=0) and precision_at_threshold 0.0 when no call was confident. The fields that decide
# (test_positive_rate, confusion_matrix [[tn, fp], [fn, tp]], confident_signal_count) are in the same metrics JSON.
# measured: shown as stored. placeholder: hidden, with the reason. ambiguous: the fill-in number with nothing to
# decide it, or fields that contradict each other; the stored number is kept with a label and never gets a range.
MEASURED = "measured"
PLACEHOLDER = "placeholder"
AMBIGUOUS = "ambiguous"
AUC_FILL_IN = 0.5
PRECISION_FILL_IN = 0.0


def _check(status: str, reason: str | None = None) -> dict[str, str | None]:
    return {"status": status, "reason": reason}


def _confusion(value: Any) -> tuple[int, int, int, int] | None:
    """(tn, fp, fn, tp) from a stored 2x2 confusion matrix of whole counts, else None."""
    if not (
        isinstance(value, list)
        and len(value) == 2
        and all(isinstance(r, list) and len(r) == 2 for r in value)
    ):
        return None
    cells = [_count(value[0][0]), _count(value[0][1]), _count(value[1][0]), _count(value[1][1])]
    if any(c is None for c in cells):
        return None
    tn, fp, fn, tp = cells
    return tn, fp, fn, tp  # type: ignore[return-value]


def _outcomes(metrics: dict[str, Any], fallback_rate: Any = None) -> str | None:
    """How many outcomes the test set had: "one", "both", "conflict" when the stored fields disagree, None when
    nothing readable says."""
    rate = _num(metrics.get("test_positive_rate"))
    if rate is None:
        rate = _num(fallback_rate)
    from_rate = None
    if rate is not None and 0.0 <= rate <= 1.0:
        from_rate = "one" if rate in (0.0, 1.0) else "both"
    from_matrix = None
    cm = _confusion(metrics.get("confusion_matrix"))
    if cm is not None:
        tn, fp, fn, tp = cm
        negatives, positives = tn + fp, fn + tp
        if negatives + positives > 0:
            from_matrix = "one" if negatives == 0 or positives == 0 else "both"
    if from_rate and from_matrix and from_rate != from_matrix:
        return "conflict"
    return from_rate or from_matrix


def auc_check(value: Any, metrics: Any, fallback_rate: Any = None) -> dict[str, str | None] | None:
    """Is a stored AUC a measured value or the 0.5 stored for a test set with one outcome? None when no AUC."""
    v = _num(value)
    if v is None:
        return None
    outcomes = _outcomes(metrics if isinstance(metrics, dict) else {}, fallback_rate)
    if outcomes == "conflict":
        return _check(
            AMBIGUOUS,
            "The stored test-set counts disagree with each other, so it is unclear whether this was measured.",
        )
    if v == AUC_FILL_IN:
        if outcomes == "one":
            return _check(
                PLACEHOLDER,
                "Not measured: the test set had only one outcome, so the stored 0.5 is a fill-in.",
            )
        if outcomes is None:
            return _check(
                AMBIGUOUS,
                "Stored as 0.500; the row does not show whether this was measured or is the fill-in for a test set "
                "with one outcome.",
            )
        return _check(MEASURED)
    if outcomes == "one":
        return _check(
            AMBIGUOUS,
            "The row says the test set had one outcome, where no AUC can be measured, yet a value is stored.",
        )
    return _check(MEASURED)


def precision_check(value: Any, metrics: Any) -> dict[str, str | None] | None:
    """Is a stored held-out precision measured or the 0.0 stored when the model made no positive call?"""
    v = _num(value)
    if v is None:
        return None
    cm = _confusion(metrics.get("confusion_matrix")) if isinstance(metrics, dict) else None
    calls = None if cm is None else cm[1] + cm[3]
    if v == PRECISION_FILL_IN:
        if calls is None:
            return _check(
                AMBIGUOUS,
                "Stored as 0.0%; the row does not show whether the model made any positive calls, so this may be a "
                "fill-in.",
            )
        if calls == 0:
            return _check(
                PLACEHOLDER,
                "Not measured: the model made no positive calls in the test, so the stored 0.0 is a fill-in.",
            )
        return _check(MEASURED)
    if calls == 0:
        return _check(AMBIGUOUS, "The row says the model made no positive calls, yet a precision is stored.")
    return _check(MEASURED)


def line_precision_check(value: Any, count: Any) -> dict[str, str | None] | None:
    """Is a stored precision at the confidence line measured or the 0.0 stored when no call was confident?"""
    v = _num(value)
    if v is None:
        return None
    n = _count(count)
    if v == PRECISION_FILL_IN:
        if n is None:
            return _check(
                AMBIGUOUS,
                "Stored as 0.0%; the row does not show whether any confident calls were made, so this may be a "
                "fill-in.",
            )
        if n == 0:
            return _check(
                PLACEHOLDER, "No confident calls were made in this test, so the stored 0.0 is a fill-in."
            )
        return _check(MEASURED)
    if n == 0:
        return _check(AMBIGUOUS, "The row says no confident calls were made, yet a precision is stored.")
    return _check(MEASURED)


def _shown(value: Any, check: dict[str, str | None] | None) -> float | None:
    """The value to show: None for a fill-in, the stored number otherwise (an ambiguous one keeps its label)."""
    if check is None or check["status"] == PLACEHOLDER:
        return None
    return _num(value)


def _measured(check: dict[str, str | None] | None) -> bool:
    return check is not None and check["status"] == MEASURED


def _precision_block(precision: Any, n_signals: Any) -> tuple[dict[str, Any], dict[str, str | None] | None]:
    """Precision among the confident calls, and its check. Only a measured value gets a range."""
    n = _count(n_signals)
    check = line_precision_check(precision, n_signals)
    p = _shown(precision, check)
    interval = wilson_interval(p, n) if _measured(check) else None
    return {"precision": p, "n_signals": n, "interval_95": interval}, check


def _spread(values: list[float]) -> dict[str, float] | None:
    if not values:
        return None
    return {"min": min(values), "median": statistics.median(values), "max": max(values)}


def _str_field(d: Any, key: str) -> str | None:
    return _str_or_none(d.get(key)) if isinstance(d, dict) else None


def evaluation_info(m: Any) -> dict[str, Any]:
    """The model's own stored history test, read from its row only (V2-M03-T02). No file, holdout registry or
    verdict is read, and nothing here ranks, scores or recommends. Any value that is missing or of the wrong
    type is None, never guessed."""
    metrics = m.metrics if isinstance(m.metrics, dict) else {}
    split = metrics.get("split") if isinstance(metrics.get("split"), dict) else {}
    folds_raw = metrics.get("walk_forward")
    folds_in = [f for f in folds_raw if isinstance(f, dict)] if isinstance(folds_raw, list) else []
    folds: list[dict[str, Any]] = []
    for f in folds_in:
        fm = f.get("metrics") if isinstance(f.get("metrics"), dict) else {}
        scored = f.get("skipped") is False and bool(fm)
        if scored:
            auc_c = auc_check(fm.get("roc_auc"), fm, f.get("test_positive_rate"))
            block, prec_c = _precision_block(
                fm.get("precision_at_threshold"), fm.get("confident_signal_count")
            )
        else:
            auc_c, prec_c = None, None
            block = {"precision": None, "n_signals": None, "interval_95": None}
        folds.append(
            {
                "fold": _count(f.get("fold")),
                "scored": scored,
                "skipped_reason": _str_or_none(f.get("reason")) if f.get("skipped") is True else None,
                "test_start": _str_field(f, "test_start"),
                "test_end": _str_field(f, "test_end"),
                "n_test": _count(f.get("n_test")),
                "roc_auc": _shown(fm.get("roc_auc"), auc_c) if scored else None,
                **block,
                "checks": {"roc_auc": auc_c, "precision": prec_c},
            }
        )
    scored_folds = [f for f in folds if f["scored"]]
    at_threshold, at_threshold_c = _precision_block(
        metrics.get("precision_at_threshold"), metrics.get("confident_signal_count")
    )
    auc_held_c = auc_check(m.roc_auc, metrics)
    precision_held_c = precision_check(m.precision, metrics)
    return {
        "n_test": _count(metrics.get("test_rows")),
        "n_train": _count(metrics.get("train_rows")),
        "test_start": _str_field(split, "test_start"),
        "test_end": _str_field(split, "test_end"),
        "embargo_days": _count(metrics.get("embargo_days")),
        "asof_cutoff": _str_or_none(metrics.get("asof_cutoff")),
        "threshold": _num(metrics.get("threshold")),
        "at_threshold": at_threshold,
        "held_out": {
            "accuracy": _num(m.accuracy),
            "precision": _shown(m.precision, precision_held_c),
            "recall": _num(m.recall),
            "f1": _num(m.f1_score),
            "roc_auc": _shown(m.roc_auc, auc_held_c),
        },
        "checks": {
            "held_out_roc_auc": auc_held_c,
            "held_out_precision": precision_held_c,
            "at_threshold_precision": at_threshold_c,
        },
        "walk_forward": {
            "n_folds": len(folds),
            "n_scored": len(scored_folds),
            "folds": folds,
            "spread": {
                "n_test": _spread([float(f["n_test"]) for f in scored_folds if f["n_test"] is not None]),
                "roc_auc": _spread([f["roc_auc"] for f in scored_folds if _measured(f["checks"]["roc_auc"])]),
                "precision": _spread(
                    [f["precision"] for f in scored_folds if _measured(f["checks"]["precision"])]
                ),
            },
        },
    }


def provenance(m: MLModel) -> dict[str, Any]:
    metrics = m.metrics if isinstance(m.metrics, dict) else {}
    features = list(m.feature_names or [])
    symbols = sorted(m.training_symbols or [])
    card = row_card(metrics)
    card_source = "row" if card is not None else None
    if card is None:
        side = sidecar_card(m)
        if side is not None:
            card, card_source = row_card({"card": side}), "file"
    stored_file_fp = metrics.get("artifact_sha256")
    return {
        "model_id": m.id,
        "name": m.name,
        "version": m.version,
        "algorithm": m.algorithm,
        "horizon_days": m.prediction_horizon_days,
        "target_return_pct": m.target_return_pct,
        "stop_return_pct": m.stop_return_pct,
        "label_kind": m.label_kind,
        "n_inputs": len(features) or None,
        # Computed from the stored lists (small, cheap, deterministic); not from the model file.
        "inputs_fingerprint": _fingerprint(features),
        "n_training_symbols": len(symbols) or None,
        "training_universe_fingerprint": _fingerprint(symbols),
        "n_samples": m.n_samples,
        "train_start": m.train_start.isoformat() if m.train_start else None,
        "train_end": m.train_end.isoformat() if m.train_end else None,
        "trained_at": m.trained_at.isoformat() if m.trained_at else None,
        "calibration": calibration_status(m.metrics),
        # Only a fingerprint stored at training time counts. The file is never read here.
        "model_file_fingerprint": stored_file_fp if isinstance(stored_file_fp, str) else "Unknown",
        "card": card,
        # Where the card came from: "row" (kept in the registry record), "file" (kept beside the model file) or None.
        "card_source": card_source,
        # V2-M03-T04 S-C: a plain-English line per stored input (static text; "No description yet" when unknown).
        "input_descriptions": describe_inputs(m.feature_names),
        "evaluation": evaluation_info(m),
    }


def _evidence_item(label: str, value: Any, check: dict[str, str | None] | None) -> dict[str, Any]:
    """A placeholder has no value and says why; an ambiguous value keeps its number with the reason as a note."""
    item: dict[str, Any] = {"label": label, "value": _shown(value, check)}
    if check is not None and check["status"] != MEASURED:
        item["note"] = check["reason"]
    return item


def evidence(m: MLModel) -> dict[str, Any]:
    """Historical evidence only; each field says what it is. Forward evidence is read by the page elsewhere."""
    metrics = m.metrics if isinstance(m.metrics, dict) else {}
    line = metrics.get("precision_at_threshold")
    return {
        "historical": {
            "held_out_auc": _evidence_item(
                "Held-out AUC (one historical split; not top-5 performance)",
                m.roc_auc,
                auc_check(m.roc_auc, metrics),
            ),
            "precision_at_threshold": _evidence_item(
                "Precision at threshold (historical split)",
                line,
                line_precision_check(line, metrics.get("confident_signal_count")),
            ),
            "top5_ranking": {"label": "Top-5 ranking performance", "value": None, "note": NOT_MEASURED},
            "net_return_after_costs": {
                "label": "Net return after costs",
                "value": None,
                "note": NOT_MEASURED,
            },
            "drawdown": {"label": "Drawdown", "value": None, "note": NOT_MEASURED},
        },
        "forward": {
            "label": "Forward evidence",
            "value": None,
            "note": "Read from the 5-day test report, not here",
        },
    }


def active_strategy_usage(db: Session) -> dict[str, list[dict[str, Any]]] | None:
    """model name -> active ml_swing strategies that load it. None when strategies cannot be read.

    A strategy loads the ACTIVE version of the name it resolves to (the same resolution the strategy itself
    uses), so this is a statement about names; the caller attaches it only to the ACTIVE version.
    """
    try:
        rows = db.execute(
            select(Strategy).where(Strategy.is_active.is_(True), Strategy.strategy_type == "ml_swing")
        ).scalars()
        usage: dict[str, list[dict[str, Any]]] = {}
        for s in rows:
            name = resolve_model_name((s.params or {}).get("model_name") or BASE_MODEL)
            usage.setdefault(name or BASE_MODEL, []).append(
                {"strategy": s.name, "mode": s.mode, "execution_mode": s.execution_mode}
            )
        return usage
    except SQLAlchemyError:
        return None


def model_view(m: MLModel, usage: dict[str, list[dict[str, Any]]] | None, live: dict[str, Any] | None = None) -> dict[str, Any]:
    if usage is None:
        used_by: list[dict[str, Any]] | None = None  # Unknown
    elif m.status == "ACTIVE":
        used_by = usage.get(m.name, [])
    else:
        used_by = []  # only the ACTIVE version of a name is ever loaded
    return {
        "slot": slot_for(m.name, m.prediction_horizon_days),
        "role": role_of(m),
        "provenance": {**provenance(m), "live_record": live},
        # Two separate facts, never merged into one label.
        "registry_status": m.status,
        "active_strategies": used_by,
        "active_strategies_note": (
            "Unknown (strategies could not be read)"
            if used_by is None
            else "Strategies that name this model and are switched on. A model with status ACTIVE may have none."
        ),
        "evidence": evidence(m),
    }


def _row_out(r: ModelResearchSlot) -> dict[str, Any]:
    return {
        "slot_key": r.slot_key,
        "horizon_days": r.horizon_days,
        "cap_tier": r.cap_tier,
        "research_status": r.research_status,
        "priority": r.priority,
        "note": r.note,
        "version": r.version,
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        "updated_by": r.updated_by,
    }


def _order(r: ModelResearchSlot) -> tuple:
    """Deterministic: priority 1..9 first (ties broken by horizon then size), unranked last in the same order."""
    return (
        r.priority is None,
        r.priority if r.priority is not None else 0,
        -r.horizon_days,
        TIERS.index(r.cap_tier) if r.cap_tier in TIERS else len(TIERS),
        r.slot_key,
    )


def list_slots(db: Session) -> dict[str, Any]:
    slots = sorted(db.execute(select(ModelResearchSlot)).scalars().all(), key=_order)
    usage = active_strategy_usage(db)
    models = (
        db.execute(select(MLModel).order_by(MLModel.created_at.desc(), MLModel.id.desc())).scalars().all()
    )
    live = live_records(db, list(models))
    by_slot: dict[str, list[dict[str, Any]]] = {}
    unassigned: list[dict[str, Any]] = []
    for m in models:
        v = model_view(m, usage, live.get(m.id))
        (by_slot.setdefault(v["slot"], []) if v["slot"] else unassigned).append(v)
    return {
        "ordering": "priority 1 first, unranked last; equal priorities by longer horizon, then large, mid, small",
        "slots": [
            {**_row_out(r), "rank": i + 1, "models": by_slot.get(r.slot_key, [])} for i, r in enumerate(slots)
        ],
        "unassigned": unassigned,
        "statuses": list(RESEARCH_STATUSES),
        "status_note": "Research status is a descriptive label. It does not mean validated and starts nothing.",
    }


def get_model(db: Session, model_id: int) -> dict[str, Any] | None:
    m = db.get(MLModel, model_id)
    return None if m is None else model_view(m, active_strategy_usage(db), live_records(db, [m]).get(m.id))


@dataclass(frozen=True)
class Change:
    priority_set: bool = False
    priority: int | None = None
    status: str | None = None
    note_set: bool = False
    note: str | None = None


def update_slot(
    db: Session,
    key: str,
    expected_version: int,
    change: Change,
    actor: User | None,
    actor_label: str | None = None,
) -> dict[str, Any]:
    """Change a slot's priority, status or note. Compare-and-set on `version`: a stale caller gets VersionConflict."""
    if not (change.priority_set or change.status is not None or change.note_set):
        raise InvalidChange("nothing to change")
    values: dict[str, Any] = {}
    if change.priority_set:
        if change.priority is not None and not (1 <= change.priority <= MAX_PRIORITY):
            raise InvalidChange(f"priority must be 1 to {MAX_PRIORITY}, or empty")
        values["priority"] = change.priority
    if change.status is not None:
        if change.status not in RESEARCH_STATUSES:
            raise InvalidChange("unknown research status")
        values["research_status"] = change.status
    if change.note_set:
        if change.note is not None and len(change.note) > MAX_NOTE:
            raise InvalidChange(f"note is limited to {MAX_NOTE} characters")
        values["note"] = (change.note or "").strip() or None
    current = db.get(ModelResearchSlot, key)
    if current is None:
        raise LookupError(key)
    before = _row_out(current)
    label = actor_label or (actor.username if actor is not None else "api-key")
    now: datetime = utcnow()
    result = db.execute(
        update(ModelResearchSlot)
        .where(ModelResearchSlot.slot_key == key, ModelResearchSlot.version == expected_version)
        .values(**values, version=ModelResearchSlot.version + 1, updated_at=now, updated_by=label[:128])
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        db.expire_all()
        fresh = db.get(ModelResearchSlot, key)
        raise VersionConflict(_row_out(fresh) if fresh is not None else before)
    db.expire_all()
    fresh = db.get(ModelResearchSlot, key)
    after = _row_out(fresh)
    audit.record(
        db,
        "model_slot.update",
        actor=actor,
        actor_label=label,
        target_type="model_slot",
        target_id=key,
        before={k: before[k] for k in values_to_fields(values)},
        after={k: after[k] for k in values_to_fields(values)},
    )
    return after


def values_to_fields(values: dict[str, Any]) -> list[str]:
    return list(values.keys())
