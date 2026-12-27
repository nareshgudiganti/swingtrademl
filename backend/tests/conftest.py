"""Test configuration.

Environment is pinned before any application module is imported, so the tests
never pick up a developer's real `.env` — in particular they can never inherit
a live trading configuration.
"""

from __future__ import annotations

import json
import os

import _env_safety

# Forced, not setdefault: a value already exported in the shell (TRADING_MODE=live,
# a production DATABASE_URL, ...) must never win. See tests/_env_safety.py. The
# database is a separate "_test" database on the same local Postgres instance
# docker-compose already runs — created once by hand (see README's test
# section); tables are (re)created per test session below. Anything else aborts.
_env_safety.pin_safe_environment(os.environ)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

import _sharding  # noqa: E402

# CI shards (#639). Read once, then removed from the environment: a test that starts pytest (or a script)
# in a subprocess must run all of its own tests, not this shard's share of them.
_SHARD = _sharding.shard_from_env(os.environ)
os.environ.pop("TEST_SHARD_TOTAL", None)
os.environ.pop("TEST_SHARD_INDEX", None)
_FILE_SECONDS: dict[str, float] = {}


def pytest_collection_modifyitems(config, items):
    """CI shards (#639): keep only this shard's files. A no-op unless TEST_SHARD_TOTAL was set."""
    if _SHARD is None:
        return
    index, total = _SHARD
    counts: dict[str, int] = {}
    for item in items:
        name = item.nodeid.split("::", 1)[0]
        counts[name] = counts.get(name, 0) + 1
    owner = _sharding.assign(counts, total, _sharding.load_durations())
    keep = [item for item in items if owner[item.nodeid.split("::", 1)[0]] == index]
    dropped = [item for item in items if owner[item.nodeid.split("::", 1)[0]] != index]
    if dropped:
        config.hook.pytest_deselected(items=dropped)
    items[:] = keep


def pytest_runtest_logreport(report):
    if _SHARD is not None:
        name = report.nodeid.split("::", 1)[0]
        _FILE_SECONDS[name] = _FILE_SECONDS.get(name, 0.0) + report.duration


def pytest_terminal_summary(terminalreporter):
    """One line per shard for refreshing tests/test_durations.json from a CI log."""
    if _FILE_SECONDS:
        rounded = {name: round(seconds, 2) for name, seconds in sorted(_FILE_SECONDS.items())}
        terminalreporter.write_line("SHARD_DURATIONS " + json.dumps(rounded, separators=(",", ":")))


@pytest.fixture(scope="session")
def db_engine():
    """One schema, created once per test run — every model table, via the
    same create_all() fallback the app itself uses when Alembic hasn't run
    yet (see db/session.py::create_all_tables). Cheaper and more portable
    across test runs than driving real Alembic migrations for every session.
    """
    from swing_trade_ml.db import models  # noqa: F401 — registers mappers on Base
    from swing_trade_ml.db.base import Base
    from swing_trade_ml.db.session import engine as app_engine

    Base.metadata.create_all(bind=app_engine)
    yield app_engine


@pytest.fixture()
def db_session(db_engine) -> Session:
    """One test, one transaction — committed-looking writes inside a test are
    rolled back at teardown, so tests never leak state into one another
    without needing to truncate every table between runs."""
    connection = db_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, expire_on_commit=False)
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture()
def client(db_session) -> TestClient:
    """A FastAPI TestClient wired to the same rolled-back-after-the-test
    session db_session uses, so assertions against the DB and assertions
    against the API respond to the exact same in-flight transaction."""
    from swing_trade_ml.db.session import get_db
    from swing_trade_ml.main import app

    def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.fixture(autouse=True)
def _brain_on_for_brain_tests(request, monkeypatch):
    """The brain's API answers only while BRAIN_ENABLED is true (production
    keeps it off until the owner switches it on). Brain tests run with it on;
    a test that needs it off patches it back (see test_brain_visibility.py)."""
    if request.module.__name__.startswith("test_brain"):
        from swing_trade_ml.core.config import settings

        monkeypatch.setattr(settings, "BRAIN_ENABLED", True)


@pytest.fixture(autouse=True)
def _trial_seal_on_for_tests(monkeypatch):
    """Production has the blind-trial seal switched OFF (owner's decision, 2026-11-11). The seal logic is
    still guarded: tests run with it ON so the leak tests keep proving that, when it is on, nothing leaks.
    A test of the unsealed behaviour patches trial_seal.SEALED back to False."""
    from swing_trade_ml.services import trial_seal

    monkeypatch.setattr(trial_seal, "SEALED", True)


@pytest.fixture(autouse=True)
def _billing_on_for_route_audits(request, monkeypatch):
    """Billing routes answer 404 while BILLING_ENABLED is false (the default). The route-by-route
    permission audits must see them, so they run with billing on; they never reach a provider."""
    audits = ("test_permissions_review", "test_p0_role_matrix", "test_p0_tester_private")
    if request.module.__name__ in audits:
        from swing_trade_ml.core.config import settings

        monkeypatch.setattr(settings, "BILLING_ENABLED", True)
        monkeypatch.setattr(settings, "ACCOUNT_DELETION_ENABLED", True)
        monkeypatch.setattr(settings, "BILLING_ACCEPT_NEW_CHECKOUTS", True)  # checkout is audited too
        monkeypatch.setattr(settings, "ALLOW_ASSISTANT", True)  # TM-062: off answers 404 before sign-in


@pytest.fixture(autouse=True)
def _telegram_retries_stay_inside_tests(request, monkeypatch, tmp_path):
    """A failed urgent Telegram alert schedules background retries and writes a small failure record
    (#358). Tests must never start a real retry thread or write into the real model folder, so both
    are redirected here. tests/test_telegram_retry.py sets up its own."""
    if request.module.__name__ == "test_telegram_retry":
        return
    from swing_trade_ml.core.config import settings
    from swing_trade_ml.notifications import telegram

    monkeypatch.setattr(telegram, "_spawn", lambda make: None)
    monkeypatch.setattr(settings, "MODEL_ARTIFACT_DIR", str(tmp_path / "models"))


# Test modules written before #697 that are about order / approval / gate / screen MECHANICS with hand-built
# brain rows. Those rows carry no model record, so the read-time classification would call them research
# experiments and the tests would stop testing their own subject. For them a SYNTHETIC validated model is
# switched on (tests/synthetic_validated.py); the real classification still runs and nothing is patched out.
# Classification itself is tested in test_recommendation_status.py and test_recommendation_surfaces.py.
# A single test elsewhere asks for the same thing with the `synthetic_validated` fixture.
SYNTHETIC_VALIDATED_MODULES = (
    "test_brain_m18_approvals",
    "test_brain_m18_compare",
    "test_brain_m18_stage",
    "test_beginner_stock",
    "test_brain_alerts_service",
    "test_brain_trial_journal_api",
    "test_brain_audit_safety_stage_417",
    "test_brain_blocked_practice_ideas",
    "test_brain_idea_reaches_counter",
    "test_brain_results_exclude_human_picks",
    "test_brain_risk_downgrade_evidence",
    "test_groww_integration",
    "test_trial_seal_leaks",
    "test_tv22_reserved_slot",
    "test_saved_screens_310",
    "test_brain_observatory_outcomes",
    "test_brain_observatory_evidence",
)


@pytest.fixture()
def pin_now(monkeypatch):
    """`pin_now(module, now, "func", ...)`: service functions reached through a route see a fixed `now`
    (clock_helpers.pin_now_in). For route tests whose fixtures are dated in the past."""
    from clock_helpers import pin_now_in

    def pin(module, now, *names):
        pin_now_in(monkeypatch, module, now, *names)

    return pin


@pytest.fixture()
def synthetic_validated(monkeypatch):
    import synthetic_validated as synthetic

    remove = synthetic.install(monkeypatch)
    yield synthetic.ENTRY
    remove()


@pytest.fixture(autouse=True)
def _synthetic_validated_for_mechanics_modules(request):
    if request.module.__name__ in SYNTHETIC_VALIDATED_MODULES:
        request.getfixturevalue("synthetic_validated")
