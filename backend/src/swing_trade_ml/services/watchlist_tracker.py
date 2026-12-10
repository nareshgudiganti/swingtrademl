"""Groww Tracker: pure maths for the personal watchlist tracker.

Read-only and display-only. Nothing in trading, sizing, exits, limits or the
brain reads this. No database here, so every rule is unit-testable.
"""

from __future__ import annotations

from datetime import date, datetime

from swing_trade_ml.core.market_session import IST, trading_days_between
from swing_trade_ml.core.market_session import is_trading_day as ms_is_trading_day

HORIZON_DAYS = 15
STOP_WARN_PCT = -3.0  # within 1 point of the -4% stop, or beyond it
TARGET_PCT = 5.0  # the half-out level
TIME_WARN_DAYS = 13
WEAK_SCORE_DROP = -10.0


def ist_date(ts: datetime) -> date:
    """Daily candles are stamped IST midnight (18:30 UTC the day before): always convert."""
    return ts.astimezone(IST).date()


def return_pct(entry: float | None, last: float | None) -> float | None:
    if entry is None or last is None or entry <= 0:
        return None
    return (last / entry - 1.0) * 100.0


def invested_amount(entry: float | None, quantity: float | None) -> float | None:
    # A zero entry is a real cost (Groww bonus shares): nothing invested, every rupee of the value is profit.
    if entry is None or quantity is None or entry < 0 or quantity <= 0:
        return None
    return entry * quantity


def current_value(last: float | None, quantity: float | None) -> float | None:
    """#685: the holding at the same close the open P&L uses, so value = invested + P&L."""
    if last is None or quantity is None or quantity <= 0:
        return None
    return last * quantity


def totals(rows: list[dict], price_date: str | None) -> dict:
    """#685: invested, value and open P&L of the HELD rows priced on `price_date`, so every rupee is valued at
    one close. Rows on an older close or with no price are counted, not added (mixing dates would mislead)."""
    held = [r for r in rows if r.get("held")]
    valued = [r for r in held if r.get("current_value") is not None]
    same = [r for r in valued if r.get("price_date") == price_date]
    invested = sum(r["invested"] or 0.0 for r in same) if same else None
    value = sum(r["current_value"] for r in same) if same else None
    pnl = value - invested if same else None
    return {
        "price_date": price_date,
        "invested": invested,
        "value": value,
        "pnl": pnl,
        "pnl_pct": (pnl / invested * 100) if same and invested else None,
        "priced": len(same),
        "older_price": len(valued) - len(same),
        "no_price": len(held) - len(valued),
    }


NO_CLOSE_YET = "No closing price for this stock yet"
NOT_MATCHED = "Not matched to an NSE stock yet"


def profit_amount(entry: float | None, last: float | None, quantity: float | None) -> float | None:
    if entry is None or last is None or quantity is None or entry < 0 or quantity <= 0:
        return None
    return (last - entry) * quantity


def today_pct(closes: list[tuple[date, float]]) -> float | None:
    """Last close vs the one before it (oldest first)."""
    if len(closes) < 2 or closes[-2][1] <= 0:
        return None
    return (closes[-1][1] / closes[-2][1] - 1.0) * 100.0


def pick_entry(
    added: date, buy_price: float | None, closes: list[tuple[date, float]]
) -> tuple[float | None, str | None, list[tuple[date, float]]]:
    """(entry price, source, closes from the entry day onward). Closes are oldest first."""
    after = [(d, c) for d, c in closes if d >= added]
    # Zero only ever comes from Groww (a typed price must be above zero): bonus shares cost nothing, and
    # replacing that with a market close would invent a cost. return_pct stays empty for a zero entry.
    if buy_price is not None and buy_price >= 0:
        return buy_price, "your_price", after
    if after:
        return after[0][1], "added_close", after
    return None, None, after


def points(score: float | None) -> float | None:
    """A stored model score (0 to 1) as the 0 to 100 number every screen shows. WEAK_SCORE_DROP is in these
    points, so without this the "score fell" warning could never fire."""
    if score is None:
        return None
    return float(round(score * 100)) if 0 <= score <= 1 else score


def days_done(after: list[tuple[date, float]]) -> int:
    """Trading days since the entry day (0 on that day); only days that have candles count."""
    return max(0, min(len(after) - 1, HORIZON_DAYS))


def today_ist() -> date:
    return datetime.now(IST).date()


def calendar_days(added: date, today: date | None) -> int | None:
    """Trading days from the day it was added up to `today` (0 on the day itself), from the market
    calendar rather than from candles, so a late price feed never makes the day count lag."""
    if today is None or today < added:
        return None
    return trading_days_between(added, today)


def state(ret: float | None, days: int, score_first: float | None, score_today: float | None) -> str:
    """stop > target > time > weak > ok. Missing data never makes it more aggressive."""
    if ret is not None:
        if ret <= STOP_WARN_PCT:
            return "stop"
        if ret >= TARGET_PCT:
            return "target"
    if days >= TIME_WARN_DAYS:
        return "time"
    if score_first is not None and score_today is not None and score_today - score_first <= WEAK_SCORE_DROP:
        return "weak"
    return "ok"


STOP_PCT = -4.0
FULL_TARGET_PCT = 8.0
HALF_OUT_PCT = 5.0

# action kinds (#630, "What to do today")
SELL_ALL = "sell_all"
SELL_REST = "sell_rest"
SELL_HALF = "sell_half"
WATCH = "watch"
HOLD = "hold"


def next_action(
    *,
    ret: float | None,
    day_number: int | None,
    quantity: float | None,
    half_sold: bool,
    brain_word: str | None,
    score_first: float | None,
    score_today: float | None,
) -> dict:
    """What to do with one holding today (#630, owner decisions D2 A and D7 A). Display only.

    The plan's own rules come first (-4% stop, +8% target, half out at +5%, day 15 of 15); then the Brain's
    word (EXIT / REDUCE / MONITOR). A falling 5-day model score only ever says "watch": it never on its own
    says sell. `day_number` is None when the buy date is unknown, which pauses the day-15 rule (D4 D)."""
    qty = int(quantity) if quantity is not None and quantity > 0 else 0
    half = qty // 2 if qty > 1 else qty

    def out(kind: str, shares: int, reason: str) -> dict:
        return {"kind": kind, "shares": shares, "reason": reason}

    if ret is not None and ret <= STOP_PCT:
        return out(SELL_ALL, qty, f"Down {abs(ret):.1f}%, past the 4% stop")
    if ret is not None and ret >= FULL_TARGET_PCT:
        return out(SELL_REST if half_sold else SELL_ALL, qty, f"Up {ret:.1f}%, reached the 8% target")
    if ret is not None and ret >= HALF_OUT_PCT and not half_sold:
        return out(SELL_HALF, half, f"Up {ret:.1f}%, past 5%: take half off")
    if day_number is not None and day_number >= HORIZON_DAYS:
        return out(SELL_ALL, qty, f"Day {HORIZON_DAYS} of {HORIZON_DAYS}: the plan's time is up")
    if brain_word == "EXIT":
        return out(SELL_ALL, qty, "The Brain says EXIT")
    if brain_word == "REDUCE":
        return out(SELL_HALF, half, "The Brain says REDUCE") if not half_sold else out(
            WATCH, 0, "The Brain says REDUCE; half is already sold"
        )
    if brain_word == "MONITOR":
        return out(WATCH, 0, "The Brain says MONITOR")
    if score_first is not None and score_today is not None and score_today - score_first <= WEAK_SCORE_DROP:
        fell = score_first - score_today
        return out(WATCH, 0, f"5-day model score fell {fell:.0f} points since you bought")
    return out(HOLD, 0, "Inside the stop and the target")


# --- how a saved idea turned out (recorded outcome) -------------------------------------------------

TARGET_HIT = "target_hit"
STOP_HIT = "stop_hit"
TIME_EXPIRED = "time_expired"
INCOMPLETE = "incomplete"
PENDING = "pending"
OUTCOME_LABEL = {
    TARGET_HIT: "Target hit",
    STOP_HIT: "Stop hit",
    TIME_EXPIRED: "Time ran out",
    INCOMPLETE: "Incomplete data",
    PENDING: "Not finished yet",
}


def outcome(
    *, added: date, buy_price: float | None, closes: list[tuple[date, float]], last_closed: date
) -> dict:
    """What was RECORDED for a stock saved on `added`, by the tracker's own plan rules on the stored
    daily closes: the -4% stop, the +8% target and day 15 of 15 (the same levels `next_action` uses for
    "sell"). The first close that reaches a level decides it; a stop is read before a target on the
    same close. Pure.

    * `target_hit` / `stop_hit`: a close reached the level and every price day before it is on file;
    * `time_expired`: day 15 closed inside both levels with every price day on file;
    * `incomplete`: a price day the rule needs is missing (or there is no entry price): never guessed;
    * `pending`: day 15 has not closed yet and no level was reached ("Not finished yet").

    Read-only history. It says what happened and never why (#309): no cause is claimed."""
    entry, source, after = pick_entry(added, buy_price, closes)
    base = {"entry_price": entry, "entry_source": source, "resolved_on": None, "day_number": None}
    if entry is None or entry <= 0 or not after:
        return {
            **base,
            "outcome": INCOMPLETE,
            "return_pct": None,
            "missing_days": None,
            "detail": "There is no entry price or no closing price after the day it was saved.",
        }
    first = after[0][0]
    last_day = HORIZON_DAYS - 1  # day 15 of 15 is 14 trading days after the entry day
    have = dict(after)

    def day_index(d: date) -> int:
        return trading_days_between(first, d)

    def missing_before(limit: date) -> int:
        """Price days from the entry day up to `limit` that have no stored close."""
        n, d = 0, first
        while d <= limit:
            if d not in have and ms_is_trading_day(d):
                n += 1
            d = date.fromordinal(d.toordinal() + 1)
        return n

    for d, close in after:
        k = day_index(d)
        if k > last_day:
            break
        ret = return_pct(entry, close)
        if ret is None:
            continue
        level = STOP_HIT if ret <= STOP_PCT else TARGET_HIT if ret >= FULL_TARGET_PCT else None
        if level is None:
            continue
        gaps = missing_before(d)
        if gaps:
            return {
                **base,
                "outcome": INCOMPLETE,
                "return_pct": ret,
                "missing_days": gaps,
                "detail": f"A level was reached on {d:%d %b}, but {gaps} earlier price day(s) are missing, "
                "so which level came first cannot be told.",
            }
        return {
            **base,
            "outcome": level,
            "return_pct": ret,
            "missing_days": 0,
            "resolved_on": d.isoformat(),
            "day_number": k + 1,
            "detail": None,
        }

    # No level reached on any stored close. Day 15 closed?
    finish = first
    n = 0
    while n < last_day:
        finish = date.fromordinal(finish.toordinal() + 1)
        if ms_is_trading_day(finish):
            n += 1
    latest = max(d for d, _ in after)
    latest_ret = return_pct(entry, have[latest])
    if last_closed < finish:
        return {
            **base,
            "outcome": PENDING,
            "return_pct": latest_ret,
            "missing_days": None,
            "day_number": min(day_index(latest) + 1, HORIZON_DAYS),
            "detail": None,
        }
    gaps = missing_before(finish)
    if gaps:
        return {
            **base,
            "outcome": INCOMPLETE,
            "return_pct": latest_ret,
            "missing_days": gaps,
            "detail": f"{gaps} price day(s) inside the 15 days are missing, so the outcome cannot be told.",
        }
    return {
        **base,
        "outcome": TIME_EXPIRED,
        "return_pct": return_pct(entry, have[finish]),
        "missing_days": 0,
        "resolved_on": finish.isoformat(),
        "day_number": HORIZON_DAYS,
        "detail": None,
    }


def build_item(
    *,
    symbol: str,
    name: str | None,
    added_at: datetime,
    note: str | None,
    buy_price: float | None,
    candles: list[tuple[date, float]],
    scores: list[tuple[date, float]],
    quantity: float | None = None,
    today: date | None = None,
    buy_date_known: bool = True,
) -> dict:
    """One tracker row. `candles`/`scores` are (IST date, value), oldest first.

    With `buy_date_known` False (a Groww stock first seen without a buy fill, #630 D4 D) the day count is
    not real: `day_number` is None and the day-15 "time" state is paused."""
    added = ist_date(added_at)
    entry, source, after = pick_entry(added, buy_price, candles)
    last = candles[-1][1] if candles else None
    ret = return_pct(entry, last)
    days = days_done(after)
    cal = calendar_days(added, today)
    if cal is not None:
        # Whichever is further along: a missing price day never hides a day that has really passed.
        days = max(days, min(cal, HORIZON_DAYS))
    sc = [(d, s) for d, s in scores if d >= added]
    s_today = sc[-1][1] if sc else None
    s_prev = sc[-2][1] if len(sc) >= 2 else None
    s_first = sc[0][1] if sc else None
    return {
        "symbol": symbol,
        "name": name,
        "added_at": added_at.isoformat(),
        "note": note,
        "buy_price": buy_price,
        "bought_on": added.isoformat(),
        "quantity": quantity,
        "invested": invested_amount(entry, quantity),
        "profit_amount": profit_amount(entry, last, quantity),
        "entry_price": entry,
        "entry_source": source,
        "last_price": last,
        "price_date": candles[-1][0].isoformat() if candles else None,
        "current_value": current_value(last, quantity),
        "price_missing": NO_CLOSE_YET if last is None else None,
        "return_pct": ret,
        "today_pct": today_pct(candles),
        "days_done": days,
        # The day it is on: the day you added it is Day 1. None when the buy date is unknown.
        "day_number": min(days + 1, HORIZON_DAYS) if buy_date_known else None,
        "buy_date_known": buy_date_known,
        "score_today": s_today,
        "score_prev": s_prev,
        "score_delta": (s_today - s_prev) if s_today is not None and s_prev is not None else None,
        "score_first": s_first,
        "scores": [{"date": d.isoformat(), "score": s} for d, s in sc],
        "closes": [{"date": d.isoformat(), "close": c} for d, c in after],
        "state": state(ret, days if buy_date_known else 0, s_first, s_today),
    }


def sale_record(
    *,
    symbol: str,
    name: str | None,
    bought_on: date,
    entry_price: float,
    entry_source: str,
    quantity: float | None,
    sell_price: float,
    sold_on: date,
) -> dict:
    """One row of "Sold records": the realized result of a sale. Pure maths, no database."""
    ret = return_pct(entry_price, sell_price)
    invested = invested_amount(entry_price, quantity)
    profit = profit_amount(entry_price, sell_price, quantity)
    return {
        "symbol": symbol,
        "name": name,
        "bought_on": bought_on.isoformat(),
        "sold_on": sold_on.isoformat(),
        # Day 1 is the day it was bought, as on the open tracker.
        "days_held": trading_days_between(bought_on, sold_on) + 1 if sold_on >= bought_on else 1,
        "entry_price": entry_price,
        "entry_source": entry_source,
        "sell_price": sell_price,
        "quantity": quantity,
        "invested": invested,
        "return_pct": ret,
        "profit_amount": profit,
        "result": None if ret is None else ("win" if ret > 0 else "loss" if ret < 0 else "flat"),
    }
