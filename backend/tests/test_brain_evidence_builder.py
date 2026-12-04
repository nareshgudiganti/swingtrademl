"""#261 slice S1: the per-decision evidence builder (pure; nothing here is stored yet).

Design: docs/superpowers/specs/2026-12-04-261-brain-decision-evidence-design.md (sections 1-3).
Each test builds a
BrainContext by hand, so no database and no clock are involved.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime

from swing_trade_ml.brain import constitution
from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain import evidence as ev
from swing_trade_ml.brain.context import BrainContext
from swing_trade_ml.brain.contracts import HoldingWord, IdeaWord, MarketMode
from swing_trade_ml.brain.modules.m08_decide.policy import DecidePolicy

SYM = "ABC"
SCORE_MODEL = {"model_id": 2, "name": "swing_classifier", "version": "v1", "horizon_days": 5}
REQUIRED = {
    "data_quality",
    "data_freshness",
    "market_state",
    "model_opinion",
    "prediction_identity",
    "risk_gate",
    "decision_rules",
}


def _trace(**status_by_module: str) -> list[c.TraceEvent]:
    used = {
        "M01": "used",
        "M10": "used",
        "M08": "used",
        "M05": "shadow",
        "M06": "shadow",
        "M12": "shadow",
        "M13": "used",
    }
    used.update(status_by_module)
    return [c.TraceEvent(step="", module_id=m, status=s) for m, s in used.items()]


def _ctx(**overrides) -> BrainContext:
    base = {
        "request": c.RunRequest(
            run_id="r1", kind="nightly", as_of=datetime(2026, 12, 3, 12, tzinfo=UTC), universe=(SYM,)
        ),
        "reader": None,
        "quality": {SYM: c.DataQuality(symbol=SYM, score=1.0, fresh=True, last_bar_date="2026-12-03")},
        "banner": c.Banner(mode=MarketMode.NORMAL, headline="Normal market."),
        "opinions": [
            c.Opinion(
                source="model",
                symbol=SYM,
                stance=0.5,
                confidence=0.8,
                reasons=("r",),
                probability=0.8,
                threshold=0.6,
                horizon_days=5,
            )
        ],
        "verdicts": {SYM: c.RiskVerdict(symbol=SYM, allowed=True, max_qty=10)},
        "risk_gate_ran": True,
        "trace": _trace(),
    }
    base.update(overrides)
    return BrainContext(**base)


def _trade() -> c.Decision:
    return c.Decision(
        symbol=SYM,
        kind="idea",
        word=IdeaWord.TRADE,
        reasons=("The active model scores this stock 80 out of 100.",),
        qty=10,
    )


def _checks(ctx: BrainContext, decision: c.Decision | None = None, **kw) -> dict[str, dict]:
    kw.setdefault("score_model", SCORE_MODEL)
    kw.setdefault("policy", DecidePolicy())
    kw.setdefault("sector_gate_top_n", 0)
    kw.setdefault("playbook_gate", False)
    return {r["check"]: r for r in ev.decision_checks(ctx, decision or _trade(), **kw)}


def test_a_clean_trade_passes_every_required_check_and_names_the_optional_ones():
    checks = _checks(_ctx())

    assert {k for k, r in checks.items() if r["required"]} == REQUIRED
    assert all(checks[k]["state"] == ev.PASS for k in REQUIRED)
    assert checks["similar_cases"] == {**checks["similar_cases"], "state": ev.SKIPPED, "mode": "shadow"}
    assert checks["sector"]["state"] == ev.SKIPPED and checks["sector"]["reason_code"] == "GATE_OFF"
    assert checks["data_freshness"]["inputs_as_of"] == "2026-12-03"


def test_every_record_has_the_same_keys_and_is_plain_json():
    records = ev.decision_checks(
        _ctx(),
        _trade(),
        score_model=SCORE_MODEL,
        policy=DecidePolicy(),
        sector_gate_top_n=0,
        playbook_gate=False,
    )

    assert {tuple(sorted(r)) for r in records} == {tuple(sorted(ev.RECORD_KEYS))}
    assert all(r["state"] in ev.STATES for r in records)
    json.dumps(records)  # stored as JSONB later (S3): must serialise as is


def test_no_quality_record_makes_both_data_checks_unavailable():
    checks = _checks(_ctx(quality={}))

    for name in ("data_quality", "data_freshness"):
        assert checks[name]["state"] == ev.UNAVAILABLE and checks[name]["reason_code"] == "DATA_NOT_CHECKED"


def test_a_stale_bar_blocks_freshness_and_says_which_bar():
    stale = c.DataQuality(symbol=SYM, score=1.0, fresh=False, last_bar_date="2026-09-21")
    checks = _checks(_ctx(quality={SYM: stale}))

    assert checks["data_quality"]["state"] == ev.PASS
    assert checks["data_freshness"] == {
        **checks["data_freshness"],
        "state": ev.BLOCK,
        "reason_code": "DATA_STALE",
        "inputs_as_of": "2026-09-21",
    }


def test_the_risk_gate_is_unavailable_when_it_did_not_run_and_blocks_with_its_own_rule_when_it_refuses():
    assert _checks(_ctx(risk_gate_ran=False))["risk_gate"]["reason_code"] == "NO_RISK_GATE"
    refused = {
        SYM: c.RiskVerdict(symbol=SYM, allowed=False, rule="POSITION_LIMIT", reason="All slots are full.")
    }
    watch = c.Decision(
        symbol=SYM,
        kind="idea",
        word=IdeaWord.WATCH,
        downgraded_from=IdeaWord.TRADE,
        reasons=("Good idea, but the risk check said no: All slots are full.",),
        downgrade_reason="Good idea, but the risk check said no: All slots are full.",
    )

    checks = _checks(_ctx(verdicts=refused), watch)

    assert checks["risk_gate"] == {**checks["risk_gate"], "state": ev.BLOCK, "reason_code": "POSITION_LIMIT"}
    assert checks["decision_rules"]["state"] == ev.BLOCK
    assert ev.primary_reason_code(watch, refused[SYM]) == "POSITION_LIMIT"


def test_constitution_reasons_get_their_own_codes():
    for text, code in (
        (constitution.NO_RISK_GATE, "NO_RISK_GATE"),
        (constitution.DATA_NOT_CHECKED, "DATA_NOT_CHECKED"),
        (constitution.NOT_APPROVED, "NOT_APPROVED"),
        (constitution.BAD_PLAN, "BAD_PLAN"),
    ):
        d = c.Decision(symbol=SYM, kind="idea", word=IdeaWord.WATCH, reasons=(text,), downgrade_reason=text)
        assert ev.primary_reason_code(d, None) == code


def test_a_trade_has_no_primary_reason_code_and_an_unknown_reason_is_none_not_a_guess():
    assert ev.primary_reason_code(_trade(), None) is None
    other = c.Decision(
        symbol=SYM, kind="idea", word=IdeaWord.WAIT, reasons=("Something new.",), downgrade_reason="x"
    )
    assert ev.primary_reason_code(other, None) == "UNMAPPED"


def test_a_no_new_trades_banner_blocks_the_market_check():
    checks = _checks(_ctx(banner=c.Banner(mode=MarketMode.NO_NEW_TRADES, headline="Crash day.")))
    assert checks["market_state"]["state"] == ev.BLOCK


def test_the_market_check_is_unavailable_when_the_judge_did_not_answer_and_the_market_is_not_halted():
    checks = _checks(
        _ctx(trace=_trace(M10="fallback"), banner=c.Banner(mode=MarketMode.DEFENSIVE, headline="x"))
    )
    assert checks["market_state"]["state"] == ev.UNAVAILABLE and checks["market_state"]["mode"] == "fallback"


def test_model_opinion_and_prediction_identity():
    no_score = _checks(_ctx(opinions=[]))
    assert no_score["model_opinion"]["state"] == ev.UNAVAILABLE
    assert no_score["prediction_identity"]["state"] == ev.SKIPPED

    low = replace(_ctx().opinions[0], probability=0.4)
    assert _checks(_ctx(opinions=[low]))["model_opinion"]["state"] == ev.BLOCK

    unknown_model = _checks(_ctx(), score_model=None)
    assert unknown_model["prediction_identity"]["state"] == ev.UNAVAILABLE


def test_too_few_similar_cases_is_unavailable_with_the_count_not_hidden():
    recall = c.Recall(symbol=SYM, n_similar=12, hit_rate=0.3)
    checks = _checks(_ctx(recalls={SYM: recall}, trace=_trace(M05="used")))

    assert checks["similar_cases"] == {
        **checks["similar_cases"],
        "state": ev.UNAVAILABLE,
        "reason_code": "TOO_FEW_SIMILAR_CASES",
        "value": 12,
    }


def test_gates_that_are_on_make_their_checks_required():
    checks = _checks(_ctx(), sector_gate_top_n=5, playbook_gate=True)
    assert checks["sector"]["required"] and checks["setups"]["required"]


def test_a_results_window_blocks_the_news_check():
    soon = c.Situation(
        scope="stock", subject=SYM, label="results soon", confidence=0.9, evidence=("Results on 8 Dec",)
    )
    assert _checks(_ctx(situations=[soon]))["news_events"]["state"] == ev.BLOCK


def test_a_holding_skips_the_checks_holding_rules_do_not_use():
    hold = c.Decision(symbol=SYM, kind="holding", word=HoldingWord.HOLD, reasons=("On track.",))
    checks = _checks(_ctx(), hold)
    assert checks["risk_gate"]["state"] == ev.SKIPPED and checks["model_opinion"]["state"] == ev.SKIPPED


def test_counts_add_up_per_check_and_state():
    ctx = _ctx()
    per_decision = {
        "ABC:idea": ev.decision_checks(
            ctx,
            _trade(),
            score_model=SCORE_MODEL,
            policy=DecidePolicy(),
            sector_gate_top_n=0,
            playbook_gate=False,
        )
    }
    counts = ev.check_counts(per_decision.values())

    assert counts["risk_gate"] == {ev.PASS: 1, ev.BLOCK: 0, ev.UNAVAILABLE: 0, ev.SKIPPED: 0}


def test_the_builder_is_pure_same_context_same_record():
    ctx = _ctx()
    assert _checks(ctx) == _checks(ctx)


def test_the_policy_record_names_its_numbers_and_changes_version_when_one_changes():
    a = ev.policy_record(DecidePolicy(), sector_gate_top_n=0, playbook_gate=False)
    b = ev.policy_record(DecidePolicy(), sector_gate_top_n=0, playbook_gate=False)
    changed = ev.policy_record(DecidePolicy(target_pct=0.09), sector_gate_top_n=0, playbook_gate=False)

    assert a == b and len(a["version"]) == 16
    assert a["values"]["target_pct"] == 0.08 and a["values"]["horizon_days"] == 15
    assert a["values"]["disabled"] == [] and a["values"]["sector_gate_top_n"] == 0
    assert changed["version"] != a["version"]
    json.dumps(a)


def test_each_rule_prefix_the_builder_matches_is_still_in_the_rules_text():
    """Guard until slice S4 records rule ids: rewording a rule must fail here, not silently lose its code."""
    from pathlib import Path

    from swing_trade_ml.brain.modules.m08_decide import rules

    source = Path(rules.__file__).read_text(encoding="utf-8")
    missing = [prefix for prefix, _ in ev._RULE_PREFIXES if prefix not in source]
    assert not missing


def test_a_runs_data_manifest_records_the_policy_it_decided_with(db_session):
    """S1: every stored run says which decision numbers were in force (design section 1, `policy`)."""
    from swing_trade_ml.brain.data_manifest import build_data_manifest
    from swing_trade_ml.brain.modules.m08_decide.policy import DEFAULT_POLICY
    from swing_trade_ml.core.config import settings

    req = c.RunRequest(
        run_id="pol-run", kind="nightly", as_of=datetime(2026, 12, 3, 12, tzinfo=UTC), universe=(SYM,)
    )
    manifest = build_data_manifest(db_session, req, BrainContext(request=req, reader=None))

    expected = ev.policy_record(
        DEFAULT_POLICY,
        sector_gate_top_n=settings.BRAIN_SECTOR_GATE_TOP_N,
        playbook_gate=settings.BRAIN_PLAYBOOK_GATE,
    )
    assert manifest["policy"] == expected


# --- review fixes (4 Dec): the record must agree with what the rules actually did


def _wait(text: str) -> c.Decision:
    return c.Decision(
        symbol=SYM,
        kind="idea",
        word=IdeaWord.WAIT,
        reasons=(text,),
        downgrade_reason=text,
        downgraded_from=IdeaWord.TRADE,
    )


def test_the_sector_check_blocks_outside_the_top_n_and_is_unavailable_without_a_rank(monkeypatch):
    monkeypatch.setattr(ev, "sector_index_of", lambda s: "NIFTY IT")
    ranked = {"NIFTY IT": c.SectorState(sector="NIFTY IT", rank=9, of_total=15)}
    assert _checks(_ctx(sectors=ranked), sector_gate_top_n=5)["sector"]["state"] == ev.BLOCK
    top = {"NIFTY IT": c.SectorState(sector="NIFTY IT", rank=2, of_total=15)}
    assert _checks(_ctx(sectors=top), sector_gate_top_n=5)["sector"]["state"] == ev.PASS
    assert _checks(_ctx(sectors={}), sector_gate_top_n=5)["sector"]["state"] == ev.UNAVAILABLE


def test_the_setups_check_follows_the_decision_while_the_playbook_gate_is_on():
    blocked = _checks(
        _ctx(), _wait("No classic setup (pullback or breakout on volume) today."), playbook_gate=True
    )
    assert blocked["setups"]["state"] == ev.BLOCK
    assert _checks(_ctx(), playbook_gate=True)["setups"]["state"] == ev.PASS  # a TRADE got past the gate
    avoid = c.Decision(
        symbol=SYM, kind="idea", word=IdeaWord.AVOID, reasons=("On the exchange's watch list (ASM).",)
    )
    assert _checks(_ctx(), avoid, playbook_gate=True)["setups"]["reason_code"] == "NOT_RECORDED_UNTIL_S4"


def test_similar_cases_block_when_their_rule_fired():
    recall = c.Recall(symbol=SYM, n_similar=40, hit_rate=0.05)
    lost = _wait("Similar cases lost money on average (expected -0.40 R per trade after costs).")
    checks = _checks(_ctx(recalls={SYM: recall}, trace=_trace(M05="used")), lost)
    assert checks["similar_cases"]["state"] == ev.BLOCK


def test_a_liked_stock_with_no_risk_verdict_is_unavailable_not_skipped():
    checks = _checks(_ctx(verdicts={}))
    assert (
        checks["risk_gate"]["state"] == ev.UNAVAILABLE
        and checks["risk_gate"]["reason_code"] == "NOT_APPROVED"
    )
    disliked = replace(_ctx().opinions[0], probability=0.3)
    assert _checks(_ctx(verdicts={}, opinions=[disliked]))["risk_gate"]["state"] == ev.SKIPPED


def test_an_opinion_without_a_probability_is_judged_by_its_stance_like_the_rules():
    stance_only = c.Opinion(source="model", symbol=SYM, stance=0.4, confidence=0.7, reasons=("r",))
    assert _checks(_ctx(opinions=[stance_only]))["model_opinion"]["state"] == ev.PASS


def test_event_and_constitution_stop_reasons_get_codes_and_unknown_text_is_unmapped():
    soon = c.Situation(
        scope="stock", subject=SYM, label="results soon", confidence=0.9, evidence=("Results on 8 Dec",)
    )
    avoid = c.Decision(
        symbol=SYM,
        kind="idea",
        word=IdeaWord.AVOID,
        reasons=("Results on 8 Dec — the brain avoids new trades around this.",),
    )
    assert ev.primary_reason_code(avoid, None, situations=[soon]) == "event_window"
    for text, code in (
        ("Owner paused new buys: holiday.", "NEW_BUYS_PAUSED"),
        ("Market data is not reliable today: NIFTY is stale", "MARKET_DATA_UNRELIABLE"),
        ("Data is not reliable today (stale bar).", "DATA_STALE"),
    ):
        d = c.Decision(symbol=SYM, kind="idea", word=IdeaWord.WATCH, reasons=(text,), downgrade_reason=text)
        assert ev.primary_reason_code(d, None) == code
    other = c.Decision(
        symbol=SYM, kind="idea", word=IdeaWord.WAIT, reasons=("Something new.",), downgrade_reason="x"
    )
    assert ev.primary_reason_code(other, None) == "UNMAPPED"


def test_a_halt_the_constitution_set_is_attributed_to_it_not_to_the_market_judge():
    halted = _ctx(
        banner=c.Banner(mode=MarketMode.NO_NEW_TRADES, headline=constitution.NO_RISK_GATE),
        risk_gate_ran=False,
    )
    assert _checks(halted)["market_state"]["module"] == "constitution"


# --- second review (4 Dec): holdings, inputs time, banner caps, module modes, disabled rules, horizon, safety


def _holding(word, text):
    return c.Decision(symbol=SYM, kind="holding", word=word, reasons=(text,))


def test_holding_reasons_get_their_rule_codes_and_a_holding_word_is_not_held_back():
    cases = (
        (
            HoldingWord.EXIT,
            "Stop hit: the price Rs 90 is at or below the stop Rs 92; the exit rules sell it.",
            "stop_hit",
        ),
        (HoldingWord.REDUCE, "Up +5.2%: the first target (+5%) is reached — book half.", "first_target"),
        (
            HoldingWord.MONITOR,
            "Falling behind similar trades. What has changed: nothing obvious.",
            "off_track",
        ),
        (
            HoldingWord.MONITOR,
            "The market is careful and this stock is falling — watch it closely.",
            "careful_market_falling",
        ),
        (HoldingWord.MONITOR, "Trailing NIFTY by 12% over 60 days.", "lagging_nifty"),
    )
    for word, text, code in cases:
        checks = _checks(_ctx(), _holding(word, text))
        assert checks["decision_rules"]["reason_code"] == code, text
        assert checks["decision_rules"]["state"] == ev.PASS


def test_every_required_check_that_ran_names_its_inputs_date():
    for r in _checks(_ctx()).values():
        if r["required"] and r["state"] != ev.SKIPPED:
            assert r["inputs_as_of"], r["check"]


def test_a_trade_capped_by_the_market_judges_halt_has_the_no_new_trades_code():
    headline = "NIFTY fell 4% today."
    halted = _ctx(banner=c.Banner(mode=MarketMode.NO_NEW_TRADES, headline=headline))
    capped = c.Decision(
        symbol=SYM,
        kind="idea",
        word=IdeaWord.WATCH,
        reasons=(headline,),
        downgrade_reason=headline,
        downgraded_from=IdeaWord.TRADE,
    )
    assert _checks(halted, capped)["decision_rules"]["reason_code"] == "NO_NEW_TRADES"


def test_the_data_checks_are_unavailable_when_the_data_check_module_did_not_answer():
    checks = _checks(_ctx(trace=_trace(M01="fallback")))
    assert (
        checks["data_quality"]["state"] == ev.UNAVAILABLE
        and checks["data_freshness"]["state"] == ev.UNAVAILABLE
    )


def test_a_rule_the_policy_disables_is_skipped():
    checks = _checks(_ctx(), policy=DecidePolicy(disabled=frozenset({"event_window"})))
    assert (
        checks["news_events"]["state"] == ev.SKIPPED
        and checks["news_events"]["reason_code"] == "RULE_DISABLED"
    )


def test_the_prediction_horizon_comes_from_the_model_record_and_is_none_when_unknown():
    assert _checks(_ctx())["model_opinion"]["value"]["horizon_days"] == 5
    no_model = _checks(_ctx(), score_model=None)
    assert no_model["model_opinion"]["value"]["horizon_days"] is None


def test_a_missing_risk_verdict_has_one_code_everywhere():
    text = "The risk check has not approved this trade."
    d = c.Decision(symbol=SYM, kind="idea", word=IdeaWord.WATCH, reasons=(text,), downgrade_reason=text)
    checks = _checks(_ctx(verdicts={}), d)
    assert checks["risk_gate"]["reason_code"] == checks["decision_rules"]["reason_code"] == "NOT_APPROVED"


def test_the_policy_record_can_never_fail_a_runs_store(monkeypatch):
    from swing_trade_ml.brain import data_manifest

    def boom(*a, **k):
        raise RuntimeError("bad setting")

    monkeypatch.setattr(ev, "policy_record", boom)
    assert data_manifest._policy_record() is None
