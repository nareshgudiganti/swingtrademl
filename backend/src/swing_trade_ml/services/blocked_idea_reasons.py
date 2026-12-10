# ruff: noqa: E501
"""Why the Brain's practice ideas were blocked, read back in plain terms (diagnostic only).

The practice record keeps one tag for every blocked idea (`BRAIN_RISK_CHECK`, strategies/brain.py), so "252
blocked by limits" does not say which limit. The answer is already stored in words on the brain decision
(`downgrade_reason`: "Good idea, but the risk check said no: <the risk gate's sentence>"). This reads those
sentences and sorts them into rule codes, with the room each idea was short of when the sentence says so.

READ ONLY. It changes no decision, no limit and no stored row, and touches no frozen file. A blocked idea is
never a completed outcome: it is counted here apart from what the gate counts.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.db.models.brain import BrainDecision
from swing_trade_ml.strategies import brain as brain_strategy

IST = ZoneInfo("Asia/Kolkata")
PREFIX = "Good idea, but the risk check said no:"
_RUPEES = r"₹([\d,]+)"

# (code, plain words). Order matters: the first pattern that matches wins.
_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("MARKET", "The market mode is no new trades", re.compile(r"market mode is NO NEW TRADES", re.I)),
    (
        "DEFENSIVE_LIMIT",
        "A defensive market approves only the strongest 2 ideas a day",
        re.compile(r"market is defensive, so only", re.I),
    ),
    (
        "DEFENSIVE_SIZE",
        "Half size in a defensive market fell below the minimum position",
        re.compile(r"half size in a defensive market leaves room", re.I),
    ),
    (
        "POSITION_LIMIT",
        "No free position slot",
        re.compile(r"position slot|already hold \d+ positions", re.I),
    ),
    (
        "SECTOR_CAP",
        "The sector limit",
        re.compile(r"sector limit leaves room|same sector was approved first|limit for one sector", re.I),
    ),
    (
        "DEPLOYABLE",
        "The market-conditions limit (how much may be invested)",
        re.compile(r"market-conditions limit leaves room|keeps at most", re.I),
    ),
    ("CASH_FLOOR", "The cash reserve", re.compile(r"less than ₹[\d,]+ in cash", re.I)),
    ("DRAWDOWN", "The 15% drawdown halt", re.compile(r"below its peak", re.I)),
    ("HALTED", "New buys are paused", re.compile(r"New buys are paused", re.I)),
    ("COOLDOWN", "Stopped out recently", re.compile(r"cooling down|Stopped out within", re.I)),
    ("ALREADY_OPEN", "Already held", re.compile(r"already open", re.I)),
    ("DATA", "The data was not reliable", re.compile(r"Data is not reliable|No price for this stock", re.I)),
    ("MIN_POSITION", "Below the minimum position", re.compile(r"minimum position|minimum that keeps", re.I)),
)
_SHORT = re.compile(rf"room for only {_RUPEES}.*?below the {_RUPEES} minimum", re.I | re.S)
_LEAVING = re.compile(rf"leaving {_RUPEES}.*?less than the {_RUPEES} minimum", re.I | re.S)
_WOULD_ONLY = re.compile(rf"would only be {_RUPEES}.*?below the {_RUPEES} minimum", re.I | re.S)
_DEFENSIVE_FACTOR = 0.5  # M07's DEFENSIVE_SIZE_FACTOR; used only to say how much room an idea needed


def _inr(text: str) -> float:
    return float(text.replace(",", ""))


def classify(reason: str | None) -> dict:
    """{code, plain, room_short_inr, needed_before_halving_inr} from a stored risk sentence."""
    text = (reason or "").split(PREFIX, 1)[-1].strip()
    code, plain = "OTHER", "Another limit"
    for c, words, pattern in _PATTERNS:
        if pattern.search(text):
            code, plain = c, words
            break
    short = needed = None
    m = _SHORT.search(text) or _WOULD_ONLY.search(text) or _LEAVING.search(text)
    if m:
        got, minimum = _inr(m.group(1)), _inr(m.group(2))
        short = max(0.0, minimum - got)
        if code == "DEFENSIVE_SIZE":
            needed = minimum / _DEFENSIVE_FACTOR  # room needed BEFORE the halving
    return {
        "code": code,
        "plain": plain,
        "room_short_inr": short,
        "needed_before_halving_inr": needed,
        "text": text[:240],
    }


def blocked_decisions(db: Session, day: date, book: str) -> list[BrainDecision]:
    """The blocked practice ideas of one IST day's latest finished live nightly run."""
    run = brain_strategy.todays_run(db, day, book)
    if run is None:
        return []
    rows = db.execute(select(BrainDecision).where(BrainDecision.run_id == run.id)).scalars()
    return [d for d in rows if brain_strategy.blocked_by_risk(d)]


def summary(db: Session, book: str, days: int = 14, today: date | None = None) -> dict:
    """Blocked ideas per day, sorted by rule. Counted apart from placeable and finished ideas."""
    today = today or datetime.now(IST).date()
    out_days: list[dict] = []
    total: Counter[str] = Counter()
    examples: dict[str, dict] = {}
    for back in range(days):
        day = today - timedelta(days=back)
        if day.weekday() >= 5:
            continue
        found = blocked_decisions(db, day, book)
        if not found:
            continue
        by_rule: Counter[str] = Counter()
        for d in found:
            c = classify(d.downgrade_reason)
            by_rule[c["code"]] += 1
            examples.setdefault(
                c["code"], {k: c[k] for k in ("plain", "room_short_inr", "needed_before_halving_inr", "text")}
            )
        total.update(by_rule)
        out_days.append(
            {"day": day.isoformat(), "blocked": len(found), "by_rule": dict(by_rule.most_common())}
        )
    return {
        "book": book,
        "blocked_total": sum(total.values()),
        "by_rule": dict(total.most_common()),
        "example_by_rule": examples,
        "days": out_days,
        "note": (
            "Blocked ideas are recorded and scored like any idea, but never count toward the 30 finished ideas "
            "and are not completed outcomes. This reads the risk gate's stored sentences; it changes nothing."
        ),
    }


def day_line(db: Session, day: date, book: str) -> str | None:
    """One plain sentence for the daily check: how many ideas each rule blocked that day."""
    found = blocked_decisions(db, day, book)
    if not found:
        return None
    counts = Counter(classify(d.downgrade_reason)["plain"] for d in found)
    parts = "; ".join(f"{n} by: {plain.lower()}" for plain, n in counts.most_common())
    return f"Blocked ideas, by rule: {parts}."


__all__ = ["blocked_decisions", "classify", "day_line", "summary"]
