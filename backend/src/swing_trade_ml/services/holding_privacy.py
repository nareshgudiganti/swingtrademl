"""Brain explanations without holdings the reader may not see (owner decision, 15 Dec 2026).

The portfolio module (brain/modules/m14_portfolio, frozen) compares each new idea with every open position in
the run's book, whoever owns it, and writes one of two lines:

- "Moves closely with X, which you already hold (60-day correlation ...) — ..."
- "Adds variety: over the last 60 days it moved differently from everything you hold."

For the owner those lines are right and are shown as stored. For anyone else they could name, or be worked
out from, an owner-private holding (the real Zerodha shares, the manual testing book). So a non-owner reads:

- the "moves closely" line only when X was a shared practice holding of the run's book at the run's time
  (a strategy that is not owner-private, `services/plans.owner_private_strategy_ids`), relabelled as
  TradeMind's practice holding, because the reader holds nothing;
- never the "adds variety" line: it is a statement about every holding, private ones included.

Display only: the stored decision, its word and every brain module are untouched. Read only.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from contextvars import ContextVar
from datetime import datetime
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from swing_trade_ml.core.enums import PositionStatus
from swing_trade_ml.db.models.brain import BrainRun
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.trading import Position

_MOVES_WITH = re.compile(r"^Moves closely with (?P<partner>\S+), which you already hold(?P<rest>.*)$", re.S)
_VARIETY = "Adds variety:"
# Anything that reads like a holding line but does not parse cleanly is left out (fails toward hiding).
_LOOKS_LIKE_HOLDING = ("Moves closely with", "which you already hold", "everything you hold")
PRACTICE_LABEL = "which TradeMind's practice portfolio holds"
_CACHE_KEY = "holding_privacy.shared"
_PRIVATE_KEY = "holding_privacy.private_strategies"
_hidden: ContextVar[bool] = ContextVar("holding_privacy_hide_all", default=False)

# The shared holdings themselves, or a function that reads them only when a line needs them.
Shared = frozenset[str] | Callable[[], frozenset[str]]


def _run_time(run: BrainRun) -> datetime:
    return run.started_at or run.as_of


def hide_all(hide: bool) -> None:
    """For this request, whichever database session a page reads with: no holding is shared, practice ones
    included. Set for every request by api/deps.py `require_auth`, which says when."""
    _hidden.set(hide)


def run_quality(run: BrainRun) -> dict[str, Any] | None:
    """The run's data-quality summary. An intraday run looks at the holdings only, so its list of stocks with
    old prices names holdings: left out while holdings are hidden."""
    if _hidden.get() and run.kind == "intraday" and run.quality:
        return {**run.quality, "stale": None}
    return run.quality


def shared_holdings(db: Session, run: BrainRun | None) -> frozenset[str]:
    """Symbols held in the run's book, at the run's time, by a strategy a member may see. Empty when unknown.

    Remembered per database session and run, so a list of one run's decisions asks once."""
    if run is None or db is None or _hidden.get():
        return frozenset()
    cache = db.info.setdefault(_CACHE_KEY, {})
    if run.id in cache:
        return cache[run.id]
    from swing_trade_ml.services.plans import owner_private_strategy_ids

    when = _run_time(run)
    if _PRIVATE_KEY not in db.info:
        db.info[_PRIVATE_KEY] = owner_private_strategy_ids(db)
    private = db.info[_PRIVATE_KEY]
    rows = db.execute(
        select(Instrument.tradingsymbol, Position.strategy_id)
        .join(Instrument, Instrument.id == Position.instrument_id)
        .where(
            Position.mode == run.book,
            Position.entry_at <= when,
            # Still open, or sold after the run. A closed row with no sell time is bad data: not counted, so
            # the line is left out (missing or invalid holding data always hides, never reveals).
            or_(
                and_(Position.exit_at.is_(None), Position.status == PositionStatus.OPEN),
                Position.exit_at > when,
            ),
        )
    ).all()
    out = frozenset(
        sym.upper() for sym, strategy_id in rows if strategy_id is not None and strategy_id not in private
    )
    cache[run.id] = out
    return out


def lazy(db: Session, run: BrainRun | None) -> Callable[[], frozenset[str]]:
    """`shared_holdings(db, run)`, read only if a reason actually names a holding (most do not)."""
    return lambda: shared_holdings(db, run)


def public_holding_lines(reasons: Iterable[str], shared: Shared = frozenset()) -> list[str]:
    """`reasons` as a non-owner may read them: holding lines kept only for a shared practice holding."""
    resolved: list[frozenset[str]] = []

    def is_shared(symbol: str) -> bool:
        if not resolved:
            resolved.append(shared() if callable(shared) else shared)
        return symbol.upper() in resolved[0]

    out: list[str] = []
    for r in reasons:
        if not isinstance(r, str):
            out.append(r)
            continue
        m = _MOVES_WITH.match(r.strip())
        if m:
            if is_shared(m.group("partner")):
                out.append(f"Moves closely with {m.group('partner')}, {PRACTICE_LABEL}{m.group('rest')}")
            continue
        if r.strip().startswith(_VARIETY) or any(marker in r for marker in _LOOKS_LIKE_HOLDING):
            continue
        out.append(r)
    return out


_HOLDING_WORDS = frozenset({"HOLD", "EXIT"})  # answers the Brain gives about a holding only


def without_changed_holdings(record: dict[str, Any]) -> dict[str, Any]:
    """A stored daily check without the holdings among the answers that changed overnight. The counts stay,
    and so do the changed ideas; the check's sentence loses its list of names. A copy."""
    checks = [
        {**c, "detail": str(c.get("detail")).split(": ")[0].rstrip(".") + "."}
        if c.get("name") == "Decision flips"
        else c
        for c in record.get("checks") or []
    ]
    out = {**record, "checks": checks}
    run = record.get("run")
    stability = run.get("stability") if isinstance(run, dict) else None
    if isinstance(stability, dict):
        flips = [f for f in stability.get("flips") or [] if not {f.get("from"), f.get("to")} & _HOLDING_WORDS]
        out["run"] = {**run, "stability": {**stability, "flips": flips}}
    return out


__all__ = [
    "PRACTICE_LABEL",
    "Shared",
    "hide_all",
    "lazy",
    "public_holding_lines",
    "shared_holdings",
    "without_changed_holdings",
]
