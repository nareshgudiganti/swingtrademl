"""V2-M05-T01 follow-up: the owner's Evidence index reads docs/brain/evidence/INDEX.md and
docs/brain/EXPOSURE-LEDGER.md. The production image has no docs/ folder, so docker-compose.prod.yml
mounts docs/brain read-only under EVIDENCE_ROOT (same pattern as docs/model-audit, #328). These tests fail
if the mount and the paths the service reads drift apart. Read-only: nothing here writes to the mount."""

from __future__ import annotations

import shutil
from pathlib import Path

from swing_trade_ml.core.config import REPO_ROOT
from swing_trade_ml.services.brain_observatory import evidence_index as ei
from test_promotion_evidence_in_prod import _api


def _mount(suffix: str) -> list[str]:
    hits = [v.split(":") for v in _api()["volumes"] if v.split(":")[0].rstrip("/").endswith(suffix)]
    assert hits, f"prod api must mount {suffix}"
    return hits[0]


def test_prod_api_mounts_docs_brain_read_only_under_the_evidence_root():
    root = _api()["environment"]["EVIDENCE_ROOT"]
    _host, target, mode = _mount("docs/brain")
    assert target == f"{root}/docs/brain" and mode == "ro"


def test_the_existing_model_audit_mount_is_unchanged():
    root = _api()["environment"]["EVIDENCE_ROOT"]
    assert _mount("docs/model-audit") == ["./docs/model-audit", f"{root}/docs/model-audit", "ro"]


def test_both_files_the_service_reads_sit_inside_the_mounted_folder():
    _, target, _ = _mount("docs/brain")
    mounted = Path(target.removeprefix(_api()["environment"]["EVIDENCE_ROOT"]).lstrip("/"))
    assert mounted.as_posix() == "docs/brain"
    for rel in (ei.INDEX_REL, ei.LEDGER_REL):
        assert Path(rel).is_relative_to(mounted), rel


def test_the_service_reads_the_index_and_the_ledger_from_the_mounted_path(tmp_path, monkeypatch):
    """Rebuild the mounted layout (EVIDENCE_ROOT + the mount's folder) from the real repository files, then
    ask the service with no explicit root, as production does."""
    _, target, _ = _mount("docs/brain")
    root = _api()["environment"]["EVIDENCE_ROOT"]
    mounted = tmp_path / target.removeprefix(root).lstrip("/")
    shutil.copytree(REPO_ROOT / "docs" / "brain", mounted, ignore=shutil.ignore_patterns("*.pdf"))
    monkeypatch.setenv("EVIDENCE_ROOT", str(tmp_path))
    out = ei.build_evidence_index()
    tools = next(s for s in out["sections"] if s["id"] == "tools")
    ledger = next(s for s in out["sections"] if s["id"] == "ledger")
    assert tools["items"], "INDEX.md was not read from the mounted path"
    assert ledger["items"], "EXPOSURE-LEDGER.md was not read from the mounted path"
