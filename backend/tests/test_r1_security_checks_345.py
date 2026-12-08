"""R1 minimum security checks (#345) that can be proved locally, before the internal 5D paper trial.

Each section is one row of the #345 table. Tests only: no application code is changed here.
  S2  No secrets in the repo: the only tracked env files are examples holding names and placeholders, and CI
      scans the full history (the scan itself runs in .github/workflows/secret-scan.yml).
  S3  Admin-only: every admin read refuses a member, a tester and an anonymous caller on the server (401/403,
      with the features switched on so no route hides behind a "switched off" answer).
  S4  Tester-to-tester isolation: saved screens are private per tester.
  S5  Synthetic portfolios: the simulation package is imported by no API module, and the only routes that show
      the stored simulation (the Paper Trading Observatory) refuse members and testers, plans on or off.
  S7  Paper only: safe defaults, and the trial simulation imports no broker or order module.
  S8  Invite-only: public self sign-up is off by default and answers 404.
Not here (need the trial host, production or undecided designs): S1 port scan, S6/S6b trial database roles
(#321 7.3/7.4 still PROPOSED), S9 live security headers, and the admin trial report (#330, not built yet).
First written 3 Dec 2026 by another session; reviewed line by line and revised for current main on 8 Dec.
"""

from __future__ import annotations

import ast
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from swing_trade_ml.core.config import Settings, settings
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.session import User
from swing_trade_ml.main import app
from swing_trade_ml.services.billing import service as billing
from swing_trade_ml.services.billing.fake import FakeProvider
from swing_trade_ml.services.plans import set_plans_enabled

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "backend" / "src" / "swing_trade_ml"
API = "/api/v1"


def _as(db, username: str, role: str) -> dict[str, str]:
    user = User(username=username, hashed_password="x", is_active=True, role=role, plan="free")
    db.add(user)
    db.flush()
    token = create_access_token(user.username, {"uid": user.id, "tv": user.token_version or 0})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def features_on(monkeypatch):
    """Brain and billing on (fake provider, never live billing): a switched-off feature answers 404 before
    the access check, which would prove nothing about the check."""
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    monkeypatch.setattr(settings, "BILLING_ENABLED", True)
    monkeypatch.setattr(settings, "BILLING_PROVIDER", "fake")
    monkeypatch.setattr(settings, "ALLOW_LIVE_BILLING", False)
    billing.set_provider(FakeProvider())
    yield
    billing.set_provider(None)


def _gets(prefix: str) -> list[str]:
    paths = app.openapi()["paths"]
    return sorted(p for p, ops in paths.items() if "get" in ops and p.startswith(f"{API}{prefix}"))


def _url(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "1", path)


# ------------------------------------------------------------------ S2: no secrets in the repo

# CLAUDE.md "Secrets and API keys": these must never hold a real value in a committed file.
SECRET_NAMES = (
    "KITE_API_KEY",
    "KITE_API_SECRET",
    "KITE_PASSWORD",
    "KITE_TOTP_SECRET",
    "KITE_USER_ID",
    "API_KEY",
    "JWT_SECRET_KEY",
    "GOOGLE_CLIENT_SECRET",
    "POSTGRES_PASSWORD",
    "DATABASE_URL",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
    "GROWW_TOTP_TOKEN",
    "GROWW_TOTP_SECRET",
    "TRIAL_DATABASE_URL",
    "TRIAL_REPORT_DATABASE_URL",
    "TRIAL_REPORT_WRITER_DATABASE_URL",
)
# The local docker-compose password is public by design (tests/_env_safety.py pins it for the test database).
LOCAL_DOCKER_PASSWORD = "swingtrade_local_pw"


def _is_placeholder(name: str, value: str) -> bool:
    if value == "" or value.startswith("change-me"):
        return True
    if name == "POSTGRES_PASSWORD":
        return value == LOCAL_DOCKER_PASSWORD
    if name.endswith("DATABASE_URL"):  # only a local database, with the public local password
        return f":{LOCAL_DOCKER_PASSWORD}@localhost:" in value
    return False


def _env_values(path: Path) -> dict[str, str]:
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


def _tracked_env_files() -> list[str]:
    tracked = subprocess.run(
        ["git", "-C", str(REPO), "ls-files"], capture_output=True, text=True, check=True
    ).stdout.split()
    return [p for p in tracked if re.fullmatch(r"\.env(\..+)?", Path(p).name)]


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_s2_only_example_env_files_are_tracked():
    env_files = _tracked_env_files()
    assert ".env.example" in env_files, env_files
    assert [p for p in env_files if not p.endswith(".example")] == []


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_s2_every_tracked_example_holds_names_and_placeholders_only():
    checked = 0
    for rel in _tracked_env_files():
        values = _env_values(REPO / rel)
        present = [n for n in SECRET_NAMES if n in values]
        checked += len(present)
        leaked = [n for n in present if not _is_placeholder(n, values[n])]  # names only, never the value
        assert leaked == [], f"real-looking values in {rel} for: {leaked}"
    assert checked >= 10  # a broken parse must not pass by finding nothing


def test_s2_ci_secret_scan_reads_the_whole_history():
    wf = (REPO / ".github" / "workflows" / "secret-scan.yml").read_text(encoding="utf-8")
    assert "gitleaks" in wf and "fetch-depth: 0" in wf and "--all" in wf
    assert (REPO / ".gitleaks.toml").is_file()


# ------------------------------------------------------------------ S3: admin-only reads


def test_s3_the_admin_walk_sees_the_admin_area():
    assert len(_gets("/admin")) >= 15  # a broken walk must not pass by finding nothing


@pytest.mark.parametrize("plans_on", [False, True])
@pytest.mark.parametrize("role", ["member", "tester", "anonymous"])
def test_s3_every_admin_read_refuses_everyone_but_the_admin(client, db_session, features_on, role, plans_on):
    set_plans_enabled(db_session, plans_on)
    headers = {} if role == "anonymous" else _as(db_session, f"s3-{role}", role)
    let_through = [
        (p, r.status_code)
        for p in _gets("/admin")
        if (r := client.get(_url(p), headers=headers)).status_code not in (401, 403)
    ]
    assert let_through == [], let_through


# ------------------------------------------------------------------ S4: tester-to-tester isolation


def test_s4_a_tester_cannot_read_change_or_delete_another_testers_saved_screen(client, db_session):
    a = _as(db_session, "s4-tester-a", "tester")
    b = _as(db_session, "s4-tester-b", "tester")
    made = client.post(f"{API}/me/screens", json={"name": "A's screen", "spec": {}}, headers=a)
    assert made.status_code == 201, made.text
    sid = made.json()["id"]
    assert client.get(f"{API}/me/screens/{sid}", headers=b).status_code == 404
    assert client.patch(f"{API}/me/screens/{sid}", json={"name": "taken"}, headers=b).status_code == 404
    assert client.delete(f"{API}/me/screens/{sid}", headers=b).status_code == 404
    assert sid not in [s["id"] for s in client.get(f"{API}/me/screens", headers=b).json()["screens"]]
    assert client.get(f"{API}/me/screens/{sid}", headers=a).json()["name"] == "A's screen"


# ------------------------------------------------------------------ S5: synthetic portfolios stay unreachable


def _imports(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{a.name}" for a in node.names)
    return names


def test_s5_no_api_module_imports_the_simulation():
    api_files = sorted((SRC / "api").rglob("*.py"))
    assert len(api_files) > 20
    reach = [
        str(f.relative_to(SRC))
        for f in api_files
        if any(
            n == "swing_trade_ml.simulation" or n.startswith("swing_trade_ml.simulation.")
            for n in _imports(f)
        )
    ]
    assert reach == [], f"API modules importing the synthetic simulation: {reach}"


def test_s5_the_observatory_is_the_only_route_family_showing_the_simulation():
    paths = [p.lower() for p in app.openapi()["paths"]]
    named = [p for p in paths if any(w in p for w in ("simulation", "synthetic", "p100"))]
    assert named == []
    assert len(_gets("/paper/observatory")) >= 5  # the stored-simulation screens exist and are checked below


@pytest.mark.parametrize("plans_on", [False, True])
@pytest.mark.parametrize("role", ["member", "tester"])
def test_s5_members_and_testers_cannot_open_the_paper_observatory(client, db_session, role, plans_on):
    set_plans_enabled(db_session, plans_on)
    headers = _as(db_session, f"s5-{role}", role)
    let_through = [
        (p, r.status_code)
        for p in _gets("/paper/observatory")
        if (r := client.get(_url(p), headers=headers)).status_code not in (401, 403)
    ]
    assert let_through == [], let_through


# ------------------------------------------------------------------ S7: paper only


def test_s7_safe_trading_defaults():
    fields = Settings.model_fields  # defaults by name only; no environment value is read or printed
    assert fields["TRADING_MODE"].default == "paper"
    assert fields["ALLOW_LIVE_TRADING"].default is False


BROKER_MODULES = (
    "swing_trade_ml.brokers",
    "swing_trade_ml.services.execution",
    "swing_trade_ml.services.real_orders",
    "kiteconnect",
)


def test_s7_trial_simulation_imports_no_broker_or_order_module():
    files = sorted((SRC / "simulation").rglob("*.py"))
    assert files
    bad = {
        str(f.relative_to(SRC)): sorted(
            n for n in _imports(f) if any(n == m or n.startswith(f"{m}.") for m in BROKER_MODULES)
        )
        for f in files
    }
    assert {k: v for k, v in bad.items() if v} == {}


# ------------------------------------------------------------------ S8: invite-only


def test_s8_public_sign_up_is_off_by_default_and_answers_404(client):
    assert Settings.model_fields["ALLOW_SIGNUP"].default is False
    r = client.post(
        f"{API}/auth/register",
        json={
            "full_name": "Walk In",
            "email": "walkin345@example.com",
            "password": "longenough-passphrase-1",
        },
    )
    assert r.status_code == 404
