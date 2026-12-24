# ruff: noqa: E501, F811 (plain-English test text; pytest fixtures are imported then used as arguments)
"""V2-M02-T05 F1: one stock's dated evidence as one ordered list (services/evidence_timeline.py and the owner-only
route). Fictional FICTO4* stocks, fixed clock, in the rolled-back test transaction."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import event, select, update

from swing_trade_ml.api.v1.endpoints import brain_observatory as ep
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.brain import BrainRun
from swing_trade_ml.db.models.identity import ScoreLedger
from swing_trade_ml.db.models.session import User
from swing_trade_ml.services import evidence_timeline as et
from swing_trade_ml.services import horizon_records as hr
from swing_trade_ml.services import stock_intelligence as si
from swing_trade_ml.services.brain_observatory.db import get_readonly_db
from swing_trade_ml.services.identity import ledger, writer
from test_s4_stock_intelligence import D1, D2, D3, NOW, _brain, _ficto, models  # noqa: F401

OWNER = {"X-API-Key": "test-api-key"}
URL = "/api/v1/brain/observatory/timeline"


def _at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST)


def _stamp(db, sid, record_at=(16, 0), ledger_at=(16, 30)):
    """Give the stored rows a fixed write time on their own session day (the writers stamp the real clock)."""
    for row in hr.records_for(db, sid, view="all"):
        db.execute(
            update(type(row))
            .where(type(row).id == row.id)
            .values(scored_at=_at(row.session_date, *record_at))
        )
    for row in ledger.history(db, sid, view="all"):
        db.execute(
            update(ScoreLedger)
            .where(ScoreLedger.id == row.id)
            .values(scored_at=_at(row.session_date, *ledger_at))
        )
    db.flush()


def _run(db, inst, *, run_id, book="paper", live=True, finished=None):
    """A Brain run with one 5-day assessment, finished (a run with no recorded finish is not known)."""
    finished = finished or _at(D3, 16, 45)
    _brain(db, inst, 5)
    run = db.get(BrainRun, f"s4-run-{inst.id}")
    run.book, run.live, run.finished_at = book, live, finished
    db.flush()
    return run


def _world(db, models, **kw):
    inst, sid = _ficto(db, models, **kw)
    _stamp(db, sid)
    return inst, sid


def _tl(db, sid, **kw):
    kw.setdefault("now", NOW)
    kw.setdefault("owner", True)
    return et.timeline(db, sid, **kw)


def _keys(out):
    return [(e["session_date"], e["kind"], e["horizon_days"], e["known_at"]) for e in out["events"]]


def test_the_golden_order_is_session_then_write_time_then_source(db_session, models):
    inst, sid = _world(db_session, models, horizons=(5,))
    _run(db_session, inst, run_id="x")
    out = _tl(db_session, sid)
    assert _keys(out) == [
        (D1, "research_record", 5, _at(D1, 16)),
        (D1, "score", 5, _at(D1, 16, 30)),
        (D2, "research_record", 5, _at(D2, 16)),
        (D2, "score", 5, _at(D2, 16, 30)),
        (D3, "research_record", 5, _at(D3, 16)),
        (D3, "score", 5, _at(D3, 16, 30)),
        (D3, "brain_assessment", 5, None),
    ]
    assert out == _tl(db_session, sid)
    assert out["basis"] == "today's view" and out["truncated"] is False and out["security_id"] == sid
    first = out["events"][0]
    assert set(first) == {"session_date", "known_at", "kind", "horizon_days", "source", "trace", "text"}
    assert first["source"] == "horizon_record" and first["trace"]["table"] and first["trace"]["id"]


def test_equal_times_fall_back_to_source_then_id(db_session, models):
    _, sid = _ficto(db_session, models, sessions=(D1,))
    _stamp(db_session, sid, record_at=(16, 0), ledger_at=(16, 0))
    events = _tl(db_session, sid)["events"]
    order = [(e["source"], e["trace"]["id"]) for e in events]
    assert len(order) == 6 and order == sorted(order)


def test_the_truncated_flag_is_passed_through(db_session, models, monkeypatch):
    _, sid = _world(db_session, models, horizons=(5,))
    monkeypatch.setattr(si, "MAX_LIST_ITEMS", 1)
    out = _tl(db_session, sid)
    assert out["truncated"] is True and [e["session_date"] for e in out["events"]] == [D3, D3]


def test_a_renamed_stock_keeps_one_id_and_says_when_it_was_renamed(db_session, models):
    inst, sid = _world(db_session, models, horizons=(5,))
    old = inst.tradingsymbol
    writer.set_symbol(db_session, sid, f"{old}NEW", D2)
    db_session.flush()
    out = _tl(db_session, sid)
    assert out["security_id"] == sid and out["symbol"] == f"{old}NEW"
    renames = [e for e in out["events"] if e["kind"] == "renamed"]
    assert [(e["session_date"], e["known_at"], e["horizon_days"]) for e in renames] == [(D2, None, None)]
    assert renames[0]["trace"]["from"] == old and renames[0]["trace"]["to"] == f"{old}NEW"
    assert old in renames[0]["text"] and "time written: not in this read" in renames[0]["text"]
    assert {e["session_date"] for e in out["events"] if e["kind"] == "score"} == {D1, D2, D3}
    before = _tl(db_session, sid, as_known_at=_at(D1, 17))
    assert not [e for e in before["events"] if e["kind"] == "renamed"]
    asked_further = _tl(
        db_session, sid, as_known_at=_at(D1, 17), until=D3
    )  # `until` never reaches past the cutoff
    assert not [e for e in asked_further["events"] if e["kind"] == "renamed"]


def test_the_cutoff_hides_what_was_written_or_run_later(db_session, models):
    inst, sid = _world(db_session, models, horizons=(5,))
    _run(db_session, inst, run_id="x")
    before = _tl(db_session, sid, as_known_at=_at(D2, 16, 15))
    assert _keys(before)[-1] == (D2, "research_record", 5, _at(D2, 16))
    assert len(before["events"]) == 3 and before["basis"] == f"as known at {_at(D2, 16, 15).isoformat()}"
    at = _tl(db_session, sid, as_known_at=_at(D2, 16, 30))
    assert len(at["events"]) == 4
    assert "brain_assessment" not in [
        e["kind"] for e in _tl(db_session, sid, as_known_at=_at(D3, 16, 40))["events"]
    ]
    assert "brain_assessment" in [e["kind"] for e in _tl(db_session, sid, as_known_at=NOW)["events"]]
    with pytest.raises(ValueError):
        _tl(db_session, sid, as_known_at=datetime(2026, 11, 18, 17, 0))


def test_a_score_correction_is_listed_only_with_a_cutoff(db_session, models):
    _, sid = _world(db_session, models, sessions=(D1,), horizons=(5,))
    first = ledger.history(db_session, sid)[0]
    second = ledger.append_score(
        db_session, security_id=sid, session_date=D1, source="v1_scan", score=0.91, horizon_days=5,
        model_name=first.model_name, model_version=first.model_version,
    )  # fmt: skip
    db_session.execute(
        update(ScoreLedger).where(ScoreLedger.id == second.row_id).values(scored_at=_at(D2, 9))
    )
    db_session.flush()

    def scores(**kw):
        return [
            (e["kind"], e["trace"]["id"])
            for e in _tl(db_session, sid, **kw)["events"]
            if e["source"] == "score_ledger"
        ]

    assert scores() == [("score", second.row_id)]  # today's view: the newest revision, no correction events
    assert scores(as_known_at=_at(D1, 18)) == [("score", first.id)]
    assert scores(as_known_at=NOW) == [("score", first.id), ("score_corrected", second.row_id)]


def test_only_the_asked_book_s_live_nightly_runs_are_read(db_session, models):
    inst, sid = _world(db_session, models, horizons=(5,))
    run = _run(db_session, inst, run_id="x", book="live")

    def brain(**kw):
        return [e for e in _tl(db_session, sid, **kw)["events"] if e["kind"] == "brain_assessment"]

    assert brain() == [] and brain(as_known_at=NOW) == []
    assert len(brain(book="live")) == 1
    run.book, run.live = "paper", False  # a replay of the paper book is not a live nightly run
    db_session.flush()
    assert brain() == []


def test_a_member_gets_no_research_brain_or_10d_15d_events(db_session, models):
    inst, sid = _world(db_session, models)
    _run(db_session, inst, run_id="x")
    out = _tl(db_session, sid, owner=False, as_known_at=NOW)
    assert out["audience"] == "member" and out["events"]
    assert {e["horizon_days"] for e in out["events"]} == {5}
    assert "brain_assessment" not in {e["kind"] for e in out["events"]}
    assert not any("TRADE" in e["text"] or "research_config" in e["trace"] for e in out["events"])


def test_no_rows_is_an_empty_list_and_an_unknown_stock_is_none(db_session, models):
    _, sid = _ficto(db_session, models, sessions=(), bars=False)
    out = _tl(db_session, sid)
    assert out["events"] == [] and out["basis"] == "today's view" and out["window"]["until"] == D3
    assert _tl(db_session, 2**31 - 1) is None


def test_a_row_with_no_stored_time_says_so_instead_of_guessing(db_session, models):
    inst, sid = _world(db_session, models, sessions=(D3,), horizons=(5,))
    _run(db_session, inst, run_id="x")
    brain = _tl(db_session, sid)["events"][-1]
    assert brain["kind"] == "brain_assessment" and brain["known_at"] is None
    assert "time written: not in this read" in brain["text"]
    assert brain["trace"]["run_id"] == f"s4-run-{inst.id}"


def _spy(db, call):
    statements: list[str] = []

    def spy(conn, cursor, statement, *a):
        statements.append(statement.lstrip().upper())

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", spy)
    try:
        result = call()
    finally:
        event.remove(engine, "before_cursor_execute", spy)
    return result, statements


def test_it_only_reads(db_session, models):
    inst, sid = _world(db_session, models)
    _run(db_session, inst, run_id="x")
    out, statements = _spy(db_session, lambda: _tl(db_session, sid, as_known_at=NOW))
    assert out["events"] and statements
    assert not [
        s[:60]
        for s in statements
        if not s.startswith(("SELECT", "WITH", "SAVEPOINT", "RELEASE SAVEPOINT", "ROLLBACK TO SAVEPOINT"))
    ]
    assert not db_session.new and not db_session.dirty
    assert db_session.scalars(select(ScoreLedger.id).where(ScoreLedger.security_id == sid)).all()


# ------------------------------------------------------------------------------------------------ route


@pytest.fixture()
def api(client, db_session, monkeypatch):
    from swing_trade_ml.main import app

    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    app.dependency_overrides[get_readonly_db] = lambda: db_session
    app.dependency_overrides[ep.get_now] = lambda: NOW
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_readonly_db, None)
        app.dependency_overrides.pop(ep.get_now, None)


def test_the_owner_gets_the_service_answer(api, db_session, models):
    inst, sid = _world(db_session, models)
    _run(db_session, inst, run_id="x")
    r = api.get(URL, params={"security_id": sid, "as_known_at": NOW.isoformat()}, headers=OWNER)
    assert r.status_code == 200, r.text
    body = r.json()
    expected = _tl(db_session, sid, as_known_at=NOW)
    assert body.pop("redacted_fields") == []
    assert set(body) == set(expected)
    assert [(e["kind"], e["trace"]["id"]) for e in body["events"]] == [
        (e["kind"], e["trace"]["id"]) for e in expected["events"]
    ]
    assert (
        body["basis"] == expected["basis"]
        and body["events"][0]["known_at"] == expected["events"][0]["known_at"].isoformat()
    )


def test_the_route_refuses_members_and_anyone_without_the_book(api, db_session, models):
    _, sid = _world(db_session, models)
    user = User(username="tl-guest", hashed_password="x", is_active=True, is_superuser=False, plan="free")
    db_session.add(user)
    db_session.flush()
    guest = {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id})}"}
    assert api.get(URL, params={"security_id": sid}, headers=guest).status_code == 403
    assert api.get(URL, params={"security_id": sid}).status_code in (401, 403)
    assert api.get(URL, params={"security_id": sid, "book": "live"}, headers=OWNER).status_code == 403
    assert api.get(URL, params={"security_id": 2**31 - 1}, headers=OWNER).status_code == 404


@pytest.mark.parametrize(
    "bad",
    [
        {"as_known_at": "2026-11-18T17:00:00"},  # no time zone
        {"as_known_at": "2999-01-01T00:00:00+00:00"},  # the future
        {"as_known_at": (NOW + timedelta(minutes=1)).isoformat()},
        {"as_known_at": "0001-01-01T00:00:00+05:30"},
        {"security_id": "0"},
        {"security_id": str(2**31)},
        {"since": "1999-12-31"},
        {"until": "1999-12-31"},
        {"until": "9999-12-31"},
        {"since": "not-a-date"},
        {"since": "2026-11-18", "until": "2026-11-17"},
        {"since": "2025-01-01"},  # wider than the history window
        {"book": "Paper;drop"},
    ],
)
def test_bad_input_is_422(api, db_session, models, bad):
    _, sid = _world(db_session, models)
    assert api.get(URL, params={"security_id": sid, **bad}, headers=OWNER).status_code == 422


def test_the_route_is_get_only_and_owner_gated():
    paths = {r.path: r for r in ep.router.routes}
    assert paths["/brain/observatory/timeline"].methods == {"GET"}
    assert ep.require_owner in [d.dependency for d in ep.router.dependencies]


def test_a_member_never_gets_a_brain_score_with_or_without_a_cutoff(db_session, models):
    _, sid = _world(db_session, models, sessions=(D1,), horizons=(5,))
    brain = ledger.append_score(db_session, security_id=sid, session_date=D1, source="brain", score=0.33, horizon_days=5)
    db_session.execute(update(ScoreLedger).where(ScoreLedger.id == brain.row_id).values(scored_at=_at(D1, 16, 45)))
    db_session.flush()

    def ids(**kw):
        return {e["trace"]["id"] for e in _tl(db_session, sid, **kw)["events"] if e["source"] == "score_ledger"}

    for cutoff in (None, NOW):
        assert brain.row_id in ids(as_known_at=cutoff)
        assert brain.row_id not in ids(as_known_at=cutoff, owner=False)
        assert ids(as_known_at=cutoff, owner=False)  # the member still sees the scan's score


def test_with_a_cutoff_truncation_counts_only_the_rows_the_reader_may_see(db_session, models, monkeypatch):
    _, sid = _world(db_session, models, sessions=(D1,), horizons=(5,))
    first = ledger.history(db_session, sid)[0]
    brain = ledger.append_score(db_session, security_id=sid, session_date=D1, source="brain", score=0.33, horizon_days=5)
    db_session.execute(update(ScoreLedger).where(ScoreLedger.id == brain.row_id).values(scored_at=_at(D1, 16, 45)))
    db_session.flush()
    monkeypatch.setattr(si, "MAX_LIST_ITEMS", 1)

    member = _tl(db_session, sid, as_known_at=NOW, owner=False)  # one row it may see: nothing was cut
    assert member["truncated"] is False
    assert [e["trace"]["id"] for e in member["events"] if e["source"] == "score_ledger"] == [first.id]

    second = ledger.append_score(
        db_session, security_id=sid, session_date=D1, source="v1_scan", score=0.91, horizon_days=5,
        model_name=first.model_name, model_version=first.model_version,
    )  # fmt: skip
    db_session.execute(update(ScoreLedger).where(ScoreLedger.id == second.row_id).values(scored_at=_at(D2, 9)))
    db_session.flush()

    member = _tl(db_session, sid, as_known_at=NOW, owner=False)  # two revisions, room for one
    assert member["truncated"] is True
    assert [e["trace"]["id"] for e in member["events"] if e["source"] == "score_ledger"] == [second.row_id]
