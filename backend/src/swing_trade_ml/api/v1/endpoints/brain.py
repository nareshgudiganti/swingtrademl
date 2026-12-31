"""The brain: module switches, runs and their decisions, and "why" for one stock.

Protected like /safety. The brain only ever records decisions here; nothing on
this router can place an order.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, date, datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from swing_trade_ml.api.deps import DbSession, Principal, actor_name, get_principal, require_owner
from swing_trade_ml.brain import score_evidence, service
from swing_trade_ml.brain.alerts import service as alerts
from swing_trade_ml.brain.module import Mode
from swing_trade_ml.core.config import settings
from swing_trade_ml.db.models.brain import BrainDecision, BrainProposal, BrainRun
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.services import (
    brain_rank,
    brain_score_privacy,
    holding_privacy,
    no_score_reason,
    public_verdict,
    recommendation_status,
    run_summary,
    why_not_trade,
)
from swing_trade_ml.services.score_change import buy_level_from_reasons, change_from_trail, trend_from_trail
from swing_trade_ml.services.what_would_change import ModelRank, model_ranks, what_would_change


def _brain_switched_on() -> None:
    """While the brain is off (BRAIN_ENABLED=false, the production default),
    its API does not exist — production looks exactly like it did before."""
    if not settings.BRAIN_ENABLED:
        raise HTTPException(404, "Not Found")


router = APIRouter(prefix="/brain", tags=["brain"], dependencies=[Depends(_brain_switched_on)])


class ModeUpdate(BaseModel):
    mode: Mode
    note: str | None = None
    by: str = "owner"  # ignored: "changed by" comes from the signed-in credential (#328)
    approval_id: int | None = None  # needed to switch M06 on (it serves a model; #328)


class RunCreate(BaseModel):
    kind: str = Field("nightly", pattern="^(nightly|intraday|why)$")
    symbols: list[str] | None = None
    as_of: datetime | None = None  # a past time makes it a replay
    book: str = Field("paper", pattern="^(paper|live)$")

    @field_validator("as_of")
    @classmethod
    def _india_time_by_default(cls, value: datetime | None) -> datetime | None:
        """A time without a timezone is the owner's clock (India), not the server's."""
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=ZoneInfo("Asia/Kolkata"))
        return value


class OverruleCreate(BaseModel):
    word: str
    reason: str
    by: str = "owner"

    @field_validator("reason")
    @classmethod
    def _reason_required(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Say why you are overruling the brain.")
        return value


class ProposalDecision(BaseModel):
    note: str = Field("", max_length=2000)
    by: str = "owner"


class BuyLevelRevert(BaseModel):
    by: str = "owner"


def _score_evidence(db, run: BrainRun | None, decisions=None) -> score_evidence.Choice:
    """The evidence for the model that PRODUCED this run's scores (issue #377), resolved from what the
    run stored, never from the model active now: activating another model leaves old cards unchanged.
    No evidence (not measured, or the model cannot be confirmed) shows no chance, only a ranking."""
    return score_evidence.evidence_for(score_evidence.run_model_identity(db, run, decisions))


def _honest_score(d: BrainDecision, evidence: score_evidence.Choice | None) -> dict | None:
    """Display-only: what the idea's score really meant on unseen days. The stored `confidence`
    is untouched, so decisions, the buy level and orders never read this."""
    if d.kind != "idea" or d.confidence is None:
        return None
    if d.score_source == "combined":  # M06 already passes its score through the honesty map
        return {"status": "calibrated", "honest_chance": d.confidence}
    if d.score_source == "model":
        if evidence is None:
            evidence = score_evidence.Choice(None, "unverified_model")
        return score_evidence.present(
            d.confidence, evidence.evidence, reason=evidence.status, scored_by=evidence.identity
        )
    return None


def _no_score_reasons(db, run: BrainRun | None, decisions) -> dict[str, dict]:
    """Display-only (#618): why each score-less idea/holding has no score, for one run, in one batch."""
    if run is None:
        return {}
    items = [(d.symbol, d.reasons) for d in decisions if _lacks_score(d)]
    return no_score_reason.for_decisions(db, items, run) if items else {}


def _lacks_score(d: BrainDecision) -> bool:
    return d.kind in ("idea", "holding") and d.confidence is None


def _no_score_for(d: BrainDecision, run: BrainRun | None, db, preset: dict | None) -> dict | None:
    if not _lacks_score(d):
        return None
    if preset is not None and d.symbol in preset:
        return preset[d.symbol]
    run = run or (db.get(BrainRun, d.run_id) if db is not None else None)
    if db is None or run is None:
        return no_score_reason.reason(no_score_reason.UNKNOWN)
    return no_score_reason.for_decision(db, d.symbol, d.reasons, run)


# The account safety check is about the owner's test portfolio, never shown to a customer.
# The model opinion check says which side of the buy level a stock's score is on (V3-E-06).
_OWNER_ONLY_CHECKS = brain_score_privacy.SCORE_CHECKS


def _checks_out(d: BrainDecision, owner: bool) -> list[dict] | None:
    """Display only (#386): each check this decision saved (#261), as name, state and whether it was required.
    Never the stored reason text or values: they can quote the account's money."""
    if not d.checks:
        return None
    return [
        {"check": c.get("check"), "state": c.get("state"), "required": bool(c.get("required"))}
        for c in d.checks
        if isinstance(c, dict) and (owner or c.get("check") not in _OWNER_ONLY_CHECKS)
    ]


def _places(db, run: BrainRun | None, decisions=None) -> dict[int, brain_rank.Rank]:
    """The rank of every idea of the run. A "why" run looks at one stock only, so it has none: that stock
    would always be number 1 of 1."""
    if run is None or run.kind == "why":
        return {}
    return brain_rank.ranks(service.decisions_for(db, run.id) if decisions is None else decisions)


def _decision_out(
    d: BrainDecision,
    evidence: score_evidence.Choice | None = None,
    *,
    run: BrainRun | None = None,
    rank: ModelRank | None = None,
    place: brain_rank.Rank | None = None,
    owner: bool = True,
    db=None,
    no_score: dict[str, dict] | None = None,
) -> dict:
    banner_mode = run.banner_mode if run is not None else None
    banner_headline = run.banner_headline if run is not None else None
    if run is None and db is not None:
        run = db.get(BrainRun, d.run_id)  # the classification needs the run's recorded model and policy
    status = recommendation_status.classify_in_run(d, run)
    out = {
        "id": d.id,
        "run_id": d.run_id,
        "overruled_word": d.overruled_word,
        "overrule_reason": d.overrule_reason,
        "overruled_by": d.overruled_by,
        "overruled_at": d.overruled_at,
        "symbol": d.symbol,
        "kind": d.kind,
        "word": d.word,
        "reasons": d.reasons,
        "entry_low": d.entry_low,
        "entry_high": d.entry_high,
        "target": d.target,
        "stop": d.stop,
        "qty": d.qty,
        "horizon_days": d.horizon_days,
        # #697: the score's horizon, the plan's horizon and the read-time recommendation status.
        **recommendation_status.contract_fields(d, status),
        "confidence": d.confidence,
        # Display only (#325 M3): what `confidence` is. "model"/"combined" = a model score; empty = another
        # opinion's conviction, which a screen must not show as a score. Stored, never derived.
        "score_source": d.score_source,
        # Display only (V3-D-03): the idea's place among the run's ideas with the same kind of score.
        "rank": place.as_dict() if place is not None else None,
        "honest_score": _honest_score(d, evidence),
        # Display only (#618): why there is no score (code + plain text); None when the idea has one.
        "no_score_reason": _no_score_for(d, run, db, no_score),
        "evidence_text": d.evidence_text,
        "checks": _checks_out(d, owner),
        "downgraded_from": d.downgraded_from,
        "downgrade_reason": d.downgrade_reason,
        # Display-only (bx10): what would have to change for a TRADE, read from the stored reasons.
        "what_would_change": what_would_change(
            d, rank=rank, banner_mode=banner_mode, banner_headline=banner_headline
        ),
    }
    fields = {
        "kind": d.kind,
        "word": d.word,
        "downgraded_from": d.downgraded_from,
        "downgrade_reason": d.downgrade_reason,
        "reasons": d.reasons or [],
        "overruled_word": d.overruled_word,
        "banner_mode": banner_mode,
        "trend": public_verdict.trend_lookup(db, run, d.symbol) if db is not None else None,
    }
    if owner:
        # Two answers kept apart: `word` is the test portfolio's decision (as stored), `stock_verdict` is the
        # stock-level one the public screens show.
        verdict = public_verdict.stock_verdict(**fields)
        out["stock_verdict"] = verdict.word
        recommendation_status.without_quantity_if_not_actionable(out, status)  # qty None, levels "plan"
        out["stock_verdict_restored"] = verdict.restored
        # "What would change it" never quotes the account's room or minimum position, for the owner too: it is
        # read from the scrubbed record (the stored decision and reasons are untouched).
        out["what_would_change"] = public_verdict.public_what_would_change(
            public_verdict.public_fields(**fields),
            kind=d.kind,
            banner_mode=banner_mode,
            banner_headline=banner_headline,
            rank=rank,
        )
        out["why_not"] = why_not_trade.why_not_trade(out)  # #242: from the fields shown, worked out once
        out["buy_level"] = buy_level_from_reasons(out.get("reasons"))  # the level the decision itself stored
        return out
    # A non-owner gets the stock's verdict and nothing of the account: no size, no room, no limit text, and no
    # holding they may not see (services/holding_privacy.py).
    public = public_verdict.public_fields(**fields, shared_holdings=holding_privacy.lazy(db, run))
    out.update(public)
    out["qty"] = 0
    recommendation_status.without_quantity_if_not_actionable(out, status)  # qty None, levels labelled "plan"
    out["overrule_reason"] = None
    out["overruled_by"] = None
    out["what_would_change"] = public_verdict.public_what_would_change(
        public, kind=d.kind, banner_mode=banner_mode, banner_headline=banner_headline
    )  # no rank: it comes from the score
    out["stock_verdict"] = public["word"]
    # #242: from the scrubbed fields shown, and never the owner's reason for an overrule.
    out["why_not"] = why_not_trade.why_not_trade(out, reason_private=True)
    out["buy_level"] = None
    return brain_score_privacy.public_decision(out)  # V3-E-06: the Brain's score is the owner's only


def can_read_book(principal: Principal, book: str | None) -> bool:
    """Any book but the brain's paper book is for a signed-in owner allowed to see the real account
    (can_see_real_account, as on every real-account route, #414): a run of the live book reads the owner's
    real Zerodha holdings. The shared API key is paper-only here. An unknown book is private."""
    return book == "paper" or (not principal.via_api_key and principal.can_see_real_account)


def require_book_access(principal: Principal, book: str | None) -> None:
    if not can_read_book(principal, book):
        raise HTTPException(403, "This is a private account. You don't have access.")


def readable_run(db, principal: Principal, run_id: str) -> BrainRun:
    """The run, for a reader allowed to see its book (404 when there is no such run, 403 when the book is
    not theirs). Every route that takes a run id reads its run through this."""
    run = db.get(BrainRun, run_id)
    if run is None:
        raise HTTPException(404, "No such run.")
    require_book_access(principal, run.book)
    return run


def _banner_out(run: BrainRun, owner: bool) -> dict:
    """The market banner as one viewer may read it. The stored run is untouched. While the owner's kill switch
    is on the headline carries the owner's own typed reason; only the owner sees that text, everyone else is
    told the plain fact (the same idea as `public_verdict`). Any other headline is returned as stored."""
    headline = run.banner_headline
    if not owner and public_verdict.is_owner_pause(headline):
        headline = public_verdict.PUBLIC_PAUSE_LINE
    return {"mode": run.banner_mode, "headline": headline}


def _run_summary(db, run: BrainRun, owner: bool = False) -> dict:
    decisions = service.decisions_for(db, run.id)
    return {
        "run_id": run.id,
        "kind": run.kind,
        "as_of": run.as_of,
        "live": run.live,
        "started_at": run.started_at,
        "ms": run.ms,
        "status": run.status,
        "error": run.error if owner else brain_score_privacy.public_error(run.error),
        "progress": run.progress,
        "banner": _banner_out(run, owner),
        "counts": dict(Counter(d.word for d in decisions)),
    }


def _run_out(db, run: BrainRun, owner: bool = True, now: datetime | None = None) -> dict:
    decisions = service.decisions_for(db, run.id)
    if not owner:
        # The bot's holdings are the test portfolio's: not part of the stock research a customer sees.
        decisions = [d for d in decisions if d.kind != "holding"]
    evidence = _score_evidence(db, run, decisions)
    ranks = model_ranks(decisions)
    places = _places(db, run, decisions)
    no_score = _no_score_reasons(db, run, decisions)
    # The permanent stock id of each decision's symbol on the run's own day (INT-02): one statement, additive.
    from swing_trade_ml.services.identity import intelligence_reads

    run_day = run.as_of.astimezone(ZoneInfo("Asia/Kolkata")).date()
    stock_ids, _ = intelligence_reads.ids_for_symbols(db, {d.symbol for d in decisions}, run_day)
    shared = run_summary.rank_fields(ranks)  # post-release contract item 1: served, not recomputed
    decisions_out = [
        {
            **_decision_out(
                d,
                evidence,
                run=run,
                rank=ranks.get(d.id),
                place=places.get(d.id),
                owner=owner,
                db=db,
                no_score=no_score,
            ),
            "security_id": stock_ids.get(d.symbol.upper()),
            **((shared.get(d.id) if owner else None) or {"model_rank": None, "rank_shared": None}),
        }
        for d in decisions
    ]
    return {
        "quality": run.quality,
        "sectors": (run.context or {}).get("sectors", []),
        "situations": (run.context or {}).get("situations", []),
        "portfolio": (run.context or {}).get("portfolio", {}) if owner else {},
        "error": run.error if owner else brain_score_privacy.public_error(run.error),
        "run_id": run.id,
        "kind": run.kind,
        "as_of": run.as_of,
        "book": run.book,
        "live": run.live,
        "started_at": run.started_at,
        "ms": run.ms,
        "status": run.status,
        "progress": run.progress,
        "requested_at": run.requested_at,
        "finished_at": run.finished_at,
        "banner": _banner_out(run, owner),
        "modules": run.modules,
        "counts": dict(Counter(d.word for d in decisions)),
        "idea_counts": run_summary.idea_counts(decisions_out),
        # "Held back by the safety limits" is about the owner's own test account, so a member gets null (unknown
        # to them), never a 0 that would claim nothing was held back.
        "held_back": run_summary.held_back(decisions_out) if owner else None,
        "run_age_sessions": run_summary.run_age_sessions(run.as_of, now),
        "decisions": decisions_out,
    }


@router.get("/modules")
def list_modules(db: DbSession) -> dict:
    return {"steps": service.step_overview(), "modules": service.module_overview(db)}


#: Modules whose "on" mode puts a saved model file into use: switching them on is a model promotion (#328).
MODEL_SERVING_MODULES = {"M06"}


def _approve_model_module_on(
    db: DbSession, module_id: str, payload: ModeUpdate, principal: Principal
) -> None:
    """M06 on = serving the newest saved combiner: the signed-in designated owner's recorded approval of
    that exact file is spent here and audited (brain/service.py is trial-frozen, so the gate lives here)."""
    from swing_trade_ml.core.release_switches import promotion_refusal
    from swing_trade_ml.ml import promotion

    if module_id.upper() not in MODEL_SERVING_MODULES or Mode(payload.mode) is not Mode.ON:
        return
    if refusal := promotion_refusal():
        raise HTTPException(403, refusal)
    try:
        promotion.signed_in_owner(principal)
    except promotion.PromotionError as exc:
        raise HTTPException(403, str(exc)) from exc
    try:
        promotion.approve_m06_on(db, payload.approval_id, invoked_by="api")
    except promotion.PromotionError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.put("/modules/{module_id}")
def switch_module(
    module_id: str,
    payload: ModeUpdate,
    db: DbSession,
    principal: Annotated[Principal, Depends(get_principal)],
) -> dict:
    _approve_model_module_on(db, module_id, payload, principal)
    try:
        # set_mode commits, so the approval's audit row (if any) is saved together with the switch.
        row = service.set_mode(db, module_id, payload.mode, by=actor_name(principal), note=payload.note)
    except service.UnknownModuleError as exc:
        raise HTTPException(404, str(exc)) from exc
    except service.ModeRefusedError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"module_id": row.module_id, "mode": row.mode}


@router.post("/runs", status_code=202)
def start_run(payload: RunCreate, db: DbSession) -> dict:
    """Queue a run and answer at once: a full run takes minutes, far longer
    than a web request may (the worker runs it; poll GET /runs/{run_id}).
    A run of the same kind already waiting or running is returned instead."""
    from swing_trade_ml.brain import asof_guard, queue

    try:
        asof_guard.check_past_as_of(payload.as_of)
    except asof_guard.IntradayPastAsOfError as exc:
        raise HTTPException(422, str(exc)) from exc
    run, already = queue.request_run(
        db, kind=payload.kind, book=payload.book, symbols=payload.symbols, as_of=payload.as_of
    )
    return {
        "run_id": run.id,
        "status": run.status,
        "kind": run.kind,
        "book": run.book,
        "requested_at": run.requested_at,
        "already_running": already,
    }


@router.get("/runs/latest")
def latest(
    db: DbSession,
    principal: Annotated[Principal, Depends(get_principal)],
    kind: str | None = Query(None),
    include_replays: bool = Query(False),
) -> dict:
    if kind == "nightly" and not include_replays:
        # The idea screens and Stock Detail's plain answers must show one stored decision: both read the
        # newest finished live nightly of the PAPER book (#238), whoever asks. A live-book run never wins.
        from swing_trade_ml.services.beginner_views import latest_nightly

        run = latest_nightly(db)
    else:
        run = service.latest_run(db, kind, include_replays)
    if run is None:
        raise HTTPException(404, "The brain has not run yet.")
    require_book_access(principal, run.book)
    return _run_out(db, run, owner=principal.is_owner)


@router.get("/runs")
def list_runs(
    db: DbSession,
    principal: Annotated[Principal, Depends(get_principal)],
    kind: str | None = Query(None),
    limit: int = Query(20, ge=1, le=100),
) -> list[dict]:
    # A run of a book the reader may not see is left out of the list.
    return [
        _run_summary(db, r, owner=principal.is_owner)
        for r in service.list_runs(db, kind, limit)
        if can_read_book(principal, r.book)
    ]


@router.get("/runs/{run_id}/market")
def get_run_market(
    run_id: str, db: DbSession, principal: Annotated[Principal, Depends(get_principal)]
) -> dict:
    """One market-context record for a run: its stored mode and reason, and the key inputs as read for that
    run (services/market_context.py). A non-owner reads the reason the way the run banner shows it."""
    from swing_trade_ml.services import market_context

    run = readable_run(db, principal, run_id)
    out = market_context.market_context(db, run)
    out["reason"] = _banner_out(run, principal.is_owner)["headline"]
    return out


@router.get("/runs/{run_id}")
def get_run(run_id: str, db: DbSession, principal: Annotated[Principal, Depends(get_principal)]) -> dict:
    run = readable_run(db, principal, run_id)
    return _run_out(db, run, owner=principal.is_owner)


@router.post("/decisions/{decision_id}/overrule")
def overrule(
    decision_id: int,
    payload: OverruleCreate,
    db: DbSession,
    principal: Annotated[Principal, Depends(get_principal)],
) -> dict:
    stored = db.get(BrainDecision, decision_id)
    if stored is not None:
        readable_run(db, principal, stored.run_id)  # a decision of a book the caller may not see: refused
    try:
        # Feature 4 X6: who overruled comes from the credential, never from the body.
        d = service.overrule(db, decision_id, payload.word, payload.reason, actor_name(principal))
    except service.UnknownDecisionError as exc:
        raise HTTPException(404, str(exc)) from exc
    except service.OverruleRefusedError as exc:
        raise HTTPException(409, str(exc)) from exc
    run = db.get(BrainRun, d.run_id)
    return _decision_out(
        d,
        _score_evidence(db, run),
        run=run,
        place=_places(db, run).get(d.id),
        db=db,
        no_score=_no_score_reasons(db, run, [d]),
    )


@router.get("/health")
def health(db: DbSession, principal: Annotated[Principal, Depends(get_principal)]) -> dict:
    out = service.health(db)
    if not principal.is_owner:
        out = brain_score_privacy.public_health(out)
    # Read only: whether the strongest-sector gate is on (0 = off). Added here, not in brain/service.py.
    top_n = int(settings.BRAIN_SECTOR_GATE_TOP_N)
    out["sector_gate"] = {"top_n": top_n, "on": top_n > 0}
    return out


@router.get("/weekly-health")
def weekly_health(db: DbSession, principal: Annotated[Principal, Depends(get_principal)]) -> dict:
    """The last Saturday health check, as stored by the weekly job."""
    from swing_trade_ml.services import brain_weekly_health

    out = brain_weekly_health.latest_result(db)
    return out if principal.is_owner else brain_score_privacy.public_daily_check(out)


@router.get("/data-quality/{symbol}")
def data_quality_breakdown(
    symbol: str,
    db: DbSession,
    _owner: Annotated[Principal, Depends(require_owner)],
    as_of: datetime | None = None,
) -> dict:
    """Owner-only, read-only (#771): one stock's data quality split into named components with reasons,
    beside M01's single score (unchanged). `as_of` replays an earlier moment (no zone means India time)."""
    from swing_trade_ml.brain.reader import DatedReader
    from swing_trade_ml.services import data_quality_breakdown as dq

    moment = datetime.now(ZoneInfo("UTC")) if as_of is None else as_of
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=ZoneInfo("Asia/Kolkata"))
    if as_of is not None:
        from swing_trade_ml.brain import asof_guard

        try:
            asof_guard.check_past_as_of(moment)
        except asof_guard.IntradayPastAsOfError as exc:
            raise HTTPException(422, str(exc)) from exc
    reader = DatedReader(db, as_of=moment, live=as_of is None)
    found = dq.breakdown_at(reader, symbol.upper(), moment)
    if found.no_bars:  # no bars at all is "not available" (null), never a score of 0 (same rule as the stock profile)
        from fastapi.responses import JSONResponse

        return JSONResponse(content=None)  # type: ignore[return-value]
    return found.as_dict()


@router.get("/daily-checks")
def daily_checks(
    db: DbSession,
    principal: Annotated[Principal, Depends(get_principal)],
    days: int = Query(30, ge=1, le=366),
) -> list[dict]:
    """Stored daily brain checks, newest first: health, wiring and the trial, one per trading day."""
    from swing_trade_ml.services import brain_daily_check

    rows = brain_daily_check.recent(db, days)
    return rows if principal.is_owner else [brain_score_privacy.public_daily_check(r) for r in rows]


@router.get("/daily-checks/latest")
def daily_check_latest(db: DbSession, principal: Annotated[Principal, Depends(get_principal)]) -> dict:
    from swing_trade_ml.services import brain_daily_check

    row = brain_daily_check.latest(db)
    if row is None:
        raise HTTPException(404, "No daily check stored yet; the first runs at 16:20 IST on a trading day.")
    return row if principal.is_owner else brain_score_privacy.public_daily_check(row)


class WhatIfIn(BaseModel):
    symbol: str
    qty: int = Field(gt=0)
    price: float | None = Field(default=None, gt=0)
    book: str = "paper"


@router.post("/whatif")
def what_if_trade(body: WhatIfIn, db: DbSession) -> dict:
    """What a planned trade would do to the portfolio (M14). Answers only; approves nothing."""
    from datetime import UTC, datetime

    from swing_trade_ml.brain.modules.m14_portfolio.whatif import what_if
    from swing_trade_ml.brain.reader import DatedReader
    from swing_trade_ml.services import risk
    from swing_trade_ml.services.limits import limits_for
    from swing_trade_ml.services.portfolio import portfolio_value_and_cash

    symbol = body.symbol.strip().upper()
    price = body.price
    if price is None:
        last = DatedReader(db, datetime.now(UTC), live=True).last_close(symbol)
        if last is None:
            raise HTTPException(status_code=404, detail=f"No price for {symbol}; give one.")
        price = last[1]
    value, cash = portfolio_value_and_cash(db, body.book)
    limits = limits_for(value)
    holdings: dict[str, float] = {}
    for h in risk.open_holdings(db, body.book):
        holdings[h.tradingsymbol] = holdings.get(h.tradingsymbol, 0.0) + h.value
    return what_if(
        symbol,
        body.qty,
        price,
        value,
        cash,
        holdings,
        limits.max_position_pct,
        limits.sector_cap_pct if limits.sector_rule == "pct_cap" else None,
    )


@router.get("/score-trail/{symbol}")
def brain_score_trail(
    symbol: str,
    db: DbSession,
    _owner: Annotated[Principal, Depends(require_owner)],
    limit: int = Query(30, ge=1, le=90),
) -> dict:
    """The brain's own score for one stock, one point per Indian day, from the same model as the stock
    page's headline. Display only. Not the cap-tier daily check (`/ml/score-trail`), which can be a
    different model for mid- and small-size stocks."""
    from swing_trade_ml.services.brain_score_trail import brain_trail

    from swing_trade_ml.services.identity import resolve as _resolve_stock

    symbol = symbol.strip().upper()
    trail = brain_trail(db, symbol, limit=limit)
    return {
        "symbol": symbol,
        # INT-02: the permanent stock id of the symbol as typed today (additive; None when unknown).
        "security_id": _resolve_stock(db, symbol=symbol, on_date=datetime.now(ZoneInfo("Asia/Kolkata")).date()),
        "score_trail": trail,
        # Post-release item 2: the change and trend worked out once, never across a model switch.
        "change": change_from_trail(trail),
        "trend": trend_from_trail(trail),
    }


@router.get("/track/{symbol}")
def holding_track(
    symbol: str,
    db: DbSession,
    principal: Annotated[Principal, Depends(get_principal)],
    book: str = Query("paper"),
) -> dict:
    """An open trade day by day against the band of similar trades (M15).

    Plan members (Pro) read the brain's own paper book only. Any other book,
    the owner's real Zerodha holdings included, is for a signed-in owner named in
    REAL_ACCOUNT_USERS only (can_see_real_account, as on every other real-account
    route; any other owner login is refused, #414). The shared API key is
    paper-only here: nothing in the repo calls this route with it for another book."""
    require_book_access(principal, book)
    from swing_trade_ml.brain.modules.m15_tracker.store import track_rows

    symbol = symbol.strip().upper()
    rows = track_rows(db, book, symbol)
    from swing_trade_ml.services import position_policy

    return {
        "symbol": symbol,
        "opened_on": rows[0].opened_on if rows else None,
        # The holding's own plan length from its entry record (display only); not recorded is never 15.
        "plan_horizon": position_policy.plan_horizon(db, book, symbol),
        "points": [
            {
                "day": r.day,
                "day_n": r.day_n,
                "ret": r.ret,
                "status": r.status,
                "reason": r.reason,
                "stop": r.stop,
            }
            for r in rows
        ],
        "band": rows[-1].band if rows else [],
    }


@router.get("/episodes")
def market_episodes(db: DbSession) -> list[dict]:
    """Past market situations (M04), newest first."""
    from swing_trade_ml.brain.modules.m04_situations.store import market_episodes as load

    return [
        {
            "label": e.label,
            "start_day": e.start_day,
            "end_day": e.end_day,
            "days": (e.stats or {}).get("days"),
            "nifty_change": (e.stats or {}).get("nifty_change"),
        }
        for e in load(db)
    ]


@router.get("/alerts")
def recent_alerts(db: DbSession, limit: int = Query(20, ge=1, le=50)) -> list[dict]:
    """The brain's recent alerts (what was really sent), newest first. Read only: the bell keeps
    "seen" in the browser, so nothing here is written."""
    return alerts.recent(db, limit)


@router.get("/runs/{run_id}/alerts")
def alert_preview(
    run_id: str, db: DbSession, principal: Annotated[Principal, Depends(require_owner)]
) -> dict:
    """What this run would tell the owner on Telegram (nothing is sent)."""
    readable_run(db, principal, run_id)
    return alerts.preview(db, run_id)


@router.post("/runs/{run_id}/alerts/send")
def alert_send(run_id: str, db: DbSession, principal: Annotated[Principal, Depends(get_principal)]) -> dict:
    readable_run(db, principal, run_id)
    return alerts.send(db, run_id)


@router.get("/runs/{run_id}/trace")
def run_trace(run_id: str, db: DbSession, principal: Annotated[Principal, Depends(get_principal)]) -> dict:
    run = readable_run(db, principal, run_id)
    trace = run.trace if principal.is_owner else brain_score_privacy.public_trace(run.trace)
    return {"run_id": run.id, "trace": trace}


def _nightly_word(db, symbol: str, book: str, owner: bool) -> dict | None:
    """The word of last night's stored decision for this stock, if it was in today's nightly run (INT-06 E4).
    Read only: a stock the nightly run did not name has none."""
    from swing_trade_ml.strategies import brain as brain_strategy

    run, decisions = brain_strategy.todays_decisions(db, brain_strategy.today_ist(), book)
    d = decisions.get(symbol.upper())
    if run is None or d is None or (d.kind == "holding" and not owner):
        return None
    return {"word": brain_strategy.effective_word(d), "run_id": run.id}


def _answered_as_of(run: BrainRun | None) -> str | None:
    """When this live answer was made, in IST."""
    when = (run.finished_at or run.started_at) if run is not None else None
    return when.astimezone(ZoneInfo("Asia/Kolkata")).isoformat() if when is not None else None


def _why_symbol(db, symbol: str) -> str | None:
    """The instrument symbol to ask the brain about for `symbol`, or None when the brain cannot look (C8).

    Returns the `instruments.tradingsymbol` (the brain universe is keyed by it), a plain `str | None`.
    The identity resolver decides which stock this is (today's symbol, dated history, malformed text
    refused). Of the stock's linked instruments only an ACTIVE row on the identity exchange (NSE) can be in
    the brain universe; the pick never depends on list order: the row carrying the stock's symbol today
    first, then the lowest id. None of them qualifies: None, the cautious "not looked at" answer.
    A stock the identity layer does not know yet keeps the old behaviour (its instruments row), same rule."""
    from sqlalchemy import select

    from swing_trade_ml.services.identity import DEFAULT_EXCHANGE, get_ref, intelligence_reads, resolve

    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    sid = resolve(db, symbol=symbol, on_date=today)
    if sid is not None:
        ids = intelligence_reads.instrument_ids_for(db, [sid]).get(sid)
        if not ids:
            return None
        rows = db.execute(
            select(Instrument.id, Instrument.tradingsymbol).where(
                Instrument.id.in_(ids),
                Instrument.exchange == DEFAULT_EXCHANGE,
                Instrument.is_active.is_(True),
            )
        ).all()
        if not rows:
            return None
        current = get_ref(db, sid, on_date=today)
        todays = current.symbol if current is not None else None
        return min(rows, key=lambda r: (r.tradingsymbol != todays, r.id)).tradingsymbol
    found = (
        db.query(Instrument.tradingsymbol)
        .filter(
            Instrument.tradingsymbol == symbol.upper(),
            Instrument.exchange == DEFAULT_EXCHANGE,
            Instrument.is_active.is_(True),
        )
        .first()
    )
    return None if found is None else found[0]


@router.get("/blocked-ideas")
def blocked_ideas(
    db: DbSession,
    _owner: Annotated[Principal, Depends(require_owner)],
    days: int = Query(14, ge=1, le=60),
    book: str = Query("paper", pattern="^(paper|live)$"),
) -> dict:
    """Which limit blocked the practice ideas, by rule (diagnostic, read only; owner only by route rules)."""
    from swing_trade_ml.services import blocked_idea_reasons

    return blocked_idea_reasons.summary(db, book, days)


def _why_symbol_on(db, symbol: str, day: date) -> tuple[str | None, int | None]:
    """The symbol a stock carried ON `day` and its permanent id (`security_id`). A stored decision is keyed by
    the symbol, so a stock renamed after `day` must be looked up by its old symbol whichever of its two names
    was asked for. The stock is known as of `day` first, else as of today (so the new name of a later rename
    works); an unknown stock keeps its own text and has no id, and a stock not listed on `day` has neither.
    Read only."""
    from swing_trade_ml.services.identity import get_ref, resolve

    sid = resolve(db, symbol=symbol, on_date=day)
    if sid is None:
        sid = resolve(db, symbol=symbol, on_date=datetime.now(ZoneInfo("Asia/Kolkata")).date())
    if sid is None:
        return symbol.strip().upper() or None, None
    ref = get_ref(db, sid, on_date=day)
    if ref is None or not ref.symbol:  # not listed under any symbol that day: no stock to name for it
        return None, None
    return ref.symbol, sid


def _why_stored(db, symbol: str, day: date, book: str, owner: bool) -> dict:
    """INT-06: the WHY answer for a past day, read from that day's stored nightly run. The brain is never run
    "as of now" for a past date: what was said then is what is shown. Read only."""
    from swing_trade_ml.strategies import brain as brain_strategy

    target, security_id = _why_symbol_on(db, symbol, day)
    run, decisions = brain_strategy.todays_decisions(db, day, book)
    out = {
        "run_id": run.id if run is not None else None,
        "stored_for": day.isoformat(),
        # R04-T01 follow-up: the stock's permanent id on that day (additive; None when it does not resolve).
        "security_id": security_id,
        "answered_as_of": _answered_as_of(run),
        "nightly": None,
        "banner": _banner_out(run, owner) if run is not None else {"mode": None, "headline": None},
        "decision": None,
        "trace": run.trace if (run is not None and owner) else [],
    }
    if run is None:
        out["note"] = f"There is no stored brain run for {day.isoformat()}."
        return out
    d = decisions.get(target) if target is not None else None
    if d is None or (d.kind == "holding" and not owner):
        out["note"] = "The brain's run that day did not name this stock."
        return out
    out["nightly"] = {"word": brain_strategy.effective_word(d), "run_id": run.id}
    place = _places(db, run).get(d.id) if owner else None
    out["decision"] = _decision_out(d, _score_evidence(db, run), run=run, place=place, owner=owner, db=db)
    return out


# F11 (V2-M04-T01 audit): GET /brain/why/{symbol} for today used to run and store a brain run on every call.
# A finished run for the same stock and book from the last few minutes is reused instead. The answer still
# carries that run's own `answered_as_of`, so a screen shows its real age; nothing about a decision changes.
# A reused answer can be up to 5 minutes behind a change in the risk state (for example a drawdown halt).
# That is display only: orders go through the approvals and the entry lock, never through /why.
# A run is reused only on the IST day it was made for, so today's answer never comes from yesterday's run.
WHY_REUSE_WINDOW = timedelta(minutes=5)


def _recent_why_run(db, target: str, book: str, now: datetime | None = None) -> str | None:
    """Id of a finished live "why" run for `target` and `book`, made on today's IST day and started within
    WHY_REUSE_WINDOW, newest first. Read only. None when there is none (the caller then runs the brain)."""
    from sqlalchemy import select

    from swing_trade_ml.brain.service import _ist_day_bounds

    now = now or datetime.now(UTC)
    since = now - WHY_REUSE_WINDOW
    day_start, day_end = _ist_day_bounds(now)
    return db.scalar(
        select(BrainRun.id)
        .join(BrainDecision, BrainDecision.run_id == BrainRun.id)
        .where(
            BrainRun.kind == "why",
            BrainRun.book == book,
            BrainRun.live.is_(True),
            BrainRun.status == "done",
            BrainRun.started_at >= since,
            BrainRun.as_of >= day_start,
            BrainRun.as_of < day_end,
            BrainDecision.symbol == target,
        )
        .order_by(BrainRun.started_at.desc())
        .limit(1)
    )


@router.get("/why/{symbol}")
def why(
    symbol: str,
    db: DbSession,
    principal: Annotated[Principal, Depends(get_principal)],
    book: str = Query("paper", pattern="^(paper|live)$"),
    on: date | None = Query(None, description="A past day (IST): answer from that day's stored nightly run."),
) -> dict:
    from swing_trade_ml.strategies import brain as brain_strategy

    require_book_access(principal, book)
    if on is not None:
        today = brain_strategy.today_ist()
        if on > today:
            raise HTTPException(422, "That day has not happened yet.")
        if on < today:
            return _why_stored(db, symbol, on, book, principal.is_owner)
    target = _why_symbol(db, symbol)
    if target is None:
        # Not a real stock: answer at once instead of running (and storing) the whole brain.
        return {
            "run_id": None,
            "answered_as_of": None,
            "nightly": None,
            "banner": {"mode": None, "headline": None},
            "decision": None,
            "trace": [],
        }
    run_id = _recent_why_run(db, target, book)
    if run_id is None:
        _ctx, run_id = service.run_brain(db, kind="why", symbols=[target], book=book)
    run = db.get(BrainRun, run_id)
    owner = principal.is_owner
    decision = next(
        (
            d
            for d in service.decisions_for(db, run_id)
            if d.symbol == target and (owner or d.kind != "holding")
        ),
        None,
    )
    return {
        "run_id": run_id,
        # This answer is a fresh live run, so it can differ from last night's stored decision (INT-06 E4).
        "answered_as_of": _answered_as_of(run),
        "nightly": _nightly_word(db, target, book, owner),
        "banner": _banner_out(run, owner),
        "decision": (
            _decision_out(decision, _score_evidence(db, run), run=run, owner=owner, db=db)
            if decision
            else None
        ),
        # The step-by-step trace names the risk gate's own answers for the account: owner only.
        "trace": run.trace if owner else [],
    }


_LEARNING_CACHE: dict = {}
_LEARNING_CACHE_SECONDS = 600


def _learning_fingerprint(db) -> tuple:
    """Changes whenever an idea is newly scored (or a weekly learning run is stored), so a saved report is
    reused only while it is still exactly right. One cheap query, no row data."""
    from sqlalchemy import func, select

    from swing_trade_ml.brain.modules.m09_learn import store
    from swing_trade_ml.brain.modules.m09_learn.scoring import SCORED_OUTCOMES

    n, last_id, total = db.execute(
        select(
            func.count(BrainDecision.id),
            func.max(BrainDecision.id),
            func.sum(BrainDecision.outcome_return),
        )
        .join(BrainRun, BrainRun.id == BrainDecision.run_id)
        .where(BrainDecision.outcome.in_(SCORED_OUTCOMES), BrainRun.status == "done")
    ).one()
    stored = store.latest_learning_run(db)
    return (n, str(last_id), float(total) if total is not None else None, str(getattr(stored, "id", None)))


@router.get("/learning")
def learning(
    db: DbSession,
    principal: Annotated[Principal, Depends(get_principal)],
    since: date | None = Query(None),
) -> dict:
    """The learning loop's report (M09): expected vs actual by confidence
    band, word and week, failure patterns and feature drift. Never changes
    anything by itself.

    Building it reads every scored idea (it took ~48 s on prod), so a finished report is kept for up to
    10 minutes and reused while the fingerprint of the scored ideas is unchanged."""
    report = _learning_report(db, since)
    return report if principal.is_owner else brain_score_privacy.public_learning(report)


def _learning_report(db, since: date | None) -> dict:
    import time

    from swing_trade_ml.services import trial_seal

    key = (since, _learning_fingerprint(db))
    hit = _LEARNING_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < _LEARNING_CACHE_SECONDS:
        return hit[1]
    # The blind trial (services/trial_seal.py): ideas decided since it started are counted only.
    report = trial_seal.learning_report(db, since)
    _LEARNING_CACHE.clear()  # one entry is enough; an older fingerprint is never valid again
    _LEARNING_CACHE[key] = (time.monotonic(), report)
    return report


def _proposal_out(p: BrainProposal) -> dict:
    from swing_trade_ml.services import trial_seal

    out = {
        "id": p.id,
        "kind": p.kind,
        "title": p.title,
        "evidence": p.evidence,
        "change": p.change,
        "status": p.status,
        "created_at": p.created_at,
        "decided_by": p.decided_by,
        "decided_at": p.decided_at,
        "decided_note": p.decided_note,
    }
    # A proposal made during the blind trial was worked out from its results: its title, evidence and
    # change are sealed (services/trial_seal.py). Counts, status and dates stay.
    return trial_seal.seal_proposal(out, p.created_at)


@router.get("/proposals")
def proposals(
    db: DbSession,
    _owner: Annotated[Principal, Depends(require_owner)],
    status: str | None = Query(None),
) -> list[dict]:
    from swing_trade_ml.brain.modules.m09_learn import store

    return [_proposal_out(p) for p in store.list_proposals(db, status)]


@router.post("/proposals/{proposal_id}/accept")
def accept_proposal(
    proposal_id: int,
    payload: ProposalDecision,
    db: DbSession,
    principal: Annotated[Principal, Depends(get_principal)],
) -> dict:
    """Constitution C9: nothing a proposal suggests takes effect until now."""
    from swing_trade_ml.brain.modules.m09_learn import store

    proposal = db.get(BrainProposal, proposal_id)
    change = (proposal.change or {}) if proposal is not None and proposal.kind == "module_mode" else {}
    if str(change.get("module", "")).upper() in MODEL_SERVING_MODULES and change.get("mode") == Mode.ON.value:
        # #328: switching a model-serving module on needs a recorded owner approval of the exact file;
        # a learning proposal cannot carry one.
        raise HTTPException(
            409, "Switching M06 on needs the owner's recorded approval: use PUT /brain/modules/M06 instead."
        )
    try:
        p = store.accept(db, proposal_id, actor_name(principal), payload.note)
    except store.UnknownProposalError as exc:
        raise HTTPException(404, str(exc)) from exc
    except LookupError as exc:  # a module_mode proposal naming a module that is not installed
        raise HTTPException(422, f"This proposal cannot be applied: {exc}") from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return _proposal_out(p)


@router.post("/proposals/{proposal_id}/reject")
def reject_proposal(
    proposal_id: int,
    payload: ProposalDecision,
    db: DbSession,
    principal: Annotated[Principal, Depends(get_principal)],
) -> dict:
    from swing_trade_ml.brain.modules.m09_learn import store

    try:
        # Feature 4 X6: who rejected comes from the credential, like accept (#328), never from the body.
        p = store.reject(db, proposal_id, actor_name(principal), payload.note)
    except store.UnknownProposalError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return _proposal_out(p)


@router.post("/proposals/buy-level/revert")
def revert_buy_level(
    payload: BuyLevelRevert,
    db: DbSession,
    principal: Annotated[Principal, Depends(get_principal)],
) -> dict:
    """The owner's way back from any buy-level proposal they accepted
    earlier. Constitution C9: still only takes effect because the owner
    asked for it, right here. Who reverted comes from the credential (X6)."""
    from swing_trade_ml.brain.modules.m09_learn import store

    p = store.revert_buy_level(db, actor_name(principal))
    return _proposal_out(p)
