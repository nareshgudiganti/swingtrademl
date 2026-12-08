"""The day's price-download report (#357): which stocks got the session's candle, which did not, and why.

Shared contract between the ingest jobs (which write it) and Admin > Jobs (which reads it).
Stored with `workers.heartbeat.write_last_ingest` / `read_last_ingest` as one JSON record for the
current target session:

    {
      "target_session": "2026-11-13",          # IST date of the session (scan_readiness.target_session)
      "ts": "2026-11-13T15:41:20+05:30",        # when this record was last written
      "trigger": "daily_ingest" | "retry",      # which run wrote it
      "attempts": 1,                            # download runs for this session so far
      "eligible_count": 52,                     # stocks the scan would score that day
      "fetched": 49,                            # got the session's candle in this session's runs
      "current": 0,                             # already had it before the run
      "failed": [                               # eligible stocks STILL missing the session's candle
        {"symbol": "ABC", "reason": "session_expired"}
      ],
      "last_full_success_ts": "..." | null,     # last time every eligible stock had the session candle
      "alert_sent_at": "..." | null,            # when the session's one missing-data alert was delivered
      "stocks": [                               # one row per eligible stock, sorted by symbol
        {"symbol": "ABC", "status": "failed", "reason": "session_expired"},
        {"symbol": "DEF", "status": "fetched", "reason": null},  # downloaded in one of this session's runs
        {"symbol": "GHI", "status": "current", "reason": null}   # already had it at the session's first run
      ]
    }

`fetched`, `current` and `failed` always agree with `stocks`. `alert_sent_at` is set only after
Telegram confirmed delivery, so a failed send is tried again on the next retry tick.

Never store or log an error's message (it can contain credentials); only its reason class.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.core.config import settings
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.trading import Strategy
from swing_trade_ml.services import scan_readiness

Reason = Literal[
    "rate_limited",
    "session_expired",
    "no_entitlement",
    "provider_error",
    "not_published",
    "unknown",
]

REASONS: tuple[Reason, ...] = (
    "rate_limited",
    "session_expired",
    "no_entitlement",
    "provider_error",
    "not_published",
    "unknown",
)

# Plain English, for the alert and for Admin > Jobs.
REASON_TEXT: dict[str, str] = {
    "rate_limited": "Zerodha limited how fast we could ask for prices",
    "session_expired": "the Zerodha login has expired",
    "no_entitlement": "the Zerodha account has no access to this data",
    "provider_error": "Zerodha returned an error",
    "not_published": "Zerodha has not published this day's price yet",
    "unknown": "an unexpected error",
}

NEXT_STEP: dict[str, str] = {
    # Shown on Admin during the retry window and in the alert after it, so true in both. `{when}` is
    # filled by next_step(): retries only download again when INGEST_RETRY_DOWNLOAD_ENABLED is on.
    "rate_limited": "Usually clears on its own; asked again by {when}.",
    "session_expired": "Log in to Kite. Missing prices come in on {when}.",
    "no_entitlement": "Check the Zerodha data subscription for these stocks.",
    "provider_error": "Usually temporary; asked for again by {when}.",
    "not_published": "Nothing to do; checked again by {when}.",
    "unknown": "Check the worker log for 'ingestion' errors.",
}


def next_step(reason: str) -> str:
    """What to do about one reason, in plain English, true for how retries are set up right now."""
    when = (
        "the next retry or the next day's download"
        if settings.INGEST_RETRY_DOWNLOAD_ENABLED
        else "the next day's download"
    )
    return NEXT_STEP[reason].format(when=when)


# ------------------------------------------------------------------------------------ classifying --

_SESSION_WORDS = ("incorrect `api_key` or `access_token`", "incorrect api_key or access_token")
_RATE_WORDS = ("429", "too many requests")
_ENTITLEMENT_WORDS = ("insufficient permission", "not enabled", "subscription")


def classify_error(exc: BaseException) -> Reason:
    """The one reason a candle download failed. The message is read only to classify; never kept."""
    from kiteconnect import exceptions as kite_errors

    from swing_trade_ml.brokers.kite import KiteAuthError

    message = str(exc).lower()
    is_kite = isinstance(exc, kite_errors.KiteException)
    if isinstance(exc, KiteAuthError | kite_errors.TokenException) or any(
        w in message for w in _SESSION_WORDS
    ):
        return "session_expired"
    if (is_kite and getattr(exc, "code", None) == 429) or (
        (is_kite or isinstance(exc, OSError)) and any(w in message for w in _RATE_WORDS)
    ):
        return "rate_limited"
    if isinstance(exc, kite_errors.PermissionException) or any(w in message for w in _ENTITLEMENT_WORDS):
        return "no_entitlement"
    if is_kite or isinstance(exc, TimeoutError | ConnectionError) or _is_http_error(exc):
        return "provider_error"
    return "unknown"


def _is_http_error(exc: BaseException) -> bool:
    try:
        from requests.exceptions import RequestException
    except ImportError:  # pragma: no cover - requests ships with kiteconnect
        return False
    return isinstance(exc, RequestException)


# ------------------------------------------------------------------------- which stocks count --


def strategy_only_symbols(db: Session, *, active_only: bool = False) -> set[str]:
    """Every strategy's own symbol list, minus the watchlist, upper-cased and de-duplicated.

    The daily ingest downloads these for every strategy (`active_only=False`, as before #357). The
    report counts only the active strategies' symbols, because only those are scanned."""
    watchlisted = set(
        db.execute(select(Instrument.tradingsymbol).where(Instrument.is_watchlisted.is_(True))).scalars()
    )
    query = select(Strategy.symbols)
    if active_only:
        query = query.where(Strategy.is_active.is_(True))
    extra: set[str] = set()
    for symbols in db.execute(query).scalars():
        extra.update(s.upper() for s in (symbols or []))
    return extra - watchlisted


def eligible_stocks(db: Session) -> dict[int, str]:
    """The stocks the scan would score (instrument id -> symbol). One definition, shared with the
    scan's readiness check: scan_readiness.scan_stocks."""
    return scan_readiness.scan_stocks(db)


def symbols_with_session_candle(db: Session, target: date, stocks: dict[int, str] | None = None) -> set[str]:
    """Which eligible stocks already have the target session's daily candle."""
    stocks = eligible_stocks(db) if stocks is None else stocks
    return {stocks[iid] for iid in scan_readiness._has_bar(db, list(stocks), target)}


def benchmark_has_session_candle(db: Session, target: date) -> bool:
    ids = list(
        db.execute(
            select(Instrument.id).where(Instrument.tradingsymbol == settings.BENCHMARK_INDEX_SYMBOL)
        ).scalars()
    )
    return bool(scan_readiness._has_bar(db, ids, target))


# ------------------------------------------------------------------------------------ the record --


def build_report(
    db: Session,
    *,
    target: date,
    now: datetime,
    trigger: str,
    previous: dict[str, Any] | None,
    failures: dict[str, str],
    had_before: set[str] | None = None,
    missing_reason: str = "not_published",
) -> dict[str, Any]:
    """The record for `target` after a download run (schema in the module docstring).

    `failures` holds the reason collected for each symbol whose download raised in this run; a stock
    still missing its candle with no error gets `missing_reason` (`not_published` unless the whole
    stock download crashed). `had_before` is the set of eligible stocks that had the candle before
    this run. A stock keeps the status it had in the session's earlier record: `current` stays
    `current`, and one downloaded in any run of the session is `fetched`."""
    previous = previous or {}
    same_session = previous.get("target_session") == target.isoformat()
    earlier: dict[str, str] = {}
    if same_session:
        for row in previous.get("stocks") or []:
            if isinstance(row, dict) and row.get("symbol"):
                earlier[str(row["symbol"])] = str(row.get("status"))
    stocks = eligible_stocks(db)
    with_bar = symbols_with_session_candle(db, target, stocks)
    # Stocks new to this session's list: `had_before` when the run measured it; a retry (which only
    # re-downloads stocks the earlier record listed) did not download them, so they were current.
    before = had_before if had_before is not None else (with_bar if earlier else set())
    rows: list[dict[str, Any]] = []
    for sym in sorted(set(stocks.values())):
        if sym not in with_bar:
            rows.append({"symbol": sym, "status": "failed", "reason": failures.get(sym, missing_reason)})
            continue
        # Current at the session's first run stays current; failed or fetched earlier means downloaded.
        was_current = earlier[sym] == "current" if sym in earlier else sym in before
        rows.append({"symbol": sym, "status": "current" if was_current else "fetched", "reason": None})
    failed = [{"symbol": r["symbol"], "reason": r["reason"]} for r in rows if r["status"] == "failed"]
    current = sum(r["status"] == "current" for r in rows)
    stamp = now.isoformat()
    return {
        "target_session": target.isoformat(),
        "ts": stamp,
        "trigger": trigger,
        "attempts": int(previous.get("attempts") or 0) + 1 if same_session else 1,
        "eligible_count": len(stocks),
        "fetched": sum(r["status"] == "fetched" for r in rows),
        "current": current,
        "failed": failed,
        "last_full_success_ts": stamp if not failed else previous.get("last_full_success_ts"),
        "alert_sent_at": previous.get("alert_sent_at") if same_session else None,
        "stocks": rows,
    }


# ------------------------------------------------------------------------------------- the alert --

MAX_ALERT_NAMES = 15


def alert_lines(report: dict[str, Any]) -> list[str]:
    """The missing stocks grouped by plain reason, then one next step per reason. Short by design:
    at most MAX_ALERT_NAMES names in all, then "and N more"."""
    failed = report.get("failed") or []
    by_reason: dict[str, list[str]] = {}
    for item in failed:
        reason = item.get("reason") if item.get("reason") in REASON_TEXT else "unknown"
        by_reason.setdefault(reason, []).append(str(item.get("symbol")))
    lines = [f"{len(failed)} stock(s) still have no price for this day:"]
    room = MAX_ALERT_NAMES
    for reason in REASONS:
        symbols = by_reason.get(reason)
        if not symbols:
            continue
        shown = symbols[:room]
        room -= len(shown)
        rest = len(symbols) - len(shown)
        names = ", ".join(shown)
        if rest:
            names = f"{names} and {rest} more" if names else f"{rest} more stock(s)"
        lines.append(f"• {names}: {REASON_TEXT[reason]}")
    lines.append("What to do:")
    lines.extend(f"• {next_step(reason)}" for reason in REASONS if reason in by_reason)
    return lines


def alert_message(report: dict[str, Any]) -> str:
    day = date.fromisoformat(report["target_session"])
    return "\n".join([f"⚠️ <b>Missing prices for {day:%d %b}</b>", "", *alert_lines(report)])
