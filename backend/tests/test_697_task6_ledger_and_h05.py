# ruff: noqa: E501 (long lines in test code)
"""#697 task 6: historical records and the running h05 experiment are untouched. No database; reads committed files.

Historical data: there is none in the test fixtures beyond the committed evidence files below, so nothing historical
is re-run here and none is invented. These tests only prove the committed failed results are still what the ledger says.
"""

from __future__ import annotations

import hashlib
import importlib
import re
from pathlib import Path

import pytest

import swing_trade_ml
from swing_trade_ml.brain.lanes import h05_features, h05_protocol

PACKAGE = Path(swing_trade_ml.__file__).parent
BACKEND = PACKAGE.parents[1]
REPO = BACKEND.parent
LEDGER = REPO / "docs/brain/EXPOSURE-LEDGER.md"
CRLF, LF = bytes([13, 10]), bytes([10])


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(CRLF, LF)).hexdigest()


# --- the research ledger and the committed failed results ------------------------------------------------------


def _row(needle: str) -> str:
    rows = [r for r in LEDGER.read_text("utf-8").splitlines() if needle in r and r.startswith("|")]
    assert len(rows) == 1, f"expected exactly one ledger row containing {needle!r}, found {len(rows)}"
    return rows[0]


def test_the_ledger_still_states_5d_failed():
    row = _row("fd-protocol-v1 layer 1, 2023-07-01 to 2025-01-31")
    assert "FAIL" in row and "did not pass its predictive-skill or economic-value gates" in row
    assert "No 5D forward-shadow lane is authorized" in row and "no tuning or rerun" in row


def test_the_ledger_still_states_10d_failed_with_its_figures():
    row = _row("td-protocol-v1 10-day history gate")
    assert "FAILED" in row and "about -0.34% per trade over 1,980 ideas" in row
    assert "8 of 21 folds" in row and "10D is deferred" in row


def test_the_ledger_still_states_15d_not_run():
    row = _row("15-day Phase B (candidates B1-B3)")
    assert "ran 0 of its 3 candidates" in row and "NOT started" in row
    assert "was not bypassed" in row


def test_current_state_agrees_with_the_ledger():
    text = (REPO / "docs/architecture/CURRENT-STATE.md").read_text("utf-8")
    assert re.search(r"\| 10D \| \*\*Failed\*\* \(td-protocol-v1, about -0\.34% per trade\)", text)
    assert re.search(r"\| 15D selection lab .*\| \*\*Not started\.\*\*", text)


# sha256 (line endings ignored) of the committed failed-result files, as at 2026-12-06. A change means someone edited
# a recorded result: restore it, do not update the pin.
RESULT_FILES = {
    "docs/brain/evidence/fd_v1/five_day_2023-07-01_2025-01-31.md": "ce5e2d26b86136cb13108ecdd9e4a7d048ad5d65643ffe89c1ed1c99a36e78b8",
    "docs/brain/evidence/fd_v1/five_day_2023-07-01_2025-01-31.json": "785cccf8a9fdd963bb872258361b2f25c5d46e1756551ee150a1834c5b18bbcd",
    "docs/brain/evidence/td_v1/ten_day_2023-07-01_2025-01-31.md": "124e62a368043cf2b71aed34b1863210a3dc047341808f8a034555b8b471520b",
    "docs/brain/evidence/td_v1/ten_day_2023-07-01_2025-01-31.json": "98b8b0aed476d839b327881219b019a74414ed843ec627a9a5004b9384044a7e",
}


@pytest.mark.parametrize("rel", list(RESULT_FILES))
def test_the_failed_result_files_are_unchanged(rel):
    assert _sha(REPO / rel) == RESULT_FILES[rel]


# --- h05 ---------------------------------------------------------------------------------------------------------

# The four files the running h05 experiment pins, hard-coded here as well so editing the pin and the file together
# is still caught.
PINNED = {
    "ml/features.py": "96250895817d90cdbd19e1b3cda2dd5e1c89e96f508dd30aaac0d2f88c7286fe",
    "ml/market_context.py": "98c7e145636128fa61ee69f43f9abaad68b582da588593823722483479636ea0",
    "ml/sector_map.py": "8fb86130f49893770c4846bb4183f4c8369fd58f1c742f166c70dca27195f54a",
    # Re-pinned for #948 (owner approved 2026-12-14, PR #972): signal grading only; predict_instrument unchanged.
    "ml/predict.py": "21df03580b4affe7b6f8ed0ba8c807cc6a786c2135ecf4b30154a4b625edfe25",
}


def test_the_four_pinned_files_match_their_pins():
    assert dict(h05_protocol.FEATURE_CODE_SHA256) == PINNED
    assert h05_features.feature_code_sha256() == PINNED
    for rel, want in PINNED.items():
        assert _sha(PACKAGE / rel) == want, rel


def test_every_h05_module_imports():
    lanes = PACKAGE / "brain" / "lanes"
    names = sorted(p.stem for p in lanes.glob("h05_*.py"))
    assert len(names) >= 8
    for name in names:
        importlib.import_module(f"swing_trade_ml.brain.lanes.{name}")


H05_TABLE_USE = re.compile(r"H05(?:Run|GroupDay|Signal|Event)|h05_(?:runs|group_days|signals|events)")
# Every source file that names an h05 table or model today (all existed before #697). A new file appearing here
# must be reviewed by hand against the h05 isolation rule, so it fails this test until added on purpose.
H05_TABLE_USERS = {
    "api/v1/endpoints/lane_picks.py",
    "brain/eligibility_report.py",
    "brain/lanes/h05_cli.py",
    "brain/lanes/h05_job.py",
    "brain/lanes/h05_report.py",
    "brain/lanes/h05_service.py",
    "brain/prediction_reliability.py",
    "db/models/__init__.py",
    "db/models/lanes.py",
    "services/weekly_paper_report.py",
    "shadow_lanes/horizon_report.py",
    "shadow_lanes/outcome_ledger.py",
}
# The code #697 added (L1 to L5, T1 to T5). None of it may mention h05 at all.
NEW_697_CODE = (
    "brain/horizon_grid.py",
    "brain/horizon_judge.py",
    "brain/horizon_memory.py",
    "brain/horizon_outcomes.py",
    "brain/horizon_scores.py",
    "brain/score_evidence.py",
    "db/models/position_policy.py",
    "services/position_policy.py",
)
NEW_697_MIGRATIONS = (
    "20261205_1200_brain_horizon_decisions.py",
    "20261205_1300_brain_horizon_outcomes.py",
    "20261205_1300_position_policies.py",
    "20261205_1400_brain_horizon_memory.py",
)


def test_no_new_code_names_an_h05_table():
    users = {
        p.relative_to(PACKAGE).as_posix()
        for p in PACKAGE.rglob("*.py")
        if H05_TABLE_USE.search(p.read_text("utf-8", errors="replace"))
    }
    assert users == H05_TABLE_USERS


@pytest.mark.parametrize("rel", NEW_697_CODE)
def test_the_new_697_modules_never_mention_h05(rel):
    assert "h05" not in (PACKAGE / rel).read_text("utf-8").lower()


@pytest.mark.parametrize("name", NEW_697_MIGRATIONS)
def test_the_new_migrations_do_not_touch_h05_tables(name):
    text = (BACKEND / "alembic" / "versions" / name).read_text("utf-8")
    assert "h05" not in text.lower()


def test_the_only_migrations_that_create_h05_tables_are_the_two_old_ones():
    versions = BACKEND / "alembic" / "versions"
    touching = sorted(
        p.name for p in versions.glob("*.py") if "h05_" in p.read_text("utf-8", errors="replace")
    )
    assert touching == ["20261030_1200_h05_lane.py", "20261103_1500_h05_append_only.py"]
