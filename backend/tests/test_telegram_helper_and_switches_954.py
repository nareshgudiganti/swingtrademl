"""#954 (follows #259, #556): Telegram sends through the shared HTTP helper, and a connector that is switched
off sends or fetches nothing while one that is on works. No real network, no real token."""

from __future__ import annotations

import asyncio
import logging

import httpx
import pytest

from swing_trade_ml.core import adapters, http_client
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.modules import CoreModuleError, ModuleSwitches
from swing_trade_ml.notifications import failure_log
from swing_trade_ml.notifications import telegram as tg
from swing_trade_ml.notifications.telegram import TelegramNotifier

TOKEN = "test-token"
CHAT = "test-chat"


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "MODEL_ARTIFACT_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "TELEGRAM_ENABLED", True)
    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setattr(settings, "TELEGRAM_CHAT_ID", CHAT)


def _wire(monkeypatch, script):
    """Route every helper call to a scripted transport; returns the recorded requests."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        nxt = script.pop(0) if script else 200
        if isinstance(nxt, Exception):
            raise nxt
        if isinstance(nxt, tuple):  # (status, body text)
            return httpx.Response(nxt[0], text=nxt[1])
        return httpx.Response(nxt, json={"ok": nxt == 200, "result": {"username": "bot"}})

    monkeypatch.setattr(http_client, "_TRANSPORT", httpx.MockTransport(handler))
    return seen


# ---------------------------------------------------------------- Telegram on the helper
def test_send_goes_through_the_shared_helper_with_the_same_message(monkeypatch):
    seen = _wire(monkeypatch, [200])
    calls: list[tuple] = []
    real = http_client.apost

    async def spy(url, **kw):
        calls.append((url, kw))
        return await real(url, **kw)

    monkeypatch.setattr(http_client, "apost", spy)
    assert asyncio.run(TelegramNotifier().send("hello <b>x</b>", "system")) is True
    assert len(calls) == 1 and calls[0][1]["timeout"] == tg.TIMEOUT
    body = __import__("json").loads(seen[0].content)
    assert body == {
        "chat_id": CHAT,
        "text": "hello <b>x</b>",
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }


def test_failure_statuses_keep_their_meaning(monkeypatch):
    _wire(monkeypatch, [401])
    res = asyncio.run(TelegramNotifier()._attempt("x"))
    assert (res.ok, res.status, res.permanent) == (False, 401, True)
    _wire(monkeypatch, [503])
    res = asyncio.run(TelegramNotifier()._attempt("x"))
    assert (res.ok, res.status, res.permanent) == (False, 503, False)
    _wire(monkeypatch, [httpx.ConnectError("boom")])
    res = asyncio.run(TelegramNotifier()._attempt("x"))
    assert (res.ok, res.status, res.permanent) == (False, None, False)


@pytest.fixture
def restore_httpx_logger():
    """httpx logs every request URL at INFO. The app keeps it at WARNING (core/logging.py); do the same here,
    for this test only, without touching structlog's config."""
    lg = logging.getLogger("httpx")
    old = lg.level
    lg.setLevel(logging.WARNING)
    yield
    lg.setLevel(old)


def test_the_token_never_reaches_logs_or_failure_text(restore_httpx_logger, monkeypatch, capsys, caplog):
    # httpx logs every request URL at INFO. The app keeps it at WARNING (core/logging.py); apply that here.
    assert logging.getLogger("httpx").level >= logging.WARNING
    caplog.set_level(logging.DEBUG)
    for script in ([500], [401], [httpx.ReadTimeout("slow")], [httpx.ConnectError("x")]):
        _wire(monkeypatch, list(script))
        res = asyncio.run(TelegramNotifier()._attempt("x"))
        assert TOKEN not in res.reason
    _wire(monkeypatch, [401])
    out = asyncio.run(TelegramNotifier().test_connection())
    assert TOKEN not in str(out)
    captured = capsys.readouterr()
    assert TOKEN not in captured.out + captured.err + caplog.text


def test_connection_failure_reports_the_label_not_the_token(monkeypatch):
    monkeypatch.setattr(http_client, "_backoff", lambda attempt: 0)
    # getMe tries 3 times (1 + 2 retries): script a failure for every one so the error path is reached.
    seen = _wire(monkeypatch, [httpx.ConnectError("x")] * 3)
    out = asyncio.run(TelegramNotifier().test_connection())
    assert len(seen) == 3 and out["ok"] is False
    assert "<token>" in out["error"] and TOKEN not in out["error"]


def test_send_failure_logs_telegrams_answer_but_not_the_token(
    restore_httpx_logger, monkeypatch, capsys, caplog
):
    caplog.set_level(logging.DEBUG)
    _wire(monkeypatch, [(400, '{"ok":false,"description":"Bad Request: chat not found"}')])
    res = asyncio.run(TelegramNotifier()._attempt("x"))
    assert (res.ok, res.status, res.permanent) == (False, 400, True)
    captured = capsys.readouterr()
    logged = captured.out + captured.err + caplog.text
    assert "chat not found" in logged
    assert TOKEN not in logged and TOKEN not in res.reason


def test_helper_error_text_uses_the_label_not_the_url(monkeypatch):
    _wire(monkeypatch, [500, 500, 500])
    with pytest.raises(http_client.HttpError) as err:
        asyncio.run(
            http_client.apost(
                "https://x.test/bot" + TOKEN + "/send", label="https://x.test/bot<token>/send", sleep=_nosleep
            )
        )
    assert TOKEN not in str(err.value) and "<token>" in str(err.value)


async def _nosleep(_s):
    return None


# ---------------------------------------------------------------- on / off
def test_telegram_switched_off_sends_nothing(monkeypatch):
    seen = _wire(monkeypatch, [200])
    monkeypatch.setattr(settings, "TELEGRAM_ENABLED", False)
    assert asyncio.run(TelegramNotifier().send("x", "system")) is False
    assert TelegramNotifier().deliver_sync("x") is False
    assert seen == []


def test_telegram_switched_on_sends_once(monkeypatch):
    seen = _wire(monkeypatch, [200])
    monkeypatch.setattr(failure_log, "mark_success", lambda: None)
    assert asyncio.run(TelegramNotifier().send("x", "system")) is True
    assert len(seen) == 1 and seen[0].url.path.endswith("/sendMessage")


def _registry_switches() -> ModuleSwitches:
    return ModuleSwitches()  # the real module registry, in memory (no store)


def test_connector_off_in_the_registry_fetches_nothing_and_on_works():
    switches = _registry_switches()
    fake = adapters.FakeAdapter("demo-954", value=[1], module_id="mutual_funds")
    switches.set_enabled("mutual_funds", False, by="test", reason="test")
    off = adapters.fetch_with_stale(fake, switches=switches)
    assert off.disabled and not off.ok and fake.calls == 0
    switches.set_enabled("mutual_funds", True, by="test", reason="test")
    on = adapters.fetch_with_stale(fake, switches=switches)
    assert on.ok and not on.disabled and fake.calls == 1


def test_a_core_module_cannot_be_switched_off_so_its_connector_still_runs():
    switches = _registry_switches()
    with pytest.raises(CoreModuleError):
        switches.set_enabled("core.health", False, by="test", reason="test")
    fake = adapters.FakeAdapter("demo-954-core", value=1, module_id="core.health")
    assert adapters.fetch_with_stale(fake, switches=switches).ok


def test_a_body_that_echoes_the_token_is_masked_in_the_log(restore_httpx_logger, monkeypatch, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    echo = f"Not Found: /bot{TOKEN}/sendMessage"
    _wire(monkeypatch, [(404, echo)])
    asyncio.run(TelegramNotifier()._attempt("x"))
    captured = capsys.readouterr()
    logged = captured.out + captured.err + caplog.text
    assert "Not Found: /bot<token>/sendMessage" in logged and TOKEN not in logged
