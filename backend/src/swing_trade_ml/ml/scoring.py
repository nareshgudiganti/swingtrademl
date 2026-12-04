"""One place that scores a stock (#616 rows 1-2).

`score_frame` is pure (no database): it builds the model inputs, takes the newest row, refuses any missing
input, applies the saved scaler and the saved model. `score_stock` loads exactly the newest `BARS_REQUESTED`
candles up to `as_of` and the four market-context frames bounded at the same moment, calls `score_frame` and
returns the number together with the input recipe that made it.

Nothing imports this module yet. The three live scorers (the scan in `strategies/ml_swing.py`, `ml/predict.py`
and the Brain through `predict.py`) each still carry their own copy of these steps; they move onto this file
in rows 9-11 of the #616 design, after the h05 run 1 verdict (28 Jan 2027). Until then
`tests/test_scoring_parity_616.py` is what stops the copies drifting apart.

This module imports the pinned feature files and never edits them. It does not import `ml/predict.py` or
`strategies/ml_swing.py` (it must end up underneath both). No database writes, no orders.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.core import market_session
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.ml.features import build_features
from swing_trade_ml.ml.market_context import (
    load_index_candles,
    load_market_breadth,
    load_sector_candles,
    load_vix_candles,
)
from swing_trade_ml.ml.registry import load_artifact
from swing_trade_ml.ml.sector_map import get_sector_index

log = get_logger(__name__)

# --- constants (design decisions D3 and D4) ---------------------------------------------------------
SCORER = "scoring.score_stock/v1"
BARS_REQUESTED = 400  # D3: one window. Equals the literal in ml/predict.py (a test reads it from the source).
MIN_BARS_GATE = 260  # D4: Path A's gate. Never looser than Path B's old one, so it only removes scores.
LEGACY_PATH_B_GATE = 220  # the literal in ml/predict.py today; kept only so a test can pin it
OBV_SERVED = "served_volume_denominator"  # production since 2026-10-05 (what ml/features.py computes)
OBV_TRAINING = "training_basis"  # the h05 lane's primary score; this module does not compute it
CALLERS = ("A", "B", "C")

_PACKAGE = Path(__file__).resolve().parent.parent
# Same three files, same method as brain/lanes/h05_protocol.FEATURE_CODE_SHA256. predict.py is left out
# on purpose: once the live scorers are moved it only wraps this module.
_FEATURE_CODE_FILES = ("ml/features.py", "ml/market_context.py", "ml/sector_map.py")
_feature_code_cache: dict[str, str] | None = None


def _sha256_normalised(raw: bytes) -> str:
    """sha256 after turning CRLF and lone CR into LF (same method as the h05 pin, plus lone CR)."""
    return hashlib.sha256(raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")).hexdigest()


def feature_code_sha() -> dict[str, str]:
    """Line-ending-normalised sha256 of the files that build the inputs. Computed once per process."""
    global _feature_code_cache
    if _feature_code_cache is None:
        _feature_code_cache = {
            rel: _sha256_normalised((_PACKAGE / rel).read_bytes()) for rel in _FEATURE_CODE_FILES
        }
    return dict(_feature_code_cache)


# --- results ----------------------------------------------------------------------------------------
class NoScoreReason(StrEnum):
    TOO_LITTLE_HISTORY = "too_little_history"
    MISSING_INPUT = "missing_input"
    NO_MODEL = "no_model"


@dataclass(frozen=True, slots=True)
class NoScore:
    """No number, and why. Never an imputed number."""

    reason: NoScoreReason
    detail: str = ""


class ContextFrames(NamedTuple):
    """The four market-context frames `build_features` requires, in its argument order."""

    index: pd.DataFrame
    sector: pd.DataFrame
    vix: pd.DataFrame
    breadth: pd.DataFrame


@dataclass(frozen=True, slots=True)
class InputRecipe:
    """How a score was made. `recipe_id` is the equality test for "same recipe".

    `scored_bar_ts` and `bar_final` describe the bar, not the recipe, so they are stored but are not part
    of `recipe_id`. Neither is `model["id"]`: it is a database row id, different on local and prod for the
    same model, so it is stored but `recipe_id` is built from portable fields only (model name, version,
    horizon_days, artifact_sha16 and the non-model fields). `horizon_days` keeps 5D, 10D and 15D recipes
    apart without joining the mutable `ml_models` row.
    """

    scorer: str
    caller: str | None
    obv_basis: str
    bar_window: str  # "<requested>/<used>", e.g. "400/400"
    min_bars_gate: int
    # {"id": int, "name": str, "version": str, "horizon_days": int, "artifact_sha16": str | None}
    model: dict[str, Any]
    feature_code_sha: dict[
        str, str
    ]  # {"ml/features.py": hex64, "ml/market_context.py": ..., "ml/sector_map.py": ...}
    scored_bar_ts: str | None = None  # ISO 8601, UTC offset kept
    bar_final: bool | None = None  # settled end-of-day bar? (#316 hook; stored, never used to change a score)

    def _identity(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("scored_bar_ts")
        d.pop("bar_final")
        d["model"] = {k: v for k, v in d["model"].items() if k != "id"}  # DB row id is not portable
        return d

    @property
    def recipe_id(self) -> str:
        blob = json.dumps(self._identity(), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]

    def to_dict(self) -> dict[str, Any]:
        """The JSON-safe record stored in a `recipe` jsonb column, with `recipe_id` beside it."""
        return {**asdict(self), "recipe_id": self.recipe_id}


@dataclass(slots=True)
class ScoreResult:
    instrument_id: int
    symbol: str
    probability: float
    predicted_class: int
    price: float
    ts: datetime
    features: dict[str, float]
    recipe: InputRecipe = field(repr=False)


# --- the pure part ----------------------------------------------------------------------------------
def score_frame(
    candles: pd.DataFrame, context: ContextFrames, bundle: dict[str, Any]
) -> tuple[float, pd.DataFrame] | NoScore:
    """Probability for the newest candle in `candles`, plus that candle's one-row input frame.

    `candles` is ascending OHLCV (ts, open, high, low, close, volume). Any missing input for this model's own
    input list gives `NoScore(MISSING_INPUT)`: imputing would feed the model a vector unlike anything it
    trained on. The history gate is the caller's job (`score_stock`), because it is a choice about which
    stocks get a score, not about how a score is computed.
    """
    feature_names: list[str] = list(bundle["feature_names"])
    for name, frame in zip(ContextFrames._fields, context, strict=True):
        if frame.empty:  # build_features would raise on the merge; a missing frame is a missing input
            return NoScore(NoScoreReason.MISSING_INPUT, f"market context frame '{name}' is empty")
    featured = build_features(candles, context.index, context.sector, context.vix, context.breadth)
    row = featured.iloc[[-1]]
    x = row[feature_names]
    if x.isna().to_numpy().any():
        return NoScore(NoScoreReason.MISSING_INPUT, "indicators still warming up")
    x_scaled = bundle["scaler"].transform(x.to_numpy(dtype=np.float64))
    estimator = bundle["estimator"]
    if hasattr(estimator, "predict_proba"):
        probability = float(estimator.predict_proba(x_scaled)[0, 1])
    else:
        probability = float(estimator.predict(x_scaled)[0])
    return probability, row


# --- the database part ------------------------------------------------------------------------------
_bundle_cache: dict[tuple[int, str], dict[str, Any]] = {}


def clear_cache() -> None:
    _bundle_cache.clear()


def _get_bundle(model: MLModel) -> dict[str, Any]:
    key = (model.id, model.artifact_path or "")
    if key not in _bundle_cache:
        if not model.artifact_path:
            raise ValueError(f"Model {model.name}:{model.version} has no artifact")
        _bundle_cache[key] = load_artifact(model.artifact_path)
    return _bundle_cache[key]


def _artifact_sha16(model: MLModel) -> str | None:
    sha = (model.metrics or {}).get("artifact_sha256")
    return sha[:16] if isinstance(sha, str) and sha else None


def _load_candles(db: Session, instrument_id: int, interval: str, as_of: datetime | None) -> pd.DataFrame:
    """The newest `BARS_REQUESTED` candles with ts <= as_of, ascending (same shape as `load_candles`)."""
    cols = [Candle.ts, Candle.open, Candle.high, Candle.low, Candle.close, Candle.volume]
    stmt = select(*cols).where(Candle.instrument_id == instrument_id, Candle.interval == interval)
    if as_of is not None:
        stmt = stmt.where(Candle.ts <= as_of)
    rows = list(reversed(db.execute(stmt.order_by(Candle.ts.desc()).limit(BARS_REQUESTED)).all()))
    names = ["ts", "open", "high", "low", "close", "volume"]
    if not rows:
        return pd.DataFrame(columns=names)
    df = pd.DataFrame(rows, columns=names)
    df["volume"] = df["volume"].astype("float64")
    return df


def _is_final(ts: datetime, now: datetime | None) -> bool:
    now = now or datetime.now(UTC)
    return ts.astimezone(market_session.IST).date() <= market_session.last_closed_trading_day(now)


def score_stock(
    db: Session,
    instrument: Instrument,
    model: MLModel | None,
    *,
    as_of: datetime | None = None,
    interval: str = "day",
    caller: str | None = None,
    now: datetime | None = None,
) -> ScoreResult | NoScore:
    """Score one stock on its newest bar at or before `as_of` (default: the newest stored bar). Read-only."""
    if model is None or not model.artifact_path:
        return NoScore(NoScoreReason.NO_MODEL, "no model, or a model without an artifact")
    if caller is not None and caller not in CALLERS:
        raise ValueError(f"caller must be one of {CALLERS} or None")
    if as_of is not None and as_of.tzinfo is None:
        as_of = as_of.replace(tzinfo=UTC)

    df = _load_candles(db, instrument.id, interval, as_of)
    if len(df) < MIN_BARS_GATE:
        log.debug("scoring.too_little_history", symbol=instrument.tradingsymbol, rows=len(df))
        return NoScore(NoScoreReason.TOO_LITTLE_HISTORY, f"{len(df)} bars, need {MIN_BARS_GATE}")

    bundle = _get_bundle(model)
    upto = pd.Timestamp(as_of) if as_of is not None else None
    context = ContextFrames(
        load_index_candles(db, interval, upto=upto),
        load_sector_candles(db, get_sector_index(instrument.tradingsymbol), interval, upto=upto),
        load_vix_candles(db, interval, upto=upto),
        load_market_breadth(db, interval, upto=upto),
    )
    out = score_frame(df, context, bundle)
    if isinstance(out, NoScore):
        log.debug("scoring.missing_input", symbol=instrument.tradingsymbol)
        return out
    probability, row = out

    ts = pd.Timestamp(row["ts"].iloc[0]).to_pydatetime()
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    recipe = InputRecipe(
        scorer=SCORER,
        caller=caller,
        obv_basis=OBV_SERVED,
        bar_window=f"{BARS_REQUESTED}/{len(df)}",
        min_bars_gate=MIN_BARS_GATE,
        model={
            "id": model.id,
            "name": model.name,
            "version": model.version,
            "horizon_days": int(model.prediction_horizon_days),
            "artifact_sha16": _artifact_sha16(model),
        },
        feature_code_sha=feature_code_sha(),
        scored_bar_ts=ts.isoformat(),
        bar_final=_is_final(ts, now),
    )
    return ScoreResult(
        instrument_id=instrument.id,
        symbol=instrument.tradingsymbol,
        probability=probability,
        predicted_class=int(probability >= 0.5),
        price=float(row["close"].iloc[0]),
        ts=ts,
        features={k: float(v) for k, v in row[list(bundle["feature_names"])].iloc[0].items()},
        recipe=recipe,
    )
