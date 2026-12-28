"""Scheduled job bodies.

Each job owns its own session via `session_scope` and swallows its own
exceptions. A job that raises into APScheduler would be logged and dropped
silently; catching here means the failure reaches Telegram instead.

Times are IST — the exchange's timezone, and the only one in which "after
close" means anything.
"""

from __future__ import annotations

import collections
import contextlib
import sys
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import PositionStatus
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.safety import RiskEvent
from swing_trade_ml.db.models.trading import Position, Strategy
from swing_trade_ml.db.session import session_scope
from swing_trade_ml.ml.backup import backup_model_artifacts
from swing_trade_ml.notifications import alert_policy, notifier
from swing_trade_ml.services import (
    engine,
    held_read,
    ingest_report,
    ingestion,
    portfolio,
    scan_attempts,
    scan_gaps,
    scan_readiness,
)
from swing_trade_ml.services.groww import brain_review as groww_brain_review
from swing_trade_ml.services.groww import client as groww_client
from swing_trade_ml.services.groww import marks as groww_marks
from swing_trade_ml.services.groww import sync as groww_sync
from swing_trade_ml.services.groww.apply import groww_held_symbols
from swing_trade_ml.workers import heartbeat, job_runs, scan_claim

log = get_logger(__name__)

IST = ZoneInfo("Asia/Kolkata")


def job_heartbeat() -> None:
    """Proves the worker's scheduler is actually ticking, independent of
    market hours or trading days — see workers/heartbeat.py for why /status
    needs this instead of just checking the local scheduler.running flag.

    Also snapshots the real job list for the same reason — the API process's
    own scheduler.get_jobs() is always empty (see scheduler.list_jobs), so it
    reads this snapshot back instead.
    """
    heartbeat.touch()

    # Not `from swing_trade_ml.workers import scheduler` — workers/__init__.py
    # already re-exports the BackgroundScheduler *instance* under that same
    # name, which shadows the scheduler submodule and has no .list_jobs().
    from swing_trade_ml.workers import list_jobs

    heartbeat.write_jobs(list_jobs())


def _report_error(context: str, exc: Exception) -> None:
    log.error("job.failed", job=context, error=str(exc))
    job_runs.note_failure(exc)  # Admin > Jobs shows this run as failed; observe only, never raises
    notifier.send_sync(
        f"⚠️ <b>Job failed — {context}</b>\n\n<code>{str(exc)[:800]}</code>", "error"
    )


def _report_error_kind(context: str, exc: Exception) -> None:
    """Like _report_error, for price downloads (#357): a Kite error's message can quote the api_key or
    access token, so only its kind and plain reason are logged and sent, never the message."""
    reason = ingest_report.classify_error(exc)
    log.error("job.failed", job=context, error_kind=type(exc).__name__, reason=reason)
    job_runs.note_failure(exc)  # records the kind only
    why = ingest_report.REASON_TEXT[reason]
    notifier.send_sync(
        f"⚠️ <b>Job failed — {context}</b>\n\n{why[:1].upper()}{why[1:]}.\n"
        f"What to do: {ingest_report.next_step(reason)}",
        "error",
    )


# When the last "no Kite session" nag was sent, cleared once a session is
# loaded again (job_check_kite_login). A cooldown rather than a once-per-day
# latch: this login is a manual daily chore on this account (see
# KiteBroker.auto_login for why it cannot be automated), and a single message
# that arrives while the phone is face-down is a message that never lands.
_no_session_alert_at: datetime | None = None

#: How long to wait before repeating the nag. Short enough to still catch the
#: 09:15 open if the 06:15 one was missed, long enough not to read as spam.
_NO_SESSION_ALERT_COOLDOWN = timedelta(minutes=30)


def _alert_missing_session(db) -> None:
    """Nag that there is no Kite session. Deliberately NOT gated on holding
    open positions: without a session the scanner cannot price anything, so a
    flat account cannot take a new signal either — and "flat" is exactly when
    a missed login goes unnoticed until an entry silently fails.
    """
    global _no_session_alert_at
    now = datetime.now(IST)
    if _no_session_alert_at and now - _no_session_alert_at < _NO_SESSION_ALERT_COOLDOWN:
        return

    open_count = db.execute(
        select(func.count(Position.id)).where(Position.status == PositionStatus.OPEN)
    ).scalar_one()

    _no_session_alert_at = now
    log.warning("kite.session.missing", open_positions=open_count)

    from swing_trade_ml.brokers.kite import kite_broker

    if open_count:
        risk = (
            "prices are not being refreshed, which means stop-loss/target checks are "
            f"NOT running on your {open_count} open position(s) today, and new orders "
            "will fail."
        )
    else:
        risk = (
            "no prices are being refreshed, so today's scan cannot run and no new "
            "trade can be entered until you log in."
        )

    notifier.send_sync(
        f"🛑 <b>No active Kite session</b> — {risk} Tap to log in (this stays valid "
        f"until you use it):\n{kite_broker.login_url()}",
        "error",
    )


def job_nag_missing_session() -> None:
    """Chase the daily Kite login from before the open until the close.

    job_refresh_quotes also calls _alert_missing_session, but only while the
    market is open (09:15-15:30) — so the earliest it could ever warn was
    after the open, and only if a position was already held. Both gaps meant a
    missed login could go a whole day unreported. This runs on its own
    schedule from 06:15 IST so the reminder lands before the open, while there
    is still time to act on it.
    """
    try:
        from swing_trade_ml.brokers.kite import kite_broker

        with session_scope() as db:
            if not kite_broker.load_session(db):
                _alert_missing_session(db)
    except Exception as exc:  # noqa: BLE001
        _report_error("nag_missing_session", exc)


def job_kite_auto_login() -> None:
    """Unattended daily login, timed for ~10 minutes after Zerodha expires
    the previous day's token (~06:00 IST) and well before market open
    (09:15) — see KiteBroker.auto_login. Skips itself quietly if the
    credentials aren't configured, so this is opt-in by setting
    KITE_USER_ID/KITE_PASSWORD/KITE_TOTP_SECRET rather than required.

    A failure here still leaves the manual "Log in to Kite" button as a
    fallback for the day — that's why this reports through the normal
    _report_error path instead of anything more alarming.
    """
    from swing_trade_ml.brokers.kite import kite_broker

    if not (settings.KITE_USER_ID and settings.KITE_PASSWORD and settings.KITE_TOTP_SECRET):
        return

    try:
        with session_scope() as db:
            kite_broker.auto_login(db)
    except Exception as exc:  # noqa: BLE001
        _report_error("kite_auto_login", exc)


def job_process_account_deletions() -> None:
    """Daily: finish confirmed account deletions whose waiting period has ended
    (services/account_deletion.py). Does nothing while ACCOUNT_DELETION_ENABLED is off. It only touches
    the accounts of people who asked; never trading or market data."""
    from swing_trade_ml.core.config import settings

    if not settings.ACCOUNT_DELETION_ENABLED:
        return
    try:
        from swing_trade_ml.services import account_deletion

        with session_scope() as db:
            result = account_deletion.process_due(db)
        log.info("job.account_deletions", **result)
    except Exception as exc:  # noqa: BLE001 - retried tomorrow; nothing else depends on this
        log.error("job.account_deletions.failed", error=str(exc))
        job_runs.note_failure(exc)


def job_flush_alerts() -> None:
    """Send the informational Telegram messages held for quiet hours or the daily
    digest, once they are due (services/alert_settings.py, tracker ux3). Skips
    quietly while Telegram is off; a failure is logged and retried next run, never
    turned into another Telegram message (that would repeat every few minutes)."""
    if not notifier.enabled:
        return
    try:
        from swing_trade_ml.services import alert_settings

        with session_scope() as db:
            alert_settings.flush(db, datetime.now(UTC), notifier.deliver_sync)
    except Exception as exc:  # noqa: BLE001 - a held message stays held; nothing else depends on this
        log.error("job.flush_alerts.failed", error=str(exc))
        job_runs.note_failure(exc)


def job_server_watch() -> None:
    """Every five minutes, any hour: record the worker's and the server's memory, warn on Telegram when
    the server is short of it, and restart the worker at a quiet moment if it has grown too big
    (services/server_watch.py). Housekeeping only; it never touches trading. A failure is logged, never
    sent as a message (it would repeat every five minutes)."""
    try:
        from swing_trade_ml.services import server_watch

        server_watch.run_watch("worker")
    except Exception as exc:  # noqa: BLE001 - monitoring must never disturb anything else
        log.error("job.server_watch.failed", error=str(exc))
        job_runs.note_failure(exc)


def job_check_kite_login() -> None:
    """Always-on, any hour — confirms a completed Kite login over Telegram
    immediately, rather than only noticing it during market hours.

    This used to live inside job_refresh_quotes, which only runs 09:15-15:30
    — so logging in early (the actually-recommended time, to catch the whole
    session's price/stop-loss monitoring) never got a confirmation, only a
    login done mid-session did. That gap was the direct cause of a user
    completing a real login and having no way to tell it had worked short of
    asking. Session detection is cheap (see KiteBroker.load_session), so
    checking every minute all day costs nothing.
    """
    try:
        from swing_trade_ml.brokers.kite import kite_broker

        with session_scope() as db:
            prev_session_id = kite_broker.loaded_session_id
            session_ok = kite_broker.load_session(db)
            if session_ok and kite_broker.loaded_session_id != prev_session_id:
                global _no_session_alert_at
                _no_session_alert_at = None
                notifier.send_sync(
                    "🔑 Kite login successful — session is active.", "system", kind=alert_policy.APP_STATUS
                )
    except Exception as exc:  # noqa: BLE001
        _report_error("check_kite_login", exc)


def job_refresh_quotes() -> None:
    """Poll live prices during market hours and mark positions to market."""
    if not ingestion.is_market_open():
        return
    try:
        from swing_trade_ml.brokers.kite import kite_broker

        with session_scope() as db:
            session_ok = kite_broker.load_session(db)
            if not session_ok:
                _alert_missing_session(db)

            count = ingestion.refresh_quotes(db)
            if count:
                portfolio.mark_to_market(db)
    except Exception as exc:  # noqa: BLE001
        _report_error("refresh_quotes", exc)


def job_check_exits() -> None:
    """Enforce stops and targets intraday, not just at the daily scan.

    First, at any hour, sales that a restart cut off are finished: such a position is not checked otherwise.
    A failure there never stops the check itself, and everything about it is told after the check."""
    messages, failed = [], None
    try:
        from swing_trade_ml.services import unfinished_sales

        with session_scope() as db:
            messages = unfinished_sales.finish(db)
    except Exception as exc:  # noqa: BLE001
        failed = exc

    if ingestion.is_market_open():
        _check_exits()

    if failed is not None:
        _report_error("check_exits", failed)
    if messages:
        try:
            with session_scope() as db:
                unfinished_sales.tell(db, messages)
        except Exception as exc:  # noqa: BLE001
            _report_error("check_exits", exc)


def _check_exits() -> None:
    try:
        from swing_trade_ml.services.execution import check_exits

        with session_scope() as db:
            closed = check_exits(db)
            if closed:
                log.info("job.exits.closed", count=len(closed))
    except Exception as exc:  # noqa: BLE001
        _report_error("check_exits", exc)


def job_reconcile_orders() -> None:
    """Catch up any order still PENDING against its real broker status.

    Every live order starts PENDING — Kite's placement API confirms
    acceptance, not a fill — and nothing else finishes creating the
    Position/Trade it's blocking on until this checks back (see
    execution.reconcile_pending_orders for the full story). A no-op in paper
    mode. Runs on the same market-hours cadence as refresh_quotes/check_exits
    so a live fill is reflected within about a minute, not left pending
    indefinitely.
    """
    if not ingestion.is_market_open():
        return
    try:
        from swing_trade_ml.services.execution import reconcile_pending_orders

        with session_scope() as db:
            counts = reconcile_pending_orders(db)
            if counts["filled"] or counts["failed"]:
                log.info("job.reconcile.done", **counts)
    except Exception as exc:  # noqa: BLE001
        _report_error("reconcile_orders", exc)


def job_sync_real_holdings() -> None:
    """Drop tracked My Holdings rows for shares no longer in the Zerodha
    account, so the app stops alerting about stock that was sold by hand."""
    try:
        from swing_trade_ml.brokers.kite import kite_broker
        from swing_trade_ml.services.holdings_sync import (
            close_positions_no_longer_held,
            held_symbols,
        )
        from swing_trade_ml.services.portfolio import REAL_TRADING_STRATEGY_NAME

        with session_scope() as db:
            if not kite_broker.load_session(db):
                return
            strategy = db.execute(
                select(Strategy).where(Strategy.name == REAL_TRADING_STRATEGY_NAME)
            ).scalar_one_or_none()
            if strategy is None:
                return
            holdings = kite_broker.get_holdings(db)
            if not holdings:
                # A genuinely empty account and a failed call look identical
                # here, and closing the whole book on the second is not a
                # mistake worth risking.
                log.info("job.sync_real_holdings.skipped_empty")
                return
            closed = close_positions_no_longer_held(db, strategy, held_symbols(holdings))
            log.info("job.sync_real_holdings.done", closed=len(closed))
    except Exception as exc:  # noqa: BLE001
        _report_error("sync_real_holdings", exc)


def job_capture_fills() -> None:
    """Save today's real Zerodha trades. Kite forgets them after the day, and
    the buy/sell report has nothing else to read history from."""
    try:
        from swing_trade_ml.brokers.kite import kite_broker
        from swing_trade_ml.services.fills import capture_todays_fills

        with session_scope() as db:
            if not kite_broker.load_session(db):
                return
            result = capture_todays_fills(db)
            log.info("job.capture_fills.done", added=result.added, already=result.already_stored)
    except Exception as exc:  # noqa: BLE001
        _report_error("capture_fills", exc)


class MarketFeedError(RuntimeError):
    """One or more feeds in a market-feed run failed. Recorded as the run's failure (Admin > Jobs,
    the data freshness check), so a blocked feed never reads as one that ran and found nothing new (#917)."""

    @classmethod
    def from_errors(cls, errors: dict[str, str]) -> MarketFeedError:
        # Feed names only: an error message can carry a URL with a query string.
        return cls("feeds failed: " + ", ".join(sorted(errors)))


def job_daily_market_feeds(final: bool = False) -> None:
    """Save NSE's evening files: delivery %, bulk/block deals, FII/DII.

    NSE publishes them after the close, later than candles, so they have their
    own slot. The second (`final`) run is the alarm: it only speaks up if the
    latest trading day is still missing, because a quiet gap is how a feed
    goes stale without anyone noticing.
    """
    try:
        from swing_trade_ml.services import market_feeds

        with session_scope() as db:
            run = market_feeds.run_daily_feeds(db)
            log.info("job.market_feeds.done", added=run.added, errors=run.errors)
            # Detect only: NSE sent a different value for stored rows; the first stored value was kept.
            # Counts go on the last-run record, not in a note: a note means "skipped its work".
            job_runs.note_counts(run.revised)
            if sum(run.revised.values()):
                log.warning("job.market_feeds.revised", revised=run.revised)
            if not final:
                history = market_feeds.backfill_history_step(db)
                log.info("job.market_feeds.history", **history)
            if run.errors:
                job_runs.note_failure(MarketFeedError.from_errors(run.errors))
            problems = [f"{name}: {err[:200]}" for name, err in run.errors.items()]
            if final:
                expected = market_feeds.latest_expected_delivery_day(datetime.now(IST).date())
                if expected not in market_feeds.stored_delivery_dates(db, expected):
                    problems.append(f"no delivery data yet for {expected:%d %b}")
            if problems and (final or run.errors):
                notifier.send_sync(
                    "⚠️ <b>Market data feed problem</b>\n\n" + "\n".join(problems), "error"
                )
    except Exception as exc:  # noqa: BLE001
        _report_error("daily_market_feeds", exc)


def job_company_filings() -> None:
    """Save what each tracked company has filed (announcements, shareholding) for the Company and news
    tab. Display only. A rejected filing is logged by the service; a failed download is reported."""
    try:
        from swing_trade_ml.services import company_filings

        with session_scope() as db:
            for symbol in company_filings.COMPANY_SYMBOLS:
                result = company_filings.refresh_company(db, symbol)
                log.info(
                    "job.company_filings.done",
                    symbol=symbol,
                    announcements=result.announcements_added,
                    shareholding=result.shareholding_added,
                    rejected=len(result.rejected),
                )
    except Exception as exc:  # noqa: BLE001
        _report_error("company_filings", exc)


def job_daily_market_feeds_final() -> None:
    job_daily_market_feeds(final=True)


def job_daily_ingest() -> None:
    """Top up daily candles after the close, before the scan runs.

    Also tops up the benchmark index used for relative-strength/regime ML
    features — it needs to be current before predict_watchlist/signal_scan
    fire right after this job — and any strategy running its own,
    deliberately unwatchlisted symbol list (e.g. ml_swing_midcap,
    ml_swing_smallcap), which backfill_watchlist() above never touches.

    Then writes the day's price-download report (#357, services/ingest_report.py): which stocks the
    scan would score still lack the session's candle, and why. A few queries; never raises.

    A failing step (the benchmark, the sector indices, the snapshot...) is logged and the job carries
    on, so the report is always written after the stock downloads; the first failure is then sent to
    Telegram by its kind and plain reason only, never its message (it can quote credentials).
    """
    try:
        with session_scope() as db:
            target = scan_readiness.target_session(_now_ist())
            had_before = _ingest_report_safely(
                "had_before", lambda: ingest_report.symbols_with_session_candle(db, target)
            )
            failures: dict[str, str] = _FailureKinds()  # symbol -> reason, for the report
            step_errors: list[tuple[str, Exception]] = []

            def step(name: str, fn: Any) -> None:
                try:
                    fn()
                except Exception as exc:  # noqa: BLE001
                    log.error(
                        "job.ingest.step_failed",
                        step=name,
                        error_kind=type(exc).__name__,
                        reason=ingest_report.classify_error(exc),
                    )
                    step_errors.append((name, exc))
                    if isinstance(exc, SQLAlchemyError):
                        # A failed statement leaves the session unusable until it is rolled back.
                        # Candles already downloaded were committed per stock (_upsert_candles).
                        with contextlib.suppress(Exception):
                            db.rollback()

            def stocks() -> None:
                results = ingestion.backfill_watchlist(
                    db, interval="day", incremental=True, failures=failures
                )
                log.info("job.ingest.done", symbols=len(results), bars=sum(results.values()))

            def benchmark_index() -> None:
                index_bars = ingestion.backfill_index(db, interval="day")
                log.info("job.ingest.index_done", bars=index_bars)

            def context_indices() -> None:
                context_results = ingestion.backfill_context_indices(db, interval="day")
                log.info(
                    "job.ingest.context_indices_done",
                    symbols=len(context_results),
                    bars=sum(context_results.values()),
                )

            def index_cache() -> None:
                # load_index_candles() (and the sector/VIX/breadth loaders beside
                # it) cache their full history in memory
                # for the life of the process (see market_context.py) — cheap for
                # the many per-symbol lookups a scan does, but it means the fresh
                # bar just ingested above stays invisible to predict_watchlist/
                # signal_scan/the regime endpoint until something clears it. That
                # "something" never existed before this line — clear_cache() was
                # defined but never called anywhere in the codebase.
                from swing_trade_ml.ml.market_context import clear_cache as clear_index_cache

                clear_index_cache()

            def strategy_symbols() -> None:
                # Every strategy's own symbol list, minus whatever the watchlist
                # backfill above already covered — pooled and de-duplicated so two
                # strategies sharing a symbol don't cost a second Kite call for
                # the same bar. Generic over how many such strategies exist,
                # rather than naming each one here.
                extra_symbols = ingest_report.strategy_only_symbols(db)

                if extra_symbols:
                    extra_results = ingestion.backfill_symbols(
                        db, sorted(extra_symbols), interval="day", failures=failures
                    )
                    log.info(
                        "job.ingest.extra_done",
                        symbols=len(extra_results),
                        bars=sum(extra_results.values()),
                    )

            def groww_held() -> None:
                # Display-only prices for Groww holdings; never part of the scan or this report.
                watchlisted = set(
                    db.execute(
                        select(Instrument.tradingsymbol).where(Instrument.is_watchlisted.is_(True))
                    ).scalars()
                )
                _ingest_groww_held(db, watchlisted | ingest_report.strategy_only_symbols(db))

            def watchlist_snapshot() -> None:
                from swing_trade_ml.services.watchlist_snapshots import record_watchlist_snapshot

                record_watchlist_snapshot(db)
                db.commit()

            for fn in (stocks, benchmark_index, context_indices, index_cache, strategy_symbols,
                       groww_held, watchlist_snapshot):
                step(fn.__name__, fn)

            # A stock download that crashed as a whole collected no per-stock reason: the stocks it
            # left without the candle get the crash's reason instead of "not published".
            crashed = [exc for name, exc in step_errors if name in ("stocks", "strategy_symbols")]
            report = _write_ingest_report(
                db,
                target=target,
                trigger="daily_ingest",
                failures=failures,
                had_before=had_before,
                missing_reason=ingest_report.classify_error(crashed[0]) if crashed else "not_published",
            )
            if not crashed:  # a crashed stock step is already recorded below, by its own kind
                _note_ingest_failed(report, failures)
        if step_errors:
            name, exc = step_errors[0]
            _report_error_kind(f"daily_ingest ({name})", exc)
    except Exception as exc:  # noqa: BLE001
        _report_error_kind("daily_ingest", exc)


class _FailureKinds(dict):
    """The `failures` dict ingestion fills (symbol -> reason), that also keeps each error's class name.

    ingestion sets an entry from inside its `except` block, so the live exception is the cause; only
    its class name is kept (a Kite error's message can quote credentials)."""

    def __init__(self) -> None:
        super().__init__()
        self.kinds: dict[str, str] = {}

    def __setitem__(self, symbol: str, reason: str) -> None:
        super().__setitem__(symbol, reason)
        exc = sys.exc_info()[1]
        self.kinds[symbol] = type(exc).__name__ if exc is not None else reason


def _note_ingest_failed(report: dict[str, Any] | None, failures: dict[str, str]) -> None:
    """#992: show the daily_ingest run as failed in Admin > Jobs when no stock could be downloaded.

    Failed only if the run had stocks to download (some stock is still missing), none succeeded
    (fetched == 0), no stock was already up to date (current == 0), and at least one missing stock
    failed with a real download error (listed in `failures`). Other missing stocks that are only
    "not published yet" do not stop it. Publication delays alone, an already up-to-date run and any
    partial success stay ok. Records the most common error kind only, never the message; never raises.
    """
    try:
        if not report or report["fetched"] or report["current"] or not report["failed"]:
            return
        errored = [f["symbol"] for f in report["failed"] if f["symbol"] in failures]
        if not errored:
            return
        kinds = getattr(failures, "kinds", {})
        counts = collections.Counter(kinds.get(sym, "UnknownError") for sym in errored)
        kind = counts.most_common(1)[0][0]
        log.error("job.ingest.no_stock_downloaded", error_kind=kind, stocks=len(errored))
        job_runs.note_failure(type(kind, (Exception,), {})())
    except Exception as exc:  # noqa: BLE001
        log.error("job.ingest.status_failed", error_kind=type(exc).__name__)


# ------------------------------------------------------------ the day's price-download report (#357) --

# Scan states after which the session's scan outcome is known (run_daily_scan).
_SCAN_FINISHED = ("partial", "complete", "gave_up", "interrupted")


def _ingest_report_safely(step: str, fn: Any) -> Any:
    """Run one report step; a report problem is logged and never stops a download or a scan."""
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001
        log.error("job.ingest.report_failed", step=step, error_kind=type(exc).__name__)
        return None


def _write_ingest_report(
    db: Session,
    *,
    target: date,
    trigger: str,
    failures: dict[str, str],
    had_before: set[str] | None = None,
    missing_reason: str = "not_published",
) -> dict[str, Any] | None:
    def write() -> dict[str, Any]:
        report = ingest_report.build_report(
            db,
            target=target,
            now=_now_ist(),
            trigger=trigger,
            previous=heartbeat.read_last_ingest(),
            failures=failures,
            had_before=had_before,
            missing_reason=missing_reason,
        )
        heartbeat.write_last_ingest(report)
        return report

    report = _ingest_report_safely(trigger, write)
    if report is not None:
        log.info(
            "job.ingest.report",
            trigger=trigger,
            target_session=report["target_session"],
            eligible=report["eligible_count"],
            fetched=report["fetched"],
            current=report["current"],
            failed=len(report["failed"]),
            reasons=sorted({f["reason"] for f in report["failed"]}),
            attempts=report["attempts"],
        )
    return report


def retry_ingest(now: datetime | None = None) -> str:
    """Inside the scan's retry window, re-download only what today's report says is still missing.

    Only the eligible stocks listed in the report's `failed`, plus the benchmark index if it lacks the
    session's candle; then the report is rewritten (trigger "retry"). Today's session only, from the scan
    time until the deadline, and only after the 15:40 ingest wrote today's report. Holds the scan claim
    so candles never change under a running scan; if a scan holds it, this round is skipped. Adds
    candles only: it never re-runs the scan for these stocks. Returns what happened; never raises.
    Off unless INGEST_RETRY_DOWNLOAD_ENABLED (owner decision: it can let a waiting scan run later).
    """
    if not settings.INGEST_RETRY_DOWNLOAD_ENABLED:
        return "disabled"
    now = (now or _now_ist()).astimezone(IST)
    target = scan_readiness.target_session(now)
    opens, deadline = _scan_window(target)
    if target != now.date() or not opens <= now < deadline:
        return "outside_window"
    try:
        if (heartbeat.read_last_ingest() or {}).get("target_session") != target.isoformat():
            return "no_report"  # the 15:40 ingest has not finished today; nothing to retry yet
        with session_scope() as db, scan_claim.claim(db) as claimed:
            if not claimed:
                log.info("job.ingest.retry_busy", target_session=target.isoformat())
                return "busy"
            report = heartbeat.read_last_ingest() or {}
            symbols = sorted({f["symbol"] for f in report.get("failed") or []})
            bench_missing = not ingest_report.benchmark_has_session_candle(db, target)
            if not symbols and not bench_missing:
                return "nothing_failed"
            failures: dict[str, str] = {}
            if symbols:
                ingestion.backfill_symbols(db, symbols, interval="day", incremental=True, failures=failures)
            if bench_missing:
                try:  # a failed index top-up must still let the report be rewritten
                    ingestion.backfill_index(db, interval="day")
                except Exception as exc:  # noqa: BLE001
                    log.error("job.ingest.retry_index_failed", error_kind=type(exc).__name__)
                # The index history is cached in memory; see job_daily_ingest.
                from swing_trade_ml.ml.market_context import clear_cache as clear_index_cache

                clear_index_cache()
            _write_ingest_report(db, target=target, trigger="retry", failures=failures)
            return "retried"
    except Exception as exc:  # noqa: BLE001 — a failed re-download must not stop the scan retry
        log.error("job.ingest.retry_failed", error_kind=type(exc).__name__)
        return "error"


def _pending_ingest_alert(db: Session, target: date) -> dict[str, Any] | None:
    """Today's report if the session's one missing-data alert is still owed, else None (nothing is
    missing, or it was already delivered). Callers hold the scan claim from this read until
    _mark_ingest_alert_sent, so two paths never both send it.

    #755: the list is checked again against the candles just before sending. A stock whose price
    came in after the report was written (a later retry or a manual backfill) is left out. If none
    is still missing, an empty dict is returned: falsy, so nothing is sent, but callers can tell it
    from "already delivered"."""

    def pending() -> dict[str, Any] | None:
        report = heartbeat.read_last_ingest() or {}
        if (
            report.get("target_session") != target.isoformat()
            or not report.get("failed")
            or report.get("alert_sent_at")
        ):
            return None
        have = ingest_report.symbols_with_session_candle(db, target)
        still_missing = [f for f in report["failed"] if f.get("symbol") not in have]
        return {**report, "failed": still_missing} if still_missing else {}

    return _ingest_report_safely("alert", pending)


def _mark_ingest_alert_sent(target: date) -> None:
    """Record the alert as sent. Called only after Telegram confirmed delivery: a failed send leaves
    `alert_sent_at` empty, so the next retry tick tries again."""

    def mark() -> None:
        report = heartbeat.read_last_ingest() or {}
        if report.get("target_session") == target.isoformat():
            heartbeat.write_last_ingest({**report, "alert_sent_at": _now_ist().isoformat()})

    _ingest_report_safely("alert_sent", mark)


def ingest_alert(now: datetime | None = None) -> str:
    """After the retry window: one alert naming the stocks still missing the session's candle.

    Delivered at most once per session, and only once the scan's outcome is known: if the scan gave up,
    its own alert carried the list (_daily_scan_once) and this one stays silent, unless that send was
    not delivered. A send Telegram did not deliver is tried again on the next tick. job_scan_retry
    runs it after the scan at every tick, so the order is fixed. Never raises.
    """
    now = (now or _now_ist()).astimezone(IST)
    target = scan_readiness.target_session(now)
    if target != now.date() or now < _scan_window(target)[1]:
        return "not_yet"
    try:
        report = heartbeat.read_last_ingest() or {}
        if report.get("target_session") != target.isoformat() or not report.get("failed"):
            return "nothing_missing"
        if report.get("alert_sent_at"):
            return "already_sent"
        with session_scope() as db, scan_claim.claim(db) as claimed:
            if not claimed:
                return "busy"
            scan = heartbeat.read_last_scan() or {}
            if scan.get("target_session") != target.isoformat() or scan.get("status") not in _SCAN_FINISHED:
                return "waiting_for_scan"  # its give-up alert will carry the list instead
            report = _pending_ingest_alert(db, target)
            if report is None:
                return "already_sent"
            if not report:
                return "nothing_missing"  # #755: every listed stock got its price after the report
            log.warning(
                "job.ingest.missing_alert", target_session=target.isoformat(), failed=len(report["failed"])
            )
            if not notifier.send_sync(ingest_report.alert_message(report), "error"):
                log.warning("job.ingest.alert_not_delivered", target_session=target.isoformat())
                return "not_delivered"  # alert_sent_at stays empty: the next retry tick tries again
            _mark_ingest_alert_sent(target)
        return "sent"
    except Exception as exc:  # noqa: BLE001
        log.error("job.ingest.alert_failed", error_kind=type(exc).__name__)
        return "error"


def _ingest_groww_held(db, already: set[str]) -> None:
    """Daily candles for stocks the owner holds in Groww, as unwatchlisted symbols (like strategy
    lists): they get Kite prices for the Groww Tracker without entering any scan or trade list.
    `is_watchlisted` is never touched. Its own try/except: a failure here never blocks the ingest."""
    try:
        symbols = sorted(set(groww_held_symbols(db)) - already)
        if symbols:
            # NSE only: Groww holdings are matched to their NSE stock, never a BSE listing of the same symbol.
            results = ingestion.backfill_symbols(db, symbols, interval="day", exchange="NSE")
            log.info("job.ingest.groww_held_done", symbols=len(results), bars=sum(results.values()))
    except Exception as exc:  # noqa: BLE001 - display-only prices; the rest of the ingest goes on
        log.warning("job.ingest.groww_held_failed", error=type(exc).__name__)
        # Clear a failed transaction so the snapshot below still runs. Candles written above are
        # already saved: ingestion commits after every stock.
        with contextlib.suppress(Exception):
            db.rollback()


def _kind_only(exc: BaseException) -> Exception:
    """A stand-in for `exc` that keeps its class name and drops its text, so a failure report (log, alert and
    the Admin jobs page, which shows the class name) says what kind of failure it was and nothing else."""
    kind = type(exc).__name__
    return type(kind, (Exception,), {})(kind)


def job_groww_sync() -> None:
    """15:35 IST weekdays: read the owner's Groww holdings into the Groww Tracker.

    Display/tracking only (no order is placed or changed). Skipped when Groww is not configured or
    the owner account (first name in REAL_ACCOUNT_USERS) is not found."""
    if not groww_client.is_configured():
        log.info("job.groww_sync.skipped", reason="not_configured")
        return
    try:
        with session_scope() as db:
            user_id = groww_sync.owner_user_id(db)
            if user_id is None:
                log.warning("job.groww_sync.skipped", reason="owner_not_found")
                return
            sync = groww_sync.run_sync(db, user_id=user_id, trigger="scheduled")
            log.info("job.groww_sync.done", status=getattr(sync, "status", None))
    except groww_sync.SyncAlreadyRunning:
        log.info("job.groww_sync.skipped", reason="already_running")
    except Exception as exc:  # noqa: BLE001
        # Only the kind of failure goes out: the text of a Groww error can carry account details.
        _report_error("groww_sync", _kind_only(exc))


def job_groww_brain_review() -> None:
    """16:05 IST weekdays: the Brain's holdings check on the owner's Groww holdings (#388 phase 2).

    Display only: stored apart from every Brain run table, never an order, alert or row change.
    Skipped when Groww is not configured or the owner account is not found."""
    if not groww_client.is_configured():
        log.info("job.groww_brain_review.skipped", reason="not_configured")
        return
    try:
        with session_scope() as db:
            user_id = groww_sync.owner_user_id(db)
            if user_id is None:
                log.warning("job.groww_brain_review.skipped", reason="owner_not_found")
                return
            written = groww_brain_review.review_holdings(db, user_id)
            log.info("job.groww_brain_review.done", rows=written)
            # #630: after the review, so each day's mark carries that day's Brain word.
            marks = groww_marks.record_daily_marks(db, user_id)
            log.info("job.groww_daily_marks.done", rows=marks)
    except Exception as exc:  # noqa: BLE001
        _report_error("groww_brain_review", _kind_only(exc))


def _blocked_entries(db, since: datetime) -> list[dict[str, Any]]:
    """Which limits refused this scan's entries, commonest first.

    check_entry already writes a RiskEvent per rejection carrying a
    plain-English reason, but nothing ever read them back — so a scan that
    found buys and took none reported `executed: 0` and no more, and the cause
    stayed invisible until someone went looking in the database. One row per
    rule, with a representative reason to quote.
    """
    rows = db.execute(
        select(RiskEvent.rule, func.count(RiskEvent.id), func.min(RiskEvent.reason))
        .where(RiskEvent.ts >= since)
        .group_by(RiskEvent.rule)
        .order_by(func.count(RiskEvent.id).desc())
    ).all()
    return [{"rule": rule, "count": int(count), "reason": reason} for rule, count, reason in rows]


def _blocked_entries_message(blocked: list[dict[str, Any]]) -> str:
    """The alert for a scan that produced candidates and bought nothing.

    Quotes check_entry's own sentences rather than restating the rules here:
    they are already written for someone who does not read code, and a second
    copy would drift from the one the risk layer actually applied.
    """
    total = sum(item["count"] for item in blocked)
    lines = [
        f"🚫 <b>No buys today</b> — {total} candidate(s) passed the strategy "
        "but were refused by your safety limits.",
        "",
    ]
    for item in blocked[:3]:
        lines.append(f"• <b>{item['count']} of them:</b> {item['reason']}")
    if len(blocked) > 3:
        lines.append(f"• …and {len(blocked) - 3} other limit(s)")
    return "\n".join(lines)


def job_signal_scan() -> None:
    """The main daily scan (15:45 IST by default).

    Runs after the close so every strategy sees a completed daily bar. Scanning
    intraday would evaluate a half-formed candle and produce signals that
    disappear by 15:30. See run_daily_scan for waiting, retries and recovery.
    """
    run_daily_scan("scheduled")


def job_scan_retry() -> None:
    """Every few minutes after the scan time until the deadline: scan a session still waiting for prices.

    #357: first re-download the prices today's ingest report still lists as missing, so the retry can
    use them; after the deadline, send the one missing-data alert once the scan's outcome is known.
    """
    now = _now_ist()
    retry_ingest(now)
    run_daily_scan("retry", now=now)
    ingest_alert(now)


def job_scan_recovery() -> None:
    """Once, shortly after the worker starts: scan a session the worker missed while it was down."""
    run_daily_scan("recovery")


_COUNT_KEYS = (
    "strategies_run",
    "instruments_evaluated",
    "signals_generated",
    "buys",
    "exits",
    "executed",
    "errors",
)


def _zero_counts() -> dict[str, Any]:
    # The status page reads these on every record, so records without a scan carry zeros, not gaps.
    return {**dict.fromkeys(_COUNT_KEYS, 0), "blocked": []}


def run_daily_scan(trigger: str, now: datetime | None = None) -> str:
    """Scan the target session at most once, whoever asks (#316). Returns what happened, for logs and tests.

    - The session's candles missing: record `waiting`, scan nothing (no signals or orders from yesterday's
      bar). Retries re-check until the deadline (17:00 IST by default), then `gave_up` with one alert.
    - Retries and the start-up recovery act only on today's session, between the scan time and the
      deadline. After the deadline an unscanned session is closed as `gave_up` (one alert); it is never
      scanned late. Later recovery slots are an owner decision.
    - One run at a time (workers/scan_claim.py). A finished session (`partial`/`complete`) is never scanned
      again. A record left at `running` with no one holding the claim means a scan was cut off part-way:
      it is marked `interrupted` with one alert and not re-run, because re-running could duplicate the
      signals it already wrote.
    """
    return _run_daily_scan(trigger, now)[0]


@dataclass(frozen=True)
class ManualScan:
    """What a scan started by hand did: the outcome, the engine's result when it ran, why not otherwise."""

    outcome: str
    result: engine.ScanResult | None = None
    message: str = ""  # plain English, when the scan did not run

    @property
    def ran(self) -> bool:
        return self.result is not None


def run_manual_scan(now: datetime | None = None) -> ManualScan:
    """A whole-session scan started by hand (API "scan all", CLI `scan`). It may start before the
    scan window opens; after the deadline (17:00 IST by default) it gives the session up instead of scanning
    late (owner decision O7, #316).

    It goes the same way as the scheduled scan: same claim, same wait for the session's prices, at most
    once per session, `running` marked before the strategies run, and the held jobs run afterwards.
    """
    now = (now or _now_ist()).astimezone(IST)
    outcome, result = _run_daily_scan("manual", now)
    if result is not None:
        return ManualScan(outcome, result)
    return ManualScan(outcome, None, _manual_refusal(outcome, scan_readiness.target_session(now), now))


def _prices_label(target: date, now: datetime) -> str:
    return "today's prices" if target == now.date() else f"the {target:%d %b} prices"


def _manual_refusal(outcome: str, target: date, now: datetime) -> str:
    when = f"{target:%d %b}"
    reason = (heartbeat.read_last_scan() or {}).get("waiting_reason") or ""
    if outcome == "already_done":
        return "Today's scan already ran" if target == now.date() else f"The scan for {when} already ran"
    if outcome == "waiting":
        return f"Waiting for {_prices_label(target, now)}: {reason}"
    if outcome == "busy":
        return "Another scan is running"
    if outcome == "interrupted":
        return f"The scan for {when} stopped part-way; it is not re-run automatically"
    if outcome == "gave_up":
        return f"The scan for {when} was given up" + (f" ({reason})" if reason else "")
    if outcome == "error":
        return "The scan failed part-way; it is not re-run automatically. The error was sent as an alert"
    return f"The scan did not run ({outcome})"


def run_manual_strategy_scan(
    db: Session, strategy: Strategy, interval: str = "day", now: datetime | None = None
) -> ManualScan:
    """Run one strategy by hand (how a strategy is tested), under the scan's safeguards.

    It takes the scan claim (never alongside another scan) and waits for the session's prices. An ACTIVE
    strategy is always refused: the daily scan scores it, so a run by hand before that scan would be
    duplicated by it, and one after would duplicate it. An inactive strategy may be run once prices are
    in. The session's scan record is not touched. A ValueError from the engine (e.g. the wrong mode) is
    raised to the caller.
    """
    now = (now or _now_ist()).astimezone(IST)
    with scan_claim.claim(db) as claimed:
        if not claimed:
            return ManualScan("busy", None, "Another scan is running")
        readiness = scan_readiness.check(db, now)
        if not readiness.ready:
            label = _prices_label(readiness.target_session, now)
            return ManualScan("waiting", None, f"Waiting for {label}: {readiness.reason}")
        if strategy.is_active:
            return ManualScan(
                "active",
                None,
                "Active strategies are scanned by the daily scan; use Scan all, "
                "or pause this strategy to test it",
            )
        result = engine.run_strategy(db, strategy, interval)
        log.info("job.scan.manual_strategy", strategy=strategy.name, signals=result.signals_generated)
        return ManualScan(readiness.status, result)


def _run_daily_scan(trigger: str, now: datetime | None) -> tuple[str, engine.ScanResult | None]:
    now = (now or _now_ist()).astimezone(IST)
    attempt: dict[str, Any] = {}  # what the attempt knows about itself, for the permanent record if it fails
    try:
        outcome, result = _daily_scan_once(trigger, now, attempt)
    except Exception as exc:  # noqa: BLE001
        _report_error("signal_scan", exc)
        _record_scan_error(trigger, now, attempt, exc)
        return "error", None
    # Also on `already_done`: after a restart that came between the scan finishing and its held jobs
    # running, the start-up recovery and the retries pick those jobs up (only `deferred` ones).
    if outcome in ("partial", "complete", "gave_up", "interrupted", "already_done"):
        _run_held_followups()
    return outcome, result


def _record_scan_error(trigger: str, now: datetime, attempt: dict[str, Any], exc: Exception) -> None:
    """Permanent record of a failed attempt (V2-M01-T03 S3). The class name only, never the message."""
    try:
        with session_scope() as db:
            scan_attempts.record_safely(
                db,
                **{
                    "target_session": scan_readiness.target_session(now),
                    "triggered_by": trigger,
                    "started_at": now,
                    **attempt,
                },
                state="error",
                error_kind=type(exc).__name__,
            )
    except Exception as failed:  # noqa: BLE001
        log.warning("job.scan.attempt_record_failed", error_kind=type(failed).__name__)


def _now_ist() -> datetime:
    return datetime.now(IST)


def _scan_window(target: date) -> tuple[datetime, datetime]:
    """When the session's scan may start, and the deadline after which it is given up."""
    opens = datetime.combine(
        target, time(settings.SIGNAL_SCAN_CRON_HOUR, settings.SIGNAL_SCAN_CRON_MINUTE), tzinfo=IST
    )
    deadline = datetime.combine(
        target, time(settings.SCAN_RETRY_DEADLINE_HOUR, settings.SCAN_RETRY_DEADLINE_MINUTE), tzinfo=IST
    )
    # A scan time configured after the deadline must still get its run.
    return opens, max(deadline, opens + timedelta(minutes=30))


def _legacy_scan_done(previous: dict, opens: datetime) -> bool:
    """A record written before #316 has no session marker. If it was written at or after this session's scan
    time, that scan already ran under the old code: count it as done so the first recovery after a deploy
    never scans the same session twice."""
    if not previous or "target_session" in previous or not previous.get("ts"):
        return False
    try:
        written = datetime.fromisoformat(previous["ts"])
    except (TypeError, ValueError):
        return False
    if written.tzinfo is None:
        written = written.replace(tzinfo=IST)
    return written >= opens


def _daily_scan_once(
    trigger: str, now: datetime, attempt: dict[str, Any]
) -> tuple[str, engine.ScanResult | None]:
    """Returns the outcome, and the engine's result when the strategies ran."""
    target = scan_readiness.target_session(now)
    opens, deadline = _scan_window(target)
    # The 15:45 job and a scan started by hand may start before the window; retries and recovery only in it.
    if trigger not in ("scheduled", "manual") and (target != now.date() or now < opens):
        return "outside_window", None

    with session_scope() as db, scan_claim.claim(db) as claimed:
        if not claimed:
            log.info("job.scan.busy", trigger=trigger, target_session=target.isoformat())
            return "busy", None

        previous = heartbeat.read_last_scan() or {}
        same_session = previous.get("target_session") == target.isoformat()
        status = previous.get("status") if same_session else None
        attempts = int(previous.get("attempts") or 0) + 1 if same_session else 1
        # Jobs held until this session's scan finishes (run_followup); kept across every rewrite.
        followups = dict(previous.get("followups") or {}) if same_session else {}
        when = f"{target:%d %b}"

        if status in ("partial", "complete") or _legacy_scan_done(previous, opens):
            return "already_done", None
        if status in ("interrupted", "gave_up"):
            return status, None
        if status == "running":
            heartbeat.write_last_scan({**previous, "status": "interrupted", "ts": _now_ist().isoformat()})
            # About the attempt that was cut off, so its trigger and number; the settings are today's copy.
            scan_attempts.record_safely(
                db,
                target_session=target,
                triggered_by=previous.get("trigger") or trigger,
                attempt_no=previous.get("attempts"),
                state="interrupted",
                inputs=scan_attempts.snapshot_inputs_safely(db),
            )
            log.error("job.scan.interrupted", target_session=target.isoformat())
            notifier.send_sync(
                f"⚠️ The {when} daily scan stopped part-way (the worker restarted or the scan failed). "
                "It was not re-run automatically, so no signal is duplicated. Check the scan before the "
                "next market open.",
                "error",
            )
            return "interrupted", None

        # From here this call is an attempt: each state it reaches gets a permanent row (V2-M01-T03 S3).
        attempt.update(target_session=target, triggered_by=trigger, attempt_no=attempts, started_at=now)
        readiness = scan_readiness.check(db, now)
        attempt["prices_ready"] = readiness.ready
        base = {
            "ts": _now_ist().isoformat(),
            "trigger": trigger,
            "attempts": attempts,
            **_zero_counts(),
            **readiness.record(),
            "prices_ready": readiness.ready,
            "followups": followups,
            **({"prediction": previous["prediction"]} if same_session and previous.get("prediction") else {}),
        }
        if now >= deadline:
            reason = readiness.reason or f"the scan did not run by {deadline:%H:%M} IST"
            heartbeat.write_last_scan({**base, "status": "gave_up", "waiting_reason": reason})
            scan_attempts.record_safely(
                db,
                **attempt,
                state="gave_up",
                waiting_reason=reason,
                inputs=scan_attempts.snapshot_inputs_safely(db),
            )
            log.error("job.scan.gave_up", target_session=target.isoformat(), reason=reason)
            headline = (
                f"⚠️ The {when} daily scan did not run"
                if readiness.ready
                else f"⚠️ No daily scan for {when}: prices did not arrive by {deadline:%H:%M} IST"
            )
            message = f"{headline} ({reason}). No buys or sells were made from old prices."
            # #357: one alert about missing prices per session. If the ingest alert has not gone yet,
            # this one carries its list of stocks; if it has, the list is not repeated. The give-up
            # alert is sent either way; the list counts as sent only if Telegram delivered it, else
            # ingest_alert sends it on the next tick (the scan is final by then).
            missing = _pending_ingest_alert(db, target)
            if missing:
                message += "\n\n" + "\n".join(ingest_report.alert_lines(missing))
            if notifier.send_sync(message, "error") and missing:
                _mark_ingest_alert_sent(target)
            return "gave_up", None
        if not readiness.ready:
            log.warning(
                "job.scan.waiting",
                target_session=target.isoformat(),
                reason=readiness.reason,
                missing=readiness.missing[:20],
                attempts=attempts,
            )
            heartbeat.write_last_scan(base)
            scan_attempts.record_safely(
                db,
                **attempt,
                state="waiting",
                waiting_reason=readiness.reason,
                inputs=scan_attempts.snapshot_inputs_safely(db),
            )
            return "waiting", None

        # Marked before the strategies run: if this process dies mid-scan, the next run sees
        # `running` with no claim held and reports it instead of scanning a second time.
        heartbeat.write_last_scan({**base, "status": "running"})
        attempt["inputs"] = scan_attempts.snapshot_inputs_safely(db)  # as they are before the strategies run
        scan_attempts.record_safely(db, **attempt, state="running")
        return readiness.status, _scan_session(db, readiness, base, attempt)


# ---------------------------------------------------------------- jobs that follow the scan (#316) --

# In the order they are run when the scan finishes late: the brain (and the brain strategy it chains),
# its health check, then the end-of-day summary.
FOLLOWUPS = ("brain_nightly", "brain_daily_check", "daily_summary")
FOLLOWUP_BODIES: dict[str, Any] = {
    "brain_nightly": lambda: _run_brain_job("nightly"),
    "brain_daily_check": lambda: _brain_daily_check_body(),
    "daily_summary": lambda: _daily_summary_body(),
}
FOLLOWUP_WAIT_SECONDS = 1800.0  # how long a due job waits for a scan in progress
FOLLOWUP_POLL_SECONDS = 5.0


def run_followup(name: str) -> str:
    """Run a job that uses the day's scan only once that scan is finished. Returns what happened.

    - No session today (weekend, holiday): runs, as before.
    - Scan finished (partial/complete): runs now. Normal days take this path.
    - Scan not finished yet: held ("deferred"); run_daily_scan runs it the moment the scan finishes.
    - Scan given up or cut off, or its deadline passed: the reports still run; the brain runs only if the
      day's prices were in, otherwise it is skipped for the day (it would read the same missing prices).
    - Each job runs at most once per session ("already").
    """
    now = _now_ist()
    target = scan_readiness.target_session(now)
    body = FOLLOWUP_BODIES[name]
    if target != now.date():
        body()
        return "ran"
    decision = _decide_followup(name, target, now)
    if decision != "run":
        return decision
    try:
        body()
    finally:
        _set_followup(name, target, "done")
    return "ran"


def _decide_followup(name: str, target: date, now: datetime) -> str:
    with session_scope() as db, scan_claim.claim(
        db, wait_seconds=FOLLOWUP_WAIT_SECONDS, poll_seconds=FOLLOWUP_POLL_SECONDS
    ) as claimed:
        if not claimed:
            log.error("job.followup.timeout", job=name, target_session=target.isoformat())
            return "timeout"
        record = heartbeat.read_last_scan() or {}
        if record.get("target_session") != target.isoformat():
            # Due before any scan of this session (e.g. the worker restarted): start the session's record.
            record = {
                "ts": now.isoformat(),
                **_zero_counts(),
                "status": "not_started",
                "target_session": target.isoformat(),
                "attempts": 0,
            }
        followups = dict(record.get("followups") or {})
        state = followups.get(name)
        if state in ("running", "done", "skipped"):
            return "already"
        status = record.get("status")
        if status in ("partial", "complete"):
            new = "running"
        elif status in ("gave_up", "interrupted") or now >= _scan_window(target)[1]:
            new = "skipped" if name == "brain_nightly" and not record.get("prices_ready") else "running"
        else:
            new = "deferred"
        if not (state == new == "deferred"):
            followups[name] = new
            heartbeat.write_last_scan({**record, "followups": followups})
        log.info("job.followup", job=name, decision=new, scan_status=status)
        return "run" if new == "running" else new


def _set_followup(name: str, target: date, state: str) -> None:
    with session_scope() as db, scan_claim.claim(
        db, wait_seconds=FOLLOWUP_WAIT_SECONDS, poll_seconds=FOLLOWUP_POLL_SECONDS
    ) as claimed:
        record = heartbeat.read_last_scan() or {}
        if not claimed or record.get("target_session") != target.isoformat():
            log.warning("job.followup.not_recorded", job=name, state=state)
            return
        heartbeat.write_last_scan({**record, "followups": {**(record.get("followups") or {}), name: state}})


def _run_held_followups() -> None:
    """After the scan finishes (or is given up), run the jobs that were held for it, in order.

    Only `deferred` jobs run. One left at `running` was cut off part-way and may already have written
    brain ideas or sent the digest, so it is left alone rather than repeated."""
    for name in FOLLOWUPS:
        record = heartbeat.read_last_scan() or {}
        if (record.get("followups") or {}).get(name) == "deferred":
            try:
                run_followup(name)
            except Exception as exc:  # noqa: BLE001 — one job must not stop the next
                _report_error(f"held {name}", exc)


def _scan_session(
    db: Session,
    readiness: scan_readiness.Readiness,
    base: dict[str, Any],
    attempt: dict[str, Any] | None = None,
) -> engine.ScanResult:
    started = datetime.now(IST)
    result = engine.run_all_active(db, interval="day")
    # Testing positions belong to a strategy that is never scanned, so their daily
    # score is taken here, after the scan. Display only, and it never raises. Kept
    # out of services/engine.py, which is frozen for the forward trial.
    held_read.score_tester_positions(db)
    # Same for stocks followed in the Groww Tracker (they are not in any strategy's list).
    held_read.score_tracked_stocks(db)
    log.info(
        "job.scan.done",
        strategies=result.strategies_run,
        signals=result.signals_generated,
        executed=result.executed,
    )
    blocked = _blocked_entries(db, started)
    heartbeat.write_last_scan(
        {
            "ts": datetime.now(IST).isoformat(),
            "strategies_run": result.strategies_run,
            "instruments_evaluated": result.instruments_evaluated,
            "signals_generated": result.signals_generated,
            "buys": result.buys,
            "exits": result.exits,
            "executed": result.executed,
            "errors": len(result.errors),
            "skipped_stale": list(getattr(result, "skipped", []))[:50],
            "skipped_stale_count": len(getattr(result, "skipped", [])),
            "blocked": blocked,
            **readiness.record(),
            "trigger": base["trigger"],
            "attempts": base["attempts"],
            "prices_ready": True,
            "followups": base["followups"],
            **({"prediction": base["prediction"]} if base.get("prediction") else {}),
        }
    )

    # V2-M01-T03 S3: the attempt's permanent end row, beside the scan file. Never raises.
    if attempt:
        scan_attempts.record_safely(db, **attempt, state=readiness.status, result=result)

    # V2-M01-T03 S2: after ALL trading work and the scan record, write the "not scored, and why"
    # evidence for the session (add-only, forward-only, own savepoint). It never stops or changes the scan.
    try:
        scan_gaps.record_unscored_safely(db, readiness.target_session)
    except Exception as exc:  # noqa: BLE001
        log.warning("job.scan.gap_evidence_failed", error_kind=type(exc).__name__)

    # Gated on a refusal actually being recorded, not on
    # `buys and not executed`: a full book re-signals BUY on stocks it
    # already holds every single day, and those are routine scan
    # outcomes rather than limits biting. Alerting on them would nag
    # daily and train the alert to be ignored — which is what has to
    # hold for this to still be read on the day it matters.
    if blocked and not result.executed:
        log.warning("job.scan.no_entries", rules=[b["rule"] for b in blocked])
        notifier.send_sync(_blocked_entries_message(blocked), "error")

    if result.errors:
        notifier.send_sync(
            f"⚠️ Scan finished with {len(result.errors)} error(s):\n"
            + "\n".join(f"• {e}" for e in result.errors[:10]),
            "error",
        )
    return result


def job_predict_watchlist() -> None:
    """Persist a prediction for every watchlisted symbol against today's close.

    This is what turns "prediction accuracy" from a number you get only by
    remembering to click Refresh on the Recommendations page into an actual
    history: every scored symbol lands in `predictions`, and
    evaluate_pending_predictions() later backfills whether each one panned
    out. Runs after daily_ingest so it sees the same completed bar the signal
    scan does.

    Pinned to "swing_classifier" explicitly — the watchlist is the large-cap
    universe, so it must always be scored by the large-cap model, not
    whichever model name was activated most recently across every strategy
    (mid-cap, small-cap, ...). Passing None here silently shadowed the
    large-cap model with mid-cap's from Aug 12 until this was caught.
    """
    try:
        _predict_watchlist_now()
    except Exception as exc:  # noqa: BLE001
        _report_error("predict_watchlist", exc)


def _predict_watchlist_now() -> tuple[int, list[str]]:
    """Score the watchlist now. Returns (stocks scored, stale/missing skips). Idempotent per bar."""
    from swing_trade_ml.services import watchlist_prediction

    with session_scope() as db:
        skipped: list[str] = []
        results = watchlist_prediction.predict_watchlist_fresh(
            db, model_name="swing_classifier", interval="day", persist=True, skipped=skipped
        )
        log.info("job.predict.done", scored=len(results), skipped=len(skipped), skipped_reasons=skipped[:20])
    return len(results), skipped


# The prediction is due at 15:42 IST (scheduler); retries use the scan's cadence and deadline (#316 part B).
PREDICT_OPENS = time(15, 42)


def job_predict_scheduled() -> None:
    """15:42 IST: predict the session's watchlist if its candles are in, else wait for a retry."""
    _guarded_prediction("scheduled")


def job_predict_retry() -> None:
    """Every few minutes until the scan deadline: predict a session whose candles were late."""
    _guarded_prediction("retry")


def _guarded_prediction(trigger: str) -> None:
    try:
        run_watchlist_prediction(trigger)
    except Exception as exc:  # noqa: BLE001
        _report_error("predict_watchlist", exc)


def run_watchlist_prediction(trigger: str, now: datetime | None = None) -> str:
    """Predict the target session's watchlist at most once, and only on the session's candles (#316 part B).

    - Outside a trading session's window (weekend, holiday, before 15:42, a past session): nothing.
    - Candles not in: `waiting`; the next retry re-checks. At the scan's deadline: `gave_up` is recorded
      (the scan itself raises the one alert) and no prediction is made on stale bars.
    - Once run, the session is `complete` or `partial` (some stocks had no bar, named in the record) and
      is never predicted again. Predictions are also upserted per (model, stock, bar), so even a crash
      between scoring and recording cannot duplicate a row.
    - Kept in the scan record under `prediction`; no orders or signals are touched.
    """
    now = (now or _now_ist()).astimezone(IST)
    target = scan_readiness.target_session(now)
    opens = datetime.combine(target, PREDICT_OPENS, tzinfo=IST)
    deadline = _scan_window(target)[1]
    if target != now.date() or now < opens:
        return "outside_window"

    with session_scope() as db, scan_claim.claim(db, wait_seconds=30.0, poll_seconds=2.0) as claimed:
        if not claimed:
            return "busy"  # the scan is running; the next retry tick tries again
        record = _session_record(target, now)
        state = record.get("prediction") or {}
        if state.get("status") in ("partial", "complete", "gave_up"):
            return "already_done" if state["status"] != "gave_up" else "gave_up"
        readiness = scan_readiness.check(db, now)
        if not readiness.ready:
            if now < deadline:
                return "waiting"
            reason = readiness.reason or "prices did not arrive"
            _write_prediction(record, {"status": "gave_up", "reason": reason, "ts": now.isoformat()})
            log.error("job.predict.gave_up", target_session=target.isoformat(), reason=reason)
            return "gave_up"

    scored, skipped = _predict_watchlist_now()
    with session_scope() as db, scan_claim.claim(
        db, wait_seconds=FOLLOWUP_WAIT_SECONDS, poll_seconds=FOLLOWUP_POLL_SECONDS
    ) as claimed:
        record = _session_record(target, now)
        _write_prediction(
            record,
            {
                "status": readiness.status,
                "ts": now.isoformat(),
                "trigger": trigger,
                "scored": scored,
                "skipped_stale_count": len(skipped),
                "skipped_stale": skipped[:20],
                **{
                    k: v
                    for k, v in readiness.record().items()
                    if k.endswith("_count") or k == "missing_symbols"
                },
            },
        )
        if not claimed:
            log.warning("job.predict.recorded_without_claim", target_session=target.isoformat())
    return readiness.status


def _session_record(target: date, now: datetime) -> dict[str, Any]:
    """This session's scan record, or a fresh one (status `not_started`) the scan will pick up."""
    record = heartbeat.read_last_scan() or {}
    if record.get("target_session") == target.isoformat():
        return dict(record)
    return {
        "ts": now.isoformat(),
        **_zero_counts(),
        "status": "not_started",
        "target_session": target.isoformat(),
        "attempts": 0,
    }


def _write_prediction(record: dict[str, Any], prediction: dict[str, Any]) -> None:
    heartbeat.write_last_scan({**record, "prediction": prediction})


def job_backup_freshness() -> None:
    """D27: alert (once per condition per day) when the nightly database backup did not run or its
    off-server copy is overdue. Reads the backup record only; never makes a backup. A no-op until
    BACKUP_STATUS_DIR is set."""
    try:
        from swing_trade_ml.services import backup_freshness

        if not settings.BACKUP_STATUS_DIR:
            return
        result = backup_freshness.evaluate()
        log.info("jobs.backup_freshness", status=result["status"])
        backup_freshness.alert_if_needed(result=result)
    except Exception as exc:  # noqa: BLE001 - a failed check must not stop the scheduler
        log.error("jobs.backup_freshness.failed", error=str(exc))
        job_runs.note_failure(exc)


BACKUP_SKIPPED_NOTE = job_runs.BACKUP_SKIPPED_NOTE  # one fixed sentence, listed in job_runs.KNOWN_NOTES


def job_backup_models() -> None:
    """Copy every trained artifact to the configured backup directory.

    A no-op until MODEL_BACKUP_DIR is set; Admin > Jobs then shows the run as
    skipped (job_runs.note_detail), and a crash shows as failed, not OK (#404).
    An artifact that has already gone missing is alerted rather than logged
    quietly: the MLModel row survives the loss of its file, so nothing else in
    the system would notice until a scan tried to score with it.
    """
    try:
        with session_scope() as db:
            result = backup_model_artifacts(db)
    except Exception as exc:  # noqa: BLE001 - a failed backup must not stop the scheduler
        log.error("jobs.backup_models.failed", error=str(exc))
        job_runs.note_failure(exc)  # Admin > Jobs shows this run as failed; observe only, never raises
        return

    if not result.get("enabled", True):
        job_runs.note_detail(BACKUP_SKIPPED_NOTE)

    if result.get("missing"):
        notifier.send_sync(
            "\u26a0\ufe0f Model artifacts missing\n\n"
            + "\n".join(f"\u2022 {m}" for m in result["missing"])
            + "\n\nThese are registered but their files are gone. "
            "Retrain or restore before promoting anything."
        )


def job_daily_summary() -> None:
    """16:00 IST: the end-of-day digest, once the day's scan is finished (run_followup, #316)."""
    run_followup("daily_summary")


def _daily_summary_body() -> None:
    """Snapshot the equity curve and push the end-of-day Telegram digest."""
    try:
        with session_scope() as db:
            portfolio.mark_to_market(db)
            portfolio.take_snapshot(db)
            stats = portfolio.performance_stats(db)
            post_exit_watch = portfolio.recent_post_exit_watch(db, stats["mode"])

        import asyncio

        asyncio.run(notifier.notify_daily_summary(stats, stats["mode"], post_exit_watch))
    except Exception as exc:  # noqa: BLE001
        _report_error("daily_summary", exc)


def job_evaluate_predictions() -> None:
    """Backfill outcomes on predictions whose horizon has elapsed."""
    try:
        from swing_trade_ml.ml.predict import evaluate_pending_predictions

        with session_scope() as db:
            evaluate_pending_predictions(db)
    except Exception as exc:  # noqa: BLE001
        _report_error("evaluate_predictions", exc)


def job_evaluate_signals() -> None:
    """Backfill outcomes on signals whose stop/target/horizon has resolved."""
    try:
        from swing_trade_ml.ml.predict import evaluate_pending_signals

        with session_scope() as db:
            evaluate_pending_signals(db)
    except Exception as exc:  # noqa: BLE001
        _report_error("evaluate_signals", exc)


def job_sync_mutual_fund_navs() -> None:
    """Daily AMFI NAV pull for every tracked mutual fund scheme."""
    try:
        from swing_trade_ml.services.finance import mutual_funds

        with session_scope() as db:
            mutual_funds.sync_nav_snapshot(db)
    except Exception as exc:  # noqa: BLE001
        _report_error("sync_mutual_fund_navs", exc)


def _record_experiment_failure(error: str) -> None:
    """A failed scorer run is written on its own, so it stays visible although its transaction rolled back."""
    from swing_trade_ml.db.base import utcnow
    from swing_trade_ml.db.models.experiments import ExperimentJobRun

    with session_scope() as db:
        db.add(ExperimentJobRun(status="failed", finished_at=utcnow(), error=error[:2000]))


def job_score_experiments() -> None:
    """Weekdays, evening: score the 5- and 30-day research picks from today's candles
    (services/experiments/scorer.py). Research only: it reads candles and writes its own tables, never orders,
    positions or the brain. Never raises into the worker; a failure is recorded and reported."""
    from swing_trade_ml.services.experiments import scorer

    try:
        with session_scope() as db:
            result = scorer.run(db, now=datetime.now(IST))
        log.info("job.experiments.done", status=result.status, scored=result.scored, flagged=result.flagged)
    except Exception as exc:  # noqa: BLE001
        with contextlib.suppress(Exception):
            _record_experiment_failure(str(exc))
        with contextlib.suppress(Exception):
            _report_error("score_experiments", exc)


def job_sync_instruments() -> None:
    """Weekly refresh of the instrument master.

    Kite reassigns instrument tokens on corporate actions; a stale token makes
    historical requests fail for that symbol until this runs.
    """
    try:
        with session_scope() as db:
            count = ingestion.sync_instruments(db)
            ingestion.set_watchlist(db, settings.watchlist)
            log.info("job.instruments.synced", count=count)
    except Exception as exc:  # noqa: BLE001
        _report_error("sync_instruments", exc)


# How long a scheduled run waits for a run of the same kind already in
# progress (a queued "Run the brain now"). The nightly run waits it out — it
# must still happen after the day's data — the 15-minute holdings check skips.
BRAIN_LOCK_WAIT_SECONDS = {"nightly": 20 * 60, "intraday": 0}


def _run_brain_job(kind: str) -> None:
    """A failed brain run is logged and reported, never raised: the brain is
    advisory and must not disturb version 1's jobs. After a nightly run the
    brain strategy (M18) turns its ideas into version 1 signals. Holds the
    same single-flight lock as queued runs (brain/queue.py), so the two never
    overlap."""
    from swing_trade_ml.brain import queue as brain_queue
    from swing_trade_ml.brain import service as brain_service

    if kind == "nightly":
        _record_strategy_symbols()
    try:
        with brain_queue.run_lock(kind, settings.TRADING_MODE, BRAIN_LOCK_WAIT_SECONDS.get(kind, 0)):
            _run_brain_now(brain_service, kind)
    except brain_queue.RunBusyError as exc:
        if BRAIN_LOCK_WAIT_SECONDS.get(kind, 0):
            _report_error(f"brain {kind} run", exc)
        else:
            log.info("job.brain.skipped_busy", kind=kind)
        return
    except _BrainRunFailedError:
        return
    if kind == "nightly":
        try:
            with session_scope() as db:
                from swing_trade_ml.services.watchlist_snapshots import record_watchlist_snapshot

                record_watchlist_snapshot(db)
                db.commit()
        except Exception as exc:  # noqa: BLE001
            _report_error("brain nightly watchlist snapshot", exc)
        job_brain_strategy()


def _record_strategy_symbols() -> None:
    """The day's strategy symbol lists, kept so a later replay does not use newer ones (V2-M01-T07 S3).
    A failure is reported and swallowed: it must never stop the nightly run."""
    try:
        from swing_trade_ml.services import strategy_symbol_snapshots

        with session_scope() as db:
            strategy_symbol_snapshots.record_strategy_symbols(db)
    except Exception as exc:  # noqa: BLE001
        _report_error("brain nightly strategy symbol record", exc)


class _BrainRunFailedError(Exception):
    """Already reported; stop before the follow-up jobs."""


def _run_brain_now(brain_service, kind: str) -> None:
    try:
        with session_scope() as db:
            _, run_id = brain_service.run_brain(db, kind=kind, book=settings.TRADING_MODE)
            log.info("job.brain.done", kind=kind, run_id=run_id)
            if settings.BRAIN_ALERTS_ENABLED:
                from swing_trade_ml.brain.alerts import service as brain_alerts

                brain_alerts.send(db, run_id)
            # Day-by-day strength score for brain-owned positions; never raises.
            from swing_trade_ml.services import brain_position_score

            brain_position_score.after_run(db, run_id)
    except Exception as exc:
        _report_error(f"brain {kind} run", exc)
        raise _BrainRunFailedError from exc


def job_brain_run_queue() -> None:
    """Every few seconds: run the oldest queued brain run (a "Run the brain
    now" from the app). Never raised."""
    from swing_trade_ml.brain import queue as brain_queue

    try:
        with session_scope() as db:
            run_id = brain_queue.process_next(db)
            if run_id:
                log.info("job.brain.queue.ran", run_id=run_id)
    except Exception as exc:  # noqa: BLE001
        _report_error("brain queued run", exc)


def job_brain_strategy() -> None:
    """M18: record today's brain ideas as the brain strategy's signals, scored
    like version 1's. The scan path never orders for it. Never raised."""
    from swing_trade_ml.services.brain_golive import shadow

    try:
        with session_scope() as db:
            result = shadow.run_brain_strategy(db)
            log.info(
                "job.brain.strategy.done",
                signals=result.signals_generated,
                buys=result.buys,
                errors=len(result.errors),
            )
            _warn_if_no_ideas_counted(db)
    except Exception as exc:  # noqa: BLE001
        _report_error("brain strategy scan", exc)


def _warn_if_no_ideas_counted(db) -> None:
    """One Telegram line when the brain ran but no idea reached the practice counter.
    The 4-9 Oct 2026 failure stayed silent for six days; this makes it a same-day message."""
    from swing_trade_ml.services.brain_golive import idea_watch

    try:
        result = idea_watch.check(db, datetime.now(UTC).astimezone(idea_watch.IST).date())
        if not result["ok"]:
            log.warning("job.brain.no_ideas_counted", detail=result["detail"])
            notifier.send_sync("Brain check: " + result["detail"])
    except Exception as exc:  # noqa: BLE001 - a watch must never break the scan
        log.warning("job.brain.idea_watch_failed", error=str(exc))


def job_brain_approvals_open() -> None:
    """M18: at the market open, buy the brain ideas the owner approved while
    the market was closed — only after every check runs again. Never raised."""
    from swing_trade_ml.services.brain_golive import approvals

    try:
        with session_scope() as db:
            bought = approvals.execute_waiting(db)
            log.info("job.brain.approvals_open.done", ordered=len(bought))
    except Exception as exc:  # noqa: BLE001
        _report_error("brain approvals at the open", exc)


def job_brain_nightly() -> None:
    """15:50 IST: the brain's nightly run, once the day's scan is finished (run_followup, #316)."""
    run_followup("brain_nightly")


def job_brain_intraday() -> None:
    """Holdings only; skipped outside 09:30-15:15 so the first and last
    quarter-hours, when prices are least settled, are left alone."""
    now = datetime.now(IST)
    if not ((now.hour, now.minute) >= (9, 30) and (now.hour, now.minute) <= (15, 15)):
        return
    _run_brain_job("intraday")


def _m09_is_off(db) -> bool:
    """Whether the owner has switched M09 (the learning loop) off — resolved
    the same way `service._sync_episodes` decides whether to run its own
    after-run jobs: the stored mode, or the manifest's own default."""
    from swing_trade_ml.brain import service as brain_service
    from swing_trade_ml.brain.module import REGISTRY, Mode, resolve_mode

    modes = brain_service.load_modes(db)
    cls = REGISTRY.get("M09")
    return cls is not None and resolve_mode(cls.manifest, modes.get("M09")) is Mode.OFF


def job_brain_learn() -> None:
    """Weekly: score every idea whose outcome is now known, build the
    learning report, and record any proposal the evidence supports — never
    raised, like every other brain job (advisory, must not disturb v1).
    The learning is skipped while the owner has switched M09 off; the
    per-horizon records are graded afterwards either way (#536)."""
    from swing_trade_ml.brain.modules.m09_learn.learn import run_learning

    try:
        with session_scope() as db:
            if _m09_is_off(db):
                log.info("job.brain.learn.skipped", reason="M09 is off")
            else:
                report = run_learning(db)
                db.commit()
                n_new = len(report["new_proposals"])
                log.info("job.brain.learn.done", n_scored=report["n_scored"], new_proposals=n_new)
    except Exception as exc:  # noqa: BLE001
        _report_error("brain_learn", exc)
    _grade_horizon_records()


def _grade_horizon_records() -> None:
    """#697 L3: grade the finished per-horizon (5/10/15-day) records. #536: in its own session and its own
    try, so a 5-day result is graded whether M09 is off or the 15-day learning failed. Records outcomes
    only; changes no decision. None (nothing done) while BRAIN_MULTI_HORIZON is off."""
    from swing_trade_ml.brain import horizon_outcomes

    try:
        with session_scope() as db:
            graded = horizon_outcomes.grade_if_enabled(db, datetime.now(IST))
            if graded is not None:
                db.commit()
                log.info("job.brain.learn.horizons_graded", graded=graded)
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "job.brain.learn.horizons_not_graded",
            error_kind=type(exc).__name__,
            message="Finished 5, 10 and 15-day results could not be graded this week; they stay ungraded "
            "until the next run.",
        )
        # The owner is told as for any failed job: Admin > Jobs shows a failed run (_report_error records it
        # through job_runs.note_failure) and a Telegram alert is sent. Never raises.
        _report_error("brain_learn_horizons", exc)


def _ist_today():
    return datetime.now(IST).date()


def job_brain_daily_check() -> None:
    """16:20 IST: the brain's daily health record, after the nightly run (run_followup, #316)."""
    run_followup("brain_daily_check")


def _brain_daily_check_body() -> None:
    """Trading days, after the nightly run: store one record of the brain's health, wiring and the
    trial so far (services/brain_daily_check.py). Telegram only when something needs a look. Never
    raises; reads and reports only."""
    from swing_trade_ml.core.market_session import is_trading_day
    from swing_trade_ml.services import brain_daily_check as daily

    if not is_trading_day(_ist_today()):
        return
    try:
        with session_scope() as db:
            result = daily.compute(db)
            daily.store(db, result)
        log.info("job.brain.daily_check.done", day=result["day"], status=result["status"])
        message = daily.message_if_problem(result)
        if message:
            notifier.send_sync(message)
        # D17: one separate alert when the WHY check found a mismatch (never raises).
        from swing_trade_ml.services import why_mismatch_alert

        why_mismatch_alert.alert_for_result(result)
    except Exception as exc:  # noqa: BLE001
        _report_error("brain_daily_check", exc)
    # ps7: only ever steps the brain back to practice; does nothing while it is in practice.
    try:
        from swing_trade_ml.services.brain_golive import pause_rules

        with session_scope() as db:
            paused = pause_rules.apply(db)
        if paused:
            notifier.send_sync(paused)
    except Exception as exc:  # noqa: BLE001
        _report_error("brain_pause_rules", exc)


def job_weekly_paper_report() -> None:
    """Sunday: build the read-only weekly report (5-day lane, Bot paper, Testing paper) and send one short
    Telegram summary. Reads and reports only; never raised."""
    from swing_trade_ml.services import weekly_paper_report as weekly

    try:
        with session_scope() as db:
            report = weekly.build_report(db)
        log.info("job.weekly_paper_report.done", window=report["window"])
        notifier.send_sync(weekly.format_message(report), kind=alert_policy.WEEKLY_REPORT)
    except Exception as exc:  # noqa: BLE001
        _report_error("weekly_paper_report", exc)


def job_weekly_reliability_report() -> None:
    """Sunday: write the dated prediction-reliability report (reads only; skips when this week's file exists
    or there is no data). Never raised, never trades."""
    from pathlib import Path

    from swing_trade_ml.brain import prediction_reliability as rel

    try:
        today = datetime.now(IST).date()
        with session_scope() as db:
            path = rel.run_weekly_report(db, Path(settings.RELIABILITY_REPORT_DIR), today)
        log.info("job.weekly_reliability_report.done", written=str(path) if path else None)
        if path is not None:
            notifier.send_sync(
                f"Weekly prediction reliability report is ready: {path.name}. "
                "It checks how often the model's scores matched what happened (read only).",
                kind=alert_policy.WEEKLY_REPORT,
            )
    except Exception as exc:  # noqa: BLE001
        _report_error("weekly_reliability_report", exc)


def job_weekly_model_drift() -> None:
    """Sunday: check the input drift of every active model and write this week's file (reads only; skipped
    when the file exists). The daily check shows a finding. Never raised, never trades, no Telegram."""
    from pathlib import Path

    from swing_trade_ml.services import model_drift

    try:
        today = datetime.now(IST).date()
        with session_scope() as db:
            path = model_drift.run_weekly(db, Path(settings.RELIABILITY_REPORT_DIR), today)
        log.info("job.weekly_model_drift.done", written=str(path) if path else None)
    except Exception as exc:  # noqa: BLE001
        _report_error("weekly_model_drift", exc)
    # #526 R2: the same week's check of recent inputs against what each model learnt. Its own try: a failure of
    # one never stops the other. Reads only; skipped when this week's file exists or another run holds the lock.
    try:
        from swing_trade_ml.services import model_basis_drift

        with session_scope() as db:
            written = model_basis_drift.run_weekly(db, Path(settings.RELIABILITY_REPORT_DIR), today)
        log.info("job.weekly_model_basis_drift.done", written=str(written) if written else None)
    except Exception as exc:  # noqa: BLE001
        _report_error("weekly_model_basis_drift", exc)


def job_brain_weekly_health() -> None:
    """Saturday: run the owner's weekly checklist, store the result and send
    one Telegram summary. Reads and reports only; never raised, and a
    disabled Telegram still leaves the stored result (like every brain job)."""
    from swing_trade_ml.services import brain_weekly_health as weekly

    try:
        with session_scope() as db:
            result = weekly.compute_checks(db)
            weekly.store_result(db, result)
        log.info(
            "job.brain.weekly_health.done",
            status=result["status"],
            failing=[c["name"] for c in result["checks"] if not c["ok"]],
        )
        notifier.send_sync(weekly.format_message(result), kind=alert_policy.WEEKLY_REPORT)
    except Exception as exc:  # noqa: BLE001
        _report_error("brain_weekly_health", exc)
