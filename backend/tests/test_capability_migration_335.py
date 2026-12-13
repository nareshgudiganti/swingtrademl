# ruff: noqa: E501  (long lines in test code)
"""The capability registry migration (#335): one additive step after forward01, matching the models, the
database itself refuses an override state other than 'off', and the downgrade drops exactly the two tables.

Runs in a private schema of the test database (SET LOCAL search_path) and is rolled back at the end."""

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
VERSIONS = BACKEND / "alembic" / "versions"
TABLES = {"capability_overrides", "plan_capabilities"}


def _migration():
    spec = importlib.util.spec_from_file_location("capability_migration_335", next(VERSIONS.glob("*_capability_registry.py")))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def schema(db_engine):
    connection = db_engine.connect()
    transaction = connection.begin()
    name = "mig_capability_test"
    connection.execute(text(f'DROP SCHEMA IF EXISTS "{name}" CASCADE'))
    connection.execute(text(f'CREATE SCHEMA "{name}"'))
    connection.execute(text(f'SET LOCAL search_path TO "{name}"'))
    try:
        yield connection, name
    finally:
        transaction.rollback()
        connection.close()


def _run(connection, fn):
    with Operations.context(MigrationContext.configure(connection)):
        fn()


def _tables(connection, name):
    return set(inspect(connection).get_table_names(schema=name))


def test_it_chains_after_forward01_and_is_the_only_head():
    m = _migration()
    assert (m.revision, m.down_revision) == ("capreg01", "forward01")
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    script = ScriptDirectory.from_config(config)
    (head,) = script.get_heads()
    assert "capreg01" in {r.revision for r in script.iterate_revisions(head, "base")}


def test_upgrade_creates_both_tables_matching_the_models(schema):
    connection, name = schema
    _run(connection, _migration().upgrade)
    assert _tables(connection, name) == TABLES
    insp = inspect(connection)
    for table in TABLES:
        got = {c["name"]: c for c in insp.get_columns(table, schema=name)}
        want = Base.metadata.tables[table].columns
        assert set(got) == {c.name for c in want}, table
        for col in want:
            assert got[col.name]["nullable"] == (col.nullable and not col.primary_key), (table, col.name)
        assert set(insp.get_pk_constraint(table, schema=name)["constrained_columns"]) == {
            c.name for c in want if c.primary_key
        }


def test_the_database_refuses_an_override_that_is_not_off(schema):
    connection, _ = schema
    _run(connection, _migration().upgrade)
    connection.execute(text("INSERT INTO capability_overrides (capability_id, state) VALUES ('picks.view', 'off')"))
    with pytest.raises(DBAPIError), connection.begin_nested():
        connection.execute(text("INSERT INTO capability_overrides (capability_id, state) VALUES ('picks.sizing', 'on')"))


def test_downgrade_drops_only_its_tables_and_up_down_up_works(schema):
    connection, name = schema
    connection.execute(text("CREATE TABLE keep_me (id int)"))
    m = _migration()
    _run(connection, m.upgrade)
    _run(connection, m.downgrade)
    assert _tables(connection, name) == {"keep_me"}
    _run(connection, m.upgrade)
    assert _tables(connection, name) == TABLES | {"keep_me"}
