"""The list of decision files from the forward trial (tracker tv21, 2026-10-15).

The trial ran from 2026-10-14 until the owner ended it on 2026-12-03. While it ran, a fingerprint test
failed any change to a decision file until the owner recorded an approval. The owner retired that test on
2026-12-04 (#627): every PR re-recorded its approval and invalidated the next one.

tests/trial_freeze.json stays as the list of files that decide which stocks are picked, how much is bought
or when a position exits, plus the approval history. The owner-gate check, the model-activation guard and
the inventory interface test read it. Changes to sizing, stops, limits or order placement still need a
test and the owner's approval before they reach main (CLAUDE.md).
"""

from __future__ import annotations

import json

from trial_freeze import MANIFEST, frozen_paths


def _manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def test_every_approval_says_why_and_which_files():
    for entry in _manifest()["approved"]:
        assert entry["why"].strip() and entry["date"] and isinstance(entry["files"], list)


def test_the_freeze_covers_the_brain_strategies_and_risk_rules():
    paths = set(frozen_paths())
    for must in (
        "brain/constitution.py",
        "brain/modules/m08_decide/rules.py",
        "strategies/ml_swing.py",
        "services/risk.py",
        "services/limits.py",
        "services/exit_policy.py",
    ):
        assert must in paths, must
    # Research tools stay free to change: they never decide anything live.
    assert "brain/trial_journal.py" not in paths and "brain/portfolio_sim.py" not in paths
