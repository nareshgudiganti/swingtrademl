# ruff: noqa: E501 (long lines in test code)
"""The scan record and per-horizon ranks writer and its off switch (#260). Integration."""

from __future__ import annotations

import importlib
import json
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.horizon import HorizonRecordRow
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.db.models.scan import HorizonRankRow, ScanRunRow
from swing_trade_ml.services import horizon_records as hr
from swing_trade_ml.services import scan_rank_writer as srw
from swing_trade_ml.services.identity import resolve, writer

sched_mod = importlib.import_module("swing_trade_ml.workers.scheduler")

SESSION = date(2026, 11, 20)
STAMP = datetime(2026, 11, 20, tzinfo=IST)
_tokens = iter(range(260_300, 260_900))


class FakeScheduler:
    def __init__(self):
        self.jobs = []

    def add_job(self, *a, **k):
        self.jobs.append((a, k))


def stock(db, symbol, *, known=True, candle=STAMP, watch=True):
    inst = Instrument(
        instrument_token=next(_tokens),
        tradingsymbol=symbol,
        exchange="NSE",
        instrument_type="EQ",
        is_active=True,
        is_watchlisted=watch,
    )
    db.add(inst)
    db.flush()
    if known:
        writer.ensure_for_instrument(db, inst)
    if candle is not None:
        db.add(Candle(instrument_id=inst.id, interval="day", ts=candle, open=1, high=1, low=1, close=1))
        db.flush()
    return inst


def model(db, name, horizon, status="ACTIVE"):
    row = MLModel(
        name=name,
        version="v1",
        algorithm="lightgbm",
        status=status,
        prediction_horizon_days=horizon,
        label_kind="endpoint",
        model_role="final",
        feature_names=["a"],
        training_symbols=["X"],
    )
    db.add(row)
    db.flush()
    return row


def record(db, inst, mdl, horizon, score, decision="TRADE"):
    rec = SimpleNamespace(
        decision_horizon=horizon,
        symbol=inst.tradingsymbol,
        input_session=SESSION,
        evaluation_due_session=None,
        decision=decision,
        reason="x",
        model_name=mdl.name,
        model_version=mdl.version,
        score=score,
        input_close=100.0,
        policy_code=None,
        target_pct=None,
        stop_pct=None,
        half_out_pct=None,
    )
    return hr.save_record(db, rec, security_id=resolve(db, token=str(inst.instrument_token)), model_id=mdl.id)


@pytest.fixture(autouse=True)
def _isolate(db_session):
    # Only the stocks this test creates are followed: clear the flag on anything already in the database.
    db_session.execute(text("UPDATE instruments SET is_watchlisted = false"))
    db_session.flush()


def runs(db):
    db.expire_all()
    return {r.horizon_days: r for r in db.scalars(select(ScanRunRow).order_by(ScanRunRow.horizon_days))}


def ranks(db, horizon):
    db.expire_all()
    return list(
        db.scalars(
            select(HorizonRankRow)
            .where(HorizonRankRow.horizon_days == horizon)
            .order_by(HorizonRankRow.rank_no, HorizonRankRow.id)
        )
    )


def test_competition_ranks_share_ties():
    assert srw.competition_ranks([0.9, 0.7, 0.9, 0.5]) == [1, 3, 1, 4]


def test_five_day_ranks_come_from_the_five_day_model(db_session):
    a, b, c = (stock(db_session, s) for s in ("SRW1A", "SRW1B", "SRW1C"))
    m5 = model(db_session, "fd5_final_srw", 5)
    for inst, score in ((a, 0.6), (b, 0.9), (c, 0.9)):
        record(db_session, inst, m5, 5, score)
    out = srw.write_final_pass(db_session, SESSION)
    assert [s.horizon for s in out] == [5, 10, 15] and out[0].written and out[0].ranked == 3
    r5 = runs(db_session)[5]
    assert (r5.scan_key, r5.pass_no, r5.is_final, r5.universe_count, r5.scored_count) == (
        "h5:2026-11-20",
        3,
        True,
        3,
        3,
    )
    assert json.loads(r5.model_versions) == [f"{m5.id}:fd5_final_srw:v1"]
    got = ranks(db_session, 5)
    assert [(g.rank_no, g.cohort_size, g.model_id, g.source, g.scan_run_id) for g in got] == [
        (1, 3, m5.id, "live", r5.id)
    ] * 2 + [(3, 3, m5.id, "live", r5.id)]


def test_ten_and_fifteen_day_with_their_own_models_rank_separately(db_session):
    a, b = stock(db_session, "SRW2A"), stock(db_session, "SRW2B")
    m10, m15 = model(db_session, "td_h10_srw", 10), model(db_session, "td_h15_srw", 15)
    record(db_session, a, m10, 10, 0.55)
    record(db_session, b, m10, 10, 0.75)
    record(db_session, a, m15, 15, 0.80)
    record(db_session, b, m15, 15, 0.60)
    srw.write_final_pass(db_session, SESSION)
    assert [
        (g.security_id == resolve(db_session, token=str(b.instrument_token)), g.rank_no)
        for g in ranks(db_session, 10)
    ] == [(True, 1), (False, 2)]
    assert [g.rank_no for g in ranks(db_session, 15)] == [1, 2]
    assert [g.model_id for g in ranks(db_session, 15)] == [m15.id, m15.id]


def test_no_model_for_ten_and_fifteen_is_recorded_and_nothing_is_ranked(db_session):
    a = stock(db_session, "SRW3A")
    record(db_session, a, model(db_session, "fd5_final_srw3", 5), 5, 0.9)
    srw.write_final_pass(db_session, SESSION)
    by = runs(db_session)
    for h in (10, 15):
        assert by[h].scored_count == 0 and by[h].universe_count == 1
        assert json.loads(by[h].model_versions) == [srw.no_model_text(h)]
        assert ranks(db_session, h) == []
    assert len(ranks(db_session, 5)) == 1


def test_a_five_day_model_cannot_rank_ten_or_fifteen(db_session):
    a = stock(db_session, "SRW4A")
    m5 = model(db_session, "fd5_final_srw4", 5)
    # even a record wrongly filed as a 10-session score by the 5-session model is never ranked for 10
    record(db_session, a, m5, 10, 0.99)
    srw.write_final_pass(db_session, SESSION)
    assert ranks(db_session, 10) == [] and ranks(db_session, 15) == []
    assert json.loads(runs(db_session)[10].model_versions) == [srw.no_model_text(10)]


def test_a_model_with_no_recorded_horizon_never_ranks(db_session):
    a = stock(db_session, "SRW4B")
    unknown = model(db_session, "mystery_srw", None)
    record(db_session, a, unknown, 5, 0.9)
    srw.write_final_pass(db_session, SESSION)
    assert ranks(db_session, 5) == []


def test_inactive_models_are_not_eligible(db_session):
    a = stock(db_session, "SRW4C")
    record(db_session, a, model(db_session, "fd5_old_srw", 5, status="RETIRED"), 5, 0.9)
    srw.write_final_pass(db_session, SESSION)
    assert ranks(db_session, 5) == [] and json.loads(runs(db_session)[5].model_versions) == [
        srw.no_model_text(5)
    ]


def test_stale_missing_and_skipped_stocks_are_counted_with_reasons(db_session):
    ok = stock(db_session, "SRW5OK")
    stale = stock(db_session, "SRW5STALE", candle=datetime(2026, 11, 18, tzinfo=IST))
    nocandle = stock(db_session, "SRW5NOCANDLE", candle=None)
    missing = stock(db_session, "SRW5MISSING")
    stock(db_session, "SRW5UNKNOWN", known=False)
    m5 = model(db_session, "fd5_final_srw5", 5)
    record(db_session, ok, m5, 5, 0.8)
    # a "no decision" record has no score and does not count as scored
    record(db_session, missing, m5, 5, None, decision="NO_DECISION")
    srw.write_final_pass(db_session, SESSION)
    r5 = runs(db_session)[5]
    assert (r5.universe_count, r5.scored_count, r5.stale_count, r5.missing_count, r5.skipped_count) == (
        5,
        1,
        2,
        1,
        1,
    )
    assert json.loads(r5.skipped_symbols) == ["SRW5UNKNOWN: no stock identity"]
    assert [g.cohort_size for g in ranks(db_session, 5)] == [1]
    _ = (stale, nocandle)


def test_a_rerun_of_the_same_pass_adds_nothing(db_session):
    a, b = stock(db_session, "SRW6A"), stock(db_session, "SRW6B")
    m5 = model(db_session, "fd5_final_srw6", 5)
    record(db_session, a, m5, 5, 0.7)
    record(db_session, b, m5, 5, 0.8)
    srw.write_final_pass(db_session, SESSION)
    again = srw.write_final_pass(db_session, SESSION)
    assert not any(s.written for s in again)
    assert db_session.scalar(select(func.count()).select_from(ScanRunRow)) == 3
    assert db_session.scalar(select(func.count()).select_from(HorizonRankRow)) == 2


def _install_append_only_triggers(db):
    """The test database is built from the models (no migration), so add the migration's triggers, inside this test's
    rolled-back transaction, to prove the writer never needs an update or delete."""
    for name in ("20261127_1200_scan_runs.py", "20261127_1210_horizon_ranks.py"):
        spec = importlib.util.spec_from_file_location(
            name, Path(__file__).resolve().parents[1] / "alembic" / "versions" / name
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        for stmt in mod.UPGRADE_SQL:
            if "TRIGGER" in stmt or "FUNCTION" in stmt:
                db.execute(text(stmt))


def test_the_writer_works_with_the_append_only_triggers_on(db_session):
    _install_append_only_triggers(db_session)
    a = stock(db_session, "SRW7A")
    m5 = model(db_session, "fd5_final_srw7", 5)
    record(db_session, a, m5, 5, 0.7)
    srw.write_final_pass(db_session, SESSION)
    srw.write_final_pass(db_session, SESSION)  # rerun: no update, no delete, no duplicate
    assert db_session.scalar(select(func.count()).select_from(HorizonRankRow)) == 1
    with pytest.raises(DBAPIError):
        db_session.execute(text("UPDATE scan_runs SET universe_count = 99"))


def test_a_rescored_record_is_a_new_record_so_a_later_pass_ranks_it(db_session):
    a = stock(db_session, "SRW8A")
    m5 = model(db_session, "fd5_final_srw8", 5)
    record(db_session, a, m5, 5, 0.7)
    record(db_session, a, m5, 5, 0.4)  # revision 2: ranks use the newest revision only
    srw.write_final_pass(db_session, SESSION)
    (only,) = ranks(db_session, 5)
    rec = db_session.get(HorizonRecordRow, only.horizon_record_id)
    assert (rec.revision, rec.score) == (2, 0.4)


def test_it_reads_only_it_changes_no_record(db_session):
    a = stock(db_session, "SRW9A")
    m5 = model(db_session, "fd5_final_srw9", 5)
    record(db_session, a, m5, 5, 0.7)
    before = db_session.scalar(select(func.count()).select_from(HorizonRecordRow))
    srw.write_final_pass(db_session, SESSION)
    assert db_session.scalar(select(func.count()).select_from(HorizonRecordRow)) == before


# ------------------------------------------------------------------------- the off switch


def test_it_is_not_scheduled_by_default(monkeypatch):
    monkeypatch.delenv("SCAN_RANK_WRITER_ENABLED", raising=False)
    assert srw.ScanRankSettings().ENABLED is False
    s = FakeScheduler()
    assert srw.register(s) is False and sched_mod.add_scan_rank_job(s) is False
    assert s.jobs == []


def test_the_real_scheduler_has_no_unconditional_registration():
    source = Path(sched_mod.__file__).read_text(encoding="utf8")
    assert "add_scan_rank_job(scheduler)" in source
    assert srw.JOB_ID not in source


def test_it_registers_one_job_only_when_switched_on(monkeypatch):
    monkeypatch.setenv("SCAN_RANK_WRITER_ENABLED", "true")
    s = FakeScheduler()
    assert sched_mod.add_scan_rank_job(s) is True
    assert len(s.jobs) == 1 and s.jobs[0][1]["id"] == srw.JOB_ID and s.jobs[0][1]["max_instances"] == 1


def test_registration_never_raises(monkeypatch):
    def boom(_):
        raise RuntimeError("scheduler refused")

    monkeypatch.setattr(srw, "register", boom)
    assert sched_mod.add_scan_rank_job(FakeScheduler()) is False
