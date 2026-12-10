#!/usr/bin/env python3
"""E6 role check (#426, #414): who can read which route, using GET requests only.

Run it against a server you point it at (the owner runs it against production for the E6 sign-off). It sends
GET requests and nothing else: no login call, no write, no Zerodha call (routes that pass through to Kite are
deliberately not in the list). Each route is asked four times: as the owner, as a tester, as a member and with
no credentials. The answer is compared with what the app promises and a pass/fail table is printed.

Settings come from environment variables (names only here, values are never printed and never read from .env):
    E6_BASE_URL         address of the server, e.g. https://example.com (no /api/v1 at the end). Plain http://
                        is refused unless the host is localhost or 127.0.0.1.
    E6_OWNER_TOKEN      a signed-in owner's bearer token      (or E6_OWNER_API_KEY, the shared key)
    E6_TESTER_TOKEN     a signed-in tester's bearer token
    E6_MEMBER_TOKEN     a signed-in member's bearer token (a free-plan member; see the ops note)
    E6_PLANS_ENABLED    "yes" or "no": whether plans are switched on. A tester sees the shared app while plans
                        are off, so those rows depend on it. Leave it out and those rows are shown as INFO.

Exit code: 0 = every checked row passed, 1 = at least one row failed, 2 = a credential was missing.
Run with `python backend/scripts/e6_role_check.py`. Standard library only.
"""

from __future__ import annotations

import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

API_PREFIX = "/api/v1"
LOCAL_HOSTS = ("localhost", "127.0.0.1")  # the only hosts allowed over plain http
TIMEOUT_SECONDS = 20
PAUSE_SECONDS = 0.15  # be gentle: about 100 requests in total

OWNER, TESTER, MEMBER, ANON = "owner", "tester", "member", "anonymous"
ROLES = (OWNER, TESTER, MEMBER, ANON)

# Always-closed rows: owner 200; tester and member 403; anonymous 401.
PRIVATE = "private"
# Rows that follow the plans switch: owner 200; member 403 (free plan); anonymous 401; tester 200 while plans
# are off (the tester sees the shared app) and 403 once plans are on.
PLAN_GATED = "plan-gated"


@dataclass(frozen=True)
class Route:
    path: str
    kind: str
    why: str


# GET only. Chosen from the live route list; every path is checked against the OpenAPI contract by
# backend/tests/test_e6_role_check.py, so a renamed route fails CI instead of silently dropping out.
ROUTES: tuple[Route, ...] = (
    # Owner-only routes (#414)
    Route("/admin/modules", PRIVATE, "admin: module switches"),
    Route("/admin/users", PRIVATE, "admin: people list"),
    Route("/admin/plans", PRIVATE, "admin: plan settings"),
    Route("/admin/server-health", PRIVATE, "admin: server health"),
    Route("/admin/service-keys", PRIVATE, "admin: service keys"),
    Route("/ops/digest", PRIVATE, "daily operations digest"),
    Route("/ops/support-bundle", PRIVATE, "owner support bundle"),
    Route("/safety/state", PRIVATE, "safety switches"),
    Route("/safety/risk-events", PRIVATE, "risk events"),
    Route("/notifications/alert-settings", PRIVATE, "alert settings"),
    Route("/brain/approvals", PRIVATE, "brain go-live approvals"),
    Route("/brain/stage", PRIVATE, "brain stage"),
    Route("/brain/alerts", PRIVATE, "brain alerts"),
    Route("/finance/summary/monthly", PRIVATE, "personal finance"),
    Route("/mutual-funds/holdings", PRIVATE, "mutual fund holdings"),
    # Real account (#426): database-backed reads only, nothing that calls Zerodha
    Route("/real-report", PRIVATE, "real-account report"),
    Route("/groww/status", PRIVATE, "Groww holdings sync status"),
    # Capability and plan routes
    Route("/brain/runs", PLAN_GATED, "brain runs (capability-checked module)"),
    Route("/brain/health", PLAN_GATED, "brain health (capability-checked module)"),
    Route("/research/lanes", PRIVATE, "research lanes (owner-only results)"),
    Route("/research/weekly-report", PRIVATE, "weekly report (owner-only results)"),
    Route("/paper/observatory/runs", PRIVATE, "paper observatory (owner-only)"),
)


def expected(route: Route, role: str, plans_enabled: bool | None) -> tuple[int | None, str]:
    """(status the app promises, or None when it cannot be judged, and a short reason)."""
    if role == OWNER:
        return 200, "owner reads it"
    if role == ANON:
        return 401, "no credentials"
    if role == MEMBER:
        return 403, "member is refused"
    if route.kind == PRIVATE:
        return 403, "tester is refused"
    if plans_enabled is None:
        return None, "depends on the plans switch (set E6_PLANS_ENABLED)"
    if plans_enabled:
        return 403, "plans on: tester is refused"
    return 200, "plans off: tester sees the shared app"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # a redirect must never carry a credential elsewhere
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def get_status(base_url: str, path: str, headers: dict[str, str]) -> int | str:
    """The HTTP status of one GET, or a short word when no answer came. Never returns headers or bodies."""
    request = urllib.request.Request(base_url + API_PREFIX + path, method="GET", headers=headers)
    try:
        with _OPENER.open(request, timeout=TIMEOUT_SECONDS) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except (urllib.error.URLError, TimeoutError, OSError):
        return "no-answer"


def credentials(env: dict[str, str]) -> dict[str, dict[str, str] | None]:
    """Request headers per role; None when that role's credential was not provided."""
    owner = None
    if env.get("E6_OWNER_TOKEN"):
        owner = {"Authorization": f"Bearer {env['E6_OWNER_TOKEN']}"}
    elif env.get("E6_OWNER_API_KEY"):
        owner = {"X-API-Key": env["E6_OWNER_API_KEY"]}
    return {
        OWNER: owner,
        TESTER: {"Authorization": f"Bearer {env['E6_TESTER_TOKEN']}"} if env.get("E6_TESTER_TOKEN") else None,
        MEMBER: {"Authorization": f"Bearer {env['E6_MEMBER_TOKEN']}"} if env.get("E6_MEMBER_TOKEN") else None,
        ANON: {},
    }


def parse_plans(value: str | None) -> bool | None:
    if value is None or not value.strip():
        return None
    word = value.strip().lower()
    if word in ("yes", "y", "true", "1", "on"):
        return True
    if word in ("no", "n", "false", "0", "off"):
        return False
    raise SystemExit("E6_PLANS_ENABLED must be yes or no.")


def run(env: dict[str, str], out=print) -> int:
    base = env.get("E6_BASE_URL", "").strip().rstrip("/")
    if not base.startswith(("http://", "https://")):
        out("E6_BASE_URL is not set to an http:// or https:// address. Nothing was requested.")
        return 2
    if base.startswith("http://") and urllib.parse.urlsplit(base).hostname not in LOCAL_HOSTS:
        out("Use https:// for a remote server; tokens are never sent over plain http. Nothing was requested.")
        return 2
    plans_enabled = parse_plans(env.get("E6_PLANS_ENABLED"))
    creds = credentials(env)
    missing = [role for role in ROLES if creds[role] is None]
    out(f"E6 role check against {base} (GET only).")
    out(f"Roles without a credential: {', '.join(missing) or 'none'}.")

    rows: list[tuple[str, str, str, str, str]] = []  # route, role, expected, got, result
    for route in ROUTES:
        for role in ROLES:
            headers = creds[role]
            if headers is None:
                rows.append((route.path, role, "-", "-", "SKIP"))
                continue
            want, _why = expected(route, role, plans_enabled)
            got = get_status(base, route.path, headers)
            time.sleep(PAUSE_SECONDS)
            result = "INFO" if want is None else ("PASS" if got == want else "FAIL")
            rows.append((route.path, role, str(want) if want is not None else "any", str(got), result))

    width = max(len(r[0]) for r in rows)
    out(f"{'route'.ljust(width)}  {'role':9} {'expect':6} {'got':9} result")
    for path, role, want, got, result in rows:
        out(f"{path.ljust(width)}  {role:9} {want:6} {got:9} {result}")
    counts = {k: sum(1 for r in rows if r[4] == k) for k in ("PASS", "FAIL", "INFO", "SKIP")}
    out(
        f"Summary: {counts['PASS']} pass, {counts['FAIL']} fail, {counts['INFO']} info, "
        f"{counts['SKIP']} skipped."
    )
    if counts["FAIL"]:
        out("RESULT: FAIL. A role reached (or was refused) something it should not. Do not sign off E6.")
        return 1
    if missing:
        out("RESULT: INCOMPLETE. Give every role a credential, then run again.")
        return 2
    note = " (INFO rows: set E6_PLANS_ENABLED to judge them)." if counts["INFO"] else "."
    out("RESULT: PASS" + note)
    return 0


if __name__ == "__main__":
    sys.exit(run(dict(os.environ)))
