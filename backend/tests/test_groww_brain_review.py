"""Groww holdings Brain review (#388 phase 2): the Brain's holdings check on the owner's Groww holdings,
stored apart from every Brain run table, shown on the tracker for the owner only."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from sqlalchemy.exc import IntegrityError

from swing_trade_ml.db.models.groww import HELD, SOURCE_GROWW
from swing_trade_ml.db.models.groww_review import GrowwBrainReview
from swing_trade_ml.db.models.session import User
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem


@pytest.fixture()
def user(db_session):
    u = User(username="groww-review-owner", hashed_password="x", is_active=True, role="owner", plan="free")
    db_session.add(u)
    db_session.flush()
    return u


def _row(db, user, symbol="ABC", **kw):
    kw.setdefault("buy_price", 100.0)
    kw.setdefault("quantity", 10.0)
    kw.setdefault("held_state", HELD)
    kw.setdefault("source", SOURCE_GROWW)
    kw.setdefault("added_at", datetime(2026, 11, 3, 4, 0, tzinfo=UTC))
    item = UserWatchlistItem(user_id=user.id, symbol=symbol, **kw)
    db.add(item)
    db.flush()
    return item


def test_groww_brain_review_table_round_trips(db_session, user):
    item = _row(db_session, user)
    db_session.add(
        GrowwBrainReview(
            user_id=user.id,
            item_id=item.id,
            symbol="ABC",
            buy_date=date(2026, 11, 3),
            session_date=date(2026, 12, 1),
            word="HOLD",
            reasons=["x"],
        )
    )
    db_session.flush()
    got = db_session.query(GrowwBrainReview).filter_by(item_id=item.id).one()
    assert (got.word, got.reasons) == ("HOLD", ["x"])
    assert (got.session_date, got.buy_date) == (date(2026, 12, 1), date(2026, 11, 3))
    assert got.fell_back == [] and got.market_mode is None
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(
            GrowwBrainReview(
                user_id=user.id,
                item_id=item.id,
                symbol="ABC",
                buy_date=date(2026, 11, 3),
                session_date=date(2026, 12, 1),
            )
        )
        db_session.flush()
