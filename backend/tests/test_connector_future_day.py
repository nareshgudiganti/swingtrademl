# ruff: noqa: E501 (long plain-English test text)
"""#259 g4: a connector that reports a newest day AFTER the run date is flagged, never trusted as fresh.

The connector contract (brain/connectors.py) says `latest(db, upto)` answers "the newest day on or before `upto`".
A connector that breaks it (its own query, not the shared helper) used to look perfectly fresh. Now every
connector is bounded at construction: a day after the run reads as "no usable day" (the same as an empty feed),
and the connector status says why in plain words. Caution only: a future day can make a feed look worse, never
better. Fictional feeds, no database rows needed except where stated.
"""

from __future__ import annotations

from datetime import date

from swing_trade_ml.brain import connectors
from swing_trade_ml.brain.connectors import FeedSource, _latest
from swing_trade_ml.db.models.feeds import DailyDelivery

RUN = date(2026, 9, 25)
FUTURE = date(2026, 10, 30)


def test_a_day_after_the_run_date_is_not_used_as_the_feeds_latest_day():
    feed = FeedSource("licensed news", lambda db, upto: FUTURE)
    assert feed.latest(None, RUN) is None


def test_a_day_on_or_before_the_run_date_is_passed_through_unchanged():
    assert FeedSource("licensed news", lambda db, upto: RUN).latest(None, RUN) == RUN
    assert FeedSource("licensed news", lambda db, upto: date(2026, 9, 1)).latest(None, RUN) == date(
        2026, 9, 1
    )
    assert FeedSource("licensed news", lambda db, upto: None).latest(None, RUN) is None


def test_the_connector_status_says_in_plain_words_why_the_day_is_not_trusted(monkeypatch):
    monkeypatch.setattr(connectors, "FEEDS", (FeedSource("licensed news", lambda db, upto: FUTURE),))
    [status] = connectors.connector_status(None, RUN)
    assert status["name"] == "licensed news" and status["latest"] is None
    assert (
        status["note"]
        == "It reported 30 Oct 2026, after the run date (25 Sep 2026), so that day is not trusted."
    )


def test_a_healthy_feed_has_no_note(monkeypatch):
    monkeypatch.setattr(connectors, "FEEDS", (FeedSource("licensed news", lambda db, upto: RUN),))
    assert connectors.connector_status(None, RUN) == [{"name": "licensed news", "latest": RUN.isoformat()}]


def test_a_future_day_makes_readiness_more_careful_never_less(monkeypatch):
    monkeypatch.setattr(connectors, "FEEDS", (FeedSource("licensed news", lambda db, upto: FUTURE),))
    assert connectors.feed_readiness(None, ("CNFUT",), RUN) == {"CNFUT": "PARTIAL"}
    monkeypatch.setattr(connectors, "FEEDS", (FeedSource("licensed news", lambda db, upto: RUN),))
    assert connectors.feed_readiness(None, ("CNFUT",), RUN) == {"CNFUT": "READY"}


def test_rebuilding_a_feed_from_another_keeps_one_bound_and_the_raw_answer(monkeypatch):
    first = FeedSource("licensed news", lambda db, upto: FUTURE)
    again = FeedSource("licensed news", first.latest)
    assert again.latest(None, RUN) is None
    assert again.reported(None, RUN) == FUTURE  # the connector's own answer, for the plain-words note


def test_the_shared_helper_still_reads_the_newest_row_on_or_before_the_run(db_session):
    db_session.add(DailyDelivery(symbol="CNFUTD", series="EQ", trade_date=RUN, delivery_pct=50.0))
    db_session.add(DailyDelivery(symbol="CNFUTD", series="EQ", trade_date=FUTURE, delivery_pct=50.0))
    db_session.flush()
    assert FeedSource("delivery", _latest(DailyDelivery.trade_date)).latest(db_session, RUN) == RUN


def test_the_real_feeds_are_bounded():
    for feed in connectors.FEEDS:
        assert feed.reported is not feed.latest
