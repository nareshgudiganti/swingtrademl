"""#992: Admin > Jobs must show the 15:40 daily_ingest as failed when no stock could be downloaded.

Rule: failed only when the run had stocks to download (fetched + failed > 0), none succeeded
(fetched == 0), and every miss is a real fetch error (each failed stock is in the run's `failures`).
Only the error kind (class name) is recorded, never the message. Kite is mocked throughout.
"""

from __future__ import annotations

import json

import pytest
from kiteconnect import exceptions as kex
from structlog.testing import capture_logs

from swing_trade_ml.brokers.kite import KiteAuthError
from swing_trade_ml.workers import jobs
from test_ingest_failure_report import FAKE_TOKEN, World


@pytest.fixture()
def world(monkeypatch, db_session):
    return World(monkeypatch, db_session)


@pytest.fixture()
def noted(monkeypatch):
    kinds: list[str] = []
    monkeypatch.setattr(jobs.job_runs, "note_failure", lambda exc: kinds.append(type(exc).__name__))
    return kinds


def test_every_stock_failing_with_auth_error_marks_the_run_failed(world, noted):
    for s in world.stocks(5):
        world.errors[s] = KiteAuthError(f"no session {FAKE_TOKEN}")
    with capture_logs() as logs:
        world.ingest()
    assert noted == ["KiteAuthError"]
    assert FAKE_TOKEN not in repr(logs) + json.dumps(world.ingest_record) + " ".join(world.sends)


def test_most_common_kind_wins_when_kinds_differ(world, noted):
    symbols = world.stocks(4)
    world.errors[symbols[0]] = kex.NetworkException("x")
    world.errors[symbols[1]] = KiteAuthError("a")
    world.errors[symbols[2]] = KiteAuthError("b")
    world.errors[symbols[3]] = KiteAuthError("c")
    world.ingest()
    assert noted == ["KiteAuthError"]


def test_one_of_many_failing_stays_ok(world, noted):
    symbols = world.stocks(10)
    world.errors[symbols[0]] = KiteAuthError("x")
    world.ingest()
    assert noted == []
    assert [f["symbol"] for f in world.ingest_record["failed"]] == [symbols[0]]


def test_already_up_to_date_run_stays_ok(world, noted):
    world.stocks(5, session=True)
    world.ingest()
    assert world.ingest_record["fetched"] == 0 and world.ingest_record["current"] == 5
    assert noted == []


def test_not_published_only_is_not_a_failure(world, noted):
    for s in world.stocks(5):
        world.unpublished.add(s)
    world.ingest()
    assert len(world.ingest_record["failed"]) == 5
    assert noted == []


def test_mix_of_not_published_and_errors_is_failed_with_the_error_kind(world, noted):
    symbols = world.stocks(4)
    world.errors[symbols[0]] = KiteAuthError(f"no session {FAKE_TOKEN}")
    world.unpublished.update(symbols[1:])
    with capture_logs() as logs:
        world.ingest()
    assert noted == ["KiteAuthError"]
    assert FAKE_TOKEN not in repr(logs) + json.dumps(world.ingest_record) + " ".join(world.sends)


def test_mix_with_one_stock_already_current_stays_ok(world, noted):
    world.stocks(1, prefix="C", session=True)
    symbols = world.stocks(3)
    world.errors[symbols[0]] = KiteAuthError("x")
    world.unpublished.update(symbols[1:])
    world.ingest()
    assert world.ingest_record["current"] == 1
    assert noted == []


def test_mix_where_a_download_succeeded_stays_ok(world, noted):
    symbols = world.stocks(4)
    world.errors[symbols[0]] = KiteAuthError("x")
    world.unpublished.add(symbols[1])
    world.ingest()
    assert world.ingest_record["fetched"] == 2
    assert noted == []


def test_stocks_already_current_plus_one_error_stays_ok(world, noted):
    world.stocks(9, prefix="C", session=True)
    world.errors[world.stocks(1, prefix="E")[0]] = KiteAuthError("x")
    world.ingest()
    assert world.ingest_record["current"] == 9 and world.ingest_record["fetched"] == 0
    assert noted == []
