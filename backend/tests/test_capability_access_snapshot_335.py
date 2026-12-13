# ruff: noqa: E501  (long plain-English lines)
"""Characterization snapshot (#335): who may call which API route, recorded BEFORE the capability registry move.

For every API route (and the query variants the plan gate looks at), and for every kind of caller, this runs the
real gate code that decides access: `api.deps.require_auth`, then, for optional modules, the router's
`require_module_capability` guard. It records "ok" or the exact 403 text. It also records each caller's resolved
plan access (features and limits), which `/me/plan` and every plan-limited view read.

The snapshot file was written from `main` before any registry code existed. Moving FEATURES, ROUTE_RULES and the
brain gate into the registry must leave it identical. To re-record deliberately (only for an approved access
change): CAPABILITY_SNAPSHOT_WRITE=1 pytest tests/test_capability_access_snapshot_335.py
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute
from starlette.requests import Request

from swing_trade_ml.api import deps
from swing_trade_ml.api.deps import Principal, plan_access_for
from swing_trade_ml.core.config import settings
from swing_trade_ml.db.models.session import PlanSettings, SubscriptionPlan, User
from swing_trade_ml.main import app

SNAPSHOT = Path(__file__).parent / "snapshots" / "capability_access_335.json"
# Endpoints that serve both the bot's book and the owner's real one: the plan gate also reads `book`.
BOOK_PATHS = {"/portfolio/trades", "/portfolio/positions/detailed", "/portfolio/summary"}
BOOKS = ("", "book=bot", "book=real", "book=all")


def _user(db, name: str, role: str, plan: str = "free") -> User:
    u = User(username=f"snap335-{name}", hashed_password="x", is_active=True, role=role, plan=plan)
    db.add(u)
    db.flush()
    return u


def _plans_on(db, on: bool) -> None:
    row = db.get(PlanSettings, 1) or PlanSettings(id=1)
    row.enabled = on
    db.add(row)
    db.flush()


def _callers(db) -> dict[str, tuple[Principal, str | None, bool]]:
    """name -> (principal, X-Preview-Plan value, plans switched on)."""
    owner = _user(db, "owner", "owner")
    tester = _user(db, "tester", "tester")
    free = _user(db, "free", "member", "free")
    pro = _user(db, "pro", "member", "pro")
    return {
        "owner": (Principal(user=owner), None, True),
        "owner_preview_free": (Principal(user=owner), "free", True),
        "api_key": (Principal(user=None, via_api_key=True), None, True),
        "tester_plans_off": (Principal(user=tester), None, False),
        "tester_plans_on": (Principal(user=tester), None, True),
        "member_free_plans_off": (Principal(user=free), None, False),
        "member_free": (Principal(user=free), None, True),
        "member_pro": (Principal(user=pro), None, True),
        "key_read_all": (Principal(user=None, service_scope="read_all", service_name="snap"), None, True),
        "key_read_status": (
            Principal(user=None, service_scope="read_status", service_name="snap"),
            None,
            True,
        ),
    }


def _walk(dependant):
    for sub in dependant.dependencies:
        yield sub.call
        yield from _walk(sub)


def _routes() -> list[tuple[str, str, object, object]]:
    """(method, path without prefix, route context, its module-capability guard or None) for every /api/v1 route
    that runs require_auth. This FastAPI wraps routers lazily (_IncludedRouter); see test_plans_route_coverage."""
    raw = []
    for route in app.routes:
        if hasattr(route, "effective_route_contexts"):
            raw.extend(route.effective_route_contexts())
        elif isinstance(route, APIRoute):
            raw.append(route)
    out = []
    for ctx in raw:
        if not ctx.path.startswith(settings.API_V1_PREFIX + "/"):
            continue
        calls = list(_walk(ctx.dependant))
        if deps.require_auth not in calls:
            continue
        guard = next(
            (c for c in calls if "require_module_capability" in getattr(c, "__qualname__", "")), None
        )
        path = ctx.path[len(settings.API_V1_PREFIX) :]
        for method in sorted(set(ctx.methods) - {"HEAD", "OPTIONS"}):
            out.append((method, path, ctx, guard))
    return sorted(out, key=lambda r: (r[1], r[0]))


def _request(method: str, path: str, query: str, route) -> Request:
    return Request(
        {
            "type": "http",
            "method": method,
            "path": settings.API_V1_PREFIX + path,
            "query_string": query.encode(),
            "headers": [],
            "route": route,
        }
    )


def _decide(loop, method, path, query, route, guard, principal, access) -> str:
    try:
        loop.run_until_complete(deps.require_auth(_request(method, path, query, route), access, principal))
        if guard is not None:
            guard(access, principal)
    except HTTPException as exc:
        return f"{exc.status_code}:{exc.detail}"
    return "ok"


def _record(db) -> dict:
    callers = _callers(db)
    routes = _routes()
    access_out: dict[str, dict] = {}
    route_out: dict[str, dict[str, str]] = {}
    loop = asyncio.new_event_loop()
    try:
        for name, (principal, preview, plans_on) in callers.items():
            _plans_on(db, plans_on)
            access = plan_access_for(db, principal, preview)
            access_out[name] = {
                "unrestricted": access.unrestricted,
                "plan": access.plan,
                "previewing": access.previewing,
                "features": sorted(access.features),
                "limits": access.limits,
            }
            for method, path, route, guard in routes:
                for query in BOOKS if path in BOOK_PATHS else ("",):
                    key = f"{method} {path}" + (f"?{query}" if query else "")
                    route_out.setdefault(key, {})[name] = _decide(
                        loop, method, path, query, route, guard, principal, access
                    )
    finally:
        loop.close()
    return {"access": access_out, "routes": route_out}


@pytest.fixture()
def custom_free_plan(db_session):
    """A Free plan the owner edited in the Plans Manager (stored row): sizing on, market mood off."""
    db_session.add(
        SubscriptionPlan(
            key="free",
            features={"picks": True, "regime": False, "track_record": True, "sizing": True},
            limits={
                "picks_per_day": 3,
                "allowed_cap_tiers": ["large"],
                "history_days": 30,
                "saved_screens": 3,
            },
        )
    )
    db_session.flush()


def test_route_access_per_caller_is_unchanged_by_the_registry_move(db_session):
    _check(db_session, "default_plans")


def test_route_access_with_an_owner_edited_plan_is_unchanged_by_the_registry_move(
    db_session, custom_free_plan
):
    _check(db_session, "edited_free_plan")


def _check(db, section: str) -> None:
    now = _record(db)
    stored = json.loads(SNAPSHOT.read_text(encoding="utf-8")) if SNAPSHOT.exists() else {}
    if os.environ.get("CAPABILITY_SNAPSHOT_WRITE") == "1":
        stored[section] = now
        SNAPSHOT.parent.mkdir(exist_ok=True)
        SNAPSHOT.write_text(
            json.dumps(stored, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        pytest.skip(f"snapshot section {section} re-recorded")
    assert section in stored, "no snapshot recorded yet"
    want = stored[section]
    assert now["access"] == want["access"]
    changed = {
        key: {"was": want["routes"].get(key), "now": now["routes"].get(key)}
        for key in sorted(set(want["routes"]) | set(now["routes"]))
        if want["routes"].get(key) != now["routes"].get(key)
    }
    assert changed == {}, f"{len(changed)} route(s) changed access: {dict(list(changed.items())[:10])}"
