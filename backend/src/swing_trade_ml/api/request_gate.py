"""Lets in only as many requests at once as the database pool can serve (TM-083).

Why: a request holds a database connection from the sign-in check until it has answered, but gives its worker
thread back between steps. With no limit, requests holding every connection waited for a thread while new
requests holding every thread waited for a connection, and the app stood still until the pool timeout
(docs/design/349-load-test.md). Waiting here costs nothing: a request that is not in yet holds neither.
"""

from __future__ import annotations

import asyncio

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.logging import get_logger

log = get_logger(__name__)

#: anyio's default number of worker threads. Never let in more, so whoever is inside can always get a thread.
WORKER_THREADS = 40
#: Longer than a busy moment, shorter than a browser's patience.
MAX_WAIT_SECONDS = 10.0
#: The liveness probe touches nothing and must answer even when the app is full.
ALWAYS_IN = frozenset({f"{settings.API_V1_PREFIX}/health"})


def gate_size(pool_size: int, max_overflow: int) -> int:
    """Two thirds of the connections: some requests take a second one, so the rest must stay free for them."""
    return max(1, min(WORKER_THREADS, (pool_size + max_overflow) * 2 // 3))


class RequestGate:
    """Pure ASGI middleware. Requests past the limit wait their turn, then get a 503 asking to retry."""

    def __init__(self, app: ASGIApp, size: int, max_wait: float = MAX_WAIT_SECONDS) -> None:
        self.app = app
        self.max_wait = max_wait
        self._places = asyncio.Semaphore(size)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in ALWAYS_IN:
            await self.app(scope, receive, send)
            return
        try:
            await asyncio.wait_for(self._places.acquire(), self.max_wait)
        except TimeoutError:
            log.warning("api.full", path=scope["path"], waited_seconds=self.max_wait)
            busy = JSONResponse(
                status_code=503,
                content={"detail": "The app is busy. Please try again in a few seconds."},
                headers={"Retry-After": "5"},
            )
            await busy(scope, receive, send)
            return
        try:
            await self.app(scope, receive, send)
        finally:
            self._places.release()
