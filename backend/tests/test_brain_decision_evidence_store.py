"""#261 slices S2 + S3 (owner-approved 4 Dec 2026): each decision stores its check evidence and model
identity, once, behind BRAIN_DECISION_EVIDENCE; a failed run keeps the steps that ran and a retry names the
run it follows (X5); the migration adds nullable columns and a trigger that refuses later evidence edits.

Design: docs/superpowers/specs/2026-12-04-261-brain-decision-evidence-design.md (sections 1, 5, 6, 10).
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import DBAPIError

from swing_trade_ml.brain import evidence, service
from swing_trade_ml.core.config import settings
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.market import Candle, Instrument

IST = ZoneInfo("Asia/Kolkata")
AS_OF = datetime(2026, 9, 25, 12, 0, tzinfo=UTC)
DAY = AS_OF.astimezone(IST).date()
EVIDENCE_COLUMNS = {
    "checks",
    "primary_reason_code",
    "secondary_reason_codes",
    "prediction_id",
    "model_id",
    "model_name",
    "model_version",
    "prediction_horizon_days",
    "input_cutoff",
    "evidence_version",
}
VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"


def _ts(d: date) -> datetime:
    return datetime.combine(d, time(0, 0), tzinfo=IST).astimezone(UTC)


@pytest.fixture()
def stock(db_session):
    inst = Instrument(
        instrument_token=926101, tradingsymbol="EV261A", exchange="NSE", is_watchlisted=True, is_active=True
    )
    db_session.add(inst)
    db_session.flush()
    for d in pd.bdate_range(end=DAY, periods=5).date:
        db_session.add(
            Candle(
                instrument_id=inst.id,
                interval="day",
                ts=_ts(d),
                open=100,
                high=101,
                low=99,
                close=100,
                volume=100_000,
            )
        )
    db_session.commit()


def _run(db, run_id: str) -> BrainRun:
    service.run_brain(db, kind="nightly", as_of=AS_OF, symbols=["EV261A"], run_id=run_id)
    return db.get(BrainRun, run_id)


def _decisions(db, run_id: str) -> list[BrainDecision]:
    return list(db.scalars(select(BrainDecision).where(BrainDecision.run_id == run_id)))


# --- S2: the model ---------------------------------------------------------------------------------------


def test_the_decision_row_has_the_evidence_columns_all_nullable():
    cols = {c.name: c for c in BrainDecision.__table__.columns}
    assert set(cols) >= EVIDENCE_COLUMNS
    assert all(cols[name].nullable for name in EVIDENCE_COLUMNS)  # rows before S2 stay NULL ("not recorded")


# --- S3: the store, behind the switch ----------------------------------------------------------------------


def test_with_the_switch_off_nothing_new_is_stored(db_session, stock, monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_DECISION_EVIDENCE", False)
    run = _run(db_session, "ev261-off")
    assert all(d.checks is None and d.evidence_version is None for d in _decisions(db_session, run.id))
    assert "check_counts" not in (run.context or {})


def test_with_the_switch_on_each_decision_stores_its_checks_once(db_session, stock, monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_DECISION_EVIDENCE", True)
    run = _run(db_session, "ev261-on")
    decisions = _decisions(db_session, run.id)
    assert decisions
    for d in decisions:
        names = {r["check"] for r in d.checks}
        assert {"data_quality", "data_freshness", "market_state", "decision_rules"} <= names
        assert d.evidence_version == evidence.EVIDENCE_VERSION
        assert d.prediction_id == f"{run.id}:{d.kind}:{d.symbol}"
        rules = next(r for r in d.checks if r["check"] == "decision_rules")
        assert d.primary_reason_code == rules["reason_code"]
    counts = run.context["check_counts"]
    assert sum(counts["decision_rules"].values()) == len(decisions)


def test_storing_evidence_never_changes_a_decision(db_session, stock, monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_DECISION_EVIDENCE", False)
    off = _run(db_session, "ev261-cmp-off")
    monkeypatch.setattr(settings, "BRAIN_DECISION_EVIDENCE", True)
    on = _run(db_session, "ev261-cmp-on")

    def words(run_id):
        return sorted(
            (d.symbol, d.kind, d.word, tuple(d.reasons), d.qty) for d in _decisions(db_session, run_id)
        )

    assert words(off.id) == words(on.id)


def test_a_broken_evidence_builder_never_fails_the_run(db_session, stock, monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_DECISION_EVIDENCE", True)

    def boom(*a, **k):
        raise RuntimeError("builder bug")

    monkeypatch.setattr(evidence, "decision_checks", boom)
    run = _run(db_session, "ev261-boom")
    assert run.status == "done"
    assert all(d.checks is None for d in _decisions(db_session, run.id))


# --- X5: a failed run keeps the steps that ran; a retry names the run it follows ---------------------------


def test_a_failed_run_keeps_the_steps_that_ran(db_session, stock, monkeypatch):
    monkeypatch.setattr(service, "_store", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("store broke")))
    with pytest.raises(RuntimeError):
        service.run_brain(db_session, kind="nightly", as_of=AS_OF, symbols=["EV261A"], run_id="ev261-failed")
    run = db_session.get(BrainRun, "ev261-failed")
    assert run.status == "failed" and run.trace
    assert {e["step"].upper() for e in run.trace} >= {"PERCEIVE", "DECIDE"}


def test_a_live_retry_names_the_failed_run_it_follows_and_a_replay_does_not(db_session, stock, monkeypatch):
    """Live nightly runs only (replays of past days are never retries of anything)."""
    real_store = service._store
    monkeypatch.setattr(service, "_store", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("store broke")))
    with pytest.raises(RuntimeError):
        service.run_brain(db_session, kind="nightly", symbols=["EV261A"], run_id="ev261-first")
    monkeypatch.setattr(service, "_store", real_store)
    service.run_brain(db_session, kind="nightly", symbols=["EV261A"], run_id="ev261-retry")
    assert (db_session.get(BrainRun, "ev261-retry").request or {}).get("retry_of") == "ev261-first"
    replay = _run(db_session, "ev261-replay")
    assert "retry_of" not in (replay.request or {})


# --- S2: the migration ------------------------------------------------------------------------------------


def _migration():
    path = next(VERSIONS.glob("*_brain_decision_evidence.py"))
    spec = importlib.util.spec_from_file_location("brain_decision_evidence_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def schema(db_engine):
    connection = db_engine.connect()
    transaction = connection.begin()
    name = "mig_brain_evidence_test"
    connection.execute(text(f'DROP SCHEMA IF EXISTS "{name}" CASCADE'))
    connection.execute(text(f'CREATE SCHEMA "{name}"'))
    connection.execute(text(f'SET LOCAL search_path TO "{name}"'))
    # The table as it is before S2 (only the columns this test touches).
    connection.execute(
        text(
            "CREATE TABLE brain_decisions (id bigserial PRIMARY KEY, run_id varchar(40), symbol varchar(64), "
            "word varchar(8), outcome varchar(8))"
        )
    )
    try:
        yield connection, name
    finally:
        transaction.rollback()
        connection.close()


def _op(connection, fn):
    with Operations.context(MigrationContext.configure(connection)):
        fn()


def test_the_migration_adds_the_columns_and_downgrade_removes_them(schema):
    connection, name = schema
    m = _migration()
    assert m.down_revision == "scorerecipe01"  # re-parented after #668 merged first
    _op(connection, m.upgrade)
    cols = {c["name"] for c in inspect(connection).get_columns("brain_decisions", schema=name)}
    assert cols >= EVIDENCE_COLUMNS
    _op(connection, m.downgrade)
    cols = {c["name"] for c in inspect(connection).get_columns("brain_decisions", schema=name)}
    assert not (EVIDENCE_COLUMNS & cols)


def test_the_trigger_refuses_changing_stored_evidence_but_allows_outcomes(schema):
    connection, _ = schema
    _op(connection, _migration().upgrade)
    connection.execute(
        text(
            "INSERT INTO brain_decisions "
            "(run_id, symbol, word, checks, primary_reason_code, evidence_version) "
            "VALUES ('r', 'ABC', 'WAIT', '[]'::jsonb, 'weak_signals', 1)"
        )
    )
    connection.execute(
        text("UPDATE brain_decisions SET outcome = 'target'")
    )  # outcomes are written later: fine
    savepoint = connection.begin_nested()
    with pytest.raises(DBAPIError):
        connection.execute(text("UPDATE brain_decisions SET primary_reason_code = 'risk_check'"))
    savepoint.rollback()
    # A row stored before S2 (evidence NULL) may still get its evidence once.
    connection.execute(text("INSERT INTO brain_decisions (run_id, symbol, word) VALUES ('r', 'XYZ', 'WAIT')"))
    connection.execute(text("UPDATE brain_decisions SET evidence_version = 1 WHERE symbol = 'XYZ'"))


# --- review fixes (4 Dec): nothing the evidence holds can fail a run's save


def test_the_text_columns_fit_their_sources():
    cols = BrainDecision.__table__.columns
    assert cols["model_name"].type.length >= 128  # ml_models.name is String(128)
    assert cols["prediction_id"].type.length >= 160  # run id (40) + kind + symbol (64) + separators


def test_an_unusual_value_in_a_check_cannot_fail_the_run(db_session, stock, monkeypatch):
    from decimal import Decimal

    import numpy as np

    monkeypatch.setattr(settings, "BRAIN_DECISION_EVIDENCE", True)
    real = evidence.decision_checks

    def odd(*a, **k):
        records = real(*a, **k)
        records[0] = {
            **records[0],
            "value": {"n": np.float64(0.5), "d": Decimal("1.5"), "day": date(2026, 9, 25)},
        }
        return records

    monkeypatch.setattr(evidence, "decision_checks", odd)
    run = _run(db_session, "ev261-odd")
    assert run.status == "done"
    assert all(d.checks is not None for d in _decisions(db_session, run.id))


def test_a_failed_runs_steps_carry_the_usual_trace_fields(db_session, stock, monkeypatch):
    from swing_trade_ml.brain import runner

    real_execute = runner.execute

    def half_run(request, reader, registry, modes, on_step=None):
        on_step(1, 8, "perceive")
        raise RuntimeError("reader broke")

    monkeypatch.setattr(service, "execute", half_run)
    with pytest.raises(RuntimeError):
        service.run_brain(db_session, kind="nightly", as_of=AS_OF, symbols=["EV261A"], run_id="ev261-half")
    monkeypatch.setattr(service, "execute", real_execute)
    trace = db_session.get(BrainRun, "ev261-half").trace
    assert trace == [
        {
            "step": "perceive",
            "module_id": "",
            "status": "finished",
            "reason": "step 1 of 8",
            "ms": 0,
            "version": "",
        }
    ]
