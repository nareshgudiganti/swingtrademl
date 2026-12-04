"""Plain-English wording for a stored score recipe (#616 row 8). Reads only the stored dict; nothing is
scored, nothing is inferred. A row written before recipes existed has no recipe: "recipe not recorded"."""

from __future__ import annotations

from typing import Any

NOT_RECORDED = "recipe not recorded"

_WHO = {"A": "the classic bot", "B": "the watchlist scorer", "C": "the TradeMind brain"}


def recipe_text(recipe: dict[str, Any] | None) -> str:
    if not recipe:
        return NOT_RECORDED
    who = _WHO.get(str(recipe.get("caller")), "an unnamed scorer")
    parts = [f"Scored by {who}"]
    requested = str(recipe.get("bar_window") or "").split("/", 1)[0]
    if requested.isdigit():
        parts.append(f"{requested} days of prices")
    model = recipe.get("model") or {}
    if model.get("name"):
        parts.append(f"model {model['name']} {model.get('version') or ''}".strip())
    else:
        parts.append("model not recorded")
    return ", ".join(parts)
