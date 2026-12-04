"""#685: the tracker next to Groww's own holdings. Read-only; nothing here places or changes an order."""

from __future__ import annotations

from datetime import timedelta

import pytest

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.base import utcnow
from swing_trade_ml.db.models.groww import (
    HELD,
    MATCH_CONFIRMED,
    MATCH_NEEDS,
    SIDE_SELL,
    SOURCE_GROWW,
    SYNC_COMPLETE,
    SYNC_FAILED,
    GrowwFill,
    GrowwHolding,
    GrowwSync,
)
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.session import User
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem
from swing_trade_ml.services.groww import reconcile as rc

API = "/api/v1"
OWNER = "gw-rcowner"
_token = 985000


# ------------------------------------------------------------------------------------------- the rules (pure)
def _cmp(**over):
    args = {
        "linked": True,
        "groww_qty": 10.0,
        "groww_avg": 100.0,
        "shown_qty": 10.0,
        "app_qty": 10.0,
        "app_avg": 100.0,
    }
    args.update(over)
    return rc.compare(**args)


def test_same_shares_and_average_is_a_match():
    assert _cmp() == (rc.MATCH, "Same as Groww")


def test_groww_rounding_of_the_average_is_still_a_match():
    assert _cmp(app_avg=100.4)[0] == rc.MATCH  # within half a percent
    assert _cmp(app_avg=101.0)[0] == rc.CHECK


def test_a_sale_today_that_groww_lists_tomorrow_is_explained_by_the_fills():
    status, note = _cmp(groww_qty=10.0, shown_qty=6.0, app_qty=6.0)
    assert status == rc.FILLS and note.startswith("4 shares sold today")


def test_a_buy_today_is_explained_too():
    status, note = _cmp(groww_qty=0.0, groww_avg=None, shown_qty=5.0, app_qty=5.0, app_avg=210.0)
    assert status == rc.FILLS and note.startswith("5 shares bought today")


def test_shares_that_no_fill_explains_need_a_look():
    status, note = _cmp(shown_qty=10.0, app_qty=8.0)
    assert status == rc.CHECK and "8 shares" in note and "10 shares" in note


def test_a_partial_sale_explained_by_its_fill():
    assert _cmp(groww_qty=10.0, shown_qty=7.0, app_qty=7.0)[0] == rc.FILLS


def test_a_holding_not_matched_to_a_stock_stays_visible_as_unmatched():
    status, note = _cmp(linked=False, app_qty=None, app_avg=None)
    assert status == rc.UNMATCHED and "not matched" in note


def test_a_missing_average_is_not_by_itself_a_difference():
    assert _cmp(groww_avg=None)[0] == rc.MATCH


# ------------------------------------------------------------------------------------------- the route (DB)
@pytest.fixture(autouse=True)
def _real_owner(monkeypatch):
    monkeypatch.setattr(settings, "REAL_ACCOUNT_USERS", f"{OWNER}, someoneelse")


def _user(db, name, role="owner"):
    u = User(username=name, hashed_password="x", is_active=True, role=role, plan="free")
    db.add(u)
    db.flush()
    return u, {"Authorization": f"Bearer {create_access_token(u.username, {'uid': u.id, 'tv': 0})}"}


def _inst(db, symbol):
    global _token
    _token += 1
    i = Instrument(instrument_token=_token, tradingsymbol=symbol, name=f"{symbol} Ltd", exchange="NSE")
    db.add(i)
    db.flush()
    return i


def _sync(db, status=SYNC_COMPLETE, hours_ago=2.0):
    started = utcnow() - timedelta(hours=hours_ago)
    s = GrowwSync(
        started_at=started, finished_at=started + timedelta(seconds=2), trigger="manual", status=status
    )
    db.add(s)
    db.flush()
    return s


def _holding(db, sync, isin, symbol, qty, avg, inst=None, state=MATCH_CONFIRMED):
    db.add(
        GrowwHolding(
            sync_id=sync.id,
            isin=isin,
            trading_symbol=symbol,
            quantity=qty,
            average_price=avg,
            instrument_id=inst.id if inst else None,
            match_state=state,
        )
    )
    db.flush()


def _item(db, user, symbol, isin, qty, avg):
    it = UserWatchlistItem(
        user_id=user.id,
        symbol=symbol,
        buy_price=avg,
        quantity=qty,
        source=SOURCE_GROWW,
        groww_isin=isin,
        held_state=HELD,
    )
    db.add(it)
    db.flush()
    return it


def _sell_fill(db, isin, symbol, qty, price, minutes_ago=30):
    at = utcnow() - timedelta(minutes=minutes_ago)
    db.add(
        GrowwFill(
            groww_trade_id=f"T{isin}{qty}",
            groww_order_id=f"O{isin}",
            isin=isin,
            trading_symbol=symbol,
            side=SIDE_SELL,
            product="CNC",
            quantity=qty,
            price=price,
            traded_at=at,
            trade_date=at.astimezone(IST).date(),
        )
    )
    db.flush()


@pytest.fixture
def owner(db_session, monkeypatch):
    from swing_trade_ml.services.groww import sync as gsync

    user, hdr = _user(db_session, OWNER)
    monkeypatch.setattr(gsync, "owner_user_id", lambda db: user.id)
    return user, hdr


def test_the_route_sorts_every_holding_into_match_fills_check_or_unmatched(client, db_session, owner):
    user, hdr = owner
    sync = _sync(db_session)
    same, sold, off = _inst(db_session, "RCSAME"), _inst(db_session, "RCSOLD"), _inst(db_session, "RCOFF")
    _holding(db_session, sync, "INRC00000001", "RCSAME-EQ", 10, 100.0, same)
    _holding(db_session, sync, "INRC00000002", "RCSOLD-EQ", 10, 50.0, sold)
    _holding(db_session, sync, "INRC00000003", "RCOFF-EQ", 10, 70.0, off)
    _holding(db_session, sync, "INRC00000004", "RCMYSTERY", 3, 400.0, None, state=MATCH_NEEDS)
    _item(db_session, user, "RCSAME", "INRC00000001", 10, 100.0)
    _item(db_session, user, "RCSOLD", "INRC00000002", 6, 50.0)  # 4 sold today, Groww lists it tomorrow
    _item(db_session, user, "RCOFF", "INRC00000003", 8, 70.0)  # 2 short with no fill to explain it
    _sell_fill(db_session, "INRC00000002", "RCSOLD-EQ", 4, 55.0)

    body = client.get(API + "/groww/reconcile", headers=hdr).json()
    by = {r["isin"]: r for r in body["rows"]}
    assert by["INRC00000001"]["status"] == rc.MATCH
    assert by["INRC00000002"]["status"] == rc.FILLS
    assert (by["INRC00000002"]["groww_qty"], by["INRC00000002"]["shown_qty"]) == (10, 6)
    assert by["INRC00000003"]["status"] == rc.CHECK
    assert by["INRC00000004"]["status"] == rc.UNMATCHED and by["INRC00000004"]["groww_qty"] == 3
    assert body["counts"] == {rc.MATCH: 1, rc.FILLS: 1, rc.CHECK: 1, rc.UNMATCHED: 1}


def test_a_failed_sync_after_a_good_one_keeps_comparing_with_the_good_snapshot(client, db_session, owner):
    user, hdr = owner
    good = _sync(db_session, hours_ago=3)
    inst = _inst(db_session, "RCKEEP")
    _holding(db_session, good, "INRC00000011", "RCKEEP-EQ", 5, 20.0, inst)
    _item(db_session, user, "RCKEEP", "INRC00000011", 5, 20.0)
    _sync(db_session, status=SYNC_FAILED, hours_ago=1)

    body = client.get(API + "/groww/reconcile", headers=hdr).json()
    assert body["synced_at"] is not None
    assert [r["status"] for r in body["rows"] if r["isin"] == "INRC00000011"] == [rc.MATCH]


def test_a_stock_the_tracker_holds_but_groww_no_longer_lists_needs_a_look(client, db_session, owner):
    user, hdr = owner
    _sync(db_session)
    _inst(db_session, "RCGONE")
    _item(db_session, user, "RCGONE", "INRC00000021", 4, 90.0)

    rows = client.get(API + "/groww/reconcile", headers=hdr).json()["rows"]
    gone = [r for r in rows if r["isin"] == "INRC00000021"]
    assert len(gone) == 1 and gone[0]["status"] == rc.CHECK and gone[0]["groww_qty"] == 0


def test_only_the_groww_owner_may_read_it(client, db_session, owner):
    _, other = _user(db_session, "gw-rc-member", "member")
    assert client.get(API + "/groww/reconcile", headers=other).status_code in (403, 404)
