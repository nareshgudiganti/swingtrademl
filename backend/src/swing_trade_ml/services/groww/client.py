"""Read-only Groww API client: get an access token, get holdings, get the day's orders and their fills.
Nothing else: creating, changing or cancelling an order is not an allowed path (`_send` refuses it).

Request formats copied from the published `growwapi` 1.5.0 package source
(GrowwAPI.get_access_token / get_holdings_for_user) and Groww's REST docs (order list, trade list,
checked against the owner's account on 2026-12-04: orders placed in the Groww app are listed with their
fills). The token, the TOTP code and response bodies are never logged.
"""

from __future__ import annotations

import hashlib
import logging
import re
import uuid
from datetime import datetime, timedelta

import httpx
import pyotp

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import IST

logger = logging.getLogger(__name__)

BASE_URL = "https://api.groww.in"
ALLOWED_HOST = "api.groww.in"
ORDER_LIST_PATH = "/v1/order/list"
ALLOWED_PATHS = frozenset({"/v1/token/api/access", "/v1/holdings/user", ORDER_LIST_PATH})
# GET only, one order id per call: the trade list of one order.
_TRADES_PATH = re.compile(r"^/v1/order/trades/[A-Za-z0-9]{1,64}$")
_ORDER_PAGE = 100  # Groww's maximum for the order list
_TRADE_PAGE = 50  # and for one order's trade list
_MAX_PAGES = 20
_TOKEN_KEY = "groww:access_token"
_TIMEOUT = 10.0


class GrowwAuthError(Exception):
    """Groww refused our credentials or token."""


class GrowwUnavailable(Exception):  # noqa: N818 - name fixed by the task interface
    """Groww could not be reached or answered with something unusable."""


def is_configured() -> bool:
    return bool(settings.GROWW_TOTP_TOKEN and settings.GROWW_TOTP_SECRET)


def _token_key() -> str:
    """The cache key is bound to the credentials, so a token minted under one set (a test's, or an earlier
    key) is never served under another, even in a shared Redis. Only a hash is used, never a credential."""
    material = f"{settings.GROWW_TOTP_TOKEN}:{settings.GROWW_TOTP_SECRET}"
    digest = hashlib.sha256(material.encode()).hexdigest()
    return f"{_TOKEN_KEY}:{digest[:16]}"


def _get_redis():
    import redis

    return redis.Redis.from_url(settings.REDIS_URL, socket_timeout=2, socket_connect_timeout=2)


def _transport() -> httpx.BaseTransport | None:
    """Overridden in tests; None means the real network."""
    return None


def _headers(bearer: str) -> dict[str, str]:
    return {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": f"Bearer {bearer}",
        "X-API-VERSION": "1.0",
        "x-request-id": str(uuid.uuid4()),
    }


def _token_request(totp_token: str, totp_code: str) -> httpx.Request:
    return httpx.Request(
        "POST",
        BASE_URL + "/v1/token/api/access",
        headers=_headers(totp_token),
        json={"key_type": "totp", "totp": totp_code.strip()},
    )


def _holdings_request(access_token: str) -> httpx.Request:
    return httpx.Request("GET", BASE_URL + "/v1/holdings/user", headers=_headers(access_token))


def _allowed(request: httpx.Request) -> bool:
    if request.url.host != ALLOWED_HOST:
        return False
    path = request.url.path
    if path == "/v1/token/api/access":
        return request.method == "POST"
    return request.method == "GET" and (path in ALLOWED_PATHS or bool(_TRADES_PATH.match(path)))


def _send(request: httpx.Request) -> httpx.Response:
    if not _allowed(request):  # defence in depth: read-only paths, and the token call
        raise GrowwUnavailable("blocked path")
    try:
        with httpx.Client(transport=_transport(), timeout=_TIMEOUT) as http:
            return http.send(request)
    except httpx.HTTPError as exc:
        raise GrowwUnavailable(f"network error: {type(exc).__name__}") from None


def _seconds_until_next_6am_ist() -> int:
    now = datetime.now(IST)
    target = now.replace(hour=6, minute=0, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return max(1, int((target - now).total_seconds()))


def _mint_token() -> str:
    code = pyotp.TOTP(settings.GROWW_TOTP_SECRET).now()
    resp = _send(_token_request(settings.GROWW_TOTP_TOKEN, code))
    if resp.status_code in (401, 403):
        raise GrowwAuthError("Groww rejected the TOTP credentials")
    if resp.status_code != 200:
        raise GrowwUnavailable(f"token request failed ({resp.status_code})")
    try:
        token = resp.json()["token"]
    except (ValueError, KeyError, TypeError):
        raise GrowwUnavailable("token response not understood") from None
    if not isinstance(token, str) or not token:
        raise GrowwUnavailable("token response not understood")
    return token


def get_access_token(*, force: bool = False) -> str:
    if not is_configured():
        raise GrowwAuthError("Groww credentials are not set")
    redis_client = None
    try:
        redis_client = _get_redis()
        if not force:
            cached = redis_client.get(_token_key())
            if cached:
                return cached.decode() if isinstance(cached, bytes) else cached
    except Exception:  # noqa: BLE001 - a cache failure must never block a sync
        logger.warning("groww token cache unavailable; minting without cache")
        redis_client = None
    token = _mint_token()
    if redis_client is not None:
        try:
            redis_client.set(_token_key(), token, ex=_seconds_until_next_6am_ist())
        except Exception:  # noqa: BLE001 - a cache failure must never block a sync
            logger.warning("groww token could not be cached")
    return token


def fetch_holdings() -> list[dict]:
    token = get_access_token()
    resp = _send(_holdings_request(token))
    if resp.status_code == 401:
        token = get_access_token(force=True)
        resp = _send(_holdings_request(token))
    if resp.status_code in (401, 403):
        raise GrowwAuthError("Groww rejected the access token")
    if resp.status_code != 200:
        raise GrowwUnavailable(f"holdings request failed ({resp.status_code})")
    try:
        body = resp.json()
        holdings = (body.get("payload") or body)["holdings"]
    except (ValueError, KeyError, TypeError, AttributeError):
        raise GrowwUnavailable("holdings response not understood") from None
    if not isinstance(holdings, list):
        raise GrowwUnavailable("holdings response not understood")
    return holdings


def _get_payload(path: str, params: dict, key: str) -> list:
    """GET one page and return `payload[key]`; one token refresh on 401, like holdings."""
    token = get_access_token()
    request = httpx.Request("GET", BASE_URL + path, params=params, headers=_headers(token))
    resp = _send(request)
    if resp.status_code == 401:
        token = get_access_token(force=True)
        resp = _send(httpx.Request("GET", BASE_URL + path, params=params, headers=_headers(token)))
    if resp.status_code in (401, 403):
        raise GrowwAuthError("Groww rejected the access token")
    if resp.status_code != 200:
        raise GrowwUnavailable(f"order request failed ({resp.status_code})")
    try:
        body = resp.json()
        rows = (body.get("payload") or {}).get(key)
    except (ValueError, TypeError, AttributeError):
        raise GrowwUnavailable("order response not understood") from None
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise GrowwUnavailable("order response not understood")
    return rows


def _pages(path: str, key: str, size: int, extra: dict) -> list:
    out: list = []
    for page in range(_MAX_PAGES):
        rows = _get_payload(path, {**extra, "page": page, "page_size": size}, key)
        out += rows
        if len(rows) < size:
            return out
    raise GrowwUnavailable("too many order pages")


def fetch_fills() -> list[dict]:
    """Every executed fill of today's CASH orders, including orders placed by hand in the Groww app.

    Groww's order list holds today's orders only. Trades are read only for orders with filled shares."""
    orders = _pages(ORDER_LIST_PATH, "order_list", _ORDER_PAGE, {"segment": "CASH"})
    fills: list[dict] = []
    for order in orders:
        if not isinstance(order, dict):
            continue
        order_id = order.get("groww_order_id")
        filled = order.get("filled_quantity")
        if not isinstance(order_id, str) or not re.fullmatch(r"[A-Za-z0-9]{1,64}", order_id):
            continue
        if not isinstance(filled, (int, float)) or isinstance(filled, bool) or filled <= 0:
            continue
        trades = _pages(f"/v1/order/trades/{order_id}", "trade_list", _TRADE_PAGE, {"segment": "CASH"})
        for t in trades:
            if isinstance(t, dict):
                # A trade row may leave out what its order has (seen: none so far); fill from the order.
                fills.append({**{k: order.get(k) for k in ("isin", "product", "transaction_type")}, **t})
    return fills
