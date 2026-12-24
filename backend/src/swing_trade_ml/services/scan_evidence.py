# ruff: noqa: E501 (long plain-English text)
"""Read-only evidence view of one day's 15:45 scan (V2-M01-T03 slice S1).

Shows what is STORED about a past scan, piece by piece, and says "Not recorded" for what is not. It never
re-scores anything and never presents a rebuilt value as if it had been stored. The one rebuilt piece, the price
bars as the system held them at 15:45 (`services/candle_asof.py`), is labelled "rebuilt".

Reads only: SELECT statements on `score_ledger` (source `v1_scan`), `signals`, `predictions`,
`prediction_revisions`, `scan_attempts`, the symbol history, the bar history and the latest scan file. It writes nothing and calls
no scorer. Owner only (see `api/v1/endpoints/ops.py`). No migration, no frozen file.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from swing_trade_ml.core.market_session import is_trading_day
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.ml import MLModel, Prediction, PredictionRevision
from swing_trade_ml.db.models.trading import Signal, Strategy
from swing_trade_ml.services import candle_asof, scan_attempts, scan_readiness, scan_summary
from swing_trade_ml.services.identity import consumers, ledger

IST = ZoneInfo("Asia/Kolkata")
SCAN_TIME = time(15, 45)  # the scan's own time; the inputs are rebuilt as known at this moment
MAX_SCORE_ROWS = 500
MAX_DECISION_ROWS = 300
MAX_INPUT_ROWS = 100
MAX_ATTEMPT_ROWS = 200
TEXT_CAP = 200

NOT_RECORDED_PREFIX = "Not recorded"
STOCK_LIST_GAP = "The stock list the scan used (no scan attempt record holds it for this session)"
SETTINGS_GAP = "The strategy settings in force (thresholds, filters)"
ATTEMPTS_GAP = "The outcome of each scan attempt (waiting, gave up, cut off, retried)"
VERSION_GAP = "Which application version ran"
NOT_RECORDED_LIST = [
    "The feature values the model saw for each stock",
    STOCK_LIST_GAP,
    SETTINGS_GAP,
    ATTEMPTS_GAP,
    "Which bar was scored and whether it was final (for scores stored before the recipe held it)",
    VERSION_GAP,
    "Trade signals stored before session keys existed (they cannot be matched to a session)",
]


def _missing(what: str, why: str) -> dict[str, Any]:
    return {"recorded": False, "message": f"{NOT_RECORDED_PREFIX}: {what} {why}".strip()}


def _cap(text: str | None) -> str | None:
    if text is None:
        return None
    return text if len(text) <= TEXT_CAP else text[: TEXT_CAP - 1] + "…"


def _iso(dt: datetime | None) -> str | None:
    return dt.astimezone(IST).isoformat() if dt is not None else None


def _latest_revisions(rows: list[Any]) -> list[tuple[Any, Any]]:
    """(latest revision, first revision) per security, horizon, model name and version."""
    first: dict[tuple, Any] = {}
    last: dict[tuple, Any] = {}
    for r in rows:  # ordered by revision
        key = (r.security_id, r.horizon_days, r.model_name, r.model_version)
        first.setdefault(key, r)
        last[key] = r
    return [(last[k], first[k]) for k in last]


def _scores_and_recipes(
    db: Session, day: date
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], list[tuple[int, str | None]]]:
    rows = ledger.session_rows(db, day, source="v1_scan")
    if not rows:
        none = _missing("no score of the 15:45 scan is stored for this session", "")
        return none, _missing("the recipes", "of scores that are not stored"), {}, []
    pairs = _latest_revisions(rows)
    names = consumers.symbols_on(db, {r.security_id for r, _ in pairs}, day)
    counts = Counter(r.status for r, _ in pairs)
    out_rows = []
    for last, first in sorted(
        pairs, key=lambda p: (names.get(p[0].security_id) or "~", p[0].horizon_days or 0)
    ):
        out_rows.append(
            {
                "symbol": names.get(last.security_id),
                "security_id": last.security_id,
                "score": last.score,
                "status": last.status,
                "note": _cap(last.note),
                "model": f"{last.model_name}:{last.model_version}",
                "horizon_days": last.horizon_days,
                "revision": last.revision,
                "first_score": first.score if last.revision > 1 else None,
                "recipe_id": last.recipe_id,
                "scored_at": _iso(last.scored_at),
            }
        )
    scores = {
        "recorded": True,
        "total": len(out_rows),
        "truncated": len(out_rows) > MAX_SCORE_ROWS,
        "counts": dict(counts),
        "rows": out_rows[:MAX_SCORE_ROWS],
        "message": "Stored in the score ledger (append-only). A changed score is a new revision; the first is shown.",
    }
    seen: dict[str, dict[str, Any]] = {}
    without = 0
    for last, _ in pairs:
        if last.status != "scored":
            continue
        if not last.recipe or not last.recipe_id:
            without += 1
            continue
        model = last.recipe.get("model") or {}
        seen.setdefault(
            last.recipe_id,
            {
                "recipe_id": last.recipe_id,
                "model": f"{model.get('name')}:{model.get('version')}",
                "horizon_days": model.get("horizon_days"),
                "artifact_sha16": model.get("artifact_sha16"),
                "feature_code_sha": last.recipe.get("feature_code_sha"),
            },
        )
    recipes = {
        "recorded": bool(seen),
        "items": list(seen.values()),
        "rows_without_recipe": without,
        "message": (
            "Model file and feature code that made the scores."
            if not without
            else f"{NOT_RECORDED_PREFIX}: {without} scored row(s) carry no recipe."
        )
        if seen
        else f"{NOT_RECORDED_PREFIX}: no recipe is stored with these scores.",
    }
    scored_ids = [
        (last.security_id, names.get(last.security_id)) for last, _ in pairs if last.status == "scored"
    ]
    return scores, recipes, {}, scored_ids


def _decisions(db: Session, day: date) -> dict[str, Any]:
    total = db.scalar(
        select(func.count()).select_from(Signal).where(Signal.signal_key.like(f"%:{day.isoformat()}"))
    )
    if not total:
        return _missing("no trade signal is stored for this session", "")
    counts = dict(
        db.execute(
            select(Signal.signal_type, func.count())
            .where(Signal.signal_key.like(f"%:{day.isoformat()}"))
            .group_by(Signal.signal_type)
        ).all()
    )
    rows = db.execute(
        select(Signal, Instrument.tradingsymbol, Strategy.name, Strategy.strategy_type)
        .join(Instrument, Instrument.id == Signal.instrument_id)
        .join(Strategy, Strategy.id == Signal.strategy_id)
        .where(Signal.signal_key.like(f"%:{day.isoformat()}"))
        .order_by(Instrument.tradingsymbol, Signal.signal_type)
        .limit(MAX_DECISION_ROWS)
    ).all()
    return {
        "recorded": True,
        "total": int(total),
        "truncated": int(total) > MAX_DECISION_ROWS,
        "counts": {str(getattr(k, "value", k)): int(v) for k, v in counts.items()},
        "rows": [
            {
                "symbol": sym,
                "strategy": name,
                "strategy_type": stype,
                "signal": str(getattr(s.signal_type, "value", s.signal_type)),
                "price": s.price,
                "confidence": s.confidence,
                "stop_loss": s.stop_loss,
                "take_profit": s.take_profit,
                "horizon_days": s.horizon_days,
                "reason": _cap(s.reason),
                "was_executed_now": s.was_executed,
                "rejection_reason_now": _cap(s.rejection_reason),
                "model": (s.features or {}).get("model"),
                "generated_at": _iso(s.generated_at),
            }
            for s, sym, name, stype in rows
        ],
        "message": "Stored trade signals (the first decision of each kind per stock and strategy that session). Fields ending in _now show the current state of the row, which later processing changes; they are not part of the scan record. Older signals stored without a session key are not matched.",
    }


def _predictions(db: Session, day: date) -> dict[str, Any]:
    ts = candle_asof.daily_bar_ts(day)
    count = db.scalar(select(func.count()).select_from(Prediction).where(Prediction.ts == ts))
    revisions = db.scalar(
        select(func.count()).select_from(PredictionRevision).where(PredictionRevision.ts == ts)
    )
    if not count and not revisions:
        return _missing("no watchlist prediction is stored for this session's bar", "")
    models = db.execute(
        select(MLModel.name, MLModel.version, func.count())
        .join(Prediction, Prediction.model_id == MLModel.id)
        .where(Prediction.ts == ts)
        .group_by(MLModel.name, MLModel.version)
    ).all()
    return {
        "recorded": True,
        "count": int(count or 0),
        "revisions": int(revisions or 0),
        "models": [{"model": f"{n}:{v}", "predictions": int(c)} for n, v, c in models],
        "message": "Stored 15:42 watchlist predictions; every different score of the same bar is a revision.",
    }


def _scan_record(day: date, now: datetime) -> dict[str, Any]:
    from swing_trade_ml.workers import heartbeat

    built = scan_summary.build(
        heartbeat.read_last_scan(), {}, False, now, scan_readiness.target_session(now).isoformat()
    )
    if built.get("available") and built.get("target_session") == day.isoformat():
        keys = (
            "status", "produced_by", "attempts", "last_run_at", "prices_ready", "waiting_reason",
            "instruments_evaluated", "skipped_stale_count", "skipped_stale", "errors", "signals_generated",
        )  # fmt: skip
        return {
            "recorded": True,
            **{k: built.get(k) for k in keys},
            "message": "From the latest scan file. The next session replaces it, so older days have no scan record.",
        }
    return _missing(
        "the scan's own record (status, tries, counts) for this session",
        "(it is one file that each session replaces).",
    )


def _attempts(db: Session, day: date) -> tuple[dict[str, Any], set[str]]:
    """The permanent scan-attempt rows, and which "not recorded" lines they answer for this session."""
    rows = scan_attempts.session_rows(db, day)
    if not rows:
        return _missing(
            "no scan attempt is stored for this session",
            "(attempts are recorded from the day this record started; earlier days are not filled in).",
        ), set()
    answered = {ATTEMPTS_GAP}
    # Only a copy taken for a run that reached the strategies says what that run used.
    if any(r.state in ("running", "partial", "complete") and r.strategies is not None for r in rows):
        answered |= {STOCK_LIST_GAP, SETTINGS_GAP}
    if any(r.app_commit for r in rows):
        answered.add(VERSION_GAP)
    keys = (
        "state", "triggered_by", "attempt_no", "prices_ready", "waiting_reason", "error_kind",
        "strategies_run", "instruments_evaluated", "signals_generated", "buys", "exits", "executed",
        "error_count", "skipped", "universe_count", "settings_hash", "app_commit", "strategies",
    )  # fmt: skip
    return {
        "recorded": True,
        "total": len(rows),
        "truncated": len(rows) > MAX_ATTEMPT_ROWS,
        "rows": [
            {
                **{k: getattr(r, k) for k in keys},
                "started_at": _iso(r.started_at),
                "recorded_at": _iso(r.recorded_at),
            }
            for r in rows[-MAX_ATTEMPT_ROWS:]
        ],
        "message": (
            "Permanent record of each scan attempt (add-only). A 'running' row with no later row is an "
            "attempt that recorded no end. 'waiting', 'gave_up' and 'interrupted' rows carry the settings as "
            "they were when the row was written."
        ),
    }, answered


def _inputs_rebuilt(db: Session, day: date, scored: list[tuple[int, str | None]]) -> dict[str, Any]:
    if not scored:
        return _missing("there are no stored scores to rebuild inputs for", "")
    ids = {sid for sid, _ in scored}
    ts = candle_asof.daily_bar_ts(day)
    # security -> instrument through the identity read API: the instruments that have this session's bar, each
    # resolved to its security (a fixed number of statements), kept only when it is one of the scored stocks.
    with_bar = [
        i
        for (i,) in db.execute(select(Candle.instrument_id).where(Candle.interval == "day", Candle.ts == ts))
    ]
    resolved = consumers.security_for_instruments(db, with_bar)
    instruments = {sid: iid for iid, sid in resolved.items() if sid in ids}
    ts = candle_asof.daily_bar_ts(day)
    at = datetime.combine(day, SCAN_TIME, tzinfo=IST)
    rows: list[dict[str, Any]] = []
    for sid, symbol in scored[:MAX_INPUT_ROWS]:
        iid = instruments.get(sid)
        if iid is None:
            rows.append({"symbol": symbol, "state": "price_history_not_found", "close_as_known": None, "close_now": None,
                         "changed_since": None})  # fmt: skip
            continue
        known = candle_asof.bar_as_known(db, iid, "day", ts, at)
        stored = db.get(Candle, (iid, "day", ts))
        now_close = stored.close if stored is not None else None
        as_known = known.values.close if known.values is not None else None
        rows.append(
            {
                "symbol": symbol,
                "state": known.state,
                "close_as_known": as_known,
                "close_now": now_close,
                "changed_since": None if as_known is None or now_close is None else as_known != now_close,
            }
        )
    return {
        "recorded": True,
        "total": len(scored),
        "truncated": len(scored) > MAX_INPUT_ROWS,
        "rows": rows,
        "message": (
            "The day's price bar as the system held it at 15:45, rebuilt from the price history (arrival times "
            "and corrections). It was not stored with the scan, and it is not a re-score."
        ),
    }


def build(db: Session, day: date, now: datetime) -> dict[str, Any]:
    """Everything stored about the 15:45 scan of session `day`, with "Not recorded" for the rest."""
    scores, recipes, _, scored = _scores_and_recipes(db, day)
    attempts, answered = _attempts(db, day)
    return {
        "session": day.isoformat(),
        "is_trading_day": is_trading_day(day),
        "read_only": True,
        "generated_at": _iso(now),
        "scan_record": _scan_record(day, now),
        "attempts": attempts,
        "scores": scores,
        "recipes": recipes,
        "decisions": _decisions(db, day),
        "predictions": _predictions(db, day),
        "inputs_rebuilt": _inputs_rebuilt(db, day, scored),
        "not_recorded": [x for x in NOT_RECORDED_LIST if x not in answered],
    }
