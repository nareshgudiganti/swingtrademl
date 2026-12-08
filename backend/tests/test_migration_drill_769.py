# ruff: noqa: E501  (long plain-English lines)
"""The migration drill script (#769): its static downgrade scan, its plan, and its refusal to touch a real database.

The drill itself runs against a fresh local `_test` database (see the script's docstring); these tests need none.
"""

from __future__ import annotations

import importlib.util
import itertools
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location(
        "migration_drill", BACKEND / "scripts" / "migration_drill.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["migration_drill"] = module
    spec.loader.exec_module(module)
    return module


drill = _load()


@pytest.mark.parametrize(
    ("body", "kind"),
    [
        ('    op.drop_table("t")\n', drill.HAS_BODY),
        ("    pass\n", drill.EMPTY),
        ('    """Nothing to undo."""\n', drill.EMPTY),
        ('    """Doc."""\n    pass\n', drill.EMPTY),
        ('    raise NotImplementedError("one way")\n', drill.REFUSES),
        ('    """One way."""\n    raise RuntimeError("no")\n', drill.REFUSES),
        (
            "    if True:\n        raise NotImplementedError\n",
            drill.HAS_BODY,
        ),  # conditional: not a plain refusal
    ],
)
def test_the_static_scan_tells_a_real_downgrade_from_one_that_does_nothing(body, kind):
    source = f"def upgrade():\n    pass\n\n\ndef downgrade():\n{body}"
    assert drill.classify_downgrade(source) == kind


def test_a_migration_without_a_downgrade_function_is_missing():
    assert drill.classify_downgrade("def upgrade():\n    pass\n") == drill.MISSING


def _script():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    return ScriptDirectory.from_config(cfg)


def test_the_down_path_starts_at_head_and_names_each_parent():
    script = _script()
    path = drill.down_path(script, 3)
    assert path[0][0] == script.get_current_head()
    for (_rev, target), (next_rev, _) in itertools.pairwise(path):
        assert target == next_rev  # each step starts where the last one ended
    for rev, target in path:
        if not script.get_revision(rev).is_merge_point:
            assert script.get_revision(rev).down_revision == target


def test_the_full_down_path_crosses_merge_points_and_ends_at_base():
    script = _script()
    path = drill.down_path(script, 10_000)
    assert path[-1][1] == "base"
    merges = [rev for rev, _ in path if script.get_revision(rev).is_merge_point]
    assert merges, "the history has merge points; the path must step through them"
    for rev, target in path:
        if rev in merges:  # the target is where the merged branches split, so one step leaves a single head
            for parent in script.get_revision(rev).down_revision:
                ancestors = {r.revision for r in script.iterate_revisions(parent, "base")}
                assert target in ancestors and target != parent


def test_every_real_migration_is_readable_by_the_static_scan():
    for path in sorted((BACKEND / "alembic" / "versions").glob("*.py")):
        assert drill.classify_downgrade(path.read_text(encoding="utf-8")) in {
            drill.HAS_BODY,
            drill.EMPTY,
            drill.REFUSES,
            drill.MISSING,
        }, path.name


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://u:p@db.example.com:5432/swing_trade_ml_test",  # not local
        "postgresql+psycopg://u:p@localhost:5433/swing_trade_ml",  # the dev database
        "",
    ],
)
def test_it_refuses_anything_but_a_local_test_database(monkeypatch, capsys, url):
    monkeypatch.setenv("DATABASE_URL", url)
    called = []
    monkeypatch.setattr(drill, "run", lambda *a, **k: called.append(a))
    assert drill.main(["--newest", "1"]) == 2
    assert called == []
    assert "p@" not in capsys.readouterr().err  # the URL (and its password) is never printed


def test_a_report_with_a_failed_step_or_untested_revisions_does_not_pass():
    ok = drill.Step("downgrade to r1", "r2", True, 0.1)
    assert drill.Report(steps=[ok]).passed
    assert not drill.Report(steps=[ok, drill.Step("downgrade to r0", "r1", False, 0.1, "X: y")]).passed
    assert not drill.Report(steps=[ok], untested=["r1"]).passed
    assert not drill.Report(steps=[ok], schema_problems=["missing table t"]).passed
    # a newest-N migration the static scan flags fails the drill even if alembic ran it without error
    assert not drill.Report(steps=[ok], no_working_downgrade=[{"revision": "r2"}]).passed
    # an older flagged migration (outside the newest N) is listed but does not fail the drill
    assert drill.Report(steps=[ok], no_working_downgrade=[{"revision": "r0"}]).passed
    # one kept on purpose (documented) is listed but does not fail it either
    assert drill.Report(
        steps=[ok], no_working_downgrade=[{"revision": "r2", "kept_on_purpose": "evidence"}]
    ).passed


def test_every_real_migration_with_a_do_nothing_downgrade_is_documented_as_kept_on_purpose():
    """A new migration whose downgrade does nothing fails here until it gets a real downgrade or the owner accepts it."""
    flagged = drill.static_scan(_script())
    assert [m["revision"] for m in flagged if not m["kept_on_purpose"]] == []
    assert {m["revision"] for m in flagged} == set(drill.KEPT_ON_PURPOSE)


def test_it_refuses_while_an_environment_variable_could_reroute_the_connection(monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost:5433/swing_trade_ml_drill_test")
    monkeypatch.setenv("PGHOSTADDR", "203.0.113.7")
    called = []
    monkeypatch.setattr(drill, "run", lambda *a, **k: called.append(a))
    assert drill.main(["--newest", "1"]) == 2
    assert called == []
    err = capsys.readouterr().err
    assert "PGHOSTADDR" in err and "203.0.113.7" not in err and "p@" not in err


def test_it_refuses_when_the_settings_point_at_another_database(monkeypatch, capsys):
    from swing_trade_ml.core.config import settings

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost:5433/swing_trade_ml_drill_test")
    monkeypatch.setattr(
        settings, "DATABASE_URL", "postgresql+psycopg://u:p@localhost:5433/swing_trade_ml_other_test"
    )
    for name in ("PGHOSTADDR", "PGHOST", "PGPORT", "PGSERVICE", "PGSERVICEFILE", "PGDATABASE"):
        monkeypatch.delenv(name, raising=False)
    called = []
    monkeypatch.setattr(drill, "run", lambda *a, **k: called.append(a))
    assert drill.main(["--newest", "1"]) == 2
    assert called == []
    assert "different database" in capsys.readouterr().err


def test_it_refuses_a_database_that_already_has_tables_before_changing_anything(db_engine):
    """The suite's own test database has every table (create_all), so the drill must stop before any upgrade."""
    from sqlalchemy import inspect

    url = db_engine.url.render_as_string(hide_password=False)
    before = set(inspect(db_engine).get_table_names())
    assert before, "the test database should already have tables"
    with pytest.raises(SystemExit, match="already has"):
        drill.run(url, 1)
    assert set(inspect(db_engine).get_table_names()) == before  # nothing created or dropped
