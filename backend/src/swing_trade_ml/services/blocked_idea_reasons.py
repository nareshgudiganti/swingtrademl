# ruff: noqa: E501
"""Why the Brain's practice ideas were blocked, read back in plain terms (diagnostic only).

The practice record keeps one tag for every blocked idea (`BRAIN_RISK_CHECK`, strategies/brain.py), so "252
blocked by limits" does not say which limit. The answer is already stored in words on the brain decision
(`downgrade_reason`: "Good idea, but the risk check said no: <the risk gate's sentence>").

There is ONE recogniser for those sentences: `services/what_would_change.py` (the same one `why_not_trade` uses),
so this page can never name a different rule than the idea's own "what would change" lines. This module only groups
its answers. The room an idea needed appears only where the stored sentence states it (inside that line's text);
otherwise the line says nothing about room, and this module never works one out.

READ ONLY. It changes no decision, no limit and no stored row, and touches no frozen file. A blocked idea is
never a completed outcome: it is counted here apart from what the gate counts.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.db.models.brain import BrainDecision
from swing_trade_ml.services.what_would_change import what_would_change
from swing_trade_ml.strategies import brain as brain_strategy

IST = ZoneInfo("Asia/Kolkata")
NOT_STATED = "not_stated"


def classify(decision: BrainDecision, banner_mode: str | None = None) -> dict:
    """{key, text} of the rule that blocked this idea: the first "what would change" line, which is the
    deciding reason. `text` says what would have to be true (and the room, when the stored sentence states it)."""
    items = what_would_change(decision, banner_mode=banner_mode)
    if not items:
        return {"key": NOT_STATED, "text": "The stored reason does not name which limit blocked it."}
    return {"key": items[0]["key"], "text": items[0]["text"]}


def blocked_decisions(db: Session, day: date, book: str) -> tuple[list[BrainDecision], str | None]:
    """The blocked practice ideas of one IST day's latest finished live nightly run, and that run's banner."""
    run = brain_strategy.todays_run(db, day, book)
    if run is None:
        return [], None
    rows = db.execute(select(BrainDecision).where(BrainDecision.run_id == run.id)).scalars()
    return [d for d in rows if brain_strategy.blocked_by_risk(d)], run.banner_mode


def summary(db: Session, book: str, days: int = 14, today: date | None = None) -> dict:
    """Blocked ideas per day, grouped by rule key. Counted apart from placeable and finished ideas."""
    today = today or datetime.now(IST).date()
    out_days: list[dict] = []
    total: Counter[str] = Counter()
    examples: dict[str, str] = {}  # first seen across the days (newest first); kept for compatibility
    by_day: dict[str, dict[str, str]] = {}  # day -> rule -> example from that day's run
    for back in range(days):
        day = today - timedelta(days=back)
        if day.weekday() >= 5:
            continue
        found, banner = blocked_decisions(db, day, book)
        if not found:
            continue
        by_rule: Counter[str] = Counter()
        day_examples: dict[str, str] = {}
        for d in found:
            c = classify(d, banner)
            by_rule[c["key"]] += 1
            day_examples.setdefault(c["key"], c["text"])
            examples.setdefault(c["key"], c["text"])
        total.update(by_rule)
        by_day[day.isoformat()] = day_examples
        out_days.append(
            {
                "day": day.isoformat(),
                "blocked": len(found),
                "by_rule": dict(by_rule.most_common()),
                "example_by_rule": day_examples,  # this day's own wording and numbers
            }
        )
    return {
        "book": book,
        "blocked_total": sum(total.values()),
        "by_rule": dict(total.most_common()),
        "example_by_rule": examples,
        "example_by_rule_by_day": by_day,
        "days": out_days,
        "note": (
            "Blocked ideas are recorded and scored like any idea, but never count toward the 30 finished ideas "
            "and are not completed outcomes. The rule names come from the one recogniser the idea pages use; "
            "this changes nothing."
        ),
    }


def day_line(db: Session, day: date, book: str) -> str | None:
    """One plain sentence for the daily check: how many ideas each rule blocked that day."""
    found, banner = blocked_decisions(db, day, book)
    if not found:
        return None
    counts = Counter(classify(d, banner)["key"] for d in found)
    parts = "; ".join(f"{n} by {key.replace('_', ' ')}" for key, n in counts.most_common())
    return f"Blocked ideas, by rule: {parts}."


__all__ = ["blocked_decisions", "classify", "day_line", "summary"]
