# ruff: noqa: E501 (long plain-English test text)
"""#276 verification: M04 (situations), M05 (memory), M06 (calibrated reason) and the fallback model opinion, traced into M08
and the stored decision row. Tests only; nothing here changes the Brain, a model or the trial.

Findings note: docs/verification/276-brain-m04-m06.md. Existing coverage re-run and cited there: test_brain_m04_situations.py,
test_brain_m05_memory.py, test_brain_m06_*.py, test_brain_m12_stock.py, test_horizon_385_mixup.py,
test_brain_evidence_verification.py, test_brain_score_evidence*.py.

New here (gaps no existing test covered): what a shadow M05/M06/M12 changes in a decision (nothing), whether pattern tags reach
a decision, the "no similar case" wording when cases exist but are too few, which columns the stored row has (and has not), and
the stored model identity of a below-buy-level WAIT.
"""

from __future__ import annotations

from brain_fakes import (
    FakeReader,
    allow_all_risk_gate,
    fresh_quality,
    make_module,
    normal_market_judge,
    registry,
    request,
)
from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.contracts import IdeaWord
from swing_trade_ml.brain.module import Mode, Step
from swing_trade_ml.brain.modules.m08_decide.engine import decide_idea
from swing_trade_ml.brain.modules.m08_decide.module import DecisionEngine
from swing_trade_ml.brain.modules.m08_decide.policy import DecidePolicy
from swing_trade_ml.db.models.brain import BrainDecision
from test_brain_m08_engine import _idea

POLICY = DecidePolicy()


def _full_brain(*extra):
    return registry(
        allow_all_risk_gate(max_qty=12), fresh_quality(), normal_market_judge(), *extra, DecisionEngine
    )


def _m05(recall: c.Recall):
    return make_module(
        "M05", Step.REMEMBER, writes=("Recall@1",), run=lambda view: c.Contribution(recalls=(recall,))
    )


def _m12_setup_tags():
    def run(view):
        sits = tuple(
            c.Situation(scope="stock", subject="ABC", label=lbl, confidence=0.6, evidence=(f"ABC: {lbl}.",))
            for lbl in ("breakout", "extended", "pullback in up-trend")
        )
        return c.Contribution(situations=sits)

    return make_module("M12", Step.RECOGNISE, writes=("Situation@1",), run=run)


# ---------------------------------------------------------------- M05: a similar-case record and the "no record" state

GOOD_RECALL = c.Recall(symbol="ABC", n_similar=120, hit_rate=0.45, p25=-0.03, p75=0.07)


def test_m05_in_use_puts_its_cases_into_the_decision_evidence():
    from swing_trade_ml.brain.runner import execute

    reg = _full_brain(_m05(GOOD_RECALL))
    ctx = execute(request(), FakeReader(probabilities={"ABC": 0.9}), reg, modes={"M05": Mode.ON})
    assert "Similar cases: 120" in ctx.decisions["ABC"].evidence_text


def test_m05_in_shadow_changes_nothing_in_the_decision_and_the_card_says_no_record():
    """Control for the finding: the same recall, run in shadow (M05's own default), never reaches M08."""
    from swing_trade_ml.brain.runner import execute

    reg = _full_brain(_m05(GOOD_RECALL))
    ctx = execute(request(), FakeReader(probabilities={"ABC": 0.9}), reg, modes={"M05": Mode.SHADOW})
    assert "ABC" not in ctx.recalls and ctx.shadow["M05"].recalls[0].n_similar == 120
    d = ctx.decisions["ABC"]
    # The point: a shadow recall never reaches the card. The no-record wording changes in PR #644 (X8).
    no_record = ("No similar-case record yet", "Similar-case check is not switched on yet")
    assert any(t in d.evidence_text for t in no_record) and "Similar cases:" not in d.evidence_text


def test_the_recall_manifest_default_is_shadow_for_m05_m06_and_m12_but_on_for_m04():
    import swing_trade_ml.brain.modules  # noqa: F401
    from swing_trade_ml.brain.module import REGISTRY

    assert {m: REGISTRY.get(m).manifest.default_mode for m in ("M04", "M05", "M06", "M12")} == {
        "M04": Mode.ON,
        "M05": Mode.SHADOW,
        "M06": Mode.SHADOW,
        "M12": Mode.SHADOW,
    }


def test_too_few_similar_cases_are_reported_as_a_count_not_as_no_record():
    """Regression for X8, fixed by PR #644: with 12 cases (the policy needs 30) the card says 12 were found and
    that 30 are needed, and uses none of their numbers. It no longer says 'No similar-case record yet'."""
    few = c.Recall(symbol="ABC", n_similar=12, hit_rate=0.6, p25=-0.02, p75=0.06)
    text = decide_idea(_idea(recall=few), POLICY).evidence_text
    assert "12 similar past cases found" in text
    assert f"at least {POLICY.min_similar_cases} are needed" in text
    assert "No similar-case record yet" not in text and "60%" not in text  # the hit rate is not used
    enough = c.Recall(symbol="ABC", n_similar=POLICY.min_similar_cases, hit_rate=0.6, p25=-0.02, p75=0.06)
    assert "Similar cases: 30" in decide_idea(_idea(recall=enough), POLICY).evidence_text  # the control


def test_the_losing_cases_rule_is_silent_without_enough_cases_and_speaks_with_them():
    losing = c.Recall(symbol="ABC", n_similar=120, hit_rate=0.2, p25=-0.04, p75=0.02)
    assert decide_idea(_idea(recall=losing), POLICY).word is IdeaWord.WAIT  # control: speaks with 120 cases
    few = c.Recall(symbol="ABC", n_similar=5, hit_rate=0.0, p25=-0.04, p75=-0.04)
    assert decide_idea(_idea(recall=few), POLICY).word is IdeaWord.TRADE
    assert decide_idea(_idea(recall=None), POLICY).word is IdeaWord.TRADE


# ---------------------------------------------------------------- M04 / M12 pattern tags: what reaches a decision


def test_pattern_tags_do_not_change_the_decision_word_reasons_or_levels():
    base = decide_idea(_idea(), POLICY)
    tags = tuple(
        c.Situation(scope="stock", subject="ABC", label=lbl, confidence=0.6, evidence=(f"ABC: {lbl}.",))
        for lbl in ("breakout", "extended", "pullback in up-trend", "breakdown", "base", "up-trend")
    )
    tagged = decide_idea(_idea(situations=tags), POLICY)
    assert tagged == base  # no rule reads these labels; only 'results soon' / 'event blackout' do
    avoid = decide_idea(
        _idea(
            situations=(
                c.Situation(
                    scope="stock", subject="ABC", label="event blackout", confidence=0.9, evidence=("x",)
                ),
            )
        ),
        POLICY,
    )
    assert avoid.word is IdeaWord.AVOID  # control: a situation the rules DO read


def test_m12_setup_tags_run_through_a_full_brain_leave_the_stored_decision_unchanged():
    from swing_trade_ml.brain.runner import execute

    plain = execute(request(), FakeReader(probabilities={"ABC": 0.9}), _full_brain(), modes={})
    tagged = execute(
        request(),
        FakeReader(probabilities={"ABC": 0.9}),
        _full_brain(_m12_setup_tags()),
        modes={"M12": Mode.ON},
    )
    assert [s.label for s in tagged.situations if s.subject == "ABC"].count(
        "breakout"
    ) == 1  # the tag is in the run's situations
    assert tagged.decisions["ABC"] == plain.decisions["ABC"]


def test_a_shadow_pattern_module_leaves_no_tag_in_the_run_situations():
    from swing_trade_ml.brain.runner import execute

    ctx = execute(
        request(),
        FakeReader(probabilities={"ABC": 0.9}),
        _full_brain(_m12_setup_tags()),
        modes={"M12": Mode.SHADOW},
    )
    assert not any(s.label == "breakout" for s in ctx.situations)
    assert [e.status for e in ctx.trace if e.module_id == "M12"] == ["shadow"]


# ---------------------------------------------------------------- the score's identity on the decision


def _decision_with_model(horizon: int | None, source: str = "model"):
    return c.Opinion(
        source=source,
        symbol="ABC",
        stance=0.4,
        confidence=0.4,
        probability=0.7,
        threshold=0.6,
        horizon_days=horizon or 15,
        reasons=(
            "The active model (swing_classifier v2) scores this stock 70 out of 100 on its 5-day ranking; its buy level is 60. This is a ranking, not a chance.",
        ),
    )


def test_a_trade_keeps_the_score_source_and_the_model_label_in_its_reasons_but_the_plan_horizon_stays_15():
    d = decide_idea(_idea(opinion=_decision_with_model(5)), POLICY)
    assert (d.word, d.confidence, d.confidence_source, d.horizon_days) == (IdeaWord.TRADE, 0.7, "model", 15)
    assert d.reasons[0].startswith("The active model (swing_classifier v2)")


def test_a_below_buy_level_wait_names_no_model_and_no_score_horizon():
    """The row of a WAIT keeps the score and its source, but nothing on it says which model or which horizon."""
    low = c.Opinion(
        source="model",
        symbol="ABC",
        stance=0.1,
        confidence=0.1,
        probability=0.55,
        threshold=0.6,
        horizon_days=5,
        reasons=(
            "The active model (swing_classifier v2) scores this stock 55 out of 100 on its 5-day ranking; its buy level is 60. This is a ranking, not a chance.",
        ),
    )
    d = decide_idea(_idea(opinion=low), POLICY)
    assert d.word is IdeaWord.WAIT and d.confidence == 0.55 and d.confidence_source == "model"
    text = " ".join((*d.reasons, d.evidence_text))
    assert "swing_classifier" not in text and "5-day" not in text and "active model" not in text


def test_a_calibrated_opinion_beats_the_model_score_and_is_stored_as_combined():
    combined = c.Opinion(
        source="combined",
        symbol="ABC",
        stance=0.5,
        confidence=0.5,
        probability=0.4,
        threshold=0.3,
        calibrated=True,
        evidence="Tested on 900 unseen stock-days (v3).",
        reasons=("Calibrated chance of +8% before -4%: 40% (needs 30% to pay after costs).",),
    )
    from swing_trade_ml.brain.opinions import pick_opinion

    chosen = pick_opinion([_decision_with_model(5), combined])
    d = decide_idea(_idea(opinion=chosen), POLICY)
    assert d.confidence_source == "combined" and d.confidence == 0.4
    assert (
        "Tested on 900 unseen stock-days (v3)." in d.evidence_text
    )  # the combiner's version is in the text only


def test_m06_in_shadow_leaves_the_model_score_as_the_decision_source():
    from swing_trade_ml.brain.runner import execute

    def m06(view):
        return c.Contribution(
            opinions=(
                c.Opinion(
                    source="combined",
                    symbol="ABC",
                    stance=0.9,
                    confidence=0.9,
                    probability=0.9,
                    threshold=0.2,
                    calibrated=True,
                    reasons=("Calibrated chance 90%.",),
                ),
            )
        )

    mod = make_module("M06", Step.REASON, writes=("Opinion@1",), run=m06)
    shadow = execute(
        request(), FakeReader(probabilities={"ABC": 0.9}), _full_brain(mod), modes={"M06": Mode.SHADOW}
    )
    assert shadow.decisions["ABC"].confidence_source == "model"
    used = execute(
        request(), FakeReader(probabilities={"ABC": 0.9}), _full_brain(mod), modes={"M06": Mode.ON}
    )
    assert used.decisions["ABC"].confidence_source == "combined"  # control: switched on, it speaks


# ---------------------------------------------------------------- what the stored row has and has not got


def test_the_stored_decision_row_carries_prediction_id_model_identity_and_score_horizon():
    """Was a gap (#276 defect 1); built by #261 S2 (AC-21/AC-22). `horizon_days` stays the plan horizon (A6)."""
    cols = set(BrainDecision.__table__.columns.keys())
    assert {"confidence", "score_source", "horizon_days", "evidence_text", "reasons"} <= cols
    assert {
        "prediction_id",
        "model_id",
        "model_name",
        "model_version",
        "prediction_horizon_days",
        "checks",
        "input_cutoff",
    } <= cols


def test_no_pattern_tag_or_similar_case_count_is_stored_on_the_decision_row():
    cols = set(BrainDecision.__table__.columns.keys())
    assert not {"situations", "pattern_tags", "n_similar", "recall"} & cols


def test_the_row_writer_does_not_read_shadow_output():
    import inspect

    from swing_trade_ml.brain import service

    src = inspect.getsource(service)
    assert (
        "ctx.shadow" not in src and ".shadow" not in src
    )  # shadow M05/M06/M12 output is not stored anywhere
