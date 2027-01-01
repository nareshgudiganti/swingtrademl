"""Brain Observatory, Phase 1A (spec docs/superpowers/specs/2026-10-15-brain-observatory-design.md).

Owner only, GET only. Every request reads through its own READ ONLY, time-limited transaction
(services/brain_observatory/db.py) and every response passes through the free-text redaction. The
monthly evidence pack (evidence plan A5, services/brain_observatory/pack.py) is served here too.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from swing_trade_ml.api.deps import Principal, get_principal, require_owner
from swing_trade_ml.api.v1.endpoints.brain import require_book_access
from swing_trade_ml.core.config import settings
from swing_trade_ml.services import (
    brain_rank,
    evidence_timeline,
    recommendation_status,
    research_journal,
    score_consistency,
    stock_intelligence,
    trial_seal,
)
from swing_trade_ml.services.brain_observatory import (
    counts,
    evidence_index,
    health,
    outcomes,
    pack,
    queries,
    schedule,
    score_bands,
    validation_runs,
    verdicts,
)
from swing_trade_ml.services.brain_observatory.db import get_readonly_db
from swing_trade_ml.services.brain_observatory.redact import redact_response

IST = schedule.IST
MAX_DAYS = 92
RECORDING_CARD = "Existing records only — partial visibility."
NOT_RECORDED_1A = "Not recorded in Phase 1A"
DEFERRED = "Not recorded — decision-path recording deferred during trial"
NOT_RECORDED_LIST = [
    "Each module's opinion on each stock, including shadow modules",
    "The risk verdict per stock",
    "The sector and rank used for each stock",
    "The decision path: which rule or module changed a decision (deferred during the trial)",
    "Code, model and settings versions of each run",
]


def _brain_on() -> None:
    if not settings.BRAIN_ENABLED:
        raise HTTPException(404, "Not Found")


def get_now() -> datetime:
    return datetime.now(IST)


ReadOnlyDb = Annotated[Session, Depends(get_readonly_db)]
Now = Annotated[datetime, Depends(get_now)]
router = APIRouter(
    prefix="/brain/observatory",
    tags=["brain-observatory"],
    dependencies=[Depends(_brain_on), Depends(require_owner)],
)


def _range(start: date, end: date) -> None:
    if end < start:
        raise HTTPException(422, "'to' must be on or after 'from'.")
    if (end - start).days + 1 > MAX_DAYS:
        raise HTTPException(422, f"Ask for at most {MAX_DAYS} days at a time.")


def _run_summary(r) -> dict:
    return {
        "id": r.id,
        "kind": r.kind,
        "live": r.live,
        "status": r.status,
        "book": r.book,
        "as_of": r.as_of.isoformat(),
        "day": schedule.run_day(r.as_of).isoformat(),
        "started_at": r.started_at.isoformat() if r.started_at else None,
        "finished_at": r.finished_at.isoformat() if r.finished_at else None,
        "ms": r.ms,
        "error": r.error,
    }


def _brief(r) -> dict:
    return {"id": r.id, "kind": r.kind, "live": r.live, "status": r.status}


@router.get("/days")
def days(
    db: ReadOnlyDb,
    now: Now,
    start: date = Query(..., alias="from"),
    end: date = Query(..., alias="to"),
) -> dict:
    _range(start, end)
    by_day: dict[date, list] = {}
    for r in queries.runs_between(db, start, end):
        by_day.setdefault(schedule.run_day(r.as_of), []).append(r)
    nightly = {d: schedule.nightly_state(d, now, [_brief(r) for r in rs]) for d, rs in by_day.items()}
    nightly_ids = {d: s["run_id"] for d, s in nightly.items() if s["state"] == "observed"}
    words: dict[str, list] = {}
    for run_id, kind, word, n in queries.word_rows(db, list(nightly_ids.values())):
        words.setdefault(run_id, []).append((kind, word, n))
    universe = queries.universe_by_run(db, list(nightly_ids.values()))
    tracked = queries.tracked_by_day(db, start, end)
    signals = queries.brain_signals_by_day(db, start, end)
    orders = queries.brain_orders_by_day(db, start, end)
    out = []
    d = start
    while d <= end:
        rs = by_day.get(d, [])
        state = nightly.get(d) or schedule.nightly_state(d, now, [])
        run_id = nightly_ids.get(d)
        out.append(
            {
                "day": d.isoformat(),
                "nightly": state,
                "counts": counts.word_counts(words.get(run_id, [])) if run_id else None,
                "universe": universe.get(run_id) if run_id else None,
                "intraday": {
                    **schedule.intraday_expectation(d, now),
                    "recorded": sum(1 for r in rs if r.kind == "intraday"),
                },
                "tracked": {"by_book": tracked.get(d, {}), "label": "day-level context, not linked to a run"},
                "signals": {"by_mode": signals.get(d, {}), "label": "not linked to a specific run"},
                "paper_orders": {"by_mode": orders.get(d, {}), "label": "not linked to a specific run"},
                "other_runs": [_brief(r) for r in rs if r.id != run_id],
            }
        )
        d += timedelta(days=1)
    return redact_response({"days": out})


@router.get("/runs")
def runs(
    db: ReadOnlyDb,
    now: Now,
    day: date = Query(..., alias="date"),
    after_started_at: datetime | None = None,
    after_id: str | None = None,
    limit: int = Query(200, ge=1, le=queries.PAGE_MAX),
) -> dict:
    if (after_started_at is None) != (after_id is None):
        raise HTTPException(422, "A runs cursor needs both after_started_at and after_id.")
    after = (after_started_at, after_id) if after_started_at and after_id else None
    rows = queries.runs_on(db, day, after, limit)
    page, more = rows[:limit], len(rows) > limit
    last = page[-1] if page else None
    return redact_response(
        {
            "date": day.isoformat(),
            "nightly": schedule.nightly_state(day, now, queries.nightly_runs_on(db, day)),
            "intraday": schedule.intraday_expectation(day, now),
            "items": [_run_summary(r) for r in page],
            "next_cursor": {"after_started_at": last.started_at.isoformat(), "after_id": last.id}
            if more and last
            else None,
        }
    )


@router.get("/runs/{run_id}")
def run_detail(run_id: str, db: ReadOnlyDb, principal: Annotated[Principal, Depends(get_principal)]) -> dict:
    r = queries.run(db, run_id)
    if r is None:
        raise HTTPException(404, "No such run.")
    require_book_access(principal, r.book)
    rows = health.module_rows(r.kind, r.modules, r.trace, health.current_step_map())
    fallbacks = health.step_fallbacks(r.trace)
    wc = counts.word_counts([(k, w, n) for _, k, w, n in queries.word_rows(db, [r.id])])
    ctx = r.context or {}
    manifest = ctx.get("data_manifest") or {}
    return redact_response(
        {
            "run": _run_summary(r),
            "headline": health.headline(r.status, rows, fallbacks),
            "banner": {"mode": r.banner_mode, "headline": r.banner_headline},
            "modules": rows,
            "counts": health.flag_counts(rows),
            "step_fallbacks": fallbacks,
            "outside_steps": health.outside_rows(
                r.kind, r.live, r.status, r.alerts_checked_at, queries.alerts_sent(db, r.id)
            ),
            "stage_that_day": {
                "stage": queries.stage_on(db, schedule.run_day(r.as_of)),
                "label": "day context, not part of this run",
            },
            "words": wc,
            "universe_relation": counts.idea_relation(
                manifest.get("universe_count"), wc["ideas_total"], wc["holdings_total"]
            ),
            "quality": r.quality or {"state": "not_observed"},
            # #261 S5: per check, how many stocks passed / were blocked / had no data. None = not recorded.
            "check_counts": ctx.get("check_counts"),
            "sectors": {"state": "observed", "items": ctx["sectors"]}
            if "sectors" in ctx
            else {"state": "not_observed"},
            "situations": ctx.get("situations", {"state": "not_observed"}),
            "data_manifest": manifest or {"state": "not_observed"},
            "recording": {
                "card": RECORDING_CARD,
                "phase": "1A",
                "not_recorded": NOT_RECORDED_LIST,
                "versions": NOT_RECORDED_1A,
            },
        }
    )


def _decision_brief(d, run=None, rank: brain_rank.Rank | None = None) -> dict:
    # #697: the score's horizon, the plan's horizon and the read-time recommendation status.
    status = recommendation_status.classify_in_run(d, run)
    return {
        "id": d.id,
        "symbol": d.symbol,
        "kind": d.kind,
        "word": d.word,
        "confidence": d.confidence,
        "score_source": d.score_source,
        "rank": rank.as_dict() if rank is not None else None,
        **recommendation_status.contract_fields(d, status),
    }


@router.get("/runs/{run_id}/stocks")
def stocks(
    run_id: str,
    db: ReadOnlyDb,
    principal: Annotated[Principal, Depends(get_principal)],
    after_id: int | None = None,
    limit: int = Query(200, ge=1, le=queries.PAGE_MAX),
    symbol: str | None = None,
) -> dict:
    run = queries.run(db, run_id)
    if run is None:
        raise HTTPException(404, "No such run.")
    require_book_access(principal, run.book)
    rows = queries.decisions(db, run_id, after_id, limit, symbol)
    page, more = rows[:limit], len(rows) > limit
    ranks = brain_rank.as_sent(run, queries.scored_ideas(db, run_id))  # the whole run, never only this page
    return redact_response(
        {
            "items": [_decision_brief(d, run, ranks.get(d.id)) for d in page],
            "next_cursor": {"after_id": page[-1].id} if more and page else None,
        }
    )


def _evidence(d) -> dict:
    """#261 S5: the checks stored with this decision (owner only). NULL checks = "not recorded"."""
    if d.checks is None:
        return {"state": "not_recorded"}
    return {
        "state": "recorded",
        "checks": d.checks,
        "primary_reason_code": d.primary_reason_code,
        "prediction_id": d.prediction_id,
        "model_id": d.model_id,
        "model_name": d.model_name,
        "model_version": d.model_version,
        "prediction_horizon_days": d.prediction_horizon_days,
        "input_cutoff": d.input_cutoff.isoformat() if d.input_cutoff else None,
        "evidence_version": d.evidence_version,
    }


@router.get("/runs/{run_id}/stocks/{decision_id}")
def stock_detail(
    run_id: str, decision_id: int, db: ReadOnlyDb, principal: Annotated[Principal, Depends(get_principal)]
) -> dict:
    d = queries.decision(db, decision_id)
    r = queries.run(db, run_id)
    if d is None or r is None or d.run_id != run_id:
        raise HTTPException(404, "No such decision in this run.")
    require_book_access(principal, r.book)
    snap = queries.snapshot_for_run(db, run_id, d.symbol)
    quality = r.quality or {}
    day = schedule.run_day(r.as_of)
    overrule = None
    if d.overruled_word is not None:
        overrule = {
            "word": d.overruled_word,
            "overrule_reason": d.overrule_reason,
            "at": d.overruled_at.isoformat() if d.overruled_at else None,
            "by": "owner",
        }
    outcome = None
    if d.outcome is not None and trial_seal.is_sealed_day(day):
        # The blind trial (services/trial_seal.py): that it finished is a count; how it did is sealed.
        outcome = {
            "outcome": None,
            "gross_return": None,
            "days": None,
            "max_up": None,
            "max_down": None,
            "resolved_on": None,
            "sealed": True,
            "source": trial_seal.SEALED_TEXT,
        }
    elif d.outcome is not None:
        outcome = {
            "outcome": d.outcome,
            "gross_return": d.outcome_return,
            "days": d.outcome_days,
            "max_up": d.max_up,
            "max_down": d.max_down,
            "resolved_on": d.resolved_on.isoformat() if d.resolved_on else None,
            "source": outcomes.SOURCES["stored_grade"],
        }
    features = (
        {
            "state": "observed",
            "bar_date": snap.bar_date.isoformat(),
            "close": snap.close,
            "atr_14": snap.atr_14,
            "adv_inr_20": snap.adv_inr_20,
            "features": snap.features,
        }
        if snap
        else {"state": "not_observed", "why": "No feature snapshot stored by this run for this stock."}
    )
    brief = _decision_brief(d, r, brain_rank.as_sent(r, queries.scored_ideas(db, run_id)).get(d.id))
    # #697: no quantity for an idea that is not actionable (the stored row is unchanged).
    no_qty = d.kind == "idea" and not brief["recommendation"]["actionable"]
    return redact_response(
        {
            "decision": {
                **brief,
                "entry_low": d.entry_low,
                "entry_high": d.entry_high,
                "target": d.target,
                "stop": d.stop,
                "qty": None if no_qty else d.qty,
                "horizon_days": d.horizon_days,
                "reasons": list(d.reasons or []),
                "evidence_text": d.evidence_text,
                "downgraded_from": d.downgraded_from,
                "downgrade_reason": d.downgrade_reason,
                "downgrade_label": "as stored: the word before any downgrade, and the last downgrade reason; "
                "not a path",
                "overrule": overrule,
                "outcome": outcome,
            },
            "features": features,
            "evidence": _evidence(d),
            "stale": {
                "listed_stale": d.symbol in quality.get("stale", []),
                "note": "Not listed means fresh or not assessed.",
            }
            if "stale" in quality
            else {"state": "not_observed"},
            "tracker": {
                "book": r.book,
                "label": "tracker records for this stock on this day: day-level context, "
                "not linked to this run",
                "rows": [
                    {
                        "day": t.day.isoformat(),
                        "day_n": t.day_n,
                        "ret": t.ret,
                        "status": t.status,
                        "reason": t.reason,
                    }
                    for t in queries.track_rows(db, d.symbol, day, r.book)
                ],
            },
            "instrument": {
                "label": "current instrument master, not recorded by the run",
                "current": [
                    {"exchange": i.exchange, "instrument_token": i.instrument_token}
                    for i in queries.instruments(db, d.symbol)
                ],
            },
            "influence": {
                "state": "not_recorded_1a",
                "text": "Influence on this stock: Not recorded in Phase 1A.",
            },
            "not_recorded": {
                "opinions": NOT_RECORDED_1A,
                "risk_verdict": NOT_RECORDED_1A,
                "stock_state": NOT_RECORDED_1A,
                "sector_used": NOT_RECORDED_1A,
                "decision_path": DEFERRED,
                "why_no_trade": DEFERRED,
            },
        }
    )


@router.get("/learning")
def learning(
    db: ReadOnlyDb,
    start: date = Query(..., alias="from"),
    end: date = Query(..., alias="to"),
) -> dict:
    _range(start, end)
    claims = {c["claim"]: c for c in verdicts.evaluate(verdicts.load_registry())}
    return redact_response(
        {
            **queries.learning_summary(db, start, end, settings.TRADING_MODE),
            "proven_improvement": claims["learning_changes"],
            "note": "Only M09 activity counts as learning: results collected, changes proposed, "
            "changes accepted.",
        }
    )


@router.get("/outcomes")
def outcomes_route(
    db: ReadOnlyDb,
    start: date = Query(..., alias="from"),
    end: date = Query(..., alias="to"),
    category: str = Query(..., pattern="^(practice|backtest|paper)$"),
) -> dict:
    _range(start, end)
    return redact_response(outcomes.build(db, start, end, category))


@router.get("/score-bands")
def score_bands_route(
    db: ReadOnlyDb,
    start: date = Query(..., alias="from"),
    end: date = Query(..., alias="to"),
) -> dict:
    """ps5: ideas grouped by model score vs how often +8% came first. The trial period is counts only."""
    _range(start, end)
    return redact_response(score_bands.build(db, start, end, settings.TRADING_MODE))


@router.get("/forward-gate")
def forward_gate(db: ReadOnlyDb, now: Now) -> dict:
    """The official forward gate over the established trial cohort; never depends on a page's date range."""
    return redact_response(outcomes.official_forward_gate(db, now.date()))


@router.get("/effectiveness")
def effectiveness() -> dict:
    registry = verdicts.load_registry()
    return redact_response(
        {"claims": verdicts.evaluate(registry), "rejected_entries": verdicts.rejected_entries(registry)}
    )


@router.get("/evidence-index")
def evidence_index_route() -> dict:
    """The stored research evidence in one list (V2-M05-T01 C1): verdicts, the exposure ledger and the tools'
    evidence index. Read only: two text files and the in-code registry; nothing is run, written or decided."""
    return redact_response(evidence_index.build_evidence_index())


@router.get("/research-journal")
def research_journal_route() -> dict:
    """Notes and data limitations from past research (V2-M05-T02), each with its sources. Read only: records
    kept in code, checked against their documents; nothing is run, written or decided."""
    return redact_response(research_journal.build_journal())


@router.get("/evidence-pack")
def evidence_pack(
    db: ReadOnlyDb,
    now: Now,
    month: str = Query(..., pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
) -> dict:
    """The monthly evidence pack (evidence plan A5): practice, paper and backtest, never added together."""
    today = now.date()
    if date.fromisoformat(f"{month}-01") > today:
        raise HTTPException(422, "That month has not started yet.")
    out = redact_response({"pack": pack.build_pack(db, month, today)})
    out["report"] = pack.plain_report(out["pack"])  # written from the redacted pack only
    return out


EVIDENCE_EARLIEST = date(2000, 1, 1)  # nothing is stored before this; far-off dates overflow date arithmetic


@router.get("/evidence-report")
def evidence_report_route(
    db: ReadOnlyDb,
    principal: Annotated[Principal, Depends(get_principal)],
    security_id: int = Query(..., ge=1, le=2**31 - 1),
    session: date = Query(...),
    horizon_days: int | None = Query(None, ge=1, le=60),
    as_known_at: datetime | None = Query(None),
    book: str = Query("paper", pattern=r"^[a-z_]{1,20}$"),
) -> dict:
    """V2-M02-T04 D2: the stored evidence for one stock and session, exactly as the service reports it.
    Read only and descriptive: which sources hold a row, where each came from and when, which stored records
    disagree and which comparisons were skipped. Nothing is filled in, decided or repaired. The brain decision
    source counts finished nightly runs of `book` (default paper); another book needs the same access every
    other Observatory read of that book needs."""
    require_book_access(principal, book)
    if horizon_days is not None and horizon_days not in score_consistency.EVIDENCE_HORIZONS:
        raise HTTPException(422, "'horizon_days' must be 5, 10 or 15.")
    if not EVIDENCE_EARLIEST <= session <= datetime.now(IST).date() + timedelta(days=1):
        raise HTTPException(422, "'session' must be between 2000-01-01 and tomorrow.")
    _check_cutoff(as_known_at, datetime.now(UTC))
    report = score_consistency.evidence_report(
        db, security_id, session, horizon_days, as_known_at=as_known_at, book=book
    )
    return redact_response(_json_ready(asdict(report)))


@router.get("/timeline")
def timeline_route(
    db: ReadOnlyDb,
    now: Now,
    principal: Annotated[Principal, Depends(get_principal)],
    security_id: int = Query(..., ge=1, le=2**31 - 1),
    as_known_at: datetime | None = Query(None),
    since: date | None = Query(None),
    until: date | None = Query(None),
    book: str = Query("paper", pattern=r"^[a-z_]{1,20}$"),
) -> dict:
    """V2-M02-T05 F1: one stock's stored research records, scores, Brain assessments and renames in time
    order, by what was known at `as_known_at` (default: now). Score corrections are listed only with a cutoff.
    Read only and descriptive; the Brain lines are the finished nightly runs of `book`, which needs the same
    access every other Observatory read of that book needs."""
    require_book_access(principal, book)
    latest = now.astimezone(IST).date() + timedelta(days=1)
    if any(d is not None and not EVIDENCE_EARLIEST <= d <= latest for d in (since, until)):
        raise HTTPException(422, "'since' and 'until' must be between 2000-01-01 and tomorrow.")
    _check_cutoff(as_known_at, now)
    try:
        found = evidence_timeline.timeline(
            db,
            security_id,
            now=now,
            owner=True,
            as_known_at=as_known_at,
            book=book,
            since=since,
            until=until,
        )
    except stock_intelligence.IntelligenceError as exc:  # an empty or too wide window
        raise HTTPException(422, str(exc)) from exc
    if found is None:
        raise HTTPException(404, "No such stock.")
    return redact_response(_json_ready(found))


def _check_cutoff(as_known_at: datetime | None, now: datetime) -> None:
    if as_known_at is None:
        return
    if as_known_at.tzinfo is None:
        raise HTTPException(422, "'as_known_at' must include a time zone.")
    if as_known_at < datetime.combine(EVIDENCE_EARLIEST, datetime.min.time(), tzinfo=IST):
        raise HTTPException(422, "'as_known_at' cannot be before 2000.")
    if as_known_at > now:
        raise HTTPException(422, "'as_known_at' cannot be in the future.")


def _json_ready(value):
    if isinstance(value, dict):
        return {k: _json_ready(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_ready(v) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


@router.get("/validation-runs")
def validation_runs_route() -> dict:
    """Past validation runs with their lineage, missing inputs, errors and limitations, each with its source.
    Read only: stored report files; nothing is run, written or decided."""
    return redact_response(validation_runs.build_runs())
