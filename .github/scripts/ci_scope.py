"""Decide which checks a pull request needs. Used by .github/workflows/test.yml.

A plain path-to-test mapping, on purpose (no import analysis). Rules, in order:
- anything sensitive_paths.py calls sensitive, shared code, or a path nothing below knows: FULL;
- a component folder: that component's tests plus the guard tests;
- a service or endpoint with test files of the same name: those plus the guard tests;
- frontend: the frontend jobs, plus the few backend tests that read frontend files;
- a file in an evidence folder: the check that every test report is in the register;
- any other document no test mentions: nothing.
Nightly and pre-deploy runs ignore all of this and run everything (`--full`).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sensitive_paths

SRC = "backend/src/swing_trade_ml/"

# Source folder or file prefix -> test file name prefixes.
COMPONENTS: dict[str, tuple[str, ...]] = {
    SRC + "brain/": ("test_brain_", "test_horizon_", "test_verify_27"),
    SRC + "services/brain_": ("test_brain_",),
    SRC + "api/v1/endpoints/brain": ("test_brain_",),
    SRC + "services/groww/": ("test_groww_",),
    SRC + "api/v1/endpoints/groww": ("test_groww_",),
    SRC + "services/finance/": ("test_finance_", "test_cas_import"),
    SRC + "api/v1/endpoints/finance": ("test_finance_", "test_cas_import"),
    SRC + "services/identity/": ("test_identity_", "test_security_id_"),
    SRC + "simulation/": ("test_simulation_",),
    SRC + "shadow_lanes/": ("test_lane_", "test_h05_"),
}

# Small cross-cutting checks that run with every focused backend run.
GUARDS = (
    "tests/test_module_boundaries.py",
    "tests/test_module_registry.py",
    "tests/test_module_registry_enforcement.py",
    "tests/test_identity_cross_module.py",
    "tests/test_inventory_258_interfaces.py",
    "tests/test_brain_no_lookahead.py",
    "tests/test_trial_freeze.py",
    "tests/test_system_endpoint_auth.py",
    "tests/test_plans_route_coverage.py",
)

# Backend tests that read files under frontend/.
READS_FRONTEND = (
    "tests/test_brain_observatory_outcomes.py",
    "tests/test_five_session_contract_227.py",
    "tests/test_market_context_verify.py",
    "tests/test_verify_238_5d_ideas_screens.py",
    "tests/test_verify_246_data_freshness.py",
)

# Every report here must be in the register of past tests. A new one is named by no test, so the folder decides.
EVIDENCE_FOLDERS = ("docs/brain/evidence/", "docs/model-audit/")
EVIDENCE_REGISTER = "tests/test_brain_observatory_validation_runs.py"

DEPENDENCY_FILES = {
    "backend/pyproject.toml",
    "backend/constraints.txt",
    "frontend/package.json",
    "frontend/package-lock.json",
}

SECONDS_PER_SHARD = 150


def _tests(repo: Path, prefix: str) -> set[str]:
    return {f"tests/{p.name}" for p in (repo / "backend/tests").glob(prefix + "*.py")}


def _mentioned(repo: Path, path: str) -> set[str]:
    name = path.rsplit("/", 1)[-1]
    return {
        f"tests/{p.name}"
        for p in (repo / "backend/tests").glob("test_*.py")
        if name in p.read_text(encoding="utf-8", errors="ignore")
    }


def _backend_tests_for(path: str, repo: Path) -> set[str] | None:
    """Test files for one backend path, or None when the effect is uncertain."""
    if path.startswith("backend/tests/"):
        name = path.rsplit("/", 1)[-1]
        if path.count("/") == 2 and name.startswith("test_") and name.endswith(".py"):
            return {path.removeprefix("backend/")} if (repo / path).is_file() else None
        return None
    if path.startswith(SRC + "ml/"):  # model integrity
        return None
    for source, prefixes in COMPONENTS.items():
        if path.startswith(source):
            return set().union(*(_tests(repo, p) for p in prefixes))
    for folder in (SRC + "services/", SRC + "api/v1/endpoints/"):
        rest = path.removeprefix(folder)
        if rest != path and "/" not in rest and rest.endswith(".py"):
            return _tests(repo, "test_" + rest[:-3]) or None
    return None


def _shards(tests: set[str], repo: Path) -> list[int]:
    durations = json.loads((repo / "backend/tests/test_durations.json").read_text(encoding="utf-8"))
    seconds = sum(durations.get(t, 3.0) for t in tests)
    return list(range(1, min(6, max(1, math.ceil(seconds / SECONDS_PER_SHARD))) + 1))


def plan(paths: list[str], repo: Path, full: bool = False) -> dict:
    full_backend = full or not paths
    frontend = full or not paths
    tests: set[str] = set()
    frozen = sensitive_paths.frozen_files(repo / "backend/tests/trial_freeze.json")
    sensitive = sensitive_paths.sensitive_files(paths, frozen)
    for path in paths:
        if path.startswith(".github/"):
            full_backend = frontend = True
        elif path.startswith("frontend/"):
            frontend = True
            tests.update(READS_FRONTEND)
        elif path.endswith(".md") or path.startswith("docs/"):
            tests.update(_mentioned(repo, path))
            if path.startswith(EVIDENCE_FOLDERS):
                tests.add(EVIDENCE_REGISTER)
            full_backend |= path in sensitive
        elif path.startswith("backend/"):
            found = _backend_tests_for(path, repo)
            if found is None or path in sensitive:
                full_backend = True
            else:
                tests.update(found, GUARDS)
        else:
            full_backend = True
    if full_backend:
        mode, tests, shards = "full", set(), [1, 2, 3, 4, 5, 6]
    else:
        mode = "focused" if tests else "none"
        shards = _shards(tests, repo)
    return {
        "backend": mode,
        "tests": sorted(tests),
        "shards": shards,
        "frontend": frontend,
        "audit": bool(DEPENDENCY_FILES.intersection(paths)),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--none", action="store_true", help="this commit already passed a full run")
    args = parser.parse_args()
    paths = [] if args.full or args.none else [p for p in sys.stdin.read().splitlines() if p]
    result = plan(paths, Path.cwd(), full=args.full)
    if args.none:
        result.update(backend="none", frontend=False, tests=[])
    lines = [
        f"backend={result['backend']}",
        f"tests={' '.join(result['tests'])}",
        f"shards={json.dumps(result['shards'])}",
        f"shard_total={len(result['shards'])}",
        f"frontend={str(result['frontend']).lower()}",
        f"audit={str(result['audit']).lower()}",
    ]
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    print(f"backend={result['backend']} ({len(result['tests'])} files, {len(result['shards'])} shards) "
          f"frontend={result['frontend']} audit={result['audit']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
