"""D4 Option B (owner approval 21 Dec 2026): only a LIVE nightly run saves feature snapshots.

A replay (past as_of, live=False, kind nightly) used to reach the same upsert as the live night and replace its
row for that bar date, re-pointing run_id and rewriting the features (V2-M01-T04 audit, S2). These tests pin the
fix: a replay, through run_brain and through run_replay_week, never creates, changes or re-points a snapshot row,
and a live nightly still saves. A live RERUN still overwrites (D18, an accepted limitation, unchanged here).
"""

from __future__ import annotations

from datetime import UTC, datetime, time

from sqlalchemy import update

from brain_fakes import registry
from swing_trade_ml.brain import service
from swing_trade_ml.brain.modules.m01_quality.quality import IST
from swing_trade_ml.brain.modules.m02_perception.module import Perception
from swing_trade_ml.brain.replay_week import run_replay_week
from swing_trade_ml.db.models.brain import BrainRun, FeatureSnapshot
from swing_trade_ml.db.models.market import Candle, Instrument
from test_brain_m02_module import AS_OF, LAST, market  # noqa: F401  (the fixture and the shared dates)

SYMBOL = "M02STOCK"


def _rows(db):
    db.expire_all()
    return db.query(FeatureSnapshot).filter_by(symbol=SYMBOL).all()


def _live_night(db):
    """A live nightly run (no as_of): the only kind that may save snapshots."""
    _, run_id = service.run_brain(db, kind="nightly", symbols=[SYMBOL], registry=registry(Perception))
    return run_id


def _change_last_bar(db) -> None:
    """Make the last stored bar different, so a replay that DID write would show different features."""
    ts = datetime.combine(LAST, time(0, 0), tzinfo=IST).astimezone(UTC)
    inst = db.query(Instrument).filter_by(tradingsymbol=SYMBOL).one()
    db.execute(
        update(Candle)
        .where(Candle.instrument_id == inst.id, Candle.interval == "day", Candle.ts == ts)
        .values(close=Candle.close * 1.2, high=Candle.high * 1.2)
    )
    db.commit()


def test_a_live_nightly_still_saves_its_snapshot(db_session, market):  # noqa: F811
    run_id = _live_night(db_session)
    rows = _rows(db_session)
    assert len(rows) == 1
    assert rows[0].run_id == run_id and rows[0].bar_date == LAST and rows[0].features


def test_a_replay_through_run_brain_does_not_touch_a_live_snapshot(db_session, market):  # noqa: F811
    live_id = _live_night(db_session)
    (before,) = _rows(db_session)
    snapshot = (
        before.run_id,
        before.bar_date,
        before.feature_set_version,
        dict(before.features),
        before.close,
    )
    _change_last_bar(db_session)

    _, replay_id = service.run_brain(
        db_session, kind="nightly", as_of=AS_OF, symbols=[SYMBOL], registry=registry(Perception)
    )

    replay = db_session.get(BrainRun, replay_id)
    assert replay is not None and replay.live is False and replay_id != live_id  # it really ran, as a replay
    after = _rows(db_session)
    assert len(after) == 1
    assert (
        after[0].run_id,
        after[0].bar_date,
        after[0].feature_set_version,
        dict(after[0].features),
        after[0].close,
    ) == snapshot


def test_a_replay_through_run_replay_week_does_not_touch_a_live_snapshot(db_session, market):  # noqa: F811
    live_id = _live_night(db_session)
    (before,) = _rows(db_session)
    snapshot = (
        before.run_id,
        before.bar_date,
        before.feature_set_version,
        dict(before.features),
        before.close,
    )
    _change_last_bar(db_session)

    results = run_replay_week(
        db_session, start=LAST, end=LAST, symbols=[SYMBOL], registry=registry(Perception)
    )

    assert len(results) == 1 and results[0].run_id != live_id
    replay = db_session.get(BrainRun, results[0].run_id)
    assert replay is not None and replay.live is False
    after = _rows(db_session)
    assert len(after) == 1
    assert (
        after[0].run_id,
        after[0].bar_date,
        after[0].feature_set_version,
        dict(after[0].features),
        after[0].close,
    ) == snapshot


def test_a_replay_saves_no_snapshot_when_there_is_none(db_session, market):  # noqa: F811
    service.run_brain(
        db_session, kind="nightly", as_of=AS_OF, symbols=[SYMBOL], registry=registry(Perception)
    )
    run_replay_week(db_session, start=LAST, end=LAST, symbols=[SYMBOL], registry=registry(Perception))
    assert _rows(db_session) == []


def test_a_live_rerun_of_the_same_day_still_overwrites_d18_is_unchanged(db_session, market):  # noqa: F811
    first = _live_night(db_session)
    second = _live_night(db_session)
    rows = _rows(db_session)
    assert first != second and len(rows) == 1 and rows[0].run_id == second
