"""Is each market-data source as fresh as it should be AT THIS HOUR? (#259) Read only.

Each source publishes at its own time, so "a day behind prices" is sometimes normal and sometimes a
fault. Every source is classified as one of:

* `ok`            as new as the newest closed session (or this morning's load);
* `ok_quiet`      the feed ran and had nothing new (results dates, corporate actions): fine, not a fault;
* `expected_lag`  behind, but the day it lacks is not due yet: the normal publication delay, NOT a failure;
* `stale`         the day it lacks is already overdue;
* `incomplete`    the newest day is there but is missing parts (too few rows, one of two lists);
* `unavailable`   nothing stored at all.

The timing rule is the app's existing one for daily prices (`core/bar_freshness.py`): the newest
session whose trading has ended is the expected one, and the day before it is due only once the next
session opens. Evening files (price bars, delivery, bulk and block deals, FII/DII) follow it. The
morning files (the exchange's ASM/GSM watch lists) are due from the 08:30 IST load. The results
calendar and corporate actions are forward-looking and refreshed in the morning; they are judged by
how recently new dates arrived and whether any date lies ahead.

Display and alert only: nothing here is read by a Brain decision, a threshold or the entry filter.
The Brain's own feed readiness (`brain/connectors.py`) is untouched.
"""

from __future__ import annotations

import statistics
from datetime import date, datetime, time
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from swing_trade_ml.core import bar_freshness
from swing_trade_ml.core import market_session as ms
from swing_trade_ml.db.models.feeds import (
    BlockDeal,
    DailyDelivery,
    InstitutionalFlow,
    TradingRestriction,
    UpcomingEvent,
)
from swing_trade_ml.db.models.market import Candle

OK = "ok"
OK_QUIET = "ok_quiet"
EXPECTED_LAG = "expected_lag"
STALE = "stale"
INCOMPLETE = "incomplete"
UNAVAILABLE = "unavailable"
STATES = (OK, OK_QUIET, EXPECTED_LAG, STALE, INCOMPLETE, UNAVAILABLE)
#: States that need a look. An expected publication lag does not.
NEEDS_A_LOOK = frozenset({STALE, INCOMPLETE, UNAVAILABLE})

#: The morning load of the exchange's watch lists and results calendar (job daily_market_feeds_morning).
MORNING_LOAD = time(8, 30)
MORNING_GRACE = time(9, 30)
#: The scheduled job that loads the results calendar and corporate actions (workers/job_runs.py records its last run).
MORNING_JOB = "daily_market_feeds_morning"
#: A day with fewer rows than this share of the recent median is incomplete.
MIN_ROW_SHARE = 0.5
#: Price coverage of the stocks the scan scores, below which the newest day is incomplete.
MIN_PRICE_COVERAGE = 0.95
#: New results or corporate-action dates normally arrive every few days; none for longer than this is stale.
EVENT_MAX_QUIET_TRADING_DAYS = 3

PUBLISHES = {
    "price": "after the 15:30 IST close, in the 15:40 download",
    "delivery": "NSE evening file, loaded about 19:20 IST",
    "bulk_deals": "NSE evening file, loaded about 19:20 IST",
    "fii_dii": "NSE evening figures, loaded about 19:20 IST",
    "restrictions": "NSE morning lists, loaded about 08:30 IST",
    "results": "NSE results calendar, refreshed about 08:30 IST",
    "corporate_actions": "NSE corporate actions, refreshed about 08:30 IST",
}
LABELS = {
    "price": "daily prices",
    "delivery": "delivery",
    "bulk_deals": "bulk and block deals",
    "fii_dii": "FII/DII flows",
    "restrictions": "exchange watch lists (ASM/GSM)",
    "results": "results dates",
    "corporate_actions": "corporate actions",
}


def _day(d: date) -> str:
    return d.strftime("%a %d %b")


def _row(
    key: str, state: str, latest: date | None, expected: date | None, detail: str, **extra: Any
) -> dict[str, Any]:
    behind = None
    if latest is not None and expected is not None and latest < expected:
        behind = ms.trading_days_between(latest, expected)
    return {
        "key": key,
        "label": LABELS[key],
        "state": state,
        "latest": latest.isoformat() if latest else None,
        "expected": expected.isoformat() if expected else None,
        "trading_days_behind": behind,
        "publishes": PUBLISHES[key],
        "detail": detail,
        **extra,
    }


# ------------------------------------------------------------------------------------------ the timing rules


def expected_and_due(now: datetime, *, morning: bool = False) -> tuple[date, date]:
    """(expected, due) for one source at `now`: the newest day it should have, and the newest day that
    is already overdue. Evening sources: the app's price rule. Morning sources: today from 08:30,
    overdue from 09:30."""
    if not morning:
        return bar_freshness.expected_session(now), bar_freshness.due_session(now)
    local = now.astimezone(ms.IST)
    today = local.date()
    if ms.is_trading_day(today) and local.time() >= MORNING_LOAD:
        expected = today
        due = today if local.time() >= MORNING_GRACE else ms.previous_trading_day(today)
    else:
        expected = due = (
            ms.previous_trading_day(today) if ms.is_trading_day(today) else _last_trading_day(today)
        )
    return expected, due


def _last_trading_day(day: date) -> date:
    """`day` itself when it is a trading day, else the trading day before it."""
    return day if ms.is_trading_day(day) else ms.previous_trading_day(day)


def classify_dated(latest: date | None, expected: date, due: date) -> str:
    """The pure timing answer for a source that is stamped with the day it describes."""
    if latest is None:
        return UNAVAILABLE
    if latest >= expected:
        return OK
    if latest >= due:
        return EXPECTED_LAG
    return STALE


def _timing_detail(state: str, latest: date | None, expected: date, due: date, key: str) -> str:
    if state == UNAVAILABLE:
        return "Nothing is stored for this source."
    assert latest is not None
    if state == OK:
        return f"Up to date: the latest day is {_day(latest)}."
    if state == EXPECTED_LAG:
        return (
            f"Latest day is {_day(latest)}. {_day(expected)} is not due yet ({PUBLISHES[key]}): "
            "the normal publication delay, not a fault."
        )
    n = ms.trading_days_between(latest, due)
    return f"Latest day is {_day(latest)}, but {_day(due)} was already due: {n} trading day(s) overdue."


# --------------------------------------------------------------------------------------------- the sources


def _price(db: Session, now: datetime) -> dict[str, Any]:
    from swing_trade_ml.services import scan_readiness

    expected, due = expected_and_due(now)
    ts = db.execute(select(func.max(Candle.ts)).where(Candle.interval == "day")).scalar_one_or_none()
    latest = ts.astimezone(ms.IST).date() if ts else None
    state = classify_dated(latest, expected, due)
    detail = _timing_detail(state, latest, expected, due, "price")
    extra: dict[str, Any] = {}
    if state == OK:
        stocks = scan_readiness.scan_stocks(db)
        have = scan_readiness._has_bar(db, list(stocks), expected)
        extra = {"stocks": len(stocks), "with_price": len(have)}
        if stocks and len(have) / len(stocks) < MIN_PRICE_COVERAGE:
            state = INCOMPLETE
            detail = f"{len(have)} of {len(stocks)} stocks have the {_day(expected)} price."
    return _row("price", state, latest, expected, detail, **extra)


def _rows_per_day(db: Session, column, upto: date, days: int = 6) -> list[tuple[date, int]]:
    rows = db.execute(
        select(column, func.count())
        .where(column <= upto)
        .group_by(column)
        .order_by(column.desc())
        .limit(days)
    ).all()
    return [(d, int(n)) for d, n in rows]


def _delivery(db: Session, now: datetime) -> dict[str, Any]:
    expected, due = expected_and_due(now)
    per_day = _rows_per_day(db, DailyDelivery.trade_date, expected)
    latest = per_day[0][0] if per_day else None
    state = classify_dated(latest, expected, due)
    detail = _timing_detail(state, latest, expected, due, "delivery")
    extra: dict[str, Any] = {}
    if per_day:
        extra["rows_latest_day"] = per_day[0][1]
        usual = [n for _, n in per_day[1:]]
        if state in (OK, EXPECTED_LAG) and usual and per_day[0][1] < MIN_ROW_SHARE * statistics.median(usual):
            state = INCOMPLETE
            detail = (
                f"The {_day(per_day[0][0])} file has {per_day[0][1]} rows; the usual is about "
                f"{int(statistics.median(usual))}."
            )
    return _row("delivery", state, latest, expected, detail, **extra)


def _bulk_deals(db: Session, now: datetime) -> dict[str, Any]:
    expected, due = expected_and_due(now)
    latest = db.execute(
        select(func.max(BlockDeal.trade_date)).where(BlockDeal.trade_date <= expected)
    ).scalar_one_or_none()
    state = classify_dated(latest, expected, due)
    return _row(
        "bulk_deals", state, latest, expected, _timing_detail(state, latest, expected, due, "bulk_deals")
    )


def _fii_dii(db: Session, now: datetime) -> dict[str, Any]:
    expected, due = expected_and_due(now)
    latest = db.execute(
        select(func.max(InstitutionalFlow.trade_date)).where(InstitutionalFlow.trade_date <= expected)
    ).scalar_one_or_none()
    state = classify_dated(latest, expected, due)
    detail = _timing_detail(state, latest, expected, due, "fii_dii")
    if latest is not None and state in (OK, EXPECTED_LAG):
        categories = set(
            db.execute(
                select(InstitutionalFlow.category).where(InstitutionalFlow.trade_date == latest)
            ).scalars()
        )
        if not {"FII", "DII"} <= categories:
            state = INCOMPLETE
            have = ", ".join(sorted(categories)) or "no category"
            detail = f"The {_day(latest)} figures have only {have}; FII and DII are both needed."
    return _row("fii_dii", state, latest, expected, detail)


def _restrictions(db: Session, now: datetime) -> dict[str, Any]:
    expected, due = expected_and_due(now, morning=True)
    latest = db.execute(
        select(func.max(TradingRestriction.as_of)).where(TradingRestriction.as_of <= expected)
    ).scalar_one_or_none()
    state = classify_dated(latest, expected, due)
    detail = _timing_detail(state, latest, expected, due, "restrictions")
    if latest is not None and state in (OK, EXPECTED_LAG):
        kinds = set(
            db.execute(select(TradingRestriction.kind).where(TradingRestriction.as_of == latest)).scalars()
        )
        if not {"ASM", "GSM"} <= kinds:
            state = INCOMPLETE
            detail = (
                f"The {_day(latest)} lists have only {', '.join(sorted(kinds))}; ASM and GSM are both needed."
            )
    return _row("restrictions", state, latest, expected, detail)


def _morning_run(runs: dict[str, dict[str, Any]] | None) -> dict[str, Any] | None:
    """The last recorded run of the morning feed job, or None when it is not known (no record, or the record
    store could not be read: then nothing is assumed)."""
    if runs is None:
        from swing_trade_ml.workers import job_runs

        runs, _available = job_runs.read_runs()
    return runs.get(MORNING_JOB)


def _feed_ran_since(run: dict[str, Any] | None, expected: date) -> tuple[bool, str | None]:
    """(ran fine on or after `expected`, plain note when it did not): the feed's own run record, not the dates."""
    if not run or not run.get("last_finished_at"):
        return False, "no record of the morning load running"
    try:
        finished = datetime.fromisoformat(str(run["last_finished_at"])).astimezone(ms.IST)
    except ValueError:
        return False, "the record of the morning load cannot be read"
    if run.get("last_status") != "ok":
        return False, f"the morning load failed on {_day(finished.date())}"
    if finished.date() < expected:
        return False, f"the morning load last ran on {_day(finished.date())}"
    return True, None


def _events(
    db: Session, now: datetime, kind: str, key: str, runs: dict[str, dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Results dates / corporate actions: forward-looking dates, topped up each morning. Judged by when
    a new date last arrived and whether any date still lies ahead. A long quiet spell is only a fault when
    the morning load did not run (or failed): a load that ran and found nothing new is `ok_quiet`."""
    expected, _ = expected_and_due(now, morning=True)
    created = db.execute(
        select(func.max(UpcomingEvent.created_at)).where(UpcomingEvent.kind == kind)
    ).scalar_one_or_none()
    if created is None:
        return _row(key, UNAVAILABLE, None, expected, "No dates of this kind are stored.")
    arrived = created.astimezone(ms.IST).date()
    ahead = db.execute(
        select(func.count())
        .select_from(UpcomingEvent)
        .where(UpcomingEvent.kind == kind, UpcomingEvent.event_date >= expected)
    ).scalar_one()
    quiet = ms.trading_days_between(arrived, expected) if arrived < expected else 0
    quiet_but_ran = False
    if quiet > EVENT_MAX_QUIET_TRADING_DAYS:
        ran, why_not = _feed_ran_since(_morning_run(runs), expected)
        if not ran:
            return _row(
                key,
                STALE,
                arrived,
                expected,
                f"No new date has arrived since {_day(arrived)} ({quiet} trading days) and {why_not}: "
                "the morning load may have stopped.",
                dates_ahead=int(ahead),
            )
        quiet_but_ran = True
    if not ahead:
        return _row(
            key,
            INCOMPLETE,
            arrived,
            expected,
            "Dates are stored, but none lies ahead: the calendar looks empty from today on.",
            dates_ahead=0,
        )
    if quiet_but_ran:
        return _row(
            key,
            OK_QUIET,
            arrived,
            expected,
            f"The morning load ran and found nothing new since {_day(arrived)} ({quiet} trading days); "
            f"{int(ahead)} date(s) ahead.",
            dates_ahead=int(ahead),
        )
    return _row(
        key,
        OK,
        arrived,
        expected,
        f"{int(ahead)} date(s) ahead; the newest arrived on {_day(arrived)}.",
        dates_ahead=int(ahead),
    )


def evaluate(
    db: Session, now: datetime | None = None, runs: dict[str, dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """Every source, classified. Read only; one source failing to read says so and never hides the others."""
    now = now or datetime.now(ms.IST)
    out: list[dict[str, Any]] = []
    for key, fn in (
        ("price", lambda: _price(db, now)),
        ("delivery", lambda: _delivery(db, now)),
        ("bulk_deals", lambda: _bulk_deals(db, now)),
        ("fii_dii", lambda: _fii_dii(db, now)),
        ("restrictions", lambda: _restrictions(db, now)),
        ("results", lambda: _events(db, now, "results", "results", runs)),
        ("corporate_actions", lambda: _events(db, now, "corporate_action", "corporate_actions", runs)),
    ):
        try:
            with db.begin_nested():  # a database error here must not abort the transaction for the rest
                out.append(fn())
        except Exception as exc:  # noqa: BLE001 - one unreadable source must not hide the rest
            out.append(_row(key, UNAVAILABLE, None, None, f"Could not be read ({exc.__class__.__name__})."))
    return out


# ------------------------------------------------------------------------------------- the daily-check rows

#: The check names the daily check already used for the three side feeds, kept so history reads the same.
CHECK_NAMES = {
    "delivery": "Feed: delivery",
    "bulk_deals": "Feed: bulk and block deals",
    "fii_dii": "Feed: FII/DII flows",
    "restrictions": "Feed: exchange watch lists (ASM/GSM)",
    "results": "Feed: results dates",
    "corporate_actions": "Feed: corporate actions",
}


def checks(
    db: Session, now: datetime | None = None, runs: dict[str, dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """One daily-check row per side source (prices have their own rows). An expected lag is information;
    stale and unavailable fail the row; incomplete is a warning."""
    from swing_trade_ml.services.brain_weekly_health import _check

    rows = []
    for src in evaluate(db, now, runs):
        if src["key"] not in CHECK_NAMES:
            continue
        name, state = CHECK_NAMES[src["key"]], src["state"]
        detail = src["detail"]
        if state in (OK, OK_QUIET):
            rows.append(_check(name, True, detail))
        elif state == EXPECTED_LAG:
            rows.append(_check(name, True, detail, "info"))
        elif state == INCOMPLETE:
            rows.append(_check(name, False, detail, "warn"))
        else:
            rows.append(_check(name, False, detail))
    return rows


def attention_lines(sources: list[dict[str, Any]]) -> list[str]:
    """Plain lines for the ops digest: only what needs a look (an expected lag says nothing)."""
    return [
        f"{s['label'].capitalize()}: {s['detail']}"
        for s in sources
        if s["state"] in NEEDS_A_LOOK
        # Late or missing prices already have their own digest line ("Market data is behind...").
        and not (s["key"] == "price" and s["state"] in (STALE, UNAVAILABLE))
    ]


__all__ = [
    "CHECK_NAMES",
    "EXPECTED_LAG",
    "INCOMPLETE",
    "NEEDS_A_LOOK",
    "OK",
    "OK_QUIET",
    "STALE",
    "STATES",
    "UNAVAILABLE",
    "attention_lines",
    "checks",
    "classify_dated",
    "evaluate",
    "expected_and_due",
]
