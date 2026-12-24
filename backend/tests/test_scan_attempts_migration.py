# ruff: noqa: E501 (long lines in test code)
"""The scan_attempts migration (scanatt01): up, down, add-only, and the same columns as the model.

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
NAME = "mig_scan_attempts_test"
INSERT = (
    "INSERT INTO scan_attempts (target_session, scan_key, triggered_by, state) "
    "VALUES ('2026-12-24', 'v1:2026-12-24', 'scheduled', '{state}')"
)


def _migration():
    path = next((BACKEND / "alembic" / "versions").glob("*_scan_attempts.py"))
    spec = importlib.util.spec_from_file_location("scan_attempts_mig", path)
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
    assert (_migration().revision, _migration().down_revision) == ("scanatt01", "capreg01")
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    script = ScriptDirectory.from_config(config)
    (head,) = script.get_heads()
    assert "scanatt01" in {r.revision for r in script.iterate_revisions(head, "base")}


def test_upgrade_adds_one_table_matching_the_model_and_downgrade_removes_it(connection):
    _run(connection, _migration().upgrade)
    assert set(inspect(connection).get_table_names(schema=NAME)) == {"scan_attempts"}
    built = {c["name"]: c["nullable"] for c in inspect(connection).get_columns("scan_attempts", schema=NAME)}
    model = {c.name: c.nullable for c in Base.metadata.tables["scan_attempts"].columns}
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


def test_rows_are_add_only_states_are_fixed_and_there_is_no_horizon_limit(connection):
    _run(connection, _migration().upgrade)
    for state in ("waiting", "running", "partial", "complete", "gave_up", "interrupted", "error"):
        connection.execute(text(INSERT.format(state=state)))
    _refused(connection, INSERT.format(state="nonsense"), "ck_scan_attempts_state")
    _refused(connection, "UPDATE scan_attempts SET state = 'complete'", "append-only")
    _refused(connection, "DELETE FROM scan_attempts", "append-only")
    _refused(connection, "TRUNCATE scan_attempts", "append-only")
    assert "horizon_days" not in Base.metadata.tables["scan_attempts"].columns
