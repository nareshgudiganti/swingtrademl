"""V2-M08-T07 G2 and G3: running jobs may finish before the worker stops, and three safe daily jobs catch up
after downtime. Private schedulers only: no Redis, database or network."""

from __future__ import annotations

import importlib
import subprocess
import sys
import textwrap
import threading
import time
from datetime import datetime, timedelta

import pytest
from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.workers import restart
from test_scheduler_single_copy import _services

scheduler_module = importlib.import_module("swing_trade_ml.workers.scheduler")


@pytest.fixture
def sched():
    s = BackgroundScheduler(timezone=IST)
    s.start()
    yield s
    if s.running:
        s.shutdown(wait=False)


def _start_job(sched, body):
    started = threading.Event()

    def job():
        started.set()
        body()

    sched.add_job(job, DateTrigger(), id="long_job")
    assert started.wait(5)


# ------------------------------------------------------------------------------------------ stopping


def test_a_running_job_finishes_and_no_new_one_starts(sched):
    done, second = [], []
    _start_job(sched, lambda: (time.sleep(0.4), done.append(1)))
    sched.add_job(lambda: second.append(1), DateTrigger(datetime.now(IST) + timedelta(seconds=0.1)))
    assert restart.finish_running_jobs(sched, limit=5, poll=0.02) == []
    assert done == [1] and second == []


def test_a_job_being_handed_over_at_that_moment_is_waited_for_too():
    """APScheduler counts a job as running only after its thread has started; the stop can land in between."""

    class SlowHandOver(ThreadPoolExecutor):
        def _do_submit_job(self, job, run_times):
            super()._do_submit_job(job, run_times)
            time.sleep(0.3)

    s = BackgroundScheduler(timezone=IST, executors={"default": SlowHandOver()})
    s.start()
    done = []
    try:
        _start_job(s, lambda: (time.sleep(0.6), done.append(1)))
        assert restart.finish_running_jobs(s, limit=5, poll=0.02) == []
        assert done == [1]
    finally:
        s.shutdown(wait=False)


def test_the_wait_ends_at_the_limit_and_names_the_job(sched):
    release = threading.Event()
    _start_job(sched, lambda: release.wait(5))
    t = time.monotonic()
    try:
        assert restart.finish_running_jobs(sched, limit=0.2, poll=0.02) == ["long_job"]
        assert time.monotonic() - t < 2
    finally:
        release.set()


def test_nothing_running_means_no_wait(sched):
    t = time.monotonic()
    assert restart.finish_running_jobs(sched, limit=60) == []
    assert time.monotonic() - t < 0.4


@pytest.mark.parametrize(
    ("when", "seconds"),
    [
        (datetime(2026, 12, 24, 8, 59, tzinfo=IST), 480),
        (datetime(2026, 12, 24, 9, 0, tzinfo=IST), 30),
        (datetime(2026, 12, 24, 15, 29, tzinfo=IST), 30),
        (datetime(2026, 12, 24, 15, 50, tzinfo=IST), 480),  # the Brain's nightly run
        (datetime(2026, 12, 26, 11, 0, tzinfo=IST), 480),  # Saturday
    ],
)
def test_the_wait_is_short_while_the_stop_loss_check_is_needed(when, seconds):
    assert restart.finish_seconds(when) == seconds


def test_a_restart_to_free_memory_gives_jobs_30_seconds_at_any_hour(monkeypatch):
    from swing_trade_ml.services import server_watch

    monkeypatch.setattr(restart, "_short_wait", False, raising=False)
    monkeypatch.setattr(server_watch.os, "kill", lambda *_: None)
    server_watch.restart_self("memory")
    assert restart.finish_seconds(datetime(2026, 12, 26, 11, 0, tzinfo=IST)) == 30  # Saturday: 480 otherwise


def test_stop_scheduler_waits_then_stops(sched, monkeypatch):
    done = []
    _start_job(sched, lambda: (time.sleep(0.3), done.append(1)))
    monkeypatch.setattr(scheduler_module, "scheduler", sched)
    monkeypatch.setattr(restart, "finish_seconds", lambda _now: 5)
    scheduler_module.stop_scheduler()
    assert done == [1] and not sched.running


def test_the_container_gets_longer_to_stop_than_the_jobs_get_to_finish():
    grace = _services("docker-compose.yml")["worker"]["stop_grace_period"]
    assert grace.endswith("m") and int(grace[:-1]) * 60 > restart.FINISH_SECONDS


def test_a_wait_that_fails_does_not_claim_that_nothing_is_running(monkeypatch):
    class Broken:
        def pause(self):
            raise RuntimeError("broken")

    assert restart.finish_running_jobs(Broken(), limit=1) != []


#: The real app start and stop (main.lifespan, stop_scheduler, uvicorn) around one test job. Only what needs a
#: database, Zerodha or Telegram is replaced. SIGTERM is ignored first, as the kernel does for the container's
#: process 1; without that line uvicorn's own repeat of the signal ends the process and hides the fault.
_WORKER = """
import asyncio, os, signal, sys, threading, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
import uvicorn
from swing_trade_ml import main
from swing_trade_ml.services import server_watch
from swing_trade_ml.workers import restart
from swing_trade_ml.workers.scheduler import scheduler

how, job_seconds, limit = sys.argv[1], float(sys.argv[2]), float(sys.argv[3])

def job():
    time.sleep(job_seconds)
    print("JOB FINISHED", flush=True)

def start():
    scheduler.start()
    scheduler.add_job(job, id="long_job")

async def send(text, *args, **kwargs):
    if "stopped" in text:
        if how == "message_fails":
            raise RuntimeError("no message")
        if how == "message_hangs":
            await asyncio.sleep(3600)
        print("STOPPED MESSAGE", flush=True)

main.init_database = main._seed_watchlist = lambda: None
main.kite_broker.load_session = lambda db: None
main.start_scheduler = start
main.notifier.send = send
main.STOP_MESSAGE_SECONDS = 1.0
if how == "memory":  # the real memory limit, only shorter here; other stops could be the 480 s one
    restart.FINISH_SECONDS_MARKET_HOURS = limit
else:
    restart.finish_seconds = lambda now: limit

server = uvicorn.Server(uvicorn.Config(main.app, host="127.0.0.1", port=0))

def ask_to_stop():
    while not (server.started and restart._running(scheduler)):
        time.sleep(0.05)
    print("ASKED TO STOP", flush=True)
    if how == "memory":
        server_watch.restart_self("test")
    else:
        os.kill(os.getpid(), signal.SIGTERM)

threading.Thread(target=ask_to_stop, daemon=True).start()
server.run()
"""


def _stop_a_worker(how: str, job_seconds: float, limit: float) -> tuple[int | None, str]:
    """Exit code (None: still alive after 60 s) and output of a worker asked to stop during a job."""
    p = subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(_WORKER), how, str(job_seconds), str(limit)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        out, _ = p.communicate(timeout=60)
        code = p.returncode
    except subprocess.TimeoutExpired:
        p.kill()
        out, _ = p.communicate()
        code = None
    assert "ASKED TO STOP" in out, out  # otherwise the worker never got as far as this test needs
    return code, out


linux_only = pytest.mark.skipif(sys.platform == "win32", reason="Windows has no SIGTERM; CI runs it")


@linux_only
@pytest.mark.parametrize("how", ["stop", "memory", "message_fails", "message_hangs"])
def test_the_worker_ends_at_the_limit_even_if_a_job_never_does(how):
    code, out = _stop_a_worker(how, job_seconds=600, limit=0.5)
    assert code == 0, f"exit code {code} (None: still alive after 60 s)\n{out}"
    assert "JOB FINISHED" not in out
    assert ("STOPPED MESSAGE" in out) == (how in ("stop", "memory"))


@linux_only
@pytest.mark.parametrize("how", ["stop", "memory"])
def test_a_job_that_ends_in_time_is_not_cut_off(how):
    """A stop-loss sale is saved in steps: cut half way, that position would never be sold automatically."""
    code, out = _stop_a_worker(how, job_seconds=3, limit=30)
    assert code == 0 and "JOB FINISHED" in out and "STOPPED MESSAGE" in out, out


# --------------------------------------------------------------------------- stop-loss check after the start


@pytest.fixture
def real_jobs(monkeypatch):
    """The worker's real job list on a private scheduler that never runs anything."""
    s = BackgroundScheduler(timezone=IST, job_defaults=scheduler_module.scheduler._job_defaults)
    real_start = s.start
    monkeypatch.setattr(s, "start", lambda *a, **k: real_start(paused=True))
    monkeypatch.setattr(scheduler_module.settings, "ENABLE_SCHEDULER", True)
    monkeypatch.setattr(scheduler_module.job_runs, "attach", lambda _s: None)
    monkeypatch.setattr(scheduler_module.restart, "queue_missed_jobs", lambda _s: [])
    monkeypatch.setattr(scheduler_module, "scheduler", s)
    scheduler_module.start_scheduler()
    yield s
    s.shutdown(wait=False)


def test_the_stop_loss_check_runs_as_soon_as_the_worker_starts(real_jobs):
    due = real_jobs.get_job("check_exits").next_run_time
    assert abs((due - datetime.now(IST)).total_seconds()) < 10


def test_the_first_stop_loss_check_is_the_scheduled_job_itself_so_it_can_never_run_twice_at_once(real_jobs):
    from swing_trade_ml.workers import jobs

    calls = [
        j for j in real_jobs.get_jobs() if getattr(j.func, "__wrapped__", j.func) is jobs.job_check_exits
    ]
    assert [j.id for j in calls] == ["check_exits"]
    job = calls[0]
    assert job.max_instances == 1 and job.coalesce is True
    first = job.next_run_time
    assert job.trigger.get_next_fire_time(first, first) == first + timedelta(seconds=60)


def test_only_the_stop_loss_check_starts_at_once(real_jobs):
    soon = datetime.now(IST) + timedelta(seconds=5)
    early = [j.id for j in real_jobs.get_jobs() if j.next_run_time <= soon and "interval" in str(j.trigger)]
    assert [j for j in early if j != "brain_run_queue"] == ["check_exits"]


# ------------------------------------------------------------------------------------------ catching up

NOW = datetime(2026, 12, 26, 11, 0, tzinfo=IST)  # Saturday; the last weekday slots were on Friday the 25th
SLOTS = {"backup_models": (16, 30), "company_filings": (19, 40), "sync_mutual_fund_navs": (21, 30)}


@pytest.fixture
def daily(monkeypatch):
    """The three jobs plus one that must never catch up, on a paused scheduler."""
    s = BackgroundScheduler(timezone=IST)
    s.start(paused=True)
    for jid, (h, m) in {**SLOTS, "brain_nightly": (15, 50)}.items():
        s.add_job(lambda: None, CronTrigger(day_of_week="mon-fri", hour=h, minute=m, timezone=IST), id=jid)
        s.modify_job(jid, next_run_time=datetime(2026, 12, 28, h, m, tzinfo=IST))
    yield s
    s.shutdown(wait=False)


def _records(monkeypatch, runs, available=True):
    monkeypatch.setattr(restart.job_runs, "read_runs", lambda: (runs, available))


def _ran(day, jid):
    h, m = SLOTS[jid]
    return {"last_started_at": datetime(2026, 12, day, h, m, 1, tzinfo=IST).isoformat()}


def test_only_the_missed_jobs_are_queued_one_after_another(daily, monkeypatch):
    _records(
        monkeypatch,
        {
            "backup_models": _ran(25, "backup_models"),
            "company_filings": _ran(24, "company_filings"),
            "sync_mutual_fund_navs": _ran(24, "sync_mutual_fund_navs"),
        },
    )
    assert restart.queue_missed_jobs(daily, NOW) == ["company_filings", "sync_mutual_fund_navs"]
    assert daily.get_job("company_filings").next_run_time == NOW + timedelta(minutes=2)
    assert daily.get_job("sync_mutual_fund_navs").next_run_time == NOW + timedelta(minutes=4)
    assert daily.get_job("backup_models").next_run_time.day == 28


def test_the_brain_is_never_queued_even_if_it_was_missed(daily, monkeypatch):
    _records(monkeypatch, {})
    assert "brain_nightly" not in restart.queue_missed_jobs(daily, NOW)
    assert daily.get_job("brain_nightly").next_run_time.day == 28


def test_a_job_cut_off_half_way_runs_again(daily, monkeypatch):
    runs = {j: _ran(25, j) for j in SLOTS}
    runs["backup_models"] = {**_ran(24, "backup_models"), "running_since": "2026-12-25T11:00:01+00:00"}
    _records(monkeypatch, runs)
    assert restart.queue_missed_jobs(daily, NOW) == ["backup_models"]


def test_unreadable_records_queue_nothing(daily, monkeypatch):
    _records(monkeypatch, {}, available=False)
    assert restart.queue_missed_jobs(daily, NOW) == []


def test_a_job_that_is_due_in_a_moment_or_switched_off_is_left_alone(daily, monkeypatch):
    _records(monkeypatch, {})
    daily.modify_job("backup_models", next_run_time=NOW + timedelta(minutes=1))
    daily.remove_job("company_filings")
    assert restart.queue_missed_jobs(daily, NOW) == ["sync_mutual_fund_navs"]


def test_an_error_never_reaches_the_worker(daily, monkeypatch):
    monkeypatch.setattr(restart.job_runs, "read_runs", lambda: 1 / 0)
    assert restart.queue_missed_jobs(daily, NOW) == []


def test_a_caught_up_job_keeps_its_schedule(sched, monkeypatch):
    ran = threading.Event()
    sched.add_job(ran.set, CronTrigger(hour=3, minute=0, timezone=IST), id="backup_models")
    _records(monkeypatch, {})
    monkeypatch.setattr(restart, "CATCH_UP_FIRST", timedelta(seconds=0.2))
    assert restart.queue_missed_jobs(sched) == ["backup_models"]
    assert ran.wait(5)
    time.sleep(0.1)
    after = sched.get_job("backup_models").next_run_time.astimezone(IST)
    assert (after.hour, after.minute) == (3, 0)


def test_the_real_schedule_has_every_catch_up_job():
    from swing_trade_ml.workers.job_runs import JOB_LABELS

    assert set(restart.CATCH_UP) <= set(JOB_LABELS)
