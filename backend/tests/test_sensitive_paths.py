"""Tests for .github/scripts/sensitive_paths.py: which files make CI run the full test suite."""

import importlib.util
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("sensitive_paths", REPO / ".github/scripts/sensitive_paths.py")
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)

FROZEN = {"backend/src/swing_trade_ml/brain/modules/m08_decide/engine.py"}


def test_routine_files_are_not_sensitive():
    assert gate.sensitive_files(["frontend/src/pages/Today.tsx", "docs/x.md"], FROZEN) == {}


def test_each_sensitive_area_is_caught():
    for path in [
        "backend/alembic/versions/20261127_1200_new.py",
        ".github/workflows/test.yml",
        "infra/deploy/release.sh",
        "docker-compose.prod.yml",
        "backend/Dockerfile",
        "backend/src/swing_trade_ml/api/v1/endpoints/auth.py",
        "backend/src/swing_trade_ml/services/auth_tokens.py",
        "backend/src/swing_trade_ml/services/admin_mfa.py",
        "backend/src/swing_trade_ml/services/billing/service.py",
        "backend/src/swing_trade_ml/brokers/kite.py",
        "backend/src/swing_trade_ml/services/limits.py",
        "backend/src/swing_trade_ml/services/risk.py",
        "backend/src/swing_trade_ml/brain/modules/m07_risk/allocator.py",
        "backend/src/swing_trade_ml/ml/registry.py",
        "backend/src/swing_trade_ml/services/exit_policy.py",
        "backend/src/swing_trade_ml/strategies/ml_swing.py",
        "backend/src/swing_trade_ml/core/capabilities.py",
        "backend/scripts/check_money_coverage.py",
        "docs/superpowers/specs/2026-11-14-5d-paper-trial-protocol-v1.md",
        "backend/src/swing_trade_ml/services/model_promotion.py",
        "backend/tests/trial_freeze.json",
        "backend/src/swing_trade_ml/brain/modules/m08_decide/engine.py",
    ]:
        assert path in gate.sensitive_files([path], FROZEN), path


def test_frozen_files_read_from_trial_freeze(tmp_path):
    f = tmp_path / "trial_freeze.json"
    f.write_text(json.dumps({"files": {"brain/module.py": "abc"}}), encoding="utf-8")
    assert gate.frozen_files(f) == {"backend/src/swing_trade_ml/brain/module.py"}
    assert gate.frozen_files(tmp_path / "missing.json") == set()


def test_real_trial_freeze_file_is_readable():
    assert len(gate.frozen_files(REPO / "backend/tests/trial_freeze.json")) > 10
