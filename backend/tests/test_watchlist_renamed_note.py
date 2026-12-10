# ruff: noqa: E501 (long plain-English test text)
"""My Watchlist: a stock that changed its symbol after it was saved says so ("ABC is now XYZ").

Read from the stock's symbol history by its permanent id: the same stock, its watchlist history kept, no second
stock record. Only the person's own list is read, so other members see nothing of it. Fictional symbols only.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import func, select

from identity_fixtures import seed_renamed_stock
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.identity import Security
from swing_trade_ml.db.models.session import User
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem
from swing_trade_ml.services import watchlist_identity
from swing_trade_ml.services.identity import writer

URL = "/api/v1/me/watchlist"


def _as(db, username):
    user = User(username=username, hashed_password="x", is_active=True, role="member", plan="free")
    db.add(user)
    db.flush()
    return user, {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id, 'tv': 0})}"}


def _row(db, user, symbol, *, security_id=None, added=datetime(2026, 10, 1, 6, 0, tzinfo=UTC)):
    item = UserWatchlistItem(user_id=user.id, symbol=symbol, added_at=added, security_id=security_id)
    db.add(item)
    db.flush()
    return item


def _mine(client, headers):
    return {i["symbol"]: i for i in client.get(URL, headers=headers).json()["items"]}


def test_a_renamed_stock_says_what_it_is_now_and_when_it_changed(client, db_session):
    stock = seed_renamed_stock(db_session, renamed_on=date(2026, 11, 10))
    user, h = _as(db_session, "ren-a")
    _row(db_session, user, stock.old_symbol, security_id=stock.security_id)
    item = _mine(client, h)[stock.old_symbol]
    assert item["renamed"] == {
        "old_symbol": stock.old_symbol,
        "new_symbol": stock.new_symbol,
        "changed_on": "2026-11-10",
    }
    assert item["name"] == stock.instrument.name  # the company is still found: its history is kept


def test_a_stock_that_never_changed_has_no_note(client, db_session):
    sid = writer.create_security(db_session, name="Steady Ltd")
    writer.set_symbol(db_session, sid, "STEADYREN", date(2020, 1, 1))
    user, h = _as(db_session, "ren-b")
    _row(db_session, user, "STEADYREN", security_id=sid)
    assert _mine(client, h)["STEADYREN"]["renamed"] is None


def test_an_old_row_without_a_stock_id_is_found_through_the_symbol_it_had_when_added(client, db_session):
    stock = seed_renamed_stock(db_session, renamed_on=date(2026, 11, 10))
    user, h = _as(db_session, "ren-c")
    _row(db_session, user, stock.old_symbol, security_id=None, added=datetime(2026, 10, 1, 6, 0, tzinfo=UTC))
    assert _mine(client, h)[stock.old_symbol]["renamed"]["new_symbol"] == stock.new_symbol


def test_a_row_whose_symbol_was_never_this_stocks_gets_no_claim(db_session):
    stock = seed_renamed_stock(db_session)
    user, _ = _as(db_session, "ren-d")
    odd = _row(db_session, user, "NOTITS", security_id=stock.security_id)
    assert watchlist_identity.renames_for(db_session, [odd]) == {}


def test_other_members_see_nothing_of_your_list_or_its_note(client, db_session):
    stock = seed_renamed_stock(db_session, renamed_on=date(2026, 11, 10))
    mine, mine_h = _as(db_session, "ren-e1")
    other, other_h = _as(db_session, "ren-e2")
    _row(db_session, mine, stock.old_symbol, security_id=stock.security_id)
    assert stock.old_symbol in _mine(client, mine_h)
    assert _mine(client, other_h) == {}
    # the other person adds the stock under its NEW symbol: their own row, no note
    _row(db_session, other, stock.new_symbol, security_id=stock.security_id)
    theirs = _mine(client, other_h)
    assert list(theirs) == [stock.new_symbol] and theirs[stock.new_symbol]["renamed"] is None


def test_no_second_stock_record_is_made_and_the_list_stays_readable(client, db_session):
    stock = seed_renamed_stock(db_session, renamed_on=date(2026, 11, 10))
    user, h = _as(db_session, "ren-f")
    _row(db_session, user, stock.old_symbol, security_id=stock.security_id)
    before = db_session.scalar(select(func.count()).select_from(Security))
    client.get(URL, headers=h)
    assert db_session.scalar(select(func.count()).select_from(Security)) == before
    # adding the new symbol while the old one is on the list is refused (#780), so there is never a duplicate
    assert client.post(URL, json={"symbol": stock.new_symbol}, headers=h).status_code == 409


def test_the_notes_cost_one_statement_for_the_whole_list(db_session):
    from sqlalchemy import event

    user, _ = _as(db_session, "ren-g")
    rows = []
    for _i in range(4):
        s = seed_renamed_stock(db_session, renamed_on=date(2026, 11, 10))
        rows.append(_row(db_session, user, s.old_symbol, security_id=s.security_id))
    seen: list[str] = []

    def record(conn, cursor, statement, *rest):
        seen.append(statement)

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", record)
    try:
        notes = watchlist_identity.renames_for(db_session, rows)
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert len(notes) == 4
    assert sum("security_symbols" in q for q in seen) == 1
