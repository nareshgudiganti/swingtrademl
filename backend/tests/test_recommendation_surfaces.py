# ruff: noqa: E501
"""#697: every backend surface obeys the read-time classification (recommendation or research experiment).

Today's real data shape is a 5-session score with a 15-session plan, and no model is validated, so every stored
Brain idea is a research experiment. Synthetic validated entries are injected here only, never into the real list.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from itertools import count

import pytest
from sqlalchemy import select

from brain_m18_fixtures import DAY, at, brain_strategy, instrument, signal
from swing_trade_ml.brain.alerts import service as alert_service
from swing_trade_ml.brain.alerts.compose import compose
from swing_trade_ml.brain.alerts.detectors import detect
from swing_trade_ml.brain.modules.m08_decide.policy import DEFAULT_POLICY
from swing_trade_ml.core import research_config
from swing_trade_ml.core.research_config import ValidatedModel
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.brain_golive import BrainApproval
from swing_trade_ml.db.models.session import User
from swing_trade_ml.services import recommendation_status as rs
from swing_trade_ml.services.brain_golive import approvals, compare
from swing_trade_ml.services.plans import set_plans_enabled

HEADERS = {"X-API-Key": "test-api-key"}
_n = count()

POLICY_RECORD = {"version": "x", "values": asdict(DEFAULT_POLICY) | {"disabled": []}}


def model_5d(**kw):
    base = {
        "model_id": 3,
        "name": "m5",
        "version": "v5",
        "label_kind": "endpoint",
        "horizon_days": 5,
        "target_return": 0.02,
        "stop_return": None,
    }
    return base | kw


def model_15d(**kw):
    return model_5d(model_id=7, name="m15", version="v15", label_kind="barrier", horizon_days=15, target_return=0.08, stop_return=0.04) | kw


VALIDATED_15D = ValidatedModel(
    model_name="m15",
    model_version="v15",
    model_id=7,
    horizon_days=15,
    label_kind="barrier",
    target_pct=0.08,
    stop_pct=0.04,
    policy_code="h15-policy-v1",
    evidence_path="docs/evidence/m15.json",
    evidence_sha256="0" * 64,
    approved_on="2026-12-05",
)


def make_run(db, day=DAY, *, record=None, hh=15, mm=50):
    run_id = f"nightly-{next(_n):08d}T{hh}{mm}00-abcdef"
    r = BrainRun(
        id=run_id,
        kind="nightly",
        as_of=at(day, hh, mm),
        book="paper",
        live=True,
        started_at=at(day, hh, mm),
        status="done",
        banner_mode="NORMAL",
        context={"data_manifest": {"score_model": record or model_5d(), "policy": POLICY_RECORD}},
    )
    db.add(r)
    db.flush()
    return r


def make_decision(db, run, symbol="RECSYM", *, word="TRADE", kind="idea", record=None, pred=5, **kw):
    rec = record or model_5d()
    d = BrainDecision(
        run_id=run.id,
        symbol=symbol,
        kind=kind,
        word=word,
        entry_low=99.0,
        entry_high=101.0,
        target=108.0,
        stop=96.0,
        qty=kw.pop("qty", 7),
        horizon_days=15,
        confidence=0.9,
        score_source="model",
        reasons=["Plan."],
        model_id=rec["model_id"],
        model_name=rec["name"],
        model_version=rec["version"],
        prediction_horizon_days=pred,
        **kw,
    )
    db.add(d)
    db.flush()
    return d


@pytest.fixture(autouse=True)
def _brain_on(monkeypatch):
    from swing_trade_ml.core.config import settings

    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)


@pytest.fixture()
def validated(monkeypatch):
    monkeypatch.setattr(research_config, "VALIDATED_MODELS_V1", (VALIDATED_15D,))


def member(db):
    set_plans_enabled(db, True)
    u = User(username=f"rs-{next(_n)}", hashed_password="x", is_active=True, is_superuser=False, plan="pro")
    db.add(u)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(u.username, {'uid': u.id})}"}


def by_symbol(body):
    return {d["symbol"]: d for d in body["decisions"]}


def stored(db, run_id):
    db.expire_all()
    rows = db.execute(select(BrainDecision).where(BrainDecision.run_id == run_id).order_by(BrainDecision.id)).scalars()
    return [{c.name: getattr(r, c.name) for c in BrainDecision.__table__.columns} for r in rows]


# ---------------------------------------------------------------- the brain endpoints


def test_todays_shape_owner_sees_a_research_experiment_and_stored_rows_do_not_change(client, db_session):
    run = make_run(db_session)
    make_decision(db_session, run)
    make_decision(db_session, run, "HELDSYM", word="HOLD", kind="holding", pred=None)
    before = stored(db_session, run.id)
    body = client.get(f"/api/v1/brain/runs/{run.id}", headers=HEADERS).json()
    ideas = by_symbol(body)
    idea = ideas["RECSYM"]
    assert idea["prediction_horizon_days"] == 5 and idea["plan_horizon_days"] == 15 and idea["horizon_days"] == 15
    rec = idea["recommendation"]
    assert rec["status"] == "research_experiment" and rec["actionable"] is False
    assert "HORIZON_MISMATCH" in {r["code"] for r in rec["reasons"]}
    assert all(r["text"] for r in rec["reasons"])
    assert rec["experiment"] == "5D-score / 15D-plan research experiment" and rec["validated_model"] is None
    assert idea["word"] == "TRADE"  # kept for compatibility; the screen decides on recommendation.actionable
    assert ideas["HELDSYM"]["recommendation"]["status"] == "not_applicable"
    assert stored(db_session, run.id) == before  # nothing stored was rewritten


def test_non_owner_has_no_qty_and_nothing_actionable(client, db_session):
    run = make_run(db_session)
    make_decision(db_session, run)
    body = client.get(f"/api/v1/brain/runs/{run.id}", headers=member(db_session)).json()
    idea = by_symbol(body)["RECSYM"]
    assert idea["qty"] is None
    assert idea["recommendation"]["actionable"] is False
    assert idea["target"] == 108.0 and idea["stop"] == 96.0 and idea["levels_label"] == "plan"
    assert not any(d["recommendation"]["actionable"] for d in body["decisions"])


def test_the_owner_gets_no_quantity_on_a_research_idea_either(client, db_session):
    run = make_run(db_session)
    make_decision(db_session, run)
    make_decision(db_session, run, "HELDSYM", word="HOLD", kind="holding", pred=None)
    before = stored(db_session, run.id)
    ideas = by_symbol(client.get(f"/api/v1/brain/runs/{run.id}", headers=HEADERS).json())
    assert ideas["RECSYM"]["qty"] is None and ideas["RECSYM"]["levels_label"] == "plan"
    assert ideas["HELDSYM"]["qty"] == 7  # a holding's size is portfolio fact
    assert stored(db_session, run.id) == before


def test_a_validated_recommendation_is_actionable_and_keeps_its_levels(client, db_session, validated):
    rec = model_15d()
    run = make_run(db_session, record=rec)
    make_decision(db_session, run, "OKSYM", record=rec, pred=15)
    body = client.get(f"/api/v1/brain/runs/{run.id}", headers=HEADERS).json()
    out = by_symbol(body)["OKSYM"]["recommendation"]
    assert out["status"] == "recommendation" and out["actionable"] is True
    assert out["validated_model"]["policy_code"] == "h15-policy-v1"
    non_owner = by_symbol(client.get(f"/api/v1/brain/runs/{run.id}", headers=member(db_session)).json())["OKSYM"]
    assert non_owner["recommendation"]["actionable"] is True and non_owner["qty"] == 0  # unchanged for a real recommendation


def test_why_and_overrule_responses_carry_the_fields(client, db_session):
    run = make_run(db_session)
    d = make_decision(db_session, run)
    out = client.post(f"/api/v1/brain/decisions/{d.id}/overrule", json={"word": "AVOID", "reason": "test"}, headers=HEADERS).json()
    assert out["recommendation"]["status"] == "research_experiment"
    assert out["plan_horizon_days"] == 15 and out["prediction_horizon_days"] == 5
    assert out["qty"] is None


def test_the_overrule_response_classifies_with_the_runs_record(client, db_session, validated):
    rec = model_15d()
    run = make_run(db_session, record=rec)
    d = make_decision(db_session, run, "OVRSYM", record=rec, pred=15)
    out = client.post(f"/api/v1/brain/decisions/{d.id}/overrule", json={"word": "AVOID", "reason": "test"}, headers=HEADERS).json()
    assert out["recommendation"]["status"] == "recommendation" and out["recommendation"]["actionable"] is False


# ---------------------------------------------------------------- alerts


def _alert_view(db, run):
    return alert_service._view(db, run)


def test_alert_text_never_calls_a_research_experiment_a_buy_idea(db_session):
    run = make_run(db_session)
    make_decision(db_session, run)
    view = _alert_view(db_session, run)
    items = detect(view, None)
    trade_like = [i for i in items if i.kind == "trade"]
    assert trade_like == []
    research = [i for i in items if i.kind == "research"]
    assert len(research) == 1
    assert "TRADE" not in research[0].text and "shares" not in research[0].text
    assert "not a recommendation" in research[0].text and "5D-score / 15D-plan" in research[0].text
    text = compose(items, view)
    assert "New ideas" not in text and "Research experiments (not recommendations)" in text
    only_ideas = [i for i in items if i.kind == "research"]
    assert alert_service.alert_kind(only_ideas) is not None  # still switchable with the idea alerts


def test_alert_for_a_validated_recommendation_is_unchanged(db_session, validated):
    rec = model_15d()
    run = make_run(db_session, record=rec)
    make_decision(db_session, run, "OKSYM", record=rec, pred=15)
    items = detect(_alert_view(db_session, run), None)
    mine = [i for i in items if i.symbol == "OKSYM"]
    assert [i.kind for i in mine] == ["trade"] and "OKSYM: TRADE" in mine[0].text


# ---------------------------------------------------------------- approvals and M18 eligibility


def _signal_for(db, strategy, inst, decision, day=DAY):
    s = signal(db, strategy, inst, day)
    s.features = {"brain_decision_id": decision.id, "brain_run_id": decision.run_id}
    db.flush()
    return s


@pytest.fixture()
def practice_to_approval(db_session):
    from swing_trade_ml.db.models.brain_golive import BrainStageChange

    db_session.add(BrainStageChange(stage="approval", previous_stage="shadow", changed_by="t", reason="t"))
    db_session.flush()


def test_no_approval_is_created_from_a_non_actionable_idea(db_session, practice_to_approval):
    strategy = brain_strategy(db_session)
    run = make_run(db_session)
    d = make_decision(db_session, run, "M18APR")
    _signal_for(db_session, strategy, instrument(db_session, "M18APR", 918401), d)
    assert approvals.create_pending(db_session, DAY) == []
    assert db_session.scalar(select(BrainApproval.id)) is None


def test_an_approval_is_created_for_a_validated_recommendation(db_session, practice_to_approval, validated):
    rec = model_15d()
    strategy = brain_strategy(db_session)
    run = make_run(db_session, record=rec)
    d = make_decision(db_session, run, "M18APS", record=rec, pred=15)
    _signal_for(db_session, strategy, instrument(db_session, "M18APS", 918402), d)
    assert [a.symbol for a in approvals.create_pending(db_session, DAY)] == ["M18APS"]


def test_a_signal_without_a_decision_never_becomes_an_approval(db_session, practice_to_approval):
    strategy = brain_strategy(db_session)
    signal(db_session, strategy, instrument(db_session, "M18APT", 918403), DAY)
    assert approvals.create_pending(db_session, DAY) == []


def test_the_order_boundary_refuses_a_research_experiment(db_session):
    run = make_run(db_session)
    d = make_decision(db_session, run)
    status = rs.classify_with_db(db_session, d)
    assert not status.actionable
    assert "research experiment" in rs.refusal_text("RECSYM", status) and "nothing was bought" in rs.refusal_text("RECSYM", status)


def _finished_signal(db, strategy, inst, decision, pct=0.05):
    s = _signal_for(db, strategy, inst, decision)
    s.outcome = "TARGET_HIT"
    s.outcome_pct = pct
    db.flush()
    return s


def test_m18_counts_only_recommendations_and_says_why_it_is_zero(db_session):
    strategy = brain_strategy(db_session)
    run = make_run(db_session)
    for i in range(3):
        sym = f"M18C{i}"
        d = make_decision(db_session, run, sym)
        _finished_signal(db_session, strategy, instrument(db_session, sym, 918500 + i), d)
    rows, _ = compare.load(db_session)
    assert [r.eligible for r in rows if r.is_brain] == [False, False, False]
    assert compare.finished_brain_ideas(db_session) == 0
    assert compare.finished_placeable_brain_ideas(db_session) == 0
    assert compare.finished_research_brain_ideas(db_session) == 3
    report = compare.report(db_session)
    assert report["brain_finished"] == 0 and report["brain_finished_research_only"] == 3
    assert report["eligibility_note"] == "0 eligible: no validated model for this plan"
    from swing_trade_ml.services.brain_golive import stage

    overview = stage.stage_overview(db_session)
    assert overview["finished"] == 0 and overview["eligibility_note"] == rs.ELIGIBILITY_NOTE
    assert overview["finished_research_only"] == 3


def test_m18_counts_a_validated_recommendation(db_session, validated):
    rec = model_15d()
    strategy = brain_strategy(db_session)
    run = make_run(db_session, record=rec)
    d = make_decision(db_session, run, "M18OK", record=rec, pred=15)
    _finished_signal(db_session, strategy, instrument(db_session, "M18OK", 918600), d)
    assert compare.finished_brain_ideas(db_session) == 1
    assert compare.report(db_session)["eligibility_note"] is None


def test_the_trial_journal_gate_counts_only_recommendations():
    from swing_trade_ml.brain import trial_journal as tj

    ideas = (
        tj.Idea("AAA", "TRADE", 0.9, eligible=False),
        tj.Idea("BBB", "TRADE", 0.9, eligible=True),
    )
    session = tj.Session(DAY, "NORMAL", ideas)
    assert tj.picks_for(session)["brain_trade"] == ["BBB"]


def test_the_trial_journal_reports_research_trade_ideas_apart():
    import pandas as pd

    from swing_trade_ml.brain import trial_journal as tj

    session = tj.Session(DAY, "NORMAL", (tj.Idea("AAA", "TRADE", 0.9, eligible=False),))
    journal = tj.build_journal([session], {"AAA": pd.DataFrame(columns=["day", "open", "high", "low", "close"])})
    assert journal["research_trade_ideas"] == 1
    assert tj.gate(journal)["note"] == rs.ELIGIBILITY_NOTE


def test_load_sessions_marks_research_ideas_not_eligible(db_session):
    from swing_trade_ml.brain import trial_journal as tj
    from swing_trade_ml.core.config import settings

    run = make_run(db_session)
    make_decision(db_session, run, "JRN1")
    run.book = settings.TRADING_MODE
    db_session.flush()
    sessions = tj.load_sessions(db_session, DAY, DAY, trading_days_only=False)
    assert [i.eligible for s in sessions for i in s.ideas] == [False]


# ---------------------------------------------------------------- signals (buy source lists)


def test_a_research_brain_signal_is_not_in_the_buy_list(client, db_session):
    from datetime import timedelta

    strategy = brain_strategy(db_session)
    run = make_run(db_session)
    d = make_decision(db_session, run, "BUYLIST1")
    inst = instrument(db_session, "BUYLIST1", 918700)
    s = _signal_for(db_session, strategy, inst, d)
    s.generated_at = datetime.now(UTC) - timedelta(hours=1)
    db_session.flush()
    rows = client.get("/api/v1/signals/buy-list", headers=HEADERS).json()
    assert "BUYLIST1" not in {r["symbol"] for r in rows}
    latest = client.get("/api/v1/signals/latest", headers=HEADERS).json()
    assert "BUYLIST1" not in {r["symbol"] for r in latest}
    one = client.get("/api/v1/signals/latest?symbol=BUYLIST1", headers=HEADERS).json()
    assert one and one[0]["recommendation"]["status"] == "research_experiment"


def test_a_research_brain_signal_never_hides_a_v1_buy_for_the_same_stock(client, db_session):
    """The buy list keeps one row per stock: a hidden research idea must be dropped before that, not after."""
    from datetime import timedelta

    from brain_m18_fixtures import v1_strategy

    brain, v1 = brain_strategy(db_session), v1_strategy(db_session)
    run = make_run(db_session)
    d = make_decision(db_session, run, "BUYBOTH1")
    inst = instrument(db_session, "BUYBOTH1", 918701)
    research = _signal_for(db_session, brain, inst, d)
    research.confidence = 0.9
    plain = signal(db_session, v1, inst, DAY)
    plain.confidence = 0.6
    research.generated_at = plain.generated_at = datetime.now(UTC) - timedelta(hours=1)
    db_session.flush()
    rows = client.get("/api/v1/signals/buy-list", headers=HEADERS).json()
    assert [r["strategy_name"] for r in rows if r["symbol"] == "BUYBOTH1"] == [v1.name]


@pytest.mark.parametrize("path", ["list", "strategy"])
def test_signal_lists_give_a_research_brain_signal_no_quantity(client, db_session, path):
    from datetime import timedelta

    from brain_m18_fixtures import v1_strategy

    brain, v1 = brain_strategy(db_session), v1_strategy(db_session)
    run = make_run(db_session)
    d = make_decision(db_session, run, "SIGQTY")
    inst = instrument(db_session, "SIGQTY", 918710)
    inst.name = "Signal Quantity Ltd"
    mine = _signal_for(db_session, brain, inst, d)
    mine.features = mine.features | {"brain_qty": 7}
    other = signal(db_session, v1, inst, DAY)
    mine.generated_at = other.generated_at = datetime.now(UTC) - timedelta(hours=1)
    db_session.flush()

    def rows(strategy):
        url = "/api/v1/signals?limit=1000" if path == "list" else f"/api/v1/strategies/{strategy.id}/signals"
        return {r["id"]: r for r in client.get(url, headers=HEADERS).json()}

    research = rows(brain)[mine.id]
    assert research["recommendation"]["status"] == "research_experiment"
    assert research["suggested_quantity"] is None and research["features"]["brain_qty"] is None
    plain = rows(v1)[other.id]
    assert plain["recommendation"] is None and plain["suggested_quantity"] == 12 and plain["features"] == {}
    db_session.expire(mine)
    assert mine.suggested_quantity == 12 and mine.features["brain_qty"] == 7  # nothing stored changed


# ---------------------------------------------------------------- the stock brief, changes and idea report


def test_stock_brief_does_not_present_a_research_experiment_as_a_buy(client, db_session):
    from swing_trade_ml.db.models.market import Instrument
    from swing_trade_ml.services import beginner_views

    inst = db_session.scalar(select(Instrument).where(Instrument.tradingsymbol == "BRIEF1")) or instrument(db_session, "BRIEF1", 918800)
    run = make_run(db_session)
    run.as_of = datetime.now(UTC)
    run.started_at = datetime.now(UTC)
    make_decision(db_session, run, "BRIEF1")
    db_session.flush()
    today = datetime.now(UTC).astimezone(beginner_views.IST).date()
    owners = beginner_views.stock_brief(db_session, inst.tradingsymbol, today, owner=True)
    assert owners["q2_brain"]["decision"]["qty"] is None and owners["q4_money"]["available"] is False
    out = beginner_views.stock_brief(db_session, inst.tradingsymbol, today, owner=False)
    dec = out["q2_brain"]["decision"]
    assert dec["qty"] is None and dec["recommendation"]["actionable"] is False
    assert "research experiment" in out["q2_brain"]["answer"].lower()
    assert out["q3_plan"]["answer"].startswith("Research plan, not a recommendation")
    assert out["q3_plan"]["label"] == "plan"
    assert out["q4_money"]["available"] is False


def test_changes_carry_the_contract_fields(db_session):
    from swing_trade_ml.services import brain_changes

    run = make_run(db_session)
    d = make_decision(db_session, run)
    side = brain_changes._side(d, None, db=db_session, run=run, owner=True)
    assert side["prediction_horizon_days"] == 5 and side["plan_horizon_days"] == 15
    assert side["recommendation"]["status"] == "research_experiment"


def test_idea_report_rows_carry_the_contract_fields(db_session):
    from swing_trade_ml.core.config import settings
    from swing_trade_ml.services import idea_report

    run = make_run(db_session)
    run.book = settings.TRADING_MODE
    make_decision(db_session, run, "RPT1")
    db_session.flush()
    obs, sessions = idea_report.load_observations(db_session, DAY, DAY, settings.TRADING_MODE)
    rows = idea_report.build_rows(obs, sessions)
    row = next(r for r in rows if r["symbol"] == "RPT1")
    assert row["prediction_horizon_days"] == 5 and row["plan_horizon_days"] == 15
    assert row["recommendation"]["status"] == "research_experiment"


def test_observatory_stock_rows_carry_the_contract_fields(db_session):
    from swing_trade_ml.api.v1.endpoints import brain_observatory as ep

    run = make_run(db_session)
    d = make_decision(db_session, run, "OBS1")
    item = ep._decision_brief(d, run)
    assert item["recommendation"]["actionable"] is False and item["recommendation"]["status"] == "research_experiment"
    assert item["prediction_horizon_days"] == 5 and item["plan_horizon_days"] == 15


# ---------------------------------------------------------------- groww link, ledger, trading rules


def test_a_buy_after_a_research_experiment_stays_linked_but_is_labelled_research(db_session):
    from swing_trade_ml.services.groww import recommendation as grec

    run = make_run(db_session)
    run.finished_at = run.started_at
    d = make_decision(db_session, run, "GRWLINK")
    db_session.flush()
    start, end = at(DAY, 0, 0), at(DAY, 23, 59)
    assert grec._latest_idea(db_session, "GRWLINK", start, end) == d.id  # portfolio history is kept
    label = grec.research_label(db_session, d.id, None)
    assert label == {"research_experiment": True, "research_label": rs.RESEARCH_SHORT}
    assert grec.research_label(db_session, None, None)["research_experiment"] is False


def test_a_link_to_a_recommendation_or_a_v1_signal_is_not_labelled_research(db_session, validated):
    from brain_m18_fixtures import v1_strategy
    from swing_trade_ml.services.groww import recommendation as grec

    rec = model_15d()
    run = make_run(db_session, record=rec)
    d = make_decision(db_session, run, "GRWOK", record=rec, pred=15)
    plain = signal(db_session, v1_strategy(db_session), instrument(db_session, "GRWOK", 918720), DAY)
    assert grec.research_label(db_session, d.id, None)["research_experiment"] is False
    research = make_decision(db_session, make_run(db_session), "GRWOK2")
    assert grec.research_label(db_session, research.id, plain.id)["research_experiment"] is False


def test_the_ledger_records_the_scores_own_horizon(db_session):
    from swing_trade_ml.db.models.identity import ScoreLedger
    from swing_trade_ml.services.identity import ledger

    run = make_run(db_session, day=datetime.now(UTC).astimezone().date(), hh=10, mm=0)
    run.started_at = datetime.now(UTC)
    inst = instrument(db_session, "LEDGR1", 918900)
    inst.name = "Ledger One"
    make_decision(db_session, run, "LEDGR1")
    db_session.flush()
    assert ledger.append_from_brain_run(db_session, run.id) >= 1
    rows = db_session.execute(select(ScoreLedger).where(ScoreLedger.run_ref == run.id)).scalars().all()
    assert rows and {r.horizon_days for r in rows} == {5}
    assert ledger.append_from_brain_run(db_session, run.id) == 0  # a retry is still a no-op


def test_the_ledger_leaves_an_unknown_horizon_unknown(db_session):
    from swing_trade_ml.db.models.identity import ScoreLedger
    from swing_trade_ml.services.identity import ledger

    run = make_run(db_session, day=datetime.now(UTC).astimezone().date(), hh=10, mm=0)
    run.started_at = datetime.now(UTC)
    instrument(db_session, "LEDGR2", 918901)
    make_decision(db_session, run, "LEDGR2", pred=None)
    db_session.flush()
    ledger.append_from_brain_run(db_session, run.id)
    rows = db_session.execute(select(ScoreLedger).where(ScoreLedger.run_ref == run.id)).scalars().all()
    assert rows and {r.horizon_days for r in rows} == {None}


def test_trading_rules_serve_the_validated_list_and_horizon_validation(client):
    body = client.get("/api/v1/config/trading-rules", headers=HEADERS).json()
    assert body["validated_models"] == []
    assert body["horizon_validation"] == {"5": "not_validated", "10": "not_validated", "15": "not_validated"}


def test_trading_rules_show_an_injected_entry_with_every_field(client, validated):
    body = client.get("/api/v1/config/trading-rules", headers=HEADERS).json()
    (entry,) = body["validated_models"]
    assert set(entry) == {
        "model_name", "model_version", "model_id", "horizon_days", "label_kind", "target_pct", "stop_pct",
        "policy_code", "evidence_path", "evidence_sha256", "approved_on",
    }
    assert body["horizon_validation"]["15"] == "validated" and body["horizon_validation"]["5"] == "not_validated"


def test_approval_rows_and_shadow_rows_carry_the_recommendation(db_session, practice_to_approval, validated):
    rec = model_15d()
    strategy = brain_strategy(db_session)
    run = make_run(db_session, record=rec)
    d = make_decision(db_session, run, "ROWAPR", record=rec, pred=15)
    _signal_for(db_session, strategy, instrument(db_session, "ROWAPR", 918950), d)
    (a,) = approvals.create_pending(db_session, DAY)
    assert approvals.approval_out(a, db_session)["recommendation"]["actionable"] is True
    assert approvals.approval_out(a)["recommendation"] is None  # no db, no lookup
    db_session.expunge(a)
    a.signal_id = 999999999  # an idea that cannot be found is the cautious read (never saved)
    assert approvals.approval_out(a, db_session)["recommendation"]["actionable"] is False


def test_shadow_test_ideas_carry_the_recommendation(db_session):
    from swing_trade_ml.services import shadow_test

    run = make_run(db_session)
    make_decision(db_session, run, "SHDW1")
    ideas = [i for i in shadow_test._load_ideas(db_session) if i.symbol == "SHDW1"]
    assert ideas and ideas[0].recommendation["status"] == "research_experiment"


def test_find_many_answers_each_request_as_the_single_lookups_did(db_session):
    """`find_many` (two reads for any number of buys) against the original rule built from `_latest_idea` /
    `_latest_signal`: linked, older than the window, published after the buy, and nothing at all."""
    from datetime import timedelta

    from brain_m18_fixtures import v1_strategy
    from swing_trade_ml.services.groww import recommendation as grec

    run_in, run_old, run_after = (make_run(db_session, DAY + timedelta(days=d)) for d in (-1, -30, 2))
    for run in (run_in, run_old, run_after):
        run.finished_at = run.started_at
    make_decision(db_session, run_in, "FMLINK")
    make_decision(db_session, run_old, "FMOLD")
    make_decision(db_session, run_after, "FMAFTER")
    inst = instrument(db_session, "FMSIG", 951_001)
    buy_signal = signal(db_session, v1_strategy(db_session), inst, DAY - timedelta(days=1))
    buy_signal.created_at = at(DAY - timedelta(days=1), 15, 55)  # a BUY signal inside the window
    db_session.flush()
    buy = at(DAY, 11, 0)
    symbols = ["FMLINK", "FMOLD", "FMAFTER", "FMNONE", "FMSIG", "fmsig"]
    got = grec.find_many(db_session, [(i, s, buy, True) for i, s in enumerate(symbols)])

    def original(symbol):
        stop = grec.cutoff(buy, True)
        start, _ = grec.window(stop.date())
        idea, sig = grec._latest_idea(db_session, symbol, start, stop), grec._latest_signal(db_session, symbol, start, stop)
        if idea is not None or sig is not None:
            return grec.Found(grec.REC_LINKED, None, idea, sig)
        far_past = datetime(2000, 1, 1, tzinfo=stop.tzinfo)
        if grec._latest_idea(db_session, symbol, far_past, start) or grec._latest_signal(db_session, symbol, far_past, start):
            return grec.Found(grec.REC_UNLINKED, grec.R_EXPIRED)
        far_future = stop + timedelta(days=366)
        if grec._latest_idea(db_session, symbol, stop, far_future) or grec._latest_signal(db_session, symbol, stop, far_future):
            return grec.Found(grec.REC_UNLINKED, grec.R_AFTER)
        return grec.Found(grec.REC_UNLINKED, grec.R_NONE)

    for i, s in enumerate(symbols):
        assert got[i] == original(s) == grec.find(db_session, s, buy, True), s
    assert [got[i].reason for i in range(4)] == [None, grec.R_EXPIRED, grec.R_AFTER, grec.R_NONE]
    assert got[4].signal_id is not None and got[5].signal_id == got[4].signal_id
    assert grec.find_many(db_session, []) == {}
