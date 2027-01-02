"""V2-M01-T09 S3: detect-only. A different value from NSE for a stored row is counted and reported.

The stored value is NOT changed (first write still wins; keeping revisions would need a migration, a separate
owner decision). Only the difference is noticed: a log line, and per-feed counts on the job's last-run record,
which the owner reads at GET /admin/jobs/feed-revisions (latest run of each job only).
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from apscheduler.events import EVENT_JOB_EXECUTED
from sqlalchemy import select

from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.feeds import DailyDelivery, InstitutionalFlow, TradingRestriction, UpcomingEvent
from swing_trade_ml.db.models.session import User
from swing_trade_ml.services import market_feeds, service_keys
from swing_trade_ml.workers import job_runs
from swing_trade_ml.workers.job_runs import JobRunRecorder

TODAY = date(2026, 9, 21)
SPLIT = lambda ratio: json.dumps(  # noqa: E731
    [{"symbol": "REVX", "subject": f"Stock Split From Rs.10/- To Rs.{ratio}/-", "exDate": "25-Sep-2026"}]
).encode()


def _feed(monkeypatch, payload_by_marker: dict[str, bytes], default: bytes | None = b"[]"):
    def fetch(url: str):
        for marker, body in payload_by_marker.items():
            if marker in url:
                return body
        return default

    monkeypatch.setattr(market_feeds, "fetch", fetch)


def test_a_changed_corporate_action_ratio_is_counted_and_the_stored_text_is_kept(db_session, monkeypatch):
    _feed(monkeypatch, {"corporates-corporateActions": SPLIT(5)})
    first: dict[str, int] = {}
    market_feeds.load_upcoming_events(db_session, TODAY, revisions=first)
    assert first.get("upcoming_events", 0) == 0
    _feed(monkeypatch, {"corporates-corporateActions": SPLIT(2)})  # NSE now says a different ratio
    again: dict[str, int] = {}
    market_feeds.load_upcoming_events(db_session, TODAY, revisions=again)
    assert again["upcoming_events"] == 1
    stored = db_session.scalars(select(UpcomingEvent).where(UpcomingEvent.symbol == "REVX")).all()
    assert len(stored) == 1 and "Rs.5/-" in stored[0].detail  # first write still wins


def test_an_identical_reload_and_a_new_row_are_not_revisions(db_session, monkeypatch):
    _feed(monkeypatch, {"corporates-corporateActions": SPLIT(5)})
    market_feeds.load_upcoming_events(db_session, TODAY)
    seen: dict[str, int] = {}
    market_feeds.load_upcoming_events(db_session, TODAY, revisions=seen)  # same again
    assert seen.get("upcoming_events", 0) == 0
    other = json.dumps([{"symbol": "NEWX", "subject": "Bonus 1:1", "exDate": "26-Sep-2026"}]).encode()
    _feed(monkeypatch, {"corporates-corporateActions": other})
    fresh: dict[str, int] = {}
    market_feeds.load_upcoming_events(db_session, TODAY, revisions=fresh)
    assert fresh.get("upcoming_events", 0) == 0  # a brand-new row is not a revision


def _flows(net: str) -> bytes:
    return json.dumps(
        [
            {
                "buyValue": "100.0",
                "category": "FII/FPI",
                "date": "18-Sep-2026",
                "netValue": net,
                "sellValue": "50.0",
            }
        ]
    ).encode()


def test_a_changed_flow_value_is_counted_and_not_applied(db_session, monkeypatch):
    _feed(monkeypatch, {"fiidii": _flows("50.0")})
    market_feeds.load_fii_dii(db_session)
    _feed(monkeypatch, {"fiidii": _flows("55.5")})
    seen: dict[str, int] = {}
    market_feeds.load_fii_dii(db_session, revisions=seen)
    assert seen["institutional_flows"] == 1
    (row,) = db_session.scalars(select(InstitutionalFlow)).all()
    assert row.net_value == 50.0


def test_a_changed_surveillance_stage_is_counted(db_session, monkeypatch):
    def asm(stage):
        body = {"longterm": {"data": [{"symbol": "ASMX", "asmSurvIndicator": stage}]}}
        return json.dumps(body).encode()

    _feed(monkeypatch, {"reportASM": asm("Stage I")}, default=None)
    market_feeds.load_restrictions(db_session, TODAY)
    _feed(monkeypatch, {"reportASM": asm("Stage II")}, default=None)
    seen: dict[str, int] = {}
    market_feeds.load_restrictions(db_session, TODAY, revisions=seen)
    assert seen["restrictions"] == 1
    (row,) = db_session.scalars(select(TradingRestriction).where(TradingRestriction.symbol == "ASMX")).all()
    assert row.stage == "Stage I"


BHAV = (
    b"SYMBOL, SERIES, DATE1, PREV_CLOSE, OPEN_PRICE, HIGH_PRICE, LOW_PRICE, LAST_PRICE, CLOSE_PRICE,"
    b" AVG_PRICE, TTL_TRD_QNTY, TURNOVER_LACS, NO_OF_TRADES, DELIV_QTY, DELIV_PER\n"
    b"REVD, EQ, 18-Sep-2026, 100, 100, 101, 99, 100, %s, 100, 1000, 1.0, 10, 500, 50.0\n"
)


def test_a_changed_close_in_a_reloaded_bhavcopy_is_counted_and_not_applied(db_session, monkeypatch):
    monkeypatch.setattr(market_feeds, "fetch", lambda url: BHAV % b"100.0")
    market_feeds.load_bhavcopy(db_session, date(2026, 9, 18))
    monkeypatch.setattr(market_feeds, "fetch", lambda url: BHAV % b"97.5")
    seen: dict[str, int] = {}
    market_feeds.load_bhavcopy(db_session, date(2026, 9, 18), revisions=seen)
    assert seen["delivery"] == 1
    (row,) = db_session.scalars(select(DailyDelivery).where(DailyDelivery.symbol == "REVD")).all()
    assert row.close_price == 100.0


def test_the_daily_run_reports_revisions_and_a_failure_to_detect_never_breaks_a_feed(db_session, monkeypatch):
    _feed(monkeypatch, {"fiidii": _flows("50.0")}, default=None)
    market_feeds.run_daily_feeds(db_session, today=TODAY)
    _feed(monkeypatch, {"fiidii": _flows("60.0")}, default=None)
    run = market_feeds.run_daily_feeds(db_session, today=TODAY)
    assert run.revised.get("institutional_flows") == 1 and not run.errors

    monkeypatch.setattr(
        market_feeds, "_stored_rows", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    )
    _feed(monkeypatch, {"fiidii": _flows("70.0")}, default=None)
    broken = market_feeds.run_daily_feeds(db_session, today=TODAY)
    assert not broken.errors and broken.revised.get("institutional_flows", 0) == 0


def test_only_a_real_comparison_is_recorded_so_zero_never_means_unchecked(db_session, monkeypatch):
    _feed(monkeypatch, {"corporates-corporateActions": SPLIT(5)})
    fresh: dict[str, int] = {}
    market_feeds.load_upcoming_events(db_session, TODAY, revisions=fresh)
    assert "upcoming_events" not in fresh  # nothing was stored yet: nothing was compared
    same: dict[str, int] = {}
    market_feeds.load_upcoming_events(db_session, TODAY, revisions=same)
    assert same == {"upcoming_events": 0}
    monkeypatch.setattr(
        market_feeds, "_stored_rows", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    )
    failed: dict[str, int] = {}
    market_feeds.load_upcoming_events(db_session, TODAY, revisions=failed)  # must not raise
    assert failed == {}


def _run_job(monkeypatch, revised: dict[str, int]):
    from swing_trade_ml.workers import jobs

    counts: list[dict] = []
    notes: list[str] = []
    monkeypatch.setattr(job_runs, "note_counts", lambda c: counts.append(c))
    monkeypatch.setattr(job_runs, "note_detail", lambda text: notes.append(text))
    monkeypatch.setattr(market_feeds, "run_daily_feeds", lambda db: market_feeds.FeedRun(revised=revised))
    monkeypatch.setattr(market_feeds, "backfill_history_step", lambda db: {})
    jobs.job_daily_market_feeds(final=False)
    return counts, notes


def test_the_job_records_the_counts_and_never_marks_the_run_as_skipped(db_session, monkeypatch):
    # A last-run note means "ran but skipped its work" in Admin > Jobs and the ops digest, so none is left.
    counts, notes = _run_job(monkeypatch, {"upcoming_events": 2, "restrictions": 0})
    assert counts == [{"upcoming_events": 2, "restrictions": 0}]
    assert notes == []


def test_the_job_records_an_empty_result_when_nothing_could_be_compared(db_session, monkeypatch):
    assert _run_job(monkeypatch, {}) == ([{}], [])


# ----------------------------------------------------------- the last-run record --


def _finish(recorder, job_id: str, at):
    recorder.listener(SimpleNamespace(code=EVENT_JOB_EXECUTED, job_id=job_id, scheduled_run_time=at))


def test_counts_stay_on_the_run_even_when_it_failed_and_the_next_run_clears_them():
    rec = JobRunRecorder()
    started = datetime.now(UTC) - timedelta(seconds=1)
    rec.note_counts({"institutional_flows": 1})
    rec.note_failure(RuntimeError("one feed failed"))
    _finish(rec, "daily_market_feeds", started)
    snap = rec.snapshot("daily_market_feeds")
    assert snap["last_status"] == "failed" and snap["last_counts"] == {"institutional_flows": 1}
    assert snap["last_note"] is None
    _finish(rec, "daily_market_feeds", datetime.now(UTC))
    assert rec.snapshot("daily_market_feeds")["last_counts"] is None


# ------------------------------------------------------------------ owner route --

URL = "/api/v1/admin/jobs/feed-revisions"
OWNER_KEY = {"X-API-Key": "test-api-key"}


def _records(monkeypatch, records: dict, available: bool = True):
    monkeypatch.setattr(job_runs, "read_runs", lambda *a, **k: (records, available))


def _token(db_session, role: str) -> dict[str, str]:
    user = User(username=f"tm048-{role}", hashed_password="x", is_active=True, role=role, plan="free")
    db_session.add(user)
    db_session.flush()
    return {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id})}"}


def test_the_owner_sees_per_feed_counts_of_each_latest_run(client, db_session, monkeypatch):
    _records(
        monkeypatch,
        {
            "daily_market_feeds": {
                "last_finished_at": "2026-12-23T13:50:00+00:00",
                "last_counts": {"institutional_flows": 1, "upcoming_events": 2, "restrictions": 0},
            },
            # A run recorded before counts existed.
            "daily_market_feeds_morning": {"last_finished_at": "2026-12-23T03:00:00+00:00"},
        },
    )
    assert client.get(URL, headers=_token(db_session, "owner")).status_code == 200
    r = client.get(URL, headers=OWNER_KEY)
    assert r.status_code == 200
    runs = {x["job_id"]: x for x in r.json()["runs"]}
    assert list(runs) == ["daily_market_feeds_morning", "daily_market_feeds", "daily_market_feeds_final"]
    evening = runs["daily_market_feeds"]
    assert evening["recorded"] and evening["total"] == 3
    assert evening["finished_at"] == "2026-12-23T13:50:00+00:00"
    assert {f["key"]: f["count"] for f in evening["feeds"]} == {
        "delivery": None,  # not compared in this run: never shown as zero
        "institutional_flows": 1,
        "upcoming_events": 2,
        "restrictions": 0,
    }
    assert evening["summary"] == (
        "NSE sent a different value for 3 stored feed row(s); "
        "the first stored value was kept (nothing was changed)."
    )
    for job_id in ("daily_market_feeds_morning", "daily_market_feeds_final"):
        assert runs[job_id]["recorded"] is False
        assert runs[job_id]["total"] is None and runs[job_id]["summary"] is None


def test_nothing_compared_is_not_reported_as_no_differences(client, monkeypatch):
    _records(monkeypatch, {"daily_market_feeds": {"last_counts": {}}})
    run = {x["job_id"]: x for x in client.get(URL, headers=OWNER_KEY).json()["runs"]}["daily_market_feeds"]
    assert run["recorded"] is True and run["total"] is None and run["summary"] is None


def test_only_known_feeds_and_whole_numbers_are_passed_on(client, monkeypatch):
    _records(monkeypatch, {"daily_market_feeds": {"last_counts": {"restrictions": "pw=x", "other": 4}}})
    r = client.get(URL, headers=OWNER_KEY)
    assert r.status_code == 200 and "pw=x" not in r.text and '"other"' not in r.text


def test_unreadable_run_records_are_said_so(client, monkeypatch):
    _records(monkeypatch, {}, available=False)
    assert client.get(URL, headers=OWNER_KEY).json()["runs_available"] is False


@pytest.mark.parametrize("role", ["tester", "member"])
def test_a_non_owner_is_refused(client, db_session, monkeypatch, role):
    _records(monkeypatch, {})
    assert client.get(URL, headers=_token(db_session, role)).status_code == 403


@pytest.mark.parametrize("scope", ["read_status", "read_ops", "read_all"])
def test_an_ops_service_key_is_refused(client, db_session, monkeypatch, scope):
    _records(monkeypatch, {})
    key = service_keys.create_key(db_session, name=f"tm048-{scope}", scope=scope, created_by="o")[1]
    assert client.get(URL, headers={"X-API-Key": key}).status_code == 403


def test_anonymous_is_refused(client):
    assert client.get(URL).status_code == 401


# ------------------------------------------------------------------ V3-A-13 --


def test_an_unreadable_number_on_both_sides_is_not_a_change(db_session, monkeypatch):
    monkeypatch.setattr(market_feeds, "fetch", lambda url: BHAV % b"NaN")
    market_feeds.load_bhavcopy(db_session, date(2026, 9, 18))
    seen: dict[str, int] = {}
    market_feeds.load_bhavcopy(db_session, date(2026, 9, 18), revisions=seen)
    assert seen["delivery"] == 0
    monkeypatch.setattr(market_feeds, "fetch", lambda url: BHAV % b"97.5")
    market_feeds.load_bhavcopy(db_session, date(2026, 9, 18), revisions=seen)
    assert seen["delivery"] == 1  # a number where there was none is still a change


def test_the_jobs_pages_refuse_a_non_owner_by_their_own_rule():
    """Without the app's second guard (the admin route rule), the router itself must refuse."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from swing_trade_ml.api.deps import get_principal
    from swing_trade_ml.api.v1.endpoints import jobs

    app = FastAPI()
    app.include_router(jobs.router)
    app.dependency_overrides[get_principal] = lambda: SimpleNamespace(is_owner=False, is_tester=True)
    paths = [r.path for r in jobs.router.routes]
    assert "/admin/jobs/feed-revisions" in paths and len(paths) >= 4
    with TestClient(app) as alone:
        assert {p: alone.get(p).status_code for p in paths} == dict.fromkeys(paths, 403)
