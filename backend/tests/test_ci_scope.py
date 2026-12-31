"""Which checks a pull request runs (.github/scripts/ci_scope.py). When in doubt it must say "full"."""

import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("ci_scope", REPO / ".github/scripts/ci_scope.py")
ci = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ci)

SRC = "backend/src/swing_trade_ml/"


def plan(*paths):
    return ci.plan(list(paths), REPO)


def test_frontend_only_runs_frontend_and_only_the_backend_tests_that_read_it():
    p = plan("frontend/src/pages/Today.tsx")
    assert p["frontend"] and p["backend"] == "focused"
    assert p["tests"] == sorted(ci.READS_FRONTEND)


def test_component_change_runs_that_component_and_the_guards_without_frontend():
    p = plan(SRC + "services/groww/sync.py")
    assert not p["frontend"] and p["backend"] == "focused"
    assert "tests/test_groww_sync.py" in p["tests"]
    assert set(ci.GUARDS) <= set(p["tests"])
    assert "tests/test_finance_rules.py" not in p["tests"]


def test_sensitive_backend_path_runs_full():
    for path in ("services/limits.py", "services/exit_policy.py", "brokers/kite.py", "ml/features.py"):
        assert plan(SRC + path)["backend"] == "full", path


def test_shared_or_unknown_paths_run_full():
    for path in (SRC + "core/database.py", SRC + "services/brand_new_thing.py", "backend/pyproject.toml",
                 "backend/tests/conftest.py", "infra/deploy/release.sh", "something-new.toml"):
        assert plan(path)["backend"] == "full", path


def test_ci_changes_run_everything():
    p = plan(".github/workflows/test.yml")
    assert p["backend"] == "full" and p["frontend"]


def test_changed_test_file_is_run():
    p = plan("backend/tests/test_groww_sync.py")
    assert p["backend"] == "focused" and "tests/test_groww_sync.py" in p["tests"]


def test_unreferenced_document_runs_nothing():
    p = plan("docs/ai/" + "-".join(["a", "note", "no", "test", "names"]) + ".md")
    assert p["backend"] == "none" and not p["frontend"] and not p["audit"]


def test_a_new_file_in_an_evidence_folder_runs_the_register_check():
    """V3-A-06: a brand-new report is named by no test, so its folder has to start the check that every one is sorted."""
    new = "-".join(["a", "report", "no", "test", "names"])
    for folder in ("docs/brain/evidence/", "docs/brain/evidence/sector_prep/", "docs/model-audit/"):
        for ending in (".md", ".json", ".py"):
            p = plan(folder + new + ending)
            assert p["backend"] == "focused" and p["tests"] == [ci.EVIDENCE_REGISTER], folder + ending
            assert not p["frontend"]
    assert plan("docs/brain/" + new + ".md")["backend"] == "none"
    assert (REPO / "backend" / ci.EVIDENCE_REGISTER).is_file()


def test_dependency_files_turn_the_audit_on():
    for path in ("backend/pyproject.toml", "backend/constraints.txt", "frontend/package-lock.json"):
        assert plan(path)["audit"], path


def test_empty_change_list_is_uncertain_so_full():
    p = plan()
    assert p["backend"] == "full" and p["frontend"]


def test_every_listed_test_file_exists():
    listed = set(ci.GUARDS) | set(ci.READS_FRONTEND)
    assert all((REPO / "backend" / t).is_file() for t in listed)
    for prefixes in ci.COMPONENTS.values():
        for prefix in prefixes:
            assert list((REPO / "backend/tests").glob(prefix + "*.py")), prefix


def test_full_uses_six_shards_and_small_focused_runs_use_one():
    assert plan(SRC + "services/limits.py")["shards"] == [1, 2, 3, 4, 5, 6]
    assert plan("frontend/src/App.tsx")["shards"] == [1]
