"""One rule for "how did this stock's score move", and the buy level a decision stored (post-release item 2).

Read-only and display-only; pure over the points and lines it is given. The stock page and the Portfolio read
use the SAME functions, so a model switch can never show up as a move, and no screen works it out itself.

* `change_from_trail`: the change between the last two readings of a stock's score line, or a plain state.
* `trend_from_trail`: the short "up 3 days in a row" / "down 2 points over 5 days" read of the latest model.
* `buy_level_from_reasons`: the buy level the Brain wrote on a stored decision ("against a buy level of 60").
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

TREND_POINTS = 5  # the last few readings the trend looks at
_BUY_LEVEL = re.compile(r"buy level(?: of| to| is)?\s+(\d+(?:\.\d+)?)", re.IGNORECASE)


def points(score: float) -> int:
    return round(score * 100)


def _scored(trail: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return [p for p in trail if p.get("score") is not None]


def _point(p: dict[str, Any]) -> dict[str, Any]:
    return {"date": p["date"], "score": float(p["score"]), "model": p.get("model_version")}


def change_from_trail(trail: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """{state, points, from, to}. `state`: "ok" (same model both days) | "new_model" (the model changed
    between the last two readings, so no points are given) | "no_previous" (one reading) | "no_score" (none).
    Points are whole points out of 100 (`to` minus `from`); None unless the state is "ok"."""
    scored = _scored(trail)
    if not scored:
        return {"state": "no_score", "points": None, "from": None, "to": None}
    now = scored[-1]
    if len(scored) < 2:
        return {"state": "no_previous", "points": None, "from": None, "to": _point(now)}
    prev = scored[-2]
    if prev.get("model_version") != now.get("model_version"):
        return {"state": "new_model", "points": None, "from": _point(prev), "to": _point(now)}
    return {
        "state": "ok",
        "points": points(now["score"]) - points(prev["score"]),
        "from": _point(prev),
        "to": _point(now),
    }


def trend_from_trail(trail: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """{kind, days, points} over the last few readings of the LATEST model only (a switch ends the run)."""
    scored = _scored(trail)
    empty = {"kind": None, "days": None, "points": None}
    if not scored:
        return empty
    model = scored[-1].get("model_version")
    week: list[dict[str, Any]] = []
    for p in reversed(scored[-TREND_POINTS:]):
        if p.get("model_version") != model:
            break
        week.append(p)
    week.reverse()
    if len(week) < 2:
        return empty
    run = 0
    for i in range(len(week) - 1, 0, -1):
        if week[i]["score"] > week[i - 1]["score"]:
            run += 1
        else:
            break
    if run >= 2:
        return {"kind": "up_days", "days": run, "points": None}
    delta = points(week[-1]["score"]) - points(week[0]["score"])
    if delta >= 2:
        return {"kind": "delta_up", "days": len(week), "points": delta}
    if delta <= -2:
        return {"kind": "delta_down", "days": len(week), "points": abs(delta)}
    return {"kind": "steady", "days": len(week), "points": None}


def buy_level_from_reasons(reasons: Sequence[Any] | None) -> dict[str, Any]:
    """{value, source}: the buy level (0-100, rounded) named by the decision's own stored lines, else both
    None. Today's setting is never used in its place."""
    for line in reasons or ():
        m = _BUY_LEVEL.search(str(line))
        if m:
            return {"value": round(float(m.group(1))), "source": "stored_reason"}
    return {"value": None, "source": None}
