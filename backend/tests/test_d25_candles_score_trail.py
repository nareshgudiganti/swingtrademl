"""D25 (owner-approved): plans with TradeMind may read historical price candles and the model's score trail.

/brain/score-trail (the Brain's own scores) stays owner-only. A member never gets an internal threshold.
Fictional stock only."""

from __future__ import annotations

from datetime import UTC, date, datetime

from identity_fixtures import instrument
from swing_trade_ml.db.models.market import Candle
from swing_trade_ml.services.identity import ledger, writer
from test_tenant_isolation import make_user

CANDLES = "/api/v1/market-data/candles/D25STK?interval=day&limit=5"
TRAIL = "/api/v1/ml/score-trail/D25STK"
BRAIN_TRAIL = "/api/v1/brain/score-trail/D25STK"


def _world(db):
    inst = instrument(db, "D25STK", name="Fixture D25 Ltd", token=925_001)
    for i, d in enumerate(
        (date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 4)), start=1
    ):  # 3 Dec is a gap
        db.add(
            Candle(
                instrument_id=inst.id,
                interval="day",
                ts=datetime(d.year, d.month, d.day, tzinfo=UTC),
                open=10.0 + i,
                high=12.0 + i,
                low=9.0 + i,
                close=11.0 + i,
                volume=1000 * i,
            )
        )
    db.flush()
    sid = writer.ensure_for_instrument(db, inst)
    for d, score in ((date(2026, 12, 1), 0.61), (date(2026, 12, 4), 0.72)):  # no row for 2 and 3 Dec
        ledger.append_score(db, security_id=sid, session_date=d, source="v1_scan", score=score)
    db.flush()
    return sid


def test_a_trademind_member_reads_candles_and_the_score_trail_with_no_restricted_fields(client, db_session):
    sid = _world(db_session)
    _, member = make_user(db_session, "d25-pro", plan="pro")
    candles = client.get(CANDLES, headers=member)
    assert candles.status_code == 200, candles.text
    rows = candles.json()
    assert len(rows) == 3 and all(r["security_id"] == sid for r in rows)
    assert [r["ts"][:10] for r in rows] == [
        "2026-12-01",
        "2026-12-02",
        "2026-12-04",
    ]  # oldest first, no filled day

    trail = client.get(TRAIL, headers=member)
    assert trail.status_code == 200, trail.text
    body = trail.json()
    assert body["security_id"] == sid and body["status"] == "ok" and body["last_date"] == "2026-12-04"
    assert [p["date"] for p in body["score_trail"]] == [
        "2026-12-01",
        "2026-12-04",
    ]  # missing days are gaps, never 0
    assert "exit_confidence" not in body  # an internal threshold: not for members


def test_a_plan_without_trademind_and_the_brains_own_trail_stay_closed_to_members(client, db_session):
    _world(db_session)
    _, free = make_user(db_session, "d25-free", plan="free")
    _, pro = make_user(db_session, "d25-pro2", plan="pro")
    for url in (CANDLES, TRAIL):
        assert client.get(url, headers=free).status_code == 403
    assert client.get(BRAIN_TRAIL, headers=pro).status_code == 403  # the Brain's scores stay owner-only


def test_the_owner_still_gets_everything_including_the_threshold(client, db_session):
    sid = _world(db_session)
    _, owner = make_user(db_session, "d25-owner", role="owner")
    assert client.get(CANDLES, headers=owner).status_code == 200
    body = client.get(TRAIL, headers=owner).json()
    assert body["security_id"] == sid and "exit_confidence" in body
    assert client.get(BRAIN_TRAIL, headers=owner).status_code not in (401, 403)  # the owner is let through


def test_a_stock_with_no_scores_says_unavailable_not_zero(client, db_session):
    writer.ensure_for_instrument(
        db_session, instrument(db_session, "D25NOSC", name="Fixture D25 No Score Ltd", token=925_002)
    )
    _, member = make_user(db_session, "d25-pro3", plan="pro")
    body = client.get("/api/v1/ml/score-trail/D25NOSC", headers=member).json()
    assert body["status"] == "unavailable" and body["score_trail"] == [] and body["last_score"] is None
