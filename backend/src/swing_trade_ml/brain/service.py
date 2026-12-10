"""The brain wired to the database: module switches, running, storing, reading
back. The API, the CLI and the scheduled jobs all go through here."""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

import swing_trade_ml.brain.modules  # noqa: F401 — registers installed modules
from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.context import BrainContext
from swing_trade_ml.brain.module import REGISTRY, STEPS, STEPS_FOR, Mode, ModuleRegistry, resolve_mode
from swing_trade_ml.brain.reader import IST, DatedReader
from swing_trade_ml.brain.runner import execute
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.db.models.brain import (
    BrainDecision,
    BrainHorizonDecision,
    BrainModuleSetting,
    BrainRun,
    FeatureSnapshot,
)

log = get_logger(__name__)


class UnknownModuleError(LookupError):
    pass


class UnknownDecisionError(LookupError):
    pass


class OverruleRefusedError(ValueError):
    pass


class ModeRefusedError(ValueError):
    pass


# --- switches ----------------------------------------------------------------


def load_modes(db: Session) -> dict[str, Mode]:
    rows = db.execute(select(BrainModuleSetting)).scalars()
    return {r.module_id: Mode(r.mode) for r in rows}


def set_mode(
    db: Session,
    module_id: str,
    mode: Mode | str,
    *,
    by: str,
    note: str | None = None,
    known_ids: set[str] | None = None,
    mandatory_ids: set[str] | None = None,
) -> BrainModuleSetting:
    mode = Mode(mode)
    module_id = module_id.upper()
    known = known_ids if known_ids is not None else {cls.manifest.id for cls in REGISTRY.all()}
    mandatory = (
        mandatory_ids
        if mandatory_ids is not None
        else {cls.manifest.id for cls in REGISTRY.all() if cls.manifest.mandatory}
    )
    if module_id not in known:
        raise UnknownModuleError(f"No module {module_id} is installed.")
    if module_id in mandatory and mode is not Mode.ON:
        raise ModeRefusedError(f"{module_id} is the safety gate and cannot be switched to {mode.value}.")
    row = db.get(BrainModuleSetting, module_id) or BrainModuleSetting(module_id=module_id)
    row.mode, row.changed_by, row.note = mode.value, by, note
    db.add(row)
    db.commit()
    return row


# --- running ---------------------------------------------------------------


def run_brain(
    db: Session,
    *,
    kind: str = "nightly",
    as_of: datetime | None = None,
    symbols: list[str] | None = None,
    book: str = "paper",
    registry: ModuleRegistry = REGISTRY,
    run_id: str | None = None,
    on_step=None,
    asof_model=None,
) -> tuple[BrainContext, str]:
    """Run and store. `as_of` in the past makes it a replay: no live-only inputs.

    `run_id` is a run already queued (brain/queue.py): its row is completed in
    place rather than a second row added. `on_step` is passed to the runner."""
    if kind not in STEPS_FOR:
        raise ValueError(f"kind must be one of {sorted(STEPS_FOR)}")
    now = datetime.now(UTC)
    live = as_of is None
    if as_of is not None and as_of.tzinfo is None:
        as_of = as_of.replace(tzinfo=ZoneInfo("Asia/Kolkata"))  # the owner's clock
    as_of = as_of or now
    reader = DatedReader(db, as_of=as_of, live=live, asof_model=asof_model)
    run_id = run_id or new_run_id(kind, now)
    started = time.perf_counter()
    try:
        if kind == "intraday":
            universe: tuple[str, ...] = ()  # holdings only
        else:
            universe = tuple(s.upper() for s in symbols) if symbols else reader.universe()
        modes = load_modes(db)
    except Exception as exc:
        # Recorded with its real reason, not left for the queue to call it a restart.
        empty = c.RunRequest(run_id=run_id, kind=kind, as_of=as_of, universe=(), book=book, live=live)
        _record_failure(db, empty, exc, int((time.perf_counter() - started) * 1000))
        raise
    request = c.RunRequest(
        run_id=run_id,
        kind=kind,
        as_of=as_of,
        universe=universe,
        book=book,
        live=live,
        multi_horizon=settings.BRAIN_MULTI_HORIZON,
    )
    # Only a run over the whole stock list may replace today's earlier runs; a
    # run for a few stocks never hides the full nightly run from Performance.
    full_list = kind != "intraday" and not symbols
    # X5 (#261 S3): the steps that finished, kept so a failed run still says how far it got.
    steps_done: list[dict] = []

    def _step(done: int, total: int, step: str) -> None:
        steps_done.append(
            {
                "step": step,
                "module_id": "",
                "status": "finished",
                "reason": f"step {done} of {total}",
                "ms": 0,
                "version": "",
            }
        )
        if on_step is not None:
            on_step(done, total, step)

    ctx = None
    try:
        # A savepoint around the run: if the database fails mid-run (Postgres
        # then refuses every further statement in the transaction), rolling
        # back to it leaves the session usable to record the failure below.
        with db.begin_nested():
            ctx = execute(request, reader, registry, modes, on_step=_step)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        with db.begin_nested():
            _store(db, ctx, registry, modes, elapsed_ms, full_list=full_list)
        db.commit()
    except Exception as exc:
        # Modules cannot break a run, but the database, the reader or the
        # storing can. Keep the failure so the console and health see it, with the
        # full module trace when the run finished and only the storing failed (X5).
        trace = [_jsonable(asdict(e)) for e in ctx.trace] if ctx is not None else steps_done
        _record_failure(db, request, exc, int((time.perf_counter() - started) * 1000), trace=trace)
        raise
    if kind == "nightly" and live:
        _sync_episodes(db, reader, registry, modes)
        _record_in_ledger(db, run_id)
    log.info(
        "brain.run.done",
        run_id=run_id,
        kind=kind,
        decisions=len(ctx.decisions),
        banner=ctx.banner.mode.value,
        ms=elapsed_ms,
    )
    return ctx, run_id


def _sync_episodes(db: Session, reader: DatedReader, registry: ModuleRegistry, modes: dict) -> None:
    """After a live nightly run, refresh what the brain remembers: market
    episodes (M04, when on) and the experience table (M05, unless off).
    Replays and why-runs never write them; a failure here never fails the run."""
    from swing_trade_ml.brain.modules.m04_situations import store as episodes
    from swing_trade_ml.brain.modules.m05_memory import store as memory
    from swing_trade_ml.brain.modules.m09_learn import scoring as learning

    # (module, modes it runs in, store, function) — looked up at call time.
    jobs = (
        ("M04", (Mode.ON,), episodes, "sync_from_reader"),
        ("M05", (Mode.ON, Mode.SHADOW), memory, "rebuild_from_reader"),
        ("M09", (Mode.ON,), learning, "score_pending_from_reader"),
    )
    if settings.BRAIN_MULTI_HORIZON:  # #697 L4: each horizon's own cases, in their own table
        from swing_trade_ml.brain import horizon_memory

        jobs += (("M05", (Mode.ON, Mode.SHADOW), horizon_memory, "rebuild_from_reader"),)
    for module_id, wanted, store, name in jobs:
        cls = registry.get(module_id)
        if cls is None or resolve_mode(cls.manifest, modes.get(module_id)) not in wanted:
            continue
        job = getattr(store, name)
        try:
            with db.begin_nested():
                job(db, reader)
            db.commit()
        except Exception as exc:  # noqa: BLE001 — memory is a by-product, not the run
            log.warning("brain.afterrun.job_failed", module=module_id, error=str(exc))


def _record_in_ledger(db: Session, run_id: str) -> None:
    """After a live nightly run, add its decisions to the stock score ledger (#389), so each stock's daily
    history carries the Brain's word next to the model scores. A failure here never fails the run."""
    from swing_trade_ml.services.identity import ledger

    try:
        with db.begin_nested():
            written = ledger.append_from_brain_run(db, run_id)
        db.commit()
        log.info("brain.afterrun.ledger", run_id=run_id, written=written)
    except Exception as exc:  # noqa: BLE001 — the ledger is a by-product, not the run
        db.rollback()
        log.warning("brain.afterrun.ledger_failed", run_id=run_id, error=str(exc))


def new_run_id(kind: str, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    return f"{kind}-{now.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}"


def _run_row(db: Session, request: c.RunRequest) -> BrainRun:
    """The queued row for this run, or a new one for a run started directly
    (the scheduled jobs, the CLI, why-runs)."""
    row = db.get(BrainRun, request.run_id)
    if row is None:
        row = BrainRun(id=request.run_id)
        db.add(row)
    row.kind = request.kind
    row.as_of = request.as_of
    row.book = request.book
    row.live = request.live
    _link_retry(db, request, row)  # after the row is complete: its lookup must not flush a half-filled row
    return row


def _link_retry(db: Session, request: c.RunRequest, row: BrainRun) -> None:
    """X5 (#261 S3): a live nightly run records the failed run of the same IST day and book it follows, in
    `request["retry_of"]`, so the console can show what the retry replaced. Never fails the run."""
    if not (request.live and request.kind == "nightly") or (row.request or {}).get("retry_of"):
        return
    try:
        start, end = _ist_day_bounds(request.as_of)
        # A lookup only: never write the row being built as a side effect, and in its own savepoint so a
        # failing query cannot leave the run's transaction unusable.
        with db.no_autoflush, db.begin_nested():
            failed = db.execute(
                select(BrainRun.id)
                .where(
                    BrainRun.kind == "nightly",
                    BrainRun.book == request.book,
                    BrainRun.live.is_(True),
                    BrainRun.status == "failed",
                    BrainRun.id != request.run_id,
                    BrainRun.as_of >= start,
                    BrainRun.as_of < end,
                )
                .order_by(BrainRun.started_at.desc())
                .limit(1)
            ).scalar_one_or_none()
    except Exception as exc:  # noqa: BLE001 — a link is a note, not part of the run
        log.warning("brain.retry_link.failed", run_id=request.run_id, error=str(exc))
        return
    if failed is not None:
        row.request = {**(row.request or {}), "retry_of": failed}


def _record_failure(
    db: Session, request: c.RunRequest, exc: Exception, ms: int, *, trace: list | None = None
) -> None:
    try:
        row = _run_row(db, request)
        row.status = "failed"
        row.error = f"{type(exc).__name__}: {exc}"
        row.ms = ms
        row.finished_at = datetime.now(UTC)
        if trace:
            row.trace = trace  # X5: which steps ran before the failure
        db.commit()
    except Exception as record_exc:  # noqa: BLE001 — never hide the original error
        log.error("brain.run.failure_not_recorded", run_id=request.run_id, error=str(record_exc))
    log.error("brain.run.failed", run_id=request.run_id, kind=request.kind, error=str(exc))


def _jsonable(value):
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_jsonable(v) for v in value]
    return value


def _quality_summary(ctx: BrainContext) -> dict:
    overall = ctx.quality.get("*")
    return {
        "overall": None
        if overall is None
        else {
            "score": overall.score,
            "fresh": overall.fresh,
            "issues": list(overall.issues),
        },
        "stale": sorted(
            q.symbol
            for q in ctx.quality.values()
            if q.symbol not in ("*", settings.BENCHMARK_INDEX_SYMBOL) and not q.fresh
        ),
    }


def _context_summary(ctx: BrainContext) -> dict:
    from swing_trade_ml.brain.modules.m11_sector.ranking import plain_name

    sectors = sorted(ctx.sectors.values(), key=lambda s: s.rank)
    return {
        "sectors": [{**_jsonable(asdict(s)), "name": plain_name(s.sector)} for s in sectors],
        "situations": [_jsonable(asdict(s)) for s in ctx.situations],
        "portfolio": _portfolio_summary(ctx),
    }


def _portfolio_summary(ctx: BrainContext) -> dict:
    """M14's view of the book for the console: what is biggest, and which
    holdings move together."""
    p = ctx.portfolio
    if p is None:
        return {}
    held = set(ctx.held_symbols)
    return {
        "largest_position": list(p.largest_position) if p.largest_position else None,
        "top_sector": list(p.top_sector) if p.top_sector else None,
        "holdings_moving_together": [
            [a, b, round(r, 2)] for a, b, r in p.correlated if a in held and b in held
        ],
    }


def _store(
    db: Session, ctx: BrainContext, registry: ModuleRegistry, modes: dict, ms: int, *, full_list: bool = True
) -> None:
    req = ctx.request
    used_modes = {
        cls.manifest.id: resolve_mode(cls.manifest, modes.get(cls.manifest.id)).value
        for cls in registry.all()
    }
    run = _run_row(db, req)
    run.ms = ms
    run.status = "done"
    run.error = None
    run.finished_at = datetime.now(UTC)
    run.banner_mode = ctx.banner.mode.value
    run.banner_headline = ctx.banner.headline
    run.modules = used_modes
    run.trace = [_jsonable(asdict(e)) for e in ctx.trace]
    run.quality = _quality_summary(ctx)
    from swing_trade_ml.brain.data_manifest import build_data_manifest

    run.context = {
        **_context_summary(ctx),
        "data_manifest": build_data_manifest(db, req, ctx),
    }
    db.flush()
    if full_list:
        _supersede_earlier(db, req)
    carried = _todays_overrules(db, req) if req.live else {}
    evidence_by_key = _decision_evidence(ctx, run.context) if settings.BRAIN_DECISION_EVIDENCE else {}
    if evidence_by_key:
        from swing_trade_ml.brain.evidence import check_counts

        run.context = {
            **run.context,
            "check_counts": check_counts(e["checks"] for e in evidence_by_key.values()),
        }
    for d in ctx.decisions.values():
        row = BrainDecision(
            run_id=req.run_id,
            symbol=d.symbol,
            kind=d.kind,
            word=d.word.value,
            entry_low=d.entry_low,
            entry_high=d.entry_high,
            target=d.target,
            stop=d.stop,
            qty=d.qty,
            horizon_days=d.horizon_days,
            confidence=d.confidence,
            score_source=d.confidence_source,
            evidence_text=d.evidence_text or None,
            reasons=list(d.reasons),
            downgraded_from=d.downgraded_from.value if d.downgraded_from else None,
            downgrade_reason=d.downgrade_reason,
            **evidence_by_key.get((d.symbol, d.kind), {}),
        )
        _carry_overrule(row, carried.get((d.symbol, d.kind)))
        db.add(row)
    if req.multi_horizon:
        _store_horizon_decisions(db, ctx)
    if req.kind == "nightly":
        _store_snapshots(db, ctx)
    if req.live and req.kind in ("nightly", "intraday") and ctx.tracks:
        from swing_trade_ml.brain.modules.m15_tracker.store import save_points

        opened = {h.symbol: h.opened_on for h in ctx.holdings if h.opened_on is not None}
        save_points(db, req.book, opened, list(ctx.tracks.values()), req.as_of.astimezone(IST).date())


def _store_horizon_decisions(db: Session, ctx: BrainContext) -> None:
    """#697 L1: the per-horizon records, each with its own identity. In a savepoint: a research record
    (or a missing table) never fails or changes the run's own decisions."""
    run_id = ctx.request.run_id
    # begin_nested() flushes whatever is pending: flush the run's own rows first, outside the try, so their
    # errors surface instead of being swallowed here with the run lost.
    db.flush()
    try:
        with db.begin_nested():
            for h in ctx.horizon_decisions.values():
                d = h.decision
                db.add(
                    BrainHorizonDecision(
                        run_id=run_id,
                        symbol=h.symbol,
                        horizon_days=h.horizon,
                        prediction_id=f"{run_id}:idea:{h.symbol}:{h.horizon}d",
                        state=h.state,
                        state_reason=h.reason,
                        word=d.word.value if d else None,
                        reasons=list(d.reasons) if d else None,
                        entry_low=d.entry_low if d else None,
                        entry_high=d.entry_high if d else None,
                        target=d.target if d else None,
                        stop=d.stop if d else None,
                        evidence_text=(d.evidence_text or None) if d else None,
                        score_source=h.source,
                        score=h.score,
                        model_id=h.model_id,
                        model_name=h.model_name,
                        model_version=h.model_version,
                        label_kind=h.label_kind,
                        prediction_horizon_days=h.prediction_horizon_days,
                        model_target_pct=h.model_target_pct,
                        model_stop_pct=h.model_stop_pct,
                        policy_code=h.policy_code,
                        target_pct=h.target_pct,
                        stop_pct=h.stop_pct,
                        half_out_pct=h.half_out_pct,
                        memory=h.memory,
                        score_evidence=h.score_evidence,
                    )
                )
    except Exception as exc:  # noqa: BLE001
        log.warning("brain.horizons.not_stored", run_id=run_id, error=str(exc))


def _decision_evidence(ctx: BrainContext, run_context: dict) -> dict[tuple[str, str], dict]:
    """#261 S3: the evidence columns for each decision, keyed by (symbol, kind). Built once, from the finished
    context, by the pure builder (brain/evidence.py). A display/audit record: if anything goes wrong it is
    logged and nothing is stored, so it can never fail or change a run."""
    try:
        from swing_trade_ml.brain import evidence
        from swing_trade_ml.brain.modules.m08_decide.policy import DEFAULT_POLICY

        score_model = (run_context.get("data_manifest") or {}).get("score_model")
        out: dict[tuple[str, str], dict] = {}
        for d in ctx.decisions.values():
            checks = evidence.decision_checks(
                ctx,
                d,
                score_model=score_model,
                policy=DEFAULT_POLICY,
                sector_gate_top_n=settings.BRAIN_SECTOR_GATE_TOP_N,
                playbook_gate=settings.BRAIN_PLAYBOOK_GATE,
            )
            # Plain JSON only (numbers, text, lists, maps): anything else becomes text, so the save can never
            # fail on a value the database cannot store.
            checks = json.loads(json.dumps(checks, default=str))
            by_name = {r["check"]: r for r in checks}
            opinion = by_name.get("model_opinion") or {}
            identity = by_name.get("prediction_identity") or {}
            model = identity.get("value") if identity.get("state") == evidence.PASS else None
            model = model if isinstance(model, dict) and "version" in model else {}
            cutoff = opinion.get("inputs_as_of") or (by_name.get("data_freshness") or {}).get("inputs_as_of")
            out[(d.symbol, d.kind)] = {
                "checks": checks,
                "primary_reason_code": (by_name.get("decision_rules") or {}).get("reason_code"),
                "prediction_id": f"{ctx.request.run_id}:{d.kind}:{d.symbol}",
                "model_id": model.get("model_id"),
                "model_name": model.get("name"),
                "model_version": model.get("version"),
                "prediction_horizon_days": (opinion.get("value") or {}).get("horizon_days"),
                "input_cutoff": _ist_midnight(cutoff),
                "evidence_version": evidence.EVIDENCE_VERSION,
            }
        return out
    except Exception as exc:  # noqa: BLE001 — an audit record never fails a run
        log.warning("brain.evidence.not_recorded", run_id=ctx.request.run_id, error=str(exc))
        return {}


def _ist_midnight(day: str | None) -> datetime | None:
    """A bar's IST date as the timestamp candles use (IST midnight); None when unknown."""
    if not day:
        return None
    return datetime.combine(date.fromisoformat(day), datetime.min.time(), tzinfo=IST)


def _ist_day_bounds(when: datetime) -> tuple[datetime, datetime]:
    start = datetime.combine(when.astimezone(IST).date(), datetime.min.time(), tzinfo=IST)
    return start, start + timedelta(days=1)


def _supersede_earlier(db: Session, req: c.RunRequest) -> None:
    """A newer live nightly run replaces the earlier ones of the same IST day
    and book (owner decision 2026-10-04): they are hidden from Performance but
    kept, with their decisions, for history. Replays never supersede."""
    if not (req.live and req.kind == "nightly"):
        return
    start, end = _ist_day_bounds(req.as_of)
    for older in db.execute(
        select(BrainRun).where(
            BrainRun.kind == "nightly",
            BrainRun.live.is_(True),
            BrainRun.status == "done",
            BrainRun.book == req.book,
            BrainRun.as_of >= start,
            BrainRun.as_of < end,
            BrainRun.id != req.run_id,
        )
    ).scalars():
        older.status = "superseded"


def _todays_overrules(db: Session, req: c.RunRequest) -> dict[tuple[str, str], BrainDecision]:
    """The owner's overrules on earlier live runs of the same IST day and book,
    most careful per (symbol, kind). A rerun ("Run the brain now") becomes
    today's run for buying and approvals, so it must not drop them (C8)."""
    start, end = _ist_day_bounds(req.as_of)
    rows = db.execute(
        select(BrainDecision)
        .join(BrainRun, BrainRun.id == BrainDecision.run_id)
        .where(
            BrainRun.live.is_(True),
            # A superseded run's overrules still count: superseding hides a
            # run from Performance, it never undoes the owner's word.
            BrainRun.status.in_(("done", "superseded")),
            BrainRun.book == req.book,
            BrainRun.as_of >= start,
            BrainRun.as_of < end,
            BrainRun.id != req.run_id,
            BrainDecision.overruled_word.is_not(None),
        )
    ).scalars()
    best: dict[tuple[str, str], BrainDecision] = {}
    for row in rows:
        key = (row.symbol, row.kind)
        held = best.get(key)
        if held is None or _caution(row.kind, row.overruled_word) < _caution(row.kind, held.overruled_word):
            best[key] = row
    return best


def _caution(kind: str, word: str) -> int:
    """The overrule endpoint's ordering: 0 = most careful."""
    vocabulary = c.IdeaWord if kind == "idea" else c.HoldingWord
    return c.rank(vocabulary(word))


def _carry_overrule(row: BrainDecision, earlier: BrainDecision | None) -> None:
    """Copy an earlier same-day overrule only when it is more careful than the
    new run's own word; a word already as careful stands on its own."""
    if earlier is None or _caution(row.kind, earlier.overruled_word) >= _caution(row.kind, row.word):
        return
    row.overruled_word = earlier.overruled_word
    row.overrule_reason = earlier.overrule_reason
    row.overruled_by = earlier.overruled_by
    row.overruled_at = earlier.overruled_at


def _store_snapshots(db: Session, ctx: BrainContext) -> None:
    """Upsert this night's feature snapshots (M02) — one per stock and day."""
    for snap in ctx.snapshots.values():
        if not snap.features:
            continue  # the price-only fallback: nothing worth keeping
        values = {
            "symbol": snap.symbol,
            "bar_date": date.fromisoformat(snap.as_of),
            "feature_set_version": snap.feature_set_version,
            "run_id": ctx.request.run_id,
            "close": snap.close,
            "atr_14": snap.atr_14,
            "adv_inr_20": snap.adv_inr_20,
            "features": dict(snap.features),
        }
        stmt = insert(FeatureSnapshot).values(**values)
        db.execute(
            stmt.on_conflict_do_update(
                index_elements=["symbol", "bar_date", "feature_set_version"],
                set_={k: stmt.excluded[k] for k in ("run_id", "close", "atr_14", "adv_inr_20", "features")},
            )
        )


# --- reading back ------------------------------------------------------------


def latest_run(db: Session, kind: str | None = None, include_replays: bool = False) -> BrainRun | None:
    """Newest finished run (failed runs have no decisions to show). Replays of
    past dates are skipped unless asked for: "latest" means today's thinking."""
    stmt = select(BrainRun).where(BrainRun.status == "done")
    if not include_replays:
        stmt = stmt.where(BrainRun.live.is_(True))
    if kind:
        stmt = stmt.where(BrainRun.kind == kind)
    return db.execute(stmt.order_by(BrainRun.started_at.desc()).limit(1)).scalar_one_or_none()


def decisions_for(db: Session, run_id: str) -> list[BrainDecision]:
    return list(
        db.execute(
            select(BrainDecision)
            .where(BrainDecision.run_id == run_id)
            .order_by(BrainDecision.kind, BrainDecision.symbol)
        ).scalars()
    )


def module_overview(db: Session, registry: ModuleRegistry = REGISTRY) -> list[dict]:
    modes = load_modes(db)
    return [
        {
            "id": m.id,
            "name": m.name,
            "step": m.step.value,
            "kind": m.kind,
            "version": m.version,
            "mode": resolve_mode(m, modes.get(m.id)).value,
            "mandatory": m.mandatory,
            "reads": list(m.reads),
            "writes": list(m.writes),
        }
        for m in (cls.manifest for cls in registry.all())
    ]


def step_overview(registry: ModuleRegistry = REGISTRY) -> list[dict]:
    """Each step and which installed modules fill it; an empty list means the
    step answers with its fallback."""
    return [
        {"step": step.value, "modules": [cls.manifest.id for cls in registry.for_step(step)]}
        for step in STEPS
    ]


def list_runs(db: Session, kind: str | None = None, limit: int = 20) -> list[BrainRun]:
    stmt = select(BrainRun)
    if kind:
        stmt = stmt.where(BrainRun.kind == kind)
    return list(db.execute(stmt.order_by(BrainRun.started_at.desc()).limit(limit)).scalars())


# --- owner actions ------------------------------------------------------------


def overrule(db: Session, decision_id: int, word: str, reason: str, by: str) -> BrainDecision:
    """Constitution C8: the owner may overrule any decision, but only toward
    caution. The brain's own word stays on the row next to the overrule."""
    d = db.get(BrainDecision, decision_id)
    if d is None:
        raise UnknownDecisionError(f"No decision {decision_id}.")
    vocabulary = c.IdeaWord if d.kind == "idea" else c.HoldingWord
    try:
        new_word = vocabulary(word.upper())
    except ValueError as exc:
        raise OverruleRefusedError(f"{word} is not a word for a {d.kind}.") from exc
    current = vocabulary(d.overruled_word or d.word)
    if c.rank(new_word) >= c.rank(current):
        raise OverruleRefusedError(
            f"An overrule can only be more careful than {current.value}; {new_word.value} is not."
        )
    d.overruled_word = new_word.value
    d.overrule_reason = reason.strip()
    d.overruled_by = by
    d.overruled_at = datetime.now(UTC)
    db.commit()
    return d


# --- health ------------------------------------------------------------------


def health(db: Session) -> dict:
    last = db.execute(select(BrainRun).order_by(BrainRun.started_at.desc()).limit(1)).scalar_one_or_none()
    last_ok_nightly = db.execute(
        select(BrainRun.started_at)
        .where(BrainRun.kind == "nightly", BrainRun.status == "done", BrainRun.live.is_(True))
        .order_by(BrainRun.started_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    week_ago = datetime.now(UTC) - timedelta(days=7)
    failed = db.execute(
        select(func.count(BrainRun.id)).where(BrainRun.status == "failed", BrainRun.started_at >= week_ago)
    ).scalar_one()
    latest_done = latest_run(
        db, "nightly"
    )  # live nightly only: a replay or one-stock run says nothing about today
    overall = (latest_done.quality or {}).get("overall") if latest_done else None
    from swing_trade_ml.brain.connectors import connector_status

    feeds = connector_status(db, datetime.now(IST).date())
    return {
        "last_run": None
        if last is None
        else {
            "run_id": last.id,
            "kind": last.kind,
            "started_at": last.started_at,
            "status": last.status,
            "ms": last.ms,
            "error": last.error,
        },
        "last_nightly_ok": last_ok_nightly,
        "failed_runs_7d": int(failed),
        "data": overall or {"score": None, "fresh": None, "issues": ["No data check has run yet."]},
        "stale_count": len((latest_done.quality or {}).get("stale", [])) if latest_done else 0,
        "feeds": feeds,
        "modules_dropped": modules_dropped(latest_done),
        # Read only: whether the strongest-sector gate is on (0 = off). Shown so the owner can see it.
        "sector_gate": {
            "top_n": int(settings.BRAIN_SECTOR_GATE_TOP_N),
            "on": settings.BRAIN_SECTOR_GATE_TOP_N > 0,
        },
    }


def modules_dropped(run: BrainRun | None) -> list[dict]:
    """Modules the run dropped (too slow, an error, bad output, or a refused write), so a simpler
    fallback answered for them. A run can finish 'done' with several of these; this is how to see it.
    The step's own "no module answered" line is not counted: it follows from the drops listed here,
    or from a step whose modules are all switched off or on trial."""
    if run is None:
        return []
    modes = run.modules or {}
    return [
        {
            "module": e["module_id"],
            "mode": modes.get(e["module_id"], "unknown"),
            "reason": e.get("reason", ""),
        }
        for e in run.trace or []
        if isinstance(e, dict)
        and e.get("module_id") not in (None, "fallback")
        and e.get("status") in ("fallback", "rejected")
    ]
