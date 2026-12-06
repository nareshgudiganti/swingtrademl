"""#697: the measurement script refuses any database that is not a local *_test database."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "measure_horizon_path.py"
SECRET = "hunter2-not-a-real-password"


def _run(url: str | None, env_base: dict) -> subprocess.CompletedProcess:
    env = {k: v for k, v in env_base.items() if k != "DATABASE_URL"}
    if url is not None:
        env["DATABASE_URL"] = url
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--stocks", "1"],
        capture_output=True, text=True, env=env, timeout=60, stdin=subprocess.DEVNULL, check=False,
    )


@pytest.mark.parametrize(
    "url",
    [
        None,
        f"postgresql+psycopg://u:{SECRET}@localhost:5433/swing_trade_ml",
        f"postgresql+psycopg://u:{SECRET}@db.example.com:5432/swing_trade_ml_test",
        f"postgresql+psycopg://u:{SECRET}@localhost:5433/swing_trade_ml_test?host=db.example.com",
        f"mysql://u:{SECRET}@localhost/x_test",
    ],
)
def test_the_script_refuses_before_touching_anything(url):
    import os

    done = _run(url, dict(os.environ))
    assert done.returncode != 0
    assert "Refusing" in (done.stdout + done.stderr)
    assert SECRET not in done.stdout + done.stderr  # never echoes the URL
