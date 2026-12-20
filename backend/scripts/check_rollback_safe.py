"""Fail CI if a new migration would stop the previous release from running (V2-M08-T02 G1).

Why: a failed deploy puts the previous images back on a database that is ALREADY migrated. release.sh runs
`alembic upgrade head` and never a downgrade (docs/DEPLOY.md, rollback section). So the older code must still
work on the newer schema. This script stands in for an "old code on new schema" test: it reads (never runs)
the `upgrade()` of every migration file a change adds and sorts each step:

- safe (old code can't notice): new table, new index, new column that is nullable or has a server default,
  a constraint or unique index on a new table or on columns added in the same file, letting a column added
  in the same file (named as a literal) or one declared `existing_nullable=True` hold empty values;
- breaks old code: drop, rename, type change, NOT NULL, a new constraint, unique index or trigger on an
  existing table, and letting an existing column hold empty values (old code may assume it is always
  filled; owner decision 18 Dec 2026);
- can't tell by reading: raw SQL outside a small allow-list, `op.get_bind()`, any other `op.*` call.

The last two fail unless the migration's docstring carries one written line:

    Rollback: safe - <why it is safe, checked by hand>
    Rollback: NOT safe, owner approved YYYY-MM-DD - <what breaks, and the plan if a deploy fails>

A marked migration passes and its marker is printed, so the reviewer and the owner see it. A migration file
that already exists on the base may change only in formatting, comments or docstrings, and may not be deleted.

Base (owner decision D2, 18 Dec 2026): the pull request's base branch. In CI the checked-out commit is the
PR's merge commit, so its first parent `HEAD^1` (the default) is the base branch. Every migration reaches
`main` through a PR, so each one is checked once; on nightly or deploy runs `HEAD^1..HEAD` re-checks the
last merge. No database, no network, no import of the app: it only reads files through git.

Before a deploy (option B, owner 18 Dec 2026), pass the commit production runs as --base: every migration
added since then is checked again and every marker is printed (docs/DEPLOY.md).

Usage (from anywhere in the repo):

    python backend/scripts/check_rollback_safe.py [--base HEAD^1] [--head HEAD]
    python backend/scripts/check_rollback_safe.py --base <production commit> --head origin/main

Exit code: 0 passed, 1 a problem was found, 2 the check could not run (e.g. the base commit is missing).
"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

VERSIONS = "backend/alembic/versions"

BREAKS = "breaks"
UNKNOWN = "unknown"

OLD_CODE = "old code"  # every "breaks" reason says what the previous release would hit

# op.* calls that change nothing the old code can see, or only name things.
HARMLESS_OPS = frozenset({"f", "inline_literal", "get_context", "create_table_comment", "create_sequence"})
ALWAYS_BREAKS = {
    "drop_table": "drops a table the old code may still use",
    "drop_column": "drops a column the old code may still read or write",
    "drop_index": "drops an index (old code may rely on its speed or uniqueness)",
    "drop_constraint": "drops a constraint the old code may rely on",
    "rename_table": "renames a table the old code still uses by its old name",
    "drop_sequence": "drops a sequence the old code may still use",
}

DASHES = "-\u2013\u2014"  # hyphen, en dash, em dash
MARKER_SAFE = re.compile(rf"^Rollback:\s*safe\s*[{DASHES}]\s*(\S.*)$")
MARKER_NOT_SAFE = re.compile(
    rf"^Rollback:\s*NOT safe, owner approved \d{{4}}-\d{{2}}-\d{{2}}\s*[{DASHES}]\s*(\S.*)$"
)
# Only a line that starts "Rollback: safe" or "Rollback: NOT safe" is a marker; other "Rollback: ..." lines are
# advice in prose, which migrations on main already carry (e.g. "Rollback: switch BRAIN_MULTI_HORIZON off first").
MARKER_ATTEMPT = re.compile(r"^Rollback:\s*(?:not\s+)?safe\b", re.I)
MARKER_FORMS = "'Rollback: safe - <reason>' or 'Rollback: NOT safe, owner approved YYYY-MM-DD - <reason>'"


@dataclass(frozen=True)
class Finding:
    line: int
    step: str
    group: str  # BREAKS or UNKNOWN
    why: str


@dataclass
class Review:
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


# --- reading the migration ------------------------------------------------------------------------


def _key(node: ast.AST | None) -> str:
    """A comparable name for a table or column argument: the literal text, or the expression as written."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return _ident(node.value)
    return ast.unparse(node) if node is not None else ""


def _ident(name: str) -> str:
    # '"public"."orders"', 'public.orders' and 'orders' are the same table.
    return name.replace('"', "").strip().lower().removeprefix("public.")


def _other_schema(call: ast.Call) -> bool:
    """True when the step names a schema other than public (or one that is not a literal)."""
    schema = _kw(call, "schema")
    return schema is not None and _const(schema) not in (None, "public")


def _arg(call: ast.Call, index: int, name: str) -> ast.AST | None:
    if len(call.args) > index:
        return call.args[index]
    return next((kw.value for kw in call.keywords if kw.arg == name), None)


def _kw(call: ast.Call, name: str) -> ast.AST | None:
    return next((kw.value for kw in call.keywords if kw.arg == name), None)


def _const(node: ast.AST | None, missing: object = None) -> object:
    """The literal value of a keyword, `missing` when absent, or ... when it is not a literal."""
    if node is None:
        return missing
    if isinstance(node, ast.Constant):
        return node.value
    return ...


def _names(node: ast.AST | None) -> list[str] | None:
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_key(element) for element in node.elts]
    return None


def _op_name(call: ast.Call) -> str | None:
    func = call.func
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "op":
        return func.attr
    return None


class _Migration:
    """The upgrade() of one migration file and the helpers it calls (downgrade and its helpers skipped)."""

    def __init__(self, source: str):
        self.tree = ast.parse(source)
        self.functions = {n.name: n for n in self.tree.body if isinstance(n, ast.FunctionDef)}
        self.constants: dict[str, ast.AST] = {}
        for node in self.tree.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        self.constants[target.id] = node.value
        self.parents: dict[ast.AST, ast.AST] = {}
        self.calls: list[ast.Call] = []
        self.new_tables: set[str] = set()
        self.added: set[tuple[str, str]] = set()  # (table, column) added by this migration
        if "upgrade" in self.functions:
            self._collect()

    def _collect(self) -> None:
        todo, seen = ["upgrade"], set()
        while todo:
            name = todo.pop()
            if name in seen or name == "downgrade":
                continue
            seen.add(name)
            for node in ast.walk(self.functions[name]):
                for child in ast.iter_child_nodes(node):
                    self.parents[child] = node
                if isinstance(node, ast.Call):
                    self.calls.append(node)
                    if isinstance(node.func, ast.Name) and node.func.id in self.functions:
                        todo.append(node.func.id)
        self.calls.sort(key=lambda c: (c.lineno, c.col_offset))
        # Pass 1: what the migration creates, so later steps on those tables and columns count as safe.
        for call in self.calls:
            op_name = _op_name(call)
            if _other_schema(call):
                continue  # tables are tracked in public only; the step itself is reported as unknown
            if op_name == "create_table":
                self.new_tables.add(_key(_arg(call, 0, "table_name")))
            elif op_name == "add_column":
                column = _arg(call, 1, "column")
                if isinstance(column, ast.Call) and column.args:
                    self.added.add((_key(_arg(call, 0, "table_name")), _key(column.args[0])))
            elif op_name == "execute":
                for statement in self.sql_of(call) or []:
                    _note_sql_creations(statement, self.new_tables, self.added)

    def sql_of(self, call: ast.Call) -> list[str] | None:
        """The SQL statements an op.execute() runs, or None when they can't be read from the file."""
        texts = self._texts(_arg(call, 0, "sqltext"), call)
        if texts is None:
            return None
        return [statement for text in texts for statement in split_sql(text)]

    def _texts(self, node: ast.AST | None, at: ast.AST) -> list[str] | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [node.value]
        if isinstance(node, ast.Call) and node.args:
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
            if name == "text":
                return self._texts(node.args[0], at)
            return None
        if isinstance(node, ast.Name):
            loop = self._loop_over(node.id, at)
            if loop is not None:
                return self._literal_strings(loop.iter)
            if node.id in self.constants:
                return self._literal_strings(self.constants[node.id])
        return None

    def _loop_over(self, name: str, at: ast.AST) -> ast.For | None:
        node = self.parents.get(at)
        while node is not None:
            if isinstance(node, ast.For) and isinstance(node.target, ast.Name) and node.target.id == name:
                return node
            node = self.parents.get(node)
        return None

    def _literal_strings(self, node: ast.AST) -> list[str] | None:
        if isinstance(node, ast.Name) and node.id in self.constants:
            node = self.constants[node.id]
        try:
            value = ast.literal_eval(node)
        except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
            return None
        if isinstance(value, str):
            return [value]
        if isinstance(value, (list, tuple)) and all(isinstance(v, str) for v in value):
            return list(value)
        return None

    def table_is_new(self, node: ast.AST | None) -> bool:
        return _key(node) in self.new_tables

    def columns_are_new(self, table: ast.AST | None, columns: ast.AST | None) -> bool:
        names = _names(columns)
        return bool(names) and all((_key(table), name) in self.added for name in names)


def analyse(source: str) -> list[Finding]:
    """Every step of upgrade() that would break the previous release, or that can't be judged by reading."""
    migration = _Migration(source)
    if "upgrade" not in migration.functions:
        return [Finding(1, "upgrade", UNKNOWN, "no upgrade() function to read")]
    findings: list[Finding] = []
    for call in migration.calls:
        op_name = _op_name(call)
        if op_name is None or op_name in HARMLESS_OPS:
            continue
        if _other_schema(call):
            findings.append(Finding(call.lineno, op_name, UNKNOWN, "a step in another schema; judge by hand"))
            continue
        for group, why in _judge(migration, op_name, call):
            findings.append(Finding(call.lineno, op_name, group, why))
    return findings


def _judge(m: _Migration, op_name: str, call: ast.Call) -> list[tuple[str, str]]:
    if op_name in ALWAYS_BREAKS:
        return [(BREAKS, f"{ALWAYS_BREAKS[op_name]}; {OLD_CODE} runs on this schema after a rollback")]
    if op_name == "create_table":
        return []
    if op_name == "add_column":
        return _judge_add_column(call)
    if op_name == "alter_column":
        return [] if m.table_is_new(_arg(call, 0, "table_name")) else _judge_alter_column(m, call)
    if op_name == "create_index":
        unique = _const(_kw(call, "unique"), missing=False)
        if unique is False or m.table_is_new(_arg(call, 1, "table_name")):
            return []
        if unique is ...:
            return [(UNKNOWN, "unique= is not a literal")]
        if m.columns_are_new(_arg(call, 1, "table_name"), _arg(call, 2, "columns")):
            return []
        return [(BREAKS, f"a unique index on an existing table; {OLD_CODE} may write duplicates and fail")]
    if op_name in ("create_foreign_key", "create_unique_constraint", "create_primary_key"):
        table = _arg(call, 1, "source_table" if op_name == "create_foreign_key" else "table_name")
        columns = _arg(call, 3, "local_cols") if op_name == "create_foreign_key" else _arg(call, 2, "columns")
        if m.table_is_new(table) or m.columns_are_new(table, columns):
            return []
        return [(BREAKS, f"a new constraint on existing columns; {OLD_CODE} may write rows it now refuses")]
    if op_name in ("create_check_constraint", "create_exclude_constraint"):
        if m.table_is_new(_arg(call, 1, "table_name")):
            return []
        return [(BREAKS, f"a new constraint on an existing table; {OLD_CODE} may write rows it now refuses")]
    if op_name == "execute":
        statements = m.sql_of(call)
        if statements is None:
            return [(UNKNOWN, "raw SQL the script cannot read (not a literal string)")]
        return [r for s in statements if (r := judge_sql(s, m.new_tables, m.added)) is not None]
    if op_name == "get_bind":
        return [(UNKNOWN, "runs SQL through the connection, which the script cannot read")]
    return [(UNKNOWN, f"op.{op_name} is not a step the script knows")]


def _judge_add_column(call: ast.Call) -> list[tuple[str, str]]:
    column = _arg(call, 1, "column")
    if not (
        isinstance(column, ast.Call)
        and getattr(column.func, "attr", getattr(column.func, "id", "")) == "Column"
    ):
        return [(UNKNOWN, "the column is not written as sa.Column(...)")]
    primary = _const(_kw(column, "primary_key"), missing=False)
    nullable = _const(_kw(column, "nullable"), missing=not primary)
    default = _const(_kw(column, "server_default"), missing=None)
    if nullable is ... or primary is ...:
        return [(UNKNOWN, "nullable= or primary_key= is not a literal")]
    if nullable is False and default is None:
        return [(BREAKS, f"a NOT NULL column with no server default; {OLD_CODE} inserts rows without it")]
    return []


def _judge_alter_column(m: _Migration, call: ast.Call) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    # Letting a column hold empty values is harmless when old code can't know the column (added here) or when
    # it already could (declared existing_nullable=True). Only a literal name counts as "added here": names
    # held in variables are compared as written, so two loops over `c` would look like the same column.
    name = _arg(call, 1, "column_name")
    literal = isinstance(name, ast.Constant) and isinstance(name.value, str)
    column_is_new = literal and m.columns_are_new(_arg(call, 0, "table_name"), ast.List([name]))
    was_nullable = _const(_kw(call, "existing_nullable")) is True
    for kw in call.keywords:
        name = kw.arg or ""
        if name.startswith("existing_") or name in ("comment", "schema", "table_name", "column_name"):
            continue
        value = _const(kw.value)
        if name == "nullable":
            if value is False:
                out.append((BREAKS, f"makes a column NOT NULL; {OLD_CODE} may insert rows without it"))
            elif value is True:
                if column_is_new or was_nullable:
                    continue
                out.append(
                    (BREAKS, f"lets a column hold empty values; {OLD_CODE} may assume it is always filled")
                )
            else:
                out.append((UNKNOWN, "nullable= is not a literal"))
        elif name == "server_default":
            if value is None:
                out.append((BREAKS, f"removes a server default {OLD_CODE} may rely on"))
        elif name == "type_":
            out.append((BREAKS, f"changes a column type {OLD_CODE} reads and writes"))
        elif name == "new_column_name":
            out.append((BREAKS, f"renames a column {OLD_CODE} still uses by its old name"))
        else:
            out.append((UNKNOWN, f"alter_column {name}= is not a change the script knows"))
    return out


# --- raw SQL --------------------------------------------------------------------------------------

_DOLLAR = re.compile(r"\$[A-Za-z_]*\$")
_NAME = r'((?:"[^"]+"|[\w]+)(?:\.(?:"[^"]+"|[\w]+))?)'
_CREATE_TABLE = re.compile(rf"^CREATE\s+(?:UNLOGGED\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?{_NAME}", re.I)
_CREATE_INDEX = re.compile(
    rf"^CREATE\s+(UNIQUE\s+)?INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+NOT\s+EXISTS\s+)?(?:{_NAME}\s+)?ON\s+(?:ONLY\s+)?{_NAME}",
    re.I,
)
_ALTER_TABLE = re.compile(rf"^ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?{_NAME}\s+(.*)$", re.I | re.S)
_ADD_COLUMN = re.compile(rf"^ADD\s+(?:COLUMN\s+)?(?:IF\s+NOT\s+EXISTS\s+)?{_NAME}\s", re.I)
_TRIGGER = re.compile(
    rf"^CREATE\s+(?:OR\s+REPLACE\s+)?(?:CONSTRAINT\s+)?TRIGGER\s+.*?\sON\s+{_NAME}", re.I | re.S
)
_FUNCTION = re.compile(r"^CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s", re.I)
_ALTER_COLUMN = re.compile(rf"^ALTER\s+(?:COLUMN\s+)?{_NAME}\s", re.I)


def split_sql(text: str) -> list[str]:
    """Split on `;`, but not inside 'quotes' or $$ function bodies $$."""
    parts: list[str] = []
    buf: list[str] = []
    i, quote, dollar = 0, False, None
    while i < len(text):
        if dollar:
            if text.startswith(dollar, i):
                buf.append(dollar)
                i += len(dollar)
                dollar = None
                continue
        elif quote:
            quote = text[i] != "'"
        else:
            match = _DOLLAR.match(text, i)
            if match:
                dollar = match.group()
                buf.append(dollar)
                i = match.end()
                continue
            if text[i] == "'":
                quote = True
            elif text[i] == ";":
                parts.append("".join(buf))
                buf = []
                i += 1
                continue
        buf.append(text[i])
        i += 1
    parts.append("".join(buf))
    return [" ".join(part.split()) for part in parts if part.strip()]


def _split_actions(text: str) -> list[str]:
    """ALTER TABLE actions split on top-level commas (not inside NUMERIC(10, 2) or quotes)."""
    actions, buf, depth, quote = [], [], 0, False
    for ch in text:
        if quote:
            quote = ch != "'"
        elif ch == "'":
            quote = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            actions.append("".join(buf).strip())
            buf = []
            continue
        buf.append(ch)
    actions.append("".join(buf).strip())
    return [a for a in actions if a]


def _note_sql_creations(statement: str, new_tables: set[str], added: set[tuple[str, str]]) -> None:
    if match := _CREATE_TABLE.match(statement):
        new_tables.add(_ident(match.group(1)))
    elif match := _ALTER_TABLE.match(statement):
        table = _ident(match.group(1))
        for action in _split_actions(match.group(2)):
            if column := _ADD_COLUMN.match(action):
                added.add((table, _ident(column.group(1))))


def judge_sql(statement: str, new_tables: set[str], added: set[tuple[str, str]]) -> tuple[str, str] | None:
    """None when the statement is safe for the previous release, else (group, why)."""
    upper = statement.upper()
    if _FUNCTION.match(statement) or upper.startswith("COMMENT ON ") or _CREATE_TABLE.match(statement):
        return None
    if match := _CREATE_INDEX.match(statement):
        if not match.group(1) or _ident(match.group(3)) in new_tables:
            return None
        return (
            BREAKS,
            f"a unique index on the existing table {_ident(match.group(3))}; {OLD_CODE} may "
            "write duplicates and fail",
        )
    if match := _TRIGGER.match(statement):
        table = _ident(match.group(1))
        if table in new_tables:
            return None
        return (
            BREAKS,
            f"a trigger on the existing table {table}; it can refuse or change writes {OLD_CODE} makes",
        )
    if match := _ALTER_TABLE.match(statement):
        table = _ident(match.group(1))
        if table in new_tables:
            return None
        for action in _split_actions(match.group(2)):
            result = _judge_alter_action(table, action, added)
            if result is not None:
                return result
        return None
    if re.match(r"^(DROP|TRUNCATE)\s", upper):
        return (BREAKS, f"removes something {OLD_CODE} may still use")
    return (UNKNOWN, f"SQL the script does not judge: {statement[:60]}")


def _judge_alter_action(table: str, action: str, added: set[tuple[str, str]]) -> tuple[str, str] | None:
    upper = " ".join(action.upper().split())
    if _ADD_COLUMN.match(action) and not upper.startswith("ADD CONSTRAINT"):
        if re.search(r"\b(REFERENCES|UNIQUE|CHECK|PRIMARY\s+KEY|GENERATED)\b", upper):
            return (UNKNOWN, f"a column with a constraint on {table}; judge by hand")
        if "NOT NULL" in upper and " DEFAULT " not in f" {upper} ":
            return (
                BREAKS,
                f"a NOT NULL column with no default on {table}; {OLD_CODE} inserts rows without it",
            )
        return None
    if upper.startswith(("DROP ", "RENAME ")):
        return (BREAKS, f"drops or renames something on {table} that {OLD_CODE} may still use")
    if upper.startswith("ALTER "):
        if upper.endswith("DROP NOT NULL"):
            column = _ALTER_COLUMN.match(action)
            if column and (table, _ident(column.group(1))) in added:
                return None  # a column this migration adds: old code can't know it
            return (
                BREAKS,
                f"lets a column of {table} hold empty values; {OLD_CODE} may assume it is always filled",
            )
        if " SET DEFAULT " in f"{upper} ":
            return None
        return (BREAKS, f"changes a column of {table} that {OLD_CODE} reads and writes")
    if upper.startswith("ADD "):
        return (
            BREAKS,
            f"a new constraint on the existing table {table}; {OLD_CODE} may write rows it refuses",
        )
    return (UNKNOWN, f"ALTER TABLE {table} {action[:40]}: not a change the script knows")


# --- the marker and the review of one file --------------------------------------------------------


def _marker_lines(source: str) -> list[str]:
    doc = ast.get_docstring(ast.parse(source)) or ""
    return [line.strip() for line in doc.splitlines() if MARKER_ATTEMPT.match(line.strip())]


def review_added(filename: str, source: str) -> Review:
    review = Review()
    try:
        findings = analyse(source)
        markers = _marker_lines(source)
    except SyntaxError as exc:
        review.problems.append(f"{filename}: cannot be read as Python ({exc.msg}, line {exc.lineno})")
        return review
    bad = [m for m in markers if not (MARKER_SAFE.match(m) or MARKER_NOT_SAFE.match(m))]
    for line in bad:
        review.problems.append(f"{filename}: '{line}' - a Rollback: line must read {MARKER_FORMS}")
    if markers and not bad:
        review.notes.extend(f"{filename}: {line}" for line in markers)
        return review
    if not markers:
        review.problems.extend(f"{filename}:{f.line} {f.step}: {f.why}" for f in findings)
    return review


def _without_docstrings(tree: ast.AST) -> str:
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                node.body = body[1:] or [ast.Pass()]
    return ast.dump(tree)


def review_edited(filename: str, before: str, after: str) -> list[str]:
    """An existing migration may have run in production: only formatting, comments, docstrings may change."""
    try:
        same = _without_docstrings(ast.parse(before)) == _without_docstrings(ast.parse(after))
    except SyntaxError:
        same = False
    if same:
        return []
    return [
        f"{filename}: an existing migration was edited. It may already have run in production; add a new "
        "migration instead (only formatting, comments and docstrings may change)"
    ]


# --- git and the command line ---------------------------------------------------------------------


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, encoding="utf-8")


def run(repo: Path, base: str, head: str) -> tuple[int, list[str], list[str]]:
    for rev in (base, head):
        if _git(repo, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}").returncode != 0:
            return (
                2,
                [],
                [
                    f"the {'base' if rev == base else 'head'} commit '{rev}' is not available "
                    "(CI needs fetch-depth: 2 so that HEAD^1 exists)"
                ],
            )
    diff = _git(repo, "diff", "--name-status", "--no-renames", base, head, "--", VERSIONS)
    if diff.returncode != 0:
        return 2, [], [f"git diff failed: {diff.stderr.strip()[:200]}"]
    notes: list[str] = []
    problems: list[str] = []
    changed = 0
    for line in diff.stdout.splitlines():
        status, _, path = line.partition("\t")
        if not path.endswith(".py") or path.endswith("__init__.py"):
            continue
        changed += 1
        name = path.rsplit("/", 1)[-1]
        if status == "A":
            review = review_added(name, _git(repo, "show", f"{head}:{path}").stdout)
            notes += review.notes
            problems += review.problems
        elif status == "M":
            before = _git(repo, "show", f"{base}:{path}").stdout
            problems += review_edited(name, before, _git(repo, "show", f"{head}:{path}").stdout)
        elif status == "D":
            problems.append(f"{name}: a migration was deleted. It may already have run in production")
        else:
            problems.append(f"{name}: unexpected change '{status}' to a migration file")
    if not changed:
        notes.append(f"no migration added or changed since {base}")
    return (1 if problems else 0), notes, problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="HEAD^1", help="compare with this commit (default: HEAD^1)")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--repo", default=None, help="repository folder (default: the one this script is in)")
    args = parser.parse_args(argv)
    repo = Path(args.repo) if args.repo else Path(__file__).resolve().parents[2]
    code, notes, problems = run(repo, args.base, args.head)
    for note in notes:
        print(f"Rollback check: {note}")
    if code == 2:
        print("Rollback check could not run:", *problems, sep="\n  ", file=sys.stderr)
    elif problems:
        print(
            "Rollback check FAILED: the previous release might not run on this schema after a rollback.",
            *problems,
            sep="\n  - ",
            file=sys.stderr,
        )
        print("Make the migration additive, or add one docstring line: " + MARKER_FORMS, file=sys.stderr)
    else:
        print("Rollback check passed.")
    return code


if __name__ == "__main__":
    sys.exit(main())
