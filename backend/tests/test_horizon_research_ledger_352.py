# ruff: noqa: E501 (long lines in test code)
"""10D / 15D scores into the score history, switched off and research-only (#352). Integration."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from tests.test_horizon_research_nightly import SESSION, model, predict, stock

from swing_trade_ml.core import bar_freshness
from swing_trade_ml.db.models.identity import ScoreLedger
from swing_trade_ml.services import favourite_state as fs
from swing_trade_ml.services import horizon_research_nightly as hrn
from swing_trade_ml.services.identity import ledger, writer

HEADERS = {"X-API-Key": "test-api-key"}


@pytest.fixture()
def on(monkeypatch):
    def _set(*horizons):
        for h in (10, 15):
            monkeypatch.delenv(f"HORIZON{h}_NIGHTLY_ENABLED", raising=False)
        for h in horizons:
            monkeypatch.setenv(f"HORIZON{h}_NIGHTLY_ENABLED", "true")

    return _set


def led(db) -> list[ScoreLedger]:
    db.expire_all()
    return list(db.scalars(select(ScoreLedger).order_by(ScoreLedger.id)))


def test_switch_off_writes_no_ledger_rows(db_session, on):
    on()
    for h in (10, 15):
        predict(db_session, model(db_session, f"off{h}", h), stock(db_session, f"LG{h}OFF"))
        assert hrn.record_day(db_session, h, SESSION).recorded == 1
    assert led(db_session) == []


@pytest.mark.parametrize("horizon", [10, 15])
def test_switch_on_writes_a_row_with_its_own_horizon_and_recipe(db_session, on, horizon):
    on(horizon)
    m = model(db_session, f"lg{horizon}", horizon)
    predict(db_session, m, stock(db_session, f"LG{horizon}ON"), p=0.83)
    hrn.record_day(db_session, horizon, SESSION)
    (row,) = led(db_session)
    assert (row.horizon_days, row.source, row.status, row.session_date) == (
        horizon,
        "prediction",
        "scored",
        SESSION,
    )
    assert row.score == pytest.approx(0.83) and row.model_id == m.id
    assert row.recipe["model"]["horizon_days"] == horizon and row.recipe_id == row.recipe["recipe_id"]


def test_one_switch_does_not_write_the_other_horizon_and_no_5d_row_is_ever_written(db_session, on):
    on(10)
    predict(db_session, model(db_session, "o10", 10), stock(db_session, "LGONE10"))
    predict(db_session, model(db_session, "o15", 15), stock(db_session, "LGONE15"))
    predict(db_session, model(db_session, "o5", 5), stock(db_session, "LGONE5"))
    hrn.record_day(db_session, 10, SESSION)
    hrn.record_day(db_session, 15, SESSION)  # its own switch is off
    assert [r.horizon_days for r in led(db_session)] == [10]
    on(10, 15)
    hrn.record_day(db_session, 10, SESSION)
    hrn.record_day(db_session, 15, SESSION)
    assert sorted(r.horizon_days for r in led(db_session)) == [10, 15]  # never 5 or None


def test_a_no_decision_record_is_not_put_in_the_history(db_session, on):
    on(15)
    predict(db_session, model(db_session, "mis", 15, target=0.5), stock(db_session, "LGMIS"))
    assert hrn.record_day(db_session, 15, SESSION).recorded == 1
    assert led(db_session) == []


@pytest.mark.parametrize("horizon", [10, 15])
def test_a_rerun_writes_nothing_new(db_session, on, horizon):
    on(horizon)
    predict(db_session, model(db_session, f"re{horizon}", horizon), stock(db_session, f"LGRE{horizon}"))
    hrn.record_day(db_session, horizon, SESSION)
    first = [r.id for r in led(db_session)]
    hrn.record_day(db_session, horizon, SESSION)
    assert [r.id for r in led(db_session)] == first and len(first) == 1


def test_a_member_screen_reader_never_returns_a_research_row(db_session, monkeypatch):
    """favourite_state is the one member-facing ledger reader; even a tracker-source 10D/15D row is dropped."""
    from tests.test_favourite_state import NOW, _bars, _fav, _instrument, _user, held_read

    monkeypatch.setattr(held_read, "_reference_strategies", lambda db: {"large": object()})
    user, _ = _user(db_session, "lg-member")
    fresh = bar_freshness.expected_session(NOW)
    inst = _instrument(db_session, 352_901, "LGMEMBER")
    _bars(db_session, inst, 300, fresh)
    sid = writer.ensure_for_instrument(db_session, inst)
    for h in (10, 15):
        ledger.append_score(
            db_session,
            security_id=sid,
            session_date=fresh,
            source="tracker",
            score=0.9,
            horizon_days=h,
            model_name=f"r{h}",
            model_version="v1",
        )
    item = _fav(db_session, user, "LGMEMBER")
    got = fs.read_states(db_session, [item], now=NOW)["LGMEMBER"]
    assert got["state"] == fs.WAITING_FOR_SCAN and got.get("score") is None
    ledger.append_score(
        db_session,
        security_id=sid,
        session_date=fresh,
        source="tracker",
        score=0.4,
        horizon_days=5,
        model_name="ml_swing_large",
        model_version="v7",
    )
    got = fs.read_states(db_session, [item], now=NOW)["LGMEMBER"]
    assert got["state"] == fs.ANALYZED and got["score"] == pytest.approx(0.4)


def test_the_owner_card_shows_ten_and_fifteen_day_groups_and_a_member_is_refused(db_session, client, on):
    on(10, 15)
    inst = stock(db_session, "LGCARD")
    for h in (10, 15):
        predict(db_session, model(db_session, f"card{h}", h), inst, p=0.5 + h / 100)
        hrn.record_day(db_session, h, SESSION)
    r = client.get("/api/v1/ml/score-recipes/LGCARD", headers=HEADERS)
    assert r.status_code == 200, r.text
    groups = r.json()["groups"]
    assert [g["label"] for g in groups] == ["10-day scores", "15-day scores"]
    assert all(len(g["rows"]) == 1 for g in groups)
    from tests.test_favourite_state import _user

    _, member = _user(db_session, "lg-card-member")
    assert client.get("/api/v1/ml/score-recipes/LGCARD").status_code in (401, 403)
    assert client.get("/api/v1/ml/score-recipes/LGCARD", headers=member).status_code in (401, 403)
