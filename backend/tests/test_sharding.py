"""CI shards (#639): every test file runs in exactly one shard, and the shards carry similar work."""

from __future__ import annotations

import _sharding


def _files(n: int) -> dict[str, int]:
    return {f"tests/test_{i:03d}.py": 1 + i % 7 for i in range(n)}


def test_every_file_lands_in_exactly_one_shard():
    files = _files(200)
    owner = _sharding.assign(files, 6)
    assert set(owner) == set(files)
    assert set(owner.values()) == set(range(6))


def test_the_split_is_the_same_every_time():
    files = _files(120)
    assert _sharding.assign(files, 6) == _sharding.assign(dict(reversed(list(files.items()))), 6)


def test_a_slow_file_gets_a_shard_to_itself():
    files = {"tests/test_slow.py": 1, "tests/test_a.py": 1, "tests/test_b.py": 1, "tests/test_c.py": 1}
    durations = {"tests/test_slow.py": 600.0}
    durations |= {"tests/test_a.py": 5.0, "tests/test_b.py": 5.0, "tests/test_c.py": 5.0}
    owner = _sharding.assign(files, 2, durations)
    assert [f for f, s in owner.items() if s == owner["tests/test_slow.py"]] == ["tests/test_slow.py"]


def test_recorded_durations_balance_the_shards():
    files = _files(300)
    durations = {f: float(n) for f, n in files.items()}
    owner = _sharding.assign(files, 6, durations)
    loads = [sum(durations[f] for f, s in owner.items() if s == k) for k in range(6)]
    assert max(loads) - min(loads) <= max(durations.values())


def test_a_file_without_a_recorded_duration_is_weighed_by_its_test_count():
    # 11 recorded seconds over 11 tests = 1 s per test, so the new 50-test file weighs 50 s.
    files = {"tests/test_old.py": 10, "tests/test_new.py": 50, "tests/test_small.py": 1}
    durations = {"tests/test_old.py": 10.0, "tests/test_small.py": 1.0}
    weights = _sharding.weights(files, durations)
    assert weights["tests/test_new.py"] == 50.0


def test_shard_settings_are_off_unless_both_are_set():
    assert _sharding.shard_from_env({}) is None
    assert _sharding.shard_from_env({"TEST_SHARD_TOTAL": "1", "TEST_SHARD_INDEX": "1"}) is None
    assert _sharding.shard_from_env({"TEST_SHARD_TOTAL": "6", "TEST_SHARD_INDEX": "3"}) == (2, 6)


def test_a_wrong_shard_index_stops_the_run():
    import pytest

    for bad in ("0", "7", "x"):
        with pytest.raises(ValueError):
            _sharding.shard_from_env({"TEST_SHARD_TOTAL": "6", "TEST_SHARD_INDEX": bad})


def test_a_subprocess_started_by_a_test_does_not_inherit_the_shard():
    # conftest reads the shard settings and removes them, so a child pytest runs all of its own tests.
    import os

    assert "TEST_SHARD_TOTAL" not in os.environ and "TEST_SHARD_INDEX" not in os.environ


def test_the_recorded_durations_file_names_only_test_files():
    for name, seconds in _sharding.load_durations().items():
        assert name.startswith("tests/test_") and name.endswith(".py") and seconds >= 0
