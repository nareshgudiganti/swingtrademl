"""The daily operations digest: one read-only summary of how production is doing today.

Built only from rows and snapshots the app already keeps (brain runs and decisions, v1 signals,
orders, positions, the worker's job records, candles). It decides nothing and writes nothing.

What it never contains, on purpose:
- any profit, loss, return, win rate or outcome (so nothing the blind trial seal protects can leak;
  see services/trial_seal.py). Only counts, words, prices the idea was made at, and states;
- the real Zerodha account (`real_trading` strategy) or any owner-private strategy;
- credentials, tokens, account numbers or settings values.
The server_disk section reads how full the server disk is (the model_data volume, shared with
Postgres) and warns at OPS_DISK_WARN_PCT; a disk it cannot read is "unknown", never "fine".
Every section is built on its own: if one fails, that section says so and the rest still answer.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from swing_trade_ml.core import market_session
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import PositionStatus
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.db.models.brain import BrainRun
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.trading import Order, Position, Signal, Strategy
from swing_trade_ml.services import brain_score_privacy, nightly_interrupted, source_freshness, trial_seal
from swing_trade_ml.workers.job_runs import OTHER_NOTE  # noqa: F401 - re-exported for the bundle

log = get_logger(__name__)

IST = ZoneInfo("Asia/Kolkata")
TOP_IDEAS = 5
WORDS = ("TRADE", "WATCH", "WAIT", "AVOID")
#: A job whose last run ended in anything but these needs a look.
OK_JOB_STATUSES = frozenset({"ok", "success", "done", "completed", None})


def _day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=IST)
    return start.astimezone(UTC), (start + timedelta(days=1)).astimezone(UTC)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _iso_ist(dt: datetime | None) -> str | None:
    return None if dt is None else _aware(dt).astimezone(IST).isoformat(timespec="minutes")


def _private_strategy_ids(db: Session) -> set[int]:
    """Strategies the digest must never describe: the real Zerodha book and owner-private ones."""
    from swing_trade_ml.services.portfolio import REAL_TRADING_STRATEGY_NAME

    rows = db.execute(
        select(Strategy.id).where(
            (Strategy.name == REAL_TRADING_STRATEGY_NAME) | (Strategy.owner_private.is_(True))
        )
    ).scalars()
    return set(rows)


def _banner(run: BrainRun, owner: bool) -> dict[str, Any]:
    """The market banner. The owner's own typed pause reason is theirs only, as on the Brain's own routes."""
    from swing_trade_ml.services import public_verdict

    headline = run.banner_headline
    if not owner and public_verdict.is_owner_pause(headline):
        headline = public_verdict.PUBLIC_PAUSE_LINE
    return {"mode": run.banner_mode, "headline": headline}


def _public_reasons(reasons: list[str] | None) -> list[str]:
    """A decision's reasons as members get them: no account figures, typed pause reason or score."""
    from swing_trade_ml.services import public_verdict

    return brain_score_privacy.public_lines(public_verdict.scrub_reasons(reasons or []))


def _last_scan(owner: bool) -> dict[str, Any] | None:
    """The last scan. The risk check's sentences are the owner's; others get which limit and how often."""
    from swing_trade_ml.workers import heartbeat

    scan = heartbeat.read_last_scan()
    if owner or not scan or not scan.get("blocked"):
        return scan
    return {**scan, "blocked": [{**b, "reason": None} for b in scan["blocked"]]}


def _refusal(text: str | None, owner: bool) -> str | None:
    """Why a signal was not bought. The reason the owner typed for a pause is theirs only."""
    from swing_trade_ml.services import public_verdict

    return text if owner else public_verdict.without_pause_reason(text)


def _newer_daytime_run(db: Session, night: BrainRun | None, owner: bool = False) -> dict[str, Any] | None:
    """The newest finished daytime or "why" run made after `night`, with its own market mode and holding
    answers: the ideas are the night's, and this keeps a later warning in the digest. Compared by `as_of`:
    `started_at` can be the moment a run was stored."""
    from swing_trade_ml.brain.service import decisions_for

    query = select(BrainRun).where(
        BrainRun.kind != "nightly",
        BrainRun.live.is_(True),
        BrainRun.status == "done",
        BrainRun.book == settings.TRADING_MODE,
    )
    if night is not None:
        query = query.where(BrainRun.as_of > night.as_of)
    run = db.scalars(query.order_by(BrainRun.as_of.desc(), BrainRun.id.desc()).limit(1)).first()
    if run is None:
        return None
    return {
        "id": run.id,
        "kind": run.kind,
        "as_of": _iso_ist(run.as_of),
        "market_banner": _banner(run, owner),
        "holdings_by_word": dict(Counter(d.word for d in decisions_for(db, run.id) if d.kind == "holding")),
    }


def _only_other_book_ran(db: Session) -> bool:
    """Finished live runs exist, and none belongs to the book the app runs with."""
    books = set(
        db.scalars(select(BrainRun.book).where(BrainRun.live.is_(True), BrainRun.status == "done").distinct())
    )
    return bool(books) and settings.TRADING_MODE not in books


def _brain_section(db: Session, day: date, owner: bool = False) -> dict[str, Any]:
    from swing_trade_ml.brain.service import decisions_for
    from swing_trade_ml.services import brain_runs, recommendation_status
    from swing_trade_ml.services.brain_golive import stage
    from swing_trade_ml.services.brain_score_privacy import public_error

    lo, hi = _day_bounds(day)
    todays = list(
        db.execute(
            select(BrainRun)
            .where(BrainRun.live.is_(True), BrainRun.started_at >= lo, BrainRun.started_at < hi)
            .order_by(BrainRun.started_at)
        ).scalars()
    )
    run = brain_runs.newest(db, settings.TRADING_MODE)
    out: dict[str, Any] = {
        "enabled": settings.BRAIN_ENABLED,
        "stage": stage.current_stage(db),
        "runs_today": [
            {
                "kind": r.kind,
                "status": r.status,
                "started_at": _iso_ist(r.started_at),
                "finished_at": _iso_ist(r.finished_at),
                "error": (r.error or "")[:200] or None if owner else public_error(r.error),
            }
            for r in todays
        ],
        "failed_runs_today": sum(1 for r in todays if r.status not in ("done", "running", "queued")),
        # A finished run of any kind today proves that the brain works, also before the nightly run is due.
        # Only the book the app runs with counts: a run of the other book says nothing about this one.
        "finished_run_today": any(r.status == "done" and r.book == settings.TRADING_MODE for r in todays),
        "only_other_book_ran": False,
        "latest_run": None,
        "newer_daytime_run": _newer_daytime_run(db, run, owner),
    }
    if run is None:
        out["note"] = "The brain has no finished nightly run yet."
        out["only_other_book_ran"] = _only_other_book_ran(db)
        return out
    decisions = decisions_for(db, run.id)
    ideas = [d for d in decisions if d.kind == "idea"]
    holdings = [d for d in decisions if d.kind == "holding"]
    by_word = Counter(d.word for d in ideas)
    # V3-E-06: only the owner's list is in score order; a service key's is in symbol order.
    ranked = sorted(
        ideas,
        key=lambda d: (
            WORDS.index(d.word) if d.word in WORDS else 9,
            -(d.confidence or 0.0) if owner else 0.0,
            d.symbol,
        ),
    )
    status_of = {d.id: recommendation_status.classify_in_run(d, run) for d in ranked[:TOP_IDEAS]}
    out["latest_run"] = {
        "id": run.id,
        "kind": run.kind,
        "as_of": _iso_ist(run.as_of),
        "finished_at": _iso_ist(run.finished_at or run.started_at),
        "is_today": lo <= _aware(run.started_at) < hi,
        "market_banner": _banner(run, owner),
        "stocks_scanned": len(ideas),
        "ideas_by_word": {w: by_word.get(w, 0) for w in WORDS},
        "holdings_by_word": dict(Counter(d.word for d in holdings)),
        # Deliberately no outcome / return fields: the idea as made, never how it turned out.
        "top_ideas": [
            {
                "symbol": d.symbol,
                "word": d.word,
                "confidence": d.confidence if owner else None,
                "entry_low": d.entry_low,
                "entry_high": d.entry_high,
                "target": d.target,
                "stop": d.stop,
                "why": next(iter(d.reasons or [] if owner else _public_reasons(d.reasons)), None),
                # #697: a research experiment is labelled, never offered as a buy idea.
                **recommendation_status.contract_fields(d, status_of[d.id]),
            }
            for d in ranked[:TOP_IDEAS]
        ],
    }
    return out


def _v1_scan_section(db: Session, day: date, owner: bool = False) -> dict[str, Any]:
    from swing_trade_ml.services import recommendation_status

    lo, hi = _day_bounds(day)
    hidden = _private_strategy_ids(db)
    rows = [
        r
        for r in db.execute(
            select(Signal, Strategy, Instrument.tradingsymbol)
            .join(Strategy, Strategy.id == Signal.strategy_id)
            .join(Instrument, Instrument.id == Signal.instrument_id)
            .where(Signal.generated_at >= lo, Signal.generated_at < hi)
        ).all()
        if r[0].strategy_id not in hidden
    ]
    by_strategy: dict[str, Counter] = {}
    for sig, strategy, _sym in rows:
        by_strategy.setdefault(strategy.name, Counter())[sig.signal_type] += 1
    cache: dict = {}
    buys = []
    for r in sorted((r for r in rows if r[0].signal_type == "BUY"), key=lambda r: -(r[0].confidence or 0.0)):
        status = recommendation_status.classify_signal(db, r[0].features, cache)
        if status is None or status.actionable:  # #697: a research experiment is never listed as a buy
            buys.append(r)
    private = {r[0].id for r in buys if not owner and brain_score_privacy.is_brain_strategy(r[1])}
    # V3-E-06: the Brain's own rows go last, by symbol, so their place says nothing about their score.
    buys = [r for r in buys if r[0].id not in private] + sorted(
        (r for r in buys if r[0].id in private), key=lambda r: (r[2], r[0].id)
    )
    return {
        "signals_today": len(rows),
        "by_strategy": {k: dict(v) for k, v in sorted(by_strategy.items())},
        "executed_today": sum(1 for r in rows if r[0].was_executed),
        "top_buy_signals": [
            {
                "symbol": sym,
                "strategy": strategy.name,
                "confidence": None if sig.id in private else sig.confidence,
                "price": sig.price,
                "executed": sig.was_executed,
                # The Brain's ideas are tried best score first, so who was turned away is the ranking too.
                "blocked_because": None
                if sig.id in private
                else (_refusal(sig.rejection_reason, owner) or "")[:160] or None,
            }
            for sig, strategy, sym in buys[:TOP_IDEAS]
        ],
        "last_scan_result": _last_scan(owner),
    }


def _trading_section(db: Session, day: date) -> dict[str, Any]:
    """Paper orders and positions opened or closed today. Counts and names only, never profit."""
    from swing_trade_ml.brokers import get_broker
    from swing_trade_ml.services.portfolio import open_positions_by_book

    lo, hi = _day_bounds(day)
    hidden = _private_strategy_ids(db)
    orders = [
        (o, sym)
        for o, sym in db.execute(
            select(Order, Instrument.tradingsymbol)
            .join(Instrument, Instrument.id == Order.instrument_id)
            .where(Order.placed_at >= lo, Order.placed_at < hi)
        ).all()
        if o.strategy_id not in hidden
    ]
    opened = [
        sym
        for p, sym in db.execute(
            select(Position, Instrument.tradingsymbol)
            .join(Instrument, Instrument.id == Position.instrument_id)
            .where(Position.entry_at >= lo, Position.entry_at < hi)
        ).all()
        if p.strategy_id not in hidden
    ]
    closed = [
        (sym, p.exit_reason)
        for p, sym in db.execute(
            select(Position, Instrument.tradingsymbol)
            .join(Instrument, Instrument.id == Position.instrument_id)
            .where(Position.exit_at >= lo, Position.exit_at < hi, Position.status == PositionStatus.CLOSED)
        ).all()
        if p.strategy_id not in hidden
    ]
    books = open_positions_by_book(db)
    return {
        "trading_mode": get_broker().mode,
        "orders_today": len(orders),
        "orders_by_status": dict(Counter(o.status for o, _ in orders)),
        "orders_by_side": dict(Counter(o.transaction_type for o, _ in orders)),
        "orders_failed": [
            {
                "symbol": s,
                "side": o.transaction_type,
                "status": o.status,
                "message": (o.status_message or "")[:160],
            }
            for o, s in orders
            if o.status in ("REJECTED", "CANCELLED")
        ],
        "positions_opened_today": sorted(opened),
        "positions_closed_today": [{"symbol": s, "exit_reason": r} for s, r in sorted(closed)],
        # The real book is never shown, not even as a count.
        "open_positions": {"bot": books["bot"], "testing": books["testing"]},
    }


def _now_utc() -> datetime:
    return datetime.now(UTC)


def _jobs_section(now: datetime | None = None) -> dict[str, Any]:
    from swing_trade_ml.services.job_overdue import NEVER_RAN, OVERDUE, job_on_time
    from swing_trade_ml.workers import heartbeat, job_runs
    from swing_trade_ml.workers.scheduler import list_jobs

    jobs = [j for j in list_jobs() if j.get("id")]
    triggers = {j["id"]: j.get("trigger") for j in jobs}
    runs, available = job_runs.read_runs()
    worker_alive = heartbeat.is_alive()
    now = now or _now_utc()
    problems, rows = [], []
    for jid in sorted(set(triggers) | set(runs), key=job_runs.order_key):
        run = runs.get(jid, {})
        verdict = job_on_time(
            triggers.get(jid), run, now=now, runs_available=available, worker_alive=worker_alive
        )
        row = {
            "id": jid,
            "last_finished_at": run.get("last_finished_at"),
            "last_status": run.get("last_status"),
            "last_error_kind": run.get("last_error_kind"),
            "last_missed_at": run.get("last_missed_at"),
            "running_since": run.get("running_since"),
            # A run that finished but did nothing (#404 JOB-07), and whether the job started when expected.
            "last_note": job_runs.safe_note(run.get("last_note")),
            "on_time_state": verdict["on_time_state"],
            "on_time_text": verdict["on_time_text"],
        }
        rows.append(row)
        failed = row["last_status"] not in OK_JOB_STATUSES or row["last_error_kind"]
        if failed or row["last_note"] or row["on_time_state"] in (OVERDUE, NEVER_RAN):
            problems.append(row)
    return {
        "worker_alive": worker_alive,
        "run_records_available": available,
        "job_count": len(rows),
        "jobs_needing_a_look": problems,
        "jobs": rows,
    }


def job_attention_lines(jobs: dict[str, Any]) -> list[str]:
    """One plain sentence per job that needs a look. Fixed wording from code: the job id, its status word and
    the fixed note a job leaves about itself (cut short); never an error message or text from a record body.
    A job whose state is only "unknown" (worker down, records unreadable) gets no line here: the digest says
    that once, for every job."""
    lines: list[str] = []
    for j in jobs.get("jobs_needing_a_look") or []:
        jid = j["id"]
        if j.get("last_status") not in OK_JOB_STATUSES or j.get("last_error_kind"):
            lines.append(f"Scheduled job {jid} last ended as {j.get('last_status')}.")
        if j.get("last_note"):
            why = str(j["last_note"]).removeprefix("Skipped:").strip()[:160]
            lines.append(f"Scheduled job {jid} ran but skipped its work: {why}")
        if j.get("on_time_state") == "overdue":
            lines.append(f"Scheduled job {jid} did not start when expected.")
        elif j.get("on_time_state") == "never_ran":
            lines.append(f"Scheduled job {jid} has no run recorded although one was due.")
    return lines


def _telegram_section() -> dict[str, Any]:
    """Urgent Telegram alerts that never got through (retries used up, or refused for good)."""
    from swing_trade_ml.notifications import failure_log

    rows = failure_log.needing_attention()
    keys = ("event", "state", "status", "reason", "attempts", "first_failed_at", "last_attempt_at")
    return {"undelivered_alerts": [{k: r.get(k) for k in keys} for r in rows]}


def _telegram_attention(section: dict[str, Any]) -> list[str]:
    lines = []
    for r in section.get("undelivered_alerts", []):
        how = "was refused for good" if r.get("state") == "permanent" else "was not delivered after retries"
        what = f"A Telegram alert ({r.get('event')}) {how}: {r.get('reason')}."
        lines.append(f"{what} Check the bot token and chat.")
    return lines


def _freshness_section(db: Session, now_ist: datetime) -> dict[str, Any]:
    latest_ts = db.execute(select(func.max(Candle.ts)).where(Candle.interval == "day")).scalar_one_or_none()
    latest = latest_ts.astimezone(IST).date() if latest_ts else None
    expected = market_session.previous_trading_day(now_ist.date())
    behind = None
    if latest is not None:
        behind = sum(
            1
            for i in range(1, max((expected - latest).days, 0) + 1)
            if market_session.is_trading_day(latest + timedelta(days=i))
        )
    return {
        "latest_daily_candle": latest.isoformat() if latest else None,
        "expected_latest_candle": expected.isoformat(),
        "stale": latest is None or latest < expected,
        "trading_days_behind": behind,
        "calendar_warning": market_session.calendar_warning(now_ist.date(), admin=True),
        # #259: every source judged at its own publication time: ok / expected_lag / stale / incomplete /
        # unavailable. An expected one-day lag is not a failure and adds no attention line.
        "sources": source_freshness.evaluate(db, now_ist),
    }


def _risk_section(db: Session) -> dict[str, Any]:
    from swing_trade_ml.brokers import get_broker
    from swing_trade_ml.services import risk
    from swing_trade_ml.services.limits import limits_for
    from swing_trade_ml.services.portfolio import portfolio_value_and_cash

    mode = get_broker().mode
    value, cash = portfolio_value_and_cash(db, mode)
    dd = risk.current_drawdown(db, mode, value)
    limit = limits_for(value).max_drawdown_pct
    return {
        "mode": mode,
        "portfolio_value": round(value, 2),
        "cash": round(cash, 2),
        "drawdown_pct": round(dd * 100, 2),
        "drawdown_limit_pct": round(limit * 100, 2),
        "new_entries_halted": dd >= limit,
    }


def _classify_disk(reading, warn_at: int) -> dict[str, Any]:
    from swing_trade_ml.services import server_health

    if not server_health.reading_is_plausible(reading):  # one rule for the digest and the daily check
        raise ValueError("implausible disk reading")
    total, used, free = reading
    pct = round(used / total * 100, 1)
    free_gb = round(free / 1024**3, 1)
    shown = {"used_pct": pct, "free_gb": free_gb, "total_gb": round(total / 1024**3, 1)}
    phrase = f"Server disk {pct:.1f}% full ({free_gb:.1f} GB free)."
    status = "warn" if pct >= warn_at else "ok"
    plain = f"{phrase} Free space before the next deploy." if status == "warn" else phrase
    return {"status": status, **shown, "warn_at_pct": warn_at, "plain": plain}


def _disk_section() -> dict[str, Any]:
    """How full the server disk is. A reading that fails or makes no sense is "unknown", never fine."""
    from swing_trade_ml.services import server_health

    warn_at = int(settings.OPS_DISK_WARN_PCT)
    try:
        return _classify_disk(server_health.disk_usage_reading(), warn_at)
    except Exception as exc:  # noqa: BLE001 - no error text or path may reach the digest
        log.warning("ops_digest.disk_unreadable", error_kind=type(exc).__name__)
        return {
            "status": "unknown",
            "used_pct": None,
            "free_gb": None,
            "total_gb": None,
            "warn_at_pct": warn_at,
            "plain": "Server disk use is unknown (it could not be read).",
        }


def _backup_section(now: datetime) -> dict[str, Any]:
    """D27: is the nightly backup running and the off-server copy recent? (services/backup_freshness.py)"""
    from swing_trade_ml.services import backup_freshness

    result = backup_freshness.evaluate(now)
    return {**result, "attention": backup_freshness.attention_line(result)}


def _safe(name: str, fn, *args) -> dict[str, Any]:
    try:
        return fn(*args)
    except Exception as exc:  # noqa: BLE001 - one broken section must not hide the rest
        log.warning("ops_digest.section_failed", section=name, error_kind=type(exc).__name__)
        return {"error": f"{name} could not be read ({type(exc).__name__})"}


def _nightly_interrupted(db: Session, now: datetime) -> str | None:
    """V2-M08-T07 G1: plain text when the latest closed session's scheduled nightly brain run was cut off.
    Read only; the run itself is not retried."""
    expected = market_session.last_closed_trading_day(now)
    why = nightly_interrupted.current(expected, finished_day=nightly_interrupted.finished_day(db), now=now)
    return nightly_interrupted.text(why, expected) if why else None


def build_digest(db: Session, now: datetime | None = None, *, owner: bool = False) -> dict[str, Any]:
    """`owner`: False (a service key, or a caller that does not say) leaves out the Brain's scores."""
    now = now or datetime.now(UTC)
    now_ist = now.astimezone(IST)
    day = now_ist.date()
    session = market_session.session(now_ist)
    brain = _safe("brain", _brain_section, db, day, owner)
    if "error" not in brain:
        interrupted = _safe("brain nightly", _nightly_interrupted, db, now)
        brain["nightly_interrupted"] = interrupted if isinstance(interrupted, str) else None
    jobs = _safe("scheduler", _jobs_section, now)
    fresh = _safe("data_freshness", _freshness_section, db, now_ist)
    risk_ = _safe("risk", _risk_section, db)
    telegram = _safe("telegram", _telegram_section)
    disk = _disk_section()
    backup = _safe("backup", _backup_section, now)

    attention: list[str] = []
    for section in (brain, jobs, fresh, risk_, telegram):
        if "error" in section:
            attention.append(section["error"])
    if brain.get("failed_runs_today"):
        attention.append(f"{brain['failed_runs_today']} brain run(s) failed today.")
    latest = brain.get("latest_run")
    if brain.get("nightly_interrupted"):
        attention.append(brain["nightly_interrupted"])
    any_run = latest or brain.get("newer_daytime_run")
    if any_run and not brain["finished_run_today"] and market_session.is_trading_day(day):
        attention.append("The brain's latest finished run is not from today.")
    if brain.get("only_other_book_ran") and market_session.is_trading_day(day):
        attention.append(f"The brain has no finished run in the {settings.TRADING_MODE} account.")
    if "error" not in jobs:
        if not jobs["worker_alive"]:
            attention.append("The background worker is not running.")
        if not jobs["run_records_available"]:
            # #781: without the records every job's status is None, which OK_JOB_STATUSES must keep
            # treating as fine (a job that has not run yet since the worker started), so say it here.
            attention.append(
                "The scheduled-job records could not be read (Redis is unreachable), "
                "so job results are unknown."
            )
        attention.extend(job_attention_lines(jobs))
    if fresh.get("stale"):
        attention.append("Market data is behind where it should be.")
    attention.extend(source_freshness.attention_lines(fresh.get("sources") or []))
    if risk_.get("new_entries_halted"):
        attention.append("The drawdown limit is reached: new entries are halted.")
    attention.extend(_telegram_attention(telegram))
    if disk["status"] == "warn":
        attention.append(disk["plain"])
    elif disk["status"] == "unknown":
        attention.append(f"{disk['plain']} Check free space before the next deploy.")
    if "error" in backup:
        attention.append(backup["error"])
    elif backup.get("attention"):
        attention.append(backup["attention"])

    return {
        "generated_at": _iso_ist(now),
        "date_ist": day.isoformat(),
        "all_clear": not attention,
        "needs_attention": attention,
        "market": {"state": session.state.value, "plain": session.plain},
        "trial_seal": {
            "active": trial_seal.active(),
            "note": "This digest never contains profit, loss, returns or outcomes of any idea or position.",
        },
        "brain": brain,
        "v1_scan": _safe("v1_scan", _v1_scan_section, db, day, owner),
        "trading_paper": _safe("trading_paper", _trading_section, db, day),
        "scheduler": jobs,
        "data_freshness": fresh,
        "risk": risk_,
        "telegram": telegram,
        "server_disk": disk,
        "backup": backup,
    }
