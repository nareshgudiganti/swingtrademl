# ruff: noqa: E501  (long plain-English text)
"""Shared consistency alert (D17): one Telegram message per nightly check per run.

Any nightly consistency check calls `alert_consistency(...)` with its name, how many items
mismatched, a few sample symbols and where to look. This module owns all the notification logic:
wording, the 5-symbol cap, one alert per (check, run) and swallowing send errors. It reads and
decides nothing.

    from swing_trade_ml.services.why_mismatch_alert import alert_consistency
    alert_consistency(
        "Scores agree across places",      # check name (also the dedupe key)
        mismatches=3,                       # 0 sends nothing
        samples=["AAA", "BBB", "CCC"],     # up to 5 are shown
        where="Open the daily check, row 'Scores agree across places'.",
        run_key="2026-12-10",              # the run's day; same (check, run_key) sends once
    )

Plain English, symbols and counts only: no tokens, chat ids, links or account data. A failure to send
never raises. Dedupe is kept in this process (a restart in the same day could send again; that is
rare and harmless).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable

from swing_trade_ml.core.logging import get_logger

log = get_logger(__name__)

MAX_SYMBOLS_SHOWN = 5
WHY_CHECK_NAME = "WHY answers match the nightly"
WHY_WHERE = "Open the brain daily check (row 'WHY answers match the nightly') to see the detail."

_sent: set[tuple[str, str]] = set()
_lock = threading.Lock()


def reset_dedupe() -> None:
    """For tests."""
    with _lock:
        _sent.clear()


#: (what is counted, verb for one, verb for many). Default: stocks that do not match.
STOCK_WORDS = ("stock", "does not match", "do not match")
STEP_WORDS = ("step", "needs a look", "need a look")


def build_message(
    check: str,
    mismatches: int,
    samples: Iterable[str],
    where: str,
    run_key: str | None = None,
    words: tuple[str, str, str] = STOCK_WORDS,
) -> str:
    names = sorted({str(s) for s in samples if s})
    n = max(int(mismatches), len(names))
    shown = ", ".join(names[:MAX_SYMBOLS_SHOWN])
    hidden = n - min(len(names), MAX_SYMBOLS_SHOWN)
    more = f" and {hidden} more" if hidden > 0 else ""
    when = f" ({run_key})" if run_key else ""
    noun, one, many = words
    count = f"1 {noun} {one}" if n == 1 else f"{n} {noun}s {many}"
    listed = f": {shown}{more}" if shown else ""
    return f"Check '{check}'{when}: {count}{listed}. {where}"


def alert_consistency(
    check: str,
    mismatches: int,
    samples: Iterable[str] = (),
    where: str = "",
    run_key: str = "",
    send: Callable[[str], object] | None = None,
    words: tuple[str, str, str] = STOCK_WORDS,
) -> bool:
    """Send ONE alert for this check in this run. True only when Telegram accepted it. Zero mismatches,
    a repeat of the same (check, run_key) or any error sends nothing and never raises."""
    try:
        if int(mismatches) <= 0:
            return False
        key = (check, run_key)
        with _lock:
            if run_key and key in _sent:
                return False
        text = build_message(check, mismatches, samples, where, run_key or None, words)
        if send is None:
            from swing_trade_ml.notifications import notifier

            ok = bool(notifier.send_sync(text))
        else:
            ok = bool(send(text))
        if ok and run_key:
            with _lock:
                _sent.add(key)
        return ok
    except Exception as exc:  # noqa: BLE001 - an alert must never break the nightly job
        log.warning("consistency_alert.send_failed", check=check, error=exc.__class__.__name__)
        return False


# Daily-check rows that list mismatched stocks in `symbols`: row name -> where to look.
ROWS = {
    WHY_CHECK_NAME: (WHY_WHERE, STOCK_WORDS),
    "Scores agree across places": (
        "Open the brain daily check (row 'Scores agree across places') to see the detail.",
        STOCK_WORDS,
    ),
    "Daily run health": (
        "Open the brain daily check (row 'Daily run health') to see each step.",
        STEP_WORDS,
    ),
}


def alert_for_result(result: dict, send: Callable[[str], object] | None = None) -> bool:
    """Alert once per row (WHY answers, scores across places, daily run health) that lists what needs a look in
    its `symbols` in a computed daily-check result. True when at least one alert was sent."""
    sent = False
    for c in result.get("checks") or []:
        found = ROWS.get(c.get("name"))
        if found and not c.get("ok") and c.get("symbols"):
            where, words = found
            sent |= alert_consistency(
                c["name"],
                len(c["symbols"]),
                c["symbols"],
                where,
                run_key=result.get("day") or "",
                send=send,
                words=words,
            )
    return sent
