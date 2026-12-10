"""INT-02: one rename (OLD -> NEW), every view keeps one security_id and an unbroken history.

Discover, Reports, the Portfolio line, the Stock page, My Watchlist (a row added under the old symbol) and the
paper report (a buy under the old symbol, a sale under the new one) are read the way each screen reads them.
Fictional stocks only. Read only: nothing here writes outside the fixtures.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from identity_fixtures import seed_renamed_stock
from swing_trade_ml.db.models.session import User
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem
from swing_trade_ml.services import paper_observatory, watchlist_identity
from swing_trade_ml.services.identity import ledger
from test_390_views_agree import (
    HORIZONS,
    NOW_LATE,
    SESSIONS,
    _bars,
    _mine,
    _records,
    discover_rows,
    portfolio_line_by_id,
    reports_rows,
    same_view,
    stock_page,
)
from test_s4_stock_intelligence import _models

RENAMED_ON = SESSIONS[1]  # 17 Nov: the first session under the new symbol; 16 Nov was under the old one


@pytest.fixture()
def models(db_session):
    return _models(db_session)


def _watcher(db) -> User:
    user = User(username="rename_journey", email="rename_journey@example.test", role="member")
    db.add(user)
    db.flush()
    return user


def test_after_a_rename_every_view_resolves_one_security_id_and_keeps_the_whole_history(db_session, models):
    r = seed_renamed_stock(db_session, renamed_on=RENAMED_ON)
    _bars(db_session, r.instrument, NOW_LATE.date())
    _records(
        db_session, models, r.security_id, r.new_symbol
    )  # records for 16, 17 and 18 Nov, one security_id

    # Stock page, Portfolio line, Discover and Reports: one id, one reading, today's symbol.
    page = stock_page(db_session, r.new_symbol, NOW_LATE)
    views = {"stock": page, "portfolio": portfolio_line_by_id(db_session, r.security_id, NOW_LATE)}
    for name, rows in (
        ("discover", discover_rows(db_session, NOW_LATE)),
        ("reports", reports_rows(db_session, NOW_LATE)),
    ):
        found = _mine(rows, r.security_id)
        assert len(found) == 1, name
        views[name] = found[0]

    # My Watchlist: a row added under the OLD symbol before the rename (no stored id yet) and one added
    # under the NEW symbol with its stored id both name the same stock.
    user = _watcher(db_session)
    before = datetime(2026, 11, 16, 9, 0, tzinfo=UTC)
    old_row = UserWatchlistItem(user_id=user.id, symbol=r.old_symbol, added_at=before)
    new_row = UserWatchlistItem(user_id=user.id, symbol=r.new_symbol, security_id=r.security_id)
    db_session.add_all([old_row, new_row])
    db_session.flush()
    assert watchlist_identity.security_for_row(db_session, old_row) == r.security_id
    assert watchlist_identity.security_for_row(db_session, new_row) == r.security_id
    names = watchlist_identity.names_for(db_session, [old_row, new_row])
    assert names[old_row.id] == names[new_row.id] == r.instrument.name

    # Paper report: a buy under the old symbol and its sale under the new one are one trade of one stock.
    fill = {
        "security_id": r.security_id,
        "symbol": r.old_symbol,
        "session_date": SESSIONS[0],
        "cost": 100.0,
        "qty": 10,
    }
    sale = {
        "security_id": r.security_id,
        "symbol": r.new_symbol,
        "session_date": SESSIONS[2],
        "proceeds": 108.0,
        "qty": 10,
    }
    trades = paper_observatory.completed_trades([fill], [sale])
    assert [(t["security_id"], t["result"]) for t in trades] == [(r.security_id, 8.0)]

    # One id everywhere, the same reading, today's symbol.
    assert {v["identity"]["security_id"] for v in views.values()} == {r.security_id}
    for name, view in views.items():
        assert same_view(page, view), name
        assert view["identity"]["symbol"] == r.new_symbol, name

    # Unbroken history: every session before and after the rename is on the one stock, per horizon.
    for h in HORIZONS:
        block = page["horizons"][str(h)]
        assert {i["session_date"] for i in block["record_history"]} == set(SESSIONS), h
        assert {i["session_date"] for i in block["score_history"]} == set(SESSIONS), h
        rows = ledger.history(db_session, r.security_id, view="latest", horizon_days=h)
        assert [row.session_date for row in rows] == list(SESSIONS), h
