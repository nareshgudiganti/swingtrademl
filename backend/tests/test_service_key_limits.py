# ruff: noqa: E501, F811  (long plain-English lines; `world` is a fixture taken from another test file)
"""A service key reads only what it was given (the three scopes in services/service_keys.py).

- A part the owner switched off is off for every key, whether or not the request names the book.
- A key is refused on the personal pages its rules forbid.
- A read-only key never causes a record to be written, and never counts as the owner.

The signed-in owner and the owner's shared key keep what they had. Made-up data, real HTTP routes.
"""

from __future__ import annotations

import re

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.engine import Engine

from swing_trade_ml.core.config import settings
from swing_trade_ml.db.models.brain import BrainRun
from swing_trade_ml.services import capabilities, service_keys
from swing_trade_ml.services.plans import set_plans_enabled
from swing_trade_ml.strategies import brain as brain_strategy
from test_permissions_review import _routes
from test_v3_e06_brain_score_privacy import _login, _reads, world  # noqa: F401

API = "/api/v1"
SHARED_KEY = {"X-API-Key": "test-api-key"}
POSITIONS, TRADES = "results.bot_positions", "results.bot_trades"
SCOPES = service_keys.SCOPES
WRITES = re.compile(r"\s*(?:INSERT INTO|UPDATE|DELETE FROM)\s+(\S+)", re.I)

# page -> the parts that, when switched off, close it for every key
PAGES = {
    "/portfolio/positions/detailed": {POSITIONS},
    "/portfolio/summary": {POSITIONS},
    "/portfolio/positions": {POSITIONS},
    "/portfolio/health": {POSITIONS},
    "/portfolio/equity-curve": {POSITIONS},
    "/portfolio/trades": {TRADES},
    "/portfolio/paper-report": {TRADES},
    "/portfolio/paper-report.csv": {TRADES},
    "/orders": {POSITIONS, TRADES},
    "/orders/1": {POSITIONS, TRADES},
    "/beginner/evidence": {POSITIONS, TRADES},
    "/beginner/insights": {POSITIONS, TRADES},
    "/beginner/events?scope=held": {POSITIONS},
    "/strategies/performance": {POSITIONS, TRADES},
}
TAKES_A_BOOK = {
    "/portfolio/positions/detailed", "/portfolio/summary", "/portfolio/health", "/portfolio/trades",
    "/portfolio/paper-report", "/portfolio/paper-report.csv",
}  # fmt: skip
# The checks that run today with a key (.github/workflows, infra/deploy/smoke.py, docs/DEPLOY.md).
HEALTH_CHECKS = {
    "read_status": sorted(service_keys.READ_STATUS_PATHS),
    "read_ops": ["/ops/digest", "/ops/data-freshness"],
    "read_all": [*sorted(service_keys.READ_STATUS_PATHS), "/ops/digest"],
}
# Answer any signed-in caller or anyone at all, and hold nothing personal.
OPEN_TO_ALL = {"/health", "/ready", "/auth/options", "/config/trading-rules"}


def _key(db, scope: str) -> dict[str, str]:
    _, raw = service_keys.create_key(db, name=f"limit-{scope}", scope=scope, created_by="test")
    db.commit()
    return {"X-API-Key": raw}


def _switch_off(db, *parts: str) -> None:
    for part in parts:
        capabilities.set_override(db, part, "off", "test", actor=None, actor_label="test")
    db.commit()


def _with(page: str, **query: str) -> str:
    return page + ("&" if "?" in page else "?") + "&".join(f"{k}={v}" for k, v in query.items())


@pytest.fixture(autouse=True)
def brain_on(monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)


# ── a switched-off part ──────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("off", [POSITIONS, TRADES])
def test_a_switched_off_part_is_off_for_a_key_however_it_is_asked(client, db_session, world, off):
    key = _key(db_session, "read_all")
    _switch_off(db_session, off)
    for page, parts in PAGES.items():
        asked = [page, _with(page, book="bot"), _with(page, book="all"), _with(page, book="BOT")]
        asked += [_with(page, book="tester") + "&book=bot", _with(page, book="bot") + "&book=tester"]
        if page not in TAKES_A_BOOK:
            asked.append(_with(page, book="tester"))  # the page ignores it, so it opens nothing
        if off in parts:
            for url in asked:
                answer = client.get(API + url, headers=key)
                assert (answer.status_code, answer.json()["detail"]) == (
                    403,
                    "This part of the app is switched off.",
                ), url
        else:
            assert client.get(API + page, headers=key).status_code in (200, 404), page


def test_the_testing_book_is_not_switched_off_with_the_bots(client, db_session, world):
    key = _key(db_session, "read_all")
    pages = [_with(p, book="tester") for p in sorted(TAKES_A_BOOK)] + ["/beginner/events?scope=watchlist"]
    before = {p: client.get(API + p, headers=key).status_code for p in pages}
    _switch_off(db_session, POSITIONS, TRADES)
    assert {p: client.get(API + p, headers=key).status_code for p in pages} == before
    assert set(before.values()) == {200}


def test_no_page_names_a_held_stock_as_held_to_a_key_when_the_parts_are_off(client, db_session, world):
    """Every GET route: the only pages that still name these two stocks are about the stock or the Brain's ideas."""
    _switch_off(db_session, POSITIONS, TRADES)
    about_the_stock = (
        "/instruments",
        "/brain/",
        "/beginner/stock/",
        "/compare",
        "/ml/",
        "/signals",
        "/company",
    )
    for scope in SCOPES:
        key = _key(db_session, scope)
        for url in _reads(world):
            if url.startswith(about_the_stock):
                continue
            answer = client.get(API + url, headers=key)
            if answer.status_code == 200:
                assert "PVHELD" not in answer.text and "PVSOLD" not in answer.text, f"{scope} {url}"


def test_with_nothing_switched_off_a_key_reads_what_it_read(client, db_session, world):
    key = _key(db_session, "read_all")
    for page in PAGES:
        for url in (page, _with(page, book="bot")):
            expected = 404 if page == "/orders/1" else 200
            assert client.get(API + url, headers=key).status_code == expected, url
    assert "PVHELD" in client.get(f"{API}/portfolio/positions/detailed", headers=key).text


@pytest.mark.parametrize("who", ["owner", "shared key"])
def test_the_owner_keeps_the_pages_as_before(client, db_session, world, who):
    headers = SHARED_KEY if who == "shared key" else _login(db_session, "limit-owner", "owner")[1]
    _switch_off(db_session, POSITIONS, TRADES)
    for page in PAGES:
        assert client.get(API + page, headers=headers).status_code == (404 if page == "/orders/1" else 200), (
            page
        )
    for page in ("/portfolio/summary", "/portfolio/trades"):
        assert client.get(f"{API}{page}?book=bot", headers=headers).status_code == 403


@pytest.mark.parametrize("scope", ["read_ops", "read_all"])
@pytest.mark.parametrize("off", [(), (POSITIONS,), (TRADES,), (POSITIONS, TRADES)])
def test_the_digest_names_no_traded_stock_to_a_key_when_a_part_is_off(client, db_session, world, scope, off):
    key = _key(db_session, scope)
    _switch_off(db_session, *off)
    theirs = client.get(f"{API}/ops/digest", headers=key).json()["trading_paper"]
    mine = client.get(f"{API}/ops/digest", headers=SHARED_KEY).json()["trading_paper"]
    assert [c["symbol"] for c in mine["positions_closed_today"]] == ["PVSOLD"]
    if not off:
        assert theirs == mine
        return
    lists = ("orders_failed", "positions_opened_today", "positions_closed_today")
    assert "PV" not in str({k: theirs[k] for k in lists})
    assert {k: len(theirs[k]) for k in lists} == {k: len(mine[k]) for k in lists}
    assert {k: v for k, v in theirs.items() if k not in lists} == {
        k: v for k, v in mine.items() if k not in lists
    }


# ── personal pages, and every other page the scope does not name ─────────────────────────────────────────


@pytest.mark.parametrize("scope", SCOPES)
def test_a_key_gets_only_the_pages_its_scope_names(client, db_session, world, scope):
    key = _key(db_session, scope)
    answered = set()
    for url in _reads(world):
        path = url.split("?")[0]
        if path in OPEN_TO_ALL or path.startswith("/auth/google") or path.startswith("/auth/kite"):
            continue  # signing in: nobody has a credential yet
        status = client.get(API + url, headers=key).status_code
        if not service_keys.scope_allows(scope, "GET", path):
            assert status in (401, 403, 404), f"{url}: {status}"
        elif status == 200:
            answered.add(path)
    assert answered >= set(HEALTH_CHECKS[scope]), "a page the health checks use stopped answering"


@pytest.mark.parametrize("page", ["/me/capabilities", "/me/plan"])
def test_the_personal_pages_answer_people_and_the_shared_key_only(client, db_session, page):
    for scope in SCOPES:
        assert client.get(API + page, headers=_key(db_session, scope)).status_code == 403
    for name, role in (("limit-o", "owner"), ("limit-t", "tester"), ("limit-m", "member")):
        assert client.get(API + page, headers=_login(db_session, name, role)[1]).status_code == 200
    assert client.get(API + page, headers=SHARED_KEY).status_code == 200


# ── read-only means read-only ────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("scope", SCOPES)
def test_no_page_writes_anything_for_a_key(client, db_session, world, scope):
    key, seen = _key(db_session, scope), []

    def spy(_conn, _cursor, statement, *_):
        if (m := WRITES.match(statement)) and m[1] != "service_keys":  # the key's own "last used" time
            seen.append(m[1])

    found = {}
    event.listen(Engine, "before_cursor_execute", spy)
    try:
        for url in [*_reads(world), "/brain/why/PVHELD", "/brain/why/PVOTHER?book=live"]:
            seen.clear()
            client.get(API + url, headers=key)
            if seen:
                found[url] = sorted(set(seen))
    finally:
        event.remove(Engine, "before_cursor_execute", spy)
    assert found == {}


@pytest.mark.parametrize("plans", [True, False])
@pytest.mark.parametrize("scope", SCOPES)
def test_a_key_can_change_nothing_and_is_never_the_owner(client, db_session, world, scope, plans):
    from swing_trade_ml.api.deps import Principal, plan_access_for

    set_plans_enabled(db_session, plans)
    key = _key(db_session, scope)
    who = Principal(user=None, service_scope=scope, service_name="x")
    assert not (who.is_owner or who.is_tester or who.can_see_real_account or who.via_api_key)
    assert not plan_access_for(db_session, who, "pro").unrestricted
    wrote = []

    def spy(_conn, _cursor, statement, *_):
        if (m := WRITES.match(statement)) and m[1] != "service_keys":
            wrote.append(m[1])

    tried = 0
    event.listen(Engine, "before_cursor_execute", spy)
    try:
        for method, path in _routes():
            # Signing in, sign-up links, invites and the payment provider's call have no credential by design.
            if method == "GET" or path.startswith(("/auth", "/account", "/invites", "/billing/webhook")):
                continue
            url = API + re.sub(r"\{[^}]+\}", "1", path)
            status = client.request(method, url, headers=key, json={}).status_code
            assert status in (401, 403, 404), f"{method} {path}: {status}"
            tried += 1
    finally:
        event.remove(Engine, "before_cursor_execute", spy)
    assert tried > 50 and not wrote


def _why(client, headers, symbol="PVOTHER", **query):
    answer = client.get(f"{API}/brain/why/{symbol}", headers=headers, params=query)
    assert answer.status_code == 200, answer.text
    return answer.json()


def _runs(db) -> int:
    db.expire_all()
    return db.scalar(select(func.count()).select_from(BrainRun))


def test_why_gives_a_key_the_stored_night_and_runs_nothing(client, db_session, world, monkeypatch):
    key, night = _key(db_session, "read_all"), db_session.get(BrainRun, "pv-now")
    monkeypatch.setattr(
        brain_strategy, "today_ist", lambda: night.as_of.astimezone(brain_strategy.IST).date()
    )
    before = _runs(db_session)
    body = _why(client, key)
    assert body["run_id"] == "pv-now" and body["decision"]["word"] == "WAIT" and body["trace"] == []
    assert _why(client, key, "PVHELD")["decision"] is None  # a holding stays the owner's
    assert _why(client, key, "NOSUCHSTOCK")["decision"] is None
    assert _runs(db_session) == before


def test_why_says_so_when_there_is_no_stored_night(client, db_session, world, monkeypatch):
    from datetime import date

    monkeypatch.setattr(brain_strategy, "today_ist", lambda: date(2026, 1, 5))
    body = _why(client, _key(db_session, "read_all"))
    assert body["run_id"] is None and body["decision"] is None
    assert body["note"] == "There is no stored brain run for 2026-01-05."


def test_why_still_reuses_a_recent_answer_for_a_key_and_runs_for_the_owner(client, db_session, world):
    key = _key(db_session, "read_all")
    assert _why(client, key, "PVIDEA")["run_id"] == "pv-why"  # made a moment ago, for this stock
    before = _runs(db_session)
    mine = _why(client, SHARED_KEY)
    assert _runs(db_session) == before + 1
    assert _why(client, key)["run_id"] == mine["run_id"]  # and now the key reads that one
