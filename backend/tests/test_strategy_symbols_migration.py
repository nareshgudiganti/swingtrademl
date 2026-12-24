# ruff: noqa: E501 (long lines in test code)
"""The strategy_symbol_snapshots migration (stratsym01): up, down, up, add-only, and the same columns as the model.

Runs in a private schema of the test database and is rolled back at the end, so nothing public is touched.
"""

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
from swing_trade_ml.db.base import Base

BACKEND = Path(__file__).resolve().parents[1]
NAME = "mig_strategy_symbols_test"
TABLE = "strategy_symbol_snapshots"
INSERT = f"INSERT INTO {TABLE} (snapshot_date, strategies) VALUES ('2026-12-24', '[]')"


def _migration():
    path = next((BACKEND / "alembic" / "versions").glob("*_strategy_symbol_snapshots.py"))
    spec = importlib.util.spec_from_file_location("strategy_symbols_mig", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def connection(db_engine):
    conn = db_engine.connect()
    transaction = conn.begin()
    conn.execute(text(f'DROP SCHEMA IF EXISTS "{NAME}" CASCADE'))
    conn.execute(text(f'CREATE SCHEMA "{NAME}"'))
    conn.execute(text(f'SET LOCAL search_path TO "{NAME}"'))
    try:
        yield conn
    finally:
        transaction.rollback()
        conn.close()


def _run(connection, fn):
    with Operations.context(MigrationContext.configure(connection)):
        fn()


def _refused(connection, statement, match):
    nested = connection.begin_nested()
    with pytest.raises(DBAPIError, match=match):
        connection.execute(text(statement))
    nested.rollback()


def test_chain_and_single_head():
    assert (_migration().revision, _migration().down_revision) == ("stratsym01", "scanatt01")
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    script = ScriptDirectory.from_config(config)
    (head,) = script.get_heads()
    assert "stratsym01" in {r.revision for r in script.iterate_revisions(head, "base")}


def test_up_down_up_adds_one_table_matching_the_model_and_removes_it(connection):
    _run(connection, _migration().upgrade)
    assert set(inspect(connection).get_table_names(schema=NAME)) == {TABLE}
    built = {c["name"]: c["nullable"] for c in inspect(connection).get_columns(TABLE, schema=NAME)}
    model = {c.name: c.nullable for c in Base.metadata.tables[TABLE].columns}
    assert built == model

    _run(connection, _migration().downgrade)
    assert inspect(connection).get_table_names(schema=NAME) == []
    functions = connection.execute(
        text(
            "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = :n"
        ),
        {"n": NAME},
    ).scalar_one()
    assert functions == 0

    _run(connection, _migration().upgrade)
    assert set(inspect(connection).get_table_names(schema=NAME)) == {TABLE}


def test_rows_are_add_only_and_one_per_day(connection):
    _run(connection, _migration().upgrade)
    connection.execute(text(INSERT))
    _refused(connection, INSERT, "pk_strategy_symbol_snapshots")
    _refused(connection, f"UPDATE {TABLE} SET strategies = '[1]'", "append-only")
    _refused(connection, f"DELETE FROM {TABLE}", "append-only")
    _refused(connection, f"TRUNCATE {TABLE}", "append-only")
