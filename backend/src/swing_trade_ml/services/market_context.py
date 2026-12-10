"""One market-context record for a brain run: the mode, its reason and the key inputs it was judged on.

Mode and reason are the run's own stored banner. The inputs (NIFTY close and trend, volatility, breadth, FII
flows, VIX) are RECONSTRUCTED, not stored: the brain did not keep them when it decided. They are read again,
as of the run's own date (no look-ahead), from the stored feeds, through the same dated reader and the same
plain-facts function the market judge (M10) uses. So they are never presented as the exact inputs the
decision used: the record says "reconstructed from stored feeds for this run (not stored at decision time)",
names the run and its time (IST), and gives every feed's source, its latest available date and whether it
is missing. An input the feeds cannot give is `None`, flagged missing, never a fall-back to another source.
Read only.
"""

from __future__ import annotations

from collections import OrderedDict
from datetime import date
from typing import Any

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from swing_trade_ml.brain import pit_breadth
from swing_trade_ml.brain.modules.m10_market import judge
from swing_trade_ml.brain.reader import IST, DatedReader
from swing_trade_ml.core.config import settings
from swing_trade_ml.db.models.brain import BrainRun
from swing_trade_ml.db.models.feeds import InstitutionalFlow
from swing_trade_ml.db.models.market import Candle, Instrument

LABEL = "Reconstructed from stored feeds for this run (not stored at decision time)"
INPUT_NAMES = ("index_close", "trend", "volatility", "breadth_pct", "fii_net_5d_cr", "vix")
VIX_SYMBOL = "INDIA VIX"
#: input -> the feed it comes from (name shown to the viewer)
FEED_OF = {
    "index_close": "nifty",
    "trend": "nifty",
    "volatility": "nifty",
    "breadth_pct": "breadth",
    "fii_net_5d_cr": "fii",
    "vix": "vix",
}
SOURCE_OF = {
    "nifty": f"{settings.BENCHMARK_INDEX_SYMBOL} daily candles",
    "vix": f"{VIX_SYMBOL} daily candles",
    "breadth": "watchlist daily candles (share of stocks above their 50-day average)",
    "fii": "institutional flows (FII net buying)",
}
_CACHE: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()
_CACHE_SIZE = 16  # a finished run's inputs never change


def _latest_candle_day(db: Session, symbol: str, upto) -> date | None:
    ts = db.execute(
        select(func.max(Candle.ts))
        .join(Instrument, Instrument.id == Candle.instrument_id)
        .where(Instrument.tradingsymbol == symbol, Candle.interval == "day", Candle.ts <= upto)
    ).scalar()
    return None if ts is None else ts.astimezone(IST).date()


def _latest_flow_day(db: Session, upto) -> date | None:
    return db.execute(
        select(func.max(InstitutionalFlow.trade_date)).where(
            InstitutionalFlow.category == "FII", InstitutionalFlow.trade_date <= upto.astimezone(IST).date()
        )
    ).scalar()


def _facts(**found: Any) -> dict[str, Any]:
    empty = {
        "index_close": pd.Series(dtype=float),
        "vix_close": pd.Series(dtype=float),
        "breadth": pd.Series(dtype=float),
        "fii_net": [],
    }
    return judge.market_facts(judge.MarketInputs(**{**empty, **found}))


def _read_feed(db: Session, run: BrainRun, feed: str) -> tuple[dict[str, Any], date | None]:
    """One feed's inputs and its latest date, as of the run. Raises if the feed cannot be read."""
    reader = DatedReader(db, as_of=run.as_of, live=bool(run.live))
    if feed == "nifty":
        closes = reader.index_closes()
        facts = _facts(index_close=closes)
        clean = closes.dropna()
        values: dict[str, Any] = {"index_close": float(clean.iloc[-1]) if not clean.empty else None}
        for name in ("trend", "volatility"):
            values[name] = None if facts.get(name) in (None, "unknown") else facts[name]
        return values, _latest_candle_day(db, settings.BENCHMARK_INDEX_SYMBOL, run.as_of)
    if feed == "vix":
        facts = _facts(vix_close=reader.vix_closes())
        return {"vix": facts.get("vix")}, _latest_candle_day(db, VIX_SYMBOL, run.as_of)
    if feed == "breadth":
        frame = pit_breadth.load_breadth(db, pd.Timestamp(run.as_of))
        if frame.empty:
            return {"breadth_pct": None}, None
        series = frame["breadth_pct_above_sma50"].astype(float).reset_index(drop=True)
        return {"breadth_pct": _facts(breadth=series).get("breadth_pct")}, pd.Timestamp(
            frame["ts"].iloc[-1]
        ).date()
    facts = _facts(fii_net=reader.fii_net(20))
    return {"fii_net_5d_cr": facts.get("fii_net_5d_cr")}, _latest_flow_day(db, run.as_of)


def market_context(db: Session, run: BrainRun) -> dict[str, Any]:
    """Mode, reason and reconstructed key inputs for one run. `reason` is the stored banner headline; the
    caller decides how much of it a viewer may read (the owner's typed pause text is the owner's)."""
    key = (run.id, str(run.finished_at))
    read = _CACHE.setdefault(key, {})
    values: dict[str, Any] = dict.fromkeys(INPUT_NAMES)
    latest: dict[str, date | None] = dict.fromkeys(SOURCE_OF)
    for feed in SOURCE_OF:
        got = read.get(feed)
        if got is None:
            try:
                with db.begin_nested():  # a failed read must not poison the session for the other feeds
                    got = _read_feed(db, run, feed)
            except Exception:  # noqa: BLE001 - a feed that cannot be read is "not available", never another source
                continue  # and never cached, so a transient failure is retried on the next read
            read[feed] = got
        values.update(got[0])
        latest[feed] = got[1]
    while len(_CACHE) > _CACHE_SIZE:
        _CACHE.popitem(last=False)
    missing = {n: values[n] is None for n in INPUT_NAMES}
    return {
        "run_id": run.id,
        "as_of": run.as_of,
        "run_at_ist": run.as_of.astimezone(IST).isoformat(timespec="minutes"),
        "mode": run.banner_mode,
        "reason": run.banner_headline,
        "label": LABEL,
        "reconstructed": True,
        "inputs": dict(values),
        "missing": missing,
        "not_available": [n for n in INPUT_NAMES if missing[n]],
        "feeds": [
            {
                "feed": feed,
                "source": SOURCE_OF[feed],
                "latest_date": None if latest[feed] is None else latest[feed].isoformat(),
                "missing": latest[feed] is None,
                "inputs": [n for n in INPUT_NAMES if FEED_OF[n] == feed],
            }
            for feed in SOURCE_OF
        ],
    }
