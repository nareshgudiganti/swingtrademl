"""scripts/check_rollback_safe.py: a new migration must leave the previous release able to run.

V2-M08-T02 G1.

A failed deploy puts the old images back on the already-migrated database (release.sh never downgrades),
so each migration a change adds may only ADD things the old code can't notice, unless its docstring
carries a written "Rollback:" marker. The script only reads the migration text; these tests feed it
small migration texts.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
SCRIPT = BACKEND / "scripts" / "check_rollback_safe.py"


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("check_rollback_safe", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look the module up while the file loads
    spec.loader.exec_module(module)
    return module


def migration(upgrade_body: str, docstring: str = "A test migration.", extra: str = "") -> str:
    body = textwrap.indent(textwrap.dedent(upgrade_body).strip("\n"), "    ")
    return (
        f'"""{docstring}"""\n\n'
        "import sqlalchemy as sa\n"
        "from alembic import op\n\n"
        f"{textwrap.dedent(extra)}\n\n"
        f"def upgrade() -> None:\n{body}\n\n\n"
        "def downgrade() -> None:\n"
        '    op.drop_table("anything")\n'
        '    op.drop_column("orders", "anything")\n'
    )


def groups(script, source: str) -> list[str]:
    return [finding.group for finding in script.analyse(source)]


# --- safe steps pass ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        'op.create_table("notes", sa.Column("id", sa.Integer, primary_key=True))',
        'op.create_index("ix_orders_symbol", "orders", ["symbol"])',
        'op.add_column("orders", sa.Column("note", sa.Text))',
        'op.add_column("orders", sa.Column("note", sa.Text, nullable=True))',
        'op.add_column("orders", sa.Column("kind", sa.String(8), nullable=False, server_default="api"))',
        'op.alter_column("orders", "created_at", server_default=sa.text("now()"))',
        'op.f("ix_orders_symbol")',
    ],
)
def test_additive_steps_pass(script, body):
    assert script.analyse(migration(body)) == []


def test_the_downgrade_is_not_judged(script):
    # migration() always puts drops in downgrade(); a clean upgrade must still pass.
    assert script.analyse(migration('op.create_index("ix_a", "orders", ["a"])')) == []


# --- steps that break the previous release fail ---------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        'op.drop_table("orders")',
        'op.drop_column("orders", "note")',
        'op.drop_index("ix_orders_symbol", table_name="orders")',
        'op.drop_constraint("ck_orders_side", "orders", type_="check")',
        'op.rename_table("orders", "trades")',
        'op.alter_column("orders", "note", new_column_name="memo")',
        'op.alter_column("orders", "note", type_=sa.String(20))',
        'op.alter_column("orders", "note", nullable=False)',
        'op.alter_column("orders", "note", existing_type=sa.Text, nullable=True)',
        'op.alter_column("orders", "kind", server_default=None)',
        'op.add_column("orders", sa.Column("kind", sa.String(8), nullable=False))',
        'op.create_check_constraint("ck_orders_qty", "orders", sa.text("qty > 0"))',
        'op.create_foreign_key("fk_orders_user", "orders", "users", ["user_id"], ["id"])',
        'op.create_unique_constraint("uq_orders_ref", "orders", ["ref"])',
        'op.create_index("uq_orders_ref", "orders", ["ref"], unique=True)',
    ],
)
def test_steps_that_break_old_code_fail(script, body):
    assert groups(script, migration(body)) == ["breaks"]


def test_a_not_null_column_needs_a_server_default(script):
    with_default = 'op.add_column("t", sa.Column("c", sa.Integer, nullable=False, server_default="0"))'
    without = 'op.add_column("t", sa.Column("c", sa.Integer, nullable=False))'
    assert script.analyse(migration(with_default)) == []
    assert groups(script, migration(without)) == ["breaks"]


def test_letting_a_column_hold_empty_values_needs_a_marker(script):
    # Owner decision 18 Dec 2026: old code may assume the column is always filled, so a person checks it.
    (finding,) = script.analyse(migration('op.alter_column("orders", "note", nullable=True)'))
    assert finding.group == "breaks"
    assert "empty" in finding.why and "old code" in finding.why
    marked = migration(
        'op.alter_column("orders", "note", nullable=True)',
        docstring="A test migration.\n\nRollback: safe - old code never reads orders.note",
    )
    assert script.review_added("x.py", marked).problems == []


def test_relaxing_a_column_of_a_table_the_migration_creates_passes(script):
    body = """
    op.create_table("notes", sa.Column("id", sa.Integer, primary_key=True), sa.Column("body", sa.Text))
    op.alter_column("notes", "body", nullable=True)
    op.execute("ALTER TABLE notes ALTER COLUMN body DROP NOT NULL")
    """
    assert script.analyse(migration(body)) == []


def test_relaxing_a_column_added_in_the_same_migration_passes(script):
    # Old code cannot know a column this migration adds, so letting it hold empty values changes nothing.
    body = """
    op.add_column("orders", sa.Column("kind", sa.String(8), nullable=False, server_default="api"))
    op.alter_column("orders", "kind", nullable=True)
    op.execute("ALTER TABLE orders ADD COLUMN size INT NOT NULL DEFAULT 0, ALTER COLUMN size DROP NOT NULL")
    """
    assert script.analyse(migration(body)) == []


def test_tightening_a_column_added_in_the_same_migration_still_fails(script):
    # Old code inserts rows without the new column, so NOT NULL with no default still breaks it.
    body = """
    op.add_column("orders", sa.Column("kind", sa.String(8), nullable=True))
    op.alter_column("orders", "kind", nullable=False)
    """
    assert groups(script, migration(body)) == ["breaks"]


@pytest.mark.parametrize(
    "body",
    [
        # The names are compared as written, so two loops over a variable called c look like the same column.
        """
        for c in ("a", "b"):
            op.add_column("orders", sa.Column(c, sa.Text))
        for c in ("qty",):
            op.alter_column("orders", c, nullable=True)
        """,
        'op.add_column("orders", sa.Column("kind", sa.Text))\n'
        'op.alter_column("orders", "kind", nullable=True, type_=sa.String(8))',
        'op.alter_column("orders", "note", existing_nullable=FLAG, nullable=True)',
    ],
)
def test_a_relax_the_script_cannot_prove_harmless_still_fails(script, body):
    assert "breaks" in groups(script, migration(body))


def test_a_column_added_by_sql_and_relaxed_by_alembic_passes_and_the_reverse(script):
    body = """
    op.execute("ALTER TABLE orders ADD COLUMN kind TEXT NOT NULL DEFAULT 'api'")
    op.alter_column("orders", "kind", nullable=True)
    op.add_column("orders", sa.Column("size", sa.Integer, nullable=False, server_default="0"))
    op.execute("ALTER TABLE orders ALTER COLUMN size DROP NOT NULL")
    """
    assert script.analyse(migration(body)) == []


def test_a_step_in_another_schema_is_not_mistaken_for_public(script):
    # A column added to audit.orders does not make public.orders.qty new (#1043 review minor 2).
    body = """
    op.add_column("orders", sa.Column("qty", sa.Integer, nullable=False, server_default="0"), schema="audit")
    op.alter_column("orders", "qty", nullable=True)
    """
    found = groups(script, migration(body))
    assert "breaks" in found and "unknown" in found
    assert script.analyse(migration('op.create_index("ix_a", "orders", ["a"], schema="public")')) == []


def test_a_quoted_public_prefix_names_the_same_table(script):
    body = """
    op.add_column("orders", sa.Column("size", sa.Integer, nullable=False, server_default="0"))
    op.execute('ALTER TABLE "public"."orders" ALTER COLUMN size DROP NOT NULL')
    """
    assert script.analyse(migration(body)) == []


def test_alter_column_with_the_table_and_column_named_by_keyword_is_judged(script):
    body = 'op.alter_column(table_name="orders", column_name="created_at", server_default=sa.text("now()"))'
    assert script.analyse(migration(body)) == []
    tighten = 'op.alter_column(table_name="orders", column_name="note", nullable=False)'
    assert groups(script, migration(tighten)) == ["breaks"]


def test_restating_that_a_column_may_be_empty_passes(script):
    body = 'op.alter_column("orders", "note", existing_type=sa.Text, existing_nullable=True, nullable=True)'
    assert script.analyse(migration(body)) == []


def test_a_constraint_on_a_column_added_in_the_same_migration_passes(script):
    body = """
    for table in ("orders", "fills"):
        op.add_column(table, sa.Column("security_id", sa.BigInteger(), nullable=True))
        op.create_foreign_key(f"fk_{table}_security_id", table, "securities", ["security_id"], ["id"])
        op.create_unique_constraint(f"uq_{table}_security_id", table, ["security_id"])
    """
    assert script.analyse(migration(body)) == []


def test_constraints_and_unique_indexes_on_a_new_table_pass(script):
    body = """
    op.create_table("notes", sa.Column("id", sa.Integer, primary_key=True), sa.Column("ref", sa.Text))
    op.create_index("uq_notes_ref", "notes", ["ref"], unique=True)
    op.create_check_constraint("ck_notes_ref", "notes", sa.text("ref <> ''"))
    op.create_foreign_key("fk_notes_ref", "notes", "orders", ["ref"], ["ref"])
    """
    assert script.analyse(migration(body)) == []


def test_steps_in_a_helper_called_by_upgrade_are_judged(script):
    extra = """
    def _tighten(table):
        op.alter_column(table, "note", nullable=False)
    """
    assert groups(script, migration('_tighten("orders")', extra=extra)) == ["breaks"]


def test_a_helper_only_downgrade_uses_is_not_judged(script):
    extra = """
    def _undo(table):
        op.drop_column(table, "note")
    """
    assert script.analyse(migration('op.add_column("orders", sa.Column("note", sa.Text))', extra=extra)) == []


def test_an_unknown_op_call_cannot_be_judged(script):
    assert groups(script, migration('op.bulk_insert(sa.table("orders"), [])')) == ["unknown"]


def test_a_finding_names_the_line_and_says_why(script):
    (finding,) = script.analyse(migration('op.drop_column("orders", "note")'))
    assert finding.line == 9
    assert finding.step == "drop_column"
    assert "old code" in finding.why


# --- raw SQL --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "CREATE TABLE notes (id BIGSERIAL PRIMARY KEY, body TEXT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS notes (id BIGSERIAL PRIMARY KEY)",
        "CREATE INDEX ix_orders_symbol ON orders (symbol)",
        "ALTER TABLE orders ADD COLUMN note TEXT",
        "ALTER TABLE orders ADD COLUMN IF NOT EXISTS kind VARCHAR(8) NOT NULL DEFAULT 'api'",
        "ALTER TABLE orders ADD COLUMN price NUMERIC(10, 2)",
        "CREATE OR REPLACE FUNCTION f() RETURNS trigger AS $$ BEGIN RAISE EXCEPTION 'no; never'; END; $$ "
        "LANGUAGE plpgsql",
        "COMMENT ON COLUMN orders.note IS 'free text'",
    ],
)
def test_allow_listed_sql_passes(script, sql):
    assert script.analyse(migration(f"op.execute({sql!r})")) == []


@pytest.mark.parametrize(
    "sql",
    [
        "ALTER TABLE orders ADD COLUMN kind VARCHAR(8) NOT NULL",
        "ALTER TABLE orders DROP COLUMN note",
        "ALTER TABLE orders RENAME COLUMN note TO memo",
        "ALTER TABLE orders ALTER COLUMN note SET NOT NULL",
        "ALTER TABLE orders ALTER COLUMN note DROP NOT NULL",
        "CREATE UNIQUE INDEX uq_orders_ref ON orders (ref)",
        "CREATE TRIGGER trg_orders_frozen BEFORE UPDATE ON orders FOR EACH ROW EXECUTE FUNCTION f()",
        "DROP TABLE orders",
    ],
)
def test_sql_that_breaks_old_code_fails(script, sql):
    assert groups(script, migration(f"op.execute({sql!r})")) == ["breaks"]


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE orders SET note = ''",
        "SELECT create_hypertable('candles', 'ts')",
        "ALTER TABLE orders ADD COLUMN user_id INT REFERENCES users (id)",
    ],
)
def test_sql_the_script_cannot_judge_is_unknown(script, sql):
    assert groups(script, migration(f"op.execute({sql!r})")) == ["unknown"]


def test_a_trigger_on_a_table_the_migration_creates_passes(script):
    extra = '''
    UPGRADE_SQL = [
        "CREATE TABLE scan_runs (id BIGSERIAL PRIMARY KEY, key TEXT NOT NULL)",
        "CREATE UNIQUE INDEX uq_scan_runs_key ON scan_runs (key)",
        """CREATE OR REPLACE FUNCTION scan_runs_append_only() RETURNS trigger AS $$
        BEGIN RAISE EXCEPTION 'scan_runs is append-only'; END; $$ LANGUAGE plpgsql""",
        "CREATE TRIGGER trg_scan_runs_no_update BEFORE UPDATE ON scan_runs FOR EACH ROW EXECUTE FUNCTION f()",
    ]
    '''
    body = """
    for statement in UPGRADE_SQL:
        op.execute(statement)
    """
    assert script.analyse(migration(body, extra=extra)) == []


def test_a_trigger_on_an_existing_table_fails_even_next_to_safe_sql(script):
    # The real case on main: 20261204_1300_score_recipe.py froze rows of the EXISTING predictions table.
    extra = """
    UPGRADE_SQL = [
        "ALTER TABLE score_ledger ADD COLUMN recipe_id VARCHAR(32)",
        "CREATE TRIGGER trg_predictions_frozen BEFORE UPDATE ON predictions"
        " FOR EACH ROW EXECUTE FUNCTION f()",
    ]
    """
    body = """
    for statement in UPGRADE_SQL:
        op.execute(statement)
    """
    findings = script.analyse(migration(body, extra=extra))
    assert [f.group for f in findings] == ["breaks"]
    assert "predictions" in findings[0].why


def test_several_statements_in_one_string_are_each_judged(script):
    sql = "CREATE INDEX ix_a ON orders (a); DROP INDEX ix_b"
    assert groups(script, migration(f"op.execute({sql!r})")) == ["breaks"]


def test_sql_wrapped_in_sa_text_is_read(script):
    assert script.analyse(migration('op.execute(sa.text("CREATE INDEX ix_a ON orders (a)"))')) == []


def test_sql_the_script_cannot_read_is_unknown(script):
    assert groups(script, migration('op.execute(build_sql("orders"))')) == ["unknown"]


def test_running_sql_through_the_connection_is_unknown(script):
    body = """
    bind = op.get_bind()
    bind.execute(sa.text("CREATE INDEX ix_a ON orders (a)"))
    """
    assert groups(script, migration(body)) == ["unknown"]


# --- the marker -----------------------------------------------------------------------------------

BREAKING = 'op.drop_column("orders", "note")'


@pytest.mark.parametrize(
    "line",
    [
        "Rollback: safe - the trigger only refuses updates the previous release never makes",
        "Rollback: NOT safe, owner approved 2026-12-18 - old code reads orders.note; fix forward instead",
        "Rollback: safe \u2013 checked by hand",
    ],
)
def test_a_marked_migration_passes_and_shows_its_marker(script, line):
    source = migration(BREAKING, docstring=f"Drop the note.\n\n{line}\n")
    review = script.review_added("v/x.py", source)
    assert review.problems == []
    assert review.notes == [f"v/x.py: {line}"]


@pytest.mark.parametrize(
    "line",
    [
        "Rollback: safe -",
        "Rollback: safe",
        "Rollback: NOT safe, owner approved - reason",
        "Rollback: not safe - reason",
        "Rollback: safe, checked by hand",
    ],
)
def test_a_marker_without_a_reason_or_in_another_form_fails(script, line):
    source = migration(BREAKING, docstring=f"Drop the note.\n\n{line}\n")
    review = script.review_added("v/x.py", source)
    assert len(review.problems) == 1
    assert "Rollback:" in review.problems[0]


def test_a_rollback_note_in_prose_is_not_a_marker(script):
    # Migrations on main already write "Rollback: switch X off first ..." as advice (e.g. 20261205_1300_*).
    note = "Rollback: switch BRAIN_MULTI_HORIZON off first. The older code runs unchanged."
    clean = script.review_added("v/x.py", migration('op.create_table("t")', docstring=f"New.\n\n{note}\n"))
    assert (clean.problems, clean.notes) == ([], [])
    breaking = script.review_added("v/x.py", migration(BREAKING, docstring=f"Drop.\n\n{note}\n"))
    assert len(breaking.problems) == 1
    assert "drop_column" in breaking.problems[0]


def test_an_unmarked_breaking_migration_fails_with_one_line_per_finding(script):
    source = migration('op.drop_column("orders", "note")\nop.execute("UPDATE orders SET a = 1")')
    review = script.review_added("v/x.py", source)
    assert len(review.problems) == 2
    assert review.problems[0].startswith("v/x.py:9 drop_column")


def test_a_clean_migration_has_no_problems_and_no_notes(script):
    review = script.review_added("v/x.py", migration('op.add_column("orders", sa.Column("note", sa.Text))'))
    assert (review.problems, review.notes) == ([], [])


# --- edits to migrations that already exist -------------------------------------------------------


def test_editing_the_steps_of_an_existing_migration_fails(script):
    before = migration('op.add_column("orders", sa.Column("note", sa.Text))')
    after = migration('op.add_column("orders", sa.Column("note", sa.String(20)))')
    assert len(script.review_edited("v/x.py", before, after)) == 1


@pytest.mark.parametrize(
    "after",
    [
        # formatting and comments only
        migration('op.add_column(\n    "orders",\n    sa.Column("note", sa.Text),  # free text\n)'),
        # a docstring change, e.g. adding a Rollback: marker to an old migration
        migration(
            'op.add_column("orders", sa.Column("note", sa.Text))',
            docstring="A test migration.\n\nRollback: safe - nullable column",
        ),
    ],
)
def test_formatting_comments_and_docstrings_may_change(script, after):
    before = migration('op.add_column("orders", sa.Column("note", sa.Text))')
    assert script.review_edited("v/x.py", before, after) == []


# --- git and the command line ---------------------------------------------------------------------


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "test@example.invalid")
    _git(tmp_path, "config", "user.name", "test")
    versions = tmp_path / "backend" / "alembic" / "versions"
    versions.mkdir(parents=True)
    (versions / "0001_old.py").write_text(migration('op.create_table("orders")'), encoding="utf-8")
    (tmp_path / "README.md").write_text("x", encoding="utf-8")
    _git(tmp_path, "add", "--all")
    _git(tmp_path, "commit", "-q", "-m", "base")
    return tmp_path


def _commit(repo: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = repo / "backend" / "alembic" / "versions" / name
        if text is None:
            path.unlink()
        else:
            path.write_text(text, encoding="utf-8")
    _git(repo, "add", "--all")
    _git(repo, "commit", "-q", "-m", "change")


def test_a_change_with_no_migration_passes(script, repo, capsys):
    (repo / "README.md").write_text("y", encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "docs")
    assert script.main(["--repo", str(repo)]) == 0
    assert "no migration" in capsys.readouterr().out


def test_an_added_breaking_migration_fails_the_command(script, repo, capsys):
    _commit(repo, {"0002_new.py": migration(BREAKING)})
    assert script.main(["--repo", str(repo)]) == 1
    err = capsys.readouterr().err
    assert "0002_new.py:9 drop_column" in err


def test_an_added_safe_migration_passes_the_command(script, repo):
    _commit(repo, {"0002_new.py": migration('op.add_column("orders", sa.Column("note", sa.Text))')})
    assert script.main(["--repo", str(repo)]) == 0


def test_a_deleted_migration_fails_the_command(script, repo, capsys):
    _commit(repo, {"0001_old.py": None})
    assert script.main(["--repo", str(repo)]) == 1
    assert "deleted" in capsys.readouterr().err


def test_an_edited_migration_fails_the_command(script, repo, capsys):
    _commit(repo, {"0001_old.py": migration('op.create_table("trades")')})
    assert script.main(["--repo", str(repo)]) == 1
    assert "edited" in capsys.readouterr().err


def test_an_explicit_base_covers_every_commit_since_it(script, repo):
    base = _git(repo, "rev-parse", "HEAD").strip()
    _commit(repo, {"0002_new.py": migration(BREAKING)})
    (repo / "README.md").write_text("z", encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "docs")
    assert script.main(["--repo", str(repo)]) == 0  # default base HEAD^1 sees only the docs commit
    assert script.main(["--repo", str(repo), "--base", base]) == 1


def test_a_pre_deploy_check_from_the_production_commit_shows_every_marker(script, repo, capsys):
    # Option B (owner, 18 Dec 2026): before a deploy, check every migration since the commit production runs.
    production = _git(repo, "rev-parse", "HEAD").strip()
    first = migration(BREAKING, docstring="First.\n\nRollback: safe - nothing reads it yet")
    approved = "Rollback: NOT safe, owner approved 2026-12-18 - plan B"
    second = migration(BREAKING, docstring=f"Second.\n\n{approved}")
    _commit(repo, {"0002_first.py": first})
    _commit(repo, {"0003_second.py": second})
    assert script.main(["--repo", str(repo), "--base", production]) == 0
    out = capsys.readouterr().out
    assert "0002_first.py: Rollback: safe - nothing reads it yet" in out
    assert f"0003_second.py: {approved}" in out


def test_a_missing_base_commit_is_an_error_not_a_pass(script, tmp_path, capsys):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "test@example.invalid")
    _git(tmp_path, "config", "user.name", "test")
    (tmp_path / "a").write_text("a", encoding="utf-8")
    _git(tmp_path, "add", "--all")
    _git(tmp_path, "commit", "-q", "-m", "only commit")
    assert script.main(["--repo", str(tmp_path)]) == 2
    assert "base" in capsys.readouterr().err


def test_every_migration_on_main_parses(script):
    # The real repo: the reader must not crash on any migration that exists today (findings are expected).
    for path in sorted((BACKEND / "alembic" / "versions").glob("*.py")):
        script.analyse(path.read_text(encoding="utf-8"))
