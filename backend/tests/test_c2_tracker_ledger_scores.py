# ruff: noqa: E501 (long explanatory lines)
"""#715 / C2: the Groww tracker, its history and its daily marks read the score ledger (one history per stock,
keyed by `security_id`); the old `stock_scores` table only fills a day the ledger lacks, from the SAME model. A day
with no score anywhere is a gap: never filled from a neighbouring day or from today's score. Fictional data."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from identity_fixtures import instrument, seed_renamed_stock
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.groww import GrowwDailyMark
from swing_trade_ml.db.models.session import User
from swing_trade_ml.db.models.trading import StockScore
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem
from swing_trade_ml.services import score_history as sh
from swing_trade_ml.services.groww import history, marks
from swing_trade_ml.services.identity import ledger, writer

D1, D2, D3, D4 = date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)
NOW = datetime(2026, 12, 4, 11, 0, tzinfo=UTC)  # 16:30 IST Friday: Dec 4 is a closed session


@pytest.fixture(autouse=True)
def owner_only(monkeypatch):
    monkeypatch.setattr(settings, "REAL_ACCOUNT_USERS", "c2t-owner")


def _ledger(db, sid, day, score, *, name="swing_classifier", version="v2", source="tracker", status="scored"):
    ledger.append_score(
        db, security_id=sid, session_date=day, source=source, score=None if status != "scored" else score,
        status=status, model_name=name, model_version=version,
    )  # fmt: skip


def _legacy(db, inst, day, score, *, name="swing_classifier", version="v2"):
    db.add(
        StockScore(
            instrument_id=inst.id,
            as_of=day,
            score=score,
            band="strong",
            model_name=name,
            model_version=f"{name}:{version}",
        )
    )
    db.flush()


def _stock(db, symbol):
    inst = instrument(db, symbol)
    return inst, writer.ensure_for_instrument(db, inst)


def _days(db, inst, since=D1, until=D4):
    return [(d.as_of, d.score, d.source) for d in sh.stock_day_scores(db, inst.id, since, until)]


def test_the_ledger_alone_is_enough(db_session):
    inst, sid = _stock(db_session, "C2TRK1")
    _ledger(db_session, sid, D1, 0.61)
    _ledger(db_session, sid, D3, 0.64)
    assert _days(db_session, inst) == [(D1, 0.61, "ledger"), (D3, 0.64, "ledger")]  # D2 is a gap, not a copy


def test_the_ledger_wins_a_day_and_the_old_table_only_fills_a_missing_day_with_the_same_model(db_session):
    inst, sid = _stock(db_session, "C2TRK2")
    _ledger(db_session, sid, D1, 0.61)
    _legacy(db_session, inst, D1, 0.50)  # a different number for the same day: the ledger is the history
    _legacy(db_session, inst, D2, 0.55)  # a day the ledger lacks: filled, same model
    _legacy(db_session, inst, D3, 0.99, name="mid_cap_model", version="v1")  # another model: never mixed in
    assert _days(db_session, inst) == [(D1, 0.61, "ledger"), (D2, 0.55, "stock_scores")]


def test_a_stock_with_only_old_rows_reads_as_before(db_session):
    inst, _ = _stock(db_session, "C2TRK3")
    _legacy(db_session, inst, D1, 0.52)
    _legacy(db_session, inst, D2, 0.53)
    assert _days(db_session, inst) == [(D1, 0.52, "stock_scores"), (D2, 0.53, "stock_scores")]


def test_a_missing_or_stale_ledger_row_is_a_gap_never_another_days_score(db_session):
    inst, sid = _stock(db_session, "C2TRK4")
    _ledger(db_session, sid, D1, 0.61)
    _ledger(db_session, sid, D2, None, status="missing")
    _ledger(db_session, sid, D3, None, status="stale")
    assert _days(db_session, inst) == [
        (D1, 0.61, "ledger")
    ]  # D2 and D3 are not filled from D1 or from D4's score
    _ledger(db_session, sid, D4, 0.70)
    assert [d for d, _, _ in _days(db_session, inst)] == [D1, D4]


def test_a_renamed_stock_keeps_its_days_through_the_permanent_id(db_session):
    r = seed_renamed_stock(db_session, renamed_on=date(2026, 12, 3))
    _ledger(db_session, r.security_id, D1, 0.61)  # written under the old symbol
    _ledger(db_session, r.security_id, D4, 0.66)  # written under the new one
    assert _days(db_session, r.instrument) == [(D1, 0.61, "ledger"), (D4, 0.66, "ledger")]


def test_the_daily_mark_reads_the_ledger_and_leaves_a_missing_day_empty(db_session):
    inst, sid = _stock(db_session, "C2TRK5")
    _ledger(db_session, sid, D3, 0.64)
    assert marks._score(db_session, inst.id, D3) == (0.64, "swing_classifier")
    assert marks._score(db_session, inst.id, D4) == (None, None)  # D3's score is not carried to D4


def _user(db):
    u = User(username="c2t-owner", hashed_password="x", is_active=True, role="owner", plan="free")
    db.add(u)
    db.flush()
    return u


def _holding(db, user, symbol):
    row = UserWatchlistItem(
        user_id=user.id, symbol=symbol, added_at=datetime(2026, 12, 1, tzinfo=UTC), groww_isin="INE0C2T01011",
        held_state="held", quantity=10, buy_price=100.0, buy_date_known=True,
    )  # fmt: skip
    db.add(row)
    db.flush()
    return row


def test_the_holding_history_reads_the_ledger_and_says_where_each_score_came_from(db_session):
    user = _user(db_session)
    inst, sid = _stock(db_session, "C2HIS1")
    _holding(db_session, user, "C2HIS1")
    _ledger(db_session, sid, D1, 0.61)
    _legacy(db_session, inst, D2, 0.55)
    out = history.build(db_session, user.id, "C2HIS1", NOW)
    by_day = {r["session_date"]: r for r in out["sessions"]}
    assert (
        by_day[D1.isoformat()]["model"]["score"] == pytest.approx(61, abs=1)
        and by_day[D1.isoformat()]["model"]["source"] == "score_ledger"
    )
    assert by_day[D2.isoformat()]["model"]["source"] == "stock_scores"
    assert (
        by_day[D3.isoformat()]["model"] is None and by_day[D3.isoformat()]["missing"] is True
    )  # a gap, not a copy


def test_a_mark_written_before_stays_the_original_snapshot(db_session):
    """Past daily marks are the holding's own record: history keeps showing the stored mark for its day."""
    user = _user(db_session)
    _, sid = _stock(db_session, "C2HIS2")
    item = _holding(db_session, user, "C2HIS2")
    db_session.add(
        GrowwDailyMark(
            user_id=user.id,
            item_id=item.id,
            symbol="C2HIS2",
            session_date=D1,
            close=100.0,
            quantity=10,
            model_score=0.40,
            model_name="swing_classifier",
        )
    )
    _ledger(db_session, sid, D1, 0.61)  # the ledger says something else for that day
    out = history.build(db_session, user.id, "C2HIS2", NOW)
    first = next(r for r in out["sessions"] if r["session_date"] == D1.isoformat())
    assert first["model"]["source"] == "daily_marks" and first["model"]["score"] == pytest.approx(40, abs=1)


def _as_member(db, name):
    u = User(username=name, hashed_password="x", is_active=True, role="member", plan="pro")
    db.add(u)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(u.username, {'uid': u.id, 'tv': 0})}"}


def test_the_tracker_endpoint_draws_the_score_line_from_the_ledger(client, db_session):
    inst, sid = _stock(db_session, "C2TRKAPI")
    inst.is_active = True
    me = _as_member(db_session, "c2t-member")
    assert client.post("/api/v1/me/watchlist", json={"symbol": "C2TRKAPI"}, headers=me).status_code in (
        200,
        201,
    )
    today = datetime.now(UTC).date()
    item = db_session.query(UserWatchlistItem).filter_by(symbol="C2TRKAPI").one()
    item.added_at = datetime.now(UTC) - timedelta(days=10)  # added well before the scored days
    db_session.flush()
    d1, d2, d3 = today - timedelta(days=3), today - timedelta(days=2), today - timedelta(days=1)
    _ledger(db_session, sid, d1, 0.61)
    _ledger(db_session, sid, d3, 0.64)  # d2 has no score anywhere: a gap
    _legacy(db_session, inst, d2, 0.55)  # ...except in the old table, same model: it fills only that day
    rows = client.get("/api/v1/me/watchlist/tracker", headers=me).json()
    row = next(r for r in (rows["items"] if isinstance(rows, dict) else rows) if r["symbol"] == "C2TRKAPI")
    assert [(x["date"], round(x["score"])) for x in row["scores"]] == [
        (d1.isoformat(), 61),
        (d2.isoformat(), 55),
        (d3.isoformat(), 64),
    ]


def test_many_stocks_in_one_call_give_each_stock_its_own_single_stock_answer_with_fewer_reads(db_session):
    from sqlalchemy import event

    a, a_sid = _stock(db_session, "C2MANY1")  # ledger only
    b, _ = _stock(db_session, "C2MANY2")  # old table only
    c, c_sid = _stock(db_session, "C2MANY3")  # ledger wins a day; the old table fills another with the same model
    d, _ = _stock(db_session, "C2MANY4")  # no score anywhere
    e, e_sid = _stock(db_session, "C2MANY5")  # another model's old row is never mixed in
    _ledger(db_session, a_sid, D1, 0.61)
    _ledger(db_session, a_sid, D3, 0.64)
    _legacy(db_session, b, D2, 0.30)
    _ledger(db_session, c_sid, D2, 0.52)
    _legacy(db_session, c, D2, 0.99)
    _legacy(db_session, c, D1, 0.31)
    _ledger(db_session, e_sid, D3, 0.70)
    _legacy(db_session, e, D2, 0.10, name="other_model", version="v1")
    ids = [a.id, b.id, c.id, d.id, e.id]
    seen: list[str] = []

    def count(conn, cursor, statement, *rest):
        seen.append(statement)

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", count)
    try:
        many = sh.stock_day_scores_many(db_session, ids, D1, D4)
    finally:
        event.remove(engine, "before_cursor_execute", count)
    batched_reads = len(seen)
    assert many[a.id] == [sh.DayScore(D1, 0.61, "swing_classifier", "swing_classifier:v2", "ledger"),
                          sh.DayScore(D3, 0.64, "swing_classifier", "swing_classifier:v2", "ledger")]
    assert [(x.as_of, x.score, x.source) for x in many[b.id]] == [(D2, 0.30, "stock_scores")]
    assert [(x.as_of, x.score, x.source) for x in many[c.id]] == [(D1, 0.31, "stock_scores"), (D2, 0.52, "ledger")]
    assert d.id not in many
    assert [(x.as_of, x.score, x.source) for x in many[e.id]] == [(D3, 0.70, "ledger")]
    for inst in (a, b, c, d, e):  # every stock: the same as its own single-stock call
        assert many.get(inst.id, []) == sh.stock_day_scores(db_session, inst.id, D1, D4)
    seen.clear()
    event.listen(engine, "before_cursor_execute", count)
    try:
        for inst in (a, b, c, d, e):
            sh.stock_day_scores(db_session, inst.id, D1, D4)
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert batched_reads < len(seen)
