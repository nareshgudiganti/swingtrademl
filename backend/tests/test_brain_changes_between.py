"""V2-M02-T03 C1: compare the stored live nightly brain runs of any two past days.

Read only and never recomputed: both sides are stored rows. A day without a finished live nightly run
gives a fixed note and no rows; the nearest day is never used instead. Owner only (safe default)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.encoders import jsonable_encoder
from sqlalchemy import event

from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.session import User
from swing_trade_ml.services import brain_changes
from swing_trade_ml.services.plans import set_plans_enabled

HEADERS = {"X-API-Key": "test-api-key"}
BOOK = "paper"
GOLDEN = Path(__file__).parent / "fixtures" / "brain_changes_between_golden.json"

# Past trading days (Tue, Wed, Thu, 8-10 Mar 2011), far from any real run. 15:50 IST = 10:20 UTC.
D1, D2, D3 = date(2011, 3, 8), date(2011, 3, 9), date(2011, 3, 10)
SAT = date(2011, 3, 12)


def _at(day: date, hour: int = 10, minute: int = 20) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC)


def _run(db, rid, as_of, *, kind="nightly", live=True, status="done", book=BOOK, started=None):
    run = BrainRun(
        id=f"c1-{rid}",
        kind=kind,
        as_of=as_of,
        book=book,
        live=live,
        status=status,
        started_at=started or as_of,
        banner_mode="NORMAL",
    )
    db.add(run)
    db.flush()
    return run


def _idea(db, run, symbol, word, confidence=None, *, kind="idea", source="model", **kw):
    db.add(
        BrainDecision(
            run_id=run.id,
            symbol=symbol,
            kind=kind,
            word=word,
            reasons=kw.pop("reasons", [f"{symbol} reason"]),
            confidence=confidence,
            score_source=source if confidence is not None else None,
            **kw,
        )
    )
    db.flush()


@pytest.fixture()
def three_days(db_session):
    one = _run(db_session, "d1", _at(D1))
    _idea(db_session, one, "AAA", "WAIT", 0.40, reasons=["Model score 40% is below the buy level 55%."])
    _idea(db_session, one, "BBB", "TRADE", 0.70)
    _idea(db_session, one, "CCC", "WATCH", 0.60)
    _idea(db_session, one, "DDD", "WAIT", 0.50)
    two = _run(db_session, "d2", _at(D2))
    _idea(db_session, two, "AAA", "AVOID", 0.05)
    _idea(db_session, two, "ZZZ", "TRADE", 0.99)
    three = _run(db_session, "d3", _at(D3))
    _idea(db_session, three, "AAA", "TRADE", 0.72)
    _idea(db_session, three, "BBB", "WATCH", 0.65, downgraded_from="TRADE", downgrade_reason="risk said no")
    _idea(db_session, three, "CCC", "WATCH", 0.30)
    _idea(db_session, three, "EEE", "WAIT", 0.10)
    _idea(db_session, three, "DDD", "HOLD", kind="holding")
    return one, two, three


def _golden_view(out: dict) -> dict:
    return json.loads(json.dumps(jsonable_encoder(out), sort_keys=True))


# 1. Golden historical evidence -------------------------------------------------------------------


def test_days_one_and_three_match_the_stored_golden_and_ignore_day_two(db_session, three_days):
    _one, two, _three = three_days
    out = _golden_view(brain_changes.changes_between(db_session, D1, D3, book=BOOK))
    assert out == json.loads(GOLDEN.read_text())
    # Day 2 plays no part: change it completely and the answer is the same.
    db_session.query(BrainDecision).filter(BrainDecision.run_id == two.id).update(
        {"word": "TRADE", "confidence": 0.9}
    )
    _idea(db_session, two, "EEE", "TRADE", 0.95)
    assert _golden_view(brain_changes.changes_between(db_session, D1, D3, book=BOOK)) == out


def test_rows_compare_the_two_days_stock_by_stock(db_session, three_days):
    one, _two, three = three_days
    out = brain_changes.changes_between(db_session, D1, D3, book=BOOK)
    assert out["comparable"] is True and out["note"] is None and out["missing_days"] == []
    assert (out["from_day"], out["to_day"]) == ("2011-03-08", "2011-03-10")
    assert out["previous"]["run_id"] == one.id and out["current"]["run_id"] == three.id
    rows = {r["symbol"]: r for r in out["ideas"]}
    assert set(rows) == {"AAA", "BBB", "CCC", "DDD", "EEE"}  # ZZZ (day 2 only) never appears
    assert (rows["AAA"]["before"]["word"], rows["AAA"]["now"]["word"]) == ("WAIT", "TRADE")
    assert (rows["CCC"]["before"]["rank"], rows["CCC"]["now"]["rank"]) == (2, 3)
    assert rows["BBB"]["now"]["downgraded_from"] == "TRADE"


# 2. Missing data: the note, no rows, never the nearest day ---------------------------------------


@pytest.mark.parametrize(
    "spoil",
    [
        "none",  # no run at all that day
        "failed",
        "superseded",
        "replay",
        "why",
        "intraday",
        "other_book",
    ],
)
def test_a_day_without_a_finished_live_nightly_run_gets_the_note_and_no_rows(db_session, spoil):
    one = _run(db_session, "d1", _at(D1))
    _idea(db_session, one, "AAA", "WAIT", 0.4)
    # The nearest day (D2) has a perfectly good run: it must never stand in for D3.
    two = _run(db_session, "d2", _at(D2))
    _idea(db_session, two, "AAA", "TRADE", 0.8)
    if spoil != "none":
        kw = {
            "failed": {"status": "failed"},
            "superseded": {"status": "superseded"},
            "replay": {"live": False},
            "why": {"kind": "why"},
            "intraday": {"kind": "intraday"},
            "other_book": {"book": "c1other"},
        }[spoil]
        bad = _run(db_session, f"d3-{spoil}", _at(D3), **kw)
        _idea(db_session, bad, "AAA", "TRADE", 0.9)
    out = brain_changes.changes_between(db_session, D1, D3, book=BOOK)
    assert out["comparable"] is False
    assert out["ideas"] == []
    assert out["current"] is None
    assert out["missing_days"] == ["2011-03-10"]
    assert out["note"] == brain_changes.no_run_on(["2011-03-10"])
    assert two.id not in str(out)


def test_a_weekend_day_gets_the_note(db_session, three_days):
    out = brain_changes.changes_between(db_session, D1, SAT, book=BOOK)
    assert out["comparable"] is False and out["ideas"] == [] and out["missing_days"] == ["2011-03-12"]


def test_both_days_missing_are_both_named(db_session):
    out = brain_changes.changes_between(db_session, D1, D3, book=BOOK)
    assert out["missing_days"] == ["2011-03-08", "2011-03-10"]
    assert "2011-03-08" in out["note"] and "2011-03-10" in out["note"]
    assert out["previous"] is None and out["current"] is None


def test_the_latest_finished_nightly_run_of_a_day_is_used(db_session):
    """Same rule as strategies/brain.py::todays_run (and the stored "why" of a past day)."""
    _run(db_session, "d1", _at(D1))
    _run(db_session, "d3-early", _at(D3, 9), started=_at(D3, 9))
    late = _run(db_session, "d3-late", _at(D3, 11), started=_at(D3, 11))
    out = brain_changes.changes_between(db_session, D1, D3, book=BOOK)
    assert out["current"]["run_id"] == late.id


# 3. A stock on one side only ---------------------------------------------------------------------


def test_a_stock_on_one_side_only_has_the_other_side_null(db_session, three_days):
    rows = {r["symbol"]: r for r in brain_changes.changes_between(db_session, D1, D3, book=BOOK)["ideas"]}
    assert rows["EEE"]["before"] is None and rows["EEE"]["now"]["word"] == "WAIT"
    assert rows["DDD"]["now"] is None and rows["DDD"]["held_now"] is True  # held, not dropped


# 4. The order of the days is not assumed ---------------------------------------------------------


@pytest.mark.parametrize(
    ("day_from", "day_to", "today", "words"),
    [
        (D3, D1, date(2026, 1, 1), "before"),
        (D1, D1, date(2026, 1, 1), "before"),
        (D1, D3, D2, "not happened"),
        (D1, D1 + timedelta(days=93), date(2026, 1, 1), "92 days"),
    ],
)
def test_a_bad_pair_of_days_is_refused_in_a_plain_sentence(day_from, day_to, today, words):
    problem = brain_changes.span_problem(day_from, day_to, today)
    assert problem is not None and words in problem


def test_a_good_pair_of_days_passes(three_days):
    assert brain_changes.span_problem(D1, D3, date(2026, 1, 1)) is None
    assert brain_changes.span_problem(D1, D1 + timedelta(days=92), date(2026, 1, 1)) is None
    assert brain_changes.span_problem(D1, D3, D3) is None  # today itself may be compared once stored


# 5. Owner and member ----------------------------------------------------------------------------


def test_the_member_view_differs_only_by_the_scrubbed_fields(db_session, three_days):
    owner = brain_changes.changes_between(db_session, D1, D3, book=BOOK, owner=True)
    member = brain_changes.changes_between(db_session, D1, D3, book=BOOK, owner=False)
    assert [r["symbol"] for r in owner["ideas"]] == [r["symbol"] for r in member["ideas"]]
    assert all(r["held_now"] is False for r in member["ideas"])
    for key in ("comparable", "note", "from_day", "to_day", "missing_days", "current", "previous"):
        assert owner[key] == member[key]
    member_rows = {r["symbol"]: r for r in member["ideas"]}
    assert member_rows["BBB"]["now"]["overrule_reason"] is None


# 6. Never a result -------------------------------------------------------------------------------


def test_never_includes_results_of_ideas(db_session, three_days):
    one, _two, three = three_days
    for run in (one, three):
        db_session.query(BrainDecision).filter(BrainDecision.run_id == run.id).update(
            {
                "outcome": "target",
                "outcome_return": 0.0812,
                "outcome_days": 4,
                "max_up": 0.0913,
                "max_down": -0.0111,
            }
        )
    text = str(brain_changes.changes_between(db_session, D1, D3, book=BOOK))
    for word in ("outcome", "max_up", "max_down", "resolved_on", "0.0812", "0.0913", "confidence"):
        assert word not in text


# 7. Read only, nothing recomputed ----------------------------------------------------------------


def test_reading_writes_nothing_and_never_runs_the_brain(db_session, three_days, monkeypatch):
    from swing_trade_ml.brain import service

    def boom(*a, **k):
        raise AssertionError("the brain must not run for a stored comparison")

    monkeypatch.setattr(service, "run_brain", boom)
    statements: list[str] = []

    def spy(conn, cursor, statement, *args):
        statements.append(statement.lstrip().split()[0].upper())

    engine = db_session.get_bind().engine
    event.listen(engine, "before_cursor_execute", spy)
    try:
        brain_changes.changes_between(db_session, D1, D3, book=BOOK)
    finally:
        event.remove(engine, "before_cursor_execute", spy)
    assert statements and set(statements) <= {"SELECT"}


# 8. IST day ---------------------------------------------------------------------------------------


def test_a_run_started_late_utc_belongs_to_the_next_ist_day(db_session):
    _run(db_session, "d1", _at(D1))
    # 23:50 UTC on 9 Mar = 05:20 IST on 10 Mar.
    late = _run(db_session, "late", datetime(2011, 3, 9, 23, 50, tzinfo=UTC))
    assert brain_changes.changes_between(db_session, D1, D3, book=BOOK)["current"]["run_id"] == late.id
    assert brain_changes.changes_between(db_session, D1, D2, book=BOOK)["comparable"] is False


# API -----------------------------------------------------------------------------------------------


def _url(**params) -> str:
    query = "&".join(f"{k}={v}" for k, v in params.items())
    return f"/api/v1/brain/changes?{query}"


def test_api_compares_two_chosen_days(client, three_days):
    one, _two, three = three_days
    resp = client.get(_url(**{"from": D1, "to": D3}), headers=HEADERS)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["comparable"] is True
    assert (body["previous"]["run_id"], body["current"]["run_id"]) == (one.id, three.id)
    assert "explain" not in body


def test_api_explain_adds_each_days_stored_why(client, three_days):
    one, _two, three = three_days
    body = client.get(_url(**{"from": D1, "to": D3, "explain": "AAA"}), headers=HEADERS).json()
    assert body["explain"]["symbol"] == "AAA"
    assert body["explain"]["previous"]["run_id"] == one.id
    assert body["explain"]["current"]["run_id"] == three.id
    assert body["explain"]["previous"]["nightly"]["word"] == "WAIT"
    assert body["explain"]["current"]["nightly"]["word"] == "TRADE"


def test_api_explain_on_a_missing_day_says_so(client, three_days):
    body = client.get(_url(**{"from": D1, "to": SAT, "explain": "AAA"}), headers=HEADERS).json()
    assert body["comparable"] is False
    assert body["explain"]["current"]["run_id"] is None
    assert "no stored brain run" in body["explain"]["current"]["note"]


@pytest.mark.parametrize(
    "params",
    [
        {"from": D3, "to": D1},  # wrong order
        {"from": D1},  # only one day
        {"to": D3},
        {"explain": "AAA"},  # explain needs two days
        {"from": D1, "to": D3, "run_id": "c1-d3"},  # a run or two days, not both
        {"from": D1, "to": D1 + timedelta(days=93)},
        {"from": D1, "to": date(2099, 1, 1)},
    ],
)
def test_api_refuses_a_bad_request_in_a_plain_sentence(client, three_days, params):
    resp = client.get(_url(**params), headers=HEADERS)
    assert resp.status_code == 422
    assert isinstance(resp.json()["detail"], str)


def test_api_two_chosen_days_are_owner_only(client, db_session, three_days):
    set_plans_enabled(db_session, True)
    u = User(username="c1pro", hashed_password="x", is_active=True, is_superuser=False, plan="pro")
    db_session.add(u)
    db_session.flush()
    member = {"Authorization": f"Bearer {create_access_token(u.username, {'uid': u.id})}"}
    assert client.get(_url(**{"from": D1, "to": D3}), headers=member).status_code == 403
    # The everyday "since yesterday" view stays as it was for members.
    assert client.get("/api/v1/brain/changes", headers=member).status_code == 200
    assert client.get(_url(**{"from": D1, "to": D3})).status_code == 401


def test_api_explain_passes_the_clean_symbol_on(client, three_days, monkeypatch):
    from swing_trade_ml.api.v1.endpoints import brain_changes as endpoint

    asked = []
    real = endpoint._why_stored
    monkeypatch.setattr(endpoint, "_why_stored", lambda db, s, *a: asked.append(s) or real(db, s, *a))
    body = client.get(_url(**{"from": D1, "to": D3, "explain": "  aaa "}), headers=HEADERS).json()
    assert asked == ["AAA", "AAA"] and body["explain"]["symbol"] == "AAA"
