"""#242: "why is this idea not a TRADE?" is worked out once, on the server (services/why_not_trade.py).

Every rule that can lower an idea is run for real (the same fixtures as test_what_would_change.py),
and the stored decision is turned into the `why_not` list the API returns. A change to a rule's
wording breaks a test here instead of making two places disagree. Pure: no database, except the
API-shape tests at the end.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from swing_trade_ml.brain import constitution
from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.contracts import IdeaWord, MarketMode
from swing_trade_ml.brain.modules.m08_decide.engine import decide_idea
from swing_trade_ml.core.config import settings
from swing_trade_ml.services import why_not_trade as wnt
from test_what_would_change import POLICY, _below, _facts

OPEN_BUYS = c.RiskVerdict(symbol="ABC", allowed=True, max_qty=25, reason="Sized by risk-per-trade")


def stored(d: c.Decision) -> dict:
    """A decision as the API shows it: the words, reasons and the downgrade (no overrule)."""
    return {
        "word": d.word.value,
        "reasons": list(d.reasons),
        "downgraded_from": d.downgraded_from.value if d.downgraded_from else None,
        "downgrade_reason": d.downgrade_reason,
        "overruled_word": None,
        "overrule_reason": None,
    }


def kinds(fields: dict) -> list[str]:
    return [i["kind"] for i in wnt.why_not_trade(fields)]


def _sit(label: str, evidence: str | None) -> c.Situation:
    return c.Situation(
        scope="stock",
        subject="ABC",
        label=label,
        confidence=1.0,
        evidence=(evidence,) if evidence else (),
    )


# --- every real rule -> one kind ------------------------------------------------------------------


def _risk_no(reason: str) -> c.RiskVerdict:
    return c.RiskVerdict(symbol="ABC", allowed=False, rule="POSITION_LIMIT", reason=reason)


# (id, facts, expected first kind). The id names the rule; the kind is what the customer is told.
RULES = [
    (
        "watch_list",
        lambda: _facts(stock=c.StockState(symbol="ABC", trend="up", restrictions=("ASM (Stage 1)",))),
        "exchange_watch_list",
    ),
    (
        "results",
        lambda: _facts(
            situations=(
                _sit(
                    "results soon",
                    "Results on 28 Oct: the brain avoids new trades 5 trading days before results",
                ),
            )
        ),
        "results_or_event",
    ),
    (
        "corporate_action",
        lambda: _facts(situations=(_sit("event blackout", "Bonus 1:1 on 23 Oct resets the share price"),)),
        "results_or_event",
    ),
    ("event_no_details", lambda: _facts(situations=(_sit("event blackout", None),)), "results_or_event"),
    (
        "weak_signals",
        lambda: _facts(
            opinion=c.Opinion(source="reason", symbol="ABC", stance=0.5, confidence=0.1, reasons=("x",))
        ),
        "weak_signals",
    ),
    ("no_risk_verdict", lambda: _facts(verdict=None), "risk_not_approved"),
    (
        "similar_cases_lost",
        lambda: _facts(recall=c.Recall(symbol="ABC", n_similar=50, hit_rate=0.1)),
        "similar_cases_lost",
    ),
    (
        "careful_and_falling",
        lambda: _facts(market_mode=MarketMode.DEFENSIVE, stock=c.StockState(symbol="ABC", trend="down")),
        "careful_market_downtrend",
    ),
    ("below_buy_level", lambda: _facts(opinion=_below()), "below_buy_level"),
    ("calibrated_chance", lambda: _facts(opinion=replace(_below(), calibrated=True)), "below_buy_level"),
    (
        "signals_against",
        lambda: _facts(
            opinion=c.Opinion(source="reason", symbol="ABC", stance=-0.5, confidence=0.6, reasons=("x",))
        ),
        "no_clear_signal",
    ),
    ("no_price", lambda: _facts(snapshot=None), "no_price"),
    ("no_opinion", lambda: _facts(opinion=None), "no_clear_signal"),
    (
        "risk_slots",
        lambda: _facts(verdict=_risk_no("All position slots are already in use by your current holdings.")),
        "risk_no_room",
    ),
    (
        "risk_cash",
        lambda: _facts(
            verdict=c.RiskVerdict(
                symbol="ABC",
                allowed=False,
                reason="Not enough cash: buying costs ₹50,120 including charges, and you have ₹30,000",
            )
        ),
        "risk_no_room",
    ),
]


@pytest.mark.parametrize(("name", "make", "kind"), RULES, ids=[r[0] for r in RULES])
def test_each_real_rule_maps_to_one_kind(name, make, kind):
    d = decide_idea(make(), POLICY)
    assert d.word is not IdeaWord.TRADE
    assert kinds(stored(d))[0] == kind


GATES = [
    (
        "sector_ranked_with_name",
        ("BRAIN_SECTOR_GATE_TOP_N", 5),
        lambda: _facts(sector_rank=9, sector_total=15, sector_name="Metals"),
        "weak_sector",
    ),
    (
        "sector_unranked",
        ("BRAIN_SECTOR_GATE_TOP_N", 5),
        lambda: _facts(sector_name="Metals"),
        "weak_sector",
    ),
    ("no_classic_setup", ("BRAIN_PLAYBOOK_GATE", True), lambda: _facts(playbook_match=False), "no_setup"),
]


@pytest.mark.parametrize(("name", "setting", "make", "kind"), GATES, ids=[g[0] for g in GATES])
def test_the_gates_that_need_a_setting(monkeypatch, name, setting, make, kind):
    monkeypatch.setattr(settings, *setting)
    d = decide_idea(make(), POLICY)
    assert kinds(stored(d))[0] == kind


LINES = [
    (constitution.NO_RISK_GATE, "risk_not_approved"),
    (constitution.NOT_APPROVED, "risk_not_approved"),
    ("The risk check has not approved this trade.", "risk_not_approved"),
    (constitution.DATA_NOT_CHECKED, "data_not_reliable"),
    ("Data is not reliable today (prices are 3 days old).", "data_not_reliable"),
    ("Market data is not reliable today: NIFTY is 2 days old", "data_not_reliable"),
    (constitution.BAD_PLAN, "bad_plan"),
    ("Owner paused new buys: holiday.", "buys_paused"),
    ("New buys are paused.", "buys_paused"),  # what a customer reads (public_verdict.PUBLIC_PAUSE_LINE)
    ("Good idea, but the risk check said no: Max open positions reached (5).", "risk_no_room"),
    ("Its sector ranks 9 of 15 — outside the top 5 for new ideas.", "weak_sector"),
    ("Model score 41% is below the buy level 55%.", "below_buy_level"),
    ("Model score 41 is below the buy level 55 (a ranking, not a chance).", "below_buy_level"),
]


@pytest.mark.parametrize(("line", "kind"), LINES)
def test_constitution_and_older_wordings(line, kind):
    got = wnt.classify_reason(line)
    assert got is not None and got["kind"] == kind


def test_every_kind_the_screens_know_is_produced_by_a_real_rule():
    produced = {r[2] for r in RULES} | {g[3] for g in GATES} | {kind for _, kind in LINES}
    assert produced == set(wnt._KINDS)


# --- the honesty rules ----------------------------------------------------------------------------


def test_a_below_buy_level_line_never_shows_its_numbers():
    item = wnt.classify_reason("Model score 41% is below the buy level 55%.")
    assert item["detail"] is None and not any(ch.isdigit() for ch in item["text"])


def test_a_risk_refusal_never_shows_the_accounts_amounts():
    item = wnt.classify_reason("Good idea, but the risk check said no: Not enough cash: buying costs ₹50,120")
    assert item["detail"] is None and "₹" not in item["text"]


def test_a_line_no_rule_wrote_is_not_classified():
    assert wnt.classify_reason("Strong upward move with rising volume.") is None
    assert wnt.classify_reason("Plan: buy around ₹100 to ₹102, target ₹108 (+8%).") is None


# --- how the list is put together (same as the screens did) -----------------------------------------


def base(**over) -> dict:
    return {
        "word": "WAIT",
        "reasons": [],
        "downgraded_from": None,
        "downgrade_reason": None,
        "overruled_word": None,
        "overrule_reason": None,
        **over,
    }


def test_empty_for_a_trade_and_for_holding_words():
    assert wnt.why_not_trade(base(word="TRADE", reasons=["Strong move."])) == []
    assert wnt.why_not_trade(base(word="HOLD", reasons=["Fine."])) == []


def test_each_reason_once_the_deciding_one_first_and_liked_reasons_skipped():
    items = wnt.why_not_trade(
        base(
            word="AVOID",
            reasons=[
                "Results on 08 Oct — the brain avoids new trades around this.",
                "Good idea, but the risk check said no: Max open positions reached.",
                "Strong upward move with rising volume.",
                "Plan: buy around ₹100 to ₹102.",
            ],
            downgraded_from="TRADE",
            downgrade_reason="Results on 08 Oct — the brain avoids new trades around this.",
        )
    )
    assert [i["kind"] for i in items] == ["results_or_event", "risk_no_room"]
    assert items[0]["detail"].startswith("Results on 08 Oct")  # shown "as stored" for the date


def test_an_unknown_downgrade_reason_is_shown_as_stored_never_guessed():
    line = "The market mode says no new trades today."
    items = wnt.why_not_trade(
        base(word="WATCH", reasons=[line], downgraded_from="TRADE", downgrade_reason=line)
    )
    assert items == [{"kind": "other", "text": line, "detail": None}]


def test_a_wait_straight_from_the_draft_keeps_its_first_stored_reason():
    assert wnt.why_not_trade(base(reasons=["No clear direction."])) == [
        {"kind": "other", "text": "No clear direction.", "detail": None}
    ]


def test_nothing_stored_says_nothing():
    assert wnt.why_not_trade(base(reasons=[])) == []


def test_the_owners_overrule_comes_first_with_the_reason_given():
    items = wnt.why_not_trade(
        base(
            word="TRADE", overruled_word="WAIT", overrule_reason="Too risky for me", reasons=["Strong move."]
        )
    )
    assert len(items) == 1 and items[0]["kind"] == "owner_overrule"
    assert "WAIT" in items[0]["text"] and "Too risky for me" in items[0]["detail"]
    assert wnt.why_not_trade(base(word="TRADE", overruled_word="WAIT"))[0]["detail"] == "No reason was given."


def test_a_paused_idea_is_never_shown_to_a_customer_as_other():
    """public_verdict replaces the owner's typed pause text with PUBLIC_PAUSE_LINE; the why_not item for that
    line is `buys_paused`, not `other`, and nothing of the typed text is in it."""
    from swing_trade_ml.services import public_verdict

    typed = "Owner paused new buys: my broker is moving my account."
    fields = public_verdict.public_fields(
        kind="idea", word="WATCH", downgraded_from="TRADE", downgrade_reason=typed, reasons=[typed]
    )
    items = wnt.why_not_trade(
        {"word": "WATCH", "reasons": fields["reasons"], "downgraded_from": "TRADE",
         "downgrade_reason": fields["downgrade_reason"]},
        reason_private=True,
    )  # fmt: skip
    assert [i["kind"] for i in items] == ["buys_paused"]
    assert public_verdict.PUBLIC_PAUSE_LINE in {i["text"] for i in items} and "broker" not in str(items)


def test_a_members_risk_blocked_idea_is_never_a_risk_no_room_idea():
    """The "blocked by safety limits" line counts why_not kind `risk_no_room`. A member never reads the risk
    check's own words (they can quote the account's room): public_verdict turns them into the number-free
    line, which is `risk_not_approved`, so a member-shaped run with every idea risk-blocked counts none."""
    from swing_trade_ml.services import public_verdict

    for why in (
        "Bank sector is already near its limit (Rs 3,12,000 of room).",
        "Not enough free room for a position of the minimum size.",
    ):
        stored = f"Good idea, but the risk check said no: {why}"
        fields = public_verdict.public_fields(
            kind="idea", word="WATCH", downgraded_from="TRADE", downgrade_reason=stored, reasons=[stored]
        )
        shown = {k: fields[k] for k in ("word", "reasons", "downgraded_from", "downgrade_reason")}
        items = wnt.why_not_trade(shown, reason_private=True)
        assert [i["kind"] for i in items] == ["risk_not_approved"], why
        assert "risk_no_room" not in {i["kind"] for i in items} and "Rs" not in str(items)
