# ruff: noqa: E501 (long explanatory lines)
"""The shared clock pin for route tests (tests/clock_helpers.py)."""

from __future__ import annotations

import types
from datetime import UTC, datetime

import pytest

FIXED = datetime(2026, 11, 18, 11, 30, tzinfo=UTC)


def _service() -> types.ModuleType:
    mod = types.ModuleType("fake_service")
    mod.read = lambda db, key, *, now, extra=None: (db, key, now, extra)
    mod.untouched = lambda *, now: now
    return mod


def test_the_named_function_sees_the_fixed_time_whatever_the_caller_passes(pin_now):
    mod = _service()
    pin_now(mod, FIXED, "read")
    assert mod.read("db", 7, now=datetime.now(UTC), extra="x") == ("db", 7, FIXED, "x")
    assert mod.untouched(now=datetime(2030, 1, 1, tzinfo=UTC)) == datetime(2030, 1, 1, tzinfo=UTC)  # not named


def test_a_call_without_now_is_left_alone(pin_now):
    mod = types.ModuleType("fake_service_2")
    mod.read = lambda *a, **k: (a, k)
    pin_now(mod, FIXED, "read")
    assert mod.read(1, 2) == ((1, 2), {})


def test_the_pin_is_undone_after_the_test(monkeypatch):
    from clock_helpers import pin_now_in

    mod = _service()
    original = mod.read
    with monkeypatch.context() as m:
        pin_now_in(m, mod, FIXED, "read")
        assert mod.read is not original
    assert mod.read is original


def test_a_naive_time_is_refused(pin_now):
    with pytest.raises(ValueError):
        pin_now(_service(), datetime(2026, 11, 18, 11, 30), "read")
