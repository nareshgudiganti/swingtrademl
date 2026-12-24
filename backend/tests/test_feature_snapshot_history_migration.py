# ruff: noqa: E501 (long lines in test code)
"""The feature_snapshot_history migration (featsnaphist01): up, down, up, append-only, same columns as the model.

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
NAME = "mig_feature_snapshot_history_test"
TABLE = "feature_snapshot_history"
INSERT = (
    f"INSERT INTO {TABLE} (snapshot_id, symbol, bar_date, feature_set_version, close, features, reason, corrected_from, content_hash) "
    "VALUES (1, 'X', '2026-12-14', 'fs1', 1.0, '{}', 'price_correction', '2026-12-14', 'h')"
)


def _migration():
    path = next((BACKEND / "alembic" / "versions").glob("*_feature_snapshot_history.py"))
    spec = importlib.util.spec_from_file_location("feature_snapshot_history_mig", path)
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


def _refused(connection, statement, match="append-only"):
    nested = connection.begin_nested()
    with pytest.raises(DBAPIError, match=match):
        connection.execute(text(statement))
    nested.rollback()


def _indexes(connection):
    return {i["name"]: i["column_names"] for i in inspect(connection).get_indexes(TABLE, schema=NAME)}


def test_chain_and_single_head():
    assert (_migration().revision, _migration().down_revision) == ("featsnaphist01", "stratsym01")
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    script = ScriptDirectory.from_config(config)
    (head,) = script.get_heads()
    assert "featsnaphist01" in {r.revision for r in script.iterate_revisions(head, "base")}


def test_up_down_up_adds_one_table_matching_the_model_and_removes_it(connection):
    _run(connection, _migration().upgrade)
    assert set(inspect(connection).get_table_names(schema=NAME)) == {TABLE}
    model = Base.metadata.tables[TABLE]
    built = {c["name"]: c["nullable"] for c in inspect(connection).get_columns(TABLE, schema=NAME)}
    assert built == {c.name: c.nullable for c in model.columns}
    assert _indexes(connection) == {i.name: [c.name for c in i.columns] for i in model.indexes}
    assert inspect(connection).get_foreign_keys(TABLE, schema=NAME) == []

    _run(connection, _migration().downgrade)
    assert inspect(connection).get_table_names(schema=NAME) == []
    left = connection.execute(
        text(
            "SELECT (SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = :n)"
            " + (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = :n)"
        ),
        {"n": NAME},
    ).scalar_one()
    assert left == 0

    _run(connection, _migration().upgrade)
    assert set(inspect(connection).get_table_names(schema=NAME)) == {TABLE}


def test_update_delete_and_truncate_are_refused(connection):
    _run(connection, _migration().upgrade)
    connection.execute(text(INSERT))
    connection.execute(text(INSERT))  # repeated copies of one row are allowed
    _refused(connection, f"UPDATE {TABLE} SET close = 2")
    _refused(connection, f"DELETE FROM {TABLE}")
    _refused(connection, f"TRUNCATE {TABLE}")
    assert connection.execute(text(f"SELECT count(*) FROM {TABLE}")).scalar_one() == 2
