"""Display-only: "Why is this idea not a TRADE?", worked out once, on the server.

The reasons a WATCH / WAIT / AVOID idea is not a TRADE, in plain words, read ONLY from what is
stored on the decision (its word, reasons, the downgrade and an owner's overrule). Nothing here is
read by the brain, the risk gate or any order path; it never changes a word, a threshold or a pick.

This used to be worked out twice: by the "what would change" lines (what_would_change.py, pinned
to the real rule texts) and again by a regex map in the frontend (whyNotTrade.ts). The two could
disagree. Now the rule behind each stored line is recognised in ONE place
(what_would_change.reason_key) and this module only turns that key into a plain reason `kind`. The
API returns the list as `why_not` on each decision; the screens render it.

Honesty rules (unchanged from the frontend version):
* A stored line that no known rule wrote is shown as stored (kind "other"), never guessed at.
* The raw model score is a ranking, not a chance: a "below the buy level" line is never shown
  with its numbers.
* The account's room, limits and amounts of a risk refusal are never shown (detail None).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from swing_trade_ml.services.what_would_change import RISK_PREFIX, reason_key

EXPLAINED_WORDS = ("WATCH", "WAIT", "AVOID")
NOTHING_STORED = "The brain did not store a reason for this decision."


@dataclass(frozen=True, slots=True)
class _Kind:
    text: str
    show_detail: bool


_KINDS: dict[str, _Kind] = {
    "risk_no_room": _Kind("Not a BUY today. Click this step for the full reasons.", False),
    "risk_not_approved": _Kind("The brain did not approve a new buy today.", False),
    "below_buy_level": _Kind(
        "Its score was not high enough. The brain only buys stocks that rank above its buy level.", False
    ),
    "no_clear_signal": _Kind("The brain had no clear signal to buy this stock today.", False),
    "no_price": _Kind("There was no price data for this stock yet.", False),
    "exchange_watch_list": _Kind(
        "The stock exchange has put this stock on its watch list, so the brain stays away.", True
    ),
    "results_or_event": _Kind(
        "Company results or a similar event is coming up. The brain does not start new trades around these.",
        True,
    ),
    "weak_signals": _Kind("Its signals were weak or pointed in different directions.", False),
    "similar_cases_lost": _Kind("In the past, similar setups lost money on average.", True),
    "careful_market_downtrend": _Kind(
        "The market is in a careful mood and this stock is not in an up-trend.", False
    ),
    "weak_sector": _Kind("Its industry group is not one of the strongest right now.", True),
    "no_setup": _Kind(
        "It did not show a pattern the brain looks for "
        "(a dip in an up-trend, or a breakout with heavy buying).",
        False,
    ),
    "data_not_reliable": _Kind("The price data was not reliable enough today to act on.", True),
    "buys_paused": _Kind("New buys are paused.", True),
    "bad_plan": _Kind("The buy, target and stop prices did not line up, so no trade was suggested.", False),
}

#: what_would_change.reason_key -> the reason kind shown to the customer. A key not listed here (an
#: informational line, or a rule that is only about the day's banner) is not a "why not TRADE" reason.
_KIND_OF_KEY: dict[str, str] = {
    "not_approved": "risk_not_approved",
    "no_risk_gate": "risk_not_approved",
    "below_buy_level": "below_buy_level",
    "chance_too_low": "below_buy_level",
    "no_opinion": "no_clear_signal",
    "signals_not_favourable": "no_clear_signal",
    "no_price": "no_price",
    "exchange_watch_list": "exchange_watch_list",
    "results": "results_or_event",
    "corporate_action": "results_or_event",
    "event": "results_or_event",
    "weak_signals": "weak_signals",
    "similar_cases_lost": "similar_cases_lost",
    "careful_market_falling": "careful_market_downtrend",
    "sector_rank": "weak_sector",
    "sector_unranked": "weak_sector",
    "no_setup": "no_setup",
    "data_not_reliable": "data_not_reliable",
    "data_not_checked": "data_not_reliable",
    "market_data_not_reliable": "data_not_reliable",
    "owner_paused": "buys_paused",
    "bad_plan": "bad_plan",
}

ALL_KINDS = frozenset({*_KINDS, "owner_overrule", "other"})


def _item(kind: str, text: str, detail: str | None) -> dict[str, Any]:
    return {"kind": kind, "text": text, "detail": detail}


def classify_reason(line: str) -> dict[str, Any] | None:
    """One stored line in plain words, or None when no known rule wrote it."""
    if not isinstance(line, str):
        return None
    text = line.strip()
    if text.startswith(RISK_PREFIX) or "risk check said no" in text.lower():
        kind = "risk_no_room"
    else:
        key = reason_key(text)
        kind = _KIND_OF_KEY.get(key) if key else None
    if kind is None:
        return None
    spec = _KINDS[kind]
    return _item(kind, spec.text, line if spec.show_detail else None)


def why_not_trade(d: Mapping[str, Any], *, reason_private: bool = False) -> list[dict[str, Any]]:
    """Why this idea is not a TRADE, from its stored fields only: [] for a TRADE, for a holding word,
    and when the brain stored nothing that says why. `d` has word, reasons, downgraded_from,
    downgrade_reason, overruled_word and overrule_reason (the fields the decision shows, scrubbed
    for a customer). `reason_private` is true for a customer: the owner's reason for an overrule is never
    shown to them, so the line says it is private instead of "No reason was given"."""
    word = d.get("overruled_word") or d.get("word")
    if word not in EXPLAINED_WORDS:
        return []
    reasons = [r for r in (d.get("reasons") or []) if isinstance(r, str)]
    items: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(item: dict[str, Any]) -> None:
        if item["kind"] != "other" and item["kind"] in seen:
            return
        if item["kind"] == "other" and any(i["kind"] == "other" and i["text"] == item["text"] for i in items):
            return
        seen.add(item["kind"])
        items.append(item)

    if d.get("overruled_word"):
        given = (d.get("overrule_reason") or "").strip()
        add(
            _item(
                "owner_overrule",
                f"The owner changed this decision to {d['overruled_word']}.",
                "The reason is private."
                if reason_private
                else (f"Reason given: {given}" if given else "No reason was given."),
            )
        )
    for line in reasons:
        found = classify_reason(line)
        if found:
            add(found)
    downgrade = d.get("downgrade_reason")
    if downgrade and not classify_reason(downgrade):
        add(_item("other", downgrade, None))
    # A WAIT/AVOID straight from the draft (never lowered) keeps its reason first.
    draft_only = not any(i["kind"] != "owner_overrule" for i in items) and not d.get("downgraded_from")
    if draft_only and reasons and reasons[0] and d.get("word") != "TRADE":
        add(_item("other", reasons[0], None))
    return items


__all__ = ["ALL_KINDS", "NOTHING_STORED", "classify_reason", "why_not_trade"]
