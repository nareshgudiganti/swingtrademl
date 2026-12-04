"""Market mode for each session of a run, with where it came from (#284 G5).

Built on `brain.market_mode_history.history_for`: a mode the brain recorded that day wins; otherwise (if
allowed) the point-in-time M10 mode is derived; a day with neither is `unknown` and left out of `modes`, never
guessed. Read-only: no write, no table.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

SOURCES = ("recorded", "derived", "unknown")


@dataclass(frozen=True)
class ModeHistory:
    modes: dict[str, str]  # session ISO -> mode; unknown sessions are absent
    sources: dict[str, str]  # session ISO -> recorded | derived | unknown

    def counts(self) -> dict[str, int]:
        return {s: sum(1 for v in self.sources.values() if v == s) for s in SOURCES}

    def limitations(self) -> tuple[str, ...]:
        from swing_trade_ml.brain.market_mode_history import DERIVED_LIMITS

        return tuple(DERIVED_LIMITS) if self.counts()["derived"] else ()


def modes_for_sessions(db: Any, sessions: Sequence[str], *, derive: bool = True) -> ModeHistory:
    from swing_trade_ml.brain import market_mode_history as mmh

    days = {s: date.fromisoformat(s) for s in sessions}
    found = mmh.history_for(db, list(days.values()), derive=derive)
    modes: dict[str, str] = {}
    sources: dict[str, str] = {}
    for s, day in days.items():
        if day in found:
            modes[s], sources[s] = found[day]
        else:
            sources[s] = "unknown"
    return ModeHistory(modes=modes, sources=sources)
