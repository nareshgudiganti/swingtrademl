# ruff: noqa: E501 (long SQL strings in the fixtures)
"""Migration cofilings01 (#420): the company_filing_* tables exist on a database that only has the old names.

Production ran the first version of revision f9c3o7m1p5n2, which created company_announcements and
company_shareholdings; the code reads company_filing_announcements and company_filing_shareholdings.
Every test runs the migration's own `upgrade_connection` / `downgrade_connection` inside the test's
rolled-back transaction (Postgres DDL is transactional), so nothing is committed and no database is reset.
"""

from __future__ import annotations

import ast
import importlib.util
import uuid
from datetime import date, datetime
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import ProgrammingError

from swing_trade_ml.services import company_filings as cf

MIGRATION = (
    Path(__file__).resolve().parents[1] / "alembic" / "versions" / "20261122_1000_company_filings_tables.py"
)

OLD_ANN_DDL = """
CREATE TABLE company_announcements (
    id BIGSERIAL PRIMARY KEY, symbol VARCHAR(64) NOT NULL, source VARCHAR(16) NOT NULL,
    seq_id VARCHAR(40) NOT NULL, announced_at TIMESTAMPTZ NOT NULL, category VARCHAR(160) NOT NULL,
    summary TEXT NOT NULL, attachment_url VARCHAR(400),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_company_announcement UNIQUE (source, seq_id))
"""
OLD_SH_DDL = """
CREATE TABLE company_shareholdings (
    id BIGSERIAL PRIMARY KEY, symbol VARCHAR(64) NOT NULL, source VARCHAR(16) NOT NULL,
    as_of DATE NOT NULL, filed_on DATE NOT NULL, promoter_pct DOUBLE PRECISION NOT NULL,
    public_pct DOUBLE PRECISION NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_company_shareholding UNIQUE (symbol, source, as_of))
"""
T0 = datetime.fromisoformat("2026-10-22T19:08:27+05:30")


def _mig():
    spec = importlib.util.spec_from_file_location("cofilings_mig", MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _tables(conn) -> set[str]:
    return set(sa.inspect(conn).get_table_names())


def _count(conn, table: str) -> int:
    return conn.execute(sa.text(f"SELECT count(*) FROM {table}")).scalar_one()


@pytest.fixture()
def conn(db_session):
    """A connection whose current schema is a private, empty one created inside the test's rolled-back
    transaction. No table of the shared test database is visible, so the tests depend on no stray table and
    can only create (and so only ever drop) things of their own."""
    c = db_session.connection()
    schema = f"cofil_{uuid.uuid4().hex[:12]}"
    c.execute(sa.text(f"CREATE SCHEMA {schema}"))
    c.execute(sa.text(f"SET LOCAL search_path TO {schema}"))
    c.info["schema"] = schema
    return c


@pytest.fixture()
def prod_shape(conn):
    """The production state: only the old-named tables, holding rows; the new ones do not exist."""
    conn.execute(sa.text(OLD_ANN_DDL))
    conn.execute(sa.text(OLD_SH_DDL))
    for i in (1, 2, 3):
        conn.execute(
            sa.text(
                "INSERT INTO company_announcements (symbol, source, seq_id, announced_at, category, summary, "
                "attachment_url) VALUES ('KEI', 'nse', :s, :t, :c, :m, :u)"
            ),
            {
                "s": str(100 + i),
                "t": T0.replace(day=i),
                "c": f"cat{i}",
                "m": f"sum{i}",
                "u": None if i == 2 else f"u{i}",
            },
        )
    for i, (q, pr) in enumerate([(date(2026, 3, 31), 36.5), (date(2026, 6, 30), 35.0)]):
        conn.execute(
            sa.text(
                "INSERT INTO company_shareholdings "
                "(symbol, source, as_of, filed_on, promoter_pct, public_pct) "
                "VALUES ('KEI', 'nse', :q, :f, :p, :u)"
            ),
            {"q": q, "f": date(2026, 4 + 3 * i, 15), "p": pr, "u": 100 - pr},
        )
    return conn


def test_the_migration_follows_the_single_current_head():
    m = _mig()
    assert m.revision == "cofilings01" and m.down_revision == "growwreview01"
    text = MIGRATION.read_text(encoding="utf-8")
    assert (
        "DROP TABLE IF EXISTS {OLD_" not in text and "DROP TABLE IF EXISTS company_announcements" not in text
    )


def test_upgrade_on_only_old_tables_creates_new_ones_copies_rows_and_leaves_old_untouched(prod_shape):
    conn, m = prod_shape, _mig()
    before_old = conn.execute(sa.text("SELECT * FROM company_announcements ORDER BY id")).all()
    assert {"company_filing_announcements", "company_filing_shareholdings"}.isdisjoint(_tables(conn))
    m.upgrade_connection(conn)
    assert {"company_filing_announcements", "company_filing_shareholdings"} <= _tables(conn)
    assert (_count(conn, "company_filing_announcements"), _count(conn, "company_filing_shareholdings")) == (
        3,
        2,
    )
    # the old tables are exactly as they were
    assert conn.execute(sa.text("SELECT * FROM company_announcements ORDER BY id")).all() == before_old
    assert _count(conn, "company_shareholdings") == 2
    # the new tables carry the constraints and indexes the models define
    insp = sa.inspect(conn)
    assert {u["name"] for u in insp.get_unique_constraints("company_filing_announcements")} == {
        "uq_company_filing_announcement"
    }
    assert {u["name"] for u in insp.get_unique_constraints("company_filing_shareholdings")} == {
        "uq_company_filing_shareholding"
    }
    assert {i["name"] for i in insp.get_indexes("company_filing_announcements")} >= {
        "ix_company_filing_announcements_symbol",
        "ix_company_filing_announcements_announced_at",
    }


def test_copied_rows_match_the_old_rows_field_by_field(prod_shape):
    conn, m = prod_shape, _mig()
    m.upgrade_connection(conn)
    ann = "symbol, source, seq_id, announced_at, category, summary, attachment_url, created_at, updated_at"
    sh = "symbol, source, as_of, filed_on, promoter_pct, public_pct, created_at, updated_at"
    for old, new, cols, order in [
        ("company_announcements", "company_filing_announcements", ann, "seq_id"),
        ("company_shareholdings", "company_filing_shareholdings", sh, "as_of"),
    ]:
        a = conn.execute(sa.text(f"SELECT {cols} FROM {old} ORDER BY {order}")).all()
        b = conn.execute(sa.text(f"SELECT {cols} FROM {new} ORDER BY {order}")).all()
        assert a == b and len(a) > 0


def test_upgrade_when_the_new_tables_already_exist_is_a_noop_with_no_duplicates(conn):
    m = _mig()
    m.upgrade_connection(conn)  # a database built from scratch: the new tables exist, no legacy table does
    assert {"company_filing_announcements", "company_filing_shareholdings"} <= _tables(conn)
    conn.execute(
        sa.text(
            "INSERT INTO company_filing_announcements "
            "(symbol, source, seq_id, announced_at, category, summary) "
            "VALUES ('KEI', 'nse', 'x1', :t, 'c', 's')"
        ),
        {"t": T0},
    )
    before = _count(conn, "company_filing_announcements")
    tables_before = _tables(conn)
    m.upgrade_connection(conn)
    m.upgrade_connection(conn)
    assert _count(conn, "company_filing_announcements") == before
    assert _tables(conn) == tables_before


def test_running_the_copy_twice_adds_nothing(prod_shape):
    conn, m = prod_shape, _mig()
    m.upgrade_connection(conn)
    m.upgrade_connection(conn)
    assert (_count(conn, "company_filing_announcements"), _count(conn, "company_filing_shareholdings")) == (
        3,
        2,
    )


def test_downgrade_then_upgrade_again(prod_shape):
    """A downgrade changes nothing: all tables and rows stay, and upgrading again adds no duplicates."""
    conn, m = prod_shape, _mig()
    m.upgrade_connection(conn)
    m.downgrade_connection(conn)
    now = _tables(conn)
    assert {"company_filing_announcements", "company_filing_shareholdings"} <= now
    assert {"company_announcements", "company_shareholdings"} <= now  # the old tables are never touched
    assert (_count(conn, "company_announcements"), _count(conn, "company_shareholdings")) == (3, 2)
    assert (_count(conn, "company_filing_announcements"), _count(conn, "company_filing_shareholdings")) == (
        3,
        2,
    )
    m.upgrade_connection(conn)
    assert (_count(conn, "company_filing_announcements"), _count(conn, "company_filing_shareholdings")) == (
        3,
        2,
    )


# What a legacy table is made of, per legacy name: (replacement table, column names, column DDL, insert columns,
# insert values for one row).
_ANN_NAMES = [
    "symbol",
    "source",
    "seq_id",
    "announced_at",
    "category",
    "summary",
    "attachment_url",
    "created_at",
    "updated_at",
]
_SH_NAMES = ["symbol", "source", "as_of", "filed_on", "promoter_pct", "public_pct", "created_at", "updated_at"]
_ANN_DDL = (
    "symbol VARCHAR(64) NOT NULL, source VARCHAR(16) NOT NULL, seq_id VARCHAR(40) NOT NULL, "
    "announced_at TIMESTAMPTZ NOT NULL, category VARCHAR(160) NOT NULL, summary TEXT NOT NULL, "
    "attachment_url VARCHAR(400), created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
    "updated_at TIMESTAMPTZ NOT NULL DEFAULT now()"
)
_SH_DDL = (
    "symbol VARCHAR(64) NOT NULL, source VARCHAR(16) NOT NULL, as_of DATE NOT NULL, filed_on DATE NOT NULL, "
    "promoter_pct DOUBLE PRECISION NOT NULL, public_pct DOUBLE PRECISION NOT NULL, "
    "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now()"
)
SPECS = {
    "company_announcements": (
        "company_filing_announcements",
        _ANN_NAMES,
        _ANN_DDL,
        "id, symbol, source, seq_id, announced_at, category, summary, attachment_url, created_at, updated_at",
        "1, 'KEI', 'nse', '1', now(), 'c', 's', NULL, now(), now()",
    ),
    "company_shareholdings": (
        "company_filing_shareholdings",
        _SH_NAMES,
        _SH_DDL,
        "id, symbol, source, as_of, filed_on, promoter_pct, public_pct, created_at, updated_at",
        "1, 'KEI', 'nse', DATE '2026-03-31', DATE '2026-04-15', 36.5, 63.5, now(), now()",
    ),
}
KINDS = ["absent", "wrong_columns", "wrong_types", "view", "matview", "partitioned", "other_schema"]


def _relkind(conn, name: str) -> str | None:
    return conn.execute(
        sa.text("SELECT relkind FROM pg_class WHERE oid = to_regclass(:n)"), {"n": name}
    ).scalar_one_or_none()


def _make_relation(conn, kind: str, name: str) -> None:
    """Create `name` as a relation of `kind` (carrying the legacy columns where the kind allows it)."""
    _, names, ddl, ins_cols, ins_vals = SPECS[name]
    if kind == "absent":
        return
    if kind == "wrong_columns":
        conn.execute(sa.text(f"CREATE TABLE {name} (id SERIAL PRIMARY KEY, title TEXT)"))
        conn.execute(sa.text(f"INSERT INTO {name} (title) VALUES ('keep me')"))
    elif kind == "wrong_types":  # every required column present, but not of the legacy types
        conn.execute(sa.text(f"CREATE TABLE {name} (id BIGINT PRIMARY KEY, {', '.join(n + ' TEXT' for n in names)})"))
        conn.execute(sa.text(f"INSERT INTO {name} (id, {', '.join(names)}) VALUES (1, {', '.join(['chr(120)'] * len(names))})"))
    elif kind in ("view", "matview"):
        src = f"src_{name}"
        conn.execute(sa.text(f"CREATE TABLE {src} (id BIGINT PRIMARY KEY, {ddl})"))
        conn.execute(sa.text(f"INSERT INTO {src} ({ins_cols}) VALUES ({ins_vals})"))
        word = "MATERIALIZED VIEW" if kind == "matview" else "VIEW"
        conn.execute(sa.text(f"CREATE {word} {name} AS SELECT * FROM {src}"))
    elif kind == "partitioned":
        conn.execute(sa.text(f"CREATE TABLE {name} (id BIGINT NOT NULL, {ddl}) PARTITION BY RANGE (id)"))
        conn.execute(sa.text(f"CREATE TABLE {name}_p1 PARTITION OF {name} FOR VALUES FROM (1) TO (1000)"))
        conn.execute(sa.text(f"INSERT INTO {name} ({ins_cols}) VALUES ({ins_vals})"))
    elif kind == "other_schema":  # a perfect legacy table, but not in the current schema
        other = f"{conn.info['schema']}_other"
        conn.execute(sa.text(f"CREATE SCHEMA {other}"))
        conn.execute(sa.text(f"CREATE TABLE {other}.{name} (id BIGINT PRIMARY KEY, {ddl})"))
        conn.execute(sa.text(f"INSERT INTO {other}.{name} ({ins_cols}) VALUES ({ins_vals})"))
        conn.execute(sa.text(f"SET LOCAL search_path TO {conn.info['schema']}, {other}"))
    else:  # pragma: no cover
        raise AssertionError(kind)


@pytest.mark.parametrize("name", sorted(SPECS))
@pytest.mark.parametrize("kind", KINDS)
def test_only_an_ordinary_legacy_table_is_copied_every_other_relation_is_left_alone(conn, kind, name):
    """Legacy = an ordinary table in the current schema with every required column (of the right kind) plus id.
    A relation that only shares the NAME (absent, wrong columns or types, a view, a materialized view, a
    partitioned table, a table in another schema) is never copied from, changed or dropped, and the upgrade
    succeeds (Codex round 4, P2 and P2)."""
    m = _mig()
    new = SPECS[name][0]
    _make_relation(conn, kind, name)
    before_kind = _relkind(conn, name)
    before_rows = _count(conn, name) if before_kind else None
    before_cols = (
        conn.execute(sa.text(f"SELECT * FROM {name} LIMIT 0")).keys() if before_kind else None
    )
    m.upgrade_connection(conn)
    assert {"company_filing_announcements", "company_filing_shareholdings"} <= _tables(conn)
    assert _count(conn, new) == 0  # nothing was copied
    assert _relkind(conn, name) == before_kind  # still the same kind of relation: not dropped, not replaced
    if before_kind:
        assert _count(conn, name) == before_rows
        assert conn.execute(sa.text(f"SELECT * FROM {name} LIMIT 0")).keys() == before_cols


def test_the_upgrade_touches_no_relation_outside_its_own_schema(conn):
    m = _mig()
    schema = conn.info["schema"]
    listing = sa.text(
        "SELECT n.nspname, c.relname, c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname <> :s AND c.relname LIKE 'company%' ORDER BY 1, 2"
    )
    before = conn.execute(listing, {"s": schema}).all()
    m.upgrade_connection(conn)
    assert conn.execute(listing, {"s": schema}).all() == before


def _create_replacement_tables(conn, m):
    md = sa.MetaData()
    m._announcements_table(md)
    m._shareholdings_table(md)
    md.create_all(conn)


def test_an_existing_replacement_row_always_wins_and_the_copy_is_idempotent(prod_shape):
    conn, m = prod_shape, _mig()
    _create_replacement_tables(conn, m)
    conn.execute(
        sa.text(
            "INSERT INTO company_filing_announcements (symbol, source, seq_id, announced_at, category, summary) "
            "VALUES ('KEI', 'nse', '101', :t, 'c', 'REPLACEMENT')"
        ),
        {"t": T0},
    )
    conn.execute(
        sa.text(
            "INSERT INTO company_filing_shareholdings (symbol, source, as_of, filed_on, promoter_pct, public_pct) "
            "VALUES ('KEI', 'nse', :q, :f, 1.0, 99.0)"
        ),
        {"q": date(2026, 3, 31), "f": date(2026, 4, 15)},
    )
    snapshots = []
    for _ in range(3):  # the third run proves a repeat changes nothing
        m.upgrade_connection(conn)
        snapshots.append(
            (
                conn.execute(sa.text("SELECT seq_id, summary FROM company_filing_announcements ORDER BY seq_id")).all(),
                conn.execute(sa.text("SELECT as_of, promoter_pct FROM company_filing_shareholdings ORDER BY as_of")).all(),
            )
        )
    assert snapshots[0] == snapshots[1] == snapshots[2]
    announcements, shareholdings = snapshots[0]
    assert dict(announcements)["101"] == "REPLACEMENT" and [s for s, _ in announcements] == ["101", "102", "103"]
    assert dict(shareholdings)[date(2026, 3, 31)] == 1.0 and len(shareholdings) == 2


def test_duplicate_keys_in_a_legacy_table_without_its_unique_constraint_keep_the_oldest_row(conn):
    m = _mig()
    ddl = SPECS["company_announcements"][2]
    conn.execute(sa.text(f"CREATE TABLE company_announcements (id BIGINT PRIMARY KEY, {ddl})"))
    for i, summary in ((1, "first"), (2, "second")):
        conn.execute(
            sa.text(
                "INSERT INTO company_announcements (id, symbol, source, seq_id, announced_at, category, summary) "
                "VALUES (:i, 'KEI', 'nse', '7', :t, 'c', :s)"
            ),
            {"i": i, "t": T0, "s": summary},
        )
    m.upgrade_connection(conn)
    assert conn.execute(sa.text("SELECT summary FROM company_filing_announcements")).scalars().all() == ["first"]


def test_a_legacy_row_with_a_missing_required_value_is_skipped_not_fatal(conn):
    m = _mig()
    ddl = SPECS["company_announcements"][2].replace(" NOT NULL", "")  # a legacy-shaped table that allows NULLs
    conn.execute(sa.text(f"CREATE TABLE company_announcements (id BIGINT PRIMARY KEY, {ddl})"))
    conn.execute(
        sa.text(
            "INSERT INTO company_announcements (id, symbol, source, seq_id, announced_at, category, summary) VALUES "
            "(1, 'KEI', 'nse', '1', now(), 'c', 'good'), (2, 'KEI', 'nse', '2', now(), 'c', NULL)"
        )
    )
    m.upgrade_connection(conn)
    assert conn.execute(sa.text("SELECT summary FROM company_filing_announcements")).scalars().all() == ["good"]


def test_offline_sql_mode_gives_a_clear_error_instead_of_a_confusing_one(monkeypatch):
    m = _mig()
    monkeypatch.setattr(m.context, "is_offline_mode", lambda: True, raising=False)
    with pytest.raises(RuntimeError, match="offline"):
        m.upgrade()


def test_downgrade_leaves_the_new_tables_alone_when_this_revision_did_not_create_them(conn):
    """A database built from scratch: f9c3o7m1p5n2 owns the new tables; downgrade must not drop them."""
    m = _mig()
    m.upgrade_connection(conn)
    m.downgrade_connection(conn)
    assert {"company_filing_announcements", "company_filing_shareholdings"} <= _tables(conn)


def test_downgrade_keeps_a_replacement_table_that_holds_filings_the_old_table_lacks(prod_shape):
    """Both tables existed before the upgrade and the replacement held its own filings (Codex P2): a downgrade
    must never drop a table that holds a row the legacy table does not have."""
    conn, m = prod_shape, _mig()
    m.upgrade_connection(conn)  # new tables now exist next to the old ones, copied from them
    conn.execute(
        sa.text(
            "INSERT INTO company_filing_announcements "
            "(symbol, source, seq_id, announced_at, category, summary) "
            "VALUES ('KEI', 'nse', 'only-in-new', :t, 'c', 'a filing the old table never had')"
        ),
        {"t": T0},
    )
    conn.execute(
        sa.text(
            "INSERT INTO company_filing_shareholdings "
            "(symbol, source, as_of, filed_on, promoter_pct, public_pct) "
            "VALUES ('KEI', 'nse', :q, :f, 30.0, 70.0)"
        ),
        {"q": date(2026, 9, 30), "f": date(2026, 10, 16)},
    )
    m.downgrade_connection(conn)
    assert {"company_filing_announcements", "company_filing_shareholdings"} <= _tables(conn)
    assert _count(conn, "company_filing_announcements") == 4
    assert _count(conn, "company_filing_shareholdings") == 3
    assert (_count(conn, "company_announcements"), _count(conn, "company_shareholdings")) == (3, 2)


def test_downgrade_keeps_a_replacement_row_that_was_changed_after_the_copy(prod_shape):
    """The same natural key but different content is data the old table does not hold: keep the table."""
    conn, m = prod_shape, _mig()
    m.upgrade_connection(conn)
    conn.execute(
        sa.text("UPDATE company_filing_announcements SET summary = 'edited later' WHERE seq_id = '101'")
    )
    conn.execute(
        sa.text("UPDATE company_filing_shareholdings SET promoter_pct = 1.0 WHERE as_of = :q"),
        {"q": date(2026, 3, 31)},
    )
    m.downgrade_connection(conn)
    assert {"company_filing_announcements", "company_filing_shareholdings"} <= _tables(conn)
    assert conn.execute(
        sa.text("SELECT summary FROM company_filing_announcements WHERE seq_id = '101'")
    ).scalar_one() == ("edited later")


def test_downgrade_never_drops_or_empties_a_replacement_table(prod_shape):
    """Identical rows prove nothing about who created the table (Codex round 3, P2): both tables may have
    existed before the upgrade. And a check-then-drop races the filings worker (P2). So a downgrade never
    drops, deletes from or truncates a replacement table, even when it is an exact copy of the old one."""
    conn, m = prod_shape, _mig()
    m.upgrade_connection(conn)  # the new tables are now exact copies of the old ones
    m.downgrade_connection(conn)
    assert {"company_filing_announcements", "company_filing_shareholdings"} <= _tables(conn)
    assert (_count(conn, "company_filing_announcements"), _count(conn, "company_filing_shareholdings")) == (
        3,
        2,
    )


def test_downgrade_contains_no_statement_that_removes_data():
    """The downgrade body is only its docstring: no SQL, no helper call, nothing that could remove data."""
    tree = ast.parse(MIGRATION.read_text(encoding="utf-8"))
    for name in ("downgrade_connection", "downgrade"):
        (func,) = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
        statements = [
            s for s in func.body if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))
        ]
        if name == "downgrade":  # the entry point may only hand its connection to downgrade_connection
            assert len(statements) == 1 and "downgrade_connection" in ast.unparse(statements[0])
        else:
            assert statements == []


def _stub_nse(monkeypatch):
    ann = {
        "symbol": "KEI",
        "seq_id": "900001",
        "an_dt": "21-Nov-2026 10:00:00",
        "desc": "Outcome of Board Meeting",
        "attchmntText": "text",
    }
    sh = {
        "symbol": "KEI",
        "date": "30-SEP-2026",
        "submissionDate": "16-OCT-2026",
        "pr_and_prgrp": "35",
        "public_val": "65",
    }
    monkeypatch.setattr(cf, "fetch_nse", lambda symbol: ([ann], [sh]))


def test_refresh_company_fails_on_the_old_shape_and_works_after_the_upgrade(
    db_session, prod_shape, monkeypatch
):
    """The production failure (psycopg UndefinedTable -> ProgrammingError), then the fix."""
    _stub_nse(monkeypatch)
    savepoint = db_session.begin_nested()
    with pytest.raises(ProgrammingError):
        cf.refresh_company(db_session, "KEI")
    savepoint.rollback()

    _mig().upgrade_connection(prod_shape)
    result = cf.refresh_company(db_session, "KEI")
    assert (result.announcements_added, result.shareholding_added, result.rejected) == (1, 1, [])
    assert _count(prod_shape, "company_filing_announcements") == 4  # 3 copied + 1 new
    again = cf.refresh_company(db_session, "KEI")
    assert (again.announcements_added, again.shareholding_added) == (0, 0)
