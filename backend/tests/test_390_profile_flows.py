# ruff: noqa: E501 (long lines in test code)
"""#390 / INT-03 item 6: the stock profile carries delivery %, bulk/block deals (stock level) and FII/DII (market level),
as already stored by market_feeds, as of the read date; a missing feed is explicit. Fictional data."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from identity_fixtures import instrument
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.feeds import BlockDeal, DailyDelivery, InstitutionalFlow
from swing_trade_ml.services import stock_intelligence as si
from swing_trade_ml.services import stock_profile_flows as pf
from swing_trade_ml.services.identity import writer

NOW = datetime(2026, 11, 18, 17, 0, tzinfo=IST)
AS_OF = date(2026, 11, 18)
STORED = datetime(2026, 11, 18, 5, 0, tzinfo=UTC)


def _deliv(db, symbol, day, pct, series="EQ", created=STORED):
    row = DailyDelivery(symbol=symbol, series=series, trade_date=day, delivery_pct=pct)
    row.created_at = created
    db.add(row)
    db.flush()


def _deal(db, symbol, day, side, qty, kind="bulk", client="Fund A", created=STORED, key=None):
    row = BlockDeal(
        deal_key=key or f"{symbol}{day}{side}{qty}{client}",
        trade_date=day,
        symbol=symbol,
        kind=kind,
        client_name=client,
        side=side,
        quantity=qty,
        price=100.0,
    )
    row.created_at = created
    db.add(row)
    db.flush()


def _flow(db, day, category, net, created=STORED):
    row = InstitutionalFlow(
        trade_date=day, category=category, buy_value=net + 10, sell_value=10, net_value=net
    )
    row.created_at = created
    db.add(row)
    db.flush()


def test_delivery_is_stock_level_latest_first_and_ordinary_series_only(db_session):
    _deliv(db_session, "ZZFL1", AS_OF, 61.5)
    _deliv(db_session, "ZZFL1", AS_OF - timedelta(days=1), 40.0)
    _deliv(db_session, "ZZFL1", AS_OF, 99.0, series="BE")  # not the ordinary series
    got = pf.block_for(db_session, "ZZFL1", now=NOW, as_of=AS_OF)["delivery"]
    assert got["level"] == "stock" and got["status"] == "available"
    assert got["latest"] == {"date": AS_OF.isoformat(), "delivery_pct": 61.5}
    assert [s["delivery_pct"] for s in got["sessions"]] == [61.5, 40.0] and got["average_pct"] == 50.75


def test_no_delivery_rows_is_explicit_missing_not_zero(db_session):
    got = pf.block_for(db_session, "ZZFL2", now=NOW, as_of=AS_OF)["delivery"]
    assert (
        got["status"] == "missing"
        and got["latest"] is None
        and got["sessions"] == []
        and got["average_pct"] is None
    )


def test_an_old_delivery_feed_is_marked_stale(db_session):
    _deliv(db_session, "ZZFL3", AS_OF - timedelta(days=9), 55.0)
    assert pf.block_for(db_session, "ZZFL3", now=NOW, as_of=AS_OF)["delivery"]["status"] == "stale"


def test_deals_are_this_stocks_within_the_window_with_a_net_quantity(db_session):
    _deal(db_session, "ZZFL4", AS_OF, "BUY", 5000)
    _deal(db_session, "ZZFL4", AS_OF - timedelta(days=2), "SELL", 2000, kind="block", client="Fund B")
    _deal(db_session, "ZZFL4", AS_OF - timedelta(days=30), "BUY", 9999, client="Old")  # outside the window
    _deal(db_session, "OTHER", AS_OF, "BUY", 7)
    got = pf.block_for(db_session, "ZZFL4", now=NOW, as_of=AS_OF)["deals"]
    assert got["level"] == "stock" and got["count"] == 2 and got["net_quantity"] == 3000
    assert {d["client"] for d in got["deals"]} == {"Fund A", "Fund B"} and got["feed_status"] == "available"


def test_a_stock_with_no_deals_says_none_and_a_dead_deal_feed_says_missing(db_session):
    got = pf.block_for(db_session, "ZZFL5", now=NOW, as_of=AS_OF)["deals"]
    assert got["status"] == "none_in_window" and got["deals"] == [] and got["feed_status"] == "missing"


def test_fii_dii_is_market_level_and_labelled_so(db_session):
    _flow(db_session, AS_OF, "FII", -1200.5)
    _flow(db_session, AS_OF, "DII", 900.0)
    got = pf.block_for(db_session, "ZZFL6", now=NOW, as_of=AS_OF)["institutional"]
    assert got["level"] == "market" and "Not specific to this stock" in got["label"]
    assert got["days"] == [{"date": AS_OF.isoformat(), "fii_net_cr": -1200.5, "dii_net_cr": 900.0}]


def test_a_missing_institutional_feed_is_explicit(db_session):
    got = pf.block_for(db_session, "ZZFL7", now=NOW, as_of=AS_OF)["institutional"]
    assert got["status"] == "missing" and got["days"] == []


def test_rows_dated_after_the_session_or_stored_after_the_read_are_not_used(db_session):
    _deliv(db_session, "ZZFL8", AS_OF + timedelta(days=1), 70.0)  # a later session
    _deliv(db_session, "ZZFL8", AS_OF, 60.0, created=NOW + timedelta(hours=1))  # entered after the read
    _deal(db_session, "ZZFL8", AS_OF, "BUY", 1, created=NOW + timedelta(hours=1))
    _flow(db_session, AS_OF + timedelta(days=1), "FII", 5.0)
    got = pf.block_for(db_session, "ZZFL8", now=NOW, as_of=AS_OF)
    assert (
        got["delivery"]["status"] == "missing"
        and got["deals"]["count"] == 0
        and got["institutional"]["status"] == "missing"
    )


def test_no_symbol_is_explicit_but_market_flows_still_show(db_session):
    _flow(db_session, AS_OF, "FII", 1.0)
    got = pf.block_for(db_session, None, now=NOW, as_of=AS_OF)
    assert got["delivery"]["status"] == "no_symbol" and got["deals"]["status"] == "no_symbol"
    assert got["institutional"]["status"] == "available"


def test_the_profile_detail_carries_the_flows_block_and_writes_nothing(db_session):
    inst = instrument(db_session, "ZZFL9", token=392_500)
    sid = writer.ensure_for_instrument(db_session, inst)
    _deliv(db_session, "ZZFL9", AS_OF, 58.0)
    before = db_session.query(DailyDelivery).count()
    got = si.detail(db_session, sid, now=NOW, include_research=False)
    assert got["flows"]["delivery"]["latest"]["delivery_pct"] == 58.0
    assert db_session.query(DailyDelivery).count() == before
