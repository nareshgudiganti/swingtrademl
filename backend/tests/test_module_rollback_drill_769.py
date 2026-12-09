# ruff: noqa: E501  (long plain-English lines)
"""Module rollback drill (#769): switching an optional module off, then on again, against the REAL worker scheduler.

tests/test_module_lifecycle.py already proves the routes side (refused while off, back after) with a stand-in
scheduler of two jobs. This drill builds the real job list the worker registers (`start_scheduler`, paused so nothing
runs) and checks, for every optional module that owns jobs:

- while it is off at worker start, exactly its jobs are missing and every other job is still scheduled, including
  the jobs release.sh's verify.py requires after a deploy;
- switched back on, the next worker start registers exactly the original list again (the rollback is complete);
- a module switched off while the worker runs keeps its jobs scheduled but gated by that module (nothing deleted):
  a gated job called while the module is off does no work, and runs again once it is back on; no protected job is
  ever gated.

The lane module's shared shadow-lane job is registered by switching LANE_SHADOW_ENABLED on for the drill. Its other
job, h05_daily, also needs the accepted h05 protocol hash (brain/lanes/h05_job.register), which a test must not fake,
so it is left out of the job list; the module still owns one real job in the drill.
"""

from __future__ import annotations

import importlib
from contextlib import contextmanager

import pytest
from apscheduler.schedulers.background import BackgroundScheduler

from swing_trade_ml.core import modules
from swing_trade_ml.core.modules import REGISTRY
from swing_trade_ml.services import module_audit

# The module itself (the package attribute `scheduler` is the scheduler object, not this module).
scheduler_module = importlib.import_module("swing_trade_ml.workers.scheduler")

# What release.sh's verify.py requires after a deploy (infra/deploy/verify.py), plus the always-on housekeeping jobs.
PROTECTED = {
    "signal_scan",
    "check_exits",
    "reconcile_orders",
    "heartbeat",
    "flush_alerts",
    "check_kite_login",
}


@pytest.fixture()
def durable_in_test(monkeypatch, db_session):
    """Switch changes are audited before they apply; write that audit into the test's own session."""

    @contextmanager
    def same_session():
        yield db_session

    monkeypatch.setattr(module_audit, "_new_session", same_session)
    return db_session


def _worker_jobs(monkeypatch) -> dict[str, object]:
    """Start the real worker scheduler, paused (no job ever runs), and return its jobs by id."""
    monkeypatch.setattr(scheduler_module.settings, "ENABLE_SCHEDULER", True)
    monkeypatch.setattr(scheduler_module.settings, "BRAIN_ENABLED", True)
    monkeypatch.setattr(scheduler_module.settings, "LANE_SHADOW_ENABLED", True)  # registers lane_shadow_daily
    monkeypatch.setattr(scheduler_module.job_runs, "attach", lambda s: None)
    fresh = BackgroundScheduler(timezone="UTC")
    real_start = fresh.start
    monkeypatch.setattr(fresh, "start", lambda *a, **k: real_start(paused=True))
    monkeypatch.setattr(scheduler_module, "scheduler", fresh)
    scheduler_module.start_scheduler()
    try:
        return {job.id: job for job in fresh.get_jobs()}
    finally:
        fresh.shutdown(wait=False)


@pytest.fixture()
def baseline(monkeypatch) -> set[str]:
    return set(_worker_jobs(monkeypatch))


WITH_JOBS = [m.id for m in REGISTRY if not m.core and m.jobs]


def test_the_drill_covers_modules_that_really_own_worker_jobs(baseline):
    assert WITH_JOBS, "no optional module declares jobs; the drill would prove nothing"
    assert baseline >= PROTECTED
    owned = {job for m in REGISTRY if not m.core for job in m.jobs}
    assert not (owned & PROTECTED), "a protected job is owned by an optional module"
    for mid in WITH_JOBS:  # a module without a job in the real list would pass as baseline == baseline
        assert set(modules.switches.module(mid).jobs) & baseline, f"{mid} owns no job the worker registers"


@pytest.mark.parametrize("module", WITH_JOBS)
def test_switching_a_module_off_drops_only_its_jobs_and_switching_it_on_restores_the_full_list(
    monkeypatch, durable_in_test, baseline, module
):
    own = set(modules.switches.module(module).jobs) & baseline
    with modules.switches.switched_off(module, by="rollback-drill", reason="#769 drill"):
        while_off = set(_worker_jobs(monkeypatch))
    assert while_off == baseline - own  # exactly its jobs are gone, nothing else
    assert while_off >= PROTECTED
    assert set(_worker_jobs(monkeypatch)) == baseline  # back on: the full list again


def test_every_module_job_in_the_real_worker_is_gated_by_its_module_and_no_protected_job_is(
    monkeypatch, baseline
):
    jobs = _worker_jobs(monkeypatch)
    gated = {jid: getattr(job.func, "_module_gated", None) for jid, job in jobs.items()}
    for mid in WITH_JOBS:
        for jid in set(modules.switches.module(mid).jobs) & set(jobs):
            assert gated[jid] == mid, f"{jid} is not gated by its module {mid}"
    assert all(gated[jid] is None for jid in PROTECTED), "a protected job is gated by a module"


@pytest.mark.parametrize("module", WITH_JOBS)
def test_a_module_switched_off_while_the_worker_runs_skips_its_job_and_resumes_when_back_on(
    durable_in_test, baseline, module
):
    """The same guard the worker applies (guard_scheduler_jobs), on a real scheduler holding one of the module's job
    ids with a stand-in function, so no real work runs."""
    jid = sorted(set(modules.switches.module(module).jobs) & baseline)[0]
    calls: list[str] = []
    sched = BackgroundScheduler(timezone="UTC")
    sched.start(paused=True)
    try:
        sched.add_job(lambda: calls.append("ran"), "interval", hours=1, id=jid)
        modules.guard_scheduler_jobs(sched)
        job = sched.get_job(jid)
        with modules.switches.switched_off(module, by="rollback-drill", reason="#769 drill"):
            assert job.func() is None
            assert calls == []  # off: the run is skipped
            assert sched.get_job(jid) is not None  # and the job is still scheduled
        sched.get_job(jid).func()
        assert calls == ["ran"]  # back on: the next run does the work
    finally:
        sched.shutdown(wait=False)
