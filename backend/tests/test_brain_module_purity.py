# ruff: noqa: E501 (long explanatory lines)
"""Architecture guard (principle 4): Brain modules are pure. `run(view) -> Contribution`; no database access.

All storing happens in `brain/service._store` and each module's own `store.py`, and all reads go through
`brain/reader.py` (`DatedReader`). This test walks every file under `brain/modules/` and fails if one outside the
explicit allow-list below

* imports anything from `swing_trade_ml.db` (the models) or `sqlalchemy`, or
* calls `.execute(`, `.scalars(` or `.scalar(` (a database call).

It reads the source only (no module is imported, nothing is run), edits no module, and changes no CI step.
The allow-list is the whole of what may touch the database today. Adding to it is a deliberate, reviewed act: say
why in the reason. An entry that no longer needs to be there fails the test too, so the list can only shrink.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

MODULES = Path(__file__).resolve().parents[1] / "src" / "swing_trade_ml" / "brain" / "modules"
DB_CALLS = {"execute", "scalars", "scalar"}

# Whole module folders that may touch the database (owner's list: M07 risk gate, M09 learning), and every module's
# own `store.py` (the module's one write door).
ALLOWED_FOLDERS = {
    "m07_risk": "the risk gate reads the account's holdings, cash and limits",
    "m09_learn": "learning reads and scores the stored decisions and keeps its own proposals",
}
ALLOWED_STORE_FILENAME = "store.py"
# Known exceptions found when this test was written, named file by file so none can grow unnoticed.
ALLOWED_FILES = {
    "m06_reason/dataset.py": "M06 (shadow) builds its training table from stored history; offline, not on the decision path",
    "m06_reason/training.py": "M06 (shadow) reads the candles it trains on; offline, not on the decision path",
}


def violations(source: str) -> list[str]:
    """What in this source touches the database: imports of the db package or sqlalchemy, and db calls."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            if node.module.startswith(("swing_trade_ml.db", "sqlalchemy")):
                found.append(f"imports {node.module}")
        elif isinstance(node, ast.Import):
            found += [f"imports {a.name}" for a in node.names if a.name.startswith(("swing_trade_ml.db", "sqlalchemy"))]
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in DB_CALLS:
            found.append(f"calls .{node.func.attr}( at line {node.lineno}")
    return sorted(set(found))


def _allowed(path: Path) -> bool:
    rel = path.relative_to(MODULES)
    return rel.parts[0] in ALLOWED_FOLDERS or path.name == ALLOWED_STORE_FILENAME or rel.as_posix() in ALLOWED_FILES


def _files() -> list[Path]:
    return sorted(p for p in MODULES.rglob("*.py") if "__pycache__" not in p.parts)


def test_the_rule_itself_catches_what_it_should():
    assert violations("from swing_trade_ml.db.models.brain import BrainRun\n") == ["imports swing_trade_ml.db.models.brain"]
    assert violations("import sqlalchemy\n") == ["imports sqlalchemy"]
    assert violations("from sqlalchemy.orm import Session\n") == ["imports sqlalchemy.orm"]
    assert violations("def run(view):\n    return view.db.execute(q)\n") == ["calls .execute( at line 2"]
    assert violations("rows = session.scalars(q)\nn = session.scalar(q)\n") == [
        "calls .scalar( at line 2",
        "calls .scalars( at line 1",
    ]


def test_the_rule_leaves_pure_code_alone():
    pure = (
        "from swing_trade_ml.brain.contracts import Contribution\n"
        "seen = set()\nseen.add('x')\n"
        "def run(view):\n    return Contribution(view.reader.recent_bars('ABC'))\n"
    )
    assert violations(pure) == []


@pytest.mark.parametrize("path", _files(), ids=lambda p: p.relative_to(MODULES).as_posix())
def test_a_brain_module_does_not_touch_the_database_unless_it_is_on_the_allow_list(path: Path):
    found = violations(path.read_text(encoding="utf-8"))
    if _allowed(path):
        return
    assert not found, (
        f"{path.relative_to(MODULES).as_posix()} touches the database ({'; '.join(found)}). Modules are pure: read "
        "through the DatedReader (brain/reader.py), store through the module's store.py. If this is truly needed, "
        "add it to ALLOWED_FILES with a reason."
    )


def test_the_allow_list_has_no_stale_entries():
    for rel, why in ALLOWED_FILES.items():
        path = MODULES / rel
        assert path.is_file(), f"{rel} is on the allow-list but does not exist: remove it"
        assert violations(path.read_text(encoding="utf-8")), f"{rel} no longer touches the database: remove it ({why})"
    for folder in ALLOWED_FOLDERS:
        assert (MODULES / folder).is_dir(), f"{folder} is on the allow-list but does not exist: remove it"


def test_every_module_store_is_found_and_only_stores_are_exempt_by_name():
    stores = [p for p in _files() if p.name == ALLOWED_STORE_FILENAME]
    assert stores and all(p.parent.parent == MODULES for p in stores)  # one per module folder, none nested elsewhere
