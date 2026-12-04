"""New entries and new scores need a usable newest daily bar (#353).

One question, answered with the app's freshness contract (`core/bar_freshness.py`): is a stock's newest
daily bar `stale` or `missing`? If so the v1 scan and the watchlist prediction must not score it as if it
were today's picture, and they record why. `awaiting` (a bar not yet due) and `incomplete` are not skipped
here, except that after the close an `awaiting` (late) bar is skipped too (owner, 4 Dec 2026, option B).

This only ever holds back NEW entries and new scores. Held positions keep their exits: the 60-second
`check_exits` sweep reads live prices, never daily candles, and the scan still lets a model EXIT through.
"""

from __future__ import annotations

from datetime import date, datetime

import pandas as pd

from swing_trade_ml.core import bar_freshness as bf
from swing_trade_ml.core.market_session import IST

SKIP_STATUSES = frozenset({bf.BarStatus.STALE, bf.BarStatus.MISSING})


def ist_day(ts: datetime | pd.Timestamp) -> date:
    """The IST calendar day of a candle timestamp (daily bars are stamped IST midnight = 18:30 UTC)."""
    stamp = pd.Timestamp(ts)
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize("UTC")
    return stamp.tz_convert(IST).date()


def newest_bar_day(candles: pd.DataFrame) -> date | None:
    """IST day of the newest bar in a candle frame, or None when there is none."""
    if candles is None or candles.empty or "ts" not in candles.columns:
        return None
    return ist_day(candles["ts"].max())


def is_after_close(now: datetime) -> bool:
    """True when `now` is on a trading day at or after the close: the session being scanned has ended,
    so its completed candle is the one a scan or prediction must use (the freshness contract's
    expected session is today)."""
    return bf.expected_session(now) == now.astimezone(IST).date()


def skip_reason(latest_day: date | None, now: datetime) -> str | None:
    """Plain-English reason to skip a stock whose newest bar is `latest_day`, or None to go ahead.

    Always skips `stale` and `missing`. After the close (owner decision, 4 Dec 2026, option B) it also
    skips a LATE bar: the stock's newest bar is older than today's session, so yesterday's candle would
    be scored as today's completed one. While the market is open, or on a non-trading day / before the
    open, an `awaiting` bar is still allowed (the expected session is an earlier one that is not yet due).
    """
    verdict = bf.assess(latest_day, now)
    if verdict.status in SKIP_STATUSES:
        return f"Not scored ({verdict.status.value} price data): {verdict.reason}"
    if verdict.status == bf.BarStatus.AWAITING and is_after_close(now):
        return (
            "Not scored (late: today's completed candle has not arrived): "
            f"the {verdict.expected_session:%d %b} session has closed but the newest bar is "
            f"the {latest_day:%d %b} close."
        )
    return None
