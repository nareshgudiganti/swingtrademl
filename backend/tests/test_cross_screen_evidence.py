# ruff: noqa: E501 (plain-English test text)
"""V2-M02-T06 X1: the screens show one stock from the same evidence, and a member sees none of the owner's.

Over HTTP, one fictional stock, one session (D3), a fixed clock (NOW). As the owner: the stock read, the collection
row, the Brain score line (`/brain/score-trail`, today's view only: it has no cutoff) and the Observatory evidence
report. Two lines are stored and never merged: the 5-day research record line (stock read and collection `latest`)
and the Brain line (`brain_latest` and the score line). The evidence report carries no score, so its trace keys are
resolved to the stored rows and compared with what the other screens show.

The evidence timeline (V2-M02-T05 F1) is compared with them by stored row ids, and by the score each of its event
texts states. It carries no model name, so the model is compared on the other screens only. Its own golden order,
input refusals and rename event are in test_evidence_timeline.py and test_identity_cross_module.py.

The assistant half of the task waits for V2-M04-T01 (no assistant exists).
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, update

from identity_fixtures import seed_renamed_stock
from swing_trade_ml.api.v1.endpoints import brain_observatory
from swing_trade_ml.db.models.brain import BrainDecision, BrainHorizonDecision, BrainHorizonOutcome, BrainRun
from swing_trade_ml.db.models.horizon import HorizonRecordRow
from swing_trade_ml.db.models.identity import ScoreLedger
from swing_trade_ml.db.models.session import User
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem
from swing_trade_ml.services import horizon_records as hr
from swing_trade_ml.services import stock_intelligence as si
from swing_trade_ml.services.brain_observatory.db import get_readonly_db
from swing_trade_ml.services.identity import ledger
from test_evidence_report import BEFORE, _stamp
from test_s4_stock_intelligence import (
    D1,
    D2,
    D3,
    NOW,
    _as,
    _bar,
    _brain,
    _ficto,
    _models,
    _plan_member,
    _record,
)

RECORD_SCORE = 0.525  # _ficto: 5-day record of D3
RECORD_MODEL = ("s4_model_5", "v5")
BRAIN_SCORE = 0.77
BRAIN_MODEL = ("swing_classifier", "v2")
LATER = NOW + timedelta(days=1)

STOCK = "/api/v1/ml/stock-intelligence"
TRAIL = "/api/v1/brain/score-trail"
REPORT = "/api/v1/brain/observatory/evidence-report"
TIMELINE = "/api/v1/brain/observatory/timeline"


@pytest.fixture()
def models(db_session):
    return _models(db_session)


@pytest.fixture()
def api(client, db_session, pin_now, monkeypatch):
    """Brain routes on (as in production); the stock read, collection and timeline see the fixtures' clock; the
    Observatory reads the test transaction."""
    from swing_trade_ml.core.config import settings
    from swing_trade_ml.main import app

    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)

    pin_now(si, NOW, "detail", "collection")
    app.dependency_overrides[get_readonly_db] = lambda: db_session
    app.dependency_overrides[brain_observatory.get_now] = lambda: NOW
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_readonly_db, None)
        app.dependency_overrides.pop(brain_observatory.get_now, None)


@pytest.fixture()
def owner(db_session):
    return _as(db_session, "x1-owner", "owner")


@pytest.fixture()
def member(db_session):
    """A plan WITH TradeMind: the widest a non-owner gets, so a refusal here is owner-only, not a plan gate."""
    return _plan_member(db_session, "x1-member", "pro")


def _brain_run(db, inst, score=BRAIN_SCORE):
    """One finished paper nightly run of D3 for this stock, written to the ledger by the real writer."""
    hd = _brain(db, inst, 5, score)
    hd.model_name, hd.model_version = BRAIN_MODEL
    name = " ".join(BRAIN_MODEL)
    db.add(
        BrainDecision(
            run_id=hd.run_id,
            symbol=inst.tradingsymbol,
            kind="idea",
            word="WATCH",
            confidence=score,
            reasons=[f"The active model ({name}) scores this stock."],
            prediction_horizon_days=5,
        )
    )
    db.flush()
    ledger.append_from_brain_run(db, hd.run_id)
    return hd


def _world(db, models):
    inst, sid = _ficto(db, models)
    hd = _brain_run(db, inst)
    _stamp(db)  # every row written, and the run finished, one hour before NOW
    return inst, sid, hd


def _grade(db, hd):
    """A graded Brain result with figures that cannot turn up by chance."""
    db.add(
        BrainHorizonOutcome(
            horizon_decision_id=hd.id,
            rule_version="x1",
            status="complete",
            input_session=D3,
            exit_reason="target",
            label=1,
            net_return=0.0731913,
            gross_return=0.0752917,
            graded_at=BEFORE,
        )
    )
    db.flush()


def _get(api, url, headers, **params):
    r = api.get(url, headers=headers, params=params)
    assert r.status_code == 200, (url, r.status_code, r.text)
    return r.json()


def _views(api, headers, sid, symbol, *, known_at: datetime | None = None):
    """The four screens' reads. `known_at` goes to the two routes that take a cutoff."""
    cut = {} if known_at is None else {"as_known_at": known_at.isoformat()}
    stock = _get(api, f"{STOCK}/{sid}", headers, **cut)
    listing = _get(api, STOCK, headers, security_id=sid)
    [row] = listing["stocks"]
    trail = _get(api, f"{TRAIL}/{symbol}", headers)
    report = _get(
        api,
        REPORT,
        headers,
        security_id=sid,
        session=D3.isoformat(),
        horizon_days=5,
        as_known_at=(known_at or NOW).isoformat(),
    )
    return stock, row, trail, report


def _sources(report) -> dict:
    return {s["source"]: s for s in report["sources"]}


def _keys(source) -> set:
    return {t["key"] for t in source["trace"]}


def _model(item) -> tuple:
    return item["model"]["name"], item["model"]["version"]


def _trail_point(trail, day):
    return next((p for p in trail["score_trail"] if p["date"] == day.isoformat()), None)


def _timeline(api, headers, sid, *, known_at: datetime | None = None):
    cut = {} if known_at is None else {"as_known_at": known_at.isoformat()}
    return _get(api, TIMELINE, headers, security_id=sid, **cut)


def _events(timeline, source, *, day=None, horizon=5) -> dict:
    """{stored row id: event text} of one source's events for one horizon (and day)."""
    return {
        e["trace"]["id"]: e["text"]
        for e in timeline["events"]
        if e["source"] == source
        and e["horizon_days"] == horizon
        and (day is None or e["session_date"] == day.isoformat())
    }


# ------------------------------------------------------------------------------------------------------- golden


def test_every_screen_shows_the_same_stock_score_and_model(api, db_session, models, owner):
    inst, sid, _ = _world(db_session, models)
    stock, row, trail, report = _views(api, owner, sid, inst.tradingsymbol)

    assert {
        stock["identity"]["security_id"],
        row["identity"]["security_id"],
        trail["security_id"],
        report["security_id"],
    } == {sid}
    assert stock["identity"]["symbol"] == row["identity"]["symbol"] == trail["symbol"] == inst.tradingsymbol

    five, listed = stock["horizons"]["5"], row["horizons"]["5"]
    # the research record line
    for item in (five["latest"], listed["latest"]):
        assert item["session_date"] == D3.isoformat() and item["score"] == RECORD_SCORE
        assert _model(item) == RECORD_MODEL
    assert five["latest"]["provenance"]["id"] == listed["latest"]["provenance"]["id"]
    # the Brain line
    for item in (five["brain_latest"], listed["brain_latest"]):
        assert item["session_date"] == D3.isoformat() and item["score"] == BRAIN_SCORE
        assert _model(item) == BRAIN_MODEL
    assert _trail_point(trail, D3) == {
        "date": D3.isoformat(),
        "score": BRAIN_SCORE,
        "model_version": " ".join(BRAIN_MODEL),
    }

    # the evidence report points at exactly those stored rows, and finds no disagreement
    src = _sources(report)
    assert {src[n]["state"] for n in ("ledger", "brain_decision", "horizon_record")} == {"present"}
    assert _keys(src["horizon_record"]) == {five["latest"]["provenance"]["id"]}
    assert _keys(src["brain_decision"]) == {five["brain_latest"]["provenance"]["id"]}
    on_d3 = {i["provenance"]["id"]: i for i in five["score_history"] if i["session_date"] == D3.isoformat()}
    assert _keys(src["ledger"]) == set(on_d3)
    assert {(i["ledger_source"], i["score"]) for i in on_d3.values()} == {
        ("v1_scan", RECORD_SCORE),
        ("brain", BRAIN_SCORE),
    }
    assert report["contradictions"] == []

    # the timeline: the same stock, the same stored rows, the same scores
    timeline = _timeline(api, owner, sid)
    assert (timeline["security_id"], timeline["symbol"]) == (sid, inst.tradingsymbol)
    assert set(_events(timeline, "horizon_record", day=D3)) == _keys(src["horizon_record"])
    scores = _events(timeline, "score_ledger", day=D3)
    assert set(scores) == set(on_d3)
    for key, item in on_d3.items():
        assert f"score {item['score']:.4f} ({item['ledger_source']}," in scores[key]
    brain = _events(timeline, "brain_horizon_decision", day=D3)
    assert set(brain) == _keys(src["brain_decision"])
    assert all(text.endswith(f"score {BRAIN_SCORE:.4f} (time written: not in this read)") for text in brain.values())


def test_a_missing_5d_row_is_missing_on_every_screen_and_never_borrowed(api, db_session, models, owner):
    inst, sid = _ficto(db_session, models, horizons=(10, 15))  # other horizons exist; 5 days has nothing
    _stamp(db_session)
    stock, row, trail, report = _views(api, owner, sid, inst.tradingsymbol)

    for block in (stock["horizons"]["5"], row["horizons"]["5"]):
        assert block["latest"] is None and block["brain_latest"] is None
    assert stock["horizons"]["5"]["status"] == "no_record"
    assert stock["horizons"]["5"]["score_history"] == [] and row["horizons"]["5"]["scores"] == []
    assert trail["score_trail"] == [] and trail["security_id"] == sid
    src = _sources(report)
    for name in ("ledger", "brain_decision", "horizon_record"):
        assert src[name]["state"] == "missing" and src[name]["trace"] == [] and src[name]["as_of"] is None
        assert "Not recorded" in src[name]["detail"]
    assert report["contradictions"] == []
    timeline = _timeline(api, owner, sid)
    assert {e["horizon_days"] for e in timeline["events"]} == {10, 15}  # nothing for 5 days, not even borrowed


def test_a_10_day_brain_row_is_never_shown_as_the_5_day_brain_line(api, db_session, models, owner):
    inst, sid = _ficto(db_session, models)
    hd = _brain(db_session, inst, 10, 0.44)  # this stock's only Brain row is a 10-day one
    ledger.append_score(
        db_session,
        security_id=sid,
        session_date=D3,
        source="brain",
        score=0.44,
        horizon_days=10,
        run_ref=hd.run_id,
    )
    _stamp(db_session)

    stock = _get(api, f"{STOCK}/{sid}", owner)
    [row] = _get(api, STOCK, owner, security_id=sid)["stocks"]
    for horizons in (stock["horizons"], row["horizons"]):
        assert horizons["10"]["brain_latest"]["score"] == 0.44  # the row is there, on its own line
        assert horizons["5"]["brain_latest"] is None
    assert all(i["ledger_source"] != "brain" for i in stock["horizons"]["5"]["score_history"])
    assert all(i["ledger_source"] != "brain" for i in row["horizons"]["5"]["scores"])
    report = _get(
        api,
        REPORT,
        owner,
        security_id=sid,
        session=D3.isoformat(),
        horizon_days=5,
        as_known_at=NOW.isoformat(),
    )
    src = _sources(report)
    assert src["brain_decision"]["state"] == "missing" and src["brain_decision"]["trace"] == []
    assert {t["horizon_days"] for t in src["ledger"]["trace"]} == {5}
    assert {t["source"] for t in src["ledger"]["trace"]} == {"v1_scan"}
    timeline = _timeline(api, owner, sid)
    assert _events(timeline, "brain_horizon_decision") == {} and _events(timeline, "brain_horizon_decision", horizon=10)
    assert set(_events(timeline, "score_ledger", day=D3)) == _keys(src["ledger"])


# ------------------------------------------------------------------------------------------------------- cutoff


def _write_later_rows(db, models, inst, sid):
    """A second record, ledger revisions and a second Brain run, all written (finished) after NOW."""
    old_records = set(db.scalars(select(HorizonRecordRow.id)))
    old_ledger = set(db.scalars(select(ScoreLedger.id)))
    hr.save_record(
        db,
        _record(inst.tradingsymbol, 5, D3, 0.9),
        security_id=sid,
        model_id=models[5].id,
        scan_key=f"h5:{D3}",
    )
    ledger.append_score(
        db,
        security_id=sid,
        session_date=D3,
        source="v1_scan",
        score=0.9,
        horizon_days=5,
        model_name=RECORD_MODEL[0],
        model_version=RECORD_MODEL[1],
        scan_key=f"h5:{D3}",
    )
    run_id = f"x1-later-{inst.id}"
    as_of = datetime(D3.year, D3.month, D3.day, 16, 30, tzinfo=NOW.tzinfo)
    db.add(
        BrainRun(
            id=run_id,
            kind="nightly",
            as_of=as_of,
            book="paper",
            live=True,
            started_at=as_of,
            finished_at=LATER,
            status="done",
        )
    )
    db.flush()
    db.add(
        BrainDecision(
            run_id=run_id,
            symbol=inst.tradingsymbol,
            kind="idea",
            word="WATCH",
            confidence=0.12,
            reasons=[],
            prediction_horizon_days=5,
        )
    )
    db.add(  # what `brain_latest` and the report's `brain_decision` source read
        BrainHorizonDecision(
            run_id=run_id,
            symbol=inst.tradingsymbol,
            horizon_days=5,
            prediction_id=f"{run_id}:idea:{inst.tradingsymbol}:5d",
            state="decided",
            state_reason="x",
            word="WATCH",
            score=0.12,
            policy_code="p",
            target_pct=0.08,
            stop_pct=0.04,
        )
    )
    db.flush()
    ledger.append_from_brain_run(db, run_id)
    new_records = set(db.scalars(select(HorizonRecordRow.id))) - old_records
    new_ledger = set(db.scalars(select(ScoreLedger.id))) - old_ledger
    assert len(new_records) == 1 and len(new_ledger) == 2
    db.execute(update(HorizonRecordRow).where(HorizonRecordRow.id.in_(new_records)).values(scored_at=LATER))
    db.execute(update(ScoreLedger).where(ScoreLedger.id.in_(new_ledger)).values(scored_at=LATER))
    db.flush()
    db.expire_all()
    return run_id, new_records, new_ledger


def test_at_one_cutoff_the_stock_read_report_and_timeline_agree_and_later_rows_are_in_none(
    api, db_session, models, owner
):
    inst, sid, hd = _world(db_session, models)
    later_run, new_records, new_ledger = _write_later_rows(db_session, models, inst, sid)

    today = _get(api, f"{STOCK}/{sid}", owner)["horizons"]["5"]
    assert today["latest"]["score"] == 0.9  # the later rows really are there
    assert (
        today["brain_latest"]["provenance"]["run_id"] == later_run and today["brain_latest"]["score"] == 0.12
    )

    stock = _get(api, f"{STOCK}/{sid}", owner, as_known_at=NOW.isoformat())
    report = _get(
        api,
        REPORT,
        owner,
        security_id=sid,
        session=D3.isoformat(),
        horizon_days=5,
        as_known_at=NOW.isoformat(),
    )
    five, src = stock["horizons"]["5"], _sources(report)
    assert five["latest"]["score"] == RECORD_SCORE and five["brain_latest"]["score"] == BRAIN_SCORE
    assert _model(five["latest"]) == RECORD_MODEL and _model(five["brain_latest"]) == BRAIN_MODEL
    d3_ids = {i["provenance"]["id"] for i in five["score_history"] if i["session_date"] == D3.isoformat()}
    assert _keys(src["ledger"]) == d3_ids and not d3_ids & new_ledger
    assert (
        _keys(src["horizon_record"]) == {five["latest"]["provenance"]["id"]}
        and not _keys(src["horizon_record"]) & new_records
    )
    assert {t["run_id"] for t in src["brain_decision"]["trace"]} == {hd.run_id}
    assert five["brain_latest"]["provenance"]["run_id"] == hd.run_id
    assert report["contradictions"] == []

    api.app.dependency_overrides[brain_observatory.get_now] = lambda: LATER  # read after the later rows exist
    now_view = _timeline(api, owner, sid)
    assert new_records <= set(_events(now_view, "horizon_record", day=D3))  # the later rows really are there
    assert later_run in {e["trace"].get("run_id") for e in now_view["events"]}

    timeline = _timeline(api, owner, sid, known_at=NOW)
    assert set(_events(timeline, "score_ledger", day=D3)) == d3_ids
    assert set(_events(timeline, "horizon_record", day=D3)) == _keys(src["horizon_record"])
    assert set(_events(timeline, "brain_horizon_decision", day=D3)) == _keys(src["brain_decision"])
    assert not set(_events(timeline, "score_ledger")) & new_ledger
    assert not set(_events(timeline, "horizon_record")) & new_records
    assert later_run not in {e["trace"].get("run_id") for e in timeline["events"]}


# ------------------------------------------------------------------------------------------------------- rename


def test_a_renamed_stock_keeps_one_id_and_its_history_on_every_screen(api, db_session, models, owner):
    r = seed_renamed_stock(db_session, renamed_on=D2)  # D1 under the old symbol, D2 and D3 under the new
    for day in (D1, D2, D3):
        _bar(db_session, r.instrument, day)
    for i, day in enumerate((D1, D2, D3)):
        symbol = r.old_symbol if day == D1 else r.new_symbol
        score = RECORD_SCORE - 0.02 + 0.01 * i
        hr.save_record(
            db_session,
            _record(symbol, 5, day, score),
            security_id=r.security_id,
            model_id=models[5].id,
            scan_key=f"h5:{day}",
        )
        ledger.append_score(
            db_session,
            security_id=r.security_id,
            session_date=day,
            source="v1_scan",
            score=score,
            horizon_days=5,
            model_name=RECORD_MODEL[0],
            model_version=RECORD_MODEL[1],
            scan_key=f"h5:{day}",
        )
    ledger.append_score(  # what the D1 run wrote while the stock still had its old symbol
        db_session,
        security_id=r.security_id,
        session_date=D1,
        source="brain",
        score=0.66,
        horizon_days=5,
        model_name=BRAIN_MODEL[0],
        model_version=BRAIN_MODEL[1],
    )
    _brain_run(db_session, r.instrument)
    _stamp(db_session)

    stock, row, trail, report = _views(api, owner, r.security_id, r.new_symbol)
    resolved = _get(api, f"{STOCK}/resolve/{r.new_symbol}", owner)
    assert {
        resolved["security_id"],
        stock["identity"]["security_id"],
        row["identity"]["security_id"],
        trail["security_id"],
        report["security_id"],
    } == {r.security_id}
    assert stock["identity"]["current_symbol"] == row["identity"]["current_symbol"] == r.new_symbol
    five = stock["horizons"]["5"]
    assert five["latest"]["score"] == row["horizons"]["5"]["latest"]["score"] == pytest.approx(RECORD_SCORE)
    assert [i["session_date"] for i in five["record_history"]] == [d.isoformat() for d in (D3, D2, D1)]
    assert [(p["date"], p["score"]) for p in trail["score_trail"]] == [
        (D1.isoformat(), 0.66),
        (D3.isoformat(), BRAIN_SCORE),
    ]
    assert _sources(report)["horizon_record"]["state"] == "present" and report["contradictions"] == []
    timeline = _timeline(api, owner, r.security_id)
    assert (timeline["security_id"], timeline["symbol"]) == (r.security_id, r.new_symbol)
    for source, history in (("horizon_record", "record_history"), ("score_ledger", "score_history")):
        assert set(_events(timeline, source)) == {i["provenance"]["id"] for i in five[history]}, source


# ------------------------------------------------------------------------------------------------------ privacy


def _observatory_paths() -> list[str]:
    """Every route the Observatory router holds. The two asserts are deliberate: a new route that is not a GET, or
    that takes a new path parameter, fails here until someone says how its refusal of a member is checked."""
    fill = {
        "run_id": "x1-no-run",
        "day": D3.isoformat(),
        "symbol": "FICTO4X",
        "security_id": "1",
        "decision_id": "1",
    }
    paths = []
    for route in brain_observatory.router.routes:
        assert route.methods == {"GET"}, route.path
        path = route.path
        for name, value in fill.items():
            path = path.replace("{" + name + "}", value)
        assert "{" not in path, f"give a value for the parameter of {route.path}"
        paths.append("/api/v1" + path)
    return paths


def test_every_observatory_route_refuses_a_member(api, db_session, member):
    paths = _observatory_paths()
    assert {REPORT, TIMELINE} <= set(paths)
    for path in paths:
        assert api.get(path, headers=member).status_code == 403, path


def test_the_timeline_refuses_a_tester(api, db_session, models):
    _, sid, _ = _world(db_session, models)
    tester = _as(db_session, "x1-tester", "tester")
    for params in ({}, {"as_known_at": NOW.isoformat()}):
        r = api.get(TIMELINE, headers=tester, params={"security_id": sid, **params})
        assert r.status_code == 403 and "events" not in r.json()


def test_a_caller_limited_to_the_paper_book_gets_the_same_refusal_on_report_and_timeline(api, db_session, models):
    """The API key reads as the owner but may not read the private live book."""
    _, sid, _ = _world(db_session, models)
    key = {"X-API-Key": "test-api-key"}
    params = {"security_id": sid, "session": D3.isoformat(), "book": "live"}
    refused = [api.get(url, headers=key, params=params) for url in (REPORT, TIMELINE)]
    assert [r.status_code for r in refused] == [403, 403]
    assert refused[0].json() == refused[1].json() and "private" in refused[1].json()["detail"]


def test_the_timeline_shows_no_outcome_figure_even_to_the_owner(api, db_session, models, owner):
    _, sid, hd = _world(db_session, models)
    _grade(db_session, hd)
    stock = api.get(f"{STOCK}/{sid}", headers=owner)
    assert "0.0731913" in stock.text  # the outcome is stored and the owner's stock read carries it

    plain = {"session_date", "known_at", "kind", "horizon_days", "source", "trace", "text"}
    trace = {"table", "id", "recipe_id", "run_ref", "run_id", "research_config", "research_config_sha256"}
    for params in ({}, {"as_known_at": NOW.isoformat()}):
        r = api.get(TIMELINE, headers=owner, params={"security_id": sid, **params})
        assert r.status_code == 200
        events = r.json()["events"]
        assert any(e["source"] == "brain_horizon_decision" for e in events)  # the graded decision is listed
        for e in events:
            assert set(e) == plain and set(e["trace"]) <= trace, e
        for figure in ("0.0731913", "0.0752917", "0.0732", "0.0753", "7.3%", "net_return", "exit_reason", "sealed"):
            assert figure not in r.text, figure


def test_the_brain_score_line_and_the_collection_refuse_a_member(api, db_session, models, member):
    inst, sid, _ = _world(db_session, models)
    assert api.get(f"{TRAIL}/{inst.tradingsymbol}", headers=member).status_code == 403
    assert api.get(STOCK, headers=member, params={"security_id": sid}).status_code == 403


def test_a_member_stock_read_has_no_research_row_brain_block_outcome_or_other_account(
    api, db_session, models, member
):
    inst, sid, hd = _world(db_session, models)
    _grade(db_session, hd)
    _plan_member(db_session, "x1-other", "pro")
    other_id = db_session.scalar(select(User.id).where(User.username == "x1-other"))
    db_session.add(
        UserWatchlistItem(
            user_id=other_id, symbol=inst.tradingsymbol, note="x1-other-private", buy_price=4321.77
        )
    )
    db_session.flush()

    for params in ({}, {"as_known_at": NOW.isoformat()}):
        r = api.get(f"{STOCK}/{sid}", headers=member, params=params)
        assert r.status_code == 200
        body = r.json()
        assert body["audience"] == "member" and list(body["horizons"]) == ["5"]
        five = body["horizons"]["5"]
        assert not {"brain_latest", "brain_history", "case_memory"} & set(five)
        assert set(five["outcomes"]) == {"research_records"}
        assert all(not i["research_only"] for i in five["record_history"])
        assert all("research_config" not in i["provenance"] for i in five["record_history"])
        assert not any("Brain" in x for x in body["limitations"])
        for secret in (
            "brain_horizon",
            "0.0731913",
            "0.0752917",
            "s4_model_10",
            "s4_model_15",
            "x1-other-private",
            "4321.77",
            "x1-other",
            "sealed",
            "trial",
        ):
            assert secret not in r.text, secret


def test_a_member_asking_for_the_live_book_or_a_research_horizon_is_refused(api, db_session, models, member):
    _, sid, _ = _world(db_session, models)
    live = api.get(f"{STOCK}/{sid}", headers=member, params={"as_known_at": NOW.isoformat(), "book": "live"})
    assert live.status_code == 403 and "private" in live.json()["detail"]
    assert api.get(f"{STOCK}/{sid}", headers=member, params={"horizon": 10}).status_code == 403
    report = {"security_id": sid, "session": D3.isoformat(), "book": "live"}
    assert api.get(REPORT, headers=member, params=report).status_code == 403
