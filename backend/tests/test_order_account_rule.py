"""Order pages follow the same account rule as the positions pages.

Whoever may see the real account reads every order. Everyone else who gets past the plan check reads practice
orders of their own book only, and an order outside it answers exactly like a number that does not exist.
Everything goes through the real HTTP routes with real credentials, on made-up orders.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from swing_trade_ml.api.v1.endpoints import orders as orders_api
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.security import create_access_token, hash_password
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.session import User
from swing_trade_ml.db.models.trading import Order, Strategy
from swing_trade_ml.services import service_keys
from swing_trade_ml.services.plans import set_plans_enabled

URL = "/api/v1/orders"
SHARED_KEY = {"X-API-Key": "test-api-key"}
NO_LOGIN_HASH = hash_password("not used to sign in")

BOT, TESTER = {"bot practice"}, {"tester"}
# name -> (strategy, mode). `None` is an order whose strategy was deleted: nobody can say whose it is.
ORDERS = {
    "my holdings live": ("real_trading", "live"),
    "my holdings practice": ("real_trading", "paper"),
    "bot live": ("order_rule_bot", "live"),
    "no strategy live": (None, "live"),
    "no strategy practice": (None, "paper"),
    "tester": ("tester_paper", "paper"),
    "bot practice": ("order_rule_bot", "paper"),
}
PRACTICE = {name for name, (_, mode) in ORDERS.items() if mode == "paper"}
LIVE = set(ORDERS) - PRACTICE


def _strategy(db, name: str) -> Strategy:
    found = db.scalar(select(Strategy).where(Strategy.name == name))
    if found is None:
        found = Strategy(name=name, strategy_type="ml_swing")
        db.add(found)
        db.flush()
    return found


def _person(db, name: str, role: str, plan: str = "free") -> dict[str, str]:
    user = User(
        username=name, email=f"{name}@example.com", hashed_password=NO_LOGIN_HASH, auth_provider="local",
        is_active=True, role=role, plan=plan, is_superuser=(role == "owner"),
    )  # fmt: skip
    db.add(user)
    db.flush()
    token = create_access_token(user.username, {"uid": user.id, "tv": user.token_version or 0})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def book(db_session, monkeypatch):
    """Seven made-up orders, newest last in ORDERS, and one of every kind of caller."""
    db = db_session
    monkeypatch.setattr(settings, "REAL_ACCOUNT_USERS", "rule-owner")
    stock = Instrument(instrument_token=993_301, tradingsymbol="ORDRULE", name="Order Rule", exchange="NSE")
    db.add(stock)
    db.flush()
    ids = {}
    start = datetime.now(UTC) - timedelta(minutes=30)
    # The caller's own orders are the OLDEST, so a limit applied before the rule would lose them.
    for age, (name, (strategy, mode)) in enumerate(reversed(ORDERS.items())):
        row = Order(
            strategy_id=_strategy(db, strategy).id if strategy else None, instrument_id=stock.id, mode=mode,
            transaction_type="BUY", quantity=7, status="COMPLETE", broker_order_id=f"RULE-{age}",
            placed_at=start + timedelta(minutes=age),
        )  # fmt: skip
        db.add(row)
        db.flush()
        ids[name] = row.id
    who = {
        "owner": _person(db, "rule-owner", "owner"),
        "other owner": _person(db, "rule-other-owner", "owner"),
        "tester": _person(db, "rule-tester", "tester"),
        "member": _person(db, "rule-member", "member", "pro"),
        "shared key": SHARED_KEY,
    }
    for scope in service_keys.SCOPES:
        _, raw = service_keys.create_key(db, name=f"rule-{scope}", scope=scope, created_by="test")
        who[scope] = {"X-API-Key": raw}
    db.commit()
    return SimpleNamespace(ids=ids, who=who, db=db)


def _by_number(client, book, caller) -> dict[str, int]:
    return {n: client.get(f"{URL}/{i}", headers=book.who[caller]).status_code for n, i in book.ids.items()}


def _listed(client, book, caller, **params) -> list[str]:
    answer = client.get(URL, headers=book.who[caller], params=params)
    assert answer.status_code == 200, answer.text
    names = {i: n for n, i in book.ids.items()}
    return [names[o["id"]] for o in answer.json() if o["id"] in names]


@pytest.fixture(params=["practice", "live"])
def bot_mode(request, monkeypatch):
    """The mode the order list shows. A stand-in object: no trading setting is changed."""
    mode = "paper" if request.param == "practice" else "live"
    monkeypatch.setattr(orders_api, "get_broker", lambda: SimpleNamespace(mode=mode))
    return PRACTICE if mode == "paper" else LIVE


# caller, plans on, the orders they may read (None: refused before the page is reached)
LIMITED = [
    ("read_all", True, BOT),
    ("read_all", False, BOT),
    ("other owner", True, BOT),
    ("other owner", False, BOT),
    ("tester", False, TESTER),
    ("tester", True, None),
    ("member", True, None),
    ("member", False, None),
    ("read_ops", False, None),
    ("read_status", False, None),
]


@pytest.mark.parametrize(("caller", "plans", "allowed"), LIMITED)
def test_one_order_by_its_number(client, book, caller, plans, allowed):
    set_plans_enabled(book.db, plans)
    book.db.commit()
    expected = {n: 403 if allowed is None else 200 if n in allowed else 404 for n in ORDERS}
    assert _by_number(client, book, caller) == expected


@pytest.mark.parametrize(("caller", "plans", "allowed"), LIMITED)
def test_the_order_list(client, book, bot_mode, caller, plans, allowed):
    set_plans_enabled(book.db, plans)
    book.db.commit()
    if allowed is None:
        assert client.get(URL, headers=book.who[caller]).status_code == 403
    else:
        assert set(_listed(client, book, caller)) == allowed & bot_mode


@pytest.mark.parametrize("caller", ["owner", "shared key"])
@pytest.mark.parametrize("plans", [True, False])
def test_the_real_account_owner_reads_every_order_as_before(client, book, bot_mode, caller, plans):
    set_plans_enabled(book.db, plans)
    book.db.commit()
    assert set(_by_number(client, book, caller).values()) == {200}
    assert _listed(client, book, caller) == [n for n in ORDERS if n in bot_mode]  # newest first


def test_a_refused_order_answers_like_one_that_does_not_exist(client, book):
    for caller, name in (("read_all", "my holdings live"), ("other owner", "no strategy practice")):
        refused = client.get(f"{URL}/{book.ids[name]}", headers=book.who[caller])
        missing = client.get(f"{URL}/999999999", headers=book.who[caller])
        assert (refused.status_code, refused.json()) == (missing.status_code, missing.json())
        assert refused.status_code == 404


def test_hidden_orders_do_not_use_up_the_limit_or_the_status_filter(client, book):
    assert _listed(client, book, "read_all", limit=1) == ["bot practice"]
    assert _listed(client, book, "read_all", limit=1, status="complete") == ["bot practice"]
    assert _listed(client, book, "read_all", status="cancelled") == []


@pytest.mark.parametrize("caller", ["tester", "member", *service_keys.SCOPES])
@pytest.mark.parametrize("plans", [True, False])
def test_cancel_and_sync_stay_closed(client, book, caller, plans):
    set_plans_enabled(book.db, plans)
    book.db.commit()
    for path in (f"/{book.ids['bot practice']}/cancel", "/sync"):
        assert client.post(URL + path, headers=book.who[caller]).status_code == 403
    assert book.db.get(Order, book.ids["bot practice"]).status == "COMPLETE"
