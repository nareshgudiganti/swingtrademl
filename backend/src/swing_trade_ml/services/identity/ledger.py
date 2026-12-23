# ruff: noqa: E501 (long explanatory lines)
"""The score ledger writer and reader (#389 S2, IDENTITY-CONTRACTS.md section 4).

Rules: write-once. The same key and the same value is a no-op; the same key with a DIFFERENT value is a new,
numbered revision that points at the one it replaces (`supersedes_id`); nothing is ever updated or deleted (the
database refuses it). A score that could not be produced is written as a `missing` row, never as 0 and never left
out for a stock that was meant to be scored. None of these functions commits; the caller does.

The key is (security, session date, horizon, source, model name, model version, revision). `session_date` is the
market session of the candle that was scored, never the clock day of the call.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from swing_trade_ml.db.models.identity import (
    LEDGER_MISSING,
    LEDGER_SCORED,
    LEDGER_STATUSES,
    SOURCES,
    ScoreLedger,
)

# Only these two names, only to RECORD how a score was made, never to score (tests/test_scoring_parity_616.py).
from swing_trade_ml.ml.scoring import LEGACY_PATH_B_GATE, OBV_SERVED, InputRecipe, feature_code_sha

_SAME = 1e-12
_ATTEMPTS = 4

# --- recipes recorded by the writers (#616 row 6) -----------------------------------------------------------
# These only DESCRIBE how the live scorers work today; nothing here scores anything. The numbers are the ones in
# force in the scorers (pinned, so not edited here): Path A loads `min_bars_required() + 50` = 310 bars with a
# gate of 260 (strategies/ml_swing.py, services/engine.py); Path C goes through ml/predict.py: 400 bars, gate 220.
# How many bars were really used is not known at this point, so the window reads "<requested>/unrecorded".
# Both are stamped at write time, so they use today's feature-code hash; a late import of an old run is refused
# (see `append_from_brain_run`) rather than stamped with code it was not made with.
_PATH_A_BARS = 310
_PATH_A_GATE = 260
_PATH_C_BARS = 400
_BRAIN_STAMP_MAX_AGE = timedelta(days=2)


def path_a_recipe(
    model: Any | None,
    model_name: str,
    model_version: str,
    *,
    scored_bar_ts: str | None = None,
    bar_final: bool | None = None,
) -> dict[str, Any]:
    """The recipe record for a score made by the v1 scan (or the tracker, which scores through the same strategy)."""
    sha = ((getattr(model, "metrics", None) or {}).get("artifact_sha256")) if model is not None else None
    return InputRecipe(
        scorer="ml_swing.evaluate",
        caller="A",
        obv_basis=OBV_SERVED,
        bar_window=f"{_PATH_A_BARS}/unrecorded",
        min_bars_gate=_PATH_A_GATE,
        model={
            "id": None if model is None else model.id,
            "name": model_name,
            "version": model_version,
            "horizon_days": None if model is None else model.prediction_horizon_days,
            "artifact_sha16": sha[:16] if isinstance(sha, str) and sha else None,
        },
        feature_code_sha=feature_code_sha(),
        scored_bar_ts=scored_bar_ts,
        bar_final=bar_final,
    ).to_dict()


def path_c_recipe(identity: dict[str, Any] | None = None) -> dict[str, Any]:
    """The recipe record for a score made inside a Brain run.

    `identity` is the model the run itself recorded (`brain.score_evidence.run_model_identity`). With none recorded
    the model fields stay null ("model not recorded"): the active model is never guessed."""
    identity = identity or {}
    sha = identity.get("artifact_sha256")
    return InputRecipe(
        scorer="predict.predict_instrument",
        caller="C",
        obv_basis=OBV_SERVED,
        bar_window=f"{_PATH_C_BARS}/unrecorded",
        min_bars_gate=LEGACY_PATH_B_GATE,
        model={
            "id": identity.get("model_id"),
            "name": identity.get("name"),
            "version": identity.get("version"),
            "horizon_days": identity.get("horizon_days"),
            "artifact_sha16": sha[:16] if isinstance(sha, str) and sha else None,
        },
        feature_code_sha=feature_code_sha(),
    ).to_dict()


@dataclass(frozen=True)
class LedgerResult:
    row_id: int
    revision: int
    created: bool  # False = the same value was already recorded (a retry): nothing was written


def _latest(
    db: Session,
    security_id: int,
    session_date: date,
    horizon_days: int | None,
    source: str,
    model_name: str,
    model_version: str,
) -> ScoreLedger | None:
    horizon = (
        ScoreLedger.horizon_days.is_(None)
        if horizon_days is None
        else ScoreLedger.horizon_days == horizon_days
    )
    return db.scalar(
        select(ScoreLedger)
        .where(
            ScoreLedger.security_id == security_id,
            ScoreLedger.session_date == session_date,
            horizon,
            ScoreLedger.source == source,
            ScoreLedger.model_name == model_name,
            ScoreLedger.model_version == model_version,
        )
        .order_by(ScoreLedger.revision.desc())
        .limit(1)
    )


def _same_value(row: ScoreLedger, score: float | None, status: str, recipe_id: str | None = None) -> bool:
    """Same status, same score (within _SAME) and, when the caller states a recipe, the same recipe. A caller
    that states none has nothing new to say, so it never makes a revision on its own."""
    if row.status != status:
        return False
    if recipe_id is not None and row.recipe_id != recipe_id:
        return False
    if row.score is None or score is None:
        return row.score is None and score is None
    return abs(row.score - score) < _SAME


def append_score(
    db: Session,
    *,
    security_id: int,
    session_date: date,
    source: str,
    score: float | None,
    horizon_days: int | None = None,
    model_name: str = "",
    model_version: str = "",
    status: str = LEDGER_SCORED,
    model_id: int | None = None,
    scan_key: str | None = None,
    input_cutoff: datetime | None = None,
    run_ref: str | None = None,
    note: str | None = None,
    recipe: dict[str, Any] | None = None,
) -> LedgerResult:
    """Record one score once. A retry is a no-op; a changed value (or a changed recipe) is the next revision.

    `recipe` is an `InputRecipe.to_dict()` (#616 row 6), stored as given; None keeps the columns NULL, which
    reads "recipe not recorded"."""
    if status not in LEDGER_STATUSES:
        raise ValueError(f"unknown ledger status {status!r}")
    if source not in SOURCES:
        raise ValueError(f"unknown ledger source {source!r}")
    if status == LEDGER_SCORED and score is None:
        raise ValueError("a scored row needs a score; use append_missing for a gap")
    recipe_id = recipe.get("recipe_id") if recipe else None
    for _ in range(_ATTEMPTS):
        latest = _latest(db, security_id, session_date, horizon_days, source, model_name, model_version)
        if latest is not None and _same_value(latest, score, status, recipe_id):
            return LedgerResult(latest.id, latest.revision, False)
        values: dict[str, Any] = {
            "security_id": security_id,
            "session_date": session_date,
            "horizon_days": horizon_days,
            "source": source,
            "model_id": model_id,
            "model_name": model_name,
            "model_version": model_version,
            "score": score,
            "status": status,
            "scan_key": scan_key,
            "revision": 1 if latest is None else latest.revision + 1,
            "supersedes_id": None if latest is None else latest.id,
            "input_cutoff": input_cutoff,
            "run_ref": run_ref,
            "note": note,
            "recipe_id": recipe_id,
            "recipe": recipe,
        }
        row_id = db.execute(
            pg_insert(ScoreLedger).values(**values).on_conflict_do_nothing().returning(ScoreLedger.id)
        ).scalar_one_or_none()
        if row_id is not None:
            return LedgerResult(row_id, values["revision"], True)
        # Another writer took this revision a moment ago: look again (it may be the very same value).
    raise RuntimeError("the score ledger could not record this row after several attempts")


def append_missing(
    db: Session,
    *,
    security_id: int,
    session_date: date,
    source: str,
    reason: str,
    horizon_days: int | None = None,
    model_name: str = "",
    model_version: str = "",
    scan_key: str | None = None,
    status: str = LEDGER_MISSING,
) -> LedgerResult:
    """A gap is a row: the stock was meant to be scored that session and was not. Never a 0."""
    return append_score(
        db,
        security_id=security_id,
        session_date=session_date,
        source=source,
        score=None,
        horizon_days=horizon_days,
        model_name=model_name,
        model_version=model_version,
        status=status,
        scan_key=scan_key,
        note=reason,
    )


def append_missing_for_universe(
    db: Session,
    *,
    session_date: date,
    universe_security_ids: Iterable[int],
    scored_security_ids: Iterable[int],
    source: str,
    reason: str = "no score was produced for this stock in this scan",
    horizon_days: int | None = None,
    model_name: str = "",
    model_version: str = "",
    scan_key: str | None = None,
    reasons: Mapping[int, str] | None = None,
) -> int:
    """Write a `missing` row for every stock the scan was meant to cover and did not score. Returns rows written.

    `reasons` (security id -> why) replaces the general `reason` for the stocks it names."""
    scored = set(scored_security_ids)
    written = 0
    for security_id in sorted(set(universe_security_ids) - scored):
        result = append_missing(
            db,
            security_id=security_id,
            session_date=session_date,
            source=source,
            reason=(reasons or {}).get(security_id, reason),
            horizon_days=horizon_days,
            model_name=model_name,
            model_version=model_version,
            scan_key=scan_key,
        )
        written += 1 if result.created else 0
    return written


def aware_cutoff(value: datetime | None, name: str = "written_by") -> datetime | None:
    """V2-M02-T02 E1: a point-in-time cutoff must carry its zone (a naive time would be read in the machine's own
    zone). None stays None: no cutoff, today's behaviour."""
    if value is not None and value.tzinfo is None:
        raise ValueError(f"`{name}` must be timezone-aware")
    return value


def history(
    db: Session,
    security_id: int,
    *,
    view: str = "latest",
    horizon_days: int | None = None,
    source: str | None = None,
    since: date | None = None,
    until: date | None = None,
    written_by: datetime | None = None,
) -> list[ScoreLedger]:
    """One stock's rows, oldest session first. `view`: "latest" (the newest revision of each key; what a screen
    shows), "first" (revision 1 of each key; the evidence) or "all" (every revision). Gaps come back as rows
    with status 'missing'; a session with no row at all is simply absent.

    `written_by` (V2-M02-T02 E1): only rows written by then (`scored_at`), filtered BEFORE the view is resolved,
    so "latest" is the newest revision known at that time and a row written later is simply absent."""
    if view not in ("latest", "first", "all"):
        raise ValueError("view must be latest, first or all")
    aware_cutoff(written_by)
    query = select(ScoreLedger).where(ScoreLedger.security_id == security_id)
    if written_by is not None:
        query = query.where(ScoreLedger.scored_at <= written_by)
    if horizon_days is not None:
        query = query.where(ScoreLedger.horizon_days == horizon_days)
    if source is not None:
        query = query.where(ScoreLedger.source == source)
    if since is not None:
        query = query.where(ScoreLedger.session_date >= since)
    if until is not None:
        query = query.where(ScoreLedger.session_date <= until)
    rows = list(db.scalars(query.order_by(ScoreLedger.session_date, ScoreLedger.id)))
    if view == "all":
        return rows
    best: dict[tuple, ScoreLedger] = {}
    for row in rows:
        key = (row.session_date, row.horizon_days, row.source, row.model_name, row.model_version)
        kept = best.get(key)
        if kept is None or (
            row.revision < kept.revision if view == "first" else row.revision > kept.revision
        ):
            best[key] = row
    return sorted(best.values(), key=lambda r: (r.session_date, r.id))


def latest_per_horizon(
    db: Session,
    security_ids: list[int],
    horizons: list[int],
    *,
    since: date | None = None,
    until: date | None = None,
    written_by: datetime | None = None,
) -> dict[tuple[int, int, str], ScoreLedger]:
    """(security id, horizon, source) -> that source's newest row for that horizon: newest session, a scored row
    before a gap of the same session, then the newest revision. ONE statement however many stocks (#390 S4). Rows
    with no horizon are not returned and sources are never merged. `written_by`: as in `history`."""
    aware_cutoff(written_by)
    if not security_ids or not horizons:
        return {}
    query = select(ScoreLedger).where(
        ScoreLedger.security_id.in_(security_ids), ScoreLedger.horizon_days.in_(horizons)
    )
    if written_by is not None:
        query = query.where(ScoreLedger.scored_at <= written_by)
    if since is not None:
        query = query.where(ScoreLedger.session_date >= since)
    if until is not None:
        query = query.where(ScoreLedger.session_date <= until)
    query = query.distinct(ScoreLedger.security_id, ScoreLedger.horizon_days, ScoreLedger.source).order_by(
        ScoreLedger.security_id,
        ScoreLedger.horizon_days,
        ScoreLedger.source,
        ScoreLedger.session_date.desc(),
        (ScoreLedger.status == "scored").desc(),
        ScoreLedger.revision.desc(),
        ScoreLedger.id.desc(),
    )
    return {(r.security_id, r.horizon_days, r.source): r for r in db.scalars(query)}


def session_state(
    db: Session,
    security_ids: Iterable[int],
    session_date: date,
    *,
    horizon_days: int | None,
    source: str | None = None,
    model_name: str | None = None,
    written_by: datetime | None = None,
) -> dict[int, ScoreLedger | None]:
    """For each security, the newest revision recorded for one session, or None when nothing was recorded.

    A row with status `missing` or `stale` is an explicit gap (the stock was in the scan and no fresh score came
    out); None means the stock was not in any scan that session. Never read either as a score of 0.
    `written_by`: as in `history` (None then also means "not recorded by that time")."""
    aware_cutoff(written_by)
    ids = sorted(set(security_ids))
    query = select(ScoreLedger).where(
        ScoreLedger.security_id.in_(ids), ScoreLedger.session_date == session_date
    )
    if written_by is not None:
        query = query.where(ScoreLedger.scored_at <= written_by)
    # The horizon is required: one row per stock would let a 15-day score hide a 5-day gap. `None` asks for the rows
    # whose horizon is not known; pass a model name to tell two models of one horizon apart.
    query = query.where(
        ScoreLedger.horizon_days.is_(None)
        if horizon_days is None
        else ScoreLedger.horizon_days == horizon_days
    )
    if source is not None:
        query = query.where(ScoreLedger.source == source)
    if model_name is not None:
        query = query.where(ScoreLedger.model_name == model_name)
    best: dict[int, ScoreLedger] = {}
    for row in db.scalars(query.order_by(ScoreLedger.id)):
        kept = best.get(row.security_id)
        # a scored row outranks a gap row for the same stock and session; within a kind, the newest revision wins
        rank = (row.status == LEDGER_SCORED, row.revision, row.id)
        if kept is None or rank > (kept.status == LEDGER_SCORED, kept.revision, kept.id):
            best[row.security_id] = row
    return {i: best.get(i) for i in ids}


def session_rows(db: Session, session_date: date, *, source: str) -> list[ScoreLedger]:
    """Every row (every revision, gaps included) one source recorded for one session, ordered by stock then
    revision. Read-only; used by the scan evidence view (V2-M01-T03 S1), which picks the first and latest itself."""
    return list(
        db.scalars(
            select(ScoreLedger)
            .where(ScoreLedger.session_date == session_date, ScoreLedger.source == source)
            .order_by(ScoreLedger.security_id, ScoreLedger.revision, ScoreLedger.id)
        )
    )


def gap_counts(db: Session, session_date: date, *, source: str) -> dict[str, int]:
    """Status -> number of gap rows (`missing` / `stale`, every revision) one source recorded for one session.
    Read-only; a count of 0 is not proof that nothing is missing (the scan does not write a row for every
    unscored stock). Used by the scoring-coverage evidence (#259)."""
    rows = db.execute(
        select(ScoreLedger.status, func.count())
        .where(
            ScoreLedger.session_date == session_date,
            ScoreLedger.source == source,
            ScoreLedger.status.in_(("missing", "stale")),
        )
        .group_by(ScoreLedger.status)
    ).all()
    return {status: int(n) for status, n in rows}


def append_from_brain_run(db: Session, run_id: str) -> int:
    """Record one finished brain run's decisions in the ledger (source `brain`), with the run id as provenance.

    `model_name`/`model_version` stay empty (null, never guessed); the horizon is the decision's own
    `prediction_horizon_days` (#697, new rows only) and the decision's `score_source` goes in the note. A decision with no confidence is a `missing` row.
    A re-run of the same run is a no-op. On-demand `why` runs are not scans and are skipped. Returns rows written."""
    from swing_trade_ml.core.market_session import IST
    from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
    from swing_trade_ml.db.models.market import Instrument
    from swing_trade_ml.services.identity import writer

    run = db.get(BrainRun, run_id)
    if run is None or run.kind == "why":
        return 0
    session_date = run.as_of.astimezone(IST).date()
    # Stamp only a run that has just happened: the recipe is read from today's code, and a late import of an
    # old run would be a guess. Such rows stay "recipe not recorded" (D6).
    started = run.started_at if run.started_at.tzinfo else run.started_at.replace(tzinfo=UTC)
    from swing_trade_ml.brain.score_evidence import run_model_identity

    # Only what the run recorded in its own manifest (run_model_identity could also read reason text and
    # look a model up by name; that is evidence for a different question, so it is not used to stamp).
    manifest_model = ((run.context or {}).get("data_manifest") or {}).get("score_model")
    identity = run_model_identity(db, run, decisions=()) if isinstance(manifest_model, dict) else None
    recipe = path_c_recipe(identity) if datetime.now(UTC) - started <= _BRAIN_STAMP_MAX_AGE else None
    written = 0
    for decision in db.scalars(select(BrainDecision).where(BrainDecision.run_id == run_id)):
        instrument = db.scalar(
            select(Instrument).where(
                Instrument.exchange == "NSE", Instrument.tradingsymbol == decision.symbol
            )
        )
        if instrument is None:
            continue
        try:
            with db.begin_nested():
                security_id = writer.ensure_for_instrument(db, instrument)
        except writer.IdentityConflictError:
            continue
        if decision.prediction_horizon_days is not None and db.scalar(
            select(ScoreLedger.id)
            .where(
                ScoreLedger.source == "brain",
                ScoreLedger.run_ref == run_id,
                ScoreLedger.security_id == security_id,
                ScoreLedger.horizon_days.is_(None),
            )
            .limit(1)
        ):
            continue  # written before #697 with an empty horizon: new rows only, never a second copy
        note = f"brain {decision.kind}; score_source={decision.score_source or 'unknown'}"
        common = {
            "security_id": security_id,
            "session_date": session_date,
            "source": "brain",
            # The SCORE's own horizon (brain_decisions.prediction_horizon_days, e.g. 5 for a 5-session model), never
            # decision.horizon_days: that is the plan's horizon, a frozen 15 (#385). None when the decision does not
            # record one (unknown is never guessed). Rows written before #697 keep their empty horizon.
            "horizon_days": decision.prediction_horizon_days,
            "scan_key": f"brain:{run.kind}:{session_date.isoformat()}:{run.book}",
            "run_ref": run_id,
        }
        if decision.confidence is None:
            result = append_score(
                db, score=None, status=LEDGER_MISSING, note="brain gave no score; " + note, **common
            )
        else:
            result = append_score(db, score=decision.confidence, note=note, recipe=recipe, **common)
        written += 1 if result.created else 0
    return written


def backfill_from_stock_scores(db: Session, *, since: date | None = None) -> dict[str, int]:
    """Copy the old one-row-a-day `stock_score_history` into the ledger as source `backfill` (#389 S5).

    The old table is never changed. Model name and version are copied exactly as stored (empty when the old row
    had none: never guessed); the horizon is unknown (None). Idempotent.

    Returns counts: written (new ledger rows) and skipped (old score rows whose instrument could not be placed
    because its symbol belongs to another company: left alone, never guessed, and counted so none vanish quietly).
    """
    from swing_trade_ml.db.models.market import Instrument
    from swing_trade_ml.db.models.trading import StockScore
    from swing_trade_ml.services.identity import writer

    query = select(StockScore, Instrument).join(Instrument, Instrument.id == StockScore.instrument_id)
    if since is not None:
        query = query.where(StockScore.as_of >= since)
    written = 0
    skipped = 0
    for score_row, instrument in db.execute(query.order_by(StockScore.as_of, StockScore.id)):
        try:
            with db.begin_nested():
                security_id = writer.ensure_for_instrument(db, instrument)
        except writer.IdentityConflictError:
            skipped += 1
            continue
        stored = score_row.model_version or ""
        result = append_score(
            db,
            security_id=security_id,
            session_date=score_row.as_of,
            source="backfill",
            score=score_row.score,
            model_name=score_row.model_name or "",
            model_version=stored.split(":", 1)[1][:64] if ":" in stored else "",
            note="backfilled from stock_score_history",
        )
        written += 1 if result.created else 0
    return {"written": written, "skipped": skipped}
