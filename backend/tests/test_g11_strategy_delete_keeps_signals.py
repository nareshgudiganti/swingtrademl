"""V2-M01-T03 G11: a strategy that has past trade signals cannot be deleted (its history is kept).

`signals.strategy_id` cascades on delete, so deleting a strategy used to erase every decision it ever made.
The route now refuses that with a plain 409; deactivating still works, a strategy with no signals is still
deletable, and every access check still comes first. No schema change: the cascade stays as it is.
"""

from __future__ import annotations

from sqlalchemy import func, select

from brain_m18_fixtures import instrument, signal
from swing_trade_ml.db.models.trading import Signal, Strategy
from swing_trade_ml.services.plans import set_plans_enabled
from test_tenant_isolation import API, make_user, owner_book, stocks  # noqa: F401  (fixtures by name)

OWNER = {"X-API-Key": "test-api-key"}


def _strategy(db, name: str, *, active: bool = False, **kw) -> Strategy:
    row = Strategy(name=name, strategy_type="ml_swing", mode="paper", is_active=active, params={}, **kw)
    db.add(row)
    db.flush()
    return row


def _signals(db, strategy_id: int) -> int:
    return db.scalar(select(func.count()).select_from(Signal).where(Signal.strategy_id == strategy_id))


def test_a_strategy_with_signals_is_not_deleted_and_every_signal_stays(client, db_session):
    strat = _strategy(db_session, "g11_with_signals")
    for n in range(3):
        signal(db_session, strat, instrument(db_session, f"G11S{n}", 971_100 + n))
    db_session.commit()
    sid = strat.id
    r = client.delete(f"{API}/strategies/{sid}", headers=OWNER)
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert "past trade signals" in detail and "can't be deleted" in detail and "Deactivate" in detail
    db_session.expire_all()
    assert db_session.get(Strategy, sid) is not None
    assert _signals(db_session, sid) == 3  # every signal row intact


def test_a_strategy_with_no_signals_can_still_be_deleted(client, db_session):
    strat = _strategy(db_session, "g11_no_signals")
    db_session.commit()
    sid = strat.id
    assert client.delete(f"{API}/strategies/{sid}", headers=OWNER).status_code == 200
    db_session.expire_all()
    assert db_session.get(Strategy, sid) is None


def test_an_active_strategy_still_gets_the_deactivate_first_answer(client, db_session):
    strat = _strategy(db_session, "g11_active", active=True)
    signal(db_session, strat, instrument(db_session, "G11ACT", 971_150))
    db_session.commit()
    r = client.delete(f"{API}/strategies/{strat.id}", headers=OWNER)
    assert r.status_code == 409 and "Deactivate the strategy before deleting it" in r.json()["detail"]


def test_deactivating_a_strategy_with_signals_still_works_and_keeps_them(client, db_session):
    strat = _strategy(db_session, "g11_deactivate", active=True)
    signal(db_session, strat, instrument(db_session, "G11DEA", 971_160))
    db_session.commit()
    sid = strat.id
    assert client.post(f"{API}/strategies/{sid}/deactivate", headers=OWNER).status_code == 200
    db_session.expire_all()
    assert db_session.get(Strategy, sid).is_active is False and _signals(db_session, sid) == 1


def test_a_member_is_refused_before_the_signal_check_and_nothing_is_deleted(client, db_session, owner_book):  # noqa: F811
    set_plans_enabled(db_session, True)
    _, member = make_user(db_session, "g11-member", plan="pro")
    real = owner_book["real"]  # the owner's private book: it has a signal
    before = _signals(db_session, real.id)
    assert before >= 1
    r = client.delete(f"{API}/strategies/{real.id}", headers=member)
    assert r.status_code == 403  # the access check, not the 409 signal check
    assert "past trade signals" not in r.text
    db_session.expire_all()
    assert db_session.get(Strategy, real.id) is not None and _signals(db_session, real.id) == before


def test_the_schema_cascade_is_unchanged(db_session):
    """No migration: the database still cascades; only the route refuses. Pinned so nobody 'fixes' it here."""
    fk = next(iter(Signal.__table__.c.strategy_id.foreign_keys))
    assert fk.ondelete == "CASCADE"
