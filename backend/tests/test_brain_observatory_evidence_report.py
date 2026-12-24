# ruff: noqa: E501, F811 (plain-English test text; pytest fixtures are imported then used as arguments)
"""V2-M02-T04 D2: the owner-only evidence report route. It returns score_consistency.evidence_report as is:
nothing added, inferred or repaired. Fictional FICTO4* stocks, in the rolled-back test transaction."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime

import pytest
from sqlalchemy import delete, event

from swing_trade_ml.api.v1.endpoints import brain_observatory as ep
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.market import WatchlistSnapshot
from swing_trade_ml.db.models.session import User
from swing_trade_ml.services import score_consistency as sc
from swing_trade_ml.services.brain_observatory.db import get_readonly_db
from test_evidence_report import _world, models  # noqa: F401 — fixtures and helper
from test_s4_stock_intelligence import D3, NOW

OWNER = {"X-API-Key": "test-api-key"}
URL = "/api/v1/brain/observatory/evidence-report"


@pytest.fixture()
def api(client, db_session):
    """The route reads through its own read-only session; here that is the test transaction."""
    from swing_trade_ml.main import app

    app.dependency_overrides[get_readonly_db] = lambda: db_session
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_readonly_db, None)


def _q(sid, **kw):
    params = {
        "security_id": sid,
        "session": D3.isoformat(),
        "horizon_days": 5,
        "as_known_at": NOW.isoformat(),
    }
    params.update(kw)
    return {k: v for k, v in params.items() if v is not None}


def test_owner_gets_the_service_report_unchanged(api, db_session, models):
    _, sid, _ = _world(db_session, models)
    r = api.get(URL, params=_q(sid), headers=OWNER)
    assert r.status_code == 200
    body = r.json()
    expected = sc.evidence_report(db_session, sid, D3, 5, as_known_at=NOW)
    assert body.pop("redacted_fields") == []
    assert set(body) == {
        "security_id", "session_date", "horizon_days", "as_known_at", "basis", "sources", "contradictions", "skipped_comparisons",
    }  # fmt: skip
    assert [s["source"] for s in body["sources"]] == [s.source for s in expected.sources]
    assert [s["state"] for s in body["sources"]] == [s.state for s in expected.sources]
    assert {s["state"] for s in body["sources"]} == {"present"}
    assert body["basis"] == expected.basis and body["as_known_at"] == expected.as_known_at.isoformat()
    assert set(body["sources"][0]) == {"source", "state", "as_of", "detail", "trace"}
    assert body["sources"][0]["trace"][0]["table"] == "score_ledger"
    assert body["skipped_comparisons"] == list(expected.skipped_comparisons)
    assert [c["kind"] for c in body["contradictions"]] == [m.kind for m in expected.contradictions]
    assert body["contradictions"] == [
        {k: (v if not isinstance(v, datetime) else v.isoformat()) for k, v in asdict(m).items()}
        for m in expected.contradictions
    ]


def test_a_missing_source_stays_missing_with_no_invented_value(api, db_session, models):
    _, sid, _ = _world(db_session, models)
    db_session.execute(delete(WatchlistSnapshot))
    db_session.flush()
    body = api.get(URL, params=_q(sid), headers=OWNER).json()
    snap = next(s for s in body["sources"] if s["source"] == "watchlist_snapshot")
    assert snap["state"] == "missing" and snap["trace"] == [] and snap["as_of"] is None


def test_without_a_cutoff_it_is_todays_view(api, db_session, models):
    _, sid, _ = _world(db_session, models)
    body = api.get(URL, params=_q(sid, as_known_at=None), headers=OWNER).json()
    assert body["as_known_at"] is None and "today's view" in body["basis"]


def test_member_and_anonymous_are_refused(api, db_session, models):
    _, sid, _ = _world(db_session, models)
    user = User(username="evr-guest", hashed_password="x", is_active=True, is_superuser=False, plan="free")
    db_session.add(user)
    db_session.flush()
    guest = {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id})}"}
    assert api.get(URL, params=_q(sid), headers=guest).status_code == 403
    assert api.get(URL, params=_q(sid)).status_code in (401, 403)


def test_the_shared_api_key_cannot_read_another_book(api, db_session, models):
    _, sid, _ = _world(db_session, models)
    assert api.get(URL, params=_q(sid, book="paper"), headers=OWNER).status_code == 200
    assert api.get(URL, params=_q(sid, book="live"), headers=OWNER).status_code == 403


@pytest.mark.parametrize(
    "bad",
    [
        {"as_known_at": "2026-11-18T17:00:00"},  # no time zone
        {"as_known_at": "2999-01-01T00:00:00+00:00"},  # the future
        {"session": "2026-13-45"},
        {"session": "not-a-date"},
        {"security_id": "0"},
        {"horizon_days": "0"},
        {"horizon_days": "7"},  # not one of the 5, 10 or 15 session lines
        {"book": "Paper;drop"},
        {"session": "0001-01-01"},
        {"session": "1999-12-31"},
        {"session": "9999-12-31"},
        {"as_known_at": "0001-01-01T00:00:00+05:30"},
        {"security_id": str(10**30)},
        {"security_id": str(2**31)},
    ],
)
def test_bad_input_is_422(api, db_session, models, bad):
    _, sid, _ = _world(db_session, models)
    assert api.get(URL, params={**_q(sid), **bad}, headers=OWNER).status_code == 422


def test_the_largest_allowed_id_is_an_unknown_stock_not_an_error(api, db_session, models):
    _world(db_session, models)
    r = api.get(URL, params=_q(2**31 - 1), headers=OWNER)
    assert r.status_code == 200
    assert "present" not in {s["state"] for s in r.json()["sources"]}


def test_it_only_reads(api, db_session, models):
    _, sid, _ = _world(db_session, models)
    statements: list[str] = []

    def spy(conn, cursor, statement, *a):
        statements.append(statement.lstrip().upper())

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", spy)
    try:
        assert api.get(URL, params=_q(sid), headers=OWNER).status_code == 200
    finally:
        event.remove(engine, "before_cursor_execute", spy)
    writes = [
        s[:60]
        for s in statements
        if not s.startswith(("SELECT", "WITH", "SAVEPOINT", "RELEASE SAVEPOINT", "ROLLBACK TO SAVEPOINT"))
    ]
    assert statements and not writes, writes


def test_the_route_is_get_only_and_owner_gated():
    paths = {r.path: r for r in ep.router.routes}
    assert paths["/brain/observatory/evidence-report"].methods == {"GET"}
    assert ep.require_owner in [d.dependency for d in ep.router.dependencies]
