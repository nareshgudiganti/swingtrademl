"""Fail when the models and the migrations drift in a NEW way (Alembic autogenerate vs a migrated database).

`alembic check` reports every difference between the models and a database built by `alembic upgrade head`:
server defaults, NULL / NOT NULL, constraint and index names, types. A known backlog of such differences
is recorded in tests/alembic_baseline.json (tracked as #423 defaults, #424 nullability, #425 naming, #422).
This script compares the current differences with that file:

- a difference NOT in the baseline is new drift -> exit 1 (it must be fixed, never added to the baseline);
- a baseline entry that no longer shows up is fixed -> reported, exit 0 (remove it from the baseline so it
  cannot come back unnoticed; `--write-baseline` rewrites the file from the current state).

Usage (from backend/, after `alembic upgrade head` on a throwaway database):

    DATABASE_URL=postgresql+psycopg://.../swing_trade_ml_migrate_test python scripts/check_alembic_drift.py
    ... python scripts/check_alembic_drift.py --write-baseline     # owner-approved baseline changes only

Refuses to run unless the database passes swing_trade_ml.core.db_guard (local, name ends in `_test`,
no URL query parameters) and is at the migration head; the guard runs before the application settings
load, and no message ever prints the URL or a setting value.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
BASELINE = BACKEND / "tests" / "alembic_baseline.json"

CATEGORIES = {
    "modify_default": "#423 server default",
    "modify_nullable": "#424 nullability",
    "modify_type": "#422 column type",
    "add_constraint": "#425 constraint/index naming",
    "remove_constraint": "#425 constraint/index naming",
    "add_index": "#425 constraint/index naming",
    "remove_index": "#425 constraint/index naming",
}


def _flat(diffs: Iterable) -> list[tuple]:
    out: list[tuple] = []
    for item in diffs:
        if isinstance(item, list):  # table-level changes come as a list of tuples
            out.extend(_flat(item))
        else:
            out.append(item)
    return out


def _name(obj) -> str:
    """A stable name for a constraint or index object, or its columns when it has no name."""
    name = getattr(obj, "name", None)
    if name:
        return str(name)
    cols = getattr(obj, "columns", None)
    return ",".join(sorted(c.name for c in cols)) if cols is not None else "?"


def _column_names(obj) -> list[str]:
    """Column names in the object's own order (the order is part of a composite definition); an expression
    column without a name is written as its SQL text."""
    return [str(getattr(c, "name", None) or c) for c in getattr(obj, "columns", [])]


def _definition(obj) -> str:
    """What a constraint or index IS, so a baseline entry for one definition cannot excuse another that
    shares its name (a unique constraint moved to another column, an index made unique, a changed check)."""
    kind = type(obj).__name__
    if kind == "Index":
        expressions = [str(e) for e in getattr(obj, "expressions", [])] or _column_names(obj)
        return f"Index({', '.join(expressions)}) unique={bool(obj.unique)}"
    if kind == "ForeignKeyConstraint":
        refs = [str(getattr(e, "target_fullname", e)) for e in getattr(obj, "elements", [])]
        options = f" ondelete={obj.ondelete} onupdate={obj.onupdate} deferrable={obj.deferrable}"
        return f"ForeignKeyConstraint({', '.join(_column_names(obj))}) -> {', '.join(refs)}{options}"
    if kind == "CheckConstraint":
        return f"CheckConstraint({getattr(obj.sqltext, 'text', obj.sqltext)})"
    return f"{kind}({', '.join(_column_names(obj))})"


def _table_of(obj) -> str:
    table = getattr(obj, "table", None)
    return str(getattr(table, "name", "?"))


def _default_text(value) -> str | None:
    if value is None:
        return None
    arg = getattr(value, "arg", value)
    return str(getattr(arg, "text", arg))


def to_records(diffs: Iterable) -> list[dict]:
    """Alembic autogenerate output -> plain, sorted, comparable records (kind, table, column, detail)."""
    records: list[dict] = []
    for d in _flat(diffs):
        kind = d[0]
        if kind in {"modify_default", "modify_nullable", "modify_type", "modify_comment"}:
            _, _schema, table, column, _kw, old, new = d[:7]
            if kind == "modify_default":
                detail = (
                    f"server default {_default_text(old)!r} in the database, "
                    f"{_default_text(new)!r} in the model"
                )
            elif kind == "modify_nullable":
                detail = f"nullable={old} in the database, nullable={new} in the model"
            else:
                detail = f"{old!r} in the database, {new!r} in the model"
            records.append({"kind": kind, "table": table, "column": column, "detail": detail})
        elif kind in {"add_constraint", "remove_constraint", "add_index", "remove_index"}:
            obj = d[1]
            records.append(
                {"kind": kind, "table": _table_of(obj), "column": _name(obj), "detail": _definition(obj)}
            )
        elif kind in {"add_column", "remove_column"}:
            table = d[2]
            records.append({"kind": kind, "table": table, "column": d[3].name, "detail": ""})
        elif kind in {"add_table", "remove_table"}:
            records.append({"kind": kind, "table": d[1].name, "column": "", "detail": ""})
        else:
            records.append({"kind": str(kind), "table": "?", "column": "?", "detail": repr(d)[:160]})
    for r in records:
        r["category"] = CATEGORIES.get(r["kind"], "uncategorized")
    return sorted(records, key=lambda r: (r["category"], r["table"], r["column"], r["kind"]))


def key(record: Mapping) -> tuple[str, str, str, str]:
    """Identity of a difference. The detail (old and new value) is part of it: a recorded
    "default 'owner' vs none" must not also excuse a later "default 'everyone' vs none"."""
    return (record["kind"], record["table"], record["column"], record["detail"])


def compare(current: Sequence[Mapping], baseline: Sequence[Mapping]) -> tuple[list[dict], list[dict]]:
    """(new drift not in the baseline, baseline entries that are gone)."""
    base_keys = {key(b) for b in baseline}
    cur_keys = {key(c) for c in current}
    new = [dict(c) for c in current if key(c) not in base_keys]
    fixed = [dict(b) for b in baseline if key(b) not in cur_keys]
    return new, fixed


def load_baseline(path: Path = BASELINE) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["differences"]


def baseline_document(records: Sequence[Mapping]) -> dict:
    counts: dict[str, int] = {}
    for r in records:
        counts[r["category"]] = counts.get(r["category"], 0) + 1
    return {
        "about": (
            "Known differences between the models and a database built by `alembic upgrade head` "
            "(alembic check). Allowed for now; NEW differences fail scripts/check_alembic_drift.py. "
            "Each fixed entry must be removed. Categories: #423 defaults, #424 nullability, "
            "#425 naming, #422 overall."
        ),
        "counts": dict(sorted(counts.items())),
        "differences": [dict(r) for r in records],
    }


def current_differences(database_url: str) -> list[dict]:
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from sqlalchemy import create_engine

    from swing_trade_ml.db import models  # noqa: F401 - registers every table on Base
    from swing_trade_ml.db.base import Base

    engine = create_engine(database_url)
    try:
        with engine.connect() as conn:
            ctx = MigrationContext.configure(
                conn, opts={"compare_type": True, "compare_server_default": True}
            )
            return to_records(compare_metadata(ctx, Base.metadata))
    finally:
        engine.dispose()


def at_head(current: Sequence[str], heads: Sequence[str]) -> bool:
    """True when the database's recorded revisions are exactly the migration heads."""
    return bool(current) and sorted(current) == sorted(heads)


def database_revisions(database_url: str) -> list[str]:
    """The revisions recorded in the database's alembic_version table (empty when it has none)."""
    from sqlalchemy import create_engine, text

    engine = create_engine(database_url)
    try:
        with engine.connect() as conn:
            if not conn.execute(text("SELECT to_regclass('alembic_version') IS NOT NULL")).scalar_one():
                return []
            return list(conn.execute(text("SELECT version_num FROM alembic_version")).scalars().all())
    finally:
        engine.dispose()


def migration_heads() -> list[str]:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    return list(ScriptDirectory.from_config(Config(str(BACKEND / "alembic.ini"))).get_heads())


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    # The guard runs BEFORE the application settings load: settings validation errors can echo the
    # values they were given (an API key, a secret), and the guard needs no settings. Only the
    # exception class is ever printed below, never its message.
    from swing_trade_ml.core.db_guard import assert_local_test_database, assert_no_connection_overrides

    database_url = os.environ.get("DATABASE_URL", "")
    try:
        assert_no_connection_overrides(os.environ)
        assert_local_test_database(database_url)
    except RuntimeError as refusal:  # the message never contains the URL
        print(refusal, file=sys.stderr)
        return 2

    try:
        from swing_trade_ml.core.config import settings

        assert_local_test_database(settings.DATABASE_URL)  # the URL the app would really use
        database_url = settings.DATABASE_URL
        if not at_head(database_revisions(database_url), migration_heads()):
            print(
                "Refusing to continue: the database is not at the migration head. Run "
                "`alembic upgrade head` on this throwaway database first.",
                file=sys.stderr,
            )
            return 2
        current = current_differences(database_url)
    except RuntimeError as refusal:
        print(refusal, file=sys.stderr)
        return 2
    except Exception as failure:  # noqa: BLE001 - never print the message: it can contain credentials
        print(f"The drift check could not run ({type(failure).__name__}).", file=sys.stderr)
        return 2
    if "--write-baseline" in args:
        BASELINE.write_text(json.dumps(baseline_document(current), indent=1) + "\n", encoding="utf-8")
        print(f"Baseline written: {len(current)} differences.")
        return 0

    new, fixed = compare(current, load_baseline())
    for r in fixed:
        print(f"FIXED (remove from the baseline): {r['kind']} {r['table']}.{r['column']}")
    if new:
        print("New model/migration drift (not in tests/alembic_baseline.json):", file=sys.stderr)
        for r in new:
            line = f"  - [{r['category']}] {r['kind']} {r['table']}.{r['column']}: {r['detail']}"
            print(line, file=sys.stderr)
        return 1
    print(f"No new drift: {len(current)} known differences, all in the baseline.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
