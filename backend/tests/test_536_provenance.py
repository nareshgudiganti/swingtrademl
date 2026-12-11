"""#536: each intelligence row says which model, which research settings and which run produced it, and the
Admin models tab stays isolated from the research-only horizon-decision tables.

Everything here is read from columns that already exist (no migration). What is NOT recorded anywhere (a code
version on a score row, a model approver) is still reported as not recorded elsewhere. Fictional data only."""

from __future__ import annotations

from datetime import datetime
from itertools import count

import pytest

import test_s4_stock_intelligence as s4
from identity_fixtures import instrument
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainHorizonDecision, BrainRun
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


def test_horizon_decisions_alone_never_change_the_models_tab(client, db_session):
    """The research-only decision tables are isolated from every screen (L1-L5 decision): a model that only
    scored Brain horizon decisions stays 'not recorded' here. Showing it would need an owner decision."""
    h = _headers(client, db_session)
    m = _model(db_session, "p536_isolated", 5)
    inst = instrument(db_session, f"P536{next(_n)}", token=next(_tok))
    as_of = datetime(2026, 11, 18, 16, 0, tzinfo=IST)
    db_session.add(
        BrainRun(
            id=f"p536-{inst.id}",
            kind="nightly",
            as_of=as_of,
            book="paper",
            live=True,
            started_at=as_of,
            status="done",
        )
    )
    db_session.flush()
    db_session.add(
        BrainHorizonDecision(
            run_id=f"p536-{inst.id}",
            symbol=inst.tradingsymbol,
            horizon_days=5,
            prediction_id=f"p536-{inst.id}:5d",
            state="decided",
            state_reason="x",
            word="WATCH",
            score=0.7,
            model_id=m.id,
            model_name=m.name,
            model_version=m.version,
            policy_code="p",
            target_pct=0.08,
            stop_pct=0.04,
        )
    )
    db_session.flush()
    five = {x["name"]: x for x in client.get(URL, headers=h).json()["horizons"]["5"]}
    assert five["p536_isolated"]["brain_usage"] == {
        "state": "unknown",
        "label": "not recorded",
        "last_session": None,
    }


def test_a_members_response_does_not_carry_the_research_settings_but_the_owners_does(db_session, models):
    _, sid = s4._ficto(db_session, models)
    for owner in (True, False):
        got = si.collection(db_session, now=s4.NOW, include_research=owner, security_ids=[sid])["stocks"][0]
        prov = got["horizons"]["5"]["latest"]["provenance"]
        assert prov["table"] == "horizon_records" and prov["scored_at"] is not None
        assert ("research_config" in prov) is owner and ("research_config_sha256" in prov) is owner
