"""configure_logging keeps the HTTP client loggers at WARNING, even at app DEBUG (#954 follow-up).

httpx logs every request URL at INFO. A Telegram request URL carries the bot token
(`/bot<token>/sendMessage`), so if httpx ever logged at INFO the token would reach the logs. The Telegram
helper masks the token in its own lines (`services/telegram.py`); this pins the other half: the
library's own request line stays silent.
"""

from __future__ import annotations

import logging

import pytest
import structlog

from swing_trade_ml.core import logging as app_logging

QUIET = ("httpx", "httpcore", "urllib3", "apscheduler", "kiteconnect")


@pytest.fixture
def restore_logging():
    """configure_logging changes process-wide state; put every piece back so no other test sees it."""
    root = logging.getLogger()
    saved_root = (root.level, list(root.handlers))
    saved_levels = {name: logging.getLogger(name).level for name in QUIET}
    saved_structlog = structlog.get_config()
    yield
    root.handlers[:] = saved_root[1]
    root.setLevel(saved_root[0])
    for name, level in saved_levels.items():
        logging.getLogger(name).setLevel(level)
    structlog.configure(**saved_structlog)


def test_http_client_loggers_stay_at_warning_when_the_app_logs_at_debug(monkeypatch, restore_logging):
    monkeypatch.setattr(app_logging.settings, "LOG_LEVEL", "DEBUG")
    monkeypatch.setattr(app_logging.settings, "ERROR_WATCH_ENABLED", False)
    for name in QUIET:
        logging.getLogger(name).setLevel(logging.NOTSET)

    app_logging.configure_logging()

    # Each logger's OWN level, not the effective one: under pytest the root is already set up, so an inherited
    # level would pass this test even if configure_logging stopped quietening the logger.
    for name in QUIET:
        assert logging.getLogger(name).level == logging.WARNING, name


def test_an_httpx_request_line_with_a_bot_token_is_not_emitted(monkeypatch, restore_logging, caplog):
    monkeypatch.setattr(app_logging.settings, "LOG_LEVEL", "DEBUG")
    monkeypatch.setattr(app_logging.settings, "ERROR_WATCH_ENABLED", False)
    logging.getLogger("httpx").setLevel(logging.NOTSET)  # start as if nothing had set it
    app_logging.configure_logging()

    secret_url = "https://api.telegram.org/bot123456:FAKE-TOKEN-FOR-TEST/sendMessage"
    # caplog.at_level sets only the root logger to DEBUG; only httpx's own level stops the line.
    with caplog.at_level(logging.DEBUG):
        logging.getLogger("httpx").info('HTTP Request: POST %s "HTTP/1.1 200 OK"', secret_url)

    assert "FAKE-TOKEN-FOR-TEST" not in caplog.text
