"""Groww client: read-only, token + holdings only, token never logged."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

import httpx
import pyotp
import pytest

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.services.groww import client

FAKE_TOKEN = "FAKE-ACCESS-TOKEN-abc123"
SECRET = pyotp.random_base32()


class FakeRedis:
    def __init__(self):
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    def get(self, key):
        return self.store.get(key)

    def set(self, key, value, ex=None):
        self.store[key] = value
        self.ttls[key] = ex

    def setex(self, key, ttl, value):
        self.store[key] = value
        self.ttls[key] = ttl


@pytest.fixture
def fake_redis(monkeypatch):
    r = FakeRedis()
    monkeypatch.setattr(client, "_get_redis", lambda: r)
    monkeypatch.setattr(settings, "GROWW_TOTP_TOKEN", "api-key-xyz")
    monkeypatch.setattr(settings, "GROWW_TOTP_SECRET", SECRET)
    return r


def _install(monkeypatch, handler):
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(client, "_transport", lambda: transport)


def test_only_allowed_paths_requested(monkeypatch, fake_redis):
    seen = []

    def handler(request):
        seen.append(request.url.path)
        if request.url.path == "/v1/token/api/access":
            return httpx.Response(200, json={"token": FAKE_TOKEN})
        return httpx.Response(200, json={"status": "SUCCESS", "payload": {"holdings": [{"isin": "X"}]}})

    _install(monkeypatch, handler)
    assert client.fetch_holdings() == [{"isin": "X"}]
    assert seen and set(seen) <= client.ALLOWED_PATHS


def test_module_has_no_order_surface():
    """Read-only: nothing that places, cancels, modifies or creates. The only order names are the read path
    and its page size (#630)."""
    assert [
        n for n in dir(client) if any(w in n.lower() for w in ("place", "cancel", "modify", "create"))
    ] == []
    assert {n for n in dir(client) if "order" in n.lower()} == {"ORDER_LIST_PATH", "_ORDER_PAGE"}


def test_401_mints_once_then_raises_auth_error(monkeypatch, fake_redis):
    calls = {"token": 0, "holdings": 0}

    def handler(request):
        if request.url.path == "/v1/token/api/access":
            calls["token"] += 1
            return httpx.Response(200, json={"token": FAKE_TOKEN})
        calls["holdings"] += 1
        return httpx.Response(401, json={"status": "FAILURE"})

    _install(monkeypatch, handler)
    with pytest.raises(client.GrowwAuthError):
        client.fetch_holdings()
    assert calls == {"token": 2, "holdings": 2}


def test_token_cached_until_6am_ist(monkeypatch, fake_redis):
    n = {"token": 0}

    def handler(request):
        n["token"] += 1
        return httpx.Response(200, json={"token": FAKE_TOKEN})

    _install(monkeypatch, handler)
    assert client.get_access_token() == FAKE_TOKEN
    assert client.get_access_token() == FAKE_TOKEN
    assert n["token"] == 1
    now = datetime.now(IST)
    target = now.replace(hour=6, minute=0, second=0, microsecond=0)
    if target <= now:
        target = target + timedelta(days=1)
    expected = (target - now).total_seconds()
    (key,) = fake_redis.ttls
    assert key.startswith("groww:access_token:")
    assert abs(fake_redis.ttls[key] - expected) < 5


def test_logs_never_contain_token(monkeypatch, fake_redis, caplog):
    def handler(request):
        if request.url.path == "/v1/token/api/access":
            return httpx.Response(200, json={"token": FAKE_TOKEN})
        return httpx.Response(200, json={"status": "SUCCESS", "payload": {"holdings": []}})

    _install(monkeypatch, handler)
    with caplog.at_level(logging.DEBUG):
        client.fetch_holdings()
    assert FAKE_TOKEN not in caplog.text
    assert "api-key-xyz" not in caplog.text


# --- #388 backend review: only token + holdings, redirects included; no cache shared across credentials ---


def test_a_redirect_is_never_followed_to_another_path(monkeypatch, fake_redis):
    seen = []

    def handler(request):
        seen.append((request.url.host, request.url.path))
        if request.url.path == "/v1/token/api/access":
            return httpx.Response(200, json={"token": FAKE_TOKEN})
        return httpx.Response(302, headers={"Location": "https://api.groww.in/v1/order/create"})

    _install(monkeypatch, handler)
    with pytest.raises(client.GrowwUnavailable):
        client.fetch_holdings()
    assert {path for _, path in seen} <= client.ALLOWED_PATHS


def test_a_redirect_to_another_host_is_never_followed(monkeypatch, fake_redis):
    seen = []

    def handler(request):
        seen.append(request.url.host)
        if request.url.path == "/v1/token/api/access":
            return httpx.Response(200, json={"token": FAKE_TOKEN})
        return httpx.Response(307, headers={"Location": "https://elsewhere.example/v1/holdings/user"})

    _install(monkeypatch, handler)
    with pytest.raises(client.GrowwUnavailable):
        client.fetch_holdings()
    assert set(seen) == {"api.groww.in"}


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/v1/order/create"),
        ("POST", "/v1/order/modify"),
        ("POST", "/v1/order/cancel"),
        ("GET", "/v1/order/create"),
        ("POST", "/v1/order/list"),
        ("DELETE", "/v1/order/trades/GLT123"),
        ("GET", "/v1/order/trades/GLT/123"),
        ("POST", "/v1/holdings/user"),
        ("GET", "/v1/token/api/access"),
    ],
)
def test_send_refuses_anything_but_the_read_calls(monkeypatch, fake_redis, method, path):
    """#630 added the day's order list and one order's fills, GET only. Creating, changing or cancelling an
    order, or any other method on a read path, never reaches the network."""
    reached = []
    _install(monkeypatch, lambda request: reached.append(request) or httpx.Response(200, json={}))
    with pytest.raises(client.GrowwUnavailable):
        client._send(httpx.Request(method, client.BASE_URL + path))
    assert reached == []


def test_fetch_fills_reads_the_order_list_then_each_filled_orders_trades(monkeypatch, fake_redis):
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path, dict(request.url.params)))
        if request.url.path == "/v1/token/api/access":
            return httpx.Response(200, json={"token": FAKE_TOKEN})
        if request.url.path == "/v1/order/list":
            orders = [
                {"groww_order_id": "A1", "filled_quantity": 20, "isin": "INE1", "transaction_type": "SELL"},
                {"groww_order_id": "B2", "filled_quantity": 0},  # open order: no trades asked for
            ]
            return httpx.Response(200, json={"status": "SUCCESS", "payload": {"order_list": orders}})
        trades = [{"groww_trade_id": "A1T1", "quantity": 20, "price": 282.25}]
        return httpx.Response(200, json={"status": "SUCCESS", "payload": {"trade_list": trades}})

    _install(monkeypatch, handler)
    fills = client.fetch_fills()
    order_part = {"isin": "INE1", "product": None, "transaction_type": "SELL"}
    assert fills == [{**order_part, "groww_trade_id": "A1T1", "quantity": 20, "price": 282.25}]
    assert [(m, p) for m, p, _ in seen if p != "/v1/token/api/access"] == [
        ("GET", "/v1/order/list"),
        ("GET", "/v1/order/trades/A1"),
    ]
    assert seen[1][2] == {"segment": "CASH", "page": "0", "page_size": "100"}


def test_send_refuses_another_host_even_on_an_allowed_path(monkeypatch, fake_redis):
    reached = []
    _install(monkeypatch, lambda request: reached.append(request) or httpx.Response(200, json={}))
    with pytest.raises(client.GrowwUnavailable):
        client._send(httpx.Request("GET", "https://elsewhere.example/v1/holdings/user"))
    assert reached == []


def test_a_cached_token_is_never_served_to_other_credentials(monkeypatch, fake_redis):
    """A token minted under one set of credentials (a test's, or an earlier key) must not be reused
    under another, even when both share one Redis."""
    minted = []

    def handler(request):
        minted.append(request.headers["Authorization"])
        return httpx.Response(200, json={"token": f"{FAKE_TOKEN}-{len(minted)}"})

    _install(monkeypatch, handler)
    first = client.get_access_token()
    monkeypatch.setattr(settings, "GROWW_TOTP_TOKEN", "a-different-api-key")
    second = client.get_access_token()
    assert len(minted) == 2 and first != second
    monkeypatch.setattr(settings, "GROWW_TOTP_TOKEN", "api-key-xyz")
    assert client.get_access_token() == first  # its own cached token is still found
    assert len(minted) == 2


def test_the_cache_key_never_contains_the_credentials(monkeypatch, fake_redis):
    _install(monkeypatch, lambda request: httpx.Response(200, json={"token": FAKE_TOKEN}))
    client.get_access_token()
    assert fake_redis.store and all(
        "api-key-xyz" not in key and SECRET not in key for key in fake_redis.store
    )
