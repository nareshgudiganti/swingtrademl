# ruff: noqa: E501 (long explanatory lines)
"""The research context of one stock's profile (V2-M01-T06): who the stock is on the profile's session, where its
numbers come from, how complete the stored bars are, and how trustworthy they are. Read only.

It only composes what the app already reads, and adds no store and no decision:

* identity: the symbol the stock carried on the profile's session and the one it carries now (`identity` read API);
* provenance: the price source and basis (one writer, `services/ingestion.py`), when the newest known bar reached us
  (`candle_asof`), and the brain run the context came from with its manifest version (`brain/data_manifest.py`);
* history: first and last known bar, missing sessions and bars that reached us only after the request
  (`services/universe_coverage.stock_coverage`, found through the stock's instrument rows, not its symbol);
* quality: the profile's own data-quality check (`stock_data_checks`), not a second read;
* the owner's facts: whether the watchlist snapshot and the run's recorded universe held the stock.

Point in time: every read is bounded by the profile's session (`as_of`) and by the request time (`now`): a bar, a
snapshot or an arrival known only later never appears. A thing that cannot be read is an explicit state
(`not_available`, `no_run`, `no_bars`, `not_recorded`), never a zero and never "fine". Who sees what follows the
profile: everyone gets identity and provenance; history and quality only with the data-checks flag; the watchlist and
the run's universe are the owner's.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy.orm import Session

from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainRun

log = get_logger(__name__)

PRICE_SOURCE = "kite_historical"  # the only writer of candles (brain/data_manifest.py records the same words)
PRICE_BASIS = "as_traded"  # stored prices are not adjusted for splits or bonuses (#464)
#: Findings a member may see: facts about the prices only, never how the watchlist or the strategies are chosen.
PRICE_FINDINGS = ("NOT_YET_TRADING", "NO_BARS_AFTER", "MISSING_SESSION", "BAR_KNOWN_LATE")

LIMITATIONS = [
    "Prices are as traded: splits and bonuses are not adjusted.",
    "There is one price source, so conflicts between sources are not measured.",
    "A bar that reached us only after this request is shown as late, not as a price.",
]


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d is not None else None


def _identity(
    security_id: int, symbol_asof: str | None, symbol_now: str | None, status: str | None
) -> dict[str, Any]:
    return {
        "security_id": security_id,
        "symbol_on_as_of": symbol_asof,
        "current_symbol": symbol_now or symbol_asof,
        "renamed_since_as_of": bool(symbol_asof and symbol_now and symbol_asof != symbol_now),
        "status": status or "unknown",
    }


def _coverage(db: Session, security_id: int, symbol: str | None, as_of: date, now: datetime):
    """The stock's coverage on the session as known at `now`; None when it cannot be read."""
    if not symbol:
        return None
    try:
        from swing_trade_ml.services import universe_coverage
        from swing_trade_ml.services.identity import intelligence_reads

        with db.begin_nested():  # a failed read rolls back to here, so the rest of the profile still reads
            ids = intelligence_reads.instrument_ids_for(db, [security_id]).get(security_id, [])
            return universe_coverage.stock_coverage(db, symbol, as_of, instrument_ids=ids, known_at=now)
    except Exception as exc:  # noqa: BLE001 - a display part must never break the profile
        log.warning("stock_profile_provenance.coverage_unavailable", error_kind=type(exc).__name__)
        return None


def _latest_bar(view) -> dict[str, Any]:
    if view is None:
        return {"state": "not_available", "bar_date": None, "received_at": None}
    if view.stock.last_bar is None:
        return {"state": "no_bar", "bar_date": None, "received_at": None}
    got = view.last_bar_received_at
    return {
        "state": "known"
        if got is not None
        else "arrival_unknown",  # no arrival row: never "known since forever"
        "bar_date": view.stock.last_bar.isoformat(),
        "received_at": got.astimezone(IST).isoformat() if got is not None else None,
    }


def _history(view) -> dict[str, Any]:
    if view is None:
        return {"state": "not_available"}
    s = view.stock
    findings = [
        {"code": str(f), "text": text}
        for f, text in zip(s.findings, s.details, strict=False)
        if str(f) in PRICE_FINDINGS
    ]
    return {
        "state": "available" if s.first_bar is not None else "no_bars",
        "window_sessions": len(view.sessions),
        "first_bar": _iso(s.first_bar),
        "last_bar": _iso(s.last_bar),
        "missing_sessions": [d.isoformat() for d in s.missing_sessions],
        "late_sessions": [d.isoformat() for d in s.late_sessions],
        "findings": findings,
    }


def _quality(checks: dict[str, Any] | None) -> dict[str, Any]:
    q = (checks or {}).get("data_quality")
    if not q:
        return {"state": "not_available"}
    return {
        "state": "available",
        "score": q.get("score"),
        "fresh": q.get("fresh"),
        "last_bar_date": q.get("last_bar_date"),
    }


def _run(db: Session, run_id: str | None) -> BrainRun | None:
    if not run_id:
        return None
    try:
        with db.begin_nested():
            return db.get(BrainRun, run_id)
    except Exception as exc:  # noqa: BLE001
        log.warning("stock_profile_provenance.run_unavailable", error_kind=type(exc).__name__)
        return None


def _manifest(run: BrainRun | None) -> dict[str, Any]:
    ctx = (run.context or {}) if run is not None else {}
    manifest = ctx.get("data_manifest") if isinstance(ctx, dict) else None
    return manifest if isinstance(manifest, dict) else {}


def _run_universe(run: BrainRun | None, symbol: str | None) -> dict[str, Any]:
    """Whether the brain run the context came from had this stock in the universe it recorded (S2, manifest key
    `universe_symbols`). Runs before that key existed say `not_recorded`; a run too large to list says `count_only`."""
    if run is None:
        return {"state": "no_run", "contains": None, "count": None}
    rec = _manifest(run).get("universe_symbols")
    if not isinstance(rec, dict):
        return {"state": "not_recorded", "contains": None, "count": None}
    symbols = rec.get("symbols")
    if not isinstance(symbols, list):
        return {"state": "count_only", "contains": None, "count": rec.get("count")}
    return {
        "state": "recorded",
        "contains": bool(symbol and symbol.upper() in symbols),
        "count": rec.get("count"),
    }


def block_for(
    db: Session,
    security_id: int,
    *,
    now: datetime,
    as_of: date,
    symbol_asof: str | None,
    symbol_now: str | None,
    status: str | None,
    owner: bool,
    detailed: bool,
    market_run_id: str | None,
    checks: dict[str, Any] | None,
) -> dict[str, Any]:
    """The `research_context` block. `detailed`: the caller may see history and quality (the owner, or an account
    with the data-checks flag). `owner`: the watchlist and run-universe facts. Never raises."""
    view = _coverage(db, security_id, symbol_asof, as_of, now)
    provenance: dict[str, Any] = {
        "price_source": PRICE_SOURCE,
        "price_basis": PRICE_BASIS,
        "latest_bar": _latest_bar(view),
    }
    out: dict[str, Any] = {
        "as_of_session": as_of.isoformat(),
        "known_at": now.astimezone(IST).isoformat(),
        "identity": _identity(security_id, symbol_asof, symbol_now, status),
        "provenance": provenance,
    }
    run = _run(db, market_run_id) if (detailed or owner) else None
    if detailed:
        provenance["run"] = (
            {"state": "no_run"}
            if run is None
            else {
                "state": "available",
                "run_id": run.id,
                "run_date": run.as_of.astimezone(IST).date().isoformat(),
                "manifest_version": _manifest(run).get("manifest_version"),
            }
        )
        out["history"] = _history(view)
        out["quality"] = _quality(checks)
    if owner:
        out["watchlist"] = (
            None
            if view is None
            else {
                "in_snapshot": view.stock.in_snapshot,
                "in_universe": view.stock.in_universe,
                "snapshot_date": _iso(view.snapshot_date),
                "snapshot_age_sessions": view.snapshot_age_sessions,
                "strategy_only": any(
                    str(f) in ("STRATEGY_ONLY", "STRATEGY_RECORDED") for f in view.stock.findings
                ),
            }
        )
        out["run_universe"] = _run_universe(run, symbol_asof)
    out["limitations"] = list(LIMITATIONS)
    return out
