# ruff: noqa: E501, F811  (long plain-English lines; `world` is a fixture taken from another test file)
"""A service key reads only what it was given (the three scopes in services/service_keys.py).

- A part the owner switched off is off for every key, whether or not the request names the book.
- A key is refused on the personal pages its rules forbid.
- A read-only key never causes a record to be written, and never counts as the owner.

The signed-in owner and the owner's shared key keep what they had. Made-up data, real HTTP routes.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, time, timedelta

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import IST, last_closed_trading_day
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.market import Candle, Quote
from swing_trade_ml.db.models.session import BrokerSession
from swing_trade_ml.db.models.trading import Order, PortfolioSnapshot, Signal
from swing_trade_ml.main import app
from swing_trade_ml.services import beginner_views, capabilities, service_keys
from swing_trade_ml.services.brain_observatory.db import get_readonly_db
from swing_trade_ml.services.plans import set_plans_enabled
from swing_trade_ml.strategies import brain as brain_strategy
from swing_trade_ml.workers import heartbeat
from test_permissions_review import _routes
from test_v3_e06_brain_score_privacy import _login, _reads, _signal, _strategy, world  # noqa: F401

API = "/api/v1"
SHARED_KEY = {"X-API-Key": "test-api-key"}
POSITIONS, TRADES = "results.bot_positions", "results.bot_trades"
SCOPES = service_keys.SCOPES
WRITES = re.compile(r"\s*(?:INSERT INTO|UPDATE|DELETE FROM)\s+(\S+)", re.I)

# page -> the parts that, when switched off, close it for every key
PAGES = {
    "/portfolio/positions/detailed": {POSITIONS},
    "/portfolio/summary": {POSITIONS, TRADES},  # also the closed trades' profit, best and worst
    "/portfolio/positions": {POSITIONS, TRADES},  # open_only=false lists the closed ones
    "/portfolio/health": {POSITIONS},
    "/portfolio/equity-curve": {POSITIONS, TRADES},
    "/portfolio/trades": {TRADES},
    "/portfolio/paper-report": {TRADES},
    "/portfolio/paper-report.csv": {TRADES},
    "/orders": {POSITIONS, TRADES},
    "/orders/1": {POSITIONS, TRADES},
    "/beginner/evidence": {POSITIONS, TRADES},
    "/beginner/insights": {POSITIONS, TRADES},
    "/beginner/events?scope=held": {POSITIONS},
    "/strategies/performance": {POSITIONS, TRADES},
    "/brain/track/PVHELD": {POSITIONS},
    "/signals": {POSITIONS, TRADES},  # each row says whether the bot bought or sold on it
    "/signals/latest": {POSITIONS, TRADES},
    "/signals/track-record": {POSITIONS, TRADES},
    "/strategies/1/signals": {POSITIONS, TRADES},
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
HELD_LINE = "Moves closely with PVHELD, which you already hold (60-day correlation 0.90)."
SCAN = {
    "executed": 1,
    "blocked": [{"rule": "ALREADY_OPEN", "count": 1, "reason": "You already hold PVHELD."}],
    "skipped_stale": ["pv_v1/PVHELD: old price. Held: only a model exit is allowed."],
    "skipped_stale_count": 1,
}
# What gives a traded stock away on a page that may name the stock for another reason.
GIVEN_AWAY = re.compile(r'practice portfolio holds|already hold|"(?:was_)?executed":\s*true')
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


def _traded(db, w) -> None:
    """What the bot's trading leaves on other pages: bought and sold signals, a failed order, a Brain reason."""
    v1 = _strategy(db, "pv_v1", "ml_swing")
    for symbol, kind in (("PVHELD", "BUY"), ("PVSOLD", "EXIT")):
        _signal(db, v1, w.inst[symbol], w.idea, kind)
    for signal in db.scalars(select(Signal).where(Signal.strategy_id == v1.id)):
        signal.was_executed, signal.features, signal.generated_at = True, {}, datetime.now(UTC)
    db.add(
        Order(
            strategy_id=v1.id, instrument_id=w.inst["PVHELD"].id, mode="paper", transaction_type="SELL", quantity=1,
            status="REJECTED", status_message="No holding in PVHELD", placed_at=datetime.now(UTC),
        )
    )  # fmt: skip
    for d in db.scalars(select(BrainDecision).where(BrainDecision.symbol == "PVIDEA")):
        d.reasons = [HELD_LINE, *d.reasons]
    db.commit()


@pytest.fixture(autouse=True)
def read_only_pages(client, db_session):
    """Some pages read with a second, read-only session. Here too, or they would not see this test's data."""

    def second_session():
        with Session(bind=db_session.connection(), expire_on_commit=False) as s:
            yield s

    app.dependency_overrides[get_readonly_db] = second_session
    yield
    app.dependency_overrides.pop(get_readonly_db, None)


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


@pytest.mark.parametrize("off", [POSITIONS, TRADES])
def test_no_page_gives_a_traded_stock_away_to_a_key_when_a_part_is_off(
    client, db_session, world, monkeypatch, off
):
    """Every GET route. Pages about a stock or the Brain's ideas may name it, never as held, bought or sold."""
    monkeypatch.setattr(heartbeat, "read_last_scan", lambda: SCAN)
    monkeypatch.setattr(beginner_views, "_run_is_current", lambda *_: True)  # whatever the day and hour
    _traded(db_session, world)
    about_the_stock = (
        "/instruments", "/brain/", "/beginner/stock/", "/compare", "/ml/", "/signals", "/company",
        "/ops/digest",  # lists the day's ideas; its trading lists have a test of their own
    )  # fmt: skip
    extra = [
        "/beginner/stock/PVIDEA",
        f"/strategies/{world.brain.id}/signals",
        "/portfolio/positions?open_only=false",
    ]
    keys = {scope: _key(db_session, scope) for scope in SCOPES}

    def sweep(asked: list[tuple[str, str]]) -> dict[str, set[str]]:
        found = {"named": set(), "given away": set()}
        for scope, url in asked:
            answer = client.get(API + url, headers=keys[scope])
            if answer.status_code != 200:
                continue
            if GIVEN_AWAY.search(answer.text):
                found["given away"].add(f"{scope} {url}")
            if not url.startswith(about_the_stock) and re.search("PVHELD|PVSOLD", answer.text):
                found["named"].add(url.split("?")[0])
        return found

    carry_it = [("read_status", "/status"), ("read_ops", "/ops/digest")] + [
        ("read_all", url)
        for url in (
            "/signals", "/signals/latest", "/signals/track-record", "/brain/why/PVIDEA", "/brain/runs/pv-now",
            "/brain/changes", "/beginner/stock/PVIDEA",
        )
    ]  # fmt: skip
    assert sweep(carry_it)["given away"] == {f"{scope} {url}" for scope, url in carry_it}  # the control
    _switch_off(db_session, off)
    after = sweep([(scope, url) for scope in SCOPES for url in [*_reads(world), *extra]])
    assert after["given away"] == set()
    if off == POSITIONS:
        assert after["named"] == set()
    else:  # the pages that list only what is open stay
        assert after["named"] <= {
            "/portfolio/positions/detailed", "/portfolio/health", "/beginner/events",
        }  # fmt: skip


@pytest.mark.parametrize("who", ["owner", "shared key", "member"])
def test_people_keep_the_reasons_when_a_part_is_off(client, db_session, world, who):
    _traded(db_session, world)
    service = _key(db_session, "read_all")
    headers = SHARED_KEY
    if who != "shared key":
        headers = _login(db_session, "limit-reasons", who, **({"plan": "pro"} if who == "member" else {}))[1]
    url = f"{API}/brain/runs/pv-now"
    before = client.get(url, headers=headers)
    assert "Moves closely with PVHELD" in before.text
    _switch_off(db_session, POSITIONS, TRADES)
    assert "Moves closely with PVHELD" not in client.get(url, headers=service).text
    assert client.get(url, headers=headers).json() == before.json()


# ── the real account ─────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("page", ["/portfolio/summary", "/portfolio/positions", "/portfolio/equity-curve"])
def test_a_key_reads_the_practice_account_only(client, db_session, world, page):
    db_session.add(
        PortfolioSnapshot(
            mode="live", ts=datetime.now(UTC), cash=987654.0, holdings_value=1.0, total_value=987655.0
        )
    )
    key = _key(db_session, "read_all")
    for asked in (
        "mode=live",
        "mode=LIVE",
        "mode=paper&mode=live",
        "mode=live&mode=paper",
        "book=tester&mode=live",
    ):
        answer = client.get(f"{API}{page}?{asked}", headers=key)
        assert answer.status_code == 403 and "987654" not in answer.text, asked
    assert client.get(f"{API}{page}?mode=paper", headers=key).status_code == 200
    if page == "/portfolio/equity-curve":  # the owner's shared key keeps it
        assert "987654" in client.get(f"{API}{page}?mode=live", headers=SHARED_KEY).text


def test_a_key_does_not_read_a_private_strategy(client, db_session, world):
    private = _strategy(db_session, "pv_private", "manual")
    private.owner_private, private.symbols = True, ["PVPRIVATE"]
    _signal(db_session, private, world.inst["PVOTHER"], world.idea)
    db_session.scalars(select(Signal).where(Signal.strategy_id == private.id)).one().features = {}
    key = _key(db_session, "read_all")
    for page in ("/strategies", "/strategies/performance"):
        theirs, mine = (client.get(API + page, headers=h).text for h in (key, SHARED_KEY))
        assert "pv_private" in mine and "pv_brain" in theirs
        assert "pv_private" not in theirs and "PVPRIVATE" not in theirs, page
    for page in (f"/strategies/{private.id}", f"/strategies/{private.id}/signals"):
        assert client.get(API + page, headers=key).status_code == 404, page
        assert client.get(API + page, headers=SHARED_KEY).status_code == 200, page
    for page in ("/signals", "/signals/latest", "/signals/track-record"):
        assert "PVOTHER" in client.get(API + page, headers=SHARED_KEY).text, page
        assert "PVOTHER" not in client.get(API + page, headers=key).text, page
    assert client.get(f"{API}/strategies/{world.brain.id}", headers=key).status_code == 200


def test_with_nothing_switched_off_a_key_reads_what_it_read(client, db_session, world):
    key = _key(db_session, "read_all")
    for page in PAGES:
        for url in (page, _with(page, book="bot")):
            if url.startswith("/brain/track/") and url != page:
                continue  # the Brain's pages name their books differently ("paper")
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
def test_the_digest_names_no_traded_stock_to_a_key_when_a_part_is_off(
    client, db_session, world, monkeypatch, scope, off
):
    monkeypatch.setattr(heartbeat, "read_last_scan", lambda: SCAN)
    _traded(db_session, world)
    key = _key(db_session, scope)
    _switch_off(db_session, *off)
    key_digest, own_digest = (client.get(f"{API}/ops/digest", headers=h).json() for h in (key, SHARED_KEY))
    bought = [b for b in own_digest["v1_scan"]["top_buy_signals"] if b["executed"]]
    assert [b["symbol"] for b in bought] == ["PVHELD"]
    told = {b["executed"] for b in key_digest["v1_scan"]["top_buy_signals"]}
    assert told == ({None} if off else {True, False} & told)
    # With one idea in the day, any count of what was done with the ideas would say which stock was bought.
    assert own_digest["v1_scan"]["executed_today"] == 2
    assert key_digest["v1_scan"]["executed_today"] == (None if off else 2)
    assert own_digest["v1_scan"]["last_scan_result"]["executed"] == 1
    last = key_digest["v1_scan"]["last_scan_result"]
    assert (last["executed"], last["blocked"] is None) == ((None, True) if off else (1, False))
    assert (last["skipped_stale"] is None) is bool(off)
    assert key_digest["v1_scan"]["signals_today"] == own_digest["v1_scan"]["signals_today"]
    theirs, mine = key_digest["trading_paper"], own_digest["trading_paper"]
    assert mine["orders_failed"][0]["message"] == "No holding in PVHELD"
    assert [c["symbol"] for c in mine["positions_closed_today"]] == ["PVSOLD"]
    if not off:
        assert theirs == mine and key_digest["risk"] == own_digest["risk"]
        return
    assert theirs == {**dict.fromkeys(mine), "trading_mode": mine["trading_mode"]}
    money = {"portfolio_value", "cash"}
    assert all(own_digest["risk"][k] is not None and key_digest["risk"][k] is None for k in money)
    assert {k: v for k, v in key_digest["risk"].items() if k not in money} == {
        k: v for k, v in own_digest["risk"].items() if k not in money
    }


@pytest.mark.parametrize("off", [(), (POSITIONS,), (TRADES,)])
def test_the_status_page_counts_no_trades_to_a_key_when_a_part_is_off(
    client, db_session, world, monkeypatch, off
):
    monkeypatch.setattr(heartbeat, "read_last_scan", lambda: SCAN)
    _traded(db_session, world)
    key = _key(db_session, "read_all")
    _switch_off(db_session, *off)
    theirs, mine = (client.get(f"{API}/status", headers=h).json() for h in (key, SHARED_KEY))
    assert mine["open_positions"] and mine["last_scan_result"]["executed"] == 1
    if not off:
        assert theirs["open_positions"] == mine["open_positions"]
        assert theirs["last_scan_result"]["executed"] == 1
        return
    assert theirs["open_positions"] is None and theirs["open_positions_by_book"] == {}
    assert theirs["last_scan_result"] == {
        "executed": None, "blocked": None, "skipped_stale": None, "skipped_stale_count": 1,
    }  # fmt: skip


@pytest.mark.parametrize("kind", ["intraday", "nightly"])
def test_a_run_about_the_holdings_only_names_no_late_stock_to_a_key_when_a_part_is_off(
    client, db_session, world, kind
):
    """An intraday run looks at the holdings alone, so a stock it lists as late on prices is a holding."""
    run = db_session.get(BrainRun, "pv-now")
    run.kind, run.quality = kind, {"overall": None, "stale": ["PVHELD"]}
    key = _key(db_session, "read_all")
    url = f"{API}/brain/runs/pv-now"
    assert client.get(url, headers=key).json()["quality"]["stale"] == ["PVHELD"]
    _switch_off(db_session, TRADES)
    hidden = None if kind == "intraday" else ["PVHELD"]
    assert client.get(url, headers=key).json()["quality"] == {"overall": None, "stale": hidden}
    assert client.get(url, headers=SHARED_KEY).json()["quality"]["stale"] == ["PVHELD"]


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
    expired = BrokerSession(
        broker="zerodha", access_token="x", is_active=True, expires_at=datetime.now(UTC) - timedelta(hours=1)
    )
    db_session.add(expired)
    db_session.commit()

    def spy(_conn, _cursor, statement, *_):
        if (m := WRITES.match(statement)) and m[1] != "service_keys":  # the key's own "last used" time
            seen.append(m[1])

    found = {}
    event.listen(Engine, "before_cursor_execute", spy)
    try:
        for url in [*_reads(world), "/brain/why/PVHELD", "/brain/why/PVOTHER?book=live"]:
            if url == "/ready":  # public: it answers without any key, and tidies the broker session as before
                continue
            seen.clear()
            client.get(API + url, headers=key)
            if seen:
                found[url] = sorted(set(seen))
    finally:
        event.remove(Engine, "before_cursor_execute", spy)
    assert found == {} and expired.is_active


@pytest.mark.parametrize(
    "hours, active, connected", [(5, True, True), (-1, True, False), (5, False, False), (None, True, True)]
)
def test_status_tells_a_key_whether_the_broker_is_connected(client, db_session, hours, active, connected):
    db_session.query(BrokerSession).update({"is_active": False})
    until = None if hours is None else datetime.now(UTC) + timedelta(hours=hours)
    db_session.add(BrokerSession(broker="zerodha", access_token="x", is_active=active, expires_at=until))
    key = _key(db_session, "read_status")
    assert client.get(f"{API}/status", headers=key).json()["broker_authenticated"] is connected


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


# ── found by the security re-check ───────────────────────────────────────────────────────────────────────


def test_a_key_gets_stored_prices_and_never_calls_the_broker(client, db_session, world, monkeypatch):
    """A broker call can sign in again when its session was ended, and that stores a new one."""
    from swing_trade_ml.brokers import kite_broker

    asked = []
    monkeypatch.setattr(type(kite_broker), "is_authenticated", property(lambda _self: True))
    monkeypatch.setattr(
        kite_broker, "get_ltp", lambda keys, _db: asked.append(keys) or dict.fromkeys(keys, 1.0)
    )
    idea, other, held = (world.inst[s] for s in ("PVIDEA", "PVOTHER", "PVHELD"))
    at = datetime.now(UTC)
    last_bar = datetime.combine(last_closed_trading_day(at), time(0, 0), tzinfo=IST)
    bar = {"interval": "day", "open": 1, "high": 1, "low": 1, "volume": 1}
    for table in (Candle, Quote):
        db_session.query(table).filter(table.instrument_id.in_([idea.id, other.id, held.id])).delete()
    db_session.add_all(
        [
            Quote(instrument_id=idea.id, last_price=123.5, ts=at),
            Candle(instrument_id=idea.id, ts=at - timedelta(days=2), close=120.0, **bar),
            Candle(instrument_id=other.id, ts=last_bar - timedelta(days=1), close=70.0, **bar),
            Candle(instrument_id=other.id, ts=last_bar, close=71.0, **bar),
            # an old quote loses to a later close, but not to a bar of a day that has not closed yet
            Quote(instrument_id=held.id, last_price=100.0, ts=last_bar - timedelta(days=3)),
            Candle(instrument_id=held.id, ts=last_bar, close=110.0, **bar),
            Candle(instrument_id=held.id, ts=last_bar + timedelta(days=7), close=999.0, **bar),
        ]
    )
    url = f"{API}/market-data/ltp?symbols=NSE:PVIDEA,nse:pvother,NSE:PVHELD,NSE:NOSUCH"
    stored = client.get(url, headers=_key(db_session, "read_all"))
    assert stored.json() == {"NSE:PVIDEA": 123.5, "NSE:PVOTHER": 71.0, "NSE:PVHELD": 110.0}
    assert asked == []
    assert client.get(url, headers=SHARED_KEY).json()["NSE:PVIDEA"] == 1.0 and asked


@pytest.mark.parametrize("read_at, price", [(time(15, 40), 100.0), (time(15, 50), 110.0)])
def test_a_price_of_the_last_15_minutes_wins_over_the_close(db_session, world, read_at, price):
    """The paper broker's rule: just after the close, a quote from 15:29 is still the current price."""
    from swing_trade_ml.api.v1.endpoints.market_data import _stored_prices

    day = date(2026, 9, 24)  # a Thursday
    stock = world.inst["PVOTHER"].id
    for table in (Candle, Quote):
        db_session.query(table).filter(table.instrument_id == stock).delete()
    midnight = datetime.combine(day, time(0, 0), tzinfo=IST)
    db_session.add(Quote(instrument_id=stock, last_price=100.0, ts=midnight + timedelta(hours=15, minutes=29)))
    bar = {"interval": "day", "open": 1, "high": 1, "low": 1, "volume": 1}
    db_session.add(Candle(instrument_id=stock, ts=midnight, close=110.0, **bar))
    db_session.flush()
    now = datetime.combine(day, read_at, tzinfo=IST)
    assert _stored_prices(["NSE:PVOTHER"], db_session, now) == {"NSE:PVOTHER": price}


def test_a_key_reads_no_results_of_a_private_strategy(client, db_session, world):
    private = _strategy(db_session, "pv_private", "ml_swing")
    private.owner_private = True
    shared = _strategy(db_session, "pv_shared", "ml_swing")
    for strategy in (private, shared):
        _signal(db_session, strategy, world.inst["PVOTHER"], world.idea)
        signal = db_session.scalars(select(Signal).where(Signal.strategy_id == strategy.id)).one()
        signal.features, signal.outcome, signal.outcome_pct = {}, "TARGET_HIT", 0.05
        signal.mode = "live" if strategy is private else "paper"
    key = _key(db_session, "read_all")

    def scored(headers, query):
        return client.get(f"{API}/ml/calibration?{query}", headers=headers).json()["total_scored"]

    for query in (f"strategy_id={private.id}&mode=live", "mode=live"):
        assert scored(SHARED_KEY, query) >= 1 and scored(key, query) == 0, query
    assert scored(key, f"strategy_id={shared.id}") == 1


@pytest.mark.parametrize("scope", ["read_status", "read_all"])
def test_the_daily_check_names_no_holding_to_a_key_when_a_part_is_off(client, db_session, world, scope):
    from swing_trade_ml.db.models.brain import BrainDailyCheck
    from swing_trade_ml.services.brain_daily_check import check_decision_stability

    flips = [
        {"symbol": "PVHELD", "from": "HOLD", "to": "EXIT", "move": 0.01},
        {"symbol": "PVSOLD", "from": "EXIT", "to": "HOLD", "move": 0.0},
        {"symbol": "PVIDEA", "from": "TRADE", "to": "AVOID", "move": 0.0},
    ]
    stability = {"since_run": "x", "compared": 9, "changed": 4, "flips": flips, "normal_max": None}
    row = db_session.scalars(select(BrainDailyCheck).order_by(BrainDailyCheck.day.desc())).first()
    row.run = {**row.run, "stability": stability}
    row.checks = [*row.checks, check_decision_stability(stability)]
    key = _key(db_session, scope)
    pages = ["/brain/daily-checks/latest"] + (["/brain/daily-checks"] if scope == "read_all" else [])
    for page in pages:
        assert "PVHELD" in client.get(API + page, headers=key).text  # the control
    mine = {page: client.get(API + page, headers=SHARED_KEY).json() for page in pages}
    _switch_off(db_session, TRADES)
    for page in pages:
        answer = client.get(API + page, headers=key)
        assert answer.status_code == 200 and not re.search("PVHELD|PVSOLD", answer.text), page
        latest = answer.json() if isinstance(answer.json(), dict) else answer.json()[0]
        assert latest["run"]["stability"]["flips"] == flips[2:]
        check = next(c for c in latest["checks"] if c["name"] == "Decision flips")
        assert check["ok"] and "9 stocks" in check["detail"]
        assert client.get(API + page, headers=SHARED_KEY).json() == mine[page]
