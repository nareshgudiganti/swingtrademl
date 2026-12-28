"""V2-M08-T04 (#337, #414): what one account loads into a shared cache never changes another account's answer.

A process-wide cache is the one place where two accounts' requests can meet inside the API. This file checks:
  1. every process-wide store in the request-serving code is on a reviewed list that says what it holds, so a
     new cache cannot appear without someone asking whose data is in it;
  2. for the two caches behind Brain reads, the answer is the same cold and warm, whoever warmed the cache;
  3. a warm cache does not open a route to someone the guard refuses.
Concurrent accounts on a real server are checked by scripts/load_test_349.py. Fictional data only.
"""

from __future__ import annotations

import ast
from datetime import datetime
from pathlib import Path

import pytest

import swing_trade_ml
from swing_trade_ml.api.v1.endpoints import brain as brain_api
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.brain import BrainRun
from swing_trade_ml.db.models.session import User
from swing_trade_ml.services import market_context
from swing_trade_ml.services.plans import set_plans_enabled

API = "/api/v1"
SHARED_KEY = {"X-API-Key": "test-api-key"}
TYPED = "Owner paused new buys: my broker is moving my account, ring Sam."
RUN_AT = datetime(2026, 11, 18, 15, 50, tzinfo=IST)

#: Process-wide stores in api/, core/ and services/, and what each holds. None may hold one account's rows.
#: Adding a store? Say here what it holds. Per-person data needs the person in the key, and a test of its own.
REVIEWED = {
    "api/rate_limit.py::_trusted_networks": "proxy address ranges from settings",
    "api/v1/endpoints/account_auth.py::_notice_last": "time of the last notice, by e-mail; never returned",
    "api/v1/endpoints/auth.py::_oauth_states": "one-time sign-in tokens, bound to the browser's own secret",
    "api/v1/endpoints/brain.py::_LEARNING_CACHE": "the learning report: one answer for every reader",
    "core/adapters.py::_last_good": "the last good answer of a public data source",
    "core/config.py::get_settings": "settings",
    "core/password_policy.py::load_common_passwords": "a public word list",
    "services/backup_freshness.py::_sent_here": "which backup alerts went out today",
    "services/brain_observatory/health.py::current_step_map": "names of the Brain's steps",
    "services/execution.py::_ALERT_ATTEMPTS": "alert retry times by position; never returned",
    "services/lane_slots.py::_SLOTS": "registered providers (code)",
    "services/lane_slots.py::SLOTS_VIEW": "registered providers (code)",
    "services/lane_slots.py::RULES_VIEW": "registered providers (code)",
    "services/lane_slots.py::CANDIDATES_VIEW": "registered providers (code)",
    "services/market_context.py::_CACHE": "market inputs of one run; the reason text is added per reader",
    "services/unfinished_sales.py::_unsent": "alerts to the owner not sent yet, by order; read only by the exit job",
    "services/why_mismatch_alert.py::_sent": "which alerts went out",
}
_CONTAINERS = {"dict", "OrderedDict", "defaultdict", "set", "list", "deque", "TTLCache", "LRUCache"}


def _is_empty_container(value: ast.expr | None) -> bool:
    if isinstance(value, ast.Dict):
        return not value.keys
    if isinstance(value, ast.List | ast.Set):
        return not value.elts
    return isinstance(value, ast.Call) and getattr(value.func, "id", getattr(value.func, "attr", "")) in (
        _CONTAINERS
    )


def _stores_in(source: str) -> set[str]:
    """Names of module-level containers that start empty (filled while running) and of cached functions."""
    tree = ast.parse(source)
    found = set()
    for node in tree.body:
        if isinstance(node, ast.Assign | ast.AnnAssign) and _is_empty_container(node.value):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            found |= {t.id for t in targets if isinstance(t, ast.Name)}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and any(
            "cache" in ast.unparse(d) for d in node.decorator_list
        ):
            found.add(node.name)
    return found


def test_the_store_finder_sees_each_kind_of_cache():
    source = (
        "a = {}\nb: dict = {}\nc = OrderedDict()\nd = collections.deque(maxlen=3)\nCONST = {'x': 1}\n"
        "@lru_cache(maxsize=1)\ndef e(): ...\n@functools.cache\ndef f(): ...\ndef plain():\n    local = {}\n"
    )
    assert _stores_in(source) == {"a", "b", "c", "d", "e", "f"}


def test_every_process_wide_store_in_request_code_is_reviewed():
    root = Path(swing_trade_ml.__file__).parent
    found = {
        f"{path.relative_to(root).as_posix()}::{name}"
        for area in ("api", "core", "services")
        for path in (root / area).rglob("*.py")
        for name in _stores_in(path.read_text(encoding="utf-8"))
    }
    assert found - set(REVIEWED) == set(), "a new process-wide store: say what it holds in REVIEWED"
    assert set(REVIEWED) - found == set(), "gone from the code: remove it from REVIEWED"


# ------------------------------------------------------------------- cold and warm answers, by role


@pytest.fixture(autouse=True)
def _cold():
    market_context._CACHE.clear()
    brain_api._LEARNING_CACHE.clear()
    yield
    market_context._CACHE.clear()
    brain_api._LEARNING_CACHE.clear()


@pytest.fixture()
def readers(db_session, monkeypatch):
    from swing_trade_ml.core.config import settings

    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    out = {}
    for name, role, plan in (
        ("owner", "owner", "pro"),
        ("alice", "member", "pro"),
        ("bob", "member", "pro"),
        ("free", "member", "free"),
        ("tester", "tester", "free"),
    ):
        user = User(username=f"cbi-{name}", hashed_password="x", is_active=True, role=role, plan=plan)
        db_session.add(user)
        db_session.flush()
        token = create_access_token(user.username, {"uid": user.id, "tv": 0})
        out[name] = {"Authorization": f"Bearer {token}"}
    db_session.add(
        BrainRun(
            id="cbi-1", kind="nightly", as_of=RUN_AT, book="paper", live=True, started_at=RUN_AT,
            finished_at=RUN_AT, status="done", banner_mode="NO_NEW_TRADES", banner_headline=TYPED,
        )
    )  # fmt: skip
    db_session.flush()
    return out


@pytest.mark.parametrize("reader", ["owner", "alice", "tester"])
@pytest.mark.parametrize("warmer", ["owner", "bob", "tester"])
def test_who_warmed_the_market_cache_never_changes_what_a_reader_sees(client, readers, warmer, reader):
    url = f"{API}/brain/runs/cbi-1/market"
    cold = client.get(url, headers=readers[reader])
    assert cold.status_code == 200, cold.text
    market_context._CACHE.clear()

    assert client.get(url, headers=readers[warmer]).status_code == 200
    assert market_context._CACHE, "the cache was not warmed, so this test would prove nothing"
    warm = client.get(url, headers=readers[reader])

    assert warm.json() == cold.json()
    assert (warm.json()["reason"] == TYPED) is (reader == "owner")
    assert TYPED not in str(market_context._CACHE), "the owner's typed text must not sit in a shared cache"


@pytest.mark.parametrize("plans_on", [True, False])
@pytest.mark.parametrize("reader", ["alice", "free", "tester"])
def test_a_warm_learning_report_opens_nothing_for_a_refused_reader(
    client, db_session, readers, reader, plans_on
):
    """Pro members may read it, free members never, a tester only while plans are off (#335 access table)."""
    set_plans_enabled(db_session, plans_on)
    url = f"{API}/brain/learning"
    cold = client.get(url, headers=readers[reader])
    brain_api._LEARNING_CACHE.clear()
    owner = client.get(url, headers=readers["owner"])
    assert owner.status_code == 200
    assert brain_api._LEARNING_CACHE, "the cache was not warmed, so this test would prove nothing"
    warm = client.get(url, headers=readers[reader])

    allowed = reader == "alice" or (reader == "tester" and not plans_on)
    assert warm.status_code == cold.status_code == (200 if allowed else 403)
    assert warm.json() == cold.json()
    if allowed:
        assert warm.json() == owner.json()
