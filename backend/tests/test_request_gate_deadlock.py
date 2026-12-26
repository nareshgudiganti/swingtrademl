"""The app must not lock itself up when many requests arrive at once (TM-083, docs/design/349-load-test.md).

A request keeps its database connection from the sign-in check until it has answered, but gives its worker
thread back between steps. Without a limit, requests holding every connection wait for a thread while new
requests holding every thread wait for a connection. The first test shows that on a tiny app; the second shows
that the gate removes it. No real database is used by either."""

import asyncio
import time
from typing import Annotated

import anyio.to_thread
import httpx
import pytest
from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine, text
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.pool import QueuePool

from swing_trade_ml.api.request_gate import RequestGate, gate_size
from swing_trade_ml.core.config import settings

CONNECTIONS, THREADS, USERS = 3, 4, 30


def _tiny_app(path) -> FastAPI:
    engine = create_engine(
        f"sqlite:///{path}",
        poolclass=QueuePool,
        pool_size=CONNECTIONS,
        max_overflow=0,
        pool_timeout=1,
        connect_args={"check_same_thread": False},
    )
    app = FastAPI()

    def signed_in():
        with engine.connect() as conn:
            conn.execute(text("select 1"))
            time.sleep(0.01)
            yield conn

    @app.get("/x")
    def read(conn: Annotated[object, Depends(signed_in)]) -> dict:
        conn.execute(text("select 1"))
        return {"ok": True}

    @app.exception_handler(PoolTimeout)
    async def frozen(_request, _exc):
        return JSONResponse(status_code=500, content={"detail": "waited too long for a connection"})

    return app


def _statuses(app) -> list[int]:
    async def go() -> list[int]:
        limiter = anyio.to_thread.current_default_thread_limiter()
        limiter.total_tokens = THREADS
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
            answers = await asyncio.gather(*(client.get("/x") for _ in range(USERS)))
        return [a.status_code for a in answers]

    return asyncio.run(go())


def test_without_the_gate_the_tiny_app_locks_itself_up(tmp_path):
    assert 500 in _statuses(_tiny_app(tmp_path / "a.db"))


def test_with_the_gate_every_request_is_answered(tmp_path):
    app = RequestGate(_tiny_app(tmp_path / "b.db"), size=2)
    assert _statuses(app) == [200] * USERS


def _slow_app():
    """Counts how many requests are inside at once; each stays until `release` is set."""
    seen = {"now": 0, "peak": 0}
    release = asyncio.Event()

    async def app(scope, receive, send):
        seen["now"] += 1
        seen["peak"] = max(seen["peak"], seen["now"])
        try:
            if scope["path"] == "/boom":
                raise RuntimeError("boom")
            await release.wait()
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})
        finally:
            seen["now"] -= 1

    return app, seen, release


def test_a_request_that_cannot_get_in_is_told_to_retry_and_health_still_answers():
    async def go():
        app, seen, release = _slow_app()
        gate = RequestGate(app, size=2, max_wait=0.05)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gate), base_url="http://t") as client:
            inside = [asyncio.create_task(client.get("/x")) for _ in range(2)]
            await asyncio.sleep(0.01)
            refused = await client.get("/x")
            health = asyncio.create_task(client.get(f"{settings.API_V1_PREFIX}/health"))
            await asyncio.sleep(0.01)
            peak = seen["peak"]
            release.set()
            done = [r.status_code for r in await asyncio.gather(*inside, health)]
            again = await client.get("/x")
        return refused, peak, done, again.status_code

    refused, peak, done, again = asyncio.run(go())
    assert refused.status_code == 503
    assert refused.headers["retry-after"]
    assert peak == 3  # the two inside plus health, which never waits
    assert done == [200, 200, 200]
    assert again == 200


def test_a_failing_or_cancelled_request_gives_its_place_back():
    async def go():
        app, _seen, release = _slow_app()
        gate = RequestGate(app, size=1, max_wait=0.05)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gate), base_url="http://t") as client:
            with pytest.raises(RuntimeError):
                await client.get("/boom")
            gone = asyncio.create_task(client.get("/x"))
            await asyncio.sleep(0.01)
            gone.cancel()
            await asyncio.gather(gone, return_exceptions=True)
            release.set()
            return (await client.get("/x")).status_code

    assert asyncio.run(go()) == 200


@pytest.mark.parametrize(("pool", "extra"), [(10, 20), (5, 0), (2, 0), (1, 0), (45, 0)])
def test_the_gate_always_leaves_connections_for_requests_that_need_a_second_one(pool, extra):
    """Some requests (the Observatory's read-only session) hold two connections."""
    size = gate_size(pool, extra)
    assert size >= 1
    assert size < pool + extra or pool + extra == 1
    assert size <= 40  # the worker threads: whoever is inside can always get one


def test_the_real_app_uses_the_gate_inside_cors_and_gives_up_on_a_silent_database():
    from starlette.middleware.cors import CORSMiddleware

    from swing_trade_ml.db.session import engine
    from swing_trade_ml.main import app

    order = [m.cls for m in app.user_middleware]  # outermost first
    assert order.index(CORSMiddleware) < order.index(RequestGate)
    assert engine.pool.timeout() == 10
    with engine.connect() as conn:
        assert conn.connection.driver_connection.info.get_parameters()["connect_timeout"] == "10"
