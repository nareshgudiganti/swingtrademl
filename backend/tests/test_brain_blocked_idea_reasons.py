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
from swing_trade_ml.strategies import brain as brain_strategy

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "analysis" / "m3_sizing_simulation.py"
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


def test_the_two_idea_cap_is_named(live):
    first = _refusals(live, "DEFENSIVE", "risk_based")[0]
    got = reasons.classify(first.reason)
    assert got["code"] == "DEFENSIVE_LIMIT" and got["room_short_inr"] is None


def test_a_halved_size_below_the_minimum_is_named_with_the_room_it_needed(live):
    first = _refusals(live, "DEFENSIVE", "fixed_amount")[0]
    got = reasons.classify(first.reason)
    assert got["code"] == "DEFENSIVE_SIZE"
    assert got["room_short_inr"] == pytest.approx(19_703, abs=2_000)  # about half the Rs 39,703 minimum
    assert got["needed_before_halving_inr"] == pytest.approx(79_406, abs=1)  # twice the minimum


def test_a_market_conditions_shortfall_is_named(live):
    got = reasons.classify(_refusals(live, "DEFENSIVE", "risk_based", regime="0.20")[0].reason)
    assert got["code"] == "DEPLOYABLE" and got["room_short_inr"] and got["room_short_inr"] > 0


def test_slots_and_the_known_v1_sentences_are_named():
    assert (
        reasons.classify("Every free position slot went to a stronger idea in this run.")["code"]
        == "POSITION_LIMIT"
    )
    assert (
        reasons.classify("You already hold 8 positions — the most allowed for an account of ₹9,73,058 is 8")[
            "code"
        ]
        == "POSITION_LIMIT"
    )
    assert (
        reasons.classify("Buying would leave less than ₹96,729 in cash — the reserve")["code"] == "CASH_FLOOR"
    )
    assert reasons.classify("Position already open in this instrument")["code"] == "ALREADY_OPEN"
    assert reasons.classify("something new nobody has seen")["code"] == "OTHER"
    assert reasons.classify(None)["code"] == "OTHER"


def _blocked(db, run_id, symbol, text, **kw):
    d = make_decision(db, run_id, symbol, "WATCH", qty=0, **kw)
    d.downgraded_from = "TRADE"
    d.downgrade_reason = f"{reasons.PREFIX} {text}"
    db.flush()
    return d


def test_the_summary_counts_blocked_ideas_by_rule_and_ignores_everything_else(db_session, monkeypatch):
    monkeypatch.setattr(brain_strategy, "today_ist", lambda: DAY)
    nightly = make_run(db_session, "nightly-ea", DAY)
    for i in range(3):
        _blocked(
            db_session,
            nightly.id,
            f"CAP{i}",
            "The market is defensive, so only the 2 strongest new ideas are approved today.",
        )
    _blocked(
        db_session,
        nightly.id,
        "SIZE0",
        "After stronger ideas in this run, the half size in a defensive market leaves room for only ₹20,000 — below the ₹39,703 minimum position.",
    )
    make_decision(db_session, nightly.id, "FINE", "TRADE")  # a real TRADE: not blocked
    other = make_decision(db_session, nightly.id, "WAITS", "WAIT")  # waited for another reason: not blocked
    other.downgraded_from, other.downgrade_reason = "TRADE", "Similar cases lost money on average."
    db_session.commit()
    body = reasons.summary(db_session, "paper", days=3, today=DAY)
    assert body["blocked_total"] == 4
    assert body["by_rule"] == {"DEFENSIVE_LIMIT": 3, "DEFENSIVE_SIZE": 1}
    assert body["days"][0]["blocked"] == 4
    assert "never count toward the 30" in body["note"]
    assert "by: a defensive market approves only" in reasons.day_line(db_session, DAY, "paper").lower()


def test_no_run_means_nothing_to_report(db_session):
    assert reasons.summary(db_session, "paper", days=2, today=DAY)["blocked_total"] == 0
    assert reasons.day_line(db_session, DAY, "paper") is None


def test_the_endpoint_is_read_only_and_answers(client, db_session, monkeypatch):
    monkeypatch.setattr(brain_strategy, "today_ist", lambda: DAY)
    nightly = make_run(db_session, "nightly-ea2", DAY)
    _blocked(
        db_session,
        nightly.id,
        "EP0",
        "The market is defensive, so only the 2 strongest new ideas are approved today.",
    )
    db_session.commit()
    r = client.get("/api/v1/brain/blocked-ideas?days=60", headers=HEADERS)
    assert r.status_code == 200, r.text
    assert set(r.json()) >= {"blocked_total", "by_rule", "days", "note"}
