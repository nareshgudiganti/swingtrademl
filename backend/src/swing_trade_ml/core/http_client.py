"""One small HTTP helper for outbound calls (#259): a timeout on every call, 2 retries with backoff, and a
classified error. Used by the NSE feeds, company filings and AMFI.
Before this, only brokers/kite.py retried.

Retries happen for a timeout, a network error, HTTP 429 and HTTP 5xx. Other 4xx answers are final: asking
again
gets the same answer. The error text never carries the URL query (it can hold a token).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Literal

import httpx

ErrorKind = Literal["timeout", "network", "server", "rate_limited", "not_found", "client"]

DEFAULT_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
RETRIES = 2
BACKOFF_SECONDS = (0.5, 1.5)  # wait before retry 1 and retry 2

#: Test hooks: a transport to use instead of the network, and the sleep function.
_TRANSPORT: Any = None
_sleep: Callable[[float], None] = time.sleep


class HttpError(Exception):
    """A call failed for good (retries used up, or not worth retrying). `kind` says why."""

    def __init__(self, kind: ErrorKind, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.body: str = (
            ""  # first 300 characters of the answer, for diagnosis (the caller vouches it holds no secret)
        )
        self.cause_name: str | None = None  # class name of the underlying httpx error (never its message)

    @property
    def retryable(self) -> bool:
        return self.kind in ("timeout", "network", "server", "rate_limited")


def _where(url: str) -> str:
    return url.split("?", 1)[0]


def _classify_status(status: int, url: str) -> HttpError:
    # `url` may be a caller-chosen label (see `label=` on apost): never put the real URL in an error.
    kind: ErrorKind
    if status == 429:
        kind = "rate_limited"
    elif status >= 500:
        kind = "server"
    elif status == 404:
        kind = "not_found"
    else:
        kind = "client"
    return HttpError(kind, f"HTTP {status} from {_where(url)}", status=status)


def _classify_exc(exc: Exception, url: str) -> HttpError:
    kind: ErrorKind = "timeout" if isinstance(exc, httpx.TimeoutException) else "network"
    err = HttpError(kind, f"{type(exc).__name__} calling {_where(url)}")
    err.cause_name = type(exc).__name__
    return err


def _check(resp: httpx.Response, url: str, ok_statuses: Iterable[int]) -> None:
    if resp.status_code >= 400 and resp.status_code not in tuple(ok_statuses):
        err = _classify_status(resp.status_code, url)
        err.body = resp.text[:300]
        raise err


def _backoff(attempt: int) -> float:
    return BACKOFF_SECONDS[min(attempt - 1, len(BACKOFF_SECONDS) - 1)]


def get(
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    timeout: httpx.Timeout | float = DEFAULT_TIMEOUT,
    retries: int = RETRIES,
    ok_statuses: Iterable[int] = (),
    follow_redirects: bool = True,
    transport: Any = None,
    sleep: Callable[[float], None] | None = None,
    **kw: Any,
) -> httpx.Response:
    """GET with a timeout and retries. Raises HttpError; a status in `ok_statuses` (say 404) is returned."""
    pause = sleep or _sleep
    use = transport or _TRANSPORT
    last: HttpError | None = None
    for attempt in range(retries + 1):
        if attempt:
            pause(_backoff(attempt))
        try:
            with httpx.Client(
                headers=headers, timeout=timeout, follow_redirects=follow_redirects, transport=use
            ) as client:
                resp = client.get(url, **kw)
            _check(resp, url, ok_statuses)
            return resp
        except HttpError as exc:
            last = exc
        except httpx.HTTPError as exc:
            last = _classify_exc(exc, url)
        if not last.retryable:
            break
    assert last is not None
    raise last


async def _arequest(
    method: str,
    url: str,
    *,
    label: str | None,
    headers: Mapping[str, str] | None,
    timeout: httpx.Timeout | float,
    retries: int,
    ok_statuses: Iterable[int],
    follow_redirects: bool,
    transport: Any,
    sleep: Callable[[float], Any] | None,
    **kw: Any,
) -> httpx.Response:
    use = transport or _TRANSPORT
    shown = label or url  # errors name `label` when given: a URL that holds a secret in its path stays out
    last: HttpError | None = None
    for attempt in range(retries + 1):
        if attempt:
            await (sleep(_backoff(attempt)) if sleep else asyncio.sleep(_backoff(attempt)))
        try:
            async with httpx.AsyncClient(
                headers=headers, timeout=timeout, follow_redirects=follow_redirects, transport=use
            ) as client:
                resp = await getattr(client, method.lower())(url, **kw)
            _check(resp, shown, ok_statuses)
            return resp
        except HttpError as exc:
            last = exc
        except httpx.HTTPError as exc:
            last = _classify_exc(exc, shown)
        if not last.retryable:
            break
    assert last is not None
    raise last


async def aget(
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    timeout: httpx.Timeout | float = DEFAULT_TIMEOUT,
    retries: int = RETRIES,
    ok_statuses: Iterable[int] = (),
    follow_redirects: bool = True,
    transport: Any = None,
    sleep: Callable[[float], Any] | None = None,
    label: str | None = None,
    **kw: Any,
) -> httpx.Response:
    """Async twin of `get`. `label` replaces the URL in error text (for a URL that carries a secret)."""
    return await _arequest(
        "GET",
        url,
        label=label,
        headers=headers,
        timeout=timeout,
        retries=retries,
        ok_statuses=ok_statuses,
        follow_redirects=follow_redirects,
        transport=transport,
        sleep=sleep,
        **kw,
    )


async def apost(
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    timeout: httpx.Timeout | float = DEFAULT_TIMEOUT,
    retries: int = RETRIES,
    ok_statuses: Iterable[int] = (),
    follow_redirects: bool = True,
    transport: Any = None,
    sleep: Callable[[float], Any] | None = None,
    label: str | None = None,
    **kw: Any,
) -> httpx.Response:
    """POST with a timeout and retries (same rules as `get`). `label` replaces the URL in error text."""
    return await _arequest(
        "POST",
        url,
        label=label,
        headers=headers,
        timeout=timeout,
        retries=retries,
        ok_statuses=ok_statuses,
        follow_redirects=follow_redirects,
        transport=transport,
        sleep=sleep,
        **kw,
    )
