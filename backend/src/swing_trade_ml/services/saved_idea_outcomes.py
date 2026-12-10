"""How my saved ideas turned out: a read-only history of a person's own saved stocks (My Watchlist rows).

For each saved stock (on the list or removed), what was RECORDED by the tracker's own plan rule on the
stored daily closes (`watchlist_tracker.outcome`: -4% stop, +8% target, day 15 of 15): target hit, stop
hit, time ran out, incomplete data, or "Not finished yet". Each row also keeps the evidence at the time
it was saved: the Brain idea or BUY signal that was out before the save (its own stored plan levels and
horizon, never today's), found the same way the Groww tracker finds the advice behind a buy
(`services/groww/recommendation.py`).

The stock is found by its permanent id (`security_id`), so a symbol change keeps its prices and its
history.

Historical research display only (#309): it says what happened and never why, claims no cause, invents
no outcome, and nothing in trading, sizing, exits or the Brain reads it. A person sees only their own
list.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.core import market_session
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.trading import Signal
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem
from swing_trade_ml.services import public_verdict, watchlist_identity
from swing_trade_ml.services import watchlist_tracker as tracker
from swing_trade_ml.services.groww import recommendation
from swing_trade_ml.services.identity.intelligence_reads import instrument_ids_for

MAX_ROWS = 200
EXCHANGE = "NSE"

NOTE = (
    "This shows what was recorded after each idea was saved, by the app's own plan rule. It does not say why "
    "it turned out that way."
)


def grading_rule() -> dict[str, Any]:
    return {
        "stop_pct": tracker.STOP_PCT,
        "target_pct": tracker.FULL_TARGET_PCT,
        "horizon_days": tracker.HORIZON_DAYS,
        "source": "the Groww tracker's plan rule, read on stored daily closes",
    }


def _published(run: BrainRun | None) -> str | None:
    when = (run.finished_at or run.started_at) if run is not None else None
    return when.astimezone(market_session.IST).isoformat() if when else None


def _decision_evidence(db: Session, decision_id: int) -> dict[str, Any] | None:
    decision = db.get(BrainDecision, decision_id)
    if decision is None:
        return None
    run = db.get(BrainRun, decision.run_id)
    label = recommendation.research_label(db, decision_id, None)
    # A saved list is read by any account: show only what a non-owner may see (no account figures).
    public = public_verdict.public_fields(
        kind=decision.kind,
        word=decision.word,
        downgraded_from=decision.downgraded_from,
        downgrade_reason=decision.downgrade_reason,
        reasons=decision.reasons or [],
        overruled_word=decision.overruled_word,
        banner_mode=run.banner_mode if run is not None else None,
    )
    return {
        "decision_id": decision.id,
        "run_id": decision.run_id,
        "published_at": _published(run),
        "word": public["word"],
        "score": decision.confidence,
        "plan": {
            "entry_low": decision.entry_low,
            "entry_high": decision.entry_high,
            "target": decision.target,
            "stop": decision.stop,
            "horizon_days": decision.horizon_days,
        },
        "reasons": list(public["reasons"])[:2],
        "research_experiment": bool(label["research_experiment"]),
    }


def _signal_evidence(db: Session, signal_id: int) -> dict[str, Any] | None:
    signal = db.get(Signal, signal_id)
    if signal is None:
        return None
    return {
        "signal_id": signal.id,
        "published_at": signal.created_at.astimezone(market_session.IST).isoformat()
        if signal.created_at
        else None,
        "type": str(getattr(signal.signal_type, "value", signal.signal_type)),
        "score": signal.confidence,
        "plan": {
            "price": signal.price,
            "target": signal.take_profit,
            "stop": signal.stop_loss,
            "horizon_days": signal.horizon_days,
        },
    }


def evidence_at_save(db: Session, row: UserWatchlistItem) -> dict[str, Any]:
    """The advice that was out before the save, kept as stored then. A row that already carries a link
    uses it; others look for the latest TRADE idea or BUY signal in the 5 trading days up to the save."""
    decision_id, signal_id, reason = row.rec_brain_decision_id, row.rec_signal_id, None
    if decision_id is None and signal_id is None:
        found = recommendation.find(db, row.symbol, row.added_at, bool(row.buy_date_known))
        decision_id, signal_id, reason = found.brain_decision_id, found.signal_id, found.reason
    brain = _decision_evidence(db, decision_id) if decision_id is not None else None
    signal = _signal_evidence(db, signal_id) if signal_id is not None else None
    return {
        "found": brain is not None or signal is not None,
        "reason": None
        if brain or signal
        else recommendation.REASON_TEXT.get(reason or "", "Nothing was recommended."),
        "brain": brain,
        "signal": signal,
    }


def _closes(db: Session, instrument_ids: set[int], since: date) -> dict[int, list[tuple[date, float]]]:
    out: dict[int, list[tuple[date, float]]] = {}
    if not instrument_ids:
        return out
    since_ts = datetime.combine(since, datetime.min.time(), tzinfo=market_session.IST)
    for iid, ts, close in db.execute(
        select(Candle.instrument_id, Candle.ts, Candle.close)
        .where(Candle.instrument_id.in_(instrument_ids), Candle.interval == "day", Candle.ts >= since_ts)
        .order_by(Candle.instrument_id, Candle.ts)
    ):
        out.setdefault(iid, []).append((tracker.ist_date(ts), close))
    return out


def build(db: Session, user_id: int, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(market_session.IST)
    last_closed = market_session.last_closed_trading_day(now)
    rows = list(
        db.scalars(
            select(UserWatchlistItem)
            .where(UserWatchlistItem.user_id == user_id)
            .order_by(UserWatchlistItem.added_at.desc())
            .limit(MAX_ROWS)
        )
    )
    sids = {r.id: watchlist_identity.security_for_row(db, r) for r in rows}
    by_sid = instrument_ids_for(db, {s for s in sids.values() if s is not None})
    legacy_symbols = {r.symbol for r in rows if sids[r.id] is None}
    by_symbol = {
        sym: iid
        for iid, sym in db.execute(
            select(Instrument.id, Instrument.tradingsymbol).where(
                Instrument.exchange == EXCHANGE, Instrument.tradingsymbol.in_(legacy_symbols or {""})
            )
        )
    }
    inst_of: dict[int, list[int]] = {}
    for r in rows:
        sid = sids[r.id]
        inst_of[r.id] = (
            list(by_sid.get(sid, []))
            if sid is not None
            else ([by_symbol[r.symbol]] if r.symbol in by_symbol else [])
        )
    since = min((tracker.ist_date(r.added_at) for r in rows), default=last_closed) - timedelta(days=10)
    candles = _closes(db, {i for ids in inst_of.values() for i in ids}, since)
    names = watchlist_identity.names_for(db, rows)

    items = []
    for r in rows:
        series = sorted({d: c for i in inst_of[r.id] for d, c in candles.get(i, [])}.items())
        result = tracker.outcome(
            added=tracker.ist_date(r.added_at), buy_price=r.buy_price, closes=series, last_closed=last_closed
        )
        items.append(
            {
                "symbol": r.symbol,
                "security_id": sids[r.id],
                "name": names.get(r.id),
                "saved_on": tracker.ist_date(r.added_at).isoformat(),
                "removed_on": tracker.ist_date(r.removed_at).isoformat() if r.removed_at else None,
                "source": r.source,
                "outcome": result["outcome"],
                "label": tracker.OUTCOME_LABEL[result["outcome"]],
                "resolved_on": result["resolved_on"],
                "day_number": result["day_number"],
                "return_pct": result["return_pct"],
                "entry_price": result["entry_price"],
                "entry_source": result["entry_source"],
                "missing_days": result["missing_days"],
                "detail": result["detail"],
                "evidence_at_save": evidence_at_save(db, r),
            }
        )
    counts = Counter(i["outcome"] for i in items)
    return {
        "as_of": last_closed.isoformat(),
        "grading_rule": grading_rule(),
        "counts": {k: counts.get(k, 0) for k in tracker.OUTCOME_LABEL},
        "items": items,
        "note": NOTE,
    }


__all__ = ["build", "evidence_at_save", "grading_rule"]
