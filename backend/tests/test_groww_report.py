"""#688: realized profit and estimated charges on Groww sales. Fictional numbers only. Read-only."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.groww import HELD, SOURCE_GROWW, GrowwFill
from swing_trade_ml.db.models.session import User
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem, UserWatchlistSale
from swing_trade_ml.services.groww import charges as ch
from swing_trade_ml.services.groww import report as rep

API = "/api/v1"
OWNER = "gw-rpowner"
ISIN = "INE000TEST01"
_n = 0


def ist(y, m, d, h=11, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=IST)


@pytest.fixture(autouse=True)
def _real_owner(monkeypatch):
    monkeypatch.setattr(settings, "REAL_ACCOUNT_USERS", f"{OWNER}, someoneelse")


@pytest.fixture
def owner(db_session, monkeypatch):
    from swing_trade_ml.services.groww import sync as gsync

    u = User(username=OWNER, hashed_password="x", is_active=True, role="owner", plan="free")
    db_session.add(u)
    db_session.flush()
    monkeypatch.setattr(gsync, "owner_user_id", lambda db: u.id)
    return u, {"Authorization": f"Bearer {create_access_token(u.username, {'uid': u.id, 'tv': 0})}"}


def _item(db, user, symbol="FAKECO", rec_state="followed", isin=ISIN):
    it = UserWatchlistItem(
        user_id=user.id,
        symbol=symbol,
        buy_price=100.0,
        quantity=0,
        source=SOURCE_GROWW,
        groww_isin=isin,
        held_state=HELD,
        rec_state=rec_state,
    )
    db.add(it)
    db.flush()
    return it


def _fill(db, side, qty, price, at, order, item=None, isin=ISIN, sale=None):
    global _n
    _n += 1
    f = GrowwFill(
        groww_trade_id=f"RP{_n}",
        groww_order_id=order,
        isin=isin,
        trading_symbol="FAKECO",
        side=side,
        product="CNC",
        quantity=qty,
        price=price,
        traded_at=at,
        trade_date=at.astimezone(IST).date(),
        item_id=item.id if item else None,
        sale_id=sale.id if sale else None,
    )
    db.add(f)
    db.flush()
    return f


def _sale(db, user, qty, buy, sell, on):
    s = UserWatchlistSale(
        user_id=user.id,
        symbol="FAKECO",
        bought_on=on,
        entry_price=buy,
        entry_source="groww",
        quantity=qty,
        sell_price=sell,
        sold_on=on,
    )
    db.add(s)
    db.flush()
    return s


def _worked_example(db, user):
    """Two buys (10 @ 100, 10 @ 102, one order), a partial exit (15 @ 110), then the full exit (5 @ 112)."""
    item = _item(db, user)
    _fill(db, "BUY", 10, 100.0, ist(2026, 11, 2), "OB1", item)
    _fill(db, "BUY", 10, 102.0, ist(2026, 11, 2, 11, 5), "OB1", item)
    s1 = _sale(db, user, 15, 101.0, 110.0, date(2026, 11, 10))
    _fill(db, "SELL", 15, 110.0, ist(2026, 11, 10), "OS1", item, sale=s1)
    s2 = _sale(db, user, 5, 101.0, 112.0, date(2026, 11, 12))
    _fill(db, "SELL", 5, 112.0, ist(2026, 11, 12), "OS2", item, sale=s2)
    return item


# ------------------------------------------------------------------------------------ charges (pure)
def test_charge_schedule_worked_example_for_one_buy_and_one_sell():
    # 10 @ 100 bought, 10 @ 110 sold, fictional. Hand-worked from the schedule in charges.py.
    legs = [
        {
            "id": "b",
            "order_id": "B",
            "isin": "X",
            "side": "BUY",
            "qty": 10,
            "price": 100.0,
            "date": date(2026, 11, 2),
        },
        {
            "id": "s",
            "order_id": "S",
            "isin": "X",
            "side": "SELL",
            "qty": 10,
            "price": 110.0,
            "date": date(2026, 11, 10),
        },
    ]
    out = ch.leg_charges(legs)
    b, s = out["b"], out["s"]
    assert b["brokerage"] == 5.0 and s["brokerage"] == 5.0  # 0.1% is under Rs 5: the minimum applies
    assert b["stt"] == pytest.approx(1.0) and s["stt"] == pytest.approx(1.1)
    assert b["stamp"] == pytest.approx(0.15) and s["stamp"] == 0.0
    assert b["exchange"] == pytest.approx(1000 * 0.00307 / 100) and s["sebi"] == pytest.approx(
        1100 * 0.0001 / 100
    )
    assert b["dp"] == 0.0 and s["dp"] == pytest.approx(20.0)  # 16.5 Groww + 3.5 depository, before GST
    assert s["gst"] == pytest.approx((5 + 0.03377 + 0.0011 + 20) * 0.18, abs=1e-4)


def test_brokerage_is_capped_at_20_and_floored_at_5():
    assert ch.brokerage_for_order(100.0) == 5.0
    assert ch.brokerage_for_order(10_000.0) == 10.0
    assert ch.brokerage_for_order(500_000.0) == 20.0


def test_dp_groww_part_is_waived_for_a_tiny_sale_day():
    legs = [
        {
            "id": "s",
            "order_id": "S",
            "isin": "X",
            "side": "SELL",
            "qty": 1,
            "price": 50.0,
            "date": date(2026, 11, 3),
        }
    ]
    assert ch.leg_charges(legs)["s"]["dp"] == pytest.approx(3.5)


# ------------------------------------------------------------------------------------ cost basis (pure)
def test_fifo_splits_a_partial_exit_across_lots_then_the_full_exit_takes_the_rest():
    legs = [
        {"id": "b1", "side": "BUY", "qty": 10, "price": 100.0, "date": date(2026, 11, 2)},
        {"id": "b2", "side": "BUY", "qty": 10, "price": 102.0, "date": date(2026, 11, 2)},
        {"id": "s1", "side": "SELL", "qty": 15, "price": 110.0, "date": date(2026, 11, 10)},
        {"id": "s2", "side": "SELL", "qty": 5, "price": 112.0, "date": date(2026, 11, 12)},
    ]
    out = rep.fifo_allocate(legs, {})
    assert [(s["qty"], s["cost"]) for s in out["s1"]["slices"]] == [(10, 100.0), (5, 102.0)]
    assert [(s["qty"], s["cost"]) for s in out["s2"]["slices"]] == [(5, 102.0)]
    assert out["s1"]["unknown"] == 0 and out["s2"]["unknown"] == 0


def test_shares_no_buy_fill_covers_use_the_average_or_stay_unknown():
    legs = [{"id": "s", "side": "SELL", "qty": 4, "price": 50.0, "date": date(2026, 11, 2)}]
    assert rep.fifo_allocate(legs, {"s": 40.0})["s"]["slices"][0]["buy_id"] is None
    assert rep.fifo_allocate(legs, {"s": None})["s"]["unknown"] == 4


def test_link_state_one_place():
    assert rep.link_state("followed") == "linked"
    assert rep.link_state("own_pick") == "unlinked"
    assert rep.link_state("unknown") == "unresolved" and rep.link_state(None) == "unresolved"


def test_periods():
    today = date(2026, 12, 4)
    assert rep.resolve_period("7d", today) == (date(2026, 11, 28), today)
    assert rep.resolve_period("30d", today) == (date(2026, 11, 5), today)
    assert rep.resolve_period("quarter", today) == (date(2026, 10, 1), today)
    with pytest.raises(ValueError):
        rep.resolve_period("custom", today)


# ------------------------------------------------------------------------------------ the report (DB)
def test_gross_and_net_reconcile_to_the_fills_for_partial_and_full_exit(db_session, owner):
    user, _ = owner
    _worked_example(db_session, user)
    r = rep.build_report(db_session, user_id=user.id, start=date(2026, 11, 1), end=date(2026, 11, 30))
    by_date = {t["sold_on"]: t for t in r["trades"]}
    partial, full = by_date["2026-11-10"], by_date["2026-11-12"]
    assert partial["gross"] == 140.0  # (110-100)*10 + (110-102)*5
    assert full["gross"] == 50.0  # (112-102)*5
    assert [s["method"] for s in partial["slices"]] == ["fifo", "fifo"]
    # Sell-side STT on 1650 is 1.65; buy-side STT carried: 1000*0.1% + half of 1020*0.1%.
    assert partial["charges"]["stt"] == pytest.approx(1.65 + 1.0 + 0.51, abs=0.01)
    assert partial["charges"]["kind"] == "estimated" and partial["charges"]["complete"] is True
    assert partial["net"] == pytest.approx(partial["gross"] - partial["charges"]["total"], abs=0.005)
    s = r["summary"]
    assert s["trades"] == 2 and s["gross"] == 190.0
    assert s["charges"] == pytest.approx(partial["charges"]["total"] + full["charges"]["total"], abs=0.005)
    assert s["net"] == pytest.approx(s["gross"] - s["charges"], abs=0.005)
    # Every buy lot's charges are used exactly once across the two sales (no double count, nothing dropped).
    assert partial["charges"]["stamp"] + full["charges"]["stamp"] == pytest.approx(
        (1000 + 1020) * 0.00015, abs=0.01
    )
    assert [f["kind"] for f in partial["fills"]] == ["sell", "buy", "buy"]


def test_closed_trades_filter_by_ist_sale_date(db_session, owner):
    user, _ = owner
    item = _item(db_session, user)
    _fill(db_session, "BUY", 10, 100.0, ist(2026, 11, 2), "OB", item)
    s1 = _sale(db_session, user, 10, 100.0, 105.0, date(2026, 12, 4))
    # 01:30 IST on 4 Dec is 20:00 UTC on 3 Dec: still a 4 Dec sale.
    _fill(db_session, "SELL", 10, 105.0, ist(2026, 12, 4, 1, 30), "OS", item, sale=s1)
    day = rep.build_report(db_session, user_id=user.id, start=date(2026, 12, 4), end=date(2026, 12, 4))
    assert day["summary"]["trades"] == 1
    before = rep.build_report(db_session, user_id=user.id, start=date(2026, 12, 3), end=date(2026, 12, 3))
    assert before["summary"]["trades"] == 0


def test_sale_with_no_stored_buy_uses_average_cost_and_flags_charges_incomplete(db_session, owner):
    user, _ = owner
    item = _item(db_session, user)
    s = _sale(db_session, user, 10, 90.0, 100.0, date(2026, 11, 10))
    _fill(db_session, "SELL", 10, 100.0, ist(2026, 11, 10), "OS", item, sale=s)
    r = rep.build_report(db_session, user_id=user.id, start=date(2026, 11, 1), end=date(2026, 11, 30))
    t = r["trades"][0]
    assert t["gross"] == 100.0 and t["cost_method"] == "average"
    assert t["charges"]["complete"] is False and r["summary"]["charges_complete"] is False


def test_sale_with_no_cost_is_pending_and_left_out_of_totals(db_session, owner):
    user, _ = owner
    item = _item(db_session, user)
    _fill(db_session, "SELL", 10, 100.0, ist(2026, 11, 10), "OS", item)  # no sale record, no buy fill
    r = rep.build_report(db_session, user_id=user.id, start=date(2026, 11, 1), end=date(2026, 11, 30))
    assert r["summary"]["pending"] == 1 and r["summary"]["trades"] == 0 and r["summary"]["gross"] == 0.0
    assert r["trades"][0]["status"] == "pending" and r["trades"][0]["gross"] is None


def test_link_filter_and_counts(db_session, owner):
    user, _ = owner
    for sym, state, isin in (
        ("AAA", "followed", "INE000TEST11"),
        ("BBB", "own_pick", "INE000TEST12"),
        ("CCC", None, "INE000TEST13"),
    ):
        item = _item(db_session, user, sym, state, isin)
        s = _sale(db_session, user, 1, 90.0, 100.0, date(2026, 11, 10))
        _fill(db_session, "SELL", 1, 100.0, ist(2026, 11, 10), f"O{sym}", item, isin=isin, sale=s)
    base = {"user_id": user.id, "start": date(2026, 11, 1), "end": date(2026, 11, 30)}
    allr = rep.build_report(db_session, **base)
    assert allr["counts"] == {"linked": 1, "unlinked": 1, "unresolved": 1} and len(allr["trades"]) == 3
    only = rep.build_report(db_session, link="unlinked", **base)
    assert [t["symbol"] for t in only["trades"]] == ["BBB"] and only["counts"]["linked"] == 1


def test_empty_and_partial_coverage_are_different(db_session, owner):
    user, _ = owner
    empty = rep.build_report(db_session, user_id=user.id, start=date(2026, 11, 1), end=date(2026, 11, 30))
    assert empty["coverage"]["state"] == "empty" and empty["coverage"]["start"] is None
    _worked_example(db_session, user)
    part = rep.build_report(db_session, user_id=user.id, start=date(2026, 10, 1), end=date(2026, 11, 30))
    assert part["coverage"]["state"] == "partial" and part["coverage"]["start"] == "2026-11-02"
    full = rep.build_report(db_session, user_id=user.id, start=date(2026, 11, 5), end=date(2026, 11, 30))
    assert full["coverage"]["state"] == "full"


def test_handmade_sale_without_a_fill_is_included_with_average_cost(db_session, owner):
    user, _ = owner
    _item(db_session, user)
    _sale(db_session, user, 2, 50.0, 60.0, date(2026, 11, 10))
    r = rep.build_report(db_session, user_id=user.id, start=date(2026, 11, 1), end=date(2026, 11, 30))
    t = r["trades"][0]
    assert t["source"] == "recorded_by_hand" and t["gross"] == 20.0 and t["charges"]["complete"] is False
    assert r["coverage"]["manual_sales_included"] is True


def test_schedule_is_labelled_estimated_with_source_and_date(db_session, owner):
    user, _ = owner
    r = rep.build_report(db_session, user_id=user.id, start=date(2026, 11, 1), end=date(2026, 11, 30))
    assert r["schedule"]["kind"] == "estimated" and r["schedule"]["source_url"].startswith("https://groww.in")
    assert r["schedule"]["checked_on"] == "2026-12-04" and r["schedule"]["unverified"]


# ------------------------------------------------------------------------------------ the route
def test_route_returns_the_report_for_the_owner(client, db_session, owner):
    user, hdr = owner
    _worked_example(db_session, user)
    url = API + "/groww/report?period=custom&start=2026-11-01&end=2026-11-30"
    body = client.get(url, headers=hdr).json()
    assert body["summary"]["gross"] == 190.0 and body["period"]["key"] == "custom"
    assert client.get(url + "&link=linked", headers=hdr).json()["summary"]["trades"] == 2
    assert client.get(API + "/groww/report?link=bogus", headers=hdr).status_code == 422
    assert client.get(API + "/groww/report?period=custom", headers=hdr).status_code == 422


def test_route_is_owner_only(client, db_session, owner):
    other = User(username="gw-rpother", hashed_password="x", is_active=True, role="owner", plan="free")
    db_session.add(other)
    db_session.flush()
    hdr = {"Authorization": f"Bearer {create_access_token(other.username, {'uid': other.id, 'tv': 0})}"}
    assert client.get(API + "/groww/report", headers=hdr).status_code == 403
    assert client.get(API + "/groww/report").status_code in (401, 403)


def test_week_period_default_uses_today(client, db_session, owner):
    _, hdr = owner
    body = client.get(API + "/groww/report?period=7d", headers=hdr).json()
    start = date.fromisoformat(body["period"]["start"])
    assert (date.fromisoformat(body["period"]["end"]) - start) == timedelta(days=6)
