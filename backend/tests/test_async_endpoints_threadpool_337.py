"""#337: an `async def` endpoint must not run a sync database call on the event loop. These two owner-only
endpoints read the request body or await a notifier (so they stay async), and send their database work to
FastAPI's threadpool. The test checks which thread runs the database call."""

from __future__ import annotations

import threading

from swing_trade_ml.core.config import settings
from swing_trade_ml.notifications import notifier
from swing_trade_ml.services import fills as fills_service
from swing_trade_ml.services import portfolio as portfolio_service

HEADERS = {"X-API-Key": settings.API_KEY}
WORKER = "AnyIO worker thread"


def test_daily_summary_reads_the_database_in_the_threadpool(client, monkeypatch):
    seen: dict[str, str] = {}

    def stats(db):
        seen["thread"] = threading.current_thread().name
        return {"mode": "paper"}

    async def sent(*_a, **_k):
        return True

    monkeypatch.setattr(portfolio_service, "performance_stats", stats)
    monkeypatch.setattr(notifier, "notify_daily_summary", sent)
    r = client.post("/api/v1/notifications/telegram/daily-summary", headers=HEADERS)
    assert r.status_code == 200, r.text
    assert seen["thread"].startswith(WORKER), seen


def test_tradebook_import_writes_in_the_threadpool(client, monkeypatch):
    seen: dict[str, str] = {}

    class Result:
        added, already_stored, skipped = 1, 0, 0

    def imported(db, content):
        seen["thread"] = threading.current_thread().name
        return Result()

    monkeypatch.setattr(fills_service, "import_tradebook_csv", imported)
    r = client.post(
        "/api/v1/real-report/import-tradebook",
        headers=HEADERS,
        files={"file": ("tradebook.csv", b"x", "text/csv")},
    )
    assert r.status_code == 200, r.text
    assert seen["thread"].startswith(WORKER), seen
