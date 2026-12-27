"""APScheduler wiring.

Job times are IST because they are defined relative to the NSE session.
`max_instances=1` and `coalesce=True` on every job: if a scan overruns its next
trigger, the run must be skipped, never overlapped — two concurrent scans would
both see no open position and both enter the same trade.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger

from swing_trade_ml.core import modules
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.workers import job_runs, jobs, restart

log = get_logger(__name__)

IST = ZoneInfo("Asia/Kolkata")

scheduler = BackgroundScheduler(
    timezone=IST,
    job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 300},
)

# Monday-Friday only; the exchange is shut at weekends.
WEEKDAYS = "mon-fri"


def start_scheduler() -> None:
    if not settings.ENABLE_SCHEDULER:
        log.info("scheduler.disabled")
        return
    if scheduler.running:
        return

    # --- always on, every day, any hour — this is a liveness signal, not a
    # trading job, so it must not go quiet just because the market is closed
    # or it's a weekend. See workers/heartbeat.py for who reads it.
    scheduler.add_job(
        jobs.job_heartbeat,
        IntervalTrigger(seconds=60),
        id="heartbeat",
        replace_existing=True,
    )
    # Also always-on: confirming a completed Kite login shouldn't depend on
    # logging in during market hours — see job_check_kite_login's docstring.
    scheduler.add_job(
        jobs.job_check_kite_login,
        IntervalTrigger(seconds=60),
        id="check_kite_login",
        replace_existing=True,
    )

    # Also always-on: held Telegram messages (quiet hours / daily digest, tracker ux3)
    # are sent once due. It only sends; it never trades or reads trading state.
    scheduler.add_job(
        jobs.job_flush_alerts,
        IntervalTrigger(minutes=5),
        id="flush_alerts",
        replace_existing=True,
    )

    # Always-on (no-op while ACCOUNT_DELETION_ENABLED is off): finish account deletions whose
    # waiting period has ended. Housekeeping only; it never trades.
    scheduler.add_job(
        jobs.job_process_account_deletions,
        CronTrigger(hour=3, minute=30, timezone=IST),
        id="account_deletions",
        replace_existing=True,
    )

    # Always-on: memory record, early warning and a safe restart of a bloated worker
    # (services/server_watch.py). Housekeeping only; it never trades.
    scheduler.add_job(
        jobs.job_server_watch,
        IntervalTrigger(minutes=5),
        id="server_watch",
        replace_existing=True,
    )

    # Unattended login, timed just after Zerodha expires the previous day's
    # token (~06:00 IST) and well before market open — see
    # job_kite_auto_login's docstring. No-ops if credentials aren't set.
    scheduler.add_job(
        jobs.job_kite_auto_login,
        CronTrigger(day_of_week=WEEKDAYS, hour=6, minute=10, timezone=IST),
        id="kite_auto_login",
        replace_existing=True,
    )

    # Chase the login until it actually happens. Runs from 06:15 — five
    # minutes after kite_auto_login has had its go, so this only speaks up
    # once automation has already failed — through to the close, half-hourly.
    # The job itself no-ops while a session is loaded, and _alert_missing_
    # session's own cooldown stops a repeat firing turning into spam.
    scheduler.add_job(
        jobs.job_nag_missing_session,
        CronTrigger(day_of_week=WEEKDAYS, hour="6-15", minute="15,45", timezone=IST),
        id="nag_missing_session",
        replace_existing=True,
    )

    # --- intraday, market hours only (the jobs self-check the session) -------
    scheduler.add_job(
        jobs.job_refresh_quotes,
        IntervalTrigger(seconds=settings.LIVE_POLL_SECONDS),
        id="refresh_quotes",
        replace_existing=True,
    )
    scheduler.add_job(
        jobs.job_check_exits,
        IntervalTrigger(seconds=max(60, settings.LIVE_POLL_SECONDS)),
        id="check_exits",
        replace_existing=True,
        # The first check runs at once: a restart must not leave positions unchecked for another minute. It is
        # this same job, so the scheduler never runs it twice at the same time, and the next one is a minute
        # later. The claim (services/execution._claim_exit) stops a second check, not a manual sale: that takes none.
        next_run_time=datetime.now(IST),
    )
    scheduler.add_job(
        jobs.job_reconcile_orders,
        IntervalTrigger(seconds=max(60, settings.LIVE_POLL_SECONDS)),
        id="reconcile_orders",
        replace_existing=True,
    )

    # --- after the close ----------------------------------------------------
    add_groww_job(scheduler)
    # Ingest at 15:40 so the day's final candle is settled, then scan at the
    # configured time (15:45 by default) against complete data.
    scheduler.add_job(
        jobs.job_daily_ingest,
        CronTrigger(day_of_week=WEEKDAYS, hour=15, minute=40, timezone=IST),
        id="daily_ingest",
        replace_existing=True,
    )
    scheduler.add_job(
        jobs.job_predict_scheduled,
        CronTrigger(day_of_week=WEEKDAYS, hour=15, minute=42, timezone=IST),
        id="predict_watchlist",
        replace_existing=True,
    )
    scheduler.add_job(
        jobs.job_signal_scan,
        CronTrigger(
            day_of_week=WEEKDAYS,
            hour=settings.SIGNAL_SCAN_CRON_HOUR,
            minute=settings.SIGNAL_SCAN_CRON_MINUTE,
            timezone=IST,
        ),
        id="signal_scan",
        replace_existing=True,
    )
    # #316: while the session's candles are missing, re-check every few minutes until the deadline,
    # and once shortly after start-up so a worker that was down at 15:45 still scans that session.
    # Both go through jobs.run_daily_scan, which scans a session at most once and one run at a time.
    every = max(1, settings.SCAN_RETRY_EVERY_MINUTES)
    scheduler.add_job(
        jobs.job_scan_retry,
        CronTrigger(
            day_of_week=WEEKDAYS,
            hour=f"{settings.SIGNAL_SCAN_CRON_HOUR}-{settings.SCAN_RETRY_DEADLINE_HOUR}",
            minute=",".join(str(m) for m in range(0, 60, every)),
            timezone=IST,
        ),
        id="scan_retry",
        replace_existing=True,
    )
    # Same cadence for the watchlist prediction: if candles were late at 15:42 it runs once they are in.
    scheduler.add_job(
        jobs.job_predict_retry,
        CronTrigger(
            day_of_week=WEEKDAYS,
            hour=f"{settings.SIGNAL_SCAN_CRON_HOUR}-{settings.SCAN_RETRY_DEADLINE_HOUR}",
            minute=",".join(str(m) for m in range(0, 60, every)),
            timezone=IST,
        ),
        id="predict_retry",
        replace_existing=True,
    )
    scheduler.add_job(
        jobs.job_scan_recovery,
        DateTrigger(run_date=datetime.now(IST) + timedelta(seconds=60)),
        id="scan_recovery",
        replace_existing=True,
    )
    # Kite keeps no trade history, so save the day's real trades shortly after
    # the close, and again in the evening in case the first run met a logged-out
    # session. Re-running is harmless: trades are de-duplicated by Zerodha's id.
    # Drop My Holdings rows for shares sold by hand, before the evening fill
    # capture. Left unreconciled, a sold stock keeps breaching its stop and
    # alerting forever (services/holdings_sync.py).
    scheduler.add_job(
        jobs.job_sync_real_holdings,
        CronTrigger(day_of_week=WEEKDAYS, hour=15, minute=48, timezone=IST),
        id="sync_real_holdings",
        replace_existing=True,
    )
    for job_id, hour, minute in (("capture_fills", 15, 50), ("capture_fills_evening", 19, 30)):
        scheduler.add_job(
            jobs.job_capture_fills,
            CronTrigger(day_of_week=WEEKDAYS, hour=hour, minute=minute, timezone=IST),
            id=job_id,
            replace_existing=True,
        )
    # NSE's evening files (delivery %, bulk/block deals, FII/DII) appear after
    # the candles do. The 22:05 run is the alarm — it only speaks if a trading
    # day is still missing.
    scheduler.add_job(
        jobs.job_daily_market_feeds,
        CronTrigger(day_of_week=WEEKDAYS, hour=19, minute=20, timezone=IST),
        id="daily_market_feeds",
        replace_existing=True,
    )
    # NSE refreshes its surveillance lists and results calendar early in the
    # morning; the entry filter reads them before the day's orders.
    scheduler.add_job(
        jobs.job_daily_market_feeds,
        CronTrigger(day_of_week=WEEKDAYS, hour=8, minute=30, timezone=IST),
        id="daily_market_feeds_morning",
        replace_existing=True,
    )
    # What each tracked company filed (Company and news tab): display only, after the evening feeds.
    scheduler.add_job(
        jobs.job_company_filings,
        CronTrigger(day_of_week=WEEKDAYS, hour=19, minute=40, timezone=IST),
        id="company_filings",
        replace_existing=True,
    )
    scheduler.add_job(
        jobs.job_daily_market_feeds_final,
        CronTrigger(day_of_week=WEEKDAYS, hour=22, minute=5, timezone=IST),
        id="daily_market_feeds_final",
        replace_existing=True,
    )
    scheduler.add_job(
        jobs.job_daily_summary,
        CronTrigger(day_of_week=WEEKDAYS, hour=16, minute=0, timezone=IST),
        id="daily_summary",
        replace_existing=True,
    )
    scheduler.add_job(
        jobs.job_evaluate_predictions,
        CronTrigger(day_of_week=WEEKDAYS, hour=16, minute=15, timezone=IST),
        id="evaluate_predictions",
        replace_existing=True,
    )
    scheduler.add_job(
        jobs.job_evaluate_signals,
        CronTrigger(day_of_week=WEEKDAYS, hour=16, minute=17, timezone=IST),
        id="evaluate_signals",
        replace_existing=True,
    )
    scheduler.add_job(
        jobs.job_backup_freshness,
        # Every day, after the 23:00 IST nightly backup has had its whole night: one look, one alert at most.
        CronTrigger(hour=7, minute=45, timezone=IST),
        id="backup_freshness",
        replace_existing=True,
    )
    scheduler.add_job(
        jobs.job_backup_models,
        # After evaluation, before the evening feed jobs - by 16:30 any model
        # trained today is registered, and the run is cheap when nothing changed.
        CronTrigger(day_of_week=WEEKDAYS, hour=16, minute=30, timezone=IST),
        id="backup_models",
        replace_existing=True,
    )
    scheduler.add_job(
        jobs.job_score_experiments,
        # Research ledger (5- and 30-day picks). After the candles, the brain's nightly run and the evening
        # feed jobs, so it never competes with them; it holds its own advisory lock and never raises.
        CronTrigger(day_of_week=WEEKDAYS, hour=20, minute=40, timezone=IST),
        id="score_experiments",
        replace_existing=True,
    )
    scheduler.add_job(
        jobs.job_sync_mutual_fund_navs,
        CronTrigger(day_of_week=WEEKDAYS, hour=21, minute=30, timezone=IST),
        id="sync_mutual_fund_navs",
        replace_existing=True,
    )

    # --- weekly -------------------------------------------------------------
    # Sunday: the instrument dump is stable and nothing is trading.
    scheduler.add_job(
        jobs.job_sync_instruments,
        CronTrigger(day_of_week="sun", hour=8, minute=0, timezone=IST),
        id="sync_instruments",
        replace_existing=True,
    )

    if settings.BRAIN_ENABLED:
        add_brain_jobs(scheduler)

    # h05 evaluation lane (disabled by default): the daily job exists only when the owner has switched the
    # lane on AND accepted the protocol hash. Nothing of the lane is imported otherwise.
    add_h05_job(scheduler)
    add_weekly_paper_report_job(scheduler)
    add_weekly_reliability_report_job(scheduler)
    add_weekly_model_drift_job(scheduler)
    add_weekly_model_parity_job(scheduler)

    # Shared shadow lanes (10D / 15D, disabled by default): the daily job exists only when the owner has set
    # LANE_SHADOW_ENABLED. It never picks a model by itself and never trades.
    add_lane_job(scheduler)

    # 5-session recommendation records (disabled by default): the evening job exists only when the owner has
    # set HORIZON_NIGHTLY_ENABLED. It reads predictions and writes horizon_records only; it never trades.
    add_horizon_nightly_job(scheduler)

    # 10- and 15-session RESEARCH records (each disabled by default): a job exists only when the owner has set
    # HORIZON10_NIGHTLY_ENABLED / HORIZON15_NIGHTLY_ENABLED. Research records only; never trades.
    add_horizon_research_jobs(scheduler)

    # Daily paper portfolios (disabled by default): only when the owner sets PAPER_FORWARD_ENABLED.
    add_paper_forward_job(scheduler)

    # Scan record and per-horizon ranks for the final evening pass (disabled by default): the job exists only
    # when the owner has set SCAN_RANK_WRITER_ENABLED. It reads horizon_records; writes scan_runs, horizon_ranks.
    add_scan_rank_job(scheduler)

    # Leave out the jobs of any module that is switched off (core/modules.py). Every module is on by default,
    # so this removes nothing unless a module was switched off in this process. The horizon nightly job is not
    # named by any module (it is off by default), so the registry leaves it alone.
    modules.apply_to_scheduler(scheduler)
    # ...and make every remaining job of an optional module re-read the shared state before each run, so a
    # module switched off later (by the API process) is skipped without a restart. Nothing is deleted.
    modules.guard_scheduler_jobs(scheduler)

    # Observe only: records each job's last run for Admin > Jobs (workers/job_runs.py). Never raises.
    job_runs.attach(scheduler)
    scheduler.start()
    # Model backup, company filings and fund prices only: run once if missed while the worker was down.
    restart.queue_missed_jobs(scheduler)
    log.info(
        "scheduler.started",
        jobs=[j.id for j in scheduler.get_jobs()],
        timezone="Asia/Kolkata",
    )


def add_groww_job(target: BackgroundScheduler) -> None:
    """Groww holdings sync at 15:35 IST weekdays, just before daily_ingest (15:40) so the stocks
    it finds held get their candles the same evening. Display only; skips itself when Groww is
    not configured."""
    target.add_job(
        jobs.job_groww_sync,
        CronTrigger(day_of_week=WEEKDAYS, hour=15, minute=35, timezone=IST),
        id="groww_sync",
        replace_existing=True,
    )
    # The Brain's review of the Groww holdings (#388 phase 2), after the 15:40 candles and the
    # 15:50 Brain run. Display only; skips itself when Groww is not configured.
    target.add_job(
        jobs.job_groww_brain_review,
        CronTrigger(day_of_week=WEEKDAYS, hour=16, minute=5, timezone=IST),
        id="groww_brain_review",
        replace_existing=True,
    )


def add_h05_job(target: BackgroundScheduler) -> bool:
    """Register the h05 daily job only if LANE_H05_ENABLED is true. Never raises: an evaluation lane must not
    stop the bot from starting. Disabled (the default) imports only the lane's tiny settings class."""
    try:
        from swing_trade_ml.brain.lanes.h05_protocol import H05Settings

        if not H05Settings().ENABLED:
            return False
        from swing_trade_ml.brain.lanes import h05_job

        added = h05_job.register(target)  # also requires the accepted protocol hash
        log.info("h05.job", registered=added)
        return added
    except Exception as exc:  # noqa: BLE001
        log.error("h05.job_registration_failed", error_kind=type(exc).__name__)
        return False


def h05_job_problem() -> str | None:
    """None = the lane is off (not required). Otherwise the plain-English reason it should be registered
    (the reason is only used when it is NOT registered)."""
    from swing_trade_ml.brain.lanes import h05_protocol as p05

    s = p05.H05Settings()
    if not s.ENABLED:
        return None
    if not p05.accepted(s):
        return (
            "The 5-day evaluation lane is switched on, but its job is not scheduled because the accepted "
            "protocol hash (LANE_H05_ACCEPTED_PROTOCOL_HASH) does not match the deployed protocol. "
            "The lane records nothing until the owner accepts the current hash and the worker restarts."
        )
    if p05.missing_values():
        return (
            "The 5-day evaluation lane is switched on, but its job is not scheduled because some protocol "
            "values are still missing."
        )
    return (
        "The 5-day evaluation lane is switched on and accepted, but its job is not scheduled. "
        "Restart the worker and check its log."
    )


def add_lane_job(target: BackgroundScheduler) -> bool:
    """Register the shared shadow-lane daily job only if LANE_SHADOW_ENABLED is true. Never raises: an
    evaluation lane must not stop the bot from starting. Disabled (the default) imports nothing of it."""
    try:
        if not settings.LANE_SHADOW_ENABLED:
            return False
        from swing_trade_ml.shadow_lanes import lane_job

        added = lane_job.register(target)
        log.info("lane_shadow.job", registered=added)
        return added
    except Exception as exc:  # noqa: BLE001
        log.error("lane_shadow.job_registration_failed", error_kind=type(exc).__name__)
        return False


def add_scan_rank_job(target: BackgroundScheduler) -> bool:
    """Register the scan record and ranks job only if SCAN_RANK_WRITER_ENABLED is true. Never raises."""
    try:
        from swing_trade_ml.services import scan_rank_writer

        added = scan_rank_writer.register(target)
        log.info("scan_rank.job", registered=added)
        return added
    except Exception as exc:  # noqa: BLE001
        log.error("scan_rank.job_registration_failed", error_kind=type(exc).__name__)
        return False


def add_horizon_nightly_job(target: BackgroundScheduler) -> bool:
    """Register the 5-session record job only if HORIZON_NIGHTLY_ENABLED is true. Never raises. Disabled (the
    default) imports only the job module's tiny settings class."""
    try:
        from swing_trade_ml.services import horizon_nightly

        added = horizon_nightly.register(target)
        log.info("horizon5.job", registered=added)
        return added
    except Exception as exc:  # noqa: BLE001
        log.error("horizon5.job_registration_failed", error_kind=type(exc).__name__)
        return False


def add_paper_forward_job(target: BackgroundScheduler) -> bool:
    """Register the paper forward observation only if PAPER_FORWARD_ENABLED is true. Never raises."""
    try:
        from swing_trade_ml.services import paper_forward_job

        added = paper_forward_job.register(target)
        log.info("paper_forward.job", registered=added)
        return added
    except Exception as exc:  # noqa: BLE001
        log.error("paper_forward.job_registration_failed", error_kind=type(exc).__name__)
        return False


def add_horizon_research_jobs(target: BackgroundScheduler) -> dict[int, bool]:
    """Register the 10- and 15-session research record jobs, each only if its own switch is true. Never raises."""
    try:
        from swing_trade_ml.services import horizon_research_nightly

        added = horizon_research_nightly.register_all(target)
        log.info("horizon_research.jobs", registered=added)
        return added
    except Exception as exc:  # noqa: BLE001
        log.error("horizon_research.job_registration_failed", error_kind=type(exc).__name__)
        return {}


def add_brain_jobs(target: BackgroundScheduler) -> None:
    """The brain's runs: nightly after version 1's 15:45 scan has the day's
    data, and a holdings-only check every 15 minutes in market hours. Neither
    competes with the 60-second exit loop, which never waits for the brain."""
    target.add_job(
        jobs.job_brain_nightly,
        CronTrigger(day_of_week=WEEKDAYS, hour=15, minute=50, timezone=IST),
        id="brain_nightly",
        replace_existing=True,
    )
    target.add_job(
        jobs.job_brain_intraday,
        CronTrigger(day_of_week=WEEKDAYS, hour="9-15", minute="0,15,30,45", timezone=IST),
        id="brain_intraday",
        replace_existing=True,
    )
    # Approved-while-closed brain ideas are bought only in the first minutes
    # of a session (approvals.execute_waiting re-checks the window itself).
    target.add_job(
        jobs.job_brain_approvals_open,
        CronTrigger(day_of_week=WEEKDAYS, hour=9, minute="15-19", timezone=IST),
        id="brain_approvals_open",
        replace_existing=True,
    )
    # Queued runs ("Run the brain now"): the web request only queues, this
    # runs them — one at a time, never inside a web request (one-app step 1).
    target.add_job(
        jobs.job_brain_run_queue,
        IntervalTrigger(seconds=10),
        id="brain_run_queue",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    target.add_job(
        jobs.job_brain_learn,
        CronTrigger(day_of_week="sat", hour=10, minute=0, timezone=IST),
        id="brain_learn",
        replace_existing=True,
    )
    # After the 15:50 nightly run (about 6 minutes) and the shadow strategy scan that follows it.
    target.add_job(
        jobs.job_brain_daily_check,
        CronTrigger(day_of_week=WEEKDAYS, hour=16, minute=20, timezone=IST),
        id="brain_daily_check",
        replace_existing=True,
    )
    # An hour after the learning run, so its drift result is in the report.
    target.add_job(
        jobs.job_brain_weekly_health,
        CronTrigger(day_of_week="sat", hour=11, minute=0, timezone=IST),
        id="brain_weekly_health",
        replace_existing=True,
    )


def add_weekly_paper_report_job(target: BackgroundScheduler) -> None:
    """Sunday 09:30 IST, its own job id, clear of the brain's Saturday 11:00 health report."""
    target.add_job(
        jobs.job_weekly_paper_report,
        CronTrigger(day_of_week="sun", hour=9, minute=30, timezone=IST),
        id="weekly_paper_report",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=1800,
    )


def add_weekly_reliability_report_job(target: BackgroundScheduler) -> None:
    """Sunday 10:15 IST: the dated prediction-reliability report. Reads only; clear of the other Sunday jobs
    (08:00 instruments, 09:30 paper report)."""
    target.add_job(
        jobs.job_weekly_reliability_report,
        CronTrigger(day_of_week="sun", hour=10, minute=15, timezone=IST),
        id="weekly_reliability_report",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=1800,
    )


def add_weekly_model_drift_job(target: BackgroundScheduler) -> None:
    """Sunday 10:30 IST: drift of every active model's inputs, written as a dated file the daily check reads.
    Reads only; after the 10:15 reliability report so the two heavy Sunday reads do not overlap."""
    target.add_job(
        jobs.job_weekly_model_drift,
        CronTrigger(day_of_week="sun", hour=10, minute=30, timezone=IST),
        id="weekly_model_drift",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=1800,
    )


def job_weekly_model_parity() -> None:
    """#526 R1: the weekly train/serve parity file of the pinned production models. Reads only;
    skipped when this week's file exists or another run holds the lock. The builder lives in the
    h05 lane (the parity check it runs is lane code), so this file, already the lane's one allowed
    worker importer, calls it; workers/jobs.py and services/ never import the lane. Never raises."""
    from pathlib import Path

    from swing_trade_ml.brain.lanes import h05_weekly_parity
    from swing_trade_ml.db.session import session_scope

    try:
        today = datetime.now(IST).date()
        with session_scope() as db:
            written = h05_weekly_parity.run_weekly(db, Path(settings.RELIABILITY_REPORT_DIR), today)
        log.info("job.weekly_model_parity.done", written=str(written) if written else None)
    except Exception as exc:  # noqa: BLE001
        jobs._report_error("weekly_model_parity", exc)


def add_weekly_model_parity_job(target: BackgroundScheduler) -> None:
    """Sunday 11:00 IST (owner, 13 Dec 2026): after the 10:30 drift job and its 300 s basis-drift check,
    so the two heavy Sunday reads do not overlap.
    The rebuild stops at MODEL_PARITY_BUDGET_SECONDS."""
    target.add_job(
        job_weekly_model_parity,
        CronTrigger(day_of_week="sun", hour=11, minute=0, timezone=IST),
        id="weekly_model_parity",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=1800,
    )


def stop_scheduler() -> list[str]:
    """Let running jobs finish (workers/restart.py says for how long), then stop. Returns the jobs still
    running: their threads go on, so the caller has to end the process (restart.end_process)."""
    if not scheduler.running:
        return []
    left = restart.finish_running_jobs(scheduler, restart.finish_seconds(datetime.now(IST)))
    scheduler.shutdown(wait=False)
    log.info("scheduler.stopped")
    return left


def list_jobs() -> list[dict]:
    local = [
        {
            "id": job.id,
            "name": job.name,
            "trigger": str(job.trigger),
            "next_run": job.next_run_time.isoformat() if job.next_run_time else None,
        }
        for job in scheduler.get_jobs()
    ]
    if local:
        return local
    # This process's own scheduler has nothing registered — true for the API
    # container, which deliberately never runs one (see heartbeat.py's
    # docstring). Fall back to the worker's last snapshot instead of
    # reporting zero jobs, which the Settings page would otherwise render as
    # "0 jobs registered" even while everything is running fine.
    from swing_trade_ml.workers import heartbeat

    return heartbeat.read_jobs()
