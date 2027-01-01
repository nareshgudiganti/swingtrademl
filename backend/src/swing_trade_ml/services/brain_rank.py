"""Where each idea of one Brain run stands by its score (V3-D-03). No database access.

- Only ideas are ranked, never holdings, and only against scores of the same source (`score_source`).
- No score, or no recorded source, means no rank: the number is then not a model score.
- Equal scores share a place: 1, 2, 2, 4.
- Give it every idea of the run, before any filter, so a filter never changes a place.

A rank is an order, not a chance of profit. It comes from the Brain's score, so it is the owner's only
(services/brain_score_privacy.py). A list that must hold an exact number of stocks needs a strict order and
does not use this.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class Rank:
    place: int  # 1 = highest score
    out_of: int  # ideas of the run with a score of the same source
    shared: bool  # another idea has the same score
    score_source: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def ranks(decisions: Iterable[Any]) -> dict[Any, Rank]:
    """Decision id -> rank. An idea without a comparable score is not in the answer."""
    groups: dict[str, list[Any]] = {}
    for d in decisions:
        if d.kind == "idea" and d.confidence is not None and d.score_source:
            groups.setdefault(d.score_source, []).append(d)
    out: dict[Any, Rank] = {}
    for source, ideas in groups.items():
        scores = sorted((float(d.confidence) for d in ideas), reverse=True)
        first: dict[float, int] = {}
        for place, score in enumerate(scores, start=1):
            first.setdefault(score, place)
        for d in ideas:
            score = float(d.confidence)
            out[d.id] = Rank(first[score], len(scores), scores.count(score) > 1, source)
    return out


def as_sent(run: Any, decisions: Iterable[Any]) -> dict[Any, Rank]:
    """The ranks an API may send for a run. A "why" run looks at one stock only, so it has none: that stock
    would always be number 1 of 1."""
    return {} if run is None or run.kind == "why" else ranks(decisions)


__all__ = ["Rank", "as_sent", "ranks"]
