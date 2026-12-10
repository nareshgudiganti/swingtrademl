"""The E6 role-check script (#426, #414) stays honest: GET only, real routes, no secrets in its output."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("e6_role_check", BACKEND / "scripts" / "e6_role_check.py")
tool = importlib.util.module_from_spec(_spec)
sys.modules["e6_role_check"] = tool  # dataclasses looks the module up by name
_spec.loader.exec_module(tool)

SNAPSHOT = json.loads((BACKEND / "tests" / "snapshots" / "openapi_v1.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("route", tool.ROUTES, ids=lambda r: r.path)
def test_every_listed_route_is_a_real_get_route(route):
    ops = SNAPSHOT["paths"].get(tool.API_PREFIX + route.path)
    assert ops is not None, f"{route.path} is not in the API contract: update scripts/e6_role_check.py"
    assert "get" in ops


def test_the_script_can_only_send_get():
    source = (BACKEND / "scripts" / "e6_role_check.py").read_text(encoding="utf-8")
    assert 'method="GET"' in source
    assert not re.search(r'method="(POST|PUT|PATCH|DELETE)"', source)
    # no sign-in call and nothing that reaches Zerodha
    banned = ("/auth", "/portfolio/real", "/portfolio/holdings")
    assert not any(r.path.startswith(banned) for r in tool.ROUTES)


def test_expectations():
    private = next(r for r in tool.ROUTES if r.kind == tool.PRIVATE)
    gated = next(r for r in tool.ROUTES if r.kind == tool.PLAN_GATED)
    assert tool.expected(private, tool.OWNER, None)[0] == 200
    assert tool.expected(private, tool.ANON, None)[0] == 401
    assert tool.expected(private, tool.TESTER, None)[0] == 403
    assert tool.expected(private, tool.MEMBER, None)[0] == 403
    assert tool.expected(gated, tool.TESTER, None)[0] is None
    assert tool.expected(gated, tool.TESTER, True)[0] == 403
    assert tool.expected(gated, tool.TESTER, False)[0] == 200


def test_missing_base_url_makes_no_request(monkeypatch):
    monkeypatch.setattr(tool, "get_status", lambda *a, **k: pytest.fail("no request expected"))
    lines: list[str] = []
    assert tool.run({}, out=lines.append) == 2


def test_output_never_contains_a_credential(monkeypatch):
    monkeypatch.setattr(tool, "PAUSE_SECONDS", 0)
    monkeypatch.setattr(tool, "get_status", lambda base, path, headers: 200)
    env = {
        "E6_BASE_URL": "https://example.invalid",
        "E6_OWNER_TOKEN": "owner-secret-AAA",
        "E6_TESTER_TOKEN": "tester-secret-BBB",
        "E6_MEMBER_TOKEN": "member-secret-CCC",
        "E6_PLANS_ENABLED": "no",
    }
    lines: list[str] = []
    code = tool.run(env, out=lines.append)
    text = "\n".join(lines)
    assert code == 1  # a tester answered 200 on private routes, so the check must FAIL
    assert "FAIL" in text
    for secret in ("owner-secret-AAA", "tester-secret-BBB", "member-secret-CCC"):
        assert secret not in text


def test_a_missing_role_is_incomplete_not_a_pass(monkeypatch):
    monkeypatch.setattr(tool, "PAUSE_SECONDS", 0)
    monkeypatch.setattr(tool, "get_status", lambda base, path, headers: 401 if not headers else 200)
    lines: list[str] = []
    code = tool.run({"E6_BASE_URL": "https://x.invalid", "E6_OWNER_TOKEN": "o"}, out=lines.append)
    assert code in (1, 2)
    assert "RESULT: PASS" not in "\n".join(lines)


@pytest.mark.parametrize(
    "base",
    ["http://example.com", "http://localhost.evil.com", "http://localhost@evil.com", "http://10.0.0.5:8000"],
)
def test_plain_http_to_a_remote_host_is_refused_before_any_request(monkeypatch, base):
    monkeypatch.setattr(tool, "get_status", lambda *a, **k: pytest.fail("no request expected"))
    lines: list[str] = []
    env = {"E6_BASE_URL": base, "E6_OWNER_TOKEN": "owner-secret-AAA"}
    assert tool.run(env, out=lines.append) == 2
    text = " ".join(lines)
    assert "Use https:// for a remote server" in text and "owner-secret-AAA" not in text


@pytest.mark.parametrize(
    "base",
    ["http://localhost:8000", "http://127.0.0.1:8000", "https://example.com", "https://example.com/"],
)
def test_localhost_http_and_any_https_are_allowed(monkeypatch, base):
    monkeypatch.setattr(tool, "PAUSE_SECONDS", 0)
    calls: list[str] = []
    monkeypatch.setattr(tool, "get_status", lambda b, path, headers: calls.append(b) or 401)
    tool.run({"E6_BASE_URL": base, "E6_OWNER_TOKEN": "o"}, out=lambda _: None)
    assert calls and all(not c.endswith("/") for c in calls)
