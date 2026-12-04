"""Feature 4 X8: the evidence line must tell "check not switched on" apart from "too few cases found".

Wording only. The word, levels, rules and sizes of a decision do not change (second test).
"""

from __future__ import annotations

from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.modules.m08_decide.engine import decide_idea
from swing_trade_ml.brain.modules.m08_decide.policy import DecidePolicy
from test_brain_m08_engine import _idea

POLICY = DecidePolicy()
NOT_ON = "Similar-case check is not switched on yet."


def _few(n: int) -> c.Recall:
    return c.Recall(symbol="ABC", n_similar=n, hit_rate=0.6, p25=-0.02, p75=0.06)


def test_no_recall_says_the_similar_case_check_is_not_switched_on():
    text = decide_idea(_idea(recall=None), POLICY).evidence_text
    assert NOT_ON in text and "No similar-case record yet" not in text
    assert "70 out of 100" in text  # the score-is-not-a-probability explanation is kept


def test_too_few_cases_shows_the_count_and_the_minimum():
    text = decide_idea(_idea(recall=_few(12)), POLICY).evidence_text
    assert "12 similar past cases found; at least 30 are needed before the brain uses them." in text
    assert NOT_ON not in text and "No similar-case record yet" not in text
    assert "70 out of 100" in text


def test_one_case_reads_correctly_and_enough_cases_are_unchanged():
    assert (
        "1 similar past case found; at least 30" in decide_idea(_idea(recall=_few(1)), POLICY).evidence_text
    )
    enough = decide_idea(_idea(recall=_few(POLICY.min_similar_cases)), POLICY).evidence_text
    assert "Similar cases: 30" in enough and "needed before" not in enough


def test_the_wording_change_does_not_change_any_decision_field_but_the_evidence_text():
    from dataclasses import replace

    for recall in (None, _few(12), _few(0)):
        d = decide_idea(_idea(recall=recall), POLICY)
        base = decide_idea(_idea(recall=None), POLICY)
        assert replace(d, evidence_text="") == replace(base, evidence_text="")
