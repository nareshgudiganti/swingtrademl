"""Split the test run across CI shards (#639).

CI runs the backend tests as TEST_SHARD_TOTAL parallel jobs; job TEST_SHARD_INDEX (1-based) keeps only its
share. Whole files are assigned, so module fixtures and file-level setup never split across jobs. Files are
balanced by the seconds recorded in tests/test_durations.json; a file with no record weighs its test count
times the average seconds per test. With neither variable set (a local run) nothing changes.

Refresh the durations from a CI run: every shard prints one `SHARD_DURATIONS {...}` line at the end.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

DURATIONS = Path(__file__).with_name("test_durations.json")


def shard_from_env(env: Mapping[str, str]) -> tuple[int, int] | None:
    """(0-based index, total) when sharding is on, else None. A bad index raises: a silently empty or
    duplicated shard would pass CI without running some tests."""
    total = int(env.get("TEST_SHARD_TOTAL") or 0)
    if total <= 1:
        return None
    raw = env.get("TEST_SHARD_INDEX", "")
    if not raw.isdigit() or not 1 <= int(raw) <= total:
        raise ValueError(f"TEST_SHARD_INDEX must be 1..{total}, got {raw!r}")
    return int(raw) - 1, total


def load_durations(path: Path = DURATIONS) -> dict[str, float]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def weights(files: Mapping[str, int], durations: Mapping[str, float]) -> dict[str, float]:
    """Seconds per file: recorded, else the file's test count times the recorded seconds per test."""
    known = [f for f in files if f in durations]
    tests = sum(files[f] for f in known)
    per_test = sum(durations[f] for f in known) / tests if tests else 1.0
    return {f: float(durations.get(f, files[f] * per_test)) for f in files}


def assign(
    files: Mapping[str, int], total: int, durations: Mapping[str, float] | None = None
) -> dict[str, int]:
    """Map each test file (file -> number of collected tests) to a shard 0..total-1.

    Heaviest file first, each onto the lightest shard so far; ties broken by name and shard number, so the
    split is the same on every machine."""
    weight = weights(files, durations or {})
    loads = [0.0] * total
    owner: dict[str, int] = {}
    for name in sorted(files, key=lambda f: (-weight[f], f)):
        shard = min(range(total), key=lambda k: (loads[k], k))
        owner[name] = shard
        loads[shard] += weight[name]
    return owner
