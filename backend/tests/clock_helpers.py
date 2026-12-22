# ruff: noqa: E501 (long explanatory lines)
"""Pin the clock that service calls reached through an HTTP route see (test only).

A route such as `GET /ml/stock-intelligence/{id}` calls its service with `now=datetime.now(UTC)`. A test that seeds
fixtures dated in the past then ages: a rule like "the latest brain line only looks back 30 calendar days" flips the
day the real date passes the fixtures' window (test_s4_stock_intelligence went red on 21 Dec 2026 for this reason).

`pin_now` gives the named service functions a fixed `now` and touches nothing else. It does not replace the
`datetime` module, which breaks FastAPI's response typing. Use it only when a test goes through a route; a test
that calls the service directly should pass its own `now`.
"""

from __future__ import annotations

import functools
from datetime import datetime
from types import ModuleType

import pytest


def pin_now_in(monkeypatch: pytest.MonkeyPatch, module: ModuleType, now: datetime, *names: str) -> None:
    """Make `module.<name>(..., now=<anything>)` run with `now`, for each name. The call must pass `now` by keyword
    (the routes do); a call without it is left unchanged, so a mistake in the name list cannot hide a real clock."""
    if now.tzinfo is None:
        raise ValueError("pin a timezone-aware time")
    for name in names:
        real = getattr(module, name)

        @functools.wraps(real)
        def pinned(*args, __real=real, **kwargs):
            if "now" in kwargs:
                kwargs["now"] = now
            return __real(*args, **kwargs)

        monkeypatch.setattr(module, name, pinned)
