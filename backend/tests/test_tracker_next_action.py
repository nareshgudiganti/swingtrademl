"""What to do today for one holding (#630, owner decisions D2 A, D4 D, D7 A). Pure: no database."""

from __future__ import annotations

import pytest

from swing_trade_ml.services.watchlist_tracker import next_action


def act(**kw):
    base = {
        "ret": 1.0,
        "day_number": 3,
        "quantity": 25,
        "half_sold": False,
        "brain_word": "HOLD",
        "score_first": 70.0,
        "score_today": 71.0,
    }
    base.update(kw)
    a = next_action(**base)
    return a["kind"], a["shares"]


def test_stop_sells_everything():
    assert act(ret=-4.4) == ("sell_all", 25)


def test_target_sells_everything_or_the_rest_after_half():
    assert act(ret=8.8) == ("sell_all", 25)
    assert act(ret=8.8, half_sold=True, quantity=12) == ("sell_rest", 12)


def test_half_out_at_five_percent_once():
    assert act(ret=5.5) == ("sell_half", 12)
    assert act(ret=5.5, half_sold=True) == ("hold", 0)


def test_day_fifteen_ends_the_plan_but_only_with_a_known_buy_date():
    assert act(day_number=15) == ("sell_all", 25)
    assert act(day_number=None) == ("hold", 0)  # buy date unknown: the time rule is paused (D4 D)


def test_plan_rules_come_before_the_brain():
    # KEC on the review page: past +8% while the Brain says HOLD -> the plan wins (D2 A).
    assert act(ret=8.8, brain_word="HOLD") == ("sell_all", 25)
    assert act(ret=-5.0, brain_word="HOLD") == ("sell_all", 25)


BRAIN_CASES = [
    ("EXIT", ("sell_all", 25)),
    ("REDUCE", ("sell_half", 12)),
    ("MONITOR", ("watch", 0)),
    ("HOLD", ("hold", 0)),
    (None, ("hold", 0)),
]


@pytest.mark.parametrize(("word", "expected"), BRAIN_CASES)
def test_then_the_brains_word(word, expected):
    assert act(brain_word=word) == expected


def test_a_falling_model_score_only_ever_says_watch():
    assert act(score_first=70.0, score_today=55.0) == ("watch", 0)  # D7 A: a warning, never a sale


def test_no_price_yet_falls_through_to_the_brain():
    assert act(ret=None, brain_word="EXIT") == ("sell_all", 25)
    assert act(ret=None, brain_word=None) == ("hold", 0)


def test_one_share_half_is_that_share():
    assert act(ret=5.5, quantity=1) == ("sell_half", 1)
