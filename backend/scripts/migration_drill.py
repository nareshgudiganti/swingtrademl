# ruff: noqa: E501  (long plain-English lines)
"""Migration drill (#769): build from empty, then step the newest N migrations down and back up.

What it proves, on a throwaway local database:

1. `alembic upgrade head` builds the schema from an EMPTY database (the same command release.sh runs);
2. each of the newest N migrations has a downgrade that runs: one step at a time from head, to the parent (`downgrade -1`; at a merge point the first parent, named explicitly);
3. `upgrade head` works again after those downgrades, and the rebuilt schema still matches the models
   (scripts/check_migrations.py's table and column comparison);
4. a static list of EVERY migration whose `downgrade()` does nothing or refuses (it is not run, only read).

It never touches a real database: it refuses unless DATABASE_URL passes swing_trade_ml.core.db_guard
(localhost, name ends in `_test`, no URL query parameters), and it refuses a database that already has
tables, so step 1 really starts from empty. The URL is never printed.

Usage (from backend/, Docker Postgres up, a fresh database):

    docker exec stml-postgres createdb -U swingtrade swing_trade_ml_drill_test
    DATABASE_URL=postgresql+psycopg://.../swing_trade_ml_drill_test python scripts/migration_drill.py --newest 15
    docker exec stml-postgres dropdb -U swingtrade swing_trade_ml_drill_test

Exit code 0 only when every step passed and no migration is listed as lacking a downgrade among the newest N.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]

EMPTY = "empty"  # downgrade() has no statements (only a docstring and/or `pass`)
REFUSES = "refuses"  # downgrade() only raises (e.g. NotImplementedError)
MISSING = "missing"  # no downgrade() at all
HAS_BODY = "has_body"

# Migrations whose downgrade does nothing ON PURPOSE (each file says why). They are listed in every report but do not
# fail the drill. A new migration with an empty or refusing downgrade is NOT here, so it fails the drill until it gets
# a real downgrade or the owner accepts it into this list. Because these keep their tables, a downgrade all the way to
# an empty database stops at 0001_initial (ml_models is still referenced by the kept lane tables).
KEPT_ON_PURPOSE = {
    "d5b2c8a39e04": "long-term strategies set to advisory; a code rollback must never re-arm automated execution",
    "p1a2n3s4f5r6": "Plus plan users moved to Free and the Plus plan removed; not reversible as data",
    "mrs5p1a8c3d2": "model_research_slots table kept: the owner's research notes",
    "lane5h4d0w1a": "lane_picks / lane_outcomes tables kept: recorded shadow evidence",
    "mdlrole1a2b3": "ml_models.model_role column kept: recorded model roles are evidence",
}


def classify_downgrade(source: str) -> str:
    """Read a migration file's text and say what its downgrade() does, without running it."""
    tree = ast.parse(source)
    func = next(
        (n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "downgrade"),
        None,
    )
    if func is None:
        return MISSING
    body = [
        s
        for s in func.body
        if not (
            isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and isinstance(s.value.value, str)
        )
        and not isinstance(s, ast.Pass)
    ]
    if not body:
        return EMPTY
    if all(isinstance(s, ast.Raise) for s in body):
        return REFUSES
    return HAS_BODY


@dataclass
class Step:
    action: str  # "upgrade head", "downgrade to <target>", "schema check"
    revision: str | None  # the revision stepped down from (downgrade) or reached (upgrade)
    ok: bool
    seconds: float
    error: str | None = None  # exception type and first line only


@dataclass
class Report:
    head: str = ""
    total_migrations: int = 0
    newest_n: int = 0
    steps: list[Step] = field(default_factory=list)
    untested: list[str] = field(default_factory=list)  # newest-N revisions not reached after a failure
    no_working_downgrade: list[dict] = field(default_factory=list)  # static scan, all migrations
    schema_problems: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        newest = {s.revision for s in self.steps if s.action.startswith("downgrade")}
        static_in_newest = [
            m for m in self.no_working_downgrade if m["revision"] in newest and not m.get("kept_on_purpose")
        ]
        return (
            all(s.ok for s in self.steps)
            and not self.untested
            and not self.schema_problems
            and not static_in_newest
        )


def _short_error(exc: BaseException) -> str:
    first = (str(exc).strip().splitlines() or [""])[0]
    return f"{type(exc).__name__}: {first[:200]}"


def static_scan(script) -> list[dict]:
    """Every migration (merge points aside) whose downgrade does nothing, refuses, or is missing, newest first."""
    out = []
    for rev in script.walk_revisions():
        if rev.is_merge_point:  # a merge has nothing of its own to undo
            continue
        kind = classify_downgrade(Path(rev.path).read_text(encoding="utf-8"))
        if kind != HAS_BODY:
            out.append(
                {
                    "revision": rev.revision,
                    "file": Path(rev.path).name,
                    "downgrade": kind,
                    "kept_on_purpose": KEPT_ON_PURPOSE.get(rev.revision),
                }
            )
    return out


def _common_ancestor(script, parents: tuple[str, ...]) -> str:
    """The newest revision every parent of a merge descends from (where the branches split)."""
    ancestry = [
        [r.revision for r in script.iterate_revisions(p, "base")] for p in parents
    ]  # each list newest first, starting with the parent itself
    shared = set(ancestry[0]).intersection(*ancestry[1:])
    return next((rev for rev in ancestry[0] if rev in shared), "base")


def down_path(script, n: int) -> list[tuple[str, str]]:
    """The newest n downgrade steps from head, as (from revision, explicit target). A plain `downgrade -1` is ambiguous
    at a merge point, and downgrading a merge to one parent leaves the database with two heads. So each step names its
    target: the parent; at a merge, the revision where the merged branches split (one step that runs every
    downgrade on both branches); "base" below the first migration."""
    path: list[tuple[str, str]] = []
    current = script.get_current_head()
    while current != "base" and len(path) < n:
        parent = script.get_revision(current).down_revision
        if parent is None:
            target = "base"
        elif isinstance(parent, str):
            target = parent
        else:
            target = _common_ancestor(script, tuple(parent))
        path.append((current, target))
        current = target
    return path


def run(database_url: str, newest_n: int) -> Report:
    from alembic import command
    from alembic.config import Config
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory
    from sqlalchemy import create_engine, inspect

    sys.path.insert(0, str(BACKEND / "scripts"))
    from check_migrations import check

    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    report = Report(head=",".join(heads), total_migrations=len(list(script.walk_revisions())))
    report.no_working_downgrade = static_scan(script)
    path = down_path(script, newest_n)
    plan = [rev for rev, _ in path]
    report.newest_n = len(path)

    engine = create_engine(database_url)

    def current() -> str:
        """The single current revision, "base" when empty; more than one head is itself a failure."""
        with engine.connect() as conn:
            heads = MigrationContext.configure(conn).get_current_heads()
        if len(heads) > 1:
            raise RuntimeError(f"the database has {len(heads)} heads: {', '.join(sorted(heads))}")
        return heads[0] if heads else "base"

    with engine.connect() as conn:
        existing = inspect(conn).get_table_names()
    if existing:
        raise SystemExit(
            f"Refusing: the database already has {len(existing)} table(s). Use a freshly created one."
        )

    def step(action: str, revision: str | None, fn) -> bool:
        started = time.perf_counter()
        try:
            fn()
            report.steps.append(Step(action, revision, True, round(time.perf_counter() - started, 1)))
            return True
        except Exception as exc:  # noqa: BLE001 - the drill reports every failure instead of stopping blind
            report.steps.append(
                Step(action, revision, False, round(time.perf_counter() - started, 1), _short_error(exc))
            )
            return False

    if not step("upgrade head (from empty)", report.head, lambda: command.upgrade(cfg, "head")):
        report.untested = plan
        return report

    for i, (rev, target) in enumerate(path):

        def down(rev=rev, target=target) -> None:
            if current() != rev:
                raise RuntimeError(f"expected to be at {rev} before stepping down, found {current()}")
            command.downgrade(cfg, target)
            if current() != target:
                raise RuntimeError(f"after downgrade expected {target}, found {current()}")

        if not step(f"downgrade to {target}", rev, down):
            report.untested = plan[i + 1 :]
            return report

    def up_again() -> None:
        command.upgrade(cfg, "head")
        if current() not in heads:
            raise RuntimeError(f"after upgrade expected head {report.head}, found {current()}")

    if not step("upgrade head (again)", report.head, up_again):
        return report

    def schema() -> None:
        report.schema_problems = check(database_url)
        if report.schema_problems:
            raise RuntimeError(f"{len(report.schema_problems)} schema problem(s)")

    step("schema check vs models", report.head, schema)
    engine.dispose()
    return report


def render(report: Report) -> str:
    lines = [
        f"Migration drill: {'PASSED' if report.passed else 'FAILED'}",
        f"Head: {report.head}. Migrations in total: {report.total_migrations}. Stepped down and up: newest {report.newest_n}.",
        "",
        "| Step | Revision | Result | Seconds |",
        "|---|---|---|---|",
    ]
    for s in report.steps:
        lines.append(
            f"| {s.action} | {s.revision} | {'ok' if s.ok else 'FAILED: ' + (s.error or '')} | {s.seconds} |"
        )
    if report.untested:
        lines += ["", f"Not reached after the failure: {', '.join(report.untested)}"]
    if report.schema_problems:
        lines += ["", "Schema problems after the rebuild:"] + [f"- {p}" for p in report.schema_problems]
    lines += [
        "",
        f"Migrations whose downgrade() does nothing, refuses or is missing (static, all {report.total_migrations}, merge points aside):",
    ]
    if report.no_working_downgrade:
        lines += [
            f"- {m['revision']} ({m['file']}): {m['downgrade']}"
            + (f"; kept on purpose: {m['kept_on_purpose']}" if m.get("kept_on_purpose") else "; NOT ACCEPTED")
            for m in report.no_working_downgrade
        ]
    else:
        lines.append("- none")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--newest", type=int, default=15, help="how many of the newest migrations to step down and up"
    )
    ap.add_argument("--json", default=None, help="also write the report as JSON to this file")
    args = ap.parse_args(argv)

    url = os.environ.get("DATABASE_URL", "")
    sys.path.insert(0, str(BACKEND / "src"))
    from swing_trade_ml.core.db_guard import assert_local_test_database, assert_no_connection_overrides

    try:
        # PGHOSTADDR / PGPORT / PGSERVICE can send a local-looking URL elsewhere, and the drill runs downgrades.
        assert_no_connection_overrides(os.environ)
        assert_local_test_database(url)
        # alembic/env.py connects through settings.DATABASE_URL: it must be the URL just checked.
        from swing_trade_ml.core.config import settings

        if url != settings.DATABASE_URL:
            raise RuntimeError("the application settings point at a different database than DATABASE_URL")
    except RuntimeError as exc:  # the messages never contain the URL
        print(f"Refusing to run: {exc}", file=sys.stderr)
        return 2

    report = run(url, max(0, args.newest))
    print(render(report))
    if args.json:
        Path(args.json).write_text(
            json.dumps({**asdict(report), "passed": report.passed}, indent=2), encoding="utf-8"
        )
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
