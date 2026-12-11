# ruff: noqa: E501  (long plain-English test text)
"""#464 step 0 (interim): the stock profile's data checks carry `split_note`.

`ok` | `unadjusted_split` | `unknown`, read from the existing Part A detector. Display only: no score, decision or order
reads it. Unknown is never shown as ok. Fictional stocks only."""

from __future__ import annotations

from datetime import timedelta

from swing_trade_ml.services import split_adjustment as sa
from swing_trade_ml.services import stock_data_checks as sdc
from test_split_adjustment import AS_OF, _bars, _event, _stock

SPLIT = "Stock Split From Rs.10/- To Rs.5/-"


def _note(db, symbol):
    return sdc.checks_for(db, symbol, AS_OF)["split_note"]


def test_an_unadjusted_split_in_the_window_says_so_with_its_date_and_ratio(db_session):
    raw = _bars(AS_OF, 120, step_at=100)
    _stock(db_session, "SNOTERAW", 947001, raw)
    _event(db_session, "SNOTERAW", raw[100][0], SPLIT)
    n = _note(db_session, "SNOTERAW")
    assert n["state"] == "unadjusted_split" and n["ex_date"] == raw[100][0].isoformat()
    assert n["ratio"] == "2-for-1 split" and n["sessions_left"] == 232
    assert "not adjusted" in n["text"]


def test_a_clean_stock_and_an_adjusted_split_are_ok(db_session):
    _stock(db_session, "SNOTECLEAN", 947002, _bars(AS_OF, 120))  # nothing recorded
    adj = _bars(AS_OF, 120)
    _stock(db_session, "SNOTEADJ", 947003, adj)
    _event(db_session, "SNOTEADJ", adj[100][0], SPLIT)  # recorded, and the stored history was restated
    for sym in ("SNOTECLEAN", "SNOTEADJ"):
        n = _note(db_session, sym)
        assert n["state"] == "ok" and n["ex_date"] is None and n["text"] is None


def test_a_split_that_cannot_be_checked_is_unknown_never_ok(db_session):
    unclear = _bars(AS_OF, 120)
    unclear = [(d, c * (1.6 if i >= 100 else 1.0)) for i, (d, c) in enumerate(unclear)]  # a move that matches no ratio
    _stock(db_session, "SNOTEODD", 947004, unclear)
    _event(db_session, "SNOTEODD", unclear[100][0], SPLIT)
    assert _note(db_session, "SNOTEODD")["state"] == "unknown"
    _stock(db_session, "SNOTENOPX", 947005, [])  # no prices at all around the ex-date
    _event(db_session, "SNOTENOPX", AS_OF - timedelta(days=10), SPLIT)
    assert _note(db_session, "SNOTENOPX")["state"] == "unknown"


def test_a_split_older_than_every_input_window_is_ok(db_session):
    old = _bars(AS_OF, 300, step_at=20)  # the step is ~280 sessions back
    _stock(db_session, "SNOTEOLD", 947006, old)
    _event(db_session, "SNOTEOLD", old[20][0], SPLIT)
    assert _note(db_session, "SNOTEOLD")["state"] == "ok"


def test_a_failed_read_or_no_symbol_is_unknown_not_ok(db_session, monkeypatch):
    assert sdc.checks_for(db_session, None, AS_OF)["split_note"]["state"] == "unknown"

    def boom(*_a, **_k):
        raise RuntimeError("detector exploded")

    monkeypatch.setattr(sa, "find_split_steps", boom)
    assert sdc.checks_for(db_session, "ANYSTOCK", AS_OF)["split_note"]["state"] == "unknown"


def test_one_stock_is_not_affected_by_another_stocks_split(db_session):
    raw = _bars(AS_OF, 120, step_at=100)
    _stock(db_session, "SNOTEA", 947007, raw)
    _event(db_session, "SNOTEA", raw[100][0], SPLIT)
    _stock(db_session, "SNOTEB", 947008, _bars(AS_OF, 120))
    assert _note(db_session, "SNOTEA")["state"] == "unadjusted_split"
    assert _note(db_session, "SNOTEB")["state"] == "ok"


def test_members_see_the_same_note(db_session):
    raw = _bars(AS_OF, 120, step_at=100)
    _stock(db_session, "SNOTEM", 947009, raw)
    _event(db_session, "SNOTEM", raw[100][0], SPLIT)
    full = sdc.checks_for(db_session, "SNOTEM", AS_OF)
    assert sdc.member_view(full)["split_note"] == full["split_note"]
    assert sdc.member_view({"session": "2026-01-02"})["split_note"] is None  # nothing served, nothing invented
