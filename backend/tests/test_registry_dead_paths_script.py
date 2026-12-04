"""scripts/registry_dead_paths.py: classifies missing model files, never writes, never deletes."""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "registry_dead_paths.py"


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("registry_dead_paths", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # a dataclass needs its module registered
    spec.loader.exec_module(module)
    return module


def test_family_of_names(script):
    assert script.family_of("wf_h15_20250930") == "wf_h15"
    assert script.family_of("gridtest_h10_t3") == "gridtest_h10"
    assert script.family_of("swing_classifier") == "swing_classifier"
    assert script.family_of("exp_mid_all") == "exp_mid_all"


def test_the_three_classes_and_existing_files_are_skipped(script, tmp_path):
    archive = tmp_path / "archive" / "wf_h15"
    archive.mkdir(parents=True)
    good = archive / "wf_h15_20250131_v2.joblib"
    good.write_bytes(b"model bytes")
    bad = archive / "wf_h15_20250228_v2.joblib"
    bad.write_bytes(b"changed bytes")
    known = {
        good.name: hashlib.sha256(b"model bytes").hexdigest(),
        bad.name: hashlib.sha256(b"original bytes").hexdigest(),
    }
    present = tmp_path / "present.joblib"
    present.write_bytes(b"x")
    rows = [
        {"id": 1, "name": "a", "version": "v1", "status": "TRAINED",
         "artifact_path": str(present), "notes": ""},
        {"id": 2, "name": "wf_h15_20250131", "version": "v2", "status": "TRAINED",
         "artifact_path": r"D:\gone\wf_h15_20250131_v2.joblib", "notes": "old"},
        {"id": 3, "name": "wf_h15_20250228", "version": "v2", "status": "TRAINED",
         "artifact_path": r"D:\gone\wf_h15_20250228_v2.joblib", "notes": ""},
        {"id": 4, "name": "nopath", "version": "v1", "status": "TRAINED", "artifact_path": "", "notes": ""},
    ]  # fmt: skip
    dead = script.classify(rows, tmp_path / "archive", known)
    assert [(r.id, r.classification) for r in dead] == [
        (2, script.ARCHIVED),
        (3, script.LOST),  # archived name exists but its hash differs from the audit appendix
        (4, script.NO_PATH),
    ]
    assert dead[0].archived_copy.endswith("wf_h15_20250131_v2.joblib") and dead[0].notes == "old"


def test_the_script_only_reads():
    text = SCRIPT.read_text(encoding="utf-8")
    code = text.split('"""', 2)[2]  # without the docstring
    lowered = code.lower()
    for word in ("insert ", "update ", "delete ", "drop ", "truncate ", "alter "):
        assert word not in lowered
    assert "default_transaction_read_only=on" in code
    assert "COPY (SELECT" in code
