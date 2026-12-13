"""A market-feed run in which one feed failed is recorded as failed, not "ok" (#917 review finding).

The feed job keeps going when one feed fails, so the others still load, and sends a Telegram alert.
Before this fix the run was still recorded "ok", so the data-freshness check read a blocked results
calendar as a feed that "ran and found nothing new" (`ok_quiet`) instead of `stale`. A feed that failed
must never look healthy.
"""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from apscheduler.events import EVENT_JOB_EXECUTED, EVENT_JOB_SUBMITTED

from swing_trade_ml.services import market_feeds, source_freshness
from swing_trade_ml.workers import job_runs, jobs

JOB_ID = "daily_market_feeds_morning"


@pytest.fixture
def recorder(monkeypatch):
    """A real run recorder (no Redis: nothing is flushed) standing in for the worker's."""
    rec = job_runs.JobRunRecorder(client_factory=lambda: None)
    monkeypatch.setattr(job_runs, "recorder", rec)
    return rec


@pytest.fixture
def feed_job(monkeypatch):
    """The morning feed job with the NSE loads replaced: `errors` decides which feeds fail."""
    sent: list[str] = []
    state = {"errors": {}}

    def run_daily_feeds(db, today=None):
        return market_feeds.FeedRun(added={"restrictions": 3}, errors=dict(state["errors"]))

    monkeypatch.setattr(market_feeds, "run_daily_feeds", run_daily_feeds)
    monkeypatch.setattr(market_feeds, "backfill_history_step", lambda db: {})
    monkeypatch.setattr(jobs, "session_scope", lambda: contextlib.nullcontext(SimpleNamespace()))
    monkeypatch.setattr(jobs.notifier, "send_sync", lambda text, *a, **k: sent.append(text))
    return state, sent


def _run_once(recorder: job_runs.JobRunRecorder) -> dict:
    """Submit, run and finish one morning run on this thread, the way the scheduler's listener sees it."""
    scheduled = datetime.now(UTC) - timedelta(seconds=1)
    recorder.listener(
        SimpleNamespace(code=EVENT_JOB_SUBMITTED, job_id=JOB_ID, scheduled_run_times=[scheduled])
    )
    jobs.job_daily_market_feeds()
    recorder.listener(SimpleNamespace(code=EVENT_JOB_EXECUTED, job_id=JOB_ID, scheduled_run_time=scheduled))
    return recorder.snapshot(JOB_ID)


def test_a_run_where_the_results_calendar_failed_is_recorded_failed(recorder, feed_job):
    state, sent = feed_job
    state["errors"] = {"upcoming_events": "HttpError: NSE answered 403"}

    record = _run_once(recorder)

    assert record["last_status"] == "failed"
    assert record["last_error_kind"] == "MarketFeedError"
    assert len(sent) == 1 and "upcoming_events" in sent[0]  # the alert is unchanged: one message


def test_the_freshness_check_does_not_read_that_run_as_ran_fine(recorder, feed_job):
    state, _sent = feed_job
    state["errors"] = {"upcoming_events": "HttpError: NSE answered 403"}

    record = _run_once(recorder)
    today = datetime.now(UTC).date()

    ran, why_not = source_freshness._feed_ran_since(record, today - timedelta(days=1))
    assert ran is False and "failed" in why_not


def test_control_a_run_with_no_feed_errors_stays_ok(recorder, feed_job):
    _state, sent = feed_job

    record = _run_once(recorder)

    assert record["last_status"] == "ok" and record["last_error_kind"] is None
    assert sent == []


def test_the_error_names_the_failed_feeds_without_their_messages():
    err = jobs.MarketFeedError.from_errors(
        {"upcoming_events": "403 https://nse.test/x?token=y", "deals": "boom"}
    )
    assert str(err) == "feeds failed: deals, upcoming_events"
    assert "token" not in str(err)
