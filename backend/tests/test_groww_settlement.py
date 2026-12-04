"""Which Groww fills the holdings snapshot already shows (#630). Pure: no database."""

from __future__ import annotations

import pytest

from swing_trade_ml.services.groww.fills import not_yet_in_holdings


def test_sold_today_holdings_still_show_it():
    # The 4 Dec case: 20 held, 20 sold today, holdings still say 20 -> show 0.
    assert not_yet_in_holdings([("SELL", 20)], base=20, holding_now=20) == -20


def test_next_day_snapshot_caught_up_counts_nothing():
    assert not_yet_in_holdings([("SELL", 20)], base=20, holding_now=0) == 0


def test_partial_fills_of_one_order_all_counted():
    assert not_yet_in_holdings([("SELL", 5), ("SELL", 12), ("SELL", 3)], base=20, holding_now=20) == -20


def test_partial_sale_settled_halfway_through():
    # 25 held; sold 12 yesterday (now settled), sold 13 today (not yet).
    assert not_yet_in_holdings([("SELL", 12), ("SELL", 13)], base=25, holding_now=13) == -13


def test_buy_not_yet_in_holdings():
    assert not_yet_in_holdings([("BUY", 10)], base=0, holding_now=0) == 10


def test_buy_already_in_holdings():
    assert not_yet_in_holdings([("BUY", 10)], base=0, holding_now=10) == 0


def test_first_in_first_out_once_one_is_missing_later_ones_are_too():
    # Holdings moved only part of the first sale: neither fill counts as settled.
    assert not_yet_in_holdings([("SELL", 10), ("SELL", 5)], base=20, holding_now=15) == -15


def test_no_fills():
    assert not_yet_in_holdings([], base=20, holding_now=20) == 0


@pytest.mark.parametrize("bad", [("SELL", -5), ("HOLD", 5)])
def test_unknown_or_negative_fill_is_ignored(bad):
    assert not_yet_in_holdings([bad], base=20, holding_now=20) == 0
