# ruff: noqa: E501 (long explanatory lines)
"""#390 S4: ONE read contract for what the app knows about a stock, per horizon. Logical aggregation only.

Docs: docs/architecture/STOCK-INTELLIGENCE-READ.md (what is read from where, and what is NOT stored).

Two shapes: `detail` (one stock, a bounded history per horizon) and `collection` (many stocks, the latest answer per
horizon, a fixed number of SQL statements however many stocks). Both are pure reads: no write, no commit, no clock
(the caller passes `now`), no score, no ranking, no decision. Every item says which store it came from; the three
sources (horizon records, the score ledger, the Brain's per-horizon assessments) are never merged into one number, and
one horizon is never answered with another horizon's row.

Who sees what (`include_research`, true only for the owner): 10D and 15D, any `research_only` row, every Brain
assessment and every ledger score outside MEMBER_SCORE_SOURCES (Brain scores among them) are owner-only. Everything
whose model is not on the owner-approved validated list is labelled non-actionable, and a non-owner is not shown its
decision word at all. Past-test results on file (`evidence_status`) are information and decide nothing (V3-E-05).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.brain import score_evidence
from swing_trade_ml.core.market_session import (
    IST,
    last_closed_trading_day,
    previous_trading_day,
    trading_days_between,
)
from swing_trade_ml.db.models.market import Candle
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.services import horizon_records, research_lifecycle, score_contract
from swing_trade_ml.services.identity import intelligence_reads, ledger
from swing_trade_ml.services.past_test_label import past_test_label

HORIZONS = (5, 10, 15)
PRODUCT_HORIZONS = (5,)
MAX_HISTORY_SESSIONS = 120  # the widest history window, in market sessions
DEFAULT_HISTORY_SESSIONS = 30
# The score ledger sources anyone but the owner may read. An allow list: a source not named here is owner-only.
MEMBER_SCORE_SOURCES = frozenset({"v1_scan", "tracker", "catch_up", "backfill"})
# The ledger sources that hold a model's own score. An allow list: a Brain row may be a combined score, and a source
# not named here is not known to be the model's own.
MODEL_SCORE_SOURCES = MEMBER_SCORE_SOURCES | {"prediction"}
MAX_LIST_ITEMS = 120  # items per list in a detail answer (newest first; `truncated` says when more exist)
MAX_PAGE = 200  # stocks per page in a collection answer
RECENT_DAYS = 30  # a collection with no session asked for looks at records of this many calendar days
MAX_UNIVERSE = 2000  # stocks a collection will look at before it filters and pages

LIFECYCLE_STATES = research_lifecycle.STATES


class IntelligenceError(ValueError):
    """The caller asked for something the contract does not allow (a window too wide, a horizon it may not see)."""


class ResearchHiddenError(IntelligenceError):
    """The caller asked for a research-only horizon it may not see."""


def visible_horizons(include_research: bool) -> tuple[int, ...]:
    return HORIZONS if include_research else PRODUCT_HORIZONS


def _horizons(requested: list[int] | None, include_research: bool) -> list[int]:
    allowed = visible_horizons(include_research)
    if requested is None:
        return list(allowed)
    unknown = [h for h in requested if h not in HORIZONS]
    if unknown:
        raise IntelligenceError(f"unknown horizon {unknown[0]}: use 5, 10 or 15")
    hidden = [h for h in requested if h not in allowed]
    if hidden:
        raise ResearchHiddenError(
            f"the {hidden[0]}-day horizon is research only and is not shown to this account"
        )
    return sorted(set(requested))


HISTORICAL_EVIDENCE_STATUS = "not_as_of"
HISTORICAL_EVIDENCE_REASON = "The evidence status is computed from today's model registry and evidence file, so it is not shown for a past time."
HISTORICAL_NOTE = (
    "Shown as the system held it at the stated time. Anything computed from today's registry or files "
    "(the evidence status, the model role, the case-memory count) is current, not as of that time, and is left out or "
    "labelled. Daily bars and the outcomes derived from them are not stamped with a written-at time: they are bounded "
    "to the session closed by then, not to the moment they were stored."
)


def _model(row: Any) -> dict[str, Any]:
    return {"id": row.model_id, "name": row.model_name or None, "version": row.model_version or None}


def _past_test(evidence_status: str) -> dict[str, str]:
    """D2: "available" (here) and "match" (the Brain's own word, brain/score_evidence.py) both mean a past-test
    evidence file is quoted, so it carries the past-test label."""
    return past_test_label() if evidence_status in ("available", "match") else {}


def _label(research_only: bool, validated: bool) -> str:
    if research_only:
        return "Research only: not a recommendation."
    if not validated:
        return "Not validated: not advice."
    return "Validated model: on the owner-approved list."


class _Evidence:
    """Evidence status per (model, horizon): computed on read from the registered model and the evidence file (the
    same rule as brain/score_evidence.py). Models are read once, in one statement. Also answers whether a score is
    validated (services/score_contract.py), from the same registered models."""

    def __init__(self, db: Session, model_ids: set[int], *, historical: bool = False) -> None:
        # E2: today's registry and evidence file say nothing about a past time, so a historical view never reads them.
        self._historical = historical
        ids = sorted(m for m in model_ids if m is not None) if not historical else []
        self._models = (
            {m.id: m for m in db.scalars(select(MLModel).where(MLModel.id.in_(ids)))} if ids else {}
        )
        self._cache: dict[tuple[int | None, int], dict[str, Any]] = {}

    def role(self, model_id: int | None) -> str | None:
        """The registered model's role (final, prod, ...): which lane of the pipeline it belongs to."""
        model = self._models.get(model_id) if model_id is not None else None
        return None if model is None else model.model_role  # a historical view has no models loaded: None

    def validation(
        self, row: Any, *, score_source: str | None, plan: bool = True
    ) -> score_contract.Validation:
        """`plan` False: the row stores no plan (a ledger score), so its horizon's approved rule is used."""
        if self._historical:
            return score_contract.PAST_VIEW
        if row.score is None:
            return score_contract.MISSING_SCORE
        stored = {
            "model_name": row.model_name,
            "model_version": row.model_version,
            "horizon_days": row.horizon_days,
            "score_source": score_source,
        }
        model = self._models.get(row.model_id) if row.model_id is not None else None
        if not plan:
            return score_contract.validate_score_only(model, **stored)
        return score_contract.validate(
            model,
            **stored,
            policy_code=row.policy_code,
            target_pct=row.target_pct,
            stop_pct=row.stop_pct,
            half_out_pct=row.half_out_pct,
        )

    def of(self, model_id: int | None, horizon: int) -> dict[str, Any]:
        key = (model_id, horizon)
        if key not in self._cache and self._historical:
            self._cache[key] = {
                "status": HISTORICAL_EVIDENCE_STATUS,
                "reason": HISTORICAL_EVIDENCE_REASON,
                "trace": None,
            }
        if key not in self._cache:
            model = self._models.get(model_id) if model_id is not None else None
            if model is None:
                found = {
                    "status": "missing",
                    "reason": "No registered model is recorded for this observation."
                    if model_id is None
                    else "The model that scored this observation is not in the registry.",
                    "trace": None,
                }
            else:
                rec = score_evidence.horizon_evidence(horizon, score_evidence.model_identity(model))
                found = {"status": rec["status"], "reason": rec["reason"], "trace": rec["trace"]}
            self._cache[key] = found
        return self._cache[key]


def _age_sessions(row: Any, as_of: date) -> int:
    """Trading sessions between the record's session and the last closed session (0 for the newest session)."""
    return trading_days_between(row.session_date, as_of) if row.session_date < as_of else 0


def _facts(row: Any, source: str, as_of: date, validation: score_contract.Validation) -> dict[str, Any]:
    return score_contract.score_facts(
        model_id=row.model_id,
        horizon_days=row.horizon_days,
        score_date=row.session_date,
        source=source,
        as_of=as_of,
        validation=validation,
    )


def _record_item(row: Any, evidence: _Evidence, life: Any | None, owner: bool, as_of: date) -> dict[str, Any]:
    ev = evidence.of(row.model_id, row.horizon_days)
    age = _age_sessions(row, as_of)
    stale = age > row.horizon_days
    # V3-E-05: one proof rule. Only the validated list decides; `evidence_status` below is information.
    facts = _facts(row, "horizon_record", as_of, evidence.validation(row, score_source="model"))
    validated = facts["validation_status"] == score_contract.VALIDATED
    product = not row.research_only and row.horizon_days in PRODUCT_HORIZONS
    actionable = validated and product and not stale and row.decision == "TRADE"
    shown = owner or (validated and product)
    item: dict[str, Any] = {
        "source": "horizon_record",
        "provenance": {
            "table": "horizon_records",
            "id": row.id,
            "scored_at": row.scored_at,
            # #536: which exact research settings produced it (stored on the row). Owner only: a member's
            # response does not carry the research settings at all.
            **(
                {
                    "research_config": row.research_config_version,
                    "research_config_sha256": row.research_config_sha256,
                }
                if owner
                else {}
            ),
        },
        "session_date": row.session_date,
        # Age on read, never stored. STALE = more sessions have passed than the record's own horizon, i.e. its
        # window is over (a 15-day record is live for 15 sessions, a 5-day one for 5). A screen must not call a
        # stale record a recommendation.
        "age_sessions": age,
        "stale": stale,
        "horizon_days": row.horizon_days,
        "decision": row.decision if shown else None,
        "decision_hidden": not shown,
        "reason": row.reason if shown else None,
        "score": row.score,
        "input_close": row.input_close,
        "model": {**_model(row), "role": evidence.role(row.model_id)},
        "policy_code": row.policy_code,
        "plan": {"target_pct": row.target_pct, "stop_pct": row.stop_pct, "half_out_pct": row.half_out_pct}
        if shown
        else None,
        "revision": row.revision,
        "research_only": row.research_only,
        "scan_key": row.scan_key,
        "run_ref": row.run_ref,
        "input_cutoff": row.input_cutoff,
        "due_session": row.evaluation_due_session,
        "evidence_status": ev["status"],
        "evidence_reason": ev["reason"],
        **_past_test(ev["status"]),
        "actionable": actionable,
        "label": _label(not product, validated),
        "score_facts": facts,
    }
    if life is not None:
        item["lifecycle"] = _life(life)
    return item


def _life(life: Any) -> dict[str, Any]:
    d = asdict(life)
    for k in (
        "record_id",
        "security_id",
        "session_date",
        "horizon_days",
        "model_id",
        "model_version",
        "revision",
        "research_only",
    ):
        d.pop(k)
    d["outcome_source"] = "derived on read from candles (no outcome is stored for research records)"
    return d


def _visible_scores(rows: Iterable[Any], include_research: bool) -> list[Any]:
    """The one place that decides which ledger rows a reader gets, before any limit or count."""
    return [r for r in rows if include_research or r.source in MEMBER_SCORE_SOURCES]


def _ledger_item(row: Any, evidence: _Evidence, as_of: date) -> dict[str, Any]:
    origin = "model" if row.source in MODEL_SCORE_SOURCES else None
    return {
        "source": "score_ledger",
        "ledger_source": row.source,
        "provenance": {
            "table": "score_ledger",
            "id": row.id,
            "recipe_id": row.recipe_id,
            "run_ref": row.run_ref,  # #536: the run or scan that wrote it, and when
            "scored_at": row.scored_at,
        },
        "session_date": row.session_date,
        "horizon_days": row.horizon_days,
        "score": row.score,
        "status": row.status,
        "model": _model(row),
        "scan_key": row.scan_key,
        "revision": row.revision,
        "input_cutoff": row.input_cutoff,
        "note": row.note,
        "actionable": False,
        "label": "A recorded score: not advice.",
        "score_facts": _facts(
            row,
            f"score_ledger:{row.source}",
            as_of,
            evidence.validation(row, score_source=origin, plan=False),
        ),
    }


def _brain_item(a: intelligence_reads.BrainAssessment, evidence: _Evidence, as_of: date) -> dict[str, Any]:
    age = _age_sessions(a, as_of)
    return {
        "source": "brain_horizon_decision",
        "provenance": {
            "table": intelligence_reads.BRAIN_DECISION_TABLE,
            "id": a.decision_id,
            "run_id": a.run_id,
        },
        "session_date": a.session_date,
        "session_note": "derived from the run's time by the Brain's own entry rule",
        # Same age rule as a record: stale when more sessions than its own horizon have passed.
        "age_sessions": age,
        "stale": age > a.horizon_days,
        "horizon_days": a.horizon_days,
        "state": a.state,
        "word": a.word,
        "score": a.score,
        "score_source": a.score_source,
        "model": {"id": a.model_id, "name": a.model_name, "version": a.model_version},
        "policy_code": a.policy_code,
        "plan": {"target_pct": a.target_pct, "stop_pct": a.stop_pct},
        "evidence_status": a.evidence_status or "missing",
        **_past_test(a.evidence_status or "missing"),
        "outcome": a.outcome,
        "outcome_source": intelligence_reads.BRAIN_OUTCOME_TABLE if a.outcome else None,
        "actionable": False,
        "label": "The Brain's assessment for this horizon: owner view, not a recommendation.",
        "score_facts": _facts(
            a, "brain_horizon_decision", as_of, evidence.validation(a, score_source=a.score_source)
        ),
    }


def _freshness(
    db: Session, security_ids: list[int], as_of: date, *, bars_until: date | None = None
) -> dict[int, dict[str, Any]]:
    """Newest daily bar per stock (latest close and date) and whether it is behind the last closed session.
    No indicator is computed: this is the stored candle. Two or three statements for all stocks."""
    inst = intelligence_reads.instrument_ids_for(db, security_ids)
    wanted = sorted({i for ids in inst.values() for i in ids})
    newest: dict[int, tuple[date, float]] = {}
    # E2: a historical view never shows a bar of a session after the one closed by then (the newest bar is today's price)
    later = (
        []
        if bars_until is None
        else [Candle.ts < datetime.combine(bars_until + timedelta(days=1), time.min, tzinfo=IST)]
    )
    if wanted:
        rows = db.execute(
            select(Candle.instrument_id, Candle.ts, Candle.close)
            .where(Candle.instrument_id.in_(wanted), Candle.interval == "day", *later)
            .distinct(Candle.instrument_id)
            .order_by(Candle.instrument_id, Candle.ts.desc())
        ).all()
        newest = {iid: (ts.astimezone(IST).date(), float(close)) for iid, ts, close in rows}
    out: dict[int, dict[str, Any]] = {}
    for sid in security_ids:
        bars = [newest[i] for i in inst.get(sid, []) if i in newest]
        if not bars:
            out[sid] = {"state": "no_prices", "latest_bar_date": None, "latest_close": None}
            continue
        day, close = max(bars)
        out[sid] = {
            "state": "fresh" if day >= as_of else "stale",
            "latest_bar_date": day,
            "latest_close": close,
            "latest_closed_session": as_of,
            "source": "candles (daily)",
        }
    return out


def _identity(ref: Any, today_ref: Any | None = None) -> dict[str, Any]:
    """`symbol` is the stock's symbol as of the read's own date; `current_symbol` is the one valid today (IST), the
    one a link to the stock page must use (on the day of a rename the two differ)."""
    if ref is None:
        return {
            "security_id": None,
            "symbol": None,
            "current_symbol": None,
            "name": None,
            "status": "unknown",
        }
    return {
        "security_id": ref.id,
        "symbol": ref.symbol,
        "current_symbol": (today_ref.symbol if today_ref is not None and today_ref.symbol else None)
        or ref.symbol,
        "name": ref.name,
        "status": ref.status,
        "isin": ref.isin,
    }


LIMITATIONS = [
    "Validation status is computed on read from the owner-approved list of validated models; it is not stored. Past-test results on file never make a score validated.",
    "No outcome is stored for research records: a lifecycle result is derived on read from daily candles.",
    "The Brain's session date is derived from its run time by its own entry rule; a Brain assessment is read, never re-scored.",
    "Classic bot signals and strategies are not part of this read; each item names the store it came from.",
    "Score ledger rows with no horizon are left out: they belong to no horizon.",
]


def _window(now: datetime, since: date | None, until: date | None, days: int | None) -> tuple[date, date]:
    as_of = last_closed_trading_day(now)
    end = min(until, as_of) if until else as_of
    if since is not None:
        if since > end:
            raise IntelligenceError("since is after until")
        if trading_days_between(since, end) > MAX_HISTORY_SESSIONS:
            raise IntelligenceError(f"the history window is at most {MAX_HISTORY_SESSIONS} market sessions")
        return since, end
    n = DEFAULT_HISTORY_SESSIONS if days is None else days
    if not 1 <= n <= MAX_HISTORY_SESSIONS:
        raise IntelligenceError(f"days must be 1 to {MAX_HISTORY_SESSIONS}")
    start = end
    for _ in range(n - 1):
        start = previous_trading_day(start)
    return start, end


def _newest_first(items: list[dict[str, Any]], limit: int) -> tuple[list[dict[str, Any]], bool]:
    ordered = sorted(items, key=lambda i: (i["session_date"], i["provenance"]["id"]), reverse=True)
    return ordered[:limit], len(ordered) > limit


def profile_states(out: dict[str, Any]) -> dict[str, str]:
    """The profile's plain states, read ONLY from what the profile already holds (stored records and checks); nothing
    is computed or filled in. `resolved` is always true (an unknown stock is a 404, never a profile).
    coverage: "covered" | "not_covered" (the brain does not follow the stock) | "unknown" (no check was served).
    score: "available" (a stored 5-day score) | "unavailable". freshness: "fresh" | "stale" | "no_prices"."""
    eligibility = ((out.get("data_checks") or {}).get("eligibility")) or {}
    status = eligibility.get("status")
    coverage = (
        "unknown" if not status else "not_covered" if status in ("not_covered", "not_followed") else "covered"
    )
    five = (out.get("horizons") or {}).get("5") or {}
    latest = five.get("latest") or {}
    return {
        "resolved": "yes",
        "coverage": coverage,
        "score": "available" if latest.get("score") is not None else "unavailable",
        "freshness": (out.get("context") or {}).get("state") or "no_prices",
    }


def detail(
    db: Session,
    security_id: int,
    *,
    now: datetime,
    include_research: bool = False,
    include_data_checks: bool = False,
    horizons: list[int] | None = None,
    since: date | None = None,
    until: date | None = None,
    days: int | None = None,
    limit: int = 60,
    known_by: datetime | None = None,
    book: str | None = None,
    histories_only: bool = False,
) -> dict[str, Any] | None:
    """One stock, each horizon on its own line, a bounded history. None when the stock is not known.

    `histories_only` (PERF-05): return just `horizons`, exactly as below, without reading the profile's other blocks
    (market, corporate actions, flows, data checks, research context). For a caller that shows none of them.

    V2-M02-T02 E2: with `known_by` the caller also passes `now` = the same time, so the session, the window, the
    freshness and every block below are those of that time; `book` ("paper" | "live", the Brain book the caller may
    read, checked by the route) limits the Brain runs and the market-mode run. Without `known_by`, `book` is ignored.

    `known_by` (data-integrity fix, optional, None = today's behaviour): the written-at cutoff for a HISTORICAL view. Only
    records, ledger rows and Brain assessments written by then are read, so evidence written after a past `now` cannot
    leak into it. Must carry a time zone."""
    if not 1 <= limit <= MAX_LIST_ITEMS:
        raise IntelligenceError(f"limit must be 1 to {MAX_LIST_ITEMS}")
    hs = _horizons(horizons, include_research)
    start, end = _window(now, since, until, days)
    as_of = last_closed_trading_day(now)
    # The stock is NAMED as of the day the symbol was resolved (today, IST: the resolve route reads `now` the same
    # way), so a page opened by the new symbol on the day of a rename is headed with that symbol. A stock with no
    # symbol valid today (just delisted) keeps the name it had on the last closed session.
    refs = intelligence_reads.refs_for(db, [security_id], now.astimezone(IST).date())
    if security_id in refs and refs[security_id].symbol is None:
        refs = {**refs, **intelligence_reads.refs_for(db, [security_id], as_of)}
    if security_id not in refs:
        return None
    product_only = not include_research
    historical = known_by is not None
    book = book if historical else None

    newest = horizon_records.latest_per_horizon(
        db, [security_id], hs, until=as_of, product_only=product_only, written_by=known_by
    )
    window_rows = [
        r
        for r in horizon_records.records_for(
            db,
            security_id,
            view="latest",
            since=start,
            until=end,
            product_only=product_only,
            written_by=known_by,
        )
        if r.horizon_days in hs
    ]
    rows = {r.id: r for r in [*window_rows, *newest.values()]}.values()
    lives = research_lifecycle.lifecycles_for_rows(db, list(rows), as_of)
    brain = (
        intelligence_reads.brain_assessments(
            db, [security_id], hs, since=start, until=end, known_by=known_by, book=book
        )
        if include_research
        else []
    )
    brain_latest = (
        intelligence_reads.brain_assessments(
            db,
            [security_id],
            hs,
            since=as_of - timedelta(days=RECENT_DAYS),
            until=as_of,
            known_by=known_by,
            book=book,
        )
        if include_research
        else []
    )
    memory = (
        intelligence_reads.experience_counts(db, [security_id], hs, as_of=as_of)
        if include_research and not historical
        else {}
    )
    ledger_rows = {
        h: _visible_scores(
            ledger.history(
                db, security_id, view="latest", horizon_days=h, since=start, until=end, written_by=known_by
            ),
            include_research,
        )
        for h in hs
    }
    scored = [*rows, *brain, *brain_latest, *(r for found in ledger_rows.values() for r in found)]
    evidence = _Evidence(db, {r.model_id for r in scored if r.model_id is not None}, historical=historical)

    out_h: dict[str, Any] = {}
    for h in hs:
        latest_row = newest.get((security_id, h))
        history, more_scores = _newest_first(
            [
                _record_item(r, evidence, lives.get(r.id), include_research, as_of)
                for r in window_rows
                if r.horizon_days == h
            ],
            limit,
        )
        scores, more_ledger = _newest_first([_ledger_item(r, evidence, as_of) for r in ledger_rows[h]], limit)
        brain_items, more_brain = _newest_first(
            [_brain_item(a, evidence, as_of) for a in brain if a.horizon_days == h], limit
        )
        latest_brain = max(
            (a for a in brain_latest if a.horizon_days == h),
            key=lambda a: (a.session_date, a.decision_id),
            default=None,
        )
        done = [i for i in history if i.get("lifecycle", {}).get("state") == "completed"]
        block: dict[str, Any] = {
            "horizon_days": h,
            "research_only": h not in PRODUCT_HORIZONS,
            "status": "recorded" if latest_row is not None else "no_record",
            "latest": None
            if latest_row is None
            else _record_item(latest_row, evidence, lives.get(latest_row.id), include_research, as_of),
            "latest_is_latest_session": latest_row is not None and latest_row.session_date >= as_of,
            "record_history": history,
            "score_history": scores,
            "outcomes": {"research_records": done},
            "truncated": more_scores or more_ledger or more_brain,
        }
        if latest_row is None:
            block["note"] = (
                f"No {h}-day record exists for this stock. Another horizon's record is never used instead."
            )
        if include_research:
            block["brain_latest"] = (
                None if latest_brain is None else _brain_item(latest_brain, evidence, as_of)
            )
            block["brain_history"] = brain_items
            block["outcomes"]["brain"] = [i for i in brain_items if i["outcome"] is not None]
            block["case_memory"] = {
                "count": None if historical else memory.get((security_id, h), 0),
                "source": intelligence_reads.BRAIN_EXPERIENCE_TABLE,
                "note": "not as of that time: the count is not stamped with when each case was stored"
                if historical
                else "a count of graded past stock-days, not the cases",
            }
        out_h[str(h)] = block
    if histories_only:
        return {"horizons": out_h}
    out: dict[str, Any] = {
        "identity": _identity(refs[security_id], refs[security_id]),
        "context": _freshness(db, [security_id], as_of, bars_until=as_of if historical else None)[
            security_id
        ],
        "window": {
            "since": start,
            "until": end,
            "max_sessions": MAX_HISTORY_SESSIONS,
            "limit_per_list": limit,
        },
        "horizons": out_h,
        # A member never reads the Brain's internal notes (the owner's working notes stay owner-only).
        "limitations": LIMITATIONS if include_research else [x for x in LIMITATIONS if "Brain" not in x],
        "audience": "owner" if include_research else "member",
    }
    # Market mode and the stock's sector as of the latest brain run: the stored records, same for every screen.
    from swing_trade_ml.services import stock_profile_context, stock_profile_corp_actions, stock_profile_flows

    out.update(
        stock_profile_context.context_for(
            db, refs[security_id].symbol, now=now, owner=include_research, known_by=known_by, book=book
        )
    )
    out["corporate_actions"] = stock_profile_corp_actions.block_for(
        db, refs[security_id].symbol, now=now, as_of=as_of
    )
    out["flows"] = stock_profile_flows.block_for(db, refs[security_id].symbol, now=now, as_of=as_of)
    if include_research or include_data_checks:
        # Display only (item 7): price-data quality by part and the brain's eligibility result, both as of the
        # same session as this profile. The symbol is the one the stock had on that session. The owner gets all of
        # it; anyone else with the flag (D16) gets the member version, which is 5D-only by the horizons above.
        from swing_trade_ml.services import identity
        from swing_trade_ml.services.stock_data_checks import checks_for, member_view, split_note_from_block

        ref = identity.get_ref(db, security_id, on_date=as_of)
        checks = checks_for(db, ref.symbol if ref is not None else None, as_of)
        # One fact, one source: the split note is the corporate-actions block above, not a second read of the detector.
        checks["split_note"] = split_note_from_block(out["corporate_actions"])
        if include_research:  # owner only (D1, 21 Dec 2026): the member version's field list is unchanged
            from swing_trade_ml.services.stock_data_checks import corrections_for, score_gap_for

            checks["corrections"] = corrections_for(db, ref.symbol if ref is not None else None, as_of, now)
            horizon5 = (out.get("horizons") or {}).get("5")
            five = (horizon5 or {}).get("latest") or {}
            # Only when the 5-day line was asked for and has no score (a horizons=[10] request says nothing about it).
            if horizon5 is not None and five.get("score") is None:
                checks["score_gap"] = score_gap_for(db, ref.symbol if ref is not None else None, as_of)
        out["data_checks"] = checks if include_research else member_view(checks)
    # V2-M01-T06: the research context, composed from the reads above and the existing read paths (identity,
    # known-at bars, coverage, the run's manifest). Everyone gets identity and provenance; history and quality follow
    # the data-checks rule; the watchlist and the run's universe are the owner's. Never raises.
    from swing_trade_ml.services import identity as _identity_api
    from swing_trade_ml.services import stock_profile_provenance

    ref_asof = _identity_api.get_ref(db, security_id, on_date=as_of)
    out["research_context"] = stock_profile_provenance.block_for(
        db,
        security_id,
        now=now,
        as_of=as_of,
        symbol_asof=ref_asof.symbol if ref_asof is not None else None,
        symbol_now=refs[security_id].symbol,
        status=refs[security_id].status,
        owner=include_research,
        detailed=include_research or include_data_checks,
        market_run_id=(out.get("market_context") or {}).get("run_id"),
        checks=out.get("data_checks"),
    )
    out["states"] = profile_states(out)
    if historical:
        out["as_known_at"] = {
            "known_at": known_by.astimezone(IST).isoformat(),
            "book": book,
            "not_as_of": [
                "evidence_status",
                "model.role",
                "case_memory.count",
                "score_facts.validation_status",
            ],
            "note": HISTORICAL_NOTE,
        }
    return out


def collection(
    db: Session,
    *,
    now: datetime,
    include_research: bool = False,
    horizons: list[int] | None = None,
    session: date | None = None,
    state: str | None = None,
    limit: int = 50,
    offset: int = 0,
    symbols: list[str] | None = None,
    security_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Many stocks, the LATEST answer per horizon only, filterable and paged. The number of SQL statements does not
    depend on the number of stocks (tests/test_s4_stock_intelligence.py counts them)."""
    if not 1 <= limit <= MAX_PAGE:
        raise IntelligenceError(f"limit must be 1 to {MAX_PAGE}")
    if offset < 0:
        raise IntelligenceError("offset must not be negative")
    if state is not None and state not in LIFECYCLE_STATES:
        raise IntelligenceError(f"unknown state {state!r}")
    hs = _horizons(horizons, include_research)
    as_of = last_closed_trading_day(now)
    if session is not None and session > as_of:
        raise IntelligenceError("session is after the last closed session")
    since = session if session is not None else as_of - timedelta(days=RECENT_DAYS)
    until = session if session is not None else as_of
    product_only = not include_research

    unresolved: list[str] = []
    unknown_ids: list[int] = []
    if symbols is not None or security_ids is not None:
        # #390 S6: a screen asks for exactly its own stocks (held, tracked, listed): one statement, no paging guess.
        # #INT-02: a screen that already knows a stock's permanent id asks by id, so a renamed stock never depends
        # on which symbol it carried on which day. Symbols and ids may be given together (their union).
        if len(symbols or []) > MAX_PAGE or len(security_ids or []) > MAX_PAGE:
            raise IntelligenceError(f"at most {MAX_PAGE} symbols or security ids")
        wanted: set[int] = set()
        if symbols is not None:
            found, unresolved = intelligence_reads.ids_for_symbols(db, symbols, as_of)
            wanted |= set(found.values())
        if security_ids is not None:
            known = intelligence_reads.refs_for(db, security_ids, as_of)
            wanted |= set(known)
            unknown_ids = sorted(set(security_ids) - set(known))
        ids = sorted(wanted)
        capped = False
    else:
        ids = horizon_records.securities_with_records(
            db, hs, since=since, until=until, product_only=product_only, cap=MAX_UNIVERSE
        )
        capped = len(ids) >= MAX_UNIVERSE
    # One look-back rule with the detail: a screen that asks for its own stocks (symbols or ids) is shown each stock's
    # NEWEST record of any age, exactly as the stock page does. An old record is shown with its own session_date;
    # there is no stale flag yet (a follow-up adds one before any model is validated). (A listing with no named
    # stocks only lists stocks that have a record in the window, so its newest record is the same one.) One
    # statement: DISTINCT ON (security, horizon), never a scan of every record.
    named = symbols is not None or security_ids is not None
    newest = horizon_records.latest_per_horizon(
        db,
        ids,
        hs,
        since=None if named and session is None else since,
        until=until,
        product_only=product_only,
    )
    lives = research_lifecycle.lifecycles_for_rows(db, list(newest.values()), as_of)
    if state is not None:
        ids = [s for s in ids if any(lives[newest[(s, h)].id].state == state for h in hs if (s, h) in newest)]
    total = len(ids)
    page = ids[offset : offset + limit]

    refs = intelligence_reads.refs_for(db, page, as_of)
    today_refs = intelligence_reads.refs_for(db, page, now.astimezone(IST).date())
    fresh = _freshness(db, page, as_of)
    # The stored M11 sector ranking of every stock on the page, from ONE read of the latest run (additive: Discover
    # reads its sector and strength rank here instead of a separate sector map). Same for owner and member.
    from swing_trade_ml.services import stock_profile_context

    sectors = stock_profile_context.sectors_for(
        db,
        [refs[s].symbol if refs.get(s) is not None else None for s in page],
        now=now,
        owner=include_research,
    )
    newest_scores = ledger.latest_per_horizon(db, page, hs, since=since, until=until)
    scores = _visible_scores(newest_scores.values(), include_research)
    scores.sort(key=lambda r: (r.security_id, r.horizon_days, r.source))
    brain = (
        intelligence_reads.brain_assessments(
            db, page, hs, since=as_of - timedelta(days=RECENT_DAYS), until=until
        )
        if include_research and page
        else []
    )
    shown = [newest[(s, h)] for s in page for h in hs if (s, h) in newest]
    evidence = _Evidence(db, {r.model_id for r in [*shown, *scores, *brain]})
    stocks = []
    for sid in page:
        per_h: dict[str, Any] = {}
        for h in hs:
            row = newest.get((sid, h))
            entry: dict[str, Any] = {
                "horizon_days": h,
                "research_only": h not in PRODUCT_HORIZONS,
                "status": "recorded" if row is not None else "no_record",
                "latest": None
                if row is None
                else _record_item(row, evidence, lives.get(row.id), include_research, as_of),
                "scores": [
                    _ledger_item(r, evidence, as_of)
                    for r in scores
                    if r.security_id == sid and r.horizon_days == h
                ],
            }
            if include_research:
                mine = [a for a in brain if a.security_id == sid and a.horizon_days == h]
                last = max(mine, key=lambda a: (a.session_date, a.decision_id), default=None)
                entry["brain_latest"] = None if last is None else _brain_item(last, evidence, as_of)
            per_h[str(h)] = entry
        stocks.append(
            {
                "identity": _identity(refs.get(sid), today_refs.get(sid)),
                "context": fresh[sid],
                "sector": sectors.get(refs[sid].symbol) if refs.get(sid) is not None else None,
                "horizons": per_h,
            }
        )
    return {
        "as_of": as_of,
        "filters": {"horizons": hs, "session": session, "state": state},
        "total": total,
        "limit": limit,
        "offset": offset,
        "next_offset": offset + limit if offset + limit < total else None,
        "universe_capped": capped,
        "unresolved_symbols": unresolved,
        "unresolved_security_ids": unknown_ids,
        "stocks": stocks,
        "limitations": LIMITATIONS,
        "audience": "owner" if include_research else "member",
    }
