# ruff: noqa: E501, F811  (long plain-English test text; pytest fixtures imported by name)
"""PERF-04 (TM-069): an Observatory answer is complete or it is an error; a database read that was cut off is never sent
as a successful answer. The spot check reads only the decisions it checks."""

from __future__ import annotations

import random
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from swing_trade_ml.core.config import settings
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.services import paper_forward_positions as positions
from swing_trade_ml.services import stock_intelligence
from swing_trade_ml.services.brain_observatory import db as obs_db
from swing_trade_ml.services.brain_observatory import outcomes, pack, queries, spot_check
from test_ec_position_history import BASE, OWNER, RUN, fwd, sim, world  # noqa: F401 - fixtures

API_KEY = {"X-API-Key": "test-api-key"}
URL = "/api/v1/brain/observatory"
START, END = date(2026, 1, 1), date(2026, 1, 31)
ANSWERS = (
    f"{URL}/outcomes?from=2026-01-01&to=2026-01-31&category=practice",
    f"{URL}/outcomes?from=2026-01-01&to=2026-01-31&category=backtest",
    f"{URL}/forward-gate",
    f"{URL}/evidence-pack?month=2026-01",
)


def _slow(db, *_a, **_k):
    db.execute(text("SELECT pg_sleep(3)"))
    raise AssertionError("the time limit did not cut this read off")


@pytest.fixture()
def short_limit(monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    monkeypatch.setattr(obs_db, "STATEMENT_TIMEOUT", "100ms")


@pytest.mark.parametrize("read", ["nightly_sessions", "daily_bars", "stored_grade_rows"])
@pytest.mark.parametrize("url", ANSWERS)
def test_a_cut_off_read_is_never_a_successful_answer(client, monkeypatch, short_limit, url, read):
    """The real read-only session and a real Postgres cancellation, in each read the figures are built from."""
    asked = []
    monkeypatch.setattr(queries, read, lambda *a, **k: asked.append(1) or _slow(*a, **k))
    r = client.get(url, headers=API_KEY)
    if not asked:  # the forward gate has no stored grades
        assert (url, read) == (f"{URL}/forward-gate", "stored_grade_rows")
        return
    assert r.status_code == 503
    assert r.json() == {"detail": "The app is busy. Please try again in a few seconds."}
    assert r.headers["retry-after"] == "5"


def test_a_cut_off_spot_check_is_a_busy_answer_too(client, monkeypatch, short_limit):
    monkeypatch.setattr(spot_check, "pick", _slow)
    assert client.get(ANSWERS[-1], headers=API_KEY).status_code == 503


@pytest.mark.parametrize(
    "build",
    [
        lambda db: outcomes.build(db, START, END, "practice"),
        lambda db: outcomes.official_forward_gate(db, END),
        lambda db: pack.practice_baselines(db, START, END),
    ],
)
def test_the_builders_pass_a_cut_off_read_on(db_session, monkeypatch, build):
    """The scheduled jobs and scripts that call these get the error as well, not a result without figures."""
    monkeypatch.setattr(queries, "nightly_sessions", _slow)
    db_session.execute(text("SET LOCAL statement_timeout = '100ms'"))
    with pytest.raises(OperationalError, match="statement timeout"):
        build(db_session)


def _many_decisions(db, nights: int = 4, each: int = 60) -> None:
    for n in range(nights):
        as_of = datetime(2026, 1, 12, 11, 0, tzinfo=UTC) + timedelta(days=n)
        db.add(
            BrainRun(id=f"perf04-{n}", kind="nightly", live=True, status="done", book="paper", as_of=as_of)
        )
        db.flush()
        db.add_all(
            BrainDecision(
                run_id=f"perf04-{n}", symbol=f"P{i:03d}", kind="idea", word="WATCH", reasons=[f"{n}/{i}"]
            )
            for i in range(each)
        )
    db.flush()


@pytest.mark.parametrize("n", [1, 20, 500])
def test_the_spot_check_picks_the_same_decisions_as_before(db_session, n):
    _many_decisions(db_session)
    everything = db_session.execute(
        select(BrainDecision.id, BrainDecision.symbol, BrainRun.as_of)
        .join(BrainRun)
        .where(BrainRun.kind == "nightly", BrainRun.live, BrainRun.status == "done")
        .order_by(BrainDecision.id)
    ).all()
    before = random.Random(202601).sample(everything, min(n, len(everything)))
    picked = spot_check.pick(db_session, START, END, n)
    assert [(d.id, d.symbol, as_of) for d, as_of in picked] == [tuple(r) for r in before]


def test_the_spot_check_loads_only_the_decisions_it_checks(db_session):
    _many_decisions(db_session)
    db_session.expire_all()
    db_session.expunge_all()
    loaded = []

    def note(target, _context):
        loaded.append(target.id)

    event.listen(BrainDecision, "load", note)
    try:
        picked = spot_check.pick(db_session, START, END)
    finally:
        event.remove(BrainDecision, "load", note)
    assert len(picked) == spot_check.SAMPLE and len(loaded) == spot_check.SAMPLE


def test_the_spot_check_of_an_empty_month_is_empty(db_session):
    assert spot_check.pick(db_session, date(2020, 1, 1), date(2020, 1, 31)) == []


@pytest.fixture()
def position_page(fwd, monkeypatch):
    """One paper position's history page, answered by the real read-only session on the test's own data."""
    from swing_trade_ml.main import app

    db = fwd["db"]
    app.dependency_overrides.pop(obs_db.get_readonly_db, None)
    monkeypatch.setattr(
        obs_db,
        "SessionLocal",
        lambda: Session(bind=db.connection(), join_transaction_mode="create_savepoint"),
    )
    p = positions.positions(db, RUN)["positions"][0]
    url = f"{BASE}/forward/{RUN}/positions/{p['portfolio']}/{p['security_id']}?opened_on={p['opened_on']}"
    return lambda: fwd["client"].get(url, headers=OWNER)


def test_a_position_page_whose_scores_were_cut_off_is_a_busy_answer(position_page, monkeypatch):
    """It used to answer 200 with every model and Brain score missing (review of #1258)."""
    assert position_page().status_code == 200
    monkeypatch.setattr(obs_db, "STATEMENT_TIMEOUT", "500ms")
    monkeypatch.setattr(stock_intelligence, "detail", _slow)
    assert position_page().status_code == 503


def test_a_position_page_still_shows_when_the_scores_have_another_fault(position_page, monkeypatch):
    def broken(*_a, **_k):
        raise ValueError("a bad stored score")

    monkeypatch.setattr(stock_intelligence, "detail", broken)
    r = position_page()
    assert r.status_code == 200 and r.json()["profile_read"] is False
