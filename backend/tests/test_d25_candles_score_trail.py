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


def test_a_tester_gets_the_threshold_but_a_member_does_not(client, db_session):
    _world(db_session)
    _, tester = make_user(db_session, "d25-tester", role="tester")
    _, member = make_user(db_session, "d25-pro4", plan="pro")
    t = client.get(TRAIL, headers=tester)
    assert t.status_code == 200, t.text
    assert "exit_confidence" in t.json()  # narrowing the owner-or-tester check must fail here
    assert "exit_confidence" not in client.get(TRAIL, headers=member).json()


def test_candles_stamped_at_ist_midnight_come_back_on_the_right_ist_dates_newest_last(client, db_session):
    from datetime import timedelta
    from zoneinfo import ZoneInfo

    ist = ZoneInfo("Asia/Kolkata")
    inst = instrument(db_session, "D25IST", name="Fixture D25 IST Ltd", token=925_003)
    wanted = [date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 4)]
    for i, d in enumerate(reversed(wanted), start=1):  # inserted newest first on purpose
        # Real daily candles: IST midnight == 18:30 UTC the previous day.
        ts = datetime(d.year, d.month, d.day, tzinfo=ist).astimezone(UTC)
        assert ts == datetime(d.year, d.month, d.day, tzinfo=UTC) - timedelta(hours=5, minutes=30)
        db_session.add(
            Candle(
                instrument_id=inst.id,
                interval="day",
                ts=ts,
                open=10.0 + i,
                high=12.0 + i,
                low=9.0 + i,
                close=11.0 + i,
                volume=1000 * i,
            )
        )
    db_session.flush()
    writer.ensure_for_instrument(db_session, inst)
    _, member = make_user(db_session, "d25-pro5", plan="pro")
    r = client.get("/api/v1/market-data/candles/D25IST?interval=day&limit=5", headers=member)
    assert r.status_code == 200, r.text
    got = [datetime.fromisoformat(c["ts"].replace("Z", "+00:00")).astimezone(ist).date() for c in r.json()]
    assert got == wanted  # right IST trading dates, no off-by-one, oldest first / newest last
