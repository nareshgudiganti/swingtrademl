"""Tenant isolation (#414), derived from the app's own route table.

The hand-written suites (test_tenant_isolation.py, test_groww_api.py) name the routes they check. This file
walks the routes the app actually serves, so a route added later is checked without anyone listing it:

  1. Every Groww route (the Groww owner's own real shares) refuses everyone but the Groww account owner:
     members on any plan, testers (plans on and off), a second owner, and callers with no credentials.
  2. Testers and reads, plans ON: a tester is limited by a plan like a member, so every owner-only read
     refuses.
  3. Testers and reads, plans OFF: a tester sees the shared app by design, but never the owner's private
     areas, a route that checks for the owner itself, or the real account.

Real HTTP calls through the real guards; only routes that must refuse are called, so no handler runs.
Application code is not touched.
"""

from __future__ import annotations

import re

import pytest
from fastapi.routing import APIRoute

from swing_trade_ml.api import deps
from swing_trade_ml.api.deps import SELF_SERVICE_ROUTES, require_auth
from swing_trade_ml.api.v1.endpoints import groww as groww_api
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.plans import ROUTE_RULES, brain_route_access
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.session import User
from swing_trade_ml.main import app
from swing_trade_ml.services.billing import service as billing
from swing_trade_ml.services.billing.fake import FakeProvider
from swing_trade_ml.services.plans import set_plans_enabled

PREFIX = settings.API_V1_PREFIX
SKIP_METHODS = {"HEAD", "OPTIONS"}
GROWW_OWNER = "iso-groww-owner"

#: Dependencies meaning "only the owner (or the admin) gets past this", whatever plan or plans switch.
OWNER_GUARDS = {"require_owner", "require_owner_signed_in", "require_admin_user", "require_admin_mfa"}
#: Dependencies meaning "only the named real-account owner (or the Groww owner)".
REAL_ACCOUNT_GUARDS = {"require_real_account", "require_groww_owner"}


# ----------------------------------------------------------------------------- the route table


def _routes() -> dict[tuple[str, str], tuple[set, set[str]]]:
    """(method, path without prefix) -> (dependency callables, their names), for every /api/v1 route."""

    def walk(dependant):
        for sub in dependant.dependencies:
            yield sub.call
            yield from walk(sub)

    raw = []
    for route in app.routes:
        if hasattr(route, "effective_route_contexts"):
            raw.extend(route.effective_route_contexts())
        elif isinstance(route, APIRoute):
            raw.append(route)
    found = {}
    for ctx in raw:
        if not ctx.path.startswith(PREFIX + "/"):
            continue
        calls = set(walk(ctx.dependant))
        names = {getattr(c, "__name__", "") for c in calls}
        for method in ctx.methods - SKIP_METHODS:
            found[(method, ctx.path[len(PREFIX) :])] = (calls, names)
    return found


ROUTES = _routes()


def _owner_only_read(method: str, path: str) -> bool:
    """A read no plan opens: behind require_auth in no plan rule, or behind an owner/real-account check."""
    calls, names = ROUTES[(method, path)]
    if names & (OWNER_GUARDS | REAL_ACCOUNT_GUARDS):
        return True
    if require_auth not in calls or (method, path) in SELF_SERVICE_ROUTES:
        return False
    return (method, path) not in ROUTE_RULES and brain_route_access(method, path) != "trademind"


def _closed_to_testers_even_with_plans_off(method: str, path: str) -> bool:
    _, names = ROUTES[(method, path)]
    return bool(names & (OWNER_GUARDS | REAL_ACCOUNT_GUARDS)) or deps._is_private_area(path)


GROWW_ROUTES = sorted(k for k in ROUTES if k[1] == "/groww" or k[1].startswith("/groww/"))
OWNER_ONLY_READS = sorted(k for k in ROUTES if k[0] == "GET" and _owner_only_read(*k))
TESTER_CLOSED_READS = sorted(k for k in OWNER_ONLY_READS if _closed_to_testers_even_with_plans_off(*k))

#: Owner-only areas, written out here on purpose: the lists above come from the guards themselves, so a route
#: that lost its guard would drop out of them silently. This list does not depend on any guard or app list.
OWNER_AREAS = (
    "/admin",
    "/finance",
    "/mutual-funds",
    "/auth/kite",
    "/safety",
    "/notifications",
    "/brain/alerts",
    "/brain/approvals",
    "/brain/stage",
    "/brain/compare",
    "/brain/trial-journal",
    "/brain/observatory",
    "/brain/runs/{run_id}/trace",
    "/brain/runs/{run_id}/alerts",
    "/paper/observatory",
    "/groww",
)
#: Reads inside those areas that are open by design, and why.
OPEN_IN_OWNER_AREAS = {
    ("GET", "/auth/kite/login"): "starts the Zerodha login: a redirect, no data",
    ("GET", "/auth/kite/callback"): "Zerodha's redirect back; the browser cannot send a credential",
}
#: The exact number of owner-area reads (8 Dec 2026). If a route is added to an owner area, raise it; if one
#: leaves (renamed, moved, deleted), check why first. Either way the change is visible in review.
#: 75 since #757 added GET /admin/alert-health (owner-only, 8 Dec 2026).
#: 77 since #335 added GET /admin/capabilities and /admin/capabilities/audit (owner-only, 8 Dec 2026).
#: 79 since the forward Journal positions list and one position's days (E-c) landed on main as well.
#: 80 since R03 added GET /admin/jobs/scan (owner-only, 14 Dec 2026).
#: 81 since GET /brain/observatory/evidence-index (owner-only, same access as the other observatory reads, #1094).
#: 82 since GET /brain/observatory/evidence-report (owner-only, same access, V2-M02-T04 D2).
#: 83 since V2-M01-T09 S3 added GET /admin/jobs/feed-revisions (owner-only, TM-048).
#: 84 since GET /brain/observatory/timeline (owner-only, same access, V2-M02-T05 F1).
#: 85 since GET /brain/observatory/research-journal (owner-only, same access, V2-M05-T02).
#: 86 since GET /brain/observatory/validation-runs (owner-only, same access, V2-M05-T05).
OWNER_AREA_READS_COUNT = 86

#: Owner-only reads outside those areas, pinned by name (today's behaviour, not a new rule): the real account
#: is the named owner's only (15 Oct decision) and research, experiments and model registry are owner-only
#: (#390 S4). Each must refuse members, testers and anonymous callers whatever its guard says.
PINNED_OWNER_READS = (
    "/brain/blocked-ideas",  # V3-E-06: the Brain's scores are the owner's only (also proposals, score trail, shadow test)
    "/brain/data-quality/{symbol}",  # #787: one stock's data quality components (owner-only)
    "/brain/idea-report",
    "/brain/proposals",
    "/brain/score-trail/{symbol}",
    "/brain/shadow-test",
    "/company/research-sample",  # V2-M06-T06: sample company research (owner-only, TM-076)
    "/experiments/outcomes",
    "/experiments/protocol",
    "/experiments/report",
    "/experiments/selections",
    "/ml/score-recipes/{symbol}",
    "/model-registry/models/{model_id}",
    "/model-registry/slots",
    "/portfolio/capital-added",
    "/portfolio/holdings",
    "/portfolio/real/account",
    "/portfolio/real/orders-status",
    "/portfolio/real/quote",
    "/real-report",
    "/real-report/tax",
    "/real-report/tax.csv",
    "/research/h05/protocol",
    "/research/h05/report",
    "/research/lane-picks",
    "/research/lanes",
    "/research/lanes/horizon-report",
    "/research/lanes/outcome-ledger",
    "/research/lanes/{slot_key}/picks",
    "/research/weekly-report",
)


def _in_owner_area(path: str) -> bool:
    return any(path == a or path.startswith(a + "/") for a in OWNER_AREAS)


OWNER_AREA_READS = sorted(
    k for k in ROUTES if k[0] == "GET" and _in_owner_area(k[1]) and k not in OPEN_IN_OWNER_AREAS
)
PINNED_READS = sorted(("GET", p) for p in PINNED_OWNER_READS)

_SAMPLE = {"symbol": "ISOALPHA", "isin": "INE000A01011", "session": "2026-12-01", "day": "2026-12-01"}


def _url(path: str) -> str:
    """The route template with sample values; the guard answers before any value is used."""
    return PREFIX + re.sub(r"\{(\w+)(?::\w+)?\}", lambda m: _SAMPLE.get(m.group(1), "1"), path)


def _call(client, method: str, path: str, headers: dict[str, str]):
    kwargs: dict = {"headers": headers}
    if method in {"POST", "PUT", "PATCH"}:
        kwargs["json"] = {}
    return client.request(method, _url(path), **kwargs)


def _refused(r) -> bool:
    return r.status_code in (401, 403)


# ----------------------------------------------------------------------------- people


@pytest.fixture(autouse=True)
def _features_on_like_production(monkeypatch):
    """Switched-off features hide their routes with a 404 before the access check, which would prove nothing.
    The Brain is on (as in production) and billing on with the fake provider (never live billing), so every
    route below reaches its access check. The Groww owner is the first real-account name; a second
    real-account owner exists too."""
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    monkeypatch.setattr(settings, "BILLING_ENABLED", True)
    monkeypatch.setattr(settings, "BILLING_PROVIDER", "fake")
    monkeypatch.setattr(settings, "ALLOW_LIVE_BILLING", False)
    monkeypatch.setattr(settings, "REAL_ACCOUNT_USERS", f"{GROWW_OWNER}, iso-second-owner")
    billing.set_provider(FakeProvider())
    yield
    billing.set_provider(None)


def _person(db, username: str, role: str, plan: str = "free") -> dict[str, str]:
    user = User(username=username, hashed_password="x", is_active=True, role=role, plan=plan)
    db.add(user)
    db.flush()
    token = create_access_token(user.username, {"uid": user.id, "tv": user.token_version or 0})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def callers(db_session) -> dict[str, dict[str, str]]:
    return {
        "groww_owner": _person(db_session, GROWW_OWNER, "owner"),
        "second_owner": _person(db_session, "iso-second-owner", "owner"),
        "plain_owner": _person(db_session, "iso-plain-owner", "owner"),
        "free": _person(db_session, "iso-free", "member", "free"),
        "pro": _person(db_session, "iso-pro", "member", "pro"),
        "tester": _person(db_session, "iso-tester", "tester"),
        "anonymous": {},
    }


# ----------------------------------------------------------------------------- the walk itself


def test_the_walk_finds_the_routes_it_must_check():
    # Guards against a walk that silently finds nothing (e.g. a FastAPI upgrade changes the route objects).
    assert len(ROUTES) > 300
    assert len(GROWW_ROUTES) >= 10, GROWW_ROUTES
    assert ("GET", "/groww/status") in GROWW_ROUTES
    assert len(OWNER_ONLY_READS) > 50
    assert len(TESTER_CLOSED_READS) > 20
    assert all(k in OWNER_ONLY_READS for k in TESTER_CLOSED_READS)


def test_every_groww_route_carries_the_groww_owner_guard():
    for key in GROWW_ROUTES:
        _, names = ROUTES[key]
        assert "require_groww_owner" in names, key
        assert groww_api.require_groww_owner in ROUTES[key][0], key


# ----------------------------------------------------------------------------- 1. Groww


@pytest.mark.parametrize("plans_on", [False, True])
@pytest.mark.parametrize("who", ["second_owner", "plain_owner", "free", "pro", "tester", "anonymous"])
def test_nobody_but_the_groww_owner_reaches_any_groww_route(client, db_session, callers, who, plans_on):
    set_plans_enabled(db_session, plans_on)
    let_through = [
        (m, p, r.status_code) for m, p in GROWW_ROUTES if not _refused(r := _call(client, m, p, callers[who]))
    ]
    assert let_through == [], f"{who} (plans {'on' if plans_on else 'off'}) got past: {let_through}"


def test_the_groww_owner_is_let_through(client, db_session, callers):
    # Control: the refusals above come from the guard, not from routes that refuse everyone.
    r = client.get(f"{PREFIX}/groww/status", headers=callers["groww_owner"])
    assert r.status_code == 200, r.text


# ----------------------------------------------------------------------------- 2./3. testers and reads


def test_with_plans_on_a_tester_is_refused_every_owner_only_read(client, db_session, callers):
    set_plans_enabled(db_session, True)
    let_through = [
        (m, p, r.status_code)
        for m, p in OWNER_ONLY_READS
        if not _refused(r := _call(client, m, p, callers["tester"]))
    ]
    assert let_through == [], let_through


def test_with_plans_off_a_tester_is_still_refused_the_private_and_real_account_reads(
    client, db_session, callers
):
    set_plans_enabled(db_session, False)
    let_through = [
        (m, p, r.status_code)
        for m, p in TESTER_CLOSED_READS
        if not _refused(r := _call(client, m, p, callers["tester"]))
    ]
    assert let_through == [], let_through


@pytest.mark.parametrize("plans_on", [False, True])
@pytest.mark.parametrize("who", ["free", "pro"])
def test_a_member_is_refused_every_owner_only_read_through_real_http(
    client, db_session, callers, who, plans_on
):
    # test_plans_route_coverage proves this with faked identities; this is the same promise end to end.
    set_plans_enabled(db_session, plans_on)
    let_through = [
        (m, p, r.status_code)
        for m, p in OWNER_ONLY_READS
        if not _refused(r := _call(client, m, p, callers[who]))
    ]
    assert let_through == [], let_through


def test_nobody_without_credentials_gets_an_owner_only_read(client, db_session, callers):
    let_through = [
        (m, p, r.status_code) for m, p in OWNER_ONLY_READS if not _refused(r := _call(client, m, p, {}))
    ]
    assert let_through == [], let_through


# ----------------------------------------------------------------------------- 4. owner areas, by path


def test_the_owner_areas_still_hold_their_reads():
    assert len(OWNER_AREA_READS) == OWNER_AREA_READS_COUNT, len(OWNER_AREA_READS)
    empty = [
        a for a in OWNER_AREAS if not any(_in_owner_area(p) and p.startswith(a) for _, p in OWNER_AREA_READS)
    ]
    assert empty == [], f"owner areas with no reads left (renamed?): {empty}"
    assert all(k in ROUTES for k in OPEN_IN_OWNER_AREAS), "an open-by-design entry no longer matches a route"


@pytest.mark.parametrize(
    ("who", "plans_on"),
    [
        ("free", False),
        ("free", True),
        ("pro", True),
        ("tester", False),
        ("tester", True),
        ("anonymous", False),
    ],
)
def test_every_read_in_an_owner_area_refuses_everyone_but_the_owner(
    client, db_session, callers, who, plans_on
):
    # By path or by name, not by guard: a route that loses its guard fails here.
    set_plans_enabled(db_session, plans_on)
    let_through = [
        (m, p, r.status_code)
        for m, p in OWNER_AREA_READS + PINNED_READS
        if not _refused(r := _call(client, m, p, callers[who]))
    ]
    assert let_through == [], f"{who} (plans {'on' if plans_on else 'off'}) got past: {let_through}"


def test_every_pinned_owner_read_still_exists_outside_the_owner_areas():
    missing = [p for m, p in PINNED_READS if (m, p) not in ROUTES]
    assert missing == [], f"pinned owner-only reads no longer served (renamed?): {missing}"
    assert not [p for _, p in PINNED_READS if _in_owner_area(p)], "a pinned read is already in an owner area"


def test_every_guarded_owner_read_outside_the_areas_is_pinned_by_name():
    # A new owner- or real-account-guarded read outside the owner areas must be added to PINNED_OWNER_READS,
    # so the by-name sweep keeps checking it even if its guard is later removed.
    unpinned = sorted(
        p
        for (m, p), (_, names) in ROUTES.items()
        if m == "GET"
        and names & (OWNER_GUARDS | REAL_ACCOUNT_GUARDS)
        and not _in_owner_area(p)
        and p not in PINNED_OWNER_READS
    )
    assert unpinned == [], f"add these owner-only reads to PINNED_OWNER_READS: {unpinned}"


@pytest.mark.parametrize("plans_on", [False, True])
def test_only_an_owner_can_ask_the_explainer(client, db_session, callers, monkeypatch, plans_on):
    """TM-062: POST /assistant/ask, with its switch on so that the access check is what answers."""
    monkeypatch.setattr(settings, "ALLOW_ASSISTANT", True)
    set_plans_enabled(db_session, plans_on)
    let_through = {
        (path, who): r.status_code
        for path in ("/assistant/ask", "/assistant/feedback")
        for who in ("free", "pro", "tester", "anonymous")
        if not _refused(r := _call(client, "POST", path, callers[who]))
    }
    assert let_through == {}
