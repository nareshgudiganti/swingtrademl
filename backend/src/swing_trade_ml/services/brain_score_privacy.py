# ruff: noqa: E501 (long explanatory lines)
"""The Brain's scores are the owner's only (owner, 29 and 30 Dec 2026; V3-E-06 pull request 0).

The one place that says what "a Brain score" is and takes it out of an answer before it leaves the server. A
non-owner keeps the Brain's word, its plan and its number-free reasons. They never get:

- the score itself, its measured record, its history, or the buy level it is held against;
- a place in the ranking the scores give (it says how one stock's score compares with the others);
- a sentence that quotes any of those.

Not covered, on purpose: scores of the version 1 models and the per-horizon model records. Those are separate
numbers with their own access rules (`stock_intelligence.MEMBER_SCORE_SOURCES`, `plans.strategy_visible`).

Display only: every stored row, word, decision, order and module is untouched.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from swing_trade_ml.core.strategy_policy import is_staged

#: Said in place of a missing score, so a screen never claims that the model gave none.
NOT_SHOWN: dict[str, str] = {"code": "owner_only", "text": "The Brain's score is not shown on this account."}
NO_BUY_LEVEL: dict[str, None] = {"value": None, "source": None}
BELOW_LEVEL_LINE = "Its score is below the Brain's buy level."
SCORES_DISAGREE = "Some scores do not agree between places. The figures are shown to the owner only."
WEAK_SIGNALS_LINE = "The signals are weak or disagree."

SCORE_PICKED_SETS = frozenset({"brain_top5", "brain_over_80"})  # brain/trial_journal.py::picks_for

_BELOW_LEVEL = re.compile(r"^(?:Model score|Calibrated chance) \d+%? is below the ", re.IGNORECASE)
_WEAK_SIGNALS = re.compile(r"^The signals are weak or disagree\b", re.IGNORECASE)
# The words the Brain's sentences use around a score. A sentence with one of them AND a digit quotes a score, or
# may: it is left out (fails toward hiding).
_SCORE_WORDS = re.compile(
    r"\b(?:scor(?:e|es|ed|ing)|confidence|chances?|probabilit(?:y|ies)|buy level|conviction)\b", re.IGNORECASE
)
_DATA_QUALITY = re.compile(r"\bquality score\b", re.IGNORECASE)  # how good the price data is: not a stock's score
# The calibrated evidence (brain M06 and M08) states the chance, the result expected from it and how the model did
# near that chance. Each part leads back to the score, so a text holding any of them is left out whole.
_CALIBRATED = re.compile(r"Calibrated chance of|Combined score \d|months no model had seen", re.IGNORECASE)
_ORPHAN = re.compile(r"^(?:This|It) is a ranking, not a (?:probability|chance)\.?$", re.IGNORECASE)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def public_line(line: Any) -> str | None:
    """One stored sentence or paragraph without any score, or None when nothing is left of it."""
    if not isinstance(line, str):
        return None
    text = line.strip()
    if _BELOW_LEVEL.match(text):
        return BELOW_LEVEL_LINE
    if _WEAK_SIGNALS.match(text):
        return WEAK_SIGNALS_LINE
    if _CALIBRATED.search(text):
        return None
    kept = [
        s
        for s in _SENTENCE_END.split(text)
        if not _ORPHAN.match(s) and not (re.search(r"\d", s) and _SCORE_WORDS.search(_DATA_QUALITY.sub("", s)))
    ]
    return " ".join(kept).strip() or None


def public_lines(lines: Iterable[Any] | None) -> list[str]:
    out: list[str] = []
    for line in lines or ():
        shown = public_line(line)
        if shown is not None and shown not in out:
            out.append(shown)
    return out


def _public_items(items: Iterable[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    """`why_not` and `what_would_change` items: their own text and detail follow the same rule."""
    out = []
    for item in items or ():
        text = public_line(item.get("text"))
        if text is None:
            continue
        shown = {**item, "text": text}
        if "detail" in shown:
            shown["detail"] = public_line(shown["detail"])
        out.append(shown)
    return out


def public_decision(out: dict[str, Any]) -> dict[str, Any]:
    """A decision as an API sends it (run, why, changes, stock brief), without its score. Only keys the answer
    already has are changed. Call it last: `why_not` and `what_would_change` are worked out from the stored
    lines and are cleaned here. Mutates and returns `out`."""
    if out.get("confidence") is not None and "no_score_reason" in out:
        out["no_score_reason"] = dict(NOT_SHOWN)
    for key in ("confidence", "honest_score", "model_rank", "rank_shared", "rank", "rank_of", "score_kind"):
        if key in out:
            out[key] = None
    if "buy_level" in out:
        out["buy_level"] = dict(NO_BUY_LEVEL)
    if "reasons" in out:
        out["reasons"] = public_lines(out["reasons"])
    for key in ("evidence_text", "downgrade_reason"):
        if key in out:
            out[key] = public_line(out[key])
    for key in ("why_not", "what_would_change"):
        if key in out:
            out[key] = _public_items(out[key])
    return out


def is_brain_strategy(strategy: Any) -> bool:
    return is_staged(strategy)


def public_signal(out: dict[str, Any]) -> dict[str, Any]:
    """A signal of the Brain strategy as an API sends it, without the score it was made from. `features` holds
    the score's inputs and the owner's decision ids, so it is emptied. Mutates and returns `out`."""
    for key in ("confidence", "model_score", "score"):
        if key in out:
            out[key] = None
    if "features" in out:
        out["features"] = {}
    for key in ("reason", "rejection_reason"):
        if key in out:
            out[key] = public_line(out[key])
    return out


def public_learning(report: dict[str, Any]) -> dict[str, Any]:
    """The learning report without its table by score band: a band of one idea is that idea's score. A copy,
    because the report is kept and reused for the owner."""
    return {**report, "by_band": []}


def public_daily_check(record: dict[str, Any]) -> dict[str, Any]:
    """A stored daily check without the scores its score comparison quotes: it still says that they disagree, and
    for which stocks. The trial's counts lose the two sets picked by score (how many scored 80 or more). Every
    other check is health and counts, and is unchanged. A copy."""
    from swing_trade_ml.services.brain_daily_check import CONSISTENCY_CHECK

    checks = [
        {**c, "detail": SCORES_DISAGREE} if c.get("name") == CONSISTENCY_CHECK and not c.get("ok") else c
        for c in record.get("checks") or []
    ]
    out = {**record, "checks": checks}
    trial = record.get("trial")
    if isinstance(trial, dict) and isinstance(trial.get("sets"), dict):
        out["trial"] = {**trial, "sets": {k: v for k, v in trial["sets"].items() if k not in SCORE_PICKED_SETS}}
    return out


__all__ = [
    "BELOW_LEVEL_LINE",
    "NOT_SHOWN",
    "WEAK_SIGNALS_LINE",
    "is_brain_strategy",
    "public_daily_check",
    "public_decision",
    "public_learning",
    "public_line",
    "public_lines",
    "public_signal",
]
