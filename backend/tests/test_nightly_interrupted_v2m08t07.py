"""V2-M08-T07 G1 (owner-approved 22 Dec 2026): label a cut-off scheduled nightly brain run "interrupted"
in the 16:20 daily check, the ops digest and Admin > Jobs. Observability only: nothing retries or changes.
"""

from __future__ import annotations

import importlib
from datetime import UTC, date, datetime, timedelta

import pytest

from swing_trade_ml.api.v1.endpoints import jobs as jobs_endpoint
from swing_trade_ml.core.market_session import IST, last_closed_trading_day
from swing_trade_ml.services import brain_daily_check as daily
from swing_trade_ml.services import brain_weekly_health as weekly
from swing_trade_ml.services import nightly_interrupted as ni
from swing_trade_ml.services import ops_digest
from swing_trade_ml.workers import heartbeat

FRI = date(2026, 11, 13)


def _verdict(state):
    return {"on_time_state": state, "on_time_text": "x", "expected_at": None}


@pytest.fixture()
def verdict(monkeypatch):
    """Set what the job's own on-time verdict says (what Admin > Jobs shows) for the brain nightly."""

    def set_(state):
        monkeypatch.setattr(ni, "job_verdict", lambda now: None if state is None else _verdict(state))

    set_("on_time")
    monkeypatch.setattr(ni, "lock_held", lambda *a, **k: False)  # no run is live unless a test says so
    return set_


def _rec(state="__none__", scan="complete", target=FRI):
    followups = {} if state == "__none__" else {"brain_nightly": state}
    return {"status": scan, "target_session": target.isoformat(), "followups": followups}


# --- the rule -------------------------------------------------------------------------------------
def test_a_killed_run_is_interrupted():
    assert ni.reason(_rec("running"), FRI) == "running"


def test_a_finished_run_is_never_interrupted():
    assert ni.reason(_rec("running"), FRI, finished_day=FRI) is None  # a finished row wins over a stale state
    assert ni.reason(_rec("done"), FRI) is None


@pytest.mark.parametrize("state", ["done", "skipped", "deferred"])
def test_states_that_are_not_a_cut_off_are_not_labelled(state):
    assert ni.reason(_rec(state), FRI) is None


def test_a_missing_state_after_a_finished_scan_is_interrupted_but_only_where_a_finished_check_exists():
    assert ni.reason(_rec(), FRI) == "missing"
    assert ni.reason(_rec(), FRI, allow_missing=False) is None
    assert ni.reason(_rec(scan="running"), FRI) is None  # the scan itself is not finished: nothing is due yet
    assert ni.reason(_rec(scan="not_started"), FRI) is None


def test_another_day_or_no_record_or_a_live_run_is_not_labelled():
    assert ni.reason(_rec("running", target=FRI - timedelta(days=1)), FRI) is None
    assert ni.reason(None, FRI) is None
    assert ni.reason({}, FRI) is None
    assert ni.reason(_rec("running"), FRI, live_running=True) is None


def test_the_text_is_plain_english():
    for why in ("running", "missing"):
        t = ni.text(why, FRI)
        assert "interrupted" in t and "Fri 13 Nov" in t and "was not re-run" in t
        assert not any(w in t for w in ("followup", "heartbeat", "last_scan", "state"))


# --- the 16:20 daily check ------------------------------------------------------------------------
def _ist(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, 16, 0, tzinfo=IST)


def test_the_nightly_check_names_an_interrupted_run_and_still_fails():
    got = weekly.check_last_nightly({"last_nightly_ok": None}, FRI, interrupted="running")
    assert got["ok"] is False and got["name"] == "Nightly run" and "interrupted" in got["detail"]
    older = weekly.check_last_nightly(
        {"last_nightly_ok": _ist(FRI - timedelta(days=3))}, FRI, interrupted="missing"
    )
    assert older["ok"] is False and "interrupted" in older["detail"] and "Tue 10 Nov" in older["detail"]


def test_a_finished_nightly_is_unchanged_even_if_a_stale_state_says_running():
    got = weekly.check_last_nightly({"last_nightly_ok": _ist(FRI)}, FRI, interrupted="running")
    assert got["ok"] is True and "interrupted" not in got["detail"]


def test_without_a_reason_the_old_texts_are_unchanged():
    assert (
        weekly.check_last_nightly({"last_nightly_ok": None}, FRI)["detail"]
        == "No finished nightly brain run found."
    )


def test_health_checks_read_the_follow_up_state(monkeypatch, db_session, verdict):
    class Svc:
        @staticmethod
        def health(db):
            return {"last_nightly_ok": None, "failed_runs_7d": 0, "data": {"fresh": True}, "stale_count": 0}

    monkeypatch.setattr(heartbeat, "read_last_scan", lambda: _rec("running"))
    checks = weekly._health_checks(Svc, db_session, FRI, datetime(2026, 11, 13, 11, 0, tzinfo=UTC))
    nightly = next(c for c in checks if c["name"] == "Nightly run")
    assert not nightly["ok"] and "interrupted" in nightly["detail"]


def test_the_telegram_message_keeps_the_alert_in_plain_english():
    result = {
        "day": "2026-11-13",
        "status": "check",
        "checks": [weekly.check_last_nightly({"last_nightly_ok": None}, FRI, interrupted="running")],
        "intraday": {},
    }
    msg = daily.message_if_problem(result)
    assert msg.startswith("Brain daily check 2026-11-13: something to look at.")
    assert "CHECK Nightly run:" in msg and "interrupted" in msg
    assert not any(w in msg for w in ("followups", "brain_nightly", "target_session", "{"))


# --- the ops digest -------------------------------------------------------------------------------
def test_the_digest_says_the_nightly_was_interrupted(monkeypatch, db_session, verdict):
    monkeypatch.setattr(heartbeat, "read_last_scan", lambda: _rec("running"))
    now = datetime(2026, 11, 13, 12, 0, tzinfo=UTC)  # 17:30 IST on a Friday, after the nightly's slot
    body = ops_digest.build_digest(db_session, now)
    assert "interrupted" in body["brain"]["nightly_interrupted"]
    assert any("interrupted" in line for line in body["needs_attention"])


def test_the_digest_has_no_label_on_a_normal_day(monkeypatch, db_session, verdict):
    monkeypatch.setattr(heartbeat, "read_last_scan", lambda: _rec("done"))
    body = ops_digest.build_digest(db_session, datetime(2026, 11, 13, 12, 0, tzinfo=UTC))
    assert body["brain"]["nightly_interrupted"] is None
    assert not any("interrupted" in line for line in body["needs_attention"])


# --- Admin > Jobs ---------------------------------------------------------------------------------
def _jobs_rows(monkeypatch, record, run, db):
    monkeypatch.setattr(heartbeat, "read_last_scan", lambda: record)
    monkeypatch.setattr(jobs_endpoint, "list_jobs", lambda: [{"id": "brain_nightly", "trigger": None}])
    monkeypatch.setattr(jobs_endpoint.job_runs, "read_runs", lambda: ({"brain_nightly": run}, True))
    monkeypatch.setattr(jobs_endpoint.heartbeat, "is_alive", lambda: True)
    return {r["id"]: r for r in jobs_endpoint.scheduled_jobs(db)["jobs"]}


def test_admin_jobs_labels_the_brain_nightly_row(monkeypatch, db_session, verdict):
    expected = last_closed_trading_day(datetime.now(UTC))
    rows = _jobs_rows(monkeypatch, _rec("running", target=expected), {}, db_session)
    assert "interrupted" in rows["brain_nightly"]["interrupted_text"]


def test_admin_jobs_has_no_label_while_the_lock_is_held(monkeypatch, db_session):
    monkeypatch.setattr(ni, "lock_held", lambda *a, **k: True)
    expected = last_closed_trading_day(datetime.now(UTC))
    rows = _jobs_rows(monkeypatch, _rec("running", target=expected), {}, db_session)
    assert rows["brain_nightly"]["interrupted_text"] is None


def test_admin_jobs_has_no_label_after_a_finished_run_even_if_the_after_run_steps_died(
    monkeypatch, db_session
):
    """The run lock is freed when the run commits, before the job's after-run steps: a finished live nightly
    for the session means the run was not cut off, whatever the follow-up state still says."""
    from swing_trade_ml.db.models.brain import BrainRun

    expected = last_closed_trading_day(datetime.now(UTC))
    done = datetime(expected.year, expected.month, expected.day, 16, 0, tzinfo=IST)
    db_session.add(
        BrainRun(
            id="g1-finished",
            kind="nightly",
            as_of=done,
            book="paper",
            live=True,
            started_at=done,
            finished_at=done,
            status="done",
            banner_mode="NORMAL",
            banner_headline="All clear",
        )
    )
    db_session.flush()
    monkeypatch.setattr(ni, "lock_held", lambda *a, **k: False)
    rows = _jobs_rows(monkeypatch, _rec("running", target=expected), {}, db_session)
    assert rows["brain_nightly"]["interrupted_text"] is None
    # and the digest and the daily check agree with it
    assert ops_digest._nightly_interrupted(db_session, datetime.combine(expected, done.timetz(), IST)) is None


def test_admin_jobs_still_loads_with_no_label_when_the_database_read_fails(monkeypatch, db_session):
    def boom(db):
        raise RuntimeError("database is down")

    monkeypatch.setattr(ni, "lock_held", lambda *a, **k: False)
    monkeypatch.setattr(ni, "finished_day", boom)
    expected = last_closed_trading_day(datetime.now(UTC))
    rows = _jobs_rows(monkeypatch, _rec("running", target=expected), {}, db_session)
    assert rows and all(r["interrupted_text"] is None for r in rows.values())


def test_admin_jobs_has_no_label_when_nothing_is_wrong(monkeypatch, db_session):
    expected = last_closed_trading_day(datetime.now(UTC))
    rows = _jobs_rows(monkeypatch, _rec("done", target=expected), {}, db_session)
    assert rows["brain_nightly"]["interrupted_text"] is None
    rows = _jobs_rows(monkeypatch, None, {}, db_session)
    assert rows["brain_nightly"]["interrupted_text"] is None


# --- observability only ---------------------------------------------------------------------------
def test_the_helper_writes_nothing(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("must not write")

    monkeypatch.setattr(heartbeat, "write_last_scan", boom)
    monkeypatch.setattr(heartbeat, "read_last_scan", lambda: _rec("running"))
    assert ni.current(FRI, verdict=_verdict("on_time")) == "running"


# --- a run that is live right now is never "interrupted" (Major from review) ---------------------------
class _Svc:
    @staticmethod
    def health(db):
        return {"last_nightly_ok": None, "failed_runs_7d": 0, "data": {"fresh": True}, "stale_count": 0}


NOW_1750 = datetime(2026, 11, 13, 12, 20, tzinfo=UTC)  # 17:50 IST
EXPECTED_FRI = FRI


def test_a_live_run_is_not_labelled_in_the_digest(monkeypatch, db_session, verdict):
    monkeypatch.setattr(heartbeat, "read_last_scan", lambda: _rec("running"))
    monkeypatch.setattr(ni, "lock_held", lambda *a, **k: True)  # the brain-run lock is held: a run is live
    body = ops_digest.build_digest(db_session, datetime(2026, 11, 13, 10, 25, tzinfo=UTC))  # 15:55 IST
    assert body["brain"]["nightly_interrupted"] is None
    assert not any("interrupted" in line for line in body["needs_attention"])


def test_a_live_run_is_not_labelled_in_the_daily_check_or_telegram(monkeypatch, db_session, verdict):
    monkeypatch.setattr(heartbeat, "read_last_scan", lambda: _rec("running"))
    monkeypatch.setattr(ni, "lock_held", lambda *a, **k: True)
    checks = weekly._health_checks(_Svc, db_session, FRI, datetime(2026, 11, 13, 10, 25, tzinfo=UTC))
    nightly = next(c for c in checks if c["name"] == "Nightly run")
    assert "interrupted" not in nightly["detail"]
    msg = daily.message_if_problem(
        {"day": "2026-11-13", "status": "check", "checks": [nightly], "intraday": {}}
    )
    assert "interrupted" not in msg


def test_a_cut_off_run_is_labelled_whatever_the_verdict_says(monkeypatch, db_session, verdict):
    monkeypatch.setattr(heartbeat, "read_last_scan", lambda: _rec("running"))
    verdict("overdue")
    assert "interrupted" in ops_digest.build_digest(db_session, NOW_1750)["brain"]["nightly_interrupted"]


@pytest.mark.parametrize("state", ["on_time", "not_due", "running", "unknown", "failed"])
def test_missing_follow_up_is_not_reported_unless_the_job_is_late(state, verdict):
    verdict(state)
    assert ni.current(FRI, now=NOW_1750) is None  # scan complete, no follow-up state, job not late


@pytest.mark.parametrize("state", ["overdue", "never_ran"])
def test_missing_follow_up_is_reported_when_the_job_is_late(state, monkeypatch, verdict):
    monkeypatch.setattr(heartbeat, "read_last_scan", lambda: _rec())
    verdict(state)
    assert ni.current(FRI, now=NOW_1750) == "missing"


def test_an_unreadable_verdict_gives_no_label(monkeypatch, verdict):
    monkeypatch.setattr(heartbeat, "read_last_scan", lambda: _rec("running"))
    verdict(None)
    assert ni.current(FRI, now=NOW_1750) is None


def test_scan_complete_at_1547_with_no_follow_up_state_gives_no_label(monkeypatch):
    """End to end with the real on-time rule: the 15:50 slot is not here yet; yesterday's run is on record."""
    from swing_trade_ml.services import job_overdue
    from swing_trade_ml.workers import job_runs

    scheduler = importlib.import_module("swing_trade_ml.workers.scheduler")

    now = datetime(2026, 11, 13, 15, 47, tzinfo=IST).astimezone(UTC)
    trigger = "cron[day_of_week='mon-fri', hour='15', minute='50']"
    yesterday = datetime(2026, 11, 12, 15, 50, tzinfo=IST).astimezone(UTC).isoformat()
    run = {"last_started_at": yesterday, "last_status": "ok"}
    monkeypatch.setattr(scheduler, "list_jobs", lambda: [{"id": "brain_nightly", "trigger": trigger}])
    monkeypatch.setattr(job_runs, "read_runs", lambda: ({"brain_nightly": run}, True))
    monkeypatch.setattr(heartbeat, "is_alive", lambda: True)
    monkeypatch.setattr(heartbeat, "read_last_scan", lambda: _rec())
    assert ni.job_verdict(now)["on_time_state"] == job_overdue.ON_TIME
    assert ni.current(FRI, now=now) is None


def test_the_real_rule_reports_missing_once_the_slot_is_missed(monkeypatch):
    from swing_trade_ml.workers import job_runs

    scheduler = importlib.import_module("swing_trade_ml.workers.scheduler")

    now = datetime(2026, 11, 13, 17, 0, tzinfo=IST).astimezone(UTC)
    trigger = "cron[day_of_week='mon-fri', hour='15', minute='50']"
    yesterday = datetime(2026, 11, 12, 15, 50, tzinfo=IST).astimezone(UTC).isoformat()
    monkeypatch.setattr(scheduler, "list_jobs", lambda: [{"id": "brain_nightly", "trigger": trigger}])
    monkeypatch.setattr(
        job_runs, "read_runs", lambda: ({"brain_nightly": {"last_started_at": yesterday}}, True)
    )
    monkeypatch.setattr(heartbeat, "is_alive", lambda: True)
    monkeypatch.setattr(heartbeat, "read_last_scan", lambda: _rec())
    assert ni.current(FRI, now=now) == "missing"


# --- the authoritative live signal: the brain-run advisory lock (second review round) ------------
def _real_world(monkeypatch, *, running_since, now):
    """The real job_on_time rule on a worker that was killed at 16:00 mid-nightly and restarted the same day:
    Redis still says it started at 15:50:05 and is 'running since' then."""
    from swing_trade_ml.workers import job_runs

    scheduler = importlib.import_module("swing_trade_ml.workers.scheduler")
    trigger = "cron[day_of_week='mon-fri', hour='15', minute='50']"
    run = {"last_started_at": running_since, "running_since": running_since, "last_status": None}
    monkeypatch.setattr(scheduler, "list_jobs", lambda: [{"id": "brain_nightly", "trigger": trigger}])
    monkeypatch.setattr(job_runs, "read_runs", lambda: ({"brain_nightly": run}, True))
    monkeypatch.setattr(heartbeat, "is_alive", lambda: True)
    monkeypatch.setattr(heartbeat, "read_last_scan", lambda: _rec("running"))


def test_a_same_day_leftover_running_since_does_not_hide_a_killed_run(monkeypatch):
    """job_on_time says RUNNING for ever here (the leftover is after today's start). The lock decides."""
    now = datetime(2026, 11, 13, 17, 50, tzinfo=IST).astimezone(UTC)
    _real_world(
        monkeypatch,
        running_since=datetime(2026, 11, 13, 15, 50, 5, tzinfo=IST).astimezone(UTC).isoformat(),
        now=now,
    )
    assert ni.job_verdict(now)["on_time_state"] == "running"  # the trap: Redis alone cannot tell
    monkeypatch.setattr(
        ni, "lock_held", lambda *a, **k: False
    )  # the process is gone: Postgres freed the lock
    assert ni.current(FRI, now=now) == "running"


def test_while_the_lock_is_held_the_run_is_live_and_not_labelled(monkeypatch):
    now = datetime(2026, 11, 13, 15, 55, tzinfo=IST).astimezone(UTC)
    _real_world(
        monkeypatch,
        running_since=datetime(2026, 11, 13, 15, 50, 5, tzinfo=IST).astimezone(UTC).isoformat(),
        now=now,
    )
    monkeypatch.setattr(ni, "lock_held", lambda *a, **k: True)
    assert ni.current(FRI, now=now) is None


def test_if_the_lock_cannot_be_read_there_is_no_label(monkeypatch):
    monkeypatch.setattr(heartbeat, "read_last_scan", lambda: _rec("running"))
    monkeypatch.setattr(ni, "lock_held", lambda *a, **k: None)
    assert ni.current(FRI, now=NOW_1750, verdict=_verdict("overdue")) is None


def test_lock_held_sees_a_real_postgres_advisory_lock_without_taking_it(db_engine):
    from sqlalchemy import text

    from swing_trade_ml.brain import queue as brain_queue
    from swing_trade_ml.core.config import settings

    assert ni.lock_held() is False
    key = brain_queue._lock_key("nightly", settings.TRADING_MODE)
    holder = db_engine.connect()
    try:
        assert holder.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": key}).scalar()
        assert ni.lock_held() is True
        # a different kind or book is not the nightly
        other = brain_queue._lock_key("nightly", settings.TRADING_MODE + "-other")
        assert holder.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": other}).scalar()
    finally:
        holder.execute(text("SELECT pg_advisory_unlock_all()"))
        holder.close()
    assert ni.lock_held() is False  # and our read never took it: a later run can still take it
    with brain_queue.run_lock("nightly", settings.TRADING_MODE):
        assert ni.lock_held() is True
