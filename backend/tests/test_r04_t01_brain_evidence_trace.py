"""R04-T01 audit trace: one fictional stock through a real Brain run, its stored evidence, the stock score
history and the past-day WHY answer after a rename (evidence only, #229; no production code is changed by
this file).

One security trades as OLD; the Brain's nightly run for DAY stores its decision with evidence; a second
nightly run for DAY_NO_EVIDENCE stores one with the evidence switch off; then the stock is renamed to NEW.
Each test reads one hop:

- every registered module appears in the run's trace (a step's fallback answers as "fallback");
- the stored decision keeps its checks, prediction id and evidence version;
- the score history row and the run view carry the same permanent stock id;
- the past-day answer is the stored one, asked by either name, and the Brain is never run again;
- missing evidence is `checks: null` (never invented), and a day with no stored run says so.

Fixture limitation: `as_of` in the past makes `service.run_brain` a replay, and a replay is never `live`, so
it neither counts as that day's nightly run nor writes the score history. The fixture therefore marks both
replayed runs as live and calls the after-run ledger step (`ledger.append_from_brain_run`) itself, as a live
nightly run would.

Known gap (follow-up, for owner review): the past-day answer does not carry `security_id`, although the run
view does. The strict xfail below is the desired behaviour; it flips to a failure (XPASS) once the field is
added, so the marker must then be removed. Brain decision rows store the symbol only; the id is looked up
from the dated symbol history.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
from sqlalchemy import select

from identity_fixtures import FAR_PAST, daily_candle, instrument
from swing_trade_ml.brain import evidence, service
from swing_trade_ml.brain.module import REGISTRY
from swing_trade_ml.core.config import settings
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.identity import ScoreLedger
from swing_trade_ml.services.identity import PROVIDER_KITE_TOKEN, ledger, writer
from swing_trade_ml.strategies import brain as brain_strategy

IST = ZoneInfo("Asia/Kolkata")
HEADERS = {"X-API-Key": "test-api-key"}
AS_OF = datetime(2026, 9, 25, 12, 0, tzinfo=UTC)
DAY = AS_OF.astimezone(IST).date()
AS_OF_NO_EVIDENCE = datetime(2026, 9, 24, 12, 0, tzinfo=UTC)
DAY_NO_EVIDENCE = AS_OF_NO_EVIDENCE.astimezone(IST).date()
DAY_NO_RUN = date(2026, 9, 23)
RENAMED_ON = date(2026, 10, 1)
TODAY = date(2026, 10, 10)
OLD, NEW = "RFOURTOLD", "RFOURTNEW"
RUN_EVIDENCE, RUN_NO_EVIDENCE = "r04t01-evidence", "r04t01-no-evidence"
REQUIRED_CHECKS = {"data_quality", "data_freshness", "market_state", "decision_rules"}


def _idea(db, run_id: str) -> BrainDecision:
    query = select(BrainDecision).where(BrainDecision.run_id == run_id, BrainDecision.kind == "idea")
    return db.scalars(query).one()


def _why(client, symbol: str, day: date) -> dict:
    r = client.get(f"/api/v1/brain/why/{symbol}", params={"on": day.isoformat()}, headers=HEADERS)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture()
def traced(db_session, monkeypatch):
    security_id = writer.create_security(db_session, name="R04 Trace Fixture Ltd")
    writer.set_symbol(db_session, security_id, OLD, FAR_PAST)
    inst = instrument(db_session, OLD, name="R04 Trace Fixture Ltd")
    inst.is_watchlisted = True
    writer.add_alias(db_session, security_id, PROVIDER_KITE_TOKEN, str(inst.instrument_token))
    for d in pd.bdate_range(end=DAY, periods=40).date:
        daily_candle(db_session, inst, d)
    db_session.commit()

    monkeypatch.setattr(settings, "BRAIN_DECISION_EVIDENCE", True)
    service.run_brain(db_session, kind="nightly", as_of=AS_OF, symbols=[OLD], run_id=RUN_EVIDENCE)
    monkeypatch.setattr(settings, "BRAIN_DECISION_EVIDENCE", False)
    service.run_brain(
        db_session, kind="nightly", as_of=AS_OF_NO_EVIDENCE, symbols=[OLD], run_id=RUN_NO_EVIDENCE
    )
    # Fixture limitation (see the module docstring): a replay is never live; mark both as that day's nightly.
    for run_id in (RUN_EVIDENCE, RUN_NO_EVIDENCE):
        db_session.get(BrainRun, run_id).live = True
    db_session.commit()
    ledger.append_from_brain_run(db_session, RUN_EVIDENCE)
    db_session.commit()

    # Later the stock is renamed, and a sync puts the new symbol on its instrument row.
    writer.set_symbol(db_session, security_id, NEW, RENAMED_ON)
    inst.tradingsymbol = NEW
    db_session.commit()

    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    monkeypatch.setattr(brain_strategy, "today_ist", lambda: TODAY)

    def no_new_run(*a, **k):
        raise AssertionError("a past-day answer must not run the brain")

    monkeypatch.setattr(service, "run_brain", no_new_run)
    return SimpleNamespace(security_id=security_id, decision=_idea(db_session, RUN_EVIDENCE))


def test_every_registered_module_appears_in_the_run_trace(db_session, traced):
    run = db_session.get(BrainRun, RUN_EVIDENCE)
    assert run.status == "done"
    traced_ids = {e["module_id"] for e in run.trace} - {"fallback"}
    assert traced_ids == {cls.manifest.id for cls in REGISTRY.all()}
    risk = [e for e in run.trace if e["step"] == "risk"]
    assert [(e["module_id"], e["status"]) for e in risk] == [("M07", "used")]


def test_the_stored_decision_keeps_its_evidence(traced):
    d = traced.decision
    assert d.symbol == OLD  # stored under the symbol the stock carried that day
    assert {c["check"] for c in d.checks} >= REQUIRED_CHECKS
    assert all(c["state"] in {"PASS", "BLOCK", "UNAVAILABLE", "SKIPPED"} for c in d.checks)
    assert d.prediction_id == f"{RUN_EVIDENCE}:idea:{OLD}"
    assert d.evidence_version == evidence.EVIDENCE_VERSION
    rules = next(c for c in d.checks if c["check"] == "decision_rules")
    assert d.primary_reason_code == rules["reason_code"]


def test_score_history_and_the_run_view_carry_the_same_permanent_id(client, db_session, traced):
    rows = db_session.scalars(select(ScoreLedger).where(ScoreLedger.security_id == traced.security_id)).all()
    assert [(r.session_date, r.source) for r in rows] == [(DAY, "brain")]

    body = client.get(f"/api/v1/brain/runs/{RUN_EVIDENCE}", headers=HEADERS).json()
    ideas = [x for x in body["decisions"] if x["kind"] == "idea"]
    assert [(x["symbol"], x["security_id"]) for x in ideas] == [(OLD, traced.security_id)]


@pytest.mark.parametrize("asked", [OLD, NEW])
def test_the_past_day_answer_is_the_stored_one_under_either_name(client, traced, asked):
    body = _why(client, asked, DAY)
    assert body["run_id"] == RUN_EVIDENCE
    assert body["stored_for"] == DAY.isoformat()
    assert body["decision"]["word"] == traced.decision.word
    assert body["nightly"] == {"word": traced.decision.word, "run_id": RUN_EVIDENCE}
    shown = [(c["check"], c["state"]) for c in body["decision"]["checks"]]
    assert shown == [(c["check"], c["state"]) for c in traced.decision.checks]


def test_missing_evidence_is_shown_as_null_never_invented(client, traced):
    body = _why(client, NEW, DAY_NO_EVIDENCE)
    assert body["run_id"] == RUN_NO_EVIDENCE
    assert body["decision"]["word"]  # the decision itself is still answered
    assert body["decision"]["checks"] is None  # not recorded: the screen says so, nothing is re-derived


def test_a_day_without_a_stored_run_says_so(client, traced):
    body = _why(client, NEW, DAY_NO_RUN)
    assert body["run_id"] is None and body["decision"] is None and body["nightly"] is None
    assert body["note"] == f"There is no stored brain run for {DAY_NO_RUN.isoformat()}."


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="Known gap (#229 follow-up): the past-day answer has no security_id",
)
def test_the_past_day_answer_names_the_permanent_id(client, traced):
    body = _why(client, NEW, DAY)
    assert body.get("security_id", body["decision"].get("security_id")) == traced.security_id
