# ruff: noqa: E501 (long plain-English text)
"""D7 option B (owner, 21 Dec 2026): a past `as_of` earlier than the end of its India-time day is REJECTED, never moved.

An intraday past time would read that day's final prices (the stored daily bar is the whole day's), so it would look
ahead. Allowed: exactly the end of an IST day (23:59 IST), any time on today's IST date (that is the present), and no
as_of (live). Checked at the four places that take a time: POST /brain/runs, brain.queue.request_run, the CLI
`brain run --as-of` and GET /brain/data-quality/{symbol}?as_of=.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select

from swing_trade_ml.brain import asof_guard as g
from swing_trade_ml.brain import queue
from swing_trade_ml.db.models.brain import BrainRun

IST = ZoneInfo("Asia/Kolkata")
HEADERS = {"X-API-Key": "test-api-key"}
NOW = datetime(2026, 12, 21, 11, 0, tzinfo=IST)  # Monday 11:00 IST: "today" is 21 Dec
PAST_INTRADAY = datetime(2026, 12, 18, 10, 0, tzinfo=IST)
PAST_END = datetime(2026, 12, 18, 23, 59, tzinfo=IST)


# --- the one helper ----------------------------------------------------------------------------------
def test_a_past_intraday_time_is_rejected_with_the_plain_message():
    with pytest.raises(g.IntradayPastAsOfError) as err:
        g.check_past_as_of(PAST_INTRADAY, now=NOW)
    assert "23:59 IST" in str(err.value) and "final prices" in str(err.value)


def test_the_end_of_a_past_ist_day_is_accepted_and_returned_unchanged():
    assert g.check_past_as_of(PAST_END, now=NOW) == PAST_END
    assert g.check_past_as_of(
        datetime(2026, 12, 18, 23, 59, 59, 999999, tzinfo=IST), now=NOW
    )  # the last instant


def test_midnight_that_starts_a_past_day_is_rejected():
    with pytest.raises(g.IntradayPastAsOfError):
        g.check_past_as_of(
            datetime(2026, 12, 19, 0, 0, tzinfo=IST), now=NOW
        )  # 00:00 of 19 Dec, now is 21 Dec


def test_an_earlier_time_today_is_past_and_refused_it_would_read_todays_final_bar():
    at_18 = datetime(2026, 12, 21, 18, 0, tzinfo=IST)  # after the close: today's daily bar is final
    with pytest.raises(g.IntradayPastAsOfError):
        g.check_past_as_of(datetime(2026, 12, 21, 10, 0, tzinfo=IST), now=at_18)
    with pytest.raises(g.IntradayPastAsOfError):
        g.check_past_as_of(datetime(2026, 12, 21, 3, 0, tzinfo=IST), now=NOW)


def test_a_time_within_the_tolerance_of_now_is_the_present_and_accepted():
    ten = datetime(2026, 12, 21, 10, 0, tzinfo=IST)
    assert g.check_past_as_of(ten, now=ten + timedelta(seconds=30))  # clock skew / request time
    assert g.check_past_as_of(ten, now=ten + g.PRESENT_TOLERANCE)  # exactly at the edge
    with pytest.raises(g.IntradayPastAsOfError):
        g.check_past_as_of(ten, now=ten + g.PRESENT_TOLERANCE + timedelta(seconds=1))


def test_a_future_time_is_accepted():
    assert g.check_past_as_of(datetime(2026, 12, 21, 15, 0, tzinfo=IST), now=NOW)
    assert g.check_past_as_of(datetime(2026, 12, 22, 10, 0, tzinfo=IST), now=NOW)


def test_the_tolerance_is_five_minutes():
    assert timedelta(minutes=5) == g.PRESENT_TOLERANCE


def test_no_as_of_means_live_and_is_unaffected():
    assert g.check_past_as_of(None, now=NOW) is None


def test_a_naive_time_is_india_time_not_the_servers():
    with pytest.raises(g.IntradayPastAsOfError):
        g.check_past_as_of(datetime(2026, 12, 18, 10, 0), now=NOW)  # 10:00 IST on a past day
    out = g.check_past_as_of(datetime(2026, 12, 18, 23, 59), now=NOW)
    assert out == PAST_END and out.tzinfo is not None


def test_a_utc_input_is_judged_by_its_india_time():
    # 18:29 UTC on 18 Dec is 23:59 IST: the end of that IST day, accepted
    assert g.check_past_as_of(datetime(2026, 12, 18, 18, 29, tzinfo=UTC), now=NOW)
    # 18:28 UTC is 23:58 IST: one minute short of the end, rejected
    with pytest.raises(g.IntradayPastAsOfError):
        g.check_past_as_of(datetime(2026, 12, 18, 18, 28, tzinfo=UTC), now=NOW)
    # 18:30 UTC on 18 Dec is 00:00 IST on the 19th: a past day's midnight, rejected
    with pytest.raises(g.IntradayPastAsOfError):
        g.check_past_as_of(datetime(2026, 12, 18, 18, 30, tzinfo=UTC), now=NOW)


def test_today_is_judged_in_india_time_across_the_utc_date_change():
    late = datetime(2026, 12, 21, 20, 0, tzinfo=UTC)  # 01:30 IST on 22 Dec: "today" is 22 Dec in India
    with pytest.raises(g.IntradayPastAsOfError):
        g.check_past_as_of(datetime(2026, 12, 21, 10, 0, tzinfo=IST), now=late)
    assert g.check_past_as_of(
        datetime(2026, 12, 22, 1, 28, tzinfo=IST), now=late
    )  # 2 minutes ago: the present


# --- the CLI string ----------------------------------------------------------------------------------
def test_cli_date_only_still_means_the_end_of_that_day():
    assert g.parse_cli_as_of("2026-12-18", now=NOW) == PAST_END.astimezone(UTC)


def test_cli_with_a_time_uses_that_exact_time_never_a_later_one():
    with pytest.raises(g.IntradayPastAsOfError):
        g.parse_cli_as_of("2026-12-18T10:00", now=NOW)
    assert g.parse_cli_as_of("2026-12-18T23:59", now=NOW) == PAST_END.astimezone(UTC)
    with pytest.raises(g.IntradayPastAsOfError):
        g.parse_cli_as_of("2026-12-21T10:00", now=NOW)  # today, but an hour ago: past
    todays = g.parse_cli_as_of("2026-12-21T10:58", now=NOW)  # two minutes ago: the present
    assert todays == datetime(2026, 12, 21, 10, 58, tzinfo=IST).astimezone(UTC)  # not moved to 23:59


def test_cli_none_is_live():
    assert g.parse_cli_as_of(None, now=NOW) is None and g.parse_cli_as_of("", now=NOW) is None


# --- the four places ---------------------------------------------------------------------------------
def _runs(db):
    db.expire_all()
    return db.scalar(select(func.count()).select_from(BrainRun))


def test_post_runs_rejects_a_past_intraday_time_and_queues_nothing(client, db_session):
    before = _runs(db_session)
    r = client.post(
        "/api/v1/brain/runs", json={"kind": "nightly", "as_of": "2020-01-02T10:00:00+05:30"}, headers=HEADERS
    )
    assert r.status_code == 422
    assert "23:59 IST" in r.text
    assert _runs(db_session) == before


def test_post_runs_rejects_a_naive_past_intraday_time_as_india_time(client, db_session):
    r = client.post(
        "/api/v1/brain/runs", json={"kind": "nightly", "as_of": "2020-01-02T10:00:00"}, headers=HEADERS
    )
    assert r.status_code == 422


def test_post_runs_accepts_the_end_of_a_past_day(client, db_session):
    r = client.post(
        "/api/v1/brain/runs", json={"kind": "nightly", "as_of": "2020-01-02T23:59:00+05:30"}, headers=HEADERS
    )
    assert r.status_code == 202, r.text


def test_post_runs_accepts_an_intraday_time_today_and_a_live_run(client, db_session):
    today = (datetime.now(IST) - timedelta(seconds=30)).isoformat()  # the present: within the tolerance
    assert (
        client.post(
            "/api/v1/brain/runs", json={"kind": "intraday", "as_of": today}, headers=HEADERS
        ).status_code
        == 202
    )
    assert client.post("/api/v1/brain/runs", json={"kind": "why"}, headers=HEADERS).status_code == 202


def test_request_run_rejects_a_past_intraday_time_before_it_queues(db_session):
    before = _runs(db_session)
    with pytest.raises(g.IntradayPastAsOfError):
        queue.request_run(db_session, kind="nightly", as_of=datetime(2020, 1, 2, 10, 0, tzinfo=IST))
    assert _runs(db_session) == before


def test_request_run_accepts_the_end_of_a_past_day_and_live(db_session):
    run, _ = queue.request_run(db_session, kind="nightly", as_of=datetime(2020, 1, 2, 23, 59, tzinfo=IST))
    assert run.live is False
    live, _ = queue.request_run(db_session, kind="intraday")
    assert live.live is True


def test_data_quality_rejects_a_past_intraday_as_of(client):
    r = client.get("/api/v1/brain/data-quality/ANY?as_of=2020-01-02T10:00:00", headers=HEADERS)
    assert r.status_code == 422 and "23:59 IST" in r.text


def test_data_quality_accepts_the_end_of_a_past_day_and_live(client):
    assert (
        client.get("/api/v1/brain/data-quality/ANY?as_of=2020-01-02T23:59:00", headers=HEADERS).status_code
        == 200
    )
    assert client.get("/api/v1/brain/data-quality/ANY", headers=HEADERS).status_code == 200


def test_the_replay_week_end_of_day_is_accepted_by_the_rule():
    from swing_trade_ml.brain.replay_week import as_of_end_of_ist_day

    day = (datetime.now(IST) - timedelta(days=10)).date()
    assert g.check_past_as_of(as_of_end_of_ist_day(day))


def test_the_cli_run_command_refuses_a_past_intraday_time_and_runs_nothing(capsys):
    from swing_trade_ml.cli import build_parser, cmd_brain

    args = build_parser().parse_args(["brain", "run", "--as-of", "2020-01-02T10:00"])
    assert cmd_brain(args) == 1
    assert "23:59 IST" in capsys.readouterr().err
