"""A named model's stored predictions, a training-leak guard and strict provenance (#284 G6-G8).

Read-only: nothing here writes, commits or creates a table. `prod`-role models are readable here (research
only); no eligibility code is touched.

- `resolve_model` finds exactly one `ml_models` row for the named model, else refuses.
- `check_cutoff` refuses a window that is not strictly after the model's training end (or any window when the
  training end is unknown): a score on days the model trained on is not out-of-sample.
- `read_scores` reads that model's `predictions` rows, keyed by the permanent security identity and the IST
  session (`ts.astimezone(IST).date()`). Two rows for one stock and session are refused; a missing day is
  absent, never filled.
- `classify` is strict. `original_stored` only when a live `signals` row proves this exact prediction: same
  instrument, created after the session's input cutoff on the same IST session, `features["model"]` equal to
  `name:version` (and `model_id`, if the signal records one, equal to the model's), and
  `features["probability"]` equal to the score rounded the way ml_swing rounds it (4 places), to 1e-9.
  Anything else is `unverified`. A Brain run time alone never qualifies, and no timestamp is ever inferred.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from swing_trade_ml.simulation.source import ModelRef, symbol_on

IST = ZoneInfo("Asia/Kolkata")
PROVENANCE = ("original_stored", "unverified", "post_training_replay", "reconstructed", "forward_paper")
_TOLERANCE = 1e-9
_SIGNAL_PROBABILITY_PLACES = 4  # strategies/ml_swing.py records round(probability, 4)


class TrainingLeakError(ValueError):
    """The window is not strictly after the model's training end, or the training end is unknown."""


class ModelAmbiguousError(ValueError):
    """The named model is not exactly one `ml_models` row."""


@dataclass(frozen=True)
class ModelInfo:
    id: int
    name: str
    version: str
    role: str | None
    prediction_horizon_days: int
    train_end: date | None


@dataclass(frozen=True)
class StoredScore:
    security_id: int
    symbol: str
    session: str
    score: float
    prediction_id: int
    input_cutoff: datetime
    provenance: str


def resolve_model(db: Any, model: ModelRef) -> ModelInfo:
    from sqlalchemy import select

    from swing_trade_ml.db.models import MLModel

    query = select(MLModel).where(MLModel.name == model.name)
    if model.version is not None:
        query = query.where(MLModel.version == model.version)
    rows = list(db.scalars(query.order_by(MLModel.id)))
    if len(rows) != 1:
        raise ModelAmbiguousError(f"{model} matches {len(rows)} models; exactly one is required")
    row = rows[0]
    return ModelInfo(
        id=row.id,
        name=row.name,
        version=row.version,
        role=row.model_role,
        prediction_horizon_days=row.prediction_horizon_days,
        train_end=row.train_end.astimezone(IST).date() if row.train_end is not None else None,
    )


def check_cutoff(info: ModelInfo, first_session: date) -> None:
    if info.train_end is None:
        raise TrainingLeakError(
            f"{info.name}:{info.version} has no training end recorded; cannot prove out-of-sample"
        )
    if first_session <= info.train_end:
        raise TrainingLeakError(
            f"{info.name}:{info.version} trained until {info.train_end}; the window starts {first_session}"
        )


def _input_cutoff(session: date) -> datetime:
    """The session's daily bar is final at SESSION_FINAL (IST); a score cannot have used anything later."""
    from swing_trade_ml.core.market_session import SESSION_FINAL

    return datetime.combine(session, SESSION_FINAL, tzinfo=IST)


def read_scores(
    db: Any, info: ModelInfo, sessions: Sequence[str], universe: Sequence[int]
) -> dict[str, dict[int, StoredScore]]:
    from sqlalchemy import select

    from swing_trade_ml.db.models import Prediction
    from swing_trade_ml.services.identity import consumers

    wanted = {date.fromisoformat(s) for s in sessions}
    members = set(universe)
    if not wanted or not members:
        return {}
    start = datetime.combine(min(wanted) - timedelta(days=1), time(0), tzinfo=IST)
    end = datetime.combine(max(wanted) + timedelta(days=2), time(0), tzinfo=IST)
    rows = db.scalars(
        select(Prediction)
        .where(Prediction.model_id == info.id, Prediction.ts >= start, Prediction.ts < end)
        .order_by(Prediction.ts, Prediction.id)
    )
    security_of: dict[int, int | None] = {}
    found: dict[tuple[int, date], Any] = {}
    clashes: list[tuple[int, date]] = []
    for row in rows:
        day = row.ts.astimezone(IST).date()
        if day not in wanted:
            continue
        if row.instrument_id not in security_of:
            security_of[row.instrument_id] = consumers.security_for_instrument(db, row.instrument_id)
        sid = security_of[row.instrument_id]
        if sid is None or sid not in members:
            continue
        if (sid, day) in found:
            clashes.append((sid, day))
        found[(sid, day)] = row
    if clashes:
        sid, day = sorted(clashes, key=lambda k: (k[1], k[0]))[0]
        raise ValueError(
            f"{len(clashes)} stock-sessions have more than one stored prediction from "
            f"{info.name}:{info.version}; "
            f"first: security {sid} on {day}"
        )
    out: dict[str, dict[int, StoredScore]] = {}
    for (sid, day), row in sorted(found.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        symbol = symbol_on(db, sid, day)
        if symbol is None:
            raise ValueError(f"security {sid} has no symbol on {day}")
        score = StoredScore(
            security_id=sid,
            symbol=symbol,
            session=day.isoformat(),
            score=float(row.probability),
            prediction_id=row.id,
            input_cutoff=_input_cutoff(day),
            provenance="unverified",
        )
        out.setdefault(day.isoformat(), {})[sid] = replace(score, provenance=classify(db, score, info))
    return out


def classify(db: Any, score: StoredScore, info: ModelInfo) -> str:
    from sqlalchemy import select

    from swing_trade_ml.db.models import Prediction
    from swing_trade_ml.db.models.trading import Signal

    prediction = db.get(Prediction, score.prediction_id)
    if prediction is None:
        return "unverified"
    session = date.fromisoformat(score.session)
    next_midnight = datetime.combine(session + timedelta(days=1), time(0), tzinfo=IST)
    signals = db.scalars(
        select(Signal).where(
            Signal.instrument_id == prediction.instrument_id,
            Signal.generated_at > score.input_cutoff,
            Signal.generated_at < next_midnight,
        )
    )
    expected = round(score.score, _SIGNAL_PROBABILITY_PLACES)
    for signal in signals:
        features = signal.features or {}
        if features.get("model") != f"{info.name}:{info.version}":
            continue
        if signal.model_id is not None and signal.model_id != info.id:
            continue
        try:
            recorded = float(features["probability"])
        except (KeyError, TypeError, ValueError):
            continue
        if abs(recorded - expected) <= _TOLERANCE:
            return "original_stored"
    return "unverified"
