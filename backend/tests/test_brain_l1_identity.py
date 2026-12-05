"""#697 L1: each horizon is stored with its own identity, in an additive table, only with the switch on."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import DataError

from brain_fakes import FakeReader, allow_all_risk_gate, fresh_quality, normal_market_judge, registry, request
from swing_trade_ml.brain import service
from swing_trade_ml.brain.modules.m08_decide.module import DecisionEngine
from swing_trade_ml.brain.runner import execute
from swing_trade_ml.db.models.brain import BrainDecision, BrainHorizonDecision, BrainRun

BACKEND = Path(__file__).resolve().parents[1]
TABLE = BrainHorizonDecision.__table__


def _store(db, multi=True, run_id="hz"):
    from dataclasses import replace

    reader = FakeReader(symbols=("ABC",), probabilities={"ABC": 0.91})
    reg = registry(fresh_quality(), normal_market_judge(), allow_all_risk_gate(), DecisionEngine)
    req = replace(request(universe=("ABC",)), run_id=run_id, multi_horizon=multi)
    service._store(db, execute(req, reader, reg, {}), reg, {}, 0)
    db.commit()


def _rows(db, run_id="hz"):
    q = select(BrainHorizonDecision).where(BrainHorizonDecision.run_id == run_id)
    return list(db.execute(q.order_by(BrainHorizonDecision.horizon_days)).scalars())


def test_every_horizon_has_its_own_row_and_identity(db_session):
    _store(db_session)
    rows = _rows(db_session)
    assert [(r.horizon_days, r.prediction_id) for r in rows] == [
        (h, f"hz:idea:ABC:{h}d") for h in (5, 10, 15)
    ]
    # The active model forecasts 5 sessions on a different question; the others have no score at all.
    assert [r.state for r in rows] == ["incompatible", "missing", "missing"]
    assert (rows[0].model_name, rows[0].prediction_horizon_days, rows[0].score) == (
        "swing_classifier",
        5,
        0.91,
    )
    assert (rows[1].model_name, rows[1].score, rows[1].word) == (None, None, None)
    (main,) = db_session.execute(select(BrainDecision).where(BrainDecision.run_id == "hz")).scalars()
    assert main.word == "TRADE" and main.horizon_days == 15


def test_switch_off_writes_no_horizon_rows(db_session):
    _store(db_session, multi=False)
    assert _rows(db_session) == []


def test_a_failed_horizon_save_never_loses_the_run(db_session, monkeypatch):
    def broken(**kwargs):
        raise RuntimeError("no table")

    monkeypatch.setattr(service, "BrainHorizonDecision", broken)
    _store(db_session)
    assert db_session.get(BrainRun, "hz").status == "done"
    assert _rows(db_session) == []


def test_migration_upgrades_and_downgrades_without_touching_existing_tables(db_engine):
    path = next((BACKEND / "alembic" / "versions").glob("*_brain_horizon_decisions.py"))
    spec = importlib.util.spec_from_file_location("brainhz_mig", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert (mig.revision, mig.down_revision) == ("brainhz01", "growwsecid01")
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    assert ScriptDirectory.from_config(config).get_revision("brainhz01") is not None

    with db_engine.connect() as connection:
        transaction = connection.begin()
        try:
            connection.execute(text('CREATE SCHEMA "mig_brainhz_test"'))
            connection.execute(text('SET LOCAL search_path TO "mig_brainhz_test"'))
            connection.execute(text("CREATE TABLE brain_runs (id varchar(40) primary key)"))
            connection.execute(text("INSERT INTO brain_runs VALUES ('old')"))
            tables = lambda: set(inspect(connection).get_table_names(schema="mig_brainhz_test"))  # noqa: E731
            with Operations.context(MigrationContext.configure(connection)):
                mig.upgrade()
            created = inspect(connection).get_columns(mig.TABLE, schema="mig_brainhz_test")
            assert {c["name"]: c["nullable"] for c in created} == {
                c.name: c.nullable for c in TABLE.columns if c.name not in ("memory", "score_evidence")
            }
            with Operations.context(MigrationContext.configure(connection)):
                mig.downgrade()
            assert tables() == {"brain_runs"}
            assert connection.execute(text("SELECT id FROM brain_runs")).scalar_one() == "old"
        finally:
            transaction.rollback()


@pytest.mark.parametrize("multi", [False, True])
def test_a_failed_main_row_is_never_swallowed_by_the_horizon_save(db_session, multi):
    """The horizon savepoint flushes what is pending: a main-row error must surface, switch on or off."""
    from dataclasses import replace

    long = "X" * 80  # brain_decisions.symbol is 64 characters
    reg = registry(fresh_quality(), normal_market_judge(), allow_all_risk_gate(), DecisionEngine)
    req = replace(request(kind="why", universe=(long,)), run_id="bad", multi_horizon=multi)
    ctx = execute(req, FakeReader(symbols=(long,)), reg, {})
    with pytest.raises(DataError):
        service._store(db_session, ctx, reg, {}, 0)
        db_session.commit()
    db_session.rollback()
