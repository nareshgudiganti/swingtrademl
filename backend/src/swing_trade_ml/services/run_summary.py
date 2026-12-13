"""Per-run and per-idea counts the screens used to work out themselves (post-release contract item 1).

Read only and additive: it works on the decisions a run endpoint is already about to return (so the member scrub is
the one the endpoint applied) and changes nothing stored. A value that cannot be known is None, never 0.

- `model_rank` (rank, of, above_buy_level) comes from `what_would_change.model_ranks`, null unless the score is the
  raw model score. `rank_shared` is the competition rank of that same score: equal scores share a place.
- `idea_counts` counts the final words (an owner overrule wins) of the ideas, leaving out a TRADE that is a research
  experiment (not actionable).
- `held_back` counts ideas the brain wanted to trade but the safety limits stopped (its own downgrade from TRADE,
  no owner overrule, `why_not` kind `risk_no_room`), with the most common refusal reason.
- `run_age_sessions` is how many completed trading sessions the run's day is behind the last closed session.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from swing_trade_ml.core.market_session import last_closed_trading_day, trading_days_between

IST = ZoneInfo("Asia/Kolkata")
IDEA_WORDS = ("TRADE", "WATCH", "WAIT", "AVOID")
RISK_SAID_NO = "the risk check said no:"

# A raw model score written as a percentage by the brain's stored lines (the brain is frozen, so the % is taken off
# here). Same pattern as the screens' `withoutScorePercent` in scoreText.ts.
_RAW_SCORE_PCT = re.compile(
    r"\b(model scores?(?: this stock)?|scores this stock|model score|scored|buy level(?: of| to| is)?) "
    r"(\d+(?:\.\d+)?)%(?: to (\d+(?:\.\d+)?)%)?",
    re.IGNORECASE,
)


def without_score_percent(line: str) -> str:
    return _RAW_SCORE_PCT.sub(lambda m: f"{m[1]} {m[2]}" + (f" to {m[3]}" if m[3] else ""), line)


def rank_fields(decisions: Iterable[Any], ranks: Mapping[Any, Any]) -> dict[Any, dict[str, Any]]:
    """Per decision id: {model_rank, rank_shared}, both None when the idea has no comparable model score."""
    scored = [d for d in decisions if d.id in ranks]
    out: dict[Any, dict[str, Any]] = {}
    for d in scored:
        r = ranks[d.id]
        out[d.id] = {
            "model_rank": {"rank": r.position, "of": r.scored, "above_buy_level": r.above_buy_level},
            "rank_shared": 1 + sum(1 for o in scored if float(o.confidence) > float(d.confidence)),
        }
    return out


def _word(d: Mapping[str, Any]) -> str | None:
    return d.get("overruled_word") or d.get("word")


def idea_counts(decisions_out: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    counts = dict.fromkeys(IDEA_WORDS, 0)
    for d in decisions_out:
        if d.get("kind") != "idea":
            continue
        word = _word(d)
        if word == "TRADE" and (d.get("recommendation") or {}).get("actionable") is not True:
            continue  # a TRADE the server does not call actionable is a research experiment, not a new buy
        if word in counts:
            counts[word] += 1
    return counts


def held_back(decisions_out: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    blocked = [
        d
        for d in decisions_out
        if d.get("kind") == "idea"
        and d.get("overruled_word") is None
        and d.get("downgraded_from") == "TRADE"
        and any(i.get("kind") == "risk_no_room" for i in d.get("why_not") or [])
    ]
    tally: dict[str, int] = {}
    for d in blocked:
        _, found, after = (d.get("downgrade_reason") or "").partition(RISK_SAID_NO)
        text = without_score_percent(after.strip().rstrip(".")) if found else ""
        if text:
            tally[text] = tally.get(text, 0) + 1
    top: dict[str, Any] | None = None
    for text, n in tally.items():
        if top is None or n > top["count"]:
            top = {"text": text, "count": n}
    return {"total": len(blocked), "top_reason": top}


def run_age_sessions(as_of: datetime | None, now: datetime | None = None) -> int | None:
    if as_of is None:
        return None
    last = last_closed_trading_day(now or datetime.now(UTC))
    day = as_of.astimezone(IST).date()
    return trading_days_between(day, last) if day < last else 0
