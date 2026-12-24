# ruff: noqa: E501 (long lines in test code)
"""V2-M01-T04 D2: a price correction keeps a copy of each saved feature row before it deletes it."""

from __future__ import annotations

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from brain_m18_fixtures import instrument as m18_instrument
from swing_trade_ml.db.models.brain import FeatureSnapshot
from swing_trade_ml.db.models.feature_snapshot_history import FeatureSnapshotHistory
from swing_trade_ml.db.models.market import Candle, CandleCorrection
from swing_trade_ml.services import feature_snapshots, snapshot_evidence
from swing_trade_ml.services.ingestion import _upsert_candles
from test_snapshot_evidence_view import D1, D2, D3, _at, _bar, _build, _correct, _run, _snap, _tokens, _ts


def _history(db, symbol):
    return list(
        db.scalars(
            select(FeatureSnapshotHistory)
            .where(FeatureSnapshotHistory.symbol == symbol)
            .order_by(FeatureSnapshotHistory.id)
        )
    )


def _live(db, symbol):
    return {s.bar_date for s in db.scalars(select(FeatureSnapshot).where(FeatureSnapshot.symbol == symbol))}


def _three_days(db, symbol):
    for n, day in enumerate((D1, D2, D3), start=1):
        _run(db, f"{symbol}-r{n}", day)
        _snap(db, symbol, day, f"{symbol}-r{n}", close=100.0 + n, feats={"rsi_14": 50.0 + n})


# ------------------------------------------------------------------------------------- the copy


def test_one_corrected_day_keeps_a_full_copy_of_the_deleted_row(db_session):
    _three_days(db_session, "HK1")
    before = db_session.scalar(select(FeatureSnapshot).where(FeatureSnapshot.symbol == "HK1", FeatureSnapshot.bar_date == D3))
    want = (before.id, before.run_id, before.close, before.atr_14, before.adv_inr_20, dict(before.features), before.created_at)
    want_hash = snapshot_evidence.content_hash(before)

    assert feature_snapshots.invalidate_snapshots_from(db_session, "HK1", D3) == 1

    (kept,) = _history(db_session, "HK1")
    assert (kept.snapshot_id, kept.run_id, kept.close, kept.atr_14, kept.adv_inr_20, kept.features, kept.original_created_at) == want
    assert kept.bar_date == D3 and kept.feature_set_version == "fs1"
    assert kept.content_hash == want_hash
    assert kept.reason == "price_correction" and kept.corrected_from == D3 and kept.removed_at is not None
    assert _live(db_session, "HK1") == {D1, D2}


def test_several_days_are_all_copied_and_other_stocks_are_untouched(db_session):
    _three_days(db_session, "HK2")
    _snap(db_session, "HKOTHER", D3, "HK2-r3")
    assert feature_snapshots.invalidate_snapshots_from(db_session, "HK2", D2) == 2
    assert [(h.bar_date, h.run_id, h.corrected_from) for h in _history(db_session, "HK2")] == [(D2, "HK2-r2", D2), (D3, "HK2-r3", D2)]
    assert _live(db_session, "HK2") == {D1}
    assert _live(db_session, "HKOTHER") == {D3} and _history(db_session, "HKOTHER") == []


def test_repeated_corrections_keep_every_version(db_session):
    _run(db_session, "rep-1", D2, hh=16)
    _snap(db_session, "HK3", D2, "rep-1", close=1.0)
    assert feature_snapshots.invalidate_snapshots_from(db_session, "HK3", D2) == 1
    assert feature_snapshots.invalidate_snapshots_from(db_session, "HK3", D2) == 0  # safe to run twice
    _run(db_session, "rep-2", D2, hh=18)
    _snap(db_session, "HK3", D2, "rep-2", close=2.0)
    assert feature_snapshots.invalidate_snapshots_from(db_session, "HK3", D1) == 1
    assert [(h.run_id, h.close) for h in _history(db_session, "HK3")] == [("rep-1", 1.0), ("rep-2", 2.0)]


def test_a_correction_with_no_saved_rows_writes_nothing(db_session):
    statements: list[str] = []
    engine = db_session.get_bind()

    def grab(conn, cursor, statement, *a):
        statements.append(statement.lstrip().split(None, 1)[0].upper())

    event.listen(engine, "before_cursor_execute", grab)
    try:
        assert feature_snapshots.invalidate_snapshots_from(db_session, "HKNONE", D1) == 0
    finally:
        event.remove(engine, "before_cursor_execute", grab)
    assert statements == ["SELECT"]
    assert db_session.scalar(select(func.count()).select_from(FeatureSnapshotHistory)) == 0


# ------------------------------------------------------------------------------------- copy failure


def _refuse_history_inserts(db):
    """The database itself refuses the copy, as a full disk or a missing table would."""
    conn = db.connection()
    conn.exec_driver_sql(
        "CREATE FUNCTION tm043_refuse() RETURNS trigger AS $$ BEGIN RAISE EXCEPTION 'copy refused'; END; $$ LANGUAGE plpgsql"
    )
    conn.exec_driver_sql(
        "CREATE TRIGGER tm043_refuse BEFORE INSERT ON feature_snapshot_history FOR EACH ROW EXECUTE FUNCTION tm043_refuse()"
    )


def test_a_failed_copy_raises_and_no_delete_is_sent(db_session):
    _three_days(db_session, "HK4")
    db_session.commit()
    _refuse_history_inserts(db_session)
    statements: list[str] = []
    engine = db_session.get_bind()

    def grab(conn, cursor, statement, *a):
        statements.append(statement.lstrip().split(None, 1)[0].upper())

    event.listen(engine, "before_cursor_execute", grab)
    try:
        with pytest.raises(DBAPIError, match="copy refused"):
            feature_snapshots.invalidate_snapshots_from(db_session, "HK4", D1)
    finally:
        event.remove(engine, "before_cursor_execute", grab)
    assert "DELETE" not in statements


@pytest.fixture()
def batch_session(db_engine):
    """Like db_session, but each commit is a real savepoint, so a rollback undoes only the uncommitted work."""
    connection = db_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


def test_a_failed_copy_stores_none_of_that_stocks_bars_and_leaves_the_session_usable(batch_session):
    db_session = batch_session
    inst = m18_instrument(db_session, "HK5", next(_tokens))
    _bar(db_session, inst, D2, 100.0)
    _three_days(db_session, "HK5")
    db_session.commit()
    _refuse_history_inserts(db_session)
    db_session.commit()

    bars = [
        {"date": _ts(D2), "open": 100, "high": 101, "low": 99, "close": 105.0, "volume": 1000},
        {"date": _ts(D3), "open": 110, "high": 111, "low": 109, "close": 110.0, "volume": 1000},
    ]
    with pytest.raises(DBAPIError, match="copy refused"):
        _upsert_candles(db_session, inst.id, "day", bars)

    # The session goes on working (the next stock of a batch is not affected) and nothing was half applied.
    assert _live(db_session, "HK5") == {D1, D2, D3}
    assert db_session.get(Candle, (inst.id, "day", _ts(D2))).close == 100.0
    assert db_session.get(Candle, (inst.id, "day", _ts(D3))) is None
    assert db_session.scalar(select(func.count()).select_from(CandleCorrection)) == 0


def test_the_real_correction_path_copies_and_deletes_in_one_commit(db_session):
    inst = m18_instrument(db_session, "HK6", next(_tokens))
    _bar(db_session, inst, D2, 100.0)
    _three_days(db_session, "HK6")
    db_session.commit()

    _upsert_candles(db_session, inst.id, "day", [{"date": _ts(D2), "open": 100, "high": 101, "low": 99, "close": 105.0, "volume": 1000}])

    assert _live(db_session, "HK6") == {D1}
    assert [h.bar_date for h in _history(db_session, "HK6")] == [D2, D3]
    assert db_session.get(Candle, (inst.id, "day", _ts(D2))).close == 105.0


def test_the_copy_is_in_the_same_transaction_as_the_delete(db_session):
    _three_days(db_session, "HK7")
    db_session.commit()
    nested = db_session.begin_nested()
    feature_snapshots.invalidate_snapshots_from(db_session, "HK7", D1)
    nested.rollback()
    assert _live(db_session, "HK7") == {D1, D2, D3} and _history(db_session, "HK7") == []


# ------------------------------------------------------------------------------------- the evidence view


def _corrected(db, symbol, *, live=True):
    _run(db, f"{symbol}-run", D2, live=live, context={"data_manifest": {"feature_set_version": "fs1"}})
    _snap(db, symbol, D2, f"{symbol}-run", close=101.5, feats={"rsi_14": 61.0})
    stored = _build(db, f"{symbol}-run", symbol)["snapshot"]
    feature_snapshots.invalidate_snapshots_from(db, symbol, D2)
    return stored


def test_a_kept_row_is_superseded_kept_with_its_hash_and_when_and_why_it_was_removed(db_session):
    stored = _corrected(db_session, "HK8")
    out = _build(db_session, "HK8-run", "HK8")
    snap = out["snapshot"]
    assert snap["state"] == "superseded_kept" and snap["reason_code"] == "removed_by_correction"
    assert snap["content_hash"] == stored["content_hash"]
    assert (snap["close"], snap["features"], snap["bar_date"]) == (101.5, {"rsi_14": 61.0}, D2.isoformat())
    assert snap["removed_at"] is not None and snap["corrected_from"] == D2.isoformat()
    assert "price correction" in snap["reason"] and D2.isoformat() in snap["reason"]
    assert out["archive"]["recorded"] is True


def test_a_kept_row_is_still_reported_after_a_later_run_saved_the_day_again(db_session):
    _corrected(db_session, "HK9")
    _run(db_session, "HK9-later", D2, hh=20)
    _snap(db_session, "HK9", D2, "HK9-later", close=999.0)
    snap = _build(db_session, "HK9-run", "HK9")["snapshot"]
    assert snap["state"] == "superseded_kept" and snap["close"] == 101.5


def test_another_runs_copy_is_never_shown_as_this_runs(db_session):
    _run(db_session, "HKA-early", D2, hh=16)
    _corrected(db_session, "HKA")  # the 18:00 run's row
    out = _build(db_session, "HKA-early", "HKA")
    assert out["snapshot"]["state"] != "superseded_kept"
    assert "close" not in out["snapshot"] and "content_hash" not in out["snapshot"]
    assert out["archive"]["recorded"] is False


def test_a_row_removed_without_a_copy_is_still_not_kept(db_session):
    inst = m18_instrument(db_session, "HKB", next(_tokens))
    _bar(db_session, inst, D2, 105.0, arrived=_at(D2, 17))
    _correct(db_session, inst, D2, old=100.0, new=105.0, when=_at(D3, 9))
    _run(db_session, "HKB-run", D2)
    out = _build(db_session, "HKB-run", "HKB")
    assert out["snapshot"]["state"] == "not_kept" and out["snapshot"]["reason_code"] == "removed_by_correction"
    assert out["archive"]["recorded"] is False and out["archive"]["message"].startswith("Not recorded")


def test_the_view_still_only_selects_for_a_kept_row(db_session):
    _corrected(db_session, "HKC")
    statements: list[str] = []
    engine = db_session.get_bind()

    def grab(conn, cursor, statement, *a):
        statements.append(statement.lstrip().split(None, 1)[0].upper())

    event.listen(engine, "before_cursor_execute", grab)
    try:
        _build(db_session, "HKC-run", "HKC")
    finally:
        event.remove(engine, "before_cursor_execute", grab)
    assert statements and set(statements) == {"SELECT"}


def test_a_replay_that_saved_nothing_says_replays_do_not_save(db_session):
    _run(db_session, "HKD-replay", D2, live=False)
    snap = _build(db_session, "HKD-replay", "HKD")["snapshot"]
    assert snap["state"] == "not_observed" and "replay" in snap["reason"]

