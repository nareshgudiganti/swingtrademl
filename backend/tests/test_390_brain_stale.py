# ruff: noqa: E501 (long lines in test code)
"""#390: a Brain assessment (`brain_latest`, `brain_history`) carries the same `stale` / `age_sessions` as a record,
by the same rule: stale when more trading sessions than the assessment's own horizon have passed since its session.
Fictional stocks only."""

from __future__ import annotations

from datetime import datetime

import pytest

import test_s4_stock_intelligence as s4
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.services import stock_intelligence as si

LATER = datetime(2026, 12, 4, 17, 0, tzinfo=IST)  # 12 sessions after the run of 18 Nov


@pytest.fixture()
def models(db_session):
    return s4._models(db_session)


def _brain_stock(db, models, horizon):
    inst, sid = s4._ficto(db, models)
    s4._brain(db, inst, horizon)
    return sid


def test_a_brain_assessment_from_the_last_closed_session_is_not_stale(db_session, models):
    sid = _brain_stock(db_session, models, 5)
    got = si.detail(db_session, sid, now=s4.NOW, include_research=True)
    latest = got["horizons"]["5"]["brain_latest"]
    assert latest["stale"] is False and latest["age_sessions"] == 0
    assert all(i["stale"] is False for i in got["horizons"]["5"]["brain_history"])


def test_an_old_brain_assessment_is_stale_by_its_own_horizon(db_session, models):
    sid5 = _brain_stock(db_session, models, 5)
    got = si.detail(db_session, sid5, now=LATER, include_research=True)
    assert got["horizons"]["5"]["brain_latest"]["stale"] is True
    assert got["horizons"]["5"]["brain_latest"]["age_sessions"] > 5


def test_a_fifteen_day_assessment_is_still_live_at_twelve_sessions(db_session, models):
    sid15 = _brain_stock(db_session, models, 15)
    got = si.detail(db_session, sid15, now=LATER, include_research=True)
    latest = got["horizons"]["15"]["brain_latest"]
    assert latest["stale"] is False and 10 < latest["age_sessions"] <= 15


def test_the_collection_carries_it_too(db_session, models):
    sid = _brain_stock(db_session, models, 5)
    stock = si.collection(db_session, now=LATER, include_research=True, security_ids=[sid])["stocks"][0]
    assert stock["horizons"]["5"]["brain_latest"]["stale"] is True
    assert "age_sessions" in stock["horizons"]["5"]["brain_latest"]


def test_nothing_is_written(db_session, models):
    sid = _brain_stock(db_session, models, 5)
    before = s4._counts(db_session)
    si.detail(db_session, sid, now=LATER, include_research=True)
    assert s4._counts(db_session) == before
