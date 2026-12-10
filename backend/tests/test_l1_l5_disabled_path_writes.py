"""#697 parity statement: every write that is still performed with BRAIN_MULTI_HORIZON off, after L1-L5.

Nobody may say "the disabled path is identical" without this list. It is the same list as
docs/architecture/697-disabled-path-writes.md, and this file checks it against the code and the database:

1. Migrations that apply on deploy (four new tables, nothing existing altered, nothing backfilled).
2. One `position_policies` row for each new position (the only runtime write).
3. Everything else L1-L5 added does not run, write or read while the switch is off.

Synthetic data only.
"""

from __future__ import annotations

import ast
import importlib.util
import re
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select, text

import test_brain_l1_parity as l1
from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain import horizon_memory, horizon_outcomes, horizon_scores, service
from swing_trade_ml.brain.module import Mode
from swing_trade_ml.brain.runner import execute
from swing_trade_ml.core.config import settings
from swing_trade_ml.db.base import Base
from swing_trade_ml.db.models.position_policy import PositionPolicy
from swing_trade_ml.db.models.trading import Position
from swing_trade_ml.services import execution, position_policy
from test_l5_disabled_path_verification import (
    _book,
    _offline,  # noqa: F401
)

BACKEND = Path(__file__).resolve().parents[1]
SRC = BACKEND / "src" / "swing_trade_ml"
DOC = BACKEND.parent / "docs" / "architecture" / "697-disabled-path-writes.md"

# The complete list. A change to it is a change to the disabled path and needs the owner.
MIGRATIONS = {  # revision -> (table it creates, existing tables it touches)
    "brainhz01": ("brain_horizon_decisions", ()),
    "brainhzout01": ("brain_horizon_outcomes", ()),
    "pospolicy01": ("position_policies", ()),
    "brainhzmem01": ("brain_horizon_experience", ("brain_horizon_decisions",)),  # its own L1 table, 2 columns
}
NEW_TABLES = {t for t, _ in MIGRATIONS.values()}
RUNTIME_WRITES = {"position_policies": "one row per new position (services/position_policy.py)"}
# Only these source files may name the new tables' models: writers, their gates, and the model definitions.
MODEL_USERS = {
    "brain/horizon_memory.py",
    "brain/horizon_outcomes.py",
    "brain/service.py",
    "db/models/brain.py",
    "db/models/position_policy.py",
    "db/models/__init__.py",
    "services/position_policy.py",
    "services/identity/consumers.py",  # read-only: maps a Brain decision, outcome or position to its stock (#390 S1); never writes
    "services/identity/intelligence_reads.py",  # read-only: bulk Brain assessments, outcomes and case-memory counts for the stock intelligence read (#390 S4); never writes
    "services/identity/daily.py",  # read-only: links a Brain assessment to its stock, session and records (#390 S2); never writes
    "services/similar_case_evidence.py",  # read-only: counts and dates of 5-day case memory and finished outcomes for the idea cards (feature 3); never writes; empty while the switch is off
}


def _migration(revision: str):
    path = next(
        p
        for p in (BACKEND / "alembic" / "versions").glob("*.py")
        if f'revision: str = "{revision}"' in p.read_text("utf-8")
    )
    spec = importlib.util.spec_from_file_location(f"mig_{revision}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return path, module


@pytest.mark.parametrize("revision", MIGRATIONS)
def test_each_migration_only_adds_and_touches_nothing_that_exists(revision):
    path, module = _migration(revision)
    created, touched = MIGRATIONS[revision]
    upgrade = next(
        n
        for n in ast.parse(path.read_text("utf-8")).body
        if isinstance(n, ast.FunctionDef) and n.name == "upgrade"
    )
    calls = [
        n.func.attr
        for n in ast.walk(upgrade)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and isinstance(n.func.value, ast.Name)
        and n.func.value.id == "op"
    ]
    assert set(calls) <= {"create_table", "create_index", "add_column", "f"}, (
        calls
    )  # f = a constraint name  # no alter, drop, execute, insert
    assert calls.count("create_table") == 1 and created == module.TABLE
    source = path.read_text("utf-8")
    added_to = set(re.findall(r"op\.add_column\((\w+)", source))
    resolved = {getattr(module, name) for name in added_to}
    assert resolved <= set(touched), resolved  # a column only ever goes onto an L1 table
    assert "op.execute" not in source and "bulk_insert" not in source  # nothing is copied or backfilled


def test_the_four_migrations_are_one_chain_that_ends_the_history():
    revisions = {r: _migration(r)[1].down_revision for r in MIGRATIONS}
    assert revisions["brainhzout01"] == "brainhz01"
    assert revisions["pospolicy01"] == "brainhzout01"
    assert revisions["brainhzmem01"] == "pospolicy01"
    assert revisions["brainhz01"] == "growwsecid01"  # the last migration that existed before L1


def test_the_new_tables_are_exactly_the_documented_four():
    tables = {t.name for t in Base.metadata.sorted_tables}
    assert tables >= NEW_TABLES
    assert {n for n in tables if n.startswith("brain_horizon_")} | {"position_policies"} == NEW_TABLES


def test_new_tables_have_no_reader_outside_their_writers():
    users = {
        p.relative_to(SRC).as_posix()
        for p in SRC.rglob("*.py")
        if re.search(r"BrainHorizon(Decision|Outcome|Experience)|PositionPolicy", p.read_text("utf-8"))
    }
    assert users == MODEL_USERS
    # No SQL string or table-name reference reaches them from an API route, screen, alert or trading module.
    for p in SRC.rglob("*.py"):
        rel = p.relative_to(SRC).as_posix()
        if rel in MODEL_USERS or rel.startswith("brain/horizon") or rel.startswith("alembic"):
            continue
        lines = p.read_text("utf-8").splitlines()
        text_ = "\n".join(line for line in lines if not line.lstrip().startswith("#"))
        for table in NEW_TABLES:
            assert table not in text_, (rel, table)


def _counts(db) -> dict[str, int]:
    return {
        t.name: db.execute(select(func.count()).select_from(t)).scalar_one()
        for t in Base.metadata.sorted_tables
    }


def test_the_only_runtime_write_is_one_position_policies_row_per_new_position(db_session):
    before = _counts(db_session)
    case = _book(db_session, "PAR")
    db_session.refresh(case["position"])
    middle = _counts(db_session)
    new = {t: middle[t] - before[t] for t in NEW_TABLES}
    assert new == {
        "brain_horizon_decisions": 0,
        "brain_horizon_outcomes": 0,
        "brain_horizon_experience": 0,
        "position_policies": 1,
    }
    # Exits, a part-sale and a close write nothing to any new table either.
    from swing_trade_ml.db.models.market import Quote

    quote = db_session.execute(select(Quote).where(Quote.instrument_id == case["inst"].id)).scalar_one()
    for price in (1000.5 * 1.06, 1000.5 * 0.9):
        quote.last_price = price
        db_session.commit()
        execution.check_exits(db_session)
    after = _counts(db_session)
    assert {t: after[t] - middle[t] for t in NEW_TABLES} == dict.fromkeys(NEW_TABLES, 0)
    assert db_session.get(Position, case["position"].id).status.value == "CLOSED"


def test_a_brain_run_stored_with_the_switch_off_writes_no_horizon_row(db_session, monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_MULTI_HORIZON", False)
    monkeypatch.setattr(settings, "BRAIN_DECISION_EVIDENCE", True)
    monkeypatch.setattr(settings, "BRAIN_SECTOR_GATE_TOP_N", 0)
    monkeypatch.setattr(settings, "BRAIN_PLAYBOOK_GATE", False)
    before = _counts(db_session)
    l1.stored(db_session, "engine")  # the real engine and the service's own _store
    after = _counts(db_session)
    assert {t: after[t] - before[t] for t in NEW_TABLES} == dict.fromkeys(NEW_TABLES, 0)
    assert after["brain_decisions"] > before["brain_decisions"]  # the run itself was stored as always


def test_the_gated_writers_do_not_run_with_the_switch_off(db_session, monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_MULTI_HORIZON", False)

    def forbidden(*a, **kw):
        raise AssertionError("a multi-horizon path ran with the switch off")

    # Grading: the weekly job and the CLI both ask this one function, which answers None.
    monkeypatch.setattr(horizon_outcomes, "grade_pending", forbidden)
    assert horizon_outcomes.grade_if_enabled(db_session, datetime.now(UTC)) is None

    # The nightly after-run jobs: the extra horizon rebuild is not in the list.
    called = []
    monkeypatch.setattr(horizon_memory, "rebuild_from_reader", lambda *a, **kw: called.append("horizon"))
    modes = {"M04": Mode.ON, "M05": Mode.ON, "M09": Mode.ON}
    from swing_trade_ml.brain.modules.m04_situations import store as episodes
    from swing_trade_ml.brain.modules.m05_memory import store as memory
    from swing_trade_ml.brain.modules.m09_learn import scoring as learning

    monkeypatch.setattr(episodes, "sync_from_reader", lambda *a, **kw: called.append("M04"))
    monkeypatch.setattr(memory, "rebuild_from_reader", lambda *a, **kw: called.append("M05"))
    monkeypatch.setattr(learning, "score_pending_from_reader", lambda *a, **kw: called.append("M09"))
    service._sync_episodes(db_session, object(), service.REGISTRY, modes)
    assert "horizon" not in called
    called.clear()
    monkeypatch.setattr(settings, "BRAIN_MULTI_HORIZON", True)  # control: the same call does run it when on
    service._sync_episodes(db_session, object(), service.REGISTRY, modes)
    assert "horizon" in called

    # The runner: a request with the switch off never reaches the horizon readers.
    monkeypatch.setattr(horizon_memory, "attach", forbidden)
    monkeypatch.setattr(horizon_scores, "score", forbidden)
    request = l1.request(universe=l1.SYMBOLS)
    assert request.multi_horizon is False
    reader = l1.FakeReader(symbols=l1.SYMBOLS, probabilities=l1.SCORES, model=l1.FAKE_MODEL)
    ctx = execute(
        replace(request, run_id="parity"),
        reader,
        l1.registry(
            l1.fresh_quality(), l1.normal_market_judge(), l1.allow_all_risk_gate(), l1.DecisionEngine
        ),
        {},
    )
    assert not ctx.horizon_decisions and not ctx.horizon_opinions and not ctx.horizon_recalls
    assert isinstance(ctx.request, c.RunRequest)


def test_a_migration_upgrade_backfills_no_record_for_positions_that_exist(db_engine):
    _path, mig = _migration("pospolicy01")
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    with db_engine.connect() as connection:
        transaction = connection.begin()
        try:
            connection.execute(text('CREATE SCHEMA "mig_par_test"'))
            connection.execute(text('SET LOCAL search_path TO "mig_par_test"'))
            connection.execute(text("CREATE TABLE positions (id bigint primary key)"))
            connection.execute(text("INSERT INTO positions VALUES (1), (2), (3)"))
            with Operations.context(MigrationContext.configure(connection)):
                mig.upgrade()
            assert connection.execute(text(f"SELECT count(*) FROM {mig.TABLE}")).scalar_one() == 0
            assert connection.execute(text("SELECT count(*) FROM positions")).scalar_one() == 3
        finally:
            transaction.rollback()


def test_the_document_lists_every_write_this_file_checks():
    body = DOC.read_text("utf-8")
    for revision, (table, _) in MIGRATIONS.items():
        assert revision in body and table in body, (revision, table)
    for table in RUNTIME_WRITES:
        assert table in body
    assert "services/position_policy.py" in body
    assert position_policy.record.__module__ == "swing_trade_ml.services.position_policy"
    assert PositionPolicy.__tablename__ == "position_policies"
