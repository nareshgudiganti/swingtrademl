# ruff: noqa: E501 (long plain-English text)
"""Read-only evidence view of the saved inputs behind one brain decision (V2-M01-T04 slice R0).

For one run and one stock it says what is STORED about the model inputs the run saved (`feature_snapshots`), and says
"Not recorded" for what is not. It never runs the brain, never recomputes a feature and never presents a newer row as
if it were the run's own. The five states (audit section 3):

- stored: this run's saved row exists; its hash and the run's finish time are shown.
- superseded_kept: a price correction removed this run's row and a copy of it was kept (`feature_snapshot_history`).
  The copy, its content hash and when and why it was removed are shown. Only a copy of this run's own row counts.
- not_kept: the row was replaced (a later run of the same day, or an old replay) or removed (a price correction) and no
  copy exists. The reason is given in plain English. The newer row's values are never shown as this run's.
- rebuilt: the day's price bar as the system held it at the run's own time, from `candle_arrivals` and
  `candle_corrections`. Always labelled "rebuilt now, not what the run saw"; never mixed into `stored`.
- not_observed: the run did not save inputs for this stock (an intraday or "why" run, the price-only fallback, or a
  stock outside the run's list), or the reason cannot be told.

Known-at rule: the bound is the run's own finish time (a live run) or the end of its own IST day (a replay). A bar,
arrival or correction first known after the bound stays hidden from the rebuilt block.

Reads only: SELECT statements. No frozen file. Owner only (`api/v1/endpoints/ops.py`).
"""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.core.market_session import last_closed_trading_day
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun, FeatureSnapshot
from swing_trade_ml.db.models.feature_snapshot_history import FeatureSnapshotHistory
from swing_trade_ml.db.models.market import Candle, CandleCorrection, Instrument
from swing_trade_ml.services import candle_asof
from swing_trade_ml.services.feature_snapshots import content_hash

IST = ZoneInfo("Asia/Kolkata")
NOT_RECORDED = "Not recorded"
STATES = ["stored", "superseded_kept", "not_kept", "rebuilt", "not_observed"]
STATE_LABELS = {
    "stored": "Saved and unchanged",
    "superseded_kept": "Replaced, but a copy was kept",
    "not_kept": "Not kept (replaced or removed)",
    "rebuilt": "Rebuilt now, not what the run saw",
    "not_observed": "This run did not save it",
}
# The run kind that saves inputs. Only a LIVE run of this kind writes them (brain/service.py); a replay has
# written none since that rule was added, though an older replay may have.
SNAPSHOT_KINDS = {"nightly"}
MANIFEST_CAP_CHARS = 20_000
TEXT_CAP = 400
NOT_RECORDED_LIST = [
    "The exact inputs of a run whose saved row was replaced by a rerun or an old replay (no copy is made), or removed by a price correction before copies were kept",
    "When a saved row was last written (the table keeps only the first write time; a re-saved row keeps it)",
    "The index, sector, volatility and breadth values of that day (they have no change log, so they cannot be rebuilt)",
    "The model inputs (features) as the run saw them, unless the saved row is still there",
    "The inputs of a catch-up run made later on the same day for a missed night: it is stored as a replay, and a replay saves no inputs",
]


def _missing(what: str, why: str = "") -> dict[str, Any]:
    return {"recorded": False, "message": f"{NOT_RECORDED}: {what} {why}".strip()}


def _iso(dt: datetime | None) -> str | None:
    return dt.astimezone(IST).isoformat() if dt is not None else None


def _cap(text: str | None) -> str | None:
    if text is None:
        return None
    return text if len(text) <= TEXT_CAP else text[: TEXT_CAP - 1] + "…"


def _bound(run: BrainRun) -> tuple[datetime, str]:
    """The known-at bound for the run, and the rule in words."""
    day = run.as_of.astimezone(IST).date()
    if run.live:
        at = run.finished_at or run.started_at
        return at, "A live run is judged at the time it finished: nothing first known after that is shown."
    end_of_day = datetime.combine(day + timedelta(days=1), time(0, 0), tzinfo=IST) - timedelta(microseconds=1)
    return (
        end_of_day,
        "A replay is judged at the end of its own day, not at the time it was run: nothing first known after that day is shown.",
    )


def _run_block(run: BrainRun, bound: datetime, rule: str) -> dict[str, Any]:
    context = run.context or {}
    manifest = context.get("data_manifest")
    if not manifest:
        manifest_block: dict[str, Any] = _missing("this run stored no data manifest")
    elif len(json.dumps(manifest, default=str)) > MANIFEST_CAP_CHARS:
        manifest_block = {
            "recorded": True,
            "truncated": True,
            "keys": sorted(manifest),
            "message": "The manifest is large; only its section names are listed.",
        }
    else:
        manifest_block = {"recorded": True, "data": manifest}
    return {
        "id": run.id,
        "kind": run.kind,
        "live": bool(run.live),
        "status": run.status,
        "as_of_day": run.as_of.astimezone(IST).date().isoformat(),
        "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at),
        "bound_at": _iso(bound),
        "bound_rule": rule,
        "manifest": manifest_block,
    }


def _decision_block(db: Session, run_id: str, symbol: str) -> dict[str, Any]:
    row = db.execute(
        select(BrainDecision)
        .where(BrainDecision.run_id == run_id, BrainDecision.symbol == symbol)
        .order_by(BrainDecision.id)
        .limit(1)
    ).scalar_one_or_none()
    if row is None:
        return _missing("this run stored no decision for this stock")
    return {
        "recorded": True,
        "word": row.word,
        "kind": row.kind,
        "confidence": row.confidence,
        "entry_low": row.entry_low,
        "entry_high": row.entry_high,
        "target": row.target,
        "stop": row.stop,
        "horizon_days": row.horizon_days,
        "evidence_text": _cap(row.evidence_text),
        "overruled_word": row.overruled_word,
        "outcome": row.outcome,
        "message": "The decision as stored by the run. It is not affected by what happened to the saved inputs.",
    }


def _snapshot(state: str, **rest: Any) -> dict[str, Any]:
    return {"state": state, "state_label": STATE_LABELS[state], **rest}


def _covered_day(run: BrainRun) -> date:
    """The day of the newest daily bar the run had: the one its manifest recorded. A run that recorded none falls back
    to the bar it should have had at its `as_of` (the rule of its own data check, `m01_quality.expected_bar_day`:
    before 15:40 IST that is the previous trading day)."""
    recorded = ((run.context or {}).get("data_manifest") or {}).get("latest_bar_date")
    try:
        return date.fromisoformat(recorded)
    except (TypeError, ValueError):
        return last_closed_trading_day(run.as_of)


def _run_feature_set_version(run: BrainRun) -> str | None:
    """The feature-set version the run recorded in its manifest; None when it recorded none."""
    return ((run.context or {}).get("data_manifest") or {}).get("feature_set_version")


def _instrument_ids(db: Session, symbol: str) -> list[int]:
    return list(
        db.execute(
            select(Instrument.id).where(Instrument.tradingsymbol == symbol).order_by(Instrument.id)
        ).scalars()
    )


def _removed_by_correction(
    db: Session, symbol: str, covered: date, bound: datetime
) -> CandleCorrection | None:
    """A logged bar correction, made after the run's bound, on a bar at or before the run's day: the code removes
    the saved rows from the corrected day onward (`services/feature_snapshots.py`)."""
    ids = _instrument_ids(db, symbol)
    if not ids:
        return None
    return db.execute(
        select(CandleCorrection)
        .where(
            CandleCorrection.instrument_id.in_(ids),
            CandleCorrection.interval == "day",
            CandleCorrection.ts <= candle_asof.daily_bar_ts(covered),
            CandleCorrection.corrected_at > bound,
        )
        .order_by(CandleCorrection.corrected_at, CandleCorrection.id)
        .limit(1)
    ).scalar_one_or_none()


def _kept_copy(db: Session, run_id: str, symbol: str) -> FeatureSnapshotHistory | None:
    """The copy of this run's own saved row. Another run's copy is never used."""
    return db.execute(
        select(FeatureSnapshotHistory)
        .where(FeatureSnapshotHistory.run_id == run_id, FeatureSnapshotHistory.symbol == symbol)
        .order_by(FeatureSnapshotHistory.bar_date.desc(), FeatureSnapshotHistory.id)
        .limit(1)
    ).scalar_one_or_none()


def _snapshot_state(db: Session, run: BrainRun, symbol: str, bound: datetime) -> dict[str, Any]:
    if run.kind not in SNAPSHOT_KINDS:
        return _snapshot(
            "not_observed",
            reason=f"A {run.kind} run does not save model inputs, so there is nothing to show for this stock.",
        )
    mine = db.execute(
        select(FeatureSnapshot)
        .where(FeatureSnapshot.symbol == symbol, FeatureSnapshot.run_id == run.id)
        .order_by(FeatureSnapshot.bar_date.desc(), FeatureSnapshot.id)
        .limit(1)
    ).scalar_one_or_none()
    if mine is not None:
        return _snapshot(
            "stored",
            reason="This run's saved row is still there.",
            bar_date=mine.bar_date.isoformat(),
            feature_set_version=mine.feature_set_version,
            held_by_run_id=mine.run_id,
            close=mine.close,
            atr_14=mine.atr_14,
            adv_inr_20=mine.adv_inr_20,
            features=mine.features,
            content_hash=content_hash(mine),
            written_by_run_finished_at=_iso(run.finished_at),
            first_created_at=_iso(mine.created_at),
            written_note="Saved by this run, no later than its finish time. The row's own time is the first write only.",
        )
    kept = _kept_copy(db, run.id, symbol)
    if kept is not None:
        return _snapshot(
            "superseded_kept",
            reason_code="removed_by_correction",
            reason=(
                f"A price correction from {kept.corrected_from.isoformat()} removed this run's saved row "
                f"(removed {_iso(kept.removed_at)}). A copy was kept first; it is what this run saved."
            ),
            bar_date=kept.bar_date.isoformat(),
            feature_set_version=kept.feature_set_version,
            close=kept.close,
            atr_14=kept.atr_14,
            adv_inr_20=kept.adv_inr_20,
            features=kept.features,
            content_hash=kept.content_hash,
            removed_at=_iso(kept.removed_at),
            corrected_from=kept.corrected_from.isoformat(),
            written_by_run_finished_at=_iso(run.finished_at),
            first_created_at=_iso(kept.original_created_at),
        )
    covered = _covered_day(run)
    if not run.live:
        return _snapshot(
            "not_observed",
            reason="A replay does not save model inputs, so there is nothing to show for this stock. (Some old replays did; if this was one, its row is gone and no copy was kept.)",
            bar_date=covered.isoformat(),
        )
    # A row of another feature-set version is a different row: it never replaced this run's. A run that
    # recorded no version cannot say whether a row is its own kind, so no other row is blamed.
    stmt = select(FeatureSnapshot).where(
        FeatureSnapshot.symbol == symbol, FeatureSnapshot.bar_date == covered
    )
    version = _run_feature_set_version(run)
    if version is not None:
        stmt = stmt.where(FeatureSnapshot.feature_set_version == version)
    other = db.execute(stmt.order_by(FeatureSnapshot.id).limit(1)).scalar_one_or_none()
    if other is not None and version is None:
        return _snapshot(
            "not_observed",
            reason_code="cause_unknown",
            reason="No saved inputs of this run exist for this stock. The run did not record which version of the inputs it used, so the cause cannot be told.",
            bar_date=covered.isoformat(),
        )
    if other is not None:
        if other.run_id is None:
            return _snapshot(
                "not_kept",
                reason_code="replaced_by_unknown_run",
                reason="A saved row for this day exists, but it belongs to a run that no longer exists, so it cannot be this run's. This run's own inputs were not kept.",
                bar_date=covered.isoformat(),
            )
        later = db.get(BrainRun, other.run_id)
        if later is not None and later.started_at > run.started_at:
            if later.live:
                code = "replaced_by_rerun"
                why = f"A later run of the same day (run {later.id}) saved its own inputs over this run's. The earlier inputs were not kept."
            else:
                code = "replaced_by_replay"
                why = f"A replay of this day (run {later.id}, run later with data rebuilt then) saved its inputs over this run's. Replays no longer save inputs, so this happened before that rule. The earlier inputs were not kept."
            return _snapshot(
                "not_kept",
                reason_code=code,
                reason=why,
                bar_date=covered.isoformat(),
                held_by_run_id=later.id,
                replaced_by_live=bool(later.live),
                replaced_by_started_at=_iso(later.started_at),
            )
        return _snapshot(
            "not_observed",
            reason="This run saved no inputs for this stock on its day (the price-only fallback, or the stock was not in the run's list).",
            bar_date=covered.isoformat(),
        )
    correction = _removed_by_correction(db, symbol, covered, bound)
    if correction is not None:
        corrected_day = correction.ts.astimezone(IST).date().isoformat()
        return _snapshot(
            "not_kept",
            reason_code="removed_by_correction",
            reason=(
                f"A price correction on {corrected_day} (logged {_iso(correction.corrected_at)}), made after this run, removes saved inputs "
                "from that day onward, and the next night does not rebuild earlier days. No saved row or copy of this run's inputs exists."
            ),
            bar_date=covered.isoformat(),
        )
    return _snapshot(
        "not_observed",
        reason="No saved inputs exist for this stock on this run's day, and no later price correction explains it (the price-only fallback, or the stock was not in the run's list).",
        bar_date=covered.isoformat(),
    )


def _rebuilt(db: Session, run: BrainRun, symbol: str, bound: datetime) -> dict[str, Any]:
    if run.kind not in SNAPSHOT_KINDS:
        return _missing(
            "a rebuilt bar", f"({run.kind} runs do not save inputs, so there is no bar day to rebuild)"
        )
    ids = _instrument_ids(db, symbol)
    if len(ids) > 1:
        nse = [i for i in ids if db.scalar(select(Instrument.exchange).where(Instrument.id == i)) == "NSE"]
        ids = nse
    if not ids:
        return _missing("a rebuilt bar", "(no price history was found for this symbol)")
    if len(ids) > 1:
        return _missing("a rebuilt bar", "(more than one price history matches this symbol)")
    covered = _covered_day(run)
    ts = candle_asof.daily_bar_ts(covered)
    known = candle_asof.bar_as_known(db, ids[0], "day", ts, bound)
    stored = db.get(Candle, (ids[0], "day", ts))
    now_close = stored.close if stored is not None else None
    as_known = known.values.close if known.values is not None else None
    return {
        "recorded": True,
        "state": "rebuilt",
        "state_label": STATE_LABELS["rebuilt"],
        "bar_date": covered.isoformat(),
        "bar_state": known.state,
        "known_at": _iso(bound),
        "close_as_known": as_known,
        "close_now": now_close,
        "changed_since": None if as_known is None or now_close is None else as_known != now_close,
        "message": (
            "Rebuilt now from the price history (arrival times and corrections) as known at the time shown, "
            "not what the run saw. Only the day's closing price is rebuilt; the model inputs are not."
        ),
    }


def build(db: Session, run_id: str, symbol: str) -> dict[str, Any] | None:
    """What is stored about the saved inputs of `symbol` behind run `run_id`; None when the run does not exist."""
    run = db.get(BrainRun, run_id)
    if run is None:
        return None
    bound, rule = _bound(run)
    snapshot = _snapshot_state(db, run, symbol, bound)
    if snapshot["state"] == "superseded_kept":
        archive: dict[str, Any] = {
            "recorded": True,
            "message": "A copy of this run's saved inputs was kept before a price correction removed them.",
        }
    else:
        archive = _missing(
            "an archived copy of this run's saved inputs",
            "(a copy is kept only when a price correction removes a saved row; a row replaced by a rerun is not copied).",
        )
    return {
        "read_only": True,
        "symbol": symbol,
        "states": STATES,
        "state_labels": STATE_LABELS,
        "run": _run_block(run, bound, rule),
        "decision": _decision_block(db, run.id, symbol),
        "snapshot": snapshot,
        "rebuilt": _rebuilt(db, run, symbol, bound),
        "archive": archive,
        "not_recorded": NOT_RECORDED_LIST,
    }
