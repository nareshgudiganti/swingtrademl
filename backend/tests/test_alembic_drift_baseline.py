"""scripts/check_alembic_drift.py: new model/migration drift fails, known drift (the baseline) is allowed.

The comparison logic is tested on synthetic autogenerate output. The last test runs the real comparison, but
only against a database that `alembic upgrade head` has built (the CI migration step builds one); the suite's
own database is built with create_all() and is skipped.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import sqlalchemy as sa

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_alembic_drift.py"


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("check_alembic_drift", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _default(sql: str):
    return sa.schema.DefaultClause(sa.text(sql))


def _diffs():
    t = sa.Table("things", sa.MetaData(), sa.Column("a", sa.Integer), sa.Column("b", sa.Integer))
    uq = sa.UniqueConstraint(t.c.a, name="uq_things_a")
    return [
        [("modify_default", None, "things", "a", {}, _default("now()"), None)],
        [("modify_nullable", None, "things", "b", {}, False, True)],
        ("add_constraint", uq),
    ]


def test_records_are_flat_categorised_and_sorted(script):
    records = script.to_records(_diffs())
    assert [(r["category"], r["kind"], r["table"], r["column"]) for r in records] == [
        ("#423 server default", "modify_default", "things", "a"),
        ("#424 nullability", "modify_nullable", "things", "b"),
        ("#425 constraint/index naming", "add_constraint", "things", "uq_things_a"),
    ]
    assert "now()" in records[0]["detail"] and "nullable=False" in records[1]["detail"]


def test_the_known_differences_pass(script):
    records = script.to_records(_diffs())
    assert script.compare(records, records) == ([], [])


def test_a_new_difference_fails_and_is_named(script):
    baseline = script.to_records(_diffs())
    extra = script.to_records([[("modify_nullable", None, "orders", "qty", {}, True, False)]])
    new, fixed = script.compare(baseline + extra, baseline)
    assert [(r["kind"], r["table"], r["column"]) for r in new] == [("modify_nullable", "orders", "qty")]
    assert fixed == []


def test_a_fixed_difference_is_reported_not_failed(script):
    baseline = script.to_records(_diffs())
    new, fixed = script.compare(baseline[1:], baseline)
    assert new == []
    assert [(r["kind"], r["table"], r["column"]) for r in fixed] == [("modify_default", "things", "a")]


def test_an_unknown_kind_is_still_a_difference(script):
    (record,) = script.to_records([("something_new", 1, 2)])
    assert record["category"] == "uncategorized"
    new, _ = script.compare([record], [])
    assert len(new) == 1


def test_a_recorded_difference_does_not_excuse_a_changed_value(script):
    """Baseline: default 'owner' in the database vs none in the model. If the model default becomes
    'everyone' the difference is a different one and must fail."""
    recorded = script.to_records([[("modify_default", None, "t", "c", {}, _default("'owner'"), None)]])
    now_everyone = ("modify_default", None, "t", "c", {}, _default("'owner'"), _default("'everyone'"))
    changed = script.to_records([[now_everyone]])
    assert script.compare(recorded, recorded) == ([], [])
    new, fixed = script.compare(changed, recorded)
    assert len(new) == 1 and "everyone" in new[0]["detail"]
    assert len(fixed) == 1


def _constraint_record(script, kind: str, obj) -> dict:
    (record,) = script.to_records([(kind, obj)])
    return record


def test_a_named_constraint_moved_to_another_column_is_a_new_difference(script):
    """Baseline: unique constraint uq_things_x on column a is missing in the database. If the model moves that
    same named constraint to column b it is a different difference and must fail (Codex round 3)."""
    t = sa.Table("things", sa.MetaData(), sa.Column("a", sa.Integer), sa.Column("b", sa.Integer))
    on_a = _constraint_record(script, "add_constraint", sa.UniqueConstraint(t.c.a, name="uq_things_x"))
    on_b = _constraint_record(script, "add_constraint", sa.UniqueConstraint(t.c.b, name="uq_things_x"))
    assert script.compare([on_a], [on_a]) == ([], [])
    new, fixed = script.compare([on_b], [on_a])
    assert len(new) == 1 and len(fixed) == 1


def test_an_index_with_the_same_name_but_another_definition_is_a_new_difference(script):
    t = sa.Table("things", sa.MetaData(), sa.Column("a", sa.Integer), sa.Column("b", sa.Integer))
    plain = _constraint_record(script, "add_index", sa.Index("ix_things_x", t.c.a))
    unique = _constraint_record(script, "add_index", sa.Index("ix_things_x", t.c.a, unique=True))
    other_col = _constraint_record(script, "add_index", sa.Index("ix_things_x", t.c.b))
    assert script.compare([plain], [plain]) == ([], [])
    for changed in (unique, other_col):
        new, fixed = script.compare([changed], [plain])
        assert len(new) == 1 and len(fixed) == 1


def test_composite_column_order_and_check_text_and_foreign_keys_are_part_of_the_definition(script):
    t = sa.Table("things", sa.MetaData(), sa.Column("a", sa.Integer), sa.Column("b", sa.Integer))
    ab = _constraint_record(script, "add_constraint", sa.UniqueConstraint(t.c.a, t.c.b, name="uq_x"))
    ba = _constraint_record(script, "add_constraint", sa.UniqueConstraint(t.c.b, t.c.a, name="uq_x"))
    assert script.key(ab) != script.key(ba)
    checks = []
    for rule in ("a > 0", "a > 5"):
        table = sa.Table("checked", sa.MetaData(), sa.Column("a", sa.Integer))
        check = sa.CheckConstraint(rule, name="ck_x")
        table.append_constraint(check)
        checks.append(_constraint_record(script, "add_constraint", check))
    c1, c2 = checks
    assert script.key(c1) != script.key(c2)
    meta = sa.MetaData()
    sa.Table("parents", meta, sa.Column("id", sa.Integer, primary_key=True))
    kids = sa.Table("kids", meta, sa.Column("parent_id", sa.Integer))
    fk1 = sa.ForeignKeyConstraint(["parent_id"], ["parents.id"], name="fk_x", ondelete="CASCADE")
    fk2 = sa.ForeignKeyConstraint(["parent_id"], ["parents.id"], name="fk_x", ondelete="SET NULL")
    kids.append_constraint(fk1)
    r1 = _constraint_record(script, "add_constraint", fk1)
    kids2 = sa.Table("kids", sa.MetaData(), sa.Column("parent_id", sa.Integer))
    sa.Table("parents", kids2.metadata, sa.Column("id", sa.Integer, primary_key=True))
    kids2.append_constraint(fk2)
    r2 = _constraint_record(script, "add_constraint", fk2)
    assert script.key(r1) != script.key(r2)


def test_the_migrated_database_test_never_uses_the_create_all_fixture():
    """create_all() would create a model table a migration forgot and hide the omission (Codex round 3)."""
    import inspect

    params = inspect.signature(test_no_new_drift_on_a_migrated_database).parameters
    assert "db_engine" not in params and "db_session" not in params and "client" not in params


def test_head_check_needs_exactly_the_heads(script):
    assert script.at_head(["a"], ["a"])
    assert script.at_head(["b", "a"], ["a", "b"])
    assert not script.at_head([], ["a"])  # an empty or create_all() database
    assert not script.at_head(["old"], ["new"])
    assert not script.at_head(["a"], ["a", "b"])


def test_baseline_generation_refuses_a_database_not_at_the_head(script, monkeypatch, tmp_path, capsys):
    target = tmp_path / "baseline.json"
    monkeypatch.setattr(script, "BASELINE", target)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:SynthPw-12345@localhost:5433/synth_test")
    monkeypatch.setattr(script, "database_revisions", lambda url: [])
    monkeypatch.setattr(script, "migration_heads", lambda: ["abc123"])

    def boom(url):
        raise AssertionError("the comparison must not run on a database that is not at the head")

    monkeypatch.setattr(script, "current_differences", boom)
    from swing_trade_ml.core.config import settings

    monkeypatch.setattr(settings, "DATABASE_URL", os.environ["DATABASE_URL"], raising=False)
    assert script.main(["--write-baseline"]) == 2
    assert not target.exists()
    assert "SynthPw-12345" not in capsys.readouterr().err


def _run_script(env_extra: dict[str, str]):
    env = {k: v for k, v in os.environ.items() if k not in {"API_KEY", "JWT_SECRET_KEY", "TRADING_MODE"}}
    env.update(env_extra)
    env["PYTHONPATH"] = str(SCRIPT.parent.parent / "src")
    return subprocess.run([sys.executable, str(SCRIPT)], env=env, capture_output=True, text=True, timeout=120)


def test_the_database_guard_runs_before_settings_and_prints_no_credential():
    key = "-".join(["synthetic", "api", "key", "for", "tests"])  # a fake, built at runtime
    out = _run_script(
        {
            "ENVIRONMENT": "production",
            "API_KEY": key,
            "DATABASE_URL": "postgresql+psycopg://u:SynthPw-98765@db.example.com:5432/prod",
        }
    )
    assert out.returncode == 2
    assert key not in out.stdout + out.stderr and "SynthPw-98765" not in out.stdout + out.stderr


def test_a_settings_failure_prints_no_credential():
    key = "-".join(["synthetic", "api", "key", "for", "tests"])  # a fake, built at runtime
    out = _run_script(
        {
            "ENVIRONMENT": "production",
            "API_KEY": key,
            "DATABASE_URL": "postgresql+psycopg://u:SynthPw-98765@localhost:5433/synth_test",
        }
    )
    assert out.returncode == 2
    assert key not in out.stdout + out.stderr and "SynthPw-98765" not in out.stdout + out.stderr


BASELINE_FILE = SCRIPT.parent.parent / "tests" / "alembic_baseline.json"


def test_the_committed_baseline_is_well_formed_and_sorted(script):
    if (
        not BASELINE_FILE.exists()
    ):  # not generated yet: generating it needs an owner-approved migrated database
        pytest.skip("tests/alembic_baseline.json has not been generated yet")
    doc = json.loads(BASELINE_FILE.read_text(encoding="utf-8"))
    rows = doc["differences"]
    assert rows and all({"kind", "table", "column", "category", "detail"} <= set(r) for r in rows)
    assert len({script.key(r) for r in rows}) == len(rows)  # no duplicates
    assert sum(doc["counts"].values()) == len(rows)
    assert all(r["category"] != "uncategorized" for r in rows)  # every known item is filed under an issue


def test_no_new_drift_on_a_migrated_database(script):
    """Deliberately does NOT use the `db_engine` fixture: it runs create_all(), which would create any model
    table a migration forgot and hide that omission before Alembic compares the schemas. This test only reads
    the database, through the script's own functions, so it sees the schema exactly as the migrations left it.
    (The authoritative gate is the script itself, run right after `alembic upgrade head`; the suite's other
    tests call create_all() on the same database, so run this check first or on its own.)"""
    if not BASELINE_FILE.exists():
        pytest.skip("tests/alembic_baseline.json has not been generated yet")
    from swing_trade_ml.core.config import settings

    revisions = script.database_revisions(settings.DATABASE_URL)
    if not revisions:
        pytest.skip("this database was built by create_all(), not by `alembic upgrade head`")
    if not script.at_head(revisions, script.migration_heads()):
        pytest.skip("the database is not at the migration head")
    new, _fixed = script.compare(script.current_differences(settings.DATABASE_URL), script.load_baseline())
    assert new == [], "new model/migration drift: " + "; ".join(
        f"{r['kind']} {r['table']}.{r['column']}" for r in new
    )
