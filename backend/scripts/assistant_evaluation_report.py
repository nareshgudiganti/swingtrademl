"""Print the explainer's quality and resource measures (TM-063, V2-M04-T03).

Run from backend/ with the usual test settings (DATABASE_URL must name a `*_test` database):
    python scripts/assistant_evaluation_report.py
It asks the fixed question set in tests/assistant_eval_set.py against invented data. No provider, no network.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

if __name__ == "__main__":
    test = Path(__file__).resolve().parents[1] / "tests" / "test_assistant_evaluation.py"
    sys.exit(pytest.main([f"{test}::test_the_measures", "-q", "-s", "-p", "no:cacheprovider"]))
