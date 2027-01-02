"""Health, readiness and system status."""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from fastapi import status as http_status
from sqlalchemy import func, select

from swing_trade_ml import __version__
from swing_trade_ml.api.deps import (
    DbSession,
    PlanAccessDep,
    Principal,
    PrincipalDep,
    require_auth,
    traded_stocks_hidden,
)
from swing_trade_ml.brokers import get_broker, kite_broker
from swing_trade_ml.core import bar_freshness, market_session
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import ModelStatus
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.db.models.session import BrokerSession
from swing_trade_ml.db.models.trading import Signal, Strategy
from swing_trade_ml.db.session import check_connection
from swing_trade_ml.ml.registry import get_active_model
from swing_trade_ml.schemas import HealthResponse, ReadinessResponse, SystemStatus
from swing_trade_ml.services import public_verdict
from swing_trade_ml.services.portfolio import open_positions_by_book
from swing_trade_ml.workers import heartbeat
from swing_trade_ml.workers.scheduler import list_jobs

router = APIRouter(tags=["system"])

IST = ZoneInfo("Asia/Kolkata")


# Auto-login fires at 06:10 IST; the missing-session nag starts at 06:15.
AUTO_LOGIN_GRACE = time(6, 15)


def _is_market_closed_day(d: date) -> bool:
    return not market_session.is_trading_day(d)


_next_trading_day = market_session.next_trading_day


def _plain_status(
    *,
    broker_authenticated: bool,
    scheduler_running: bool,
    latest_candle_date: date | None,
    last_scan_at: datetime | None,
    now_ist: datetime | None = None,
    calendar_warning: str | None = None,
) -> tuple[str, str]:
    """One plain-English sentence a non-technical user can act on, instead of
    three separate technical flags they'd have to interpret themselves."""
    now_ist = now_ist or datetime.now(IST)

    # Zerodha expires the token every morning, weekends included, but the
    # auto-login job only runs on trading days at 06:10. So on a weekend or
    # holiday (or a trading day before that job) "not logged in" is expected,
    # not something to act on — logging in then buys nothing.
    login_not_due = _is_market_closed_day(now_ist.date()) or now_ist.time() < AUTO_LOGIN_GRACE
    if not broker_authenticated and not login_not_due:
        return "warning", "Not logged into Zerodha today — log in below to keep prices and trading current."

    if not scheduler_running:
        return (
            "warning",
            "Background scheduler isn't running — automatic scans won't fire until it's restarted.",
        )

    # Which bar should be on file comes from the one freshness contract (#316/#353): a day's bar is awaited
    # after the close and only overdue at the next session's open, so 4 pm never assumes today's bar is in.
    fresh = bar_freshness.assess(latest_candle_date, now_ist)
    if fresh.status in (bar_freshness.BarStatus.STALE, bar_freshness.BarStatus.MISSING):
        seen = latest_candle_date.strftime("%d %b") if latest_candle_date else "never"
        return "warning", f"Market data hasn't updated since {seen} — may need a manual refresh."
    if fresh.status is bar_freshness.BarStatus.INCOMPLETE:
        return "warning", fresh.reason
    waiting = (
        f" The {fresh.expected_session:%d %b} closing prices have not arrived yet."
        if fresh.status is bar_freshness.BarStatus.AWAITING
        else ""
    )

    if calendar_warning:
        return "warning", calendar_warning

    scan_desc = last_scan_at.astimezone(IST).strftime("%d %b, %I:%M %p") if last_scan_at else "not yet today"
    if not broker_authenticated:
        if _is_market_closed_day(now_ist.date()):
            reopen = _next_trading_day(now_ist.date()).strftime("%a %d %b")
            when = f"Market is closed today. The bot will log into Zerodha by itself on {reopen} at 6:10 AM"
        else:
            when = "The bot logs into Zerodha by itself at 6:10 AM"
        return (
            "ok",
            f"{when} — nothing to do. Data current as of {latest_candle_date.strftime('%d %b')}, "
            f"last scan {scan_desc} IST.{waiting}",
        )
    return (
        "ok",
        f"All good — logged in, data current as of {latest_candle_date.strftime('%d %b')}, "
        f"last scan {scan_desc} IST.{waiting}",
    )


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """Liveness only — deliberately touches no dependency.

    A container orchestrator restarts on a failing liveness probe; making this
    depend on the database would turn a brief DB blip into a restart loop.
    """
    return HealthResponse(
        status="ok",
        app=settings.APP_NAME,
        environment=settings.ENVIRONMENT,
        version=__version__,
    )


@router.get("/ready", response_model=ReadinessResponse)
def ready(db: DbSession) -> ReadinessResponse:
    """Readiness — the database must be reachable to serve traffic.

    A missing Kite session is not a readiness failure: the dashboard, history
    and paper portfolio all work without one.
    """
    db_ok = check_connection()
    if db_ok:
        # This process never runs the worker's periodic session-check job,
        # so its cached is_authenticated flag can sit on a stale "true" for
        # hours after the token actually expired — refresh it every call
        # instead of trusting whatever it last happened to see.
        kite_broker.load_session(db)
    return ReadinessResponse(
        ready=db_ok,
        database=db_ok,
        broker_authenticated=kite_broker.is_authenticated,
        scheduler_running=heartbeat.is_alive(),
        trading_mode=get_broker().mode,
        live_trading_enabled=settings.is_live_trading,
    )


# open_positions_by_book lives in services.portfolio now (imported above); same behaviour.


def visible_books(principal: Principal, books: dict[str, int]) -> dict[str, int]:
    """The per-book counts this caller may see, by the same rule as `deps.book_for`.
    The real (My Holdings) count only for the real-account owner and the legacy API key;
    a tester only the shared testing book (the bot book is the owner's, issue #374)."""
    if principal.can_see_real_account:
        return dict(books)
    if principal.is_tester:
        return {"testing": books["testing"]}
    return {k: v for k, v in books.items() if k != "real"}


def scan_without_trades(scan: dict | None) -> dict | None:
    """The scan summary with nothing that tells how many of its ideas were bought or turned away. The notes on
    stocks with old prices say which of them are held, so only their number stays."""
    return scan and {**scan, "executed": None, "blocked": None, "skipped_stale": None}


def visible_scan(principal: Principal, scan: dict | None, *, hide_stocks: bool = False) -> dict | None:
    """The last scan summary this caller may see. The scan is the bot's, and each `blocked` entry quotes the
    risk layer's own sentence, which can carry the bot's position count, account value and cash. A caller who
    may not see the bot book (a tester) keeps which limit fired and how often, without the sentence. A service
    key reads neither while the bot's positions or trades are switched off (`hide_stocks`)."""
    if scan is None or principal.is_owner:
        return scan
    if hide_stocks:
        return scan_without_trades(scan)
    if "bot" in visible_books(principal, {"bot": 0, "testing": 0, "real": 0}):
        # The sentence for a pause holds what the owner typed: others read only that buying is paused.
        blocked = [
            {**item, "reason": public_verdict.PUBLIC_PAUSE_LINE} if item.get("rule") == "HALTED" else item
            for item in scan.get("blocked") or []
        ]
        return {**scan, "blocked": blocked} if blocked else scan
    redacted = dict(scan)
    if scan.get("blocked"):
        redacted["blocked"] = [{**item, "reason": None} for item in scan["blocked"]]
    return redacted


def _broker_connected(db: DbSession, principal: Principal) -> bool:
    """Is there a working broker session? Loading one tidies an expired one away, which is a write, so a
    read-only service key gets the stored answer instead."""
    if principal.service_scope is None:
        kite_broker.load_session(db)
        return kite_broker.is_authenticated
    newest = db.execute(
        select(BrokerSession.expires_at)
        .where(BrokerSession.broker == "zerodha", BrokerSession.is_active.is_(True))
        .order_by(BrokerSession.created_at.desc(), BrokerSession.id.desc())
        .limit(1)
    ).first()
    return newest is not None and (newest.expires_at is None or newest.expires_at > datetime.now(UTC))


def _build_status(db: DbSession, principal: Principal, *, hide_stocks: bool = False) -> SystemStatus:
    # Same staleness fix as ready() above — this process's kite_broker is
    # never touched by the worker's periodic check, so verify against the
    # database on every call rather than trusting an old in-memory flag.
    broker_connected = _broker_connected(db, principal)
    active_model = get_active_model(db)

    latest_candle_ts = db.execute(
        select(func.max(Candle.ts)).where(Candle.interval == "day")
    ).scalar_one_or_none()
    # Daily bars are stamped 00:00 IST, which comes back as 18:30 UTC the day
    # before — reading .date() in UTC would report every bar one day early.
    latest_candle_date = latest_candle_ts.astimezone(IST).date() if latest_candle_ts else None
    last_scan_at = db.execute(select(func.max(Signal.generated_at))).scalar_one_or_none()

    status_level, status_message = _plain_status(
        broker_authenticated=broker_connected,
        scheduler_running=heartbeat.is_alive(),
        latest_candle_date=latest_candle_date,
        last_scan_at=last_scan_at,
        calendar_warning=market_session.calendar_warning(),
    )

    books = {} if hide_stocks else visible_books(principal, open_positions_by_book(db))
    return SystemStatus(
        app=settings.APP_NAME,
        environment=settings.ENVIRONMENT,
        trading_mode=get_broker().mode,
        live_trading_enabled=settings.is_live_trading,
        brain_enabled=settings.BRAIN_ENABLED,
        paper_tester_enabled=settings.PAPER_TESTER_ENABLED,
        broker_authenticated=broker_connected,
        scheduler_running=heartbeat.is_alive(),
        scheduled_jobs=list_jobs(),
        telegram_enabled=settings.TELEGRAM_ENABLED,
        active_model=f"{active_model.name}:{active_model.version}" if active_model else None,
        active_models=sorted(
            f"{m.name}:{m.version}"
            for m in db.execute(select(MLModel).where(MLModel.status == ModelStatus.ACTIVE)).scalars()
        ),
        watchlist_size=int(
            db.execute(
                select(func.count(Instrument.id)).where(Instrument.is_watchlisted.is_(True))
            ).scalar_one()
        ),
        active_strategies=int(
            db.execute(select(func.count(Strategy.id)).where(Strategy.is_active.is_(True))).scalar_one()
        ),
        open_positions=books.get("bot"),  # absent (null) when the caller may not see the bot book
        open_positions_by_book=books,
        latest_candle_date=latest_candle_date,
        last_scan_at=last_scan_at,
        last_scan_result=visible_scan(principal, heartbeat.read_last_scan(), hide_stocks=hide_stocks),
        status_level=status_level,
        status_message=status_message,
    )


@router.get("/status", response_model=SystemStatus, dependencies=[Depends(require_auth)])
def status(db: DbSession, principal: PrincipalDep, access: PlanAccessDep) -> SystemStatus:
    """Authenticated, unlike /health and /ready above: this reports the
    portfolio's size, the job schedule and whether the broker is connected —
    an inventory of the account, not a liveness signal. The dashboard only
    ever asks for it once logged in (App.tsx gates the query on a token).
    Built per request for this caller and never cached: the book counts depend on who asks.
    """
    return _build_status(db, principal, hide_stocks=traded_stocks_hidden(principal, access))


@router.get("/config/trading-rules")
def trading_rules_now(principal: PrincipalDep) -> dict:
    """The trading-rule numbers, the trial's session count and the holiday list the screens show (#416).
    Read-only: it reads the versioned research config, the brain plan settings and the NSE calendar. Any
    signed-in caller may read it (every plan): the numbers are the app's public rules, no account data."""
    from swing_trade_ml.services import trading_rules

    # The research-only horizons (10 and 15 sessions) are served to the owner and the shared key only.
    return trading_rules.trading_rules(include_research=principal.is_owner)


@router.get("/market/session", dependencies=[Depends(require_auth)])
def market_session_now(db: DbSession) -> dict:
    """Is the market open right now, when it next opens and closes, and a
    plain line for the top bar (the app's one market clock)."""
    s = market_session.session()
    latest_candle_ts = db.execute(
        select(func.max(Candle.ts)).where(Candle.interval == "day")
    ).scalar_one_or_none()
    # Daily bars are stamped 00:00 IST (18:30 UTC the day before): convert before taking the date.
    latest_candle_date = latest_candle_ts.astimezone(IST).date() if latest_candle_ts else None
    return {
        "state": s.state.value,
        "plain": s.plain,
        "trading_day": s.trading_day,
        "opens_at": s.opens_at,
        "closes_at": s.closes_at,
        "next_open": s.next_open,
        "next_close": s.next_close,
        "last_closed_trading_day": s.last_closed_trading_day,
        # For the "prices are N days old" badge: today's IST date and the recent finished trading days.
        "today": s.now.date(),
        "recent_closed_trading_days": market_session.recent_closed_trading_days(s.now),
        "latest_candle_date": latest_candle_date,
        "calendar_warning": market_session.calendar_warning(s.now.date()),
        # The one freshness answer (core/bar_freshness.py): expected bar, latest bar on file, status, reason.
        "bar_freshness": bar_freshness.assess(latest_candle_date, s.now).to_dict(),
    }


@router.post("/refresh-data", response_model=SystemStatus, dependencies=[Depends(require_auth)])
def refresh_data(db: DbSession, principal: PrincipalDep) -> SystemStatus:
    """The self-service fix for a "market data hasn't updated" warning —
    fires the same ingest + predict jobs the 15:40 IST cron runs, on demand,
    instead of making the user wait for that time or ask someone to check.
    """
    kite_broker.load_session(db)  # this process's flag can be stale — see _build_status
    if not kite_broker.is_authenticated:
        raise HTTPException(
            http_status.HTTP_400_BAD_REQUEST,
            "Log into Zerodha first — refreshing data needs a live session to fetch candles.",
        )

    from swing_trade_ml.workers.jobs import job_daily_ingest, job_predict_watchlist

    job_daily_ingest()
    job_predict_watchlist()

    db.expire_all()  # this request's session cached the pre-refresh rows
    return _build_status(db, principal)
