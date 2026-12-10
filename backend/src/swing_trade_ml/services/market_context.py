"""One market-context record for a brain run: the mode, its reason and the key inputs it was judged on.

Mode and reason are the run's own stored banner. The inputs (NIFTY close and trend, volatility, breadth, FII
flows, VIX) are read point in time, as of the run's own date, from the same stored feeds and the same
plain-facts function the market judge (M10) uses, through the same dated reader the brain used (no
look-ahead). They are NOT today's live read: a screen that shows this block shows the market as the run saw
it. An input the feeds cannot give is `None` with its name in `not_available`, never a fall-back to another
source. Read only; no decision depends on it.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any

from sqlalchemy.orm import Session

from swing_trade_ml.brain.modules.m10_market import judge
from swing_trade_ml.brain.reader import DatedReader
from swing_trade_ml.db.models.brain import BrainRun

LABEL = "As read for this run (the market data up to the run's own date)"
INPUT_NAMES = ("index_close", "trend", "volatility", "breadth_pct", "fii_net_5d_cr", "vix")
_CACHE: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()
_CACHE_SIZE = 16  # a finished run's inputs never change


def _empty() -> dict[str, Any]:
    return dict.fromkeys(INPUT_NAMES)


def _inputs(db: Session, run: BrainRun) -> dict[str, Any]:
    out = _empty()
    try:
        reader = DatedReader(db, as_of=run.as_of, live=bool(run.live))
        found = judge.inputs_from(reader)
        facts = judge.market_facts(found)
        closes = found.index_close.dropna()
        out["index_close"] = float(closes.iloc[-1]) if not closes.empty else None
        for name in ("trend", "volatility"):
            out[name] = None if facts.get(name) in (None, "unknown") else facts[name]
        for name in ("breadth_pct", "fii_net_5d_cr", "vix"):
            out[name] = facts.get(name)
    except Exception:  # noqa: BLE001 - a feed that cannot be read is "not available", never another source
        return _empty()
    return out


def market_context(db: Session, run: BrainRun) -> dict[str, Any]:
    """Mode, reason and key inputs for one run. `reason` is the stored banner headline; the caller decides how
    much of it a viewer may read (the owner's typed pause text is the owner's)."""
    key = (run.id, str(run.finished_at))
    inputs = _CACHE.get(key)
    if inputs is None:
        inputs = _inputs(db, run)
        _CACHE[key] = inputs
        while len(_CACHE) > _CACHE_SIZE:
            _CACHE.popitem(last=False)
    return {
        "run_id": run.id,
        "as_of": run.as_of,
        "mode": run.banner_mode,
        "reason": run.banner_headline,
        "label": LABEL,
        "inputs": dict(inputs),
        "not_available": [n for n in INPUT_NAMES if inputs[n] is None],
    }
