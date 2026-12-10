"""D17: one Telegram alert per run when the WHY check finds a mismatch."""

from __future__ import annotations

from swing_trade_ml.services import brain_daily_check as daily
from swing_trade_ml.services import why_mismatch_alert as alert


import pytest


@pytest.fixture(autouse=True)
def _fresh():
    alert.reset_dedupe()


def _rec(sent):
    return lambda t: sent.append(t) or True


def _result(symbols, ok=False):
    row = {"name": daily.WHY_CHECK, "ok": ok, "detail": "x", "level": "warn"}
    if symbols:
        row["symbols"] = symbols
    return {"day": "2026-12-10", "checks": [row]}


def test_mismatch_sends_exactly_one_alert():
    sent = []
    assert alert.alert_for_result(_result(["AAA", "BBB", "CCC"]), send=_rec(sent)) is True
    assert len(sent) == 1
    assert "3 stocks" in sent[0] and "AAA, BBB, CCC" in sent[0] and "daily check" in sent[0]


def test_shows_at_most_five_symbols():
    sent = []
    alert.alert_for_result(_result([f"S{i}" for i in range(8)]), send=_rec(sent))
    assert "8 stocks" in sent[0] and "S4" in sent[0] and "S5" not in sent[0] and "3 more" in sent[0]


def test_clean_run_sends_nothing():
    sent = []
    assert alert.alert_for_result(_result([], ok=True), send=_rec(sent)) is False
    assert alert.alert_for_result({"checks": []}, send=_rec(sent)) is False
    assert sent == []


def test_send_failure_does_not_raise():
    def boom(_text):
        raise RuntimeError("telegram down")

    assert alert.alert_for_result(_result(["AAA"]), send=boom) is False


def test_message_has_no_secret_or_account_data(monkeypatch):
    from swing_trade_ml.core.config import settings

    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", "tok-SECRET-123")
    monkeypatch.setattr(settings, "TELEGRAM_CHAT_ID", "chat-98765")
    sent = []
    alert.alert_for_result(_result(["AAA"]), send=_rec(sent))
    for secret in ("tok-SECRET-123", "chat-98765", "http", "₹"):
        assert secret not in sent[0]


def test_reusable_for_another_check_and_deduped_per_check_per_run():
    sent = []
    args = ("Scores agree across places", 7, ["XYZ", "ABC"], "Look at the Scores row.")
    assert alert.alert_consistency(*args, run_key="d1", send=_rec(sent)) is True
    assert alert.alert_consistency(*args, run_key="d1", send=_rec(sent)) is False  # same check, same run
    assert alert.alert_consistency("Other check", 1, ["Q"], "w", run_key="d1", send=_rec(sent)) is True
    assert alert.alert_consistency(*args, run_key="d2", send=_rec(sent)) is True  # next run
    assert len(sent) == 3
    assert "7 stocks do not match: ABC, XYZ and 5 more" in sent[0]
    assert alert.alert_consistency(*args[:1], 0, [], "w", run_key="d9", send=_rec(sent)) is False
