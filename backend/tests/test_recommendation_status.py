# ruff: noqa: E501
"""#697: read-time classification of a stored Brain idea (recommendation or research experiment)."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from swing_trade_ml.core import research_config
from swing_trade_ml.core.research_config import ValidatedModel
from swing_trade_ml.services import recommendation_status as rs

PLAN_POLICY = {
    "version": "abc",
    "values": {"target_pct": 0.08, "stop_pct": 0.04, "first_target_pct": 0.05, "horizon_days": 15},
}


def entry(**kw) -> ValidatedModel:
    base = {
        "model_name": "m15",
        "model_version": "v1",
        "model_id": 7,
        "horizon_days": 15,
        "label_kind": "barrier",
        "target_pct": 0.08,
        "stop_pct": 0.04,
        "policy_code": "h15-policy-v1",
        "evidence_path": "docs/evidence/m15.json",
        "evidence_sha256": "0" * 64,
        "approved_on": "2026-12-05",
    }
    base.update(kw)
    return ValidatedModel(**base)


def record(**kw) -> dict:
    base = {
        "model_id": 7,
        "name": "m15",
        "version": "v1",
        "label_kind": "barrier",
        "horizon_days": 15,
        "target_return": 0.08,
        "stop_return": 0.04,
    }
    base.update(kw)
    return base


def decision(**kw):
    base = {
        "kind": "idea",
        "word": "TRADE",
        "overruled_word": None,
        "horizon_days": 15,
        "prediction_horizon_days": 15,
        "model_id": 7,
        "model_name": "m15",
        "model_version": "v1",
        "score_source": "model",
    }
    base.update(kw)
    return SimpleNamespace(**base)


def run(d=None, rec=None, policy=PLAN_POLICY, validated=(None,)):
    ent = (entry(),) if validated == (None,) else validated
    return rs.classify(d or decision(), model_record=rec or record(), run_policy=policy, validated=ent)


def codes(s):
    return {r.code for r in s.reasons}


def test_real_list_is_empty_today():
    assert research_config.validated_models() == ()
    assert research_config.horizon_validation() == {"5": "not_validated", "10": "not_validated", "15": "not_validated"}


def test_todays_shape_5d_score_15d_plan_is_a_research_experiment():
    d = decision(prediction_horizon_days=5, model_name="m5", model_version="v2", model_id=3)
    s = rs.classify(d, model_record=record(name="m5", version="v2", model_id=3, horizon_days=5, target_return=0.02, stop_return=None), run_policy=PLAN_POLICY)
    assert s.status == rs.RESEARCH_EXPERIMENT and not s.actionable
    assert rs.HORIZON_MISMATCH in codes(s)
    assert s.experiment == "5D-score / 15D-plan research experiment"
    assert s.validated_model is None


@pytest.mark.parametrize(
    ("horizon", "target", "stop", "code"),
    [(5, 0.02, 0.04, "h5-policy-v1"), (10, 0.06, 0.035, "h10-policy-v1"), (15, 0.08, 0.04, "h15-policy-v1")],
)
def test_three_matching_configurations_are_recommendations(horizon, target, stop, code):
    half = 0.05 if horizon == 15 else None
    policy = {"values": {"target_pct": target, "stop_pct": stop, "first_target_pct": half, "horizon_days": horizon}}
    e = entry(horizon_days=horizon, target_pct=target, stop_pct=stop, policy_code=code)
    d = decision(horizon_days=horizon, prediction_horizon_days=horizon)
    rec = record(horizon_days=horizon, target_return=target, stop_return=stop)
    s = rs.classify(d, model_record=rec, run_policy=policy, validated=(e,))
    assert s.status == rs.RECOMMENDATION and s.actionable and s.reasons == ()
    assert s.validated_model == {"model_name": "m15", "model_version": "v1", "policy_code": code, "evidence_path": "docs/evidence/m15.json"}


def test_recommendation_with_a_watch_word_is_not_actionable_and_overrule_is_respected():
    assert not run(decision(word="WATCH")).actionable
    assert run(decision(word="WATCH")).status == rs.RECOMMENDATION
    assert not run(decision(word="TRADE", overruled_word="AVOID")).actionable


def test_holdings_are_not_applicable():
    s = run(decision(kind="holding", word="HOLD"))
    assert s.status == rs.NOT_APPLICABLE and not s.actionable


@pytest.mark.parametrize(
    "bad",
    [
        {"horizon_days": 10},
        {"label_kind": "endpoint"},
        {"target_pct": 0.09},
        {"stop_pct": 0.05},
        {"stop_pct": None},
        {"policy_code": "h10-policy-v1"},
        {"model_id": 8},
        {"model_version": "v2"},
        {"model_name": "other"},
    ],
)
def test_any_incompatible_entry_field_means_research(bad):
    s = run(validated=(entry(**bad),))
    assert s.status == rs.RESEARCH_EXPERIMENT and not s.actionable
    assert codes(s) & {rs.MODEL_NOT_VALIDATED, rs.POLICY_MISMATCH}


def test_plan_policy_that_is_not_an_approved_rule_is_a_policy_mismatch():
    odd = {"values": {"target_pct": 0.09, "stop_pct": 0.04, "first_target_pct": 0.05, "horizon_days": 15}}
    s = run(policy=odd)
    assert s.status == rs.RESEARCH_EXPERIMENT and rs.POLICY_MISMATCH in codes(s)


def test_model_trained_on_a_different_rule_is_a_policy_mismatch():
    s = run(rec=record(target_return=0.02))
    assert s.status == rs.RESEARCH_EXPERIMENT and rs.POLICY_MISMATCH in codes(s)


def test_unknown_model_and_unknown_horizon():
    s = rs.classify(decision(model_name=None, model_version=None, model_id=None), model_record=None, run_policy=PLAN_POLICY, validated=(entry(),))
    assert s.status == rs.RESEARCH_EXPERIMENT and rs.MODEL_UNKNOWN in codes(s)
    s = run(decision(prediction_horizon_days=None))
    assert s.status == rs.RESEARCH_EXPERIMENT and rs.HORIZON_UNKNOWN in codes(s)
    assert s.experiment == "unknown-horizon score / 15D-plan research experiment"


def test_row_and_run_record_that_disagree_never_count_as_validated():
    s = run(rec=record(version="v9"))
    assert s.status == rs.RESEARCH_EXPERIMENT and rs.MODEL_UNKNOWN in codes(s)


def test_missing_run_records_are_research():
    s = rs.classify(decision(), validated=(entry(),))
    assert s.status == rs.RESEARCH_EXPERIMENT


def test_entry_without_id_matches_any_id_but_row_without_id_cannot_match_an_id_entry():
    assert run(decision(model_id=99), rec=record(model_id=99), validated=(entry(model_id=None),)).status == rs.RECOMMENDATION
    d = decision(model_id=None)
    s = rs.classify(d, model_record=record(model_id=None), run_policy=PLAN_POLICY, validated=(entry(),))
    assert s.status == rs.RESEARCH_EXPERIMENT


def test_registry_entry_is_frozen_and_fingerprint_changes_with_content():
    e = entry()
    with pytest.raises(AttributeError):
        e.model_name = "x"  # type: ignore[misc]
    assert research_config.validated_models_sha256(()) != research_config.validated_models_sha256((e,))
    assert research_config.validated_models_sha256((e,)) == research_config.validated_models_sha256((replace(e),))
    assert research_config.horizon_validation((e,))["15"] == "validated"


@pytest.mark.parametrize("source", ["combined", None])
def test_a_score_that_is_not_the_models_own_is_never_a_recommendation(source):
    out = run(decision(score_source=source))
    assert out.status == rs.RESEARCH_EXPERIMENT and out.actionable is False
    assert [r.code for r in out.reasons] == [rs.SCORE_NOT_FROM_MODEL]
