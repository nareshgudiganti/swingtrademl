# ruff: noqa: E501  (long plain-English test text)
"""#464 step 0 (interim): the data checks' `split_note` IS the profile's corporate-actions flag, said once.

`split_note` is derived from the same `corporate_actions` block (#860) the profile already carries, with its own
wording, so the two cannot disagree. `ok` | `unadjusted_split` | `unknown`; unknown is never shown as ok. Display
only. Fictional stocks only."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from swing_trade_ml.services import stock_data_checks as sdc
from swing_trade_ml.services import stock_intelligence, stock_profile_corp_actions

UNKNOWN = {"state": "unknown", "ex_date": None, "ratio": None, "sessions_left": None, "text": None}
FLAG = {
    "kind": "split",
    "ex_date": "2026-10-20",
    "ratio_label": "2-for-1 split",
    "sessions_left_in_window": 232,
    "text": "Price history not yet adjusted for a split on 2026-10-20.",
    "note": "x",
}


def test_an_open_split_flag_becomes_unadjusted_split_with_the_blocks_own_wording():
    n = sdc.split_note_from_block({"price_history_status": "not_adjusted", "price_history_flags": [FLAG]})
    assert n == {
        "state": "unadjusted_split", "ex_date": "2026-10-20", "ratio": "2-for-1 split",
        "sessions_left": 232, "text": FLAG["text"],
    }  # fmt: skip


def test_the_most_recent_of_several_open_flags_is_the_one_named():
    older = {**FLAG, "ex_date": "2026-03-02", "text": "older"}
    n = sdc.split_note_from_block({"price_history_status": "not_adjusted", "price_history_flags": [older, FLAG]})
    assert n["ex_date"] == "2026-10-20" and n["text"] == FLAG["text"]


def test_no_open_split_is_ok_and_everything_else_is_unknown_never_ok():
    assert sdc.split_note_from_block({"price_history_status": "no_open_split", "price_history_flags": []})["state"] == "ok"
    for block in (
        {"price_history_status": "unknown", "price_history_flags": []},
        {"price_history_status": "not_adjusted", "price_history_flags": []},  # a status with no flag to name
        {"price_history_status": "something_new"},
        {},
        None,
    ):
        assert sdc.split_note_from_block(block) == UNKNOWN, block


def test_members_see_the_same_note(db_session):
    full = {"session": "2026-11-25", "split_note": sdc.split_note_from_block({"price_history_status": "no_open_split"})}
    assert sdc.member_view(full)["split_note"] == full["split_note"]
    assert sdc.member_view({"session": "2026-11-25"})["split_note"] is None  # nothing served, nothing invented
    assert sdc.checks_for(None, None, date(2026, 11, 25))["split_note"] == UNKNOWN


# ---- the two on one profile cannot disagree: they are the same read ---------------------------------------


@pytest.mark.parametrize("situation", ["open_split", "none_open", "read_failed"])
def test_the_profile_carries_one_answer_in_both_places(db_session, monkeypatch, situation):
    from test_s4_stock_intelligence import _ficto, _models

    models = _models(db_session)
    _, sid = _ficto(db_session, models)

    if situation == "open_split":
        monkeypatch.setattr(stock_profile_corp_actions, "_flags", lambda *a, **k: [FLAG])
    elif situation == "none_open":
        monkeypatch.setattr(stock_profile_corp_actions, "_flags", lambda *a, **k: [])
    else:

        def boom(*_a, **_k):
            raise RuntimeError("detector exploded")

        monkeypatch.setattr(stock_profile_corp_actions, "_flags", boom)

    out = stock_intelligence.detail(db_session, sid, now=datetime.now(UTC), include_research=True)
    block, note = out["corporate_actions"], out["data_checks"]["split_note"]
    expected = {"open_split": ("not_adjusted", "unadjusted_split"), "none_open": ("no_open_split", "ok"), "read_failed": ("unknown", "unknown")}[situation]
    assert (block["price_history_status"], note["state"]) == expected
    if situation == "open_split":
        flag = block["price_history_flags"][0]
        assert note["ex_date"] == flag["ex_date"] and note["text"] == flag["text"] and note["ratio"] == flag["ratio_label"]
    # a member's profile carries the same note
    member = stock_intelligence.detail(db_session, sid, now=datetime.now(UTC), include_data_checks=True)
    assert member["data_checks"]["split_note"] == note
