# ruff: noqa: E501
"""E-a (diagnostic only): blocked practice ideas are sorted by the rule that blocked them, from the sentences the
risk gate already stored. Nothing is stored or decided here; blocked ideas stay apart from completed outcomes.

The sentences come from the REAL allocator and v1 gate (the #776 simulation helpers), not from copies."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from brain_m18_fixtures import DAY
from brain_m18_fixtures import decision as make_decision
from brain_m18_fixtures import run as make_run
from swing_trade_ml.services import blocked_idea_reasons as reasons
from swing_trade_ml.services.what_would_change import reason_key
from swing_trade_ml.strategies import brain as brain_strategy

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "analysis" / "m3_sizing_simulation.py"
PREFIX = "Good idea, but the risk check said no:"
# The sentence M07 stored before owner option C (13 Dec 2026) for a fixed_amount order halved below the minimum.
# The allocator no longer produces it, but stored blocked ideas still carry it.
HISTORIC_HALF = (
    "After stronger ideas in this run, the half size in a defensive market leaves room for only ₹19,600 "
    "— below the ₹39,703 minimum position."
)
HEADERS = {"X-API-Key": "test-api-key"}


@pytest.fixture(scope="module")
def live():
    spec = importlib.util.spec_from_file_location("m3_sizing_simulation_e_a", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _refusals(live, banner, sizing, regime="0.55"):
    _s, _acct, verdicts, _approved, _hist, _ = live.prod_like(banner, sizing, regime=regime)
    return [v for v in verdicts if not v.allowed]


def _stored(db, run_id, symbol, text, **kw):
    """A blocked idea exactly as the brain stores it: WATCH, downgraded from TRADE, the risk sentence as the reason."""
    full = f"{PREFIX} {text}"
    # contracts.downgrade keeps the reason first in the decision's reasons, as the real engine does
    d = make_decision(db, run_id, symbol, "WATCH", qty=0, reasons=(full, "A plan line."), **kw)
    d.downgraded_from = "TRADE"
    d.downgrade_reason = full
    db.flush()
    return d


def test_the_rule_keys_are_the_ones_the_idea_pages_use(live, db_session):
    nightly = make_run(db_session, "nightly-key", DAY)
    cap = _refusals(live, "DEFENSIVE", "risk_based")[0].reason
    half = HISTORIC_HALF
    room = _refusals(live, "DEFENSIVE", "risk_based", regime="0.20")[0].reason
    for text, key in ((cap, "defensive_limit"), (half, "defensive_half_size"), (room, "deployable_room")):
        d = _stored(db_session, nightly.id, f"K{key[:6]}", text)
        got = reasons.classify(d, "DEFENSIVE")
        assert got["key"] == key == reason_key(d.downgrade_reason)  # the same recogniser, never a second one
        assert got["text"]


def test_the_room_is_shown_only_where_the_stored_sentence_states_it(live, db_session):
    nightly = make_run(db_session, "nightly-room", DAY)
    half = _stored(db_session, nightly.id, "HALFROOM", HISTORIC_HALF)
    assert "below the" in reasons.classify(half, "DEFENSIVE")["text"] and "\u20b9" in reasons.classify(half)["text"]
    cap = _stored(db_session, nightly.id, "CAPROOM", _refusals(live, "DEFENSIVE", "risk_based")[0].reason)
    assert "\u20b9" not in reasons.classify(cap)["text"]  # the count cap states no room, so none is invented


def test_a_sentence_no_rule_recognises_falls_back_to_the_general_limits_line(db_session):
    nightly = make_run(db_session, "nightly-unk", DAY)
    d = _stored(db_session, nightly.id, "UNKNOWN0", "something new nobody has seen")
    # the recogniser's own honest fallback: "the limits said no", no rule and no amount guessed
    got = reasons.classify(d)
    assert got["key"] == "account_limits" and "₹" not in got["text"]


def test_the_summary_counts_blocked_ideas_by_rule_and_ignores_everything_else(db_session, monkeypatch):
    monkeypatch.setattr(brain_strategy, "today_ist", lambda: DAY)
    nightly = make_run(db_session, "nightly-ea", DAY)
    nightly.banner_mode = "DEFENSIVE"
    cap_text = "The market is defensive, so only the 2 strongest new ideas are approved today."
    for i in range(3):
        _stored(db_session, nightly.id, f"CAP{i}", cap_text)
    _stored(
        db_session,
        nightly.id,
        "SIZE0",
        "After stronger ideas in this run, the half size in a defensive market leaves room for only \u20b920,000 \u2014 below the \u20b939,703 minimum position.",
    )
    make_decision(db_session, nightly.id, "FINE", "TRADE")  # a real TRADE: not blocked
    other = make_decision(db_session, nightly.id, "WAITS", "WAIT")  # waited for another reason: not blocked
    other.downgraded_from, other.downgrade_reason = "TRADE", "Similar cases lost money on average."
    db_session.commit()
    body = reasons.summary(db_session, "paper", days=3, today=DAY)
    assert body["blocked_total"] == 4
    assert body["by_rule"] == {"defensive_limit": 3, "defensive_half_size": 1}
    assert body["days"][0]["blocked"] == 4
    assert "never count toward the 30" in body["note"]
    assert reasons.day_line(db_session, DAY, "paper") == "Blocked ideas, by rule: 3 by defensive limit; 1 by defensive half size."


def test_no_run_means_nothing_to_report(db_session):
    assert reasons.summary(db_session, "paper", days=2, today=DAY)["blocked_total"] == 0
    assert reasons.day_line(db_session, DAY, "paper") is None


def test_the_endpoint_is_read_only_and_answers(client, db_session, monkeypatch):
    monkeypatch.setattr(brain_strategy, "today_ist", lambda: DAY)
    nightly = make_run(db_session, "nightly-ea2", DAY)
    _stored(db_session, nightly.id, "EP0", "The market is defensive, so only the 2 strongest new ideas are approved today.")
    db_session.commit()
    r = client.get("/api/v1/brain/blocked-ideas?days=60", headers=HEADERS)
    assert r.status_code == 200, r.text
    assert set(r.json()) >= {"blocked_total", "by_rule", "days", "note"}


def test_each_day_keeps_its_own_example_so_a_sentence_matches_the_run_shown(db_session, monkeypatch):
    from datetime import timedelta

    monkeypatch.setattr(brain_strategy, "today_ist", lambda: DAY)
    day1 = DAY - timedelta(days=3)  # the Friday before
    line = "After stronger ideas in this run, the half size in a defensive market leaves room for only \u20b9{room} \u2014 below the \u20b9{minimum} minimum position."
    for day, run_id, room, minimum in ((day1, "nightly-d1", "20,000", "39,703"), (DAY, "nightly-d2", "11,111", "44,444")):
        nightly = make_run(db_session, run_id, day)
        nightly.banner_mode = "DEFENSIVE"
        _stored(db_session, nightly.id, f"D{run_id[-1]}", line.format(room=room, minimum=minimum))
    db_session.commit()
    body = reasons.summary(db_session, "paper", days=5, today=DAY)
    by_day = body["example_by_rule_by_day"]
    assert "\u20b911,111" in by_day[DAY.isoformat()]["defensive_half_size"]
    assert "\u20b920,000" in by_day[day1.isoformat()]["defensive_half_size"]
    assert "\u20b920,000" not in by_day[DAY.isoformat()]["defensive_half_size"]
    shown = {d["day"]: d["example_by_rule"] for d in body["days"]}
    assert shown == by_day
    assert set(body["example_by_rule"]) == {"defensive_half_size"}  # the old field is still there
