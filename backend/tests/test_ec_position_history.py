# ruff: noqa: E501, F811  (long plain-English test text; pytest fixtures imported by name)
"""E-c: one position's day-by-day history in the forward paper Journal.

Builds the synthetic stored run of the store tests (fictional P0E* stocks), marks it as a forward observation, and
checks the new owner-only read: each position of each portfolio, and per day its mark, the model's score from the
central score ledger (with that score's own model name and version), the Brain's assessment, the evidence, and the
Brain's day record. Held-back ideas never appear as positions. The forward job stays off (PAPER_FORWARD_ENABLED is
never touched); everything is read from rows the test writes."""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from swing_trade_ml.db.models.brain import BrainHorizonDecision, BrainRun
from swing_trade_ml.db.models.simulation import SimBrainDay, SimRun
from swing_trade_ml.db.models.simulation_forward import SimDecision, SimForwardRun, SimJobDay
from swing_trade_ml.services import paper_forward_positions as fp
from swing_trade_ml.services.identity import ledger
from swing_trade_ml.simulation import store
from test_p0_end_to_end import world  # noqa: F401 - fixture
from test_simulation_store import RUN, sim  # noqa: F401 - fixture

BASE = "/api/v1/paper/observatory"
OWNER = {"X-API-Key": "test-api-key"}


@pytest.fixture()
def fwd(sim, client, db_session):
    """The stored run, announced as a forward observation with every session done and complete."""
    from swing_trade_ml.main import app
    from swing_trade_ml.services.brain_observatory.db import get_readonly_db

    result = store.persist_run(db_session, RUN, sim["ledgers"], sim["rules"])
    sessions = sorted({date.fromisoformat(s) for s in __import__("test_p0_end_to_end").SESSIONS})
    db_session.add(SimForwardRun(run_key=RUN, config={"model": "synthetic_h5", "planned_sessions": 16}))
    for d in sessions:
        db_session.add(SimJobDay(run_key=RUN, session_date=d, status="complete", reason="", data={"inputs_complete": True}))
    db_session.flush()

    def _same():
        yield db_session

    app.dependency_overrides[get_readonly_db] = _same
    try:
        yield {**sim, "run_id": result.run_id, "client": client, "db": db_session, "sessions": sessions}
    finally:
        app.dependency_overrides.pop(get_readonly_db, None)


def _first(db, min_days: int = 1):
    """The first position that has at least `min_days` days of history, with its history."""
    for p in fp.positions(db, RUN)["positions"]:
        h = fp.position_history(db, RUN, p["portfolio"], p["security_id"], date.fromisoformat(p["opened_on"]))
        if len(h["days"]) >= min_days:
            return p, h
    raise AssertionError(f"no position with {min_days} days in the fictional run")


def test_every_fill_has_a_position_and_the_list_is_open_first(fwd):
    got = fp.positions(fwd["db"], RUN)["positions"]
    assert got and all(p["state"] in ("open", "finished") for p in got)
    states = [p["state"] for p in got]
    assert states == sorted(states, key=lambda s: s != "open")  # open ones come first
    fills = sum(led.fill_count for led in fwd["ledgers"].values())
    assert len(got) <= fills and {p["portfolio"] for p in got}


def test_a_positions_days_run_from_the_day_it_was_bought_to_the_day_it_was_sold(fwd):
    p, h = _first(fwd["db"])
    days = [d["date"] for d in h["days"]]
    assert days[0] == p["opened_on"] and days == sorted(days)
    if p["closed_on"]:
        assert days[-1] == p["closed_on"]
        assert any(e.startswith("sold") for e in h["days"][-1]["events"])
    assert any(e.startswith("bought") for e in h["days"][0]["events"])
    assert "Held-back ideas are not positions" in h["note"]


def test_marks_come_from_the_stored_marks(fwd):
    from sqlalchemy import text

    p, h = _first(fwd["db"])
    marked = [d for d in h["days"] if d["mark"]]
    assert marked
    row = fwd["db"].execute(
        text("select m.mark, m.qty from sim_marks m join sim_portfolios p on p.id = m.portfolio_id where p.persona_key = :k and m.security_id = :s and m.session_date = :d"),
        {"k": p["portfolio"], "s": p["security_id"], "d": date.fromisoformat(marked[0]["date"])},
    ).one()
    assert (marked[0]["mark"]["mark"], marked[0]["mark"]["qty"]) == (row.mark, row.qty)


def test_the_models_score_comes_from_the_central_ledger_with_its_own_model_version(fwd):
    db = fwd["db"]
    p, h = _first(db)
    day = date.fromisoformat(h["days"][0]["date"])
    horizon = h["horizon_days"]
    ledger.append_score(db, security_id=p["security_id"], session_date=day, source="v1_scan", score=0.61,
                        horizon_days=horizon, model_name="synthetic_h5", model_version="v9")
    ledger.append_score(db, security_id=p["security_id"], session_date=day, source="v1_scan", score=0.11,
                        horizon_days=horizon, model_name="some_other_model", model_version="v1")
    # The fixture's session is in the past but the rows are written now; the journal reads as of that day's end, so mark them written then.
    from sqlalchemy import update as _update

    from swing_trade_ml.db.models.identity import ScoreLedger

    db.execute(_update(ScoreLedger).values(scored_at=datetime(day.year, day.month, day.day, 17, 0, tzinfo=ZoneInfo("Asia/Kolkata"))))
    db.expire_all()
    h2 = fp.position_history(db, RUN, p["portfolio"], p["security_id"], date.fromisoformat(p["opened_on"]))
    line = h2["days"][0]["model"]
    assert (line["score"], line["name"], line["version"], line["source"]) == (0.61, "synthetic_h5", "v9", "score_ledger")


def test_a_day_with_no_ledger_score_says_so_never_copies_a_neighbour(fwd):
    db = fwd["db"]
    p, h = _first(db, min_days=3)
    first = date.fromisoformat(h["days"][0]["date"])
    ledger.append_score(db, security_id=p["security_id"], session_date=first, source="v1_scan", score=0.61,
                        horizon_days=h["horizon_days"], model_name="synthetic_h5", model_version="v9")
    h2 = fp.position_history(db, RUN, p["portfolio"], p["security_id"], date.fromisoformat(p["opened_on"]))
    others = [d for d in h2["days"][1:] if d["model"] is None or d["model"]["source"] != "score_ledger"]
    assert others and all(d["model"] is None or d["model"]["score"] != 0.61 for d in others)


def test_the_picks_stored_score_fills_a_day_the_ledger_lacks_and_names_the_run_model(fwd):
    db = fwd["db"]
    p, h = _first(db)
    day = date.fromisoformat(h["days"][0]["date"])
    db.add(SimDecision(run_key=RUN, session_date=day, scope="model_only", security_id=p["security_id"], symbol=p["symbol"], score=0.55))
    db.flush()
    line = fp.position_history(db, RUN, p["portfolio"], p["security_id"], date.fromisoformat(p["opened_on"]))["days"][0]["model"]
    assert line["score"] == 0.55 and line["source"] == "pick_record"


def test_the_brains_assessment_and_the_evidence_show_beside_the_model(fwd):
    db = fwd["db"]
    p, h = _first(db)
    day = date.fromisoformat(h["days"][0]["date"])
    from datetime import datetime
    from zoneinfo import ZoneInfo

    as_of = datetime(day.year, day.month, day.day, 16, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    db.add(BrainRun(id="ec-run", kind="nightly", as_of=as_of, book="paper", live=True, started_at=as_of, finished_at=as_of, status="done"))
    db.flush()
    db.add(BrainHorizonDecision(run_id="ec-run", symbol=p["symbol"], horizon_days=h["horizon_days"],
                                prediction_id=f"ec-run:idea:{p['symbol']}:{h['horizon_days']}d", state="decided",
                                state_reason="x", word="WATCH", score=0.77, policy_code="p", target_pct=0.08, stop_pct=0.04))
    db.flush()
    line = fp.position_history(db, RUN, p["portfolio"], p["security_id"], date.fromisoformat(p["opened_on"]))["days"][0]
    assert line["brain"] is not None  # the Brain's own score and word, kept apart from the model's
    assert line["brain"]["score"] == 0.77 and line["brain"]["word"] == "WATCH"
    assert line["evidence"] is not None and line["evidence"]["status"]
    assert "research_note" not in line["evidence"]  # no measured evidence here, so no past-test label


def test_the_brain_day_record_adds_the_banner_and_whether_it_approved_the_stock(fwd):
    db = fwd["db"]
    p, _h = _first(db)
    opened = date.fromisoformat(p["opened_on"])
    portfolios = fp.fv._Forward(db).t("sim_portfolios")
    pid = db.scalar(select(portfolios.c.id).where(portfolios.c.persona_key == p["portfolio"]))
    db.add(SimBrainDay(portfolio_id=pid, session_date=opened, banner="DEFENSIVE", mode_source="recorded",
                       approved=[{"security_id": p["security_id"], "symbol": p["symbol"]}], held_back=[{"security_id": 999999, "symbol": "BLOCKED"}], dropped={}))
    db.flush()
    day = fp.position_history(db, RUN, p["portfolio"], p["security_id"], opened)["days"][0]
    assert day["brain_day"] == {"banner": "DEFENSIVE", "approved_this_stock": True}
    assert "BLOCKED" not in str(fp.positions(db, RUN)) and "BLOCKED" not in str(day)  # held-back ideas stay separate


def test_the_config_model_is_split_on_the_at_sign_runs_store():
    assert fp._config_model({"model": "swing_classifier@v7"}) == {"name": "swing_classifier", "version": "v7"}
    assert fp._config_model({"model": "swing_classifier"}) == {"name": "swing_classifier", "version": None}
    assert fp._config_model({"model": "@v7"}) == {}
    assert fp._config_model({}) == {}


def test_a_run_without_the_forward_tables_reads_as_not_found_never_made_up(db_session):
    from swing_trade_ml.services.paper_observatory import NotFoundError

    with pytest.raises(NotFoundError):
        fp.positions(db_session, "no-such-run")


def test_the_routes_are_owner_only_and_get_only(fwd):
    c = fwd["client"]
    p = fp.positions(fwd["db"], RUN)["positions"][0]
    url = f"{BASE}/forward/{RUN}/positions/{p['portfolio']}/{p['security_id']}?opened_on={p['opened_on']}"
    assert c.get(f"{BASE}/forward/{RUN}/positions").status_code in (401, 403)
    assert c.get(f"{BASE}/forward/{RUN}/positions", headers=OWNER).status_code == 200
    body = c.get(url, headers=OWNER).json()
    assert body["symbol"] == p["symbol"] and body["days"]
    assert c.post(url, headers=OWNER).status_code == 405
    assert c.get(f"{BASE}/forward/{RUN}/positions/NOPE/{p['security_id']}", headers=OWNER).status_code == 404


def test_the_stored_run_is_untouched_by_reading(fwd):
    db = fwd["db"]
    before = db.scalar(select(SimRun.id).limit(1))
    _first(db)
    assert db.scalar(select(SimRun.id).limit(1)) == before


def _stored_with(fills, exits):
    return {"portfolios": [{"id": 1, "persona_key": "momentum", "policy": "p"}], "fills": fills, "exits": exits}


def _row(day, symbol, qty, sid=7):
    return {"portfolio_id": 1, "session_date": day, "symbol": symbol, "security_id": sid, "qty": qty}


def test_a_rename_in_the_middle_of_a_position_keeps_it_one_episode():
    stored = _stored_with(
        fills=[_row(date(2026, 1, 5), "OLDNAME", 10)],
        exits=[_row(date(2026, 1, 9), "NEWNAME", 10)],  # the same stock, sold under its new symbol
    )
    eps = fp._episodes(stored)
    assert len(eps) == 1
    assert eps[0]["security_id"] == 7 and eps[0]["opened_on"] == date(2026, 1, 5) and eps[0]["closed_on"] == date(2026, 1, 9)
    assert eps[0]["shares"] == 0


def test_a_buy_after_a_rename_adds_to_the_same_open_position():
    stored = _stored_with(
        fills=[_row(date(2026, 1, 5), "OLDNAME", 10), _row(date(2026, 1, 7), "NEWNAME", 5)], exits=[]
    )
    eps = fp._episodes(stored)
    assert len(eps) == 1 and eps[0]["shares"] == 15


def test_two_different_stocks_stay_two_episodes_and_a_row_with_no_id_groups_by_symbol():
    stored = _stored_with(
        fills=[_row(date(2026, 1, 5), "AAA", 1, sid=1), _row(date(2026, 1, 5), "BBB", 1, sid=2),
               _row(date(2026, 1, 6), "NOID", 1, sid=None)],
        exits=[],
    )
    assert len(fp._episodes(stored)) == 3


def test_a_day_quoting_measured_evidence_carries_the_past_test_label(fwd, monkeypatch):
    from swing_trade_ml.services import research_validity, stock_intelligence

    measured = {"status": "available", "reason": "r", "trace": None}
    monkeypatch.setattr(stock_intelligence._Evidence, "of", lambda self, model_id, horizon: measured)
    db = fwd["db"]
    p, h = _first(db)
    day = date.fromisoformat(h["days"][0]["date"])
    from datetime import datetime
    from zoneinfo import ZoneInfo

    as_of = datetime(day.year, day.month, day.day, 16, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    db.add(BrainRun(id="ec-run", kind="nightly", as_of=as_of, book="paper", live=True, started_at=as_of, finished_at=as_of, status="done"))
    db.flush()
    db.add(BrainHorizonDecision(run_id="ec-run", symbol=p["symbol"], horizon_days=h["horizon_days"],
                                prediction_id=f"ec-run:idea:{p['symbol']}:{h['horizon_days']}d", state="decided",
                                state_reason="x", word="WATCH", score=0.77, policy_code="p", target_pct=0.08, stop_pct=0.04,
                                score_evidence={"status": "available"}))
    db.flush()
    line = fp.position_history(db, RUN, p["portfolio"], p["security_id"], date.fromisoformat(p["opened_on"]))["days"][0]
    assert line["evidence"]["status"] == "available"
    assert line["evidence"]["research_status"] == "diagnostic_only"
    assert line["evidence"]["research_note"] == research_validity.PAST_TEST_NOTE
