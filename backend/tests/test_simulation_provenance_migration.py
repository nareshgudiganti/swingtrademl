# ruff: noqa: E501 (long lines in test code)
"""The simulation provenance migration (#284 G10, simulation03): one additive step on growwfills01.

Existing rows stay valid and keep an unknown (NULL) creation time; new rows get one. A non-momentum row may cite a stored
prediction instead of a horizon record (exactly one), with its provenance class; the database refuses the rest. Runs in a
private schema of the test database, rolled back at the end, so nothing public is touched."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError

from swing_trade_ml.db import models  # noqa: F401 - registers the mappers

BACKEND = Path(__file__).resolve().parents[1]
VERSIONS = BACKEND / "alembic" / "versions"
ROW_TABLES = ("sim_fills", "sim_exits", "sim_blocks")
STAMPED = ("sim_days", "sim_fills", "sim_exits", "sim_blocks", "sim_marks")
RUN_COLUMNS = {
    "policy_version",
    "prediction_horizon_days",
    "holding_period_sessions",
    "model_id",
    "model_name",
    "model_version",
    "model_role",
    "model_train_end",
    "run_kind",
    "limitations",
    "mode_source_counts",
    "provenance_counts",
}


def _load(pattern: str, name: str):
    spec = importlib.util.spec_from_file_location(name, next(VERSIONS.glob(pattern)))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def schema(db_engine):
    connection = db_engine.connect()
    transaction = connection.begin()
    name = "mig_simulation03_test"
    connection.execute(text(f'DROP SCHEMA IF EXISTS "{name}" CASCADE'))
    connection.execute(text(f'CREATE SCHEMA "{name}"'))
    connection.execute(text(f'SET LOCAL search_path TO "{name}"'))
    connection.execute(text("CREATE TABLE signals (id bigserial primary key, price double precision)"))
    try:
        yield connection, name
    finally:
        transaction.rollback()
        connection.close()


def _run(connection, fn):
    with Operations.context(MigrationContext.configure(connection)):
        fn()


def _upgrade_02(connection):
    _run(connection, _load("*_identity_phase1.py", "identity_for_03").upgrade)
    _run(connection, _load("*_horizon_records.py", "horizon_for_03").upgrade)
    _run(connection, _load("*_simulation_persistence.py", "simulation_for_03").upgrade)
    _run(connection, _load("*_simulation_rule_ref.py", "rule_ref_for_03").upgrade)


def _migration():
    return _load("*_simulation_provenance.py", "simulation_provenance")


def _columns(connection, name, table):
    return {c["name"]: c for c in inspect(connection).get_columns(table, schema=name)}


def _seed(connection):
    """A run, a model-only portfolio, a fill traced to a horizon record and a day, all stored before simulation03."""
    connection.execute(text("INSERT INTO securities (id, status) VALUES (1, 'active')"))
    connection.execute(
        text(
            "INSERT INTO sim_runs (id, run_key, rule_version, research_config_version, research_only, horizon_days) "
            "VALUES (1, 'r', 'hz-rules-v1:5D', 'hz-rules-v1', false, 5)"
        )
    )
    connection.execute(
        text(
            "INSERT INTO sim_portfolios (id, run_id, persona_key, setup_key, policy, balance_inr, start_offset, "
            "counts_in_comparison, rule_version, research_only) VALUES (1, 1, 'syn-001', 'setup-01', 'model_only', 10000, 0, true, 'v', false)"
        )
    )
    connection.execute(
        text(
            "INSERT INTO horizon_records (id, security_id, session_date, horizon_days, decision, reason, research_config_version, "
            "research_config_sha256, research_only) VALUES (1, 1, '2026-12-01', 5, 'TRADE', 'x', 'hz-rules-v1', 'abc', false)"
        )
    )
    connection.execute(
        text(
            "INSERT INTO sim_fills (portfolio_id, session_date, security_id, symbol, policy, horizon_record_id, rule_version, qty, price, charges, cost) "
            "VALUES (1, '2026-12-02', 1, 'X', 'model_only', 1, 'v', 1, 1, 0, 1)"
        )
    )
    connection.execute(
        text(
            "INSERT INTO sim_days (portfolio_id, session_date, cash, equity, halted, rule_version, research_only) "
            "VALUES (1, '2026-12-02', 1, 1, false, 'v', false)"
        )
    )


def _refused(connection, sql: str):
    nested = connection.begin_nested()
    with pytest.raises(DBAPIError):
        connection.execute(text(sql))
    nested.rollback()


def test_it_chains_on_growwbackfill01_and_the_chain_has_one_head():
    migration = _migration()
    assert (migration.revision, migration.down_revision) == ("simulation03", "growwbackfill01")
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    assert len(ScriptDirectory.from_config(config).get_heads()) == 1  # later migrations sit on top


def test_upgrade_adds_only_nullable_or_defaulted_columns_and_one_table_and_keeps_old_rows(schema):
    connection, name = schema
    _upgrade_02(connection)
    _seed(connection)
    tables = set(inspect(connection).get_table_names(schema=name))
    before = {t: set(_columns(connection, name, t)) for t in (*STAMPED, "sim_runs")}
    _run(connection, _migration().upgrade)
    assert set(inspect(connection).get_table_names(schema=name)) - tables == {"sim_brain_days"}
    runs = _columns(connection, name, "sim_runs")
    assert set(runs) - before["sim_runs"] == RUN_COLUMNS and all(runs[c]["nullable"] for c in RUN_COLUMNS)
    for table in ROW_TABLES:
        built = _columns(connection, name, table)
        added = {"prediction_id", "provenance", "created_at"} | (
            {"cause"} if table == "sim_blocks" else set()
        )
        assert set(built) - before[table] == added, table
        assert built["prediction_id"]["nullable"] and built["provenance"]["nullable"]
    assert set(_columns(connection, name, "sim_days")) - before["sim_days"] == {
        "market_mode_source",
        "created_at",
    }
    assert set(_columns(connection, name, "sim_marks")) - before["sim_marks"] == {"created_at"}
    # rows stored before keep an unknown creation time (never invented) and pass every new check
    assert connection.execute(text("SELECT created_at, prediction_id, provenance FROM sim_fills")).one() == (
        None,
        None,
        None,
    )
    assert connection.execute(text("SELECT created_at, market_mode_source FROM sim_days")).one() == (None, "")
    # no foreign key from a row to predictions (research isolation; predictions may be pruned)
    for table in ROW_TABLES:
        fks = inspect(connection).get_foreign_keys(table, schema=name)
        assert not [fk for fk in fks if "prediction_id" in fk["constrained_columns"]], table


def test_new_rows_get_a_creation_time_and_the_database_refuses_untraceable_rows(schema):
    connection, _ = schema
    _upgrade_02(connection)
    _seed(connection)
    _run(connection, _migration().upgrade)
    fill = (
        "INSERT INTO sim_fills (portfolio_id, session_date, security_id, symbol, policy, horizon_record_id, rule_ref, "
        "prediction_id, provenance, rule_version, qty, price, charges, cost) VALUES (1, '{day}', 1, 'X', '{policy}', "
        "{record}, {ref}, {pred}, {prov}, 'v', 1, 1, 0, 1)"
    )
    # a Brain-plan row cites a stored prediction and its class, and no horizon record
    connection.execute(
        text(
            fill.format(
                day="2026-12-03",
                policy="brain_filtered",
                record="NULL",
                ref="NULL",
                pred="77",
                prov="'unverified'",
            )
        )
    )
    assert connection.execute(
        text("SELECT created_at IS NOT NULL FROM sim_fills WHERE prediction_id = 77")
    ).scalar()
    for day, policy, record, ref, pred, prov in (
        ("2026-12-04", "model_only", "1", "NULL", "77", "'unverified'"),  # both a record and a prediction
        ("2026-12-04", "model_only", "NULL", "NULL", "NULL", "NULL"),  # neither
        ("2026-12-04", "model_only", "NULL", "NULL", "77", "NULL"),  # a prediction without its class
        ("2026-12-04", "model_only", "NULL", "NULL", "77", "'guessed'"),  # an unknown class
        (
            "2026-12-04",
            "momentum",
            "NULL",
            "'momentum-20d-top5:v1'",
            "77",
            "'unverified'",
        ),  # momentum citing one
    ):
        _refused(
            connection, fill.format(day=day, policy=policy, record=record, ref=ref, pred=pred, prov=prov)
        )
    block = (
        "INSERT INTO sim_blocks (portfolio_id, session_date, seq, security_id, symbol, policy, prediction_id, provenance, "
        "rule_version, reason, cause) VALUES (1, '2026-12-03', {seq}, 1, 'X', 'brain_filtered', 5, 'unverified', 'v', 'r', '{cause}')"
    )
    connection.execute(text(block.format(seq=0, cause="risk_gate")))
    _refused(connection, block.format(seq=1, cause="luck"))
    day = (
        "INSERT INTO sim_days (portfolio_id, session_date, cash, equity, halted, rule_version, research_only, market_mode_source) "
        "VALUES (1, '{day}', 1, 1, false, 'v', false, '{source}')"
    )
    connection.execute(text(day.format(day="2026-12-03", source="derived")))
    _refused(connection, day.format(day="2026-12-04", source="guessed"))
    _refused(
        connection,
        "INSERT INTO sim_runs (run_key, rule_version, research_config_version, research_only, horizon_days, run_kind) "
        "VALUES ('k', 'v', 'c', false, 15, 'someday')",
    )
    brain_day = (
        "INSERT INTO sim_brain_days (portfolio_id, session_date, banner, mode_source, approved, held_back, dropped) "
        "VALUES (1, '2026-12-03', 'NORMAL', '{source}', '[]', '[]', '{{}}')"
    )
    connection.execute(text(brain_day.format(source="recorded")))
    assert connection.execute(text("SELECT created_at IS NOT NULL FROM sim_brain_days")).scalar()
    _refused(connection, brain_day.format(source="recorded"))  # one Brain day per portfolio and session


def test_downgrade_removes_only_what_it_added_and_up_down_up_works(schema):
    connection, name = schema
    _upgrade_02(connection)
    _seed(connection)
    before = {t: set(_columns(connection, name, t)) for t in (*STAMPED, "sim_runs")}
    migration = _migration()
    _run(connection, migration.upgrade)
    _run(connection, migration.downgrade)
    assert {t: set(_columns(connection, name, t)) for t in before} == before
    assert "sim_brain_days" not in set(inspect(connection).get_table_names(schema=name))
    # the old trace check is back: a model row must name its horizon record again
    _refused(
        connection,
        "INSERT INTO sim_fills (portfolio_id, session_date, security_id, symbol, policy, rule_version, qty, price, charges, cost) "
        "VALUES (1, '2026-12-05', 1, 'X', 'model_only', 'v', 1, 1, 0, 1)",
    )
    assert connection.execute(text("SELECT count(*) FROM sim_fills")).scalar() == 1  # the old row survived
    _run(connection, migration.upgrade)
    assert "sim_brain_days" in set(inspect(connection).get_table_names(schema=name))
    assert "prediction_id" in _columns(connection, name, "sim_fills")
