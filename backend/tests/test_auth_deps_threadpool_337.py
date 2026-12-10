"""#337: dependencies that read the database with a sync Session must be plain `def`, so FastAPI runs them
in its threadpool. As `async def` they ran the query on the event loop and blocked every other request while
waiting (local load test, 100 users: 85% timeouts at 5% CPU). This pins the form; the auth decisions are
covered by the capability, tenant-isolation and plan tests."""

from __future__ import annotations

import inspect

import pytest

from swing_trade_ml.api import admin_step_up, deps
from swing_trade_ml.api.v1.endpoints import admin_console

DB_DEPENDENCIES = [
    deps.get_principal,
    deps.get_plan_access,
    deps.get_current_user,
    admin_step_up.require_admin_step_up,
    admin_step_up.require_admin_step_up_always,
    admin_console.require_admin_mfa,
]


@pytest.mark.parametrize("fn", DB_DEPENDENCIES, ids=lambda f: f.__name__)
def test_a_dependency_that_uses_the_database_is_not_a_coroutine(fn):
    assert not inspect.iscoroutinefunction(fn), f"{fn.__name__} must be a plain def (runs in the threadpool)"
