# ruff: noqa: E501 (plain-English test text)
"""V3-E-05, pull request 1, part A: one proof rule and seven facts on every score of the stock profile.

Only the owner-approved validated-model list can make a score "validated". Past-test results on file stay visible as
information and decide nothing. Fictional stocks and models only."""

from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace

import pytest
from sqlalchemy import update

from swing_trade_ml.brain import score_evidence
from swing_trade_ml.brain.horizons.policy import DEFAULT_POLICIES
from swing_trade_ml.core import research_config
from swing_trade_ml.core.research_config import ValidatedModel
from swing_trade_ml.db.models.brain import BrainHorizonDecision
from swing_trade_ml.db.models.horizon import HorizonRecordRow
from swing_trade_ml.db.models.identity import ScoreLedger
from swing_trade_ml.services import score_contract as sc
from swing_trade_ml.services import stock_intelligence as si
from test_s4_stock_intelligence import D1, D2, D3, NOW, _brain, _ficto, _models

FIVE = DEFAULT_POLICIES[5]
SEVEN = {
    "contract_version",
    "model_id",
    "horizon_days",
    "score_date",
    "source",
    "freshness",
    "validation_status",
}
MODEL = {
    "id": 7,
    "name": "demo",
    "version": "v1",
    "label_kind": "barrier",
    "prediction_horizon_days": 5,
    "target_return_pct": FIVE.target_pct,
    "stop_return_pct": FIVE.stop_pct,
}


def _entry(**kw):
    values = {
        "model_name": "demo",
        "model_version": "v1",
        "model_id": None,
        "horizon_days": 5,
        "label_kind": "barrier",
        "target_pct": FIVE.target_pct,
        "stop_pct": FIVE.stop_pct,
        "policy_code": FIVE.code,
        "evidence_path": "made-up.json",
        "evidence_sha256": "0" * 64,
        "approved_on": "2026-12-30",
    }
    return ValidatedModel(**{**values, **kw})


def _validate(*, model=None, entries=None, **kw):
    values = {
        "model_name": "demo",
        "model_version": "v1",
        "horizon_days": 5,
        "score_source": "model",
        "policy_code": FIVE.code,
        "target_pct": FIVE.target_pct,
        "stop_pct": FIVE.stop_pct,
        "half_out_pct": FIVE.half_out_pct,
    }
    registered = SimpleNamespace(**{**MODEL, **(model or {})})
    return sc.validate(registered, validated=(_entry(),) if entries is None else entries, **{**values, **kw})


# --- the one proof rule ---------------------------------------------------------------------------------------------
def test_the_exact_listed_model_and_rule_is_validated():
    assert _validate().status == "validated"


def test_the_real_list_is_empty_so_nothing_is_validated():
    got = _validate(entries=research_config.validated_models())
    assert (got.status, got.reason_code) == ("not_validated", "MODEL_NOT_VALIDATED")


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"model_version": "v2"}, "MODEL_UNKNOWN"),  # the record and the registry name different versions
        ({"model_name": None}, "MODEL_UNKNOWN"),
        ({"model": {"version": "v2"}, "model_version": "v2"}, "MODEL_NOT_VALIDATED"),
        ({"horizon_days": None}, "HORIZON_UNKNOWN"),
        ({"horizon_days": 10}, "HORIZON_MISMATCH"),
        ({"score_source": "combined"}, "SCORE_NOT_FROM_MODEL"),
        ({"score_source": None}, "SCORE_NOT_FROM_MODEL"),
        ({"target_pct": 0.08}, "POLICY_MISMATCH"),
        ({"stop_pct": 0.03}, "POLICY_MISMATCH"),
        ({"half_out_pct": 0.01}, "POLICY_MISMATCH"),
        ({"policy_code": "another"}, "POLICY_MISMATCH"),
        ({"policy_code": None}, "POLICY_MISMATCH"),
        ({"model": {"label_kind": "endpoint"}}, "POLICY_MISMATCH"),
        ({"entries": (_entry(model_id=8),)}, "MODEL_NOT_VALIDATED"),
    ],
)
def test_anything_else_is_not_validated(change, code):
    got = _validate(**change)
    assert (got.status, got.reason_code) == ("not_validated", code) and got.reason


def test_a_model_that_is_not_registered_is_not_validated():
    got = sc.validate(
        None,
        model_name="demo",
        model_version="v1",
        horizon_days=5,
        score_source="model",
        policy_code=FIVE.code,
        target_pct=FIVE.target_pct,
        stop_pct=FIVE.stop_pct,
        half_out_pct=FIVE.half_out_pct,
        validated=(_entry(),),
    )
    assert (got.status, got.reason_code) == ("not_validated", "MODEL_UNKNOWN")


@pytest.mark.parametrize(
    ("half_out", "status"), [(0.05, "validated"), (None, "not_validated"), (0.03, "not_validated")]
)
def test_a_rule_that_sells_half_early_needs_that_half_out_on_the_record(half_out, status):
    """The 15-day rule sells half at +5%: a record without it, or with another one, is another exit plan."""
    rule = DEFAULT_POLICIES[15]
    numbers = {"target_pct": rule.target_pct, "stop_pct": rule.stop_pct, "policy_code": rule.code}
    got = _validate(
        model={
            "prediction_horizon_days": 15,
            "target_return_pct": rule.target_pct,
            "stop_return_pct": rule.stop_pct,
        },
        entries=(_entry(horizon_days=15, **numbers),),
        horizon_days=15,
        half_out_pct=half_out,
        **numbers,
    )
    assert got.status == status


# --- the seven facts ------------------------------------------------------------------------------------------------
def _facts(**kw):
    values = {
        "model_id": 7,
        "horizon_days": 5,
        "score_date": D1,
        "source": "horizon_record",
        "as_of": D1,
        "validation": _validate(),
    }
    return sc.score_facts(**{**values, **kw})


def test_every_fact_is_there_and_nothing_is_unknown():
    got = _facts()
    assert set(got) >= SEVEN and got["contract_version"] == 1 and got["unknown"] == []
    assert got["freshness"] == {"state": "current", "age_sessions": 0}
    assert got["validation_status"] == "validated"


@pytest.mark.parametrize("name", ["model_id", "horizon_days", "score_date", "source"])
def test_an_unknown_fact_is_sent_as_unknown_and_never_as_validated(name):
    got = _facts(**{name: None})
    assert name in got and got[name] is None and name in got["unknown"]
    assert got["validation_status"] == "not_validated"


@pytest.mark.parametrize(
    ("scored", "horizon", "state", "age"),
    [
        (D3, 5, "current", 0),
        (D1, 5, "older", 2),
        (date(2026, 11, 2), 5, "expired", None),
        (D1, None, "unknown", 2),
        (None, 5, "unknown", None),
    ],
)
def test_freshness_counts_market_days_against_the_scores_own_horizon(scored, horizon, state, age):
    got = _facts(score_date=scored, horizon_days=horizon, as_of=D3)["freshness"]
    assert got["state"] == state
    if state != "expired":
        assert got["age_sessions"] == age


# --- on the profile -------------------------------------------------------------------------------------------------
def _scores(horizons):
    """Every served score of a profile answer, whatever list it sits in."""
    for block in horizons.values():
        for key in ("latest", "brain_latest"):
            if block.get(key):
                yield block[key]
        for key in ("record_history", "score_history", "scores", "brain_history"):
            yield from block.get(key) or []
        for items in (block.get("outcomes") or {}).values():
            yield from items


@pytest.fixture()
def models(db_session):
    return _models(db_session)


def _seed(db, models):
    inst, sid = _ficto(db, models)
    _brain(db, inst, 5)
    return sid


@pytest.mark.parametrize("owner", [True, False])
def test_every_score_of_both_shapes_carries_the_seven_facts(db_session, models, owner):
    sid = _seed(db_session, models)
    one = si.detail(db_session, sid, now=NOW, include_research=owner)["horizons"]
    many = si.collection(db_session, now=NOW, include_research=owner, security_ids=[sid])["stocks"][0][
        "horizons"
    ]
    for horizons in (one, many):
        items = list(_scores(horizons))
        assert {i["source"] for i in items} == {"horizon_record", "score_ledger"} | (
            {"brain_horizon_decision"} if owner else set()
        )
        for item in items:
            facts = item["score_facts"]
            assert set(facts) >= SEVEN
            assert (
                facts["horizon_days"] == item["horizon_days"] and facts["score_date"] == item["session_date"]
            )
            assert facts["model_id"] == item["model"]["id"]
            assert (facts["model_id"] is None) == ("model_id" in facts["unknown"])
            assert facts["validation_status"] == "not_validated" and item["actionable"] is False


def test_a_ledger_score_names_the_ledger_source_that_wrote_it(db_session, models):
    sid = _seed(db_session, models)
    got = si.detail(db_session, sid, now=NOW)["horizons"]["5"]["score_history"][0]
    assert got["score_facts"]["source"] == "score_ledger:v1_scan"


def _perfect_past_tests(monkeypatch, tmp_path, model):
    """A past-test file that names this model exactly, with plenty of history."""
    model.target_return_pct, model.stop_return_pct = FIVE.target_pct, FIVE.stop_pct
    model.metrics = {"artifact_sha256": "a" * 64}
    path = tmp_path / "evidence.json"
    path.write_text(
        json.dumps(
            {
                "applies_to": score_evidence.applies_to(5, FIVE.target_pct, FIVE.stop_pct),
                "measured_on": {
                    "model_id": model.id,
                    "name": model.name,
                    "version": model.version,
                    "artifact_sha256": "a" * 64,
                    "protocol": "made-up",
                },
                "stock_days": 5000,
                "windows": 9,
            }
        )
    )
    monkeypatch.setitem(score_evidence.EVIDENCE_FILES, 5, path)


def _on_the_rule(db, sid):
    db.execute(
        update(HorizonRecordRow)
        .where(HorizonRecordRow.security_id == sid, HorizonRecordRow.horizon_days == 5)
        .values(policy_code=FIVE.code, target_pct=FIVE.target_pct, stop_pct=FIVE.stop_pct)
    )
    db.expire_all()


def test_past_test_results_never_make_a_recommendation_or_show_a_member_the_word(
    db_session, models, monkeypatch, tmp_path
):
    sid = _seed(db_session, models)
    _perfect_past_tests(monkeypatch, tmp_path, models[5])
    _on_the_rule(db_session, sid)
    for owner in (True, False):
        latest = si.detail(db_session, sid, now=NOW, include_research=owner)["horizons"]["5"]["latest"]
        assert latest["evidence_status"] == "available"  # still shown, as information
        assert latest["score_facts"]["validation_status"] == "not_validated"
        assert latest["actionable"] is False and latest["label"] == "Not validated: not advice."
        if not owner:
            assert latest["decision"] is None and latest["reason"] is None and latest["plan"] is None
            assert latest["decision_hidden"] is True


def _listed(monkeypatch, model):
    entry = _entry(model_name=model.name, model_version=model.version, model_id=model.id)
    monkeypatch.setattr(research_config, "validated_models", lambda: (entry,))


def _validated_stock(db, models, monkeypatch):
    sid = _seed(db, models)
    models[5].target_return_pct, models[5].stop_return_pct = FIVE.target_pct, FIVE.stop_pct
    _on_the_rule(db, sid)
    _listed(monkeypatch, models[5])
    return sid


def test_only_the_listed_models_fresh_trade_is_a_recommendation(db_session, models, monkeypatch):
    sid = _validated_stock(db_session, models, monkeypatch)
    out = si.detail(db_session, sid, now=NOW, include_research=True)["horizons"]
    five = out["5"]["latest"]
    assert five["score_facts"]["validation_status"] == "validated" and five["actionable"] is True
    assert out["15"]["latest"]["actionable"] is False
    db_session.execute(
        update(HorizonRecordRow).where(HorizonRecordRow.security_id == sid).values(decision="WATCH")
    )
    db_session.expire_all()
    five = si.detail(db_session, sid, now=NOW, include_research=True)["horizons"]["5"]["latest"]
    assert five["score_facts"]["validation_status"] == "validated" and five["actionable"] is False


@pytest.mark.parametrize("owner", [True, False])
def test_a_record_with_another_half_out_rule_is_not_validated(db_session, models, monkeypatch, owner):
    """Code, target and stop are the approved ones, but the stored plan also sells half early: another exit plan."""
    sid = _validated_stock(db_session, models, monkeypatch)
    db_session.execute(
        update(HorizonRecordRow)
        .where(HorizonRecordRow.security_id == sid, HorizonRecordRow.horizon_days == 5)
        .values(half_out_pct=0.01)
    )
    db_session.expire_all()
    latest = si.detail(db_session, sid, now=NOW, include_research=owner)["horizons"]["5"]["latest"]
    assert latest["score_facts"]["validation_reason_code"] == "POLICY_MISMATCH"
    assert latest["actionable"] is False
    if not owner:
        assert latest["decision"] is None and latest["reason"] is None and latest["plan"] is None


@pytest.mark.parametrize(("half_out", "status"), [(None, "validated"), (0.01, "not_validated")])
def test_a_brain_assessment_is_judged_on_its_stored_half_out_rule_too(
    db_session, models, monkeypatch, half_out, status
):
    sid = _validated_stock(db_session, models, monkeypatch)
    model = models[5]
    db_session.execute(
        update(BrainHorizonDecision).values(
            score_source="model",
            model_id=model.id,
            model_name=model.name,
            model_version=model.version,
            policy_code=FIVE.code,
            target_pct=FIVE.target_pct,
            stop_pct=FIVE.stop_pct,
            half_out_pct=half_out,
        )
    )
    db_session.expire_all()
    five = si.detail(db_session, sid, now=NOW, include_research=True)["horizons"]["5"]
    assert five["brain_latest"]["score_facts"]["validation_status"] == status


def test_an_expired_record_is_never_a_recommendation(db_session, models, monkeypatch):
    sid = _validated_stock(db_session, models, monkeypatch)
    later = NOW.replace(month=12, day=9)
    five = si.detail(db_session, sid, now=later, include_research=True)["horizons"]["5"]["latest"]
    assert five["score_facts"]["freshness"]["state"] == "expired" and five["actionable"] is False


def test_a_ledger_score_of_a_listed_model_is_validated_but_a_brain_copy_is_not(
    db_session, models, monkeypatch
):
    sid = _validated_stock(db_session, models, monkeypatch)
    db_session.execute(
        update(ScoreLedger)
        .where(ScoreLedger.security_id == sid, ScoreLedger.horizon_days == 5)
        .values(model_id=models[5].id)
    )
    db_session.execute(
        update(ScoreLedger)
        .where(ScoreLedger.security_id == sid, ScoreLedger.session_date == D2)
        .values(source="brain")
    )
    db_session.expire_all()
    rows = si.detail(db_session, sid, now=NOW, include_research=True)["horizons"]["5"]["score_history"]
    by_day = {i["session_date"]: i["score_facts"] for i in rows}
    assert by_day[D3]["validation_status"] == "validated"
    assert by_day[D2]["validation_status"] == "not_validated"
    assert all(i["actionable"] is False for i in rows)  # a score alone is never advice


def test_a_past_view_never_uses_todays_list(db_session, models, monkeypatch):
    sid = _validated_stock(db_session, models, monkeypatch)
    db_session.execute(
        update(HorizonRecordRow).where(HorizonRecordRow.security_id == sid).values(scored_at=NOW)
    )
    db_session.expire_all()
    out = si.detail(db_session, sid, now=NOW, known_by=NOW, book="paper", include_research=True)
    latest = out["horizons"]["5"]["latest"]
    assert latest["score_facts"]["validation_status"] == "not_validated"
    assert latest["score_facts"]["validation_reason_code"] == "NOT_AS_OF" and latest["actionable"] is False
    assert "score_facts.validation_status" in out["as_known_at"]["not_as_of"]


@pytest.mark.parametrize("source", ["brain", "a_new_source"])
def test_only_known_model_score_sources_count_as_the_models_own(db_session, models, monkeypatch, source):
    sid = _validated_stock(db_session, models, monkeypatch)
    db_session.execute(
        update(ScoreLedger)
        .where(ScoreLedger.security_id == sid, ScoreLedger.horizon_days == 5)
        .values(model_id=models[5].id, source=source)
    )
    db_session.expire_all()
    rows = si.detail(db_session, sid, now=NOW, include_research=True)["horizons"]["5"]["score_history"]
    assert rows and {i["score_facts"]["validation_reason_code"] for i in rows} == {"SCORE_NOT_FROM_MODEL"}


def test_a_missing_score_is_never_validated(db_session, models, monkeypatch):
    sid = _validated_stock(db_session, models, monkeypatch)
    db_session.execute(update(HorizonRecordRow).where(HorizonRecordRow.security_id == sid).values(score=None))
    db_session.expire_all()
    latest = si.detail(db_session, sid, now=NOW, include_research=True)["horizons"]["5"]["latest"]
    assert latest["score"] is None and latest["actionable"] is False
    assert latest["score_facts"]["validation_reason_code"] == "NO_SCORE"
