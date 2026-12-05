"""#277 verification: risk blocks (M07) and the final Brain decision (M08, constitution, API, strategy).

Tests only. Nothing in the app was changed. These cover the gaps left by the existing files
(test_brain_m07*, test_brain_m08*, test_brain_caution_only, test_bad_data_drills,
test_brain_evidence_verification, test_what_would_change, test_brain_public_verdict):

* AC-16  several causes at once: the word is the most cautious one, the first reason is its cause.
* AC-19  a strong score cannot override a risk refusal, a missing verdict, an owner pause or stale data,
         and the recorded reason is what the API (owner and non-owner) and the strategy carry on.
* AC-4 / G-F  LIQUIDITY refusal through the REAL risk gate; CASH shown unreachable by construction.
* AC-23  M07 refuses a liked stock it cannot check (no price, stale data, not an instrument).
* One confirmed defect (strict xfail with a passing control): a public stock verdict can be TRADE while the
  run's banner is NO NEW TRADES.
"""

# ruff: noqa: E501  (long explanatory strings, as in the sibling verification files)

from __future__ import annotations

import re
from dataclasses import fields, replace
from datetime import UTC, datetime
from itertools import combinations

import pytest

from swing_trade_ml.brain import constitution
from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.context import BrainContext
from swing_trade_ml.brain.contracts import IdeaWord, MarketMode, rank
from swing_trade_ml.brain.modules.m07_risk.allocator import Candidate
from swing_trade_ml.brain.modules.m07_risk.module import candidates_from
from swing_trade_ml.brain.modules.m08_decide.engine import decide_idea
from swing_trade_ml.brain.modules.m08_decide.rules import IDEA_RULES
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import SignalType
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.services import public_verdict as pv
from swing_trade_ml.services import risk
from swing_trade_ml.services.what_would_change import RISK_PREFIX, what_would_change
from swing_trade_ml.strategies import brain as brain_strategy
from test_brain_evidence_verification import (
    RULE_SCENARIOS,
    _first_key,
    _watch_from_refusal,
)
from test_brain_m08_engine import POLICY, _idea
from test_what_would_change import _account, _allocated

AS_OF = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


# ------------------------------------------------------------------------------ AC-16: several causes at once


def _merged(rule_ids) -> object:
    """One IdeaFacts in which every named rule's scenario is true at the same time."""
    base = _idea(
        sector_rank=1, sector_total=15
    )  # a top sector, so the (gated) sector rule fires only on request
    changes: dict = {}
    stocks = []
    for rid in rule_ids:
        scenario = RULE_SCENARIOS[rid][0]()
        for f in fields(scenario):
            if f.name in ("stock", "notes", "quality"):
                continue
            value = getattr(scenario, f.name)
            if f.name in ("sector_rank", "sector_total") and value is None:
                continue  # the scenario's default (unranked) must not undo the base's top sector
            if value != getattr(base, f.name):
                changes[f.name] = value
        stocks.append(scenario.stock)
    restrictions = tuple(r for s in stocks for r in s.restrictions)
    trend = "down" if any(s.trend == "down" for s in stocks) else base.stock.trend
    changes["stock"] = replace(base.stock, restrictions=restrictions, trend=trend)
    return replace(base, **changes)


@pytest.fixture
def gates_on(monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_SECTOR_GATE_TOP_N", 3)
    monkeypatch.setattr(settings, "BRAIN_PLAYBOOK_GATE", True)


def _shape(text: str) -> str:
    """The reason with its numbers blanked: the expected-result figure depends on whether the risk gate approved a
    size (its cost is taken from that size), so the same cause quotes a slightly different number in a mix."""
    return re.sub(r"[-+]?\d+(?:\.\d+)?", "#", text)


def test_any_mix_of_causes_gives_the_most_cautious_word_and_that_causes_reason_first(gates_on):
    ids = [r.id for r in IDEA_RULES]  # rule order = the order the engine applies them
    solo = {rid: decide_idea(_merged([rid]), POLICY) for rid in ids}
    assert all(d.word is not IdeaWord.TRADE for d in solo.values()), "every scenario must fire on its own"
    checked = 0
    for size in range(2, len(ids) + 1):
        for subset in combinations(ids, size):
            d = decide_idea(_merged(subset), POLICY)
            most_cautious = min((solo[r].word for r in subset), key=rank)
            winner = next(
                r for r in subset if solo[r].word is most_cautious
            )  # first rule (in order) to reach it
            assert d.word is most_cautious, (subset, d.word)
            assert _shape(d.reasons[0]) == _shape(solo[winner].reasons[0]), (subset, d.reasons[0])
            assert d.downgrade_reason == d.reasons[0] and d.downgraded_from is IdeaWord.TRADE, subset
            assert d.qty == 0, subset
            checked += 1
    assert checked == 2 ** len(ids) - len(ids) - 1  # every mix of two or more rules was walked


def test_a_stronger_cause_that_comes_later_still_goes_first_and_the_risk_refusal_stays_on_record(gates_on):
    d = decide_idea(_merged(["risk_check", "negative_expected_result"]), POLICY)
    assert d.word is IdeaWord.WAIT
    assert "lost money on average" in d.reasons[0]
    assert any("risk check said no" in r for r in d.reasons[1:])
    assert _first_key(d) == "similar_cases_lost"


def test_the_most_cautious_cause_wins_even_when_the_risk_rule_ran_first(gates_on):
    d = decide_idea(_merged(["risk_check", "exchange_watch_list"]), POLICY)
    assert d.word is IdeaWord.AVOID and "ASM Stage 1" in d.reasons[0]
    assert _first_key(d) == "exchange_watch_list"


def test_limit_a_cause_no_more_cautious_than_the_current_word_leaves_no_trace_in_the_record(gates_on):
    """Pinned limit (feeds AC-22): a risk refusal AND a falling stock in a careful market both say WATCH. Only the
    first is stored; the second is skipped by `contracts.downgrade`, so the record cannot show it."""
    d = decide_idea(_merged(["risk_check", "defensive_needs_uptrend"]), POLICY)
    assert d.word is IdeaWord.WATCH and "risk check said no" in d.reasons[0]
    assert not any("falling" in r for r in d.reasons)


# ------------------------------------------------------------------------------ AC-19: a strong score cannot override


def _strong(probability: float):
    return c.Opinion(
        source="model",
        symbol="ABC",
        stance=0.9,
        confidence=0.9,
        probability=probability,
        threshold=0.6,
        reasons=(f"The model scores this stock {probability:.0%}.",),
    )


REFUSALS = {
    "slots": ("POSITION_LIMIT", "All position slots are already in use by your current holdings."),
    "sector": ("SECTOR_CAP", "Banks would go to 31% of your money — over your 25% limit for one sector"),
    "drawdown": ("DRAWDOWN", "Your portfolio is 16% below its peak, so new buys are paused"),
    "halted": ("HALTED", "New entries are paused: owner pause"),
    "market": ("MARKET", "The market mode is NO NEW TRADES, so no new buys are approved."),
    "replay": (
        "REPLAY",
        "Risk checks use today's account, so a replay of a past date never approves a trade.",
    ),
    "error": ("ERROR", "The risk check failed for this stock (boom), so it is refused to stay safe."),
}


@pytest.mark.parametrize("probability", [0.61, 0.9, 0.99, 1.0])
@pytest.mark.parametrize("name", sorted(REFUSALS))
def test_a_top_score_with_a_risk_refusal_is_a_watch_with_no_size_and_the_refusal_first(name, probability):
    rule, text = REFUSALS[name]
    verdict = c.RiskVerdict(symbol="ABC", allowed=False, rule=rule, reason=text)
    d = decide_idea(_idea(opinion=_strong(probability), verdict=verdict), POLICY)
    assert d.word is IdeaWord.WATCH and d.qty == 0
    assert d.reasons[0] == RISK_PREFIX + text
    assert d.downgraded_from is IdeaWord.TRADE and d.downgrade_reason == d.reasons[0]
    assert d.confidence == pytest.approx(
        probability
    )  # the score is kept for display; it did not buy anything


@pytest.mark.parametrize("probability", [0.61, 1.0])
def test_a_top_score_with_no_verdict_at_all_is_a_watch_with_no_size(probability):
    d = decide_idea(_idea(opinion=_strong(probability), verdict=None), POLICY)
    assert d.word is IdeaWord.WATCH and d.qty == 0
    assert d.reasons[0] == "The risk check has not approved this trade."


def test_a_blocked_capacity_run_end_to_end_a_top_score_is_still_watch_with_the_recorded_reason():
    """The real allocator (no free slot) -> the real engine -> the real constitution."""
    verdicts = _allocated([Candidate("ABC", 1000.0, 0.99, None)], _account(free_slots=0))
    d = decide_idea(_idea(opinion=_strong(0.99), verdict=verdicts["ABC"]), POLICY)
    ctx = _context(d, verdicts["ABC"])
    constitution.enforce(ctx)
    final = ctx.decisions["ABC"]
    assert final.word is IdeaWord.WATCH and final.qty == 0
    assert "All position slots are already in use" in final.reasons[0]
    assert what_would_change(final)[0]["key"] == "slots_full"


def _context(decision, verdict=None, *, halted=False, overall_fresh=True, gate=True, own_fresh=True):
    ctx = BrainContext(
        request=c.RunRequest(run_id="v277", kind="nightly", as_of=AS_OF, universe=("ABC",)),
        reader=None,
        risk_gate_ran=gate,
    )
    # A normal run: the market judge and the decision rules answered (constitution C2 / C13, #261 AC-23).
    ctx.trace = [
        c.TraceEvent(step="state", module_id="M10", status="used"),
        c.TraceEvent(step="decide", module_id="M08", status="used"),
    ]
    ctx.market = c.MarketState(mode=MarketMode.NORMAL)
    ctx.banner = c.Banner(mode=MarketMode.NORMAL, headline="Normal")
    if halted:
        ctx.system = c.SystemState(entries_halted=True, halt_reason="owner pause")
    ctx.quality["*"] = c.DataQuality(
        symbol="*",
        score=1.0 if overall_fresh else 0.1,
        fresh=overall_fresh,
        issues=() if overall_fresh else ("index is old",),
    )
    ctx.quality["ABC"] = c.DataQuality(
        symbol="ABC",
        score=1.0 if own_fresh else 0.1,
        fresh=own_fresh,
        issues=() if own_fresh else ("last bar is old",),
    )
    if verdict is not None:
        ctx.verdicts["ABC"] = verdict
    ctx.decisions["ABC"] = decision
    return ctx


ALLOWED = c.RiskVerdict(symbol="ABC", allowed=True, max_qty=25, reason="Sized by risk-per-trade")


@pytest.mark.parametrize(
    ("kwargs", "banner", "needle"),
    [
        ({"halted": True}, MarketMode.NO_NEW_TRADES, "Owner paused new buys"),
        ({"overall_fresh": False}, MarketMode.NO_NEW_TRADES, "Market data is not reliable"),
        ({"gate": False}, MarketMode.NO_NEW_TRADES, "risk gate is not installed"),
        ({"own_fresh": False}, MarketMode.NORMAL, "Data is not reliable today"),
    ],
    ids=["owner-pause", "market-data-stale", "no-risk-gate", "own-data-stale"],
)
def test_a_top_score_the_risk_gate_approved_is_still_lowered_by_each_safety_stop(kwargs, banner, needle):
    draft = decide_idea(_idea(opinion=_strong(0.99), verdict=ALLOWED), POLICY)
    assert draft.word is IdeaWord.TRADE and draft.qty == 25  # the control: with nothing wrong it IS a trade
    ctx = _context(draft, ALLOWED, **kwargs)
    constitution.enforce(ctx)
    final = ctx.decisions["ABC"]
    assert final.word is IdeaWord.WATCH and needle in final.reasons[0]
    assert final.downgraded_from is IdeaWord.TRADE and final.downgrade_reason == final.reasons[0]
    assert ctx.banner.mode is banner
    clean = _context(draft, ALLOWED)
    constitution.enforce(clean)
    assert (
        clean.decisions["ABC"].word is IdeaWord.TRADE
    )  # control: the same decision with nothing wrong stays TRADE


def test_a_denied_verdict_is_caught_by_the_constitution_even_if_a_module_wrote_a_trade():
    """Defence in depth: M08 is skipped (a hand-written TRADE with a big size) and the verdict is a refusal."""
    trade = c.Decision(
        symbol="ABC",
        kind="idea",
        word=IdeaWord.TRADE,
        reasons=("hand-written",),
        entry_low=99.0,
        entry_high=101.0,
        target=108.0,
        stop=96.0,
        qty=500,
    )
    denied = c.RiskVerdict(symbol="ABC", allowed=False, rule="SECTOR_CAP", reason="Banks at 31%")
    ctx = _context(trade, denied)
    constitution.enforce(ctx)
    final = ctx.decisions["ABC"]
    assert final.word is IdeaWord.WATCH and final.qty == 0
    assert final.reasons[0] == constitution.NOT_APPROVED


# ------------------------------------------------------------------------------ strategy and API carry the recorded reason


def _stored(d: c.Decision, **extra) -> BrainDecision:
    return BrainDecision(
        id=1,
        run_id="v277",
        symbol=d.symbol,
        kind=d.kind,
        word=d.word.value,
        stop=d.stop,
        target=d.target,
        qty=d.qty,
        horizon_days=d.horizon_days,
        confidence=d.confidence,
        reasons=list(d.reasons),
        entry_low=d.entry_low,
        entry_high=d.entry_high,
        evidence_text=d.evidence_text,
        downgraded_from=d.downgraded_from.value if d.downgraded_from else None,
        downgrade_reason=d.downgrade_reason,
        **extra,
    )


RUN = BrainRun(id="v277", kind="nightly", live=True, status="done", book="paper", banner_mode="NORMAL")


def _refused_idea(rule: str, text: str, probability: float = 0.99) -> c.Decision:
    return decide_idea(
        _idea(
            opinion=_strong(probability),
            verdict=c.RiskVerdict(symbol="ABC", allowed=False, rule=rule, reason=text),
        ),
        POLICY,
    )


def test_the_strategy_never_places_a_buy_for_a_risk_refused_top_score_and_tags_the_practice_copy():
    d = _refused_idea(*REFUSALS["sector"])
    row = _stored(d)
    normal = brain_strategy.to_signal(row, RUN, 1000.0, practice=False)
    assert normal.signal is SignalType.HOLD and not normal.features.get(brain_strategy.BLOCKED_BY_RISK_KEY)
    practice = brain_strategy.to_signal(row, RUN, 1000.0, practice=True)
    # Practice only: recorded to be scored, tagged so it is never placeable (approvals.py skips the tag).
    assert practice.signal is SignalType.BUY
    assert practice.features[brain_strategy.BLOCKED_BY_RISK_KEY] == "BRAIN_RISK_CHECK"
    assert practice.features["brain_word"] == "WATCH" and practice.features["brain_qty"] == 0


def test_a_not_a_risk_text_downgrade_is_never_even_a_tagged_practice_buy():
    """NOT_APPROVED / owner pause texts do not contain 'but the risk check said no', so no practice BUY either."""
    row = _stored(
        c.downgrade(
            c.Decision(
                symbol="ABC",
                kind="idea",
                word=IdeaWord.TRADE,
                reasons=("x",),
                stop=96.0,
                target=108.0,
                qty=5,
                entry_low=99.0,
                entry_high=101.0,
                horizon_days=15,
            ),
            IdeaWord.WATCH,
            constitution.NOT_APPROVED,
        )
    )
    for practice in (False, True):
        sig = brain_strategy.to_signal(row, RUN, 1000.0, practice=practice)
        assert sig.signal is SignalType.HOLD


def test_the_api_record_of_a_risk_refused_top_score_carries_the_recorded_reason_for_owner_and_customer():
    from swing_trade_ml.api.v1.endpoints.brain import _decision_out

    text = "Banks would go to 31% of your money — over your 25% limit for one sector (you already hold ₹2,40,000 there)"
    d = _refused_idea("SECTOR_CAP", text)
    owner = _decision_out(_stored(d), run=RUN, owner=True, db=None)
    assert owner["word"] == "WATCH" and owner["stock_verdict"] == "WATCH" and owner["qty"] is None
    assert owner["reasons"][0] == RISK_PREFIX + text  # the recorded reason, untouched, for the owner
    assert owner["downgrade_reason"] == owner["reasons"][0]
    assert owner["what_would_change"], "the screen has a line for what would change"
    customer = _decision_out(_stored(d), run=RUN, owner=False, db=None)
    assert customer["word"] == "WATCH" and customer["stock_verdict"] == "WATCH" and customer["qty"] is None
    shown = " ".join([*customer["reasons"], customer["downgrade_reason"] or ""])
    # no account number (the stock's own plan prices are not the account's, so a rupee sign alone is fine)
    assert "2,40,000" not in shown and "you already hold" not in shown and "31%" not in shown
    assert pv.PUBLIC_RISK_LINE in customer["reasons"]  # a number-free line still says a safety check held it
    assert customer["downgrade_reason"] == pv.PUBLIC_RISK_LINE


def test_a_capacity_only_block_keeps_the_stored_watch_and_the_customer_sees_the_stock_verdict():
    from swing_trade_ml.api.v1.endpoints.brain import _decision_out

    d = _refused_idea(*REFUSALS["slots"])
    owner = _decision_out(_stored(d), run=RUN, owner=True, db=None)
    assert owner["word"] == "WATCH" and owner["qty"] is None  # the portfolio's decision is never rewritten
    assert (
        owner["stock_verdict"] == "TRADE" and owner["stock_verdict_restored"] is True
    )  # a design choice, see doc


# ------------------------------------------------------------------------------ DEFECT: TRADE shown under NO NEW TRADES


def _owner_halt_with_full_slots():
    """Real pieces: the allocator refuses on slots BEFORE it asks the halt rule, M08 gives WATCH, the constitution
    then (owner pause) writes the NO NEW TRADES banner but leaves a WATCH alone."""
    verdicts = _allocated([Candidate("ABC", 1000.0, 0.99, None)], _account(free_slots=0))
    d = decide_idea(_idea(opinion=_strong(0.99), verdict=verdicts["ABC"]), POLICY)
    ctx = _context(d, verdicts["ABC"], halted=True)
    constitution.enforce(ctx)
    return ctx


def _public_word(ctx, *, trend="up") -> str:
    d = ctx.decisions["ABC"]
    return pv.stock_verdict(
        kind=d.kind,
        word=d.word.value,
        downgraded_from=d.downgraded_from.value,
        downgrade_reason=d.downgrade_reason,
        reasons=d.reasons,
        banner_mode=ctx.banner.mode.value,
        trend=lambda: trend,
    ).word


def test_control_with_a_normal_banner_a_capacity_only_block_is_restored_for_the_public_screen():
    verdicts = _allocated([Candidate("ABC", 1000.0, 0.99, None)], _account(free_slots=0))
    d = decide_idea(_idea(opinion=_strong(0.99), verdict=verdicts["ABC"]), POLICY)
    ctx = _context(d, verdicts["ABC"])
    constitution.enforce(ctx)
    assert ctx.banner.mode is MarketMode.NORMAL and _public_word(ctx) == "TRADE"


def test_control_an_owner_pause_with_a_non_capacity_refusal_stays_watch_publicly():
    d = _refused_idea(*REFUSALS["sector"])
    ctx = _context(d, c.RiskVerdict(symbol="ABC", allowed=False, rule="SECTOR_CAP", reason="x"), halted=True)
    constitution.enforce(ctx)
    assert ctx.banner.mode is MarketMode.NO_NEW_TRADES and _public_word(ctx) == "WATCH"


@pytest.mark.xfail(
    strict=False,  # fixed by PR #643 (Feature 4 X4): non-strict so merge order does not matter; remove after both merge
    raises=AssertionError,
    reason="#277 defect: with an owner pause (banner NO NEW TRADES) and a capacity refusal on record, "
    "public_verdict.stock_verdict restores TRADE (it only proves the trend when the banner is not NORMAL) "
    "while the same screen's banner says no new trades. services/public_verdict.py:114-128.",
)
def test_a_public_stock_verdict_is_never_trade_while_the_run_banner_is_no_new_trades():
    ctx = _owner_halt_with_full_slots()
    assert ctx.banner.mode is MarketMode.NO_NEW_TRADES
    assert ctx.decisions["ABC"].word is IdeaWord.WATCH  # the stored word is right
    assert _public_word(ctx) != "TRADE"


# ------------------------------------------------------------------------------ AC-23: M07 refuses what it cannot check


class _View:
    """Just enough ContextView for M07's candidate step."""

    def __init__(self, snapshots, quality, instrument_ids=None):
        self.opinions = (
            c.Opinion(
                source="model",
                symbol="ABC",
                stance=0.9,
                confidence=0.9,
                probability=0.9,
                threshold=0.6,
                reasons=("x",),
            ),
        )
        self.snapshots, self.quality = snapshots, quality
        self.reader = type(
            "R", (), {"instrument_id": staticmethod(lambda s: (instrument_ids or {}).get(s))}
        )()


def test_m07_refuses_a_liked_stock_with_no_price_with_stale_data_and_names_the_missing_check():
    good_snap = {"ABC": c.Snapshot(symbol="ABC", as_of="2026-12-04", close=100.0)}
    fresh = {"ABC": c.DataQuality(symbol="ABC", score=1.0, fresh=True)}
    stale = {"ABC": c.DataQuality(symbol="ABC", score=0.2, fresh=False, issues=("last bar is old",))}
    cands, refusals = candidates_from(_View(good_snap, fresh, {"ABC": 1}))
    assert [x.symbol for x in cands] == ["ABC"] and refusals == []  # control
    cands, refusals = candidates_from(_View({}, fresh))
    assert cands == [] and refusals[0].rule == "NO_PRICE" and not refusals[0].allowed
    cands, refusals = candidates_from(_View(good_snap, stale))
    assert cands == [] and refusals[0].rule == "DATA" and "last bar is old" in refusals[0].reason


def test_limit_m07_treats_a_missing_quality_record_as_ok_and_only_the_constitution_stops_it():
    """Pinned limit (AC-23): no quality record for a stock is not a refusal in M07 (`quality is not None and not
    fresh`). The stock still cannot be a TRADE: constitution `_cap_trade` lowers it (DATA_NOT_CHECKED)."""
    good_snap = {"ABC": c.Snapshot(symbol="ABC", as_of="2026-12-04", close=100.0)}
    cands, refusals = candidates_from(_View(good_snap, {}, {"ABC": 1}))
    assert [x.symbol for x in cands] == ["ABC"] and refusals == []
    draft = decide_idea(_idea(opinion=_strong(0.99), verdict=ALLOWED), POLICY)
    ctx = _context(draft, ALLOWED)
    del ctx.quality["ABC"]
    constitution.enforce(ctx)
    assert ctx.decisions["ABC"].word is IdeaWord.WATCH
    assert ctx.decisions["ABC"].reasons[0] == constitution.DATA_NOT_CHECKED


# ------------------------------------------------------------------------------ G-F: LIQUIDITY and CASH


def test_liquidity_refusal_through_the_real_gate_is_a_watch_that_maps_to_a_specific_line(
    db_session, monkeypatch
):
    from test_portfolio_risk_layer import _flat_deployable, _instrument, _seed_candles, _strategy

    _flat_deployable(monkeypatch, 1.0)
    strat = _strategy(db_session, name="s277_liq")
    thin = _instrument(db_session, "S277THIN")
    _seed_candles(
        db_session, thin.id, days=risk.ADV_LOOKBACK_DAYS, close=100.0, volume=100
    )  # about 10,000 a day
    db_session.commit()
    decision = risk.check_entry(
        db_session,
        mode="paper",
        instrument_id=thin.id,
        price=500.0,
        stop_loss=480.0,
        portfolio_value=1_000_000.0,
        available_cash=1_000_000.0,
        strategy=strat,
    )
    assert decision.allowed is False and decision.rule == "LIQUIDITY", decision
    watch = _watch_from_refusal(decision.reason)
    key = _first_key(watch)
    assert key not in {"account_limits", "unknown"}, what_would_change(watch)
    assert (
        pv.is_capacity_reason(RISK_PREFIX + decision.reason) is False
    )  # a stock fact, never restored to TRADE


def test_liquidity_control_a_liquid_stock_is_allowed(db_session, monkeypatch):
    from test_portfolio_risk_layer import _flat_deployable, _instrument, _seed_candles, _strategy

    _flat_deployable(monkeypatch, 1.0)
    strat = _strategy(db_session, name="s277_liq_ok")
    deep = _instrument(db_session, "S277DEEP")
    _seed_candles(db_session, deep.id, days=risk.ADV_LOOKBACK_DAYS, close=500.0, volume=2_000_000)
    db_session.commit()
    decision = risk.check_entry(
        db_session,
        mode="paper",
        instrument_id=deep.id,
        price=500.0,
        stop_loss=480.0,
        portfolio_value=1_000_000.0,
        available_cash=1_000_000.0,
        strategy=strat,
    )
    assert decision.allowed is True, decision


def test_cash_refusal_cannot_be_reached_the_size_is_taken_from_the_cash_after_costs():
    """The gate's 'CASH' rule fires only if the sized buy costs more than the cash. `_size` caps the quantity by
    `_affordable_quantity` (the share count whose FULL cost, slippage and charges included, fits the cash), and
    quantities are floored, so this holds for every price and cash amount tried."""
    for price in (7.5, 99.0, 523.4, 2_999.0, 41_000.0):
        for cash in (1_000.0, 12_345.0, 50_000.0, 333_333.0, 9_999_999.0):
            qty = int(risk._affordable_quantity(price, cash))
            assert risk.buy_cost(price, qty) <= cash, (price, cash, qty)
    assert (
        risk._CEILING_RULES["available cash"] == "CASH"
    )  # the label the size step would use if cash were binding
