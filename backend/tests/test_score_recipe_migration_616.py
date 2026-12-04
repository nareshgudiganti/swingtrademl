# ruff: noqa: E501 (long lines in test code)
"""#616 row 5: migration scorerecipe01 (recipe columns, prediction_revisions, frozen evaluated predictions).

Runs in a private schema of the test database on top of stand-ins for the tables it touches, rolled back at the
end, so nothing public is touched. The full from-empty round trip is run separately (see the PR).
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

BACKEND = Path(__file__).resolve().parents[1]
VERSIONS = BACKEND / "alembic" / "versions"


def _mig():
    spec = importlib.util.spec_from_file_location(
        "score_recipe_mig", next(VERSIONS.glob("*_score_recipe.py"))
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(connection, fn):
    with Operations.context(MigrationContext.configure(connection)):
        fn()


@pytest.fixture()
def schema(db_engine):
    connection = db_engine.connect()
    transaction = connection.begin()
    name = "mig_score_recipe_test"
    connection.execute(text(f'DROP SCHEMA IF EXISTS "{name}" CASCADE'))
    connection.execute(text(f'CREATE SCHEMA "{name}"'))
    connection.execute(text(f'SET LOCAL search_path TO "{name}"'))
    connection.execute(text("CREATE TABLE ml_models (id serial primary key)"))
    connection.execute(text("CREATE TABLE instruments (id serial primary key)"))
    connection.execute(
        text(
            "CREATE TABLE predictions (id bigserial primary key, model_id int, instrument_id int, ts timestamptz, "
            "predicted_class int, probability float, price_at_prediction float, features json, "
            "actual_return float, was_correct boolean, evaluated_at timestamptz)"
        )
    )
    connection.execute(text("CREATE TABLE score_ledger (id bigserial primary key, score float)"))
    connection.execute(text("INSERT INTO ml_models (id) VALUES (1)"))
    connection.execute(text("INSERT INTO instruments (id) VALUES (1)"))
    connection.execute(text("INSERT INTO score_ledger (id, score) VALUES (1, 0.5)"))
    connection.execute(
        text(
            "INSERT INTO predictions (id, model_id, instrument_id, ts, predicted_class, probability, price_at_prediction, features) "
            "VALUES (1, 1, 1, now(), 1, 0.8, 100, '{\"f1\": 0.8}'), (2, 1, 1, now(), 1, 0.6, 100, '{\"f1\": 0.6}')"
        )
    )
    connection.execute(text("UPDATE predictions SET evaluated_at = now(), was_correct = true WHERE id = 2"))
    try:
        yield connection, name
    finally:
        transaction.rollback()
        connection.close()


def _refused(connection, statement, match):
    nested = connection.begin_nested()
    with pytest.raises(DBAPIError, match=match):
        connection.execute(text(statement))
    nested.rollback()


def _columns(connection, name, table):
    return {c["name"] for c in inspect(connection).get_columns(table, schema=name)}


def test_chain_and_single_head():
    assert (_mig().revision, _mig().down_revision) == ("scorerecipe01", "growwfills01")
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    script = ScriptDirectory.from_config(config)
    (head,) = script.get_heads()
    assert "scorerecipe01" in {r.revision for r in script.iterate_revisions(head, "base")}


def test_upgrade_adds_columns_and_table_and_leaves_existing_data_alone(schema):
    connection, name = schema
    before = connection.execute(text("SELECT * FROM predictions ORDER BY id")).fetchall()
    _run(connection, _mig().upgrade)
    assert {"recipe_id", "recipe"} <= _columns(connection, name, "score_ledger")
    assert "prediction_revisions" in inspect(connection).get_table_names(schema=name)
    assert connection.execute(text("SELECT score, recipe_id, recipe FROM score_ledger")).one() == (
        0.5,
        None,
        None,
    )
    assert connection.execute(text("SELECT * FROM predictions ORDER BY id")).fetchall() == before
    assert connection.execute(text("SELECT count(*) FROM prediction_revisions")).scalar() == 0


def test_revision_table_is_append_only_and_unique_per_bar_and_revision(schema):
    connection, _ = schema
    _run(connection, _mig().upgrade)
    ins = (
        "INSERT INTO prediction_revisions (model_id, instrument_id, ts, revision, predicted_class, probability, "
        "price_at_prediction, horizon_days) VALUES (1, 1, '2026-12-01', {r}, 1, 0.5, 100, 15)"
    )
    connection.execute(text(ins.format(r=1)))
    _refused(connection, ins.format(r=1), "uq_prediction_revisions_key")
    _refused(connection, ins.format(r=0), "ck_prediction_revisions_revision")
    _refused(
        connection,
        ins.format(r=2).replace(", 100, 15)", ", 100, 0)"),
        "ck_prediction_revisions_horizon_days",
    )
    _refused(
        connection,
        ins.format(r=2)
        .replace(", price_at_prediction, horizon_days)", ", price_at_prediction)")
        .replace(", 100, 15)", ", 100)"),
        "horizon_days",
    )
    _refused(connection, "UPDATE prediction_revisions SET probability = 0.1", "append-only")
    _refused(connection, "DELETE FROM prediction_revisions", "append-only")
    _refused(connection, "TRUNCATE prediction_revisions", "append-only")
    _refused(
        connection,
        "INSERT INTO prediction_revisions (model_id, instrument_id, ts, revision, predicted_class, probability, price_at_prediction, horizon_days) VALUES (99, 1, now(), 1, 1, 0.5, 1, 15)",
        "foreign key",
    )


def test_trigger_refuses_changing_the_score_of_an_evaluated_row(schema):
    connection, _ = schema
    _run(connection, _mig().upgrade)
    for assignment in (
        "probability = 0.1",
        "predicted_class = 0",
        "price_at_prediction = 1",
        "features = '{\"f1\": 0.1}'",
    ):
        _refused(connection, f"UPDATE predictions SET {assignment} WHERE id = 2", "has an outcome")


def test_trigger_still_allows_outcome_columns_and_unevaluated_rows(schema):
    connection, _ = schema
    _run(connection, _mig().upgrade)
    connection.execute(
        text("UPDATE predictions SET probability = 0.1, predicted_class = 0 WHERE id = 1")
    )  # no outcome yet
    connection.execute(
        text("UPDATE predictions SET evaluated_at = now(), actual_return = 0.05 WHERE id = 1")
    )  # the outcome job
    connection.execute(
        text("UPDATE predictions SET actual_return = 0.07, was_correct = false WHERE id = 2")
    )  # outcome cols on a frozen row
    connection.execute(
        text("UPDATE predictions SET probability = 0.6 WHERE id = 2")
    )  # same value: no change, allowed
    assert connection.execute(text("SELECT probability FROM predictions WHERE id = 1")).scalar() == 0.1


def test_downgrade_removes_everything_it_added(schema):
    connection, name = schema
    ledger_before = _columns(connection, name, "score_ledger")
    _run(connection, _mig().upgrade)
    _run(connection, _mig().downgrade)
    assert _columns(connection, name, "score_ledger") == ledger_before
    assert "prediction_revisions" not in inspect(connection).get_table_names(schema=name)
    functions = {
        r[0]
        for r in connection.execute(
            text(
                "SELECT proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = :n"
            ),
            {"n": name},
        )
    }
    assert not {"prediction_revisions_append_only", "predictions_frozen_once_evaluated"} & functions
    connection.execute(text("UPDATE predictions SET probability = 0.1 WHERE id = 2"))  # no guard left
    assert connection.execute(text("SELECT count(*) FROM predictions")).scalar() == 2
    _run(connection, _mig().upgrade)  # and it can go up again
