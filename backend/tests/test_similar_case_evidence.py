# ruff: noqa: E501 (long lines in test code)
"""Feature 3: similar-case evidence on the 5-day idea cards.

Existing research evidence only (the Brain's case memory as recorded with each 5-day record, the stock's graded
past days, the stock's finished live 5-day records). Counts only: "Insufficient evidence" below the existing
threshold of 30, never a chance of success, never validation, 5-day only. Fictional data."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from swing_trade_ml.brain.modules.m08_decide.policy import DEFAULT_POLICY
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.brain import (
    BrainHorizonDecision,
    BrainHorizonExperience,
    BrainHorizonOutcome,
    BrainRun,
)
from swing_trade_ml.db.models.session import User
from swing_trade_ml.services import similar_case_evidence as sce

OWNER = {"X-API-Key": "test-api-key"}
RUN_AT = datetime(2031, 6, 2, 10, 20, tzinfo=UTC)  # 15:50 IST, Monday 2 June 2031
RUN_DAY = date(2031, 6, 2)


@pytest.fixture(autouse=True)
def _brain_on(monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)


def _run(db, run_id="sc-1"):
    db.add(
        BrainRun(
            id=run_id, kind="nightly", as_of=RUN_AT, book="paper", live=True, started_at=RUN_AT, status="done"
        )
    )
    db.flush()
    return run_id


def _decision(db, run_id, symbol, horizon=5, n_similar=None, memory=None, model=("swing_classifier", "v2")):
    mem = (
        memory
        if memory is not None
        else (
            None
            if n_similar is None
            else {"used": True, "n_similar": n_similar, "key": "market calm · stock up", "widened": ["vol"]}
        )
    )
    d = BrainHorizonDecision(
        run_id=run_id, symbol=symbol, horizon_days=horizon, prediction_id=f"{run_id}:idea:{symbol}:{horizon}d",
        state="decided", state_reason="x", word="WATCH", model_name=model[0], model_version=model[1], memory=mem,
    )  # fmt: skip
    db.add(d)
    db.flush()
    return d


def _experience(db, symbol, day, outcome_day, horizon=5):
    db.add(
        BrainHorizonExperience(
            symbol=symbol, day=day, horizon_days=horizon, target_pct=0.02, stop_pct=0.01, market="calm", stock="up",
            trend="up", vol="normal", outcome="target", exit_return=0.02, days=3, outcome_day=outcome_day,
            path_day=outcome_day, path=[],
        )
    )  # fmt: skip


def _finished(db, decision, reason, first, last):
    db.add(
        BrainHorizonOutcome(
            horizon_decision_id=decision.id, rule_version="r1", status="complete", input_session=first,
            entry_session=first, exit_reason=reason, exit_session=last, net_return=0.01, gross_return=0.01, cost_return=0.0,
        )
    )  # fmt: skip
    db.flush()


def test_the_threshold_is_the_existing_one():
    assert sce.MIN_CASES == DEFAULT_POLICY.min_similar_cases == 30


def test_below_the_threshold_it_says_insufficient_evidence_and_gives_no_probability(db_session):
    run = _run(db_session)
    _decision(db_session, run, "SCA", n_similar=12)
    out = sce.for_run(db_session, run)["items"]["SCA"]
    assert out["status"] == "insufficient" and out["headline"] == "Insufficient evidence"
    assert out["historical"]["similar_cases"] == 12 and out["min_cases"] == 30
    text = str(out).lower()
    for banned in ("hit_rate", "probab", "chance of success", "win rate", "valid"):
        assert banned not in text.replace("not proof that the model works", "").replace(
            "not a chance of success", ""
        )


def test_at_the_threshold_it_gives_the_count_and_never_calls_it_validation(db_session):
    run = _run(db_session)
    _decision(db_session, run, "SCB", n_similar=30)
    out = sce.for_run(db_session, run)["items"]["SCB"]
    assert out["status"] == "enough_cases" and out["historical"]["similar_cases"] == 30
    assert (
        "not proof that the model works" in out["headline"] and "not a chance of success" in out["headline"]
    )
    assert "validated" not in out["headline"].lower() and "proves" not in out["headline"].lower()


def test_it_shows_the_model_the_horizon_the_situation_and_the_evidence_range(db_session):
    run = _run(db_session)
    _decision(db_session, run, "SCC", n_similar=45)
    for d, od in (
        (date(2029, 3, 5), date(2029, 3, 9)),
        (date(2030, 1, 7), date(2030, 1, 10)),
        (date(2031, 5, 20), date(2031, 5, 23)),
    ):
        _experience(db_session, "SCC", d, od)
    _experience(
        db_session, "SCC", date(2031, 5, 30), date(2031, 6, 5)
    )  # its outcome is AFTER the run: not known yet, never counted
    db_session.flush()
    out = sce.for_run(db_session, run)["items"]["SCC"]
    assert (
        out["horizon_days"] == 5
        and out["model"]["name"] == "swing_classifier"
        and out["model"]["version"] == "v2"
    )
    h = out["historical"]
    assert h["situation"] == "market calm · stock up" and h["widened"] == ["vol"]
    assert h["stock_graded_days"] == 3
    assert h["stock_evidence_range"] == {"from": "2029-03-05", "to": "2031-05-23"}


def test_forward_evidence_is_kept_apart_from_historical(db_session):
    run = _run(db_session)
    d = _decision(db_session, run, "SCD", n_similar=40)
    old_run = _run(db_session, "sc-old")
    past = _decision(db_session, old_run, "SCD", n_similar=35)
    _finished(db_session, past, "target", date(2031, 5, 5), date(2031, 5, 9))
    _finished(db_session, d, "stop", date(2031, 5, 12), date(2031, 5, 15))
    out = sce.for_run(db_session, run)["items"]["SCD"]
    assert out["forward"]["finished_records"] == 2 and out["forward"]["ended"] == {"target": 1, "stop": 1}
    assert out["forward"]["range"] == {"from": "2031-05-05", "to": "2031-05-15"}
    assert out["historical"]["similar_cases"] == 40  # never added to the forward count
    assert "ended" not in out["historical"] and "similar_cases" not in out["forward"]


def test_a_run_without_a_5_day_record_says_not_recorded_and_other_horizons_never_appear(db_session):
    run = _run(db_session)
    _decision(db_session, run, "SCE", horizon=10, n_similar=99)
    _decision(db_session, run, "SCF", horizon=15, n_similar=99)
    out = sce.for_run(db_session, run)
    assert out["items"] == {} and out["horizon_days"] == 5
    _decision(db_session, run, "SCG", n_similar=None, memory={})  # a 5-day record with no memory evidence
    again = sce.for_run(db_session, run)["items"]
    assert set(again) == {"SCG"} and again["SCG"]["status"] == "not_recorded"
    assert again["SCG"]["headline"] == "Similar past cases were not recorded for this idea."


def test_an_unknown_run_is_none(db_session):
    assert sce.for_run(db_session, "no-such-run") is None


def _as(db, name, role):
    user = User(username=name, hashed_password="x", is_active=True, role=role, plan="pro")
    db.add(user)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id, 'tv': 0})}"}


def test_the_endpoint_serves_the_record_to_the_owner_a_member_and_a_tester_and_404s_an_unknown_run(
    client, db_session
):
    run = _run(db_session)
    _decision(db_session, run, "SCH", n_similar=31)
    for headers in (OWNER, _as(db_session, "sc-m", "member"), _as(db_session, "sc-t", "tester")):
        r = client.get(f"/api/v1/brain/runs/{run}/similar-cases", headers=headers)
        assert r.status_code == 200 and r.json()["items"]["SCH"]["historical"]["similar_cases"] == 31
    assert client.get("/api/v1/brain/runs/nope/similar-cases", headers=OWNER).status_code == 404
    assert client.get(f"/api/v1/brain/runs/{run}/similar-cases").status_code == 401
