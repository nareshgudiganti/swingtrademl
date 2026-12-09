"""#536: each intelligence row says which model, which research settings and which run produced it, and the
Admin models tab shows a model as used by the Brain when the Brain's per-horizon decisions name it.

Everything here is read from columns that already exist (no migration). What is NOT recorded anywhere (a code
version on a score row, a model approver) is still reported as not recorded elsewhere. Fictional data only."""

from __future__ import annotations

from datetime import date, datetime
from itertools import count

import pytest

import test_s4_stock_intelligence as s4
from identity_fixtures import instrument
from swing_trade_ml.core import research_config
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainHorizonDecision, BrainRun
from swing_trade_ml.services import admin_model_overview as overview
from swing_trade_ml.services import stock_intelligence as si
from test_admin_console import enrol, make_user, stepped  # noqa: F401  (same helpers as the Models tab tests)
from test_admin_model_overview import URL, _headers, _model

_n = count(1)
_tok = count(536_900)


@pytest.fixture()
def models(db_session):
    return s4._models(db_session)


def test_a_horizon_record_names_its_model_role_research_settings_and_scoring_time(db_session, models):
    for m in models.values():
        m.model_role = "final"
    _, sid = s4._ficto(db_session, models)
    latest = si.collection(db_session, now=s4.NOW, include_research=True, security_ids=[sid])["stocks"][0][
        "horizons"
    ]["5"]["latest"]
    assert (
        latest["model"]["name"] == "s4_model_5"
        and latest["model"]["version"] == "v5"
        and latest["model"]["role"] == "final"
    )
    prov = latest["provenance"]
    assert prov["table"] == "horizon_records" and prov["research_config"]
    assert len(prov["research_config_sha256"]) == 64
    assert prov["scored_at"] is not None
    assert latest["scan_key"] == f"h5:{s4.D3}"


def test_a_record_whose_model_is_not_registered_says_no_role_rather_than_guessing(db_session, models):
    _, sid = s4._ficto(db_session, models)
    for m in models.values():
        db_session.delete(m)
    db_session.flush()
    latest = si.collection(db_session, now=s4.NOW, include_research=True, security_ids=[sid])["stocks"][0][
        "horizons"
    ]["5"]["latest"]
    assert latest["model"]["role"] is None and latest["model"]["name"] == "s4_model_5"


def test_a_ledger_score_names_the_run_that_wrote_it(db_session, models):
    _, sid = s4._ficto(db_session, models)
    got = si.detail(db_session, sid, now=s4.NOW, include_research=True)
    item = got["horizons"]["5"]["score_history"][0]
    assert item["provenance"]["table"] == "score_ledger" and "run_ref" in item["provenance"]
    assert item["provenance"]["scored_at"] is not None
    assert item["model"]["name"] == "s4_model_5" and item["scan_key"]


def _brain_decision_for(db, model, *, state="decided", run_day=s4.D3, live=True, status="done", hour=16):
    # a stock with NO horizon record, so only the Brain's own decision row can say the model was used
    inst = instrument(db, f"P536{next(_n)}", token=next(_tok))
    as_of = datetime(run_day.year, run_day.month, run_day.day, hour, 0, tzinfo=IST)
    run_id = f"p536-{inst.id}"
    db.add(
        BrainRun(
            id=run_id, kind="nightly", as_of=as_of, book="paper", live=live, started_at=as_of, status=status
        )
    )
    db.flush()
    db.add(
        BrainHorizonDecision(
            run_id=run_id,
            symbol=inst.tradingsymbol,
            horizon_days=5,
            prediction_id=f"{run_id}:idea:{inst.tradingsymbol}:5d",
            state=state,
            state_reason="x",
            word="WATCH" if state == "decided" else None,
            score=0.7,
            model_id=model.id,
            model_name=model.name,
            model_version=model.version,
            policy_code="p",
            target_pct=0.08,
            stop_pct=0.04,
        )
    )
    db.flush()


def test_the_models_tab_shows_a_model_with_brain_decisions_as_research_only_unless_validated(
    client, db_session
):
    h = _headers(client, db_session)
    used = _model(db_session, "p536_used", 5)
    idle = _model(db_session, "p536_idle", 5)
    _brain_decision_for(db_session, used)
    five = {m["name"]: m for m in client.get(URL, headers=h).json()["horizons"]["5"]}
    usage = five["p536_used"]["brain_usage"]
    assert usage["state"] == "shadow_only" and "not validated" in usage["label"]
    assert usage["last_session"] == str(s4.D3)
    assert five["p536_idle"]["brain_usage"] == {
        "state": "unknown",
        "label": "not recorded",
        "last_session": None,
    }
    _ = idle


def test_a_decision_that_never_decided_does_not_count_as_use(client, db_session):
    h = _headers(client, db_session)
    m = _model(db_session, "p536_blocked", 5)
    _brain_decision_for(db_session, m, state="skipped")
    five = {x["name"]: x for x in client.get(URL, headers=h).json()["horizons"]["5"]}
    assert five["p536_blocked"]["brain_usage"]["state"] == "unknown"


def test_the_horizon_record_still_wins_over_the_brain_decision_for_the_label():
    at = datetime(2026, 11, 18, tzinfo=IST)
    assert overview._brain_usage((s4.D3, True), None, at, True)["state"] == "shadow_only"
    assert overview._brain_usage(None, None, at)["state"] == "shadow_only"
    assert overview._brain_usage(None, None, at, True)["state"] == "used"
    assert overview._brain_usage(None, None, None)["state"] == "unknown"


def _validated_entry(model):
    return research_config.ValidatedModel(
        model_name=model.name,
        model_version=model.version,
        model_id=None,
        horizon_days=5,
        label_kind="endpoint",
        target_pct=0.02,
        stop_pct=0.04,
        policy_code="h5-policy-v1",
        evidence_path="docs/x.md",
        evidence_sha256="0" * 64,
        approved_on="2026-12-09",
    )


def test_only_a_model_on_the_validated_list_shows_as_used(client, db_session, monkeypatch):
    h = _headers(client, db_session)
    ok = _model(db_session, "p536_listed", 5)
    other = _model(db_session, "p536_unlisted", 5)
    _brain_decision_for(db_session, ok)
    _brain_decision_for(db_session, other)
    monkeypatch.setattr(research_config, "validated_models", lambda: (_validated_entry(ok),))
    five = {m["name"]: m for m in client.get(URL, headers=h).json()["horizons"]["5"]}
    assert five["p536_listed"]["brain_usage"]["state"] == "used"
    assert five["p536_unlisted"]["brain_usage"]["state"] == "shadow_only"


def test_a_replay_or_unfinished_run_does_not_count_as_the_brain_using_a_model(client, db_session):
    h = _headers(client, db_session)
    replay = _model(db_session, "p536_replay", 5)
    running = _model(db_session, "p536_running", 5)
    _brain_decision_for(db_session, replay, live=False)
    _brain_decision_for(db_session, running, status="running")
    five = {m["name"]: m for m in client.get(URL, headers=h).json()["horizons"]["5"]}
    assert five["p536_replay"]["brain_usage"]["state"] == "unknown"
    assert five["p536_running"]["brain_usage"]["state"] == "unknown"


def test_the_last_session_is_the_indian_day_of_the_run(client, db_session):
    """A run at 00:30 IST on 19 Nov is 19:00 UTC on 18 Nov: the day shown must be the Indian one."""
    h = _headers(client, db_session)
    m = _model(db_session, "p536_midnight", 5)
    _brain_decision_for(db_session, m, run_day=date(2026, 11, 19), hour=0)
    five = {x["name"]: x for x in client.get(URL, headers=h).json()["horizons"]["5"]}
    assert five["p536_midnight"]["brain_usage"]["last_session"] == "2026-11-19"
