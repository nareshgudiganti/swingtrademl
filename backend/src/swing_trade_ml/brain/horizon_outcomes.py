"""#697 L3: one outcome rule for every horizon, applied to the per-horizon records (brain_horizon_decisions).

The rule is `brain/horizons/evaluate.py`, unchanged: entry at the open of the first session after the
decision, each session of the record's OWN horizon walked against its OWN target and stop, stop checked first,
otherwise closed at the last session's close. Added here: the exit price (a session that opens below the stop
fills at that open; a target never fills above its line) and costs (`m08_decide.money.cost_pct` on a typical
position). Half-out is not modelled.

* M09 per horizon: `grade_pending` stores one result per record; `horizon_report` groups results by horizon,
  policy, model and state, never pooled. Nothing is proposed or changed from them.
* M15 per horizon: `open_trades` says where each unfinished practice TRADE stands in its own window.

The experiment is separate and unchanged: `brain_decisions` keeps M09's own grading and real holdings keep
M15's 15-day tracker. Everything here does nothing while BRAIN_MULTI_HORIZON is off.

The record's WORD inherits the experiment's risk-gate answer (brain/horizon_judge.py), so results are never
grouped by word. Candles are the v1 daily candles, not adjusted for splits or bonuses (as M09).
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from swing_trade_ml.brain.horizons.evaluate import Bar, Evaluation, evaluate_record
from swing_trade_ml.brain.horizons.workflow import HorizonRecord
from swing_trade_ml.brain.modules.m08_decide.money import cost_pct
from swing_trade_ml.brain.modules.m08_decide.policy import DEFAULT_POLICY
from swing_trade_ml.brain.modules.m09_learn.learn import MIN_SCORED
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import (
    IST,
    is_trading_day,
    last_closed_trading_day,
    next_trading_day,
    previous_trading_day,
)
from swing_trade_ml.db.models.brain import BrainHorizonDecision, BrainHorizonOutcome, BrainRun
from swing_trade_ml.db.models.market import Candle, Instrument

RULE_VERSION = "next-open-v1"
# States whose model answers this horizon's question (horizon_judge.assess reaches them only after the
# compatibility check). "missing", "incompatible" and "no_policy" have nothing to grade.
GRADED_STATES = ("decided", "unvalidated", "research_only")
CAVEAT = (
    "Research record only, not an evaluation of a horizon: each record's word inherits the experiment's "
    "risk answer, so results are not grouped by word."
)


def entry_session(as_of: datetime) -> date:
    """The first session whose open is after the decision, so the entry price is never one already past."""
    local = as_of.astimezone(IST)
    day = local.date()
    if is_trading_day(day) and local.time() < settings.market_open:
        return day
    return next_trading_day(day)


def _sessions(signal: date, horizon: int) -> list[date]:
    """The signal session and the `horizon` trading days after it, from the app's one market calendar."""
    days = [signal]
    for _ in range(horizon):
        days.append(next_trading_day(days[-1]))
    return days


def _bars(db: Session, symbol: str, upto: date) -> dict[date, Bar]:
    ceiling = datetime.combine(upto + timedelta(days=1), time(0, 0), tzinfo=IST)
    rows = db.execute(
        select(Candle.ts, Candle.open, Candle.high, Candle.low, Candle.close)
        .join(Instrument, Instrument.id == Candle.instrument_id)
        .where(Instrument.tradingsymbol == symbol, Candle.interval == "day", Candle.ts < ceiling)
        .order_by(Candle.ts.asc())
    ).all()
    return {ts.astimezone(IST).date(): tuple(float(p) for p in prices) for ts, *prices in rows}


def _records(db: Session, *where) -> list:
    """(record, run as_of) of live nightly runs that stand (superseded runs are left out)."""
    return list(
        db.execute(
            select(BrainHorizonDecision, BrainRun.as_of)
            .join(BrainRun, BrainRun.id == BrainHorizonDecision.run_id)
            .where(
                BrainRun.kind == "nightly",
                BrainRun.live.is_(True),
                BrainRun.status == "done",
                BrainHorizonDecision.state.in_(GRADED_STATES),
                BrainHorizonDecision.score.is_not(None),
                BrainHorizonDecision.policy_code.is_not(None),
                BrainHorizonDecision.target_pct.is_not(None),
                BrainHorizonDecision.stop_pct.is_not(None),
                *where,
            )
            .order_by(BrainHorizonDecision.id)
        ).all()
    )


def _evaluate(
    row: BrainHorizonDecision, as_of: datetime, bars: dict[date, Bar], upto: date
) -> tuple[date, Evaluation]:
    signal = previous_trading_day(entry_session(as_of))
    record = HorizonRecord(
        decision_horizon=row.horizon_days,
        symbol=row.symbol,
        input_session=signal,
        evaluation_due_session=None,
        decision=row.word or "WAIT",  # the rule never reads the word beyond "is there a decision"
        reason=row.state_reason,
        target_pct=row.target_pct,
        stop_pct=row.stop_pct,
    )
    return signal, evaluate_record(record, _sessions(signal, row.horizon_days), bars, as_of=upto)


def exit_price(
    entry: float, opened: float, close: float, reason: str, target_pct: float, stop_pct: float
) -> float:
    """Where a finished trade leaves: a stop fills at the exit session's open when that opened below the
    line, a target never fills above its line, a time exit at that session's close. Shared with
    horizon_memory so past cases and live records are graded by one rule."""
    if reason == "stop":
        return min(entry * (1 - stop_pct), opened)
    if reason == "target":
        return entry * (1 + target_pct)
    return close


def _exit_price(row: BrainHorizonDecision, result: Evaluation, bars: dict[date, Bar]) -> float:
    opened, _, _, close = bars[result.exit_session]
    return exit_price(result.entry_price, opened, close, result.exit_reason, row.target_pct, row.stop_pct)


def _values(row: BrainHorizonDecision, signal: date, result: Evaluation, bars: dict[date, Bar]) -> dict:
    values = {
        "horizon_decision_id": row.id,
        "rule_version": RULE_VERSION,
        "status": result.status,
        "note": result.note or None,
        "input_session": signal,
        "entry_session": result.entry_session,
        "entry_price": result.entry_price,
    }
    if result.status != "complete":
        return values
    entry = result.entry_price
    exit_price = _exit_price(row, result, bars)
    gross = exit_price / entry - 1
    cost = cost_pct(entry, max(1, round(DEFAULT_POLICY.cost_notional_inr / entry)))
    return values | {
        "exit_reason": result.exit_reason,
        "exit_session": result.exit_session,
        "exit_price": exit_price,
        "label": result.label,
        "gross_return": gross,
        "cost_return": cost,
        "net_return": gross - cost,
    }


def grade_pending(db: Session, upto: date) -> int:
    """Grade every record whose result is known by `upto` (a CLOSED session). A result is written once and
    never rewritten; an unfinished record stores nothing. Returns how many were written. Does not commit."""
    graded = select(BrainHorizonOutcome.horizon_decision_id)
    written = 0
    bars_by_symbol: dict[str, dict[date, Bar]] = {}
    for row, as_of in _records(db, ~BrainHorizonDecision.id.in_(graded)):
        if row.symbol not in bars_by_symbol:
            bars_by_symbol[row.symbol] = _bars(db, row.symbol, upto)
        bars = bars_by_symbol[row.symbol]
        signal, result = _evaluate(row, as_of, bars, upto)
        if result.status not in ("complete", "unmeasurable"):
            continue
        written += len(
            db.execute(
                insert(BrainHorizonOutcome)
                .values(**_values(row, signal, result, bars))
                .on_conflict_do_nothing(index_elements=["horizon_decision_id"])
                .returning(BrainHorizonOutcome.id)
            ).all()
        )
    return written


def grade_if_enabled(db: Session, now: datetime) -> int | None:
    """The weekly job's and the CLI's entry point. None while the switch is off."""
    if not settings.BRAIN_MULTI_HORIZON:
        return None
    return grade_pending(db, last_closed_trading_day(now))


def horizon_report(db: Session, since: date | None = None) -> dict:
    """Results per horizon, policy, model and state. A stock counts once per input session in a group (the
    latest run's record)."""
    stmt = (
        select(BrainHorizonDecision, BrainHorizonOutcome)
        .join(BrainHorizonOutcome, BrainHorizonOutcome.horizon_decision_id == BrainHorizonDecision.id)
        .join(BrainRun, BrainRun.id == BrainHorizonDecision.run_id)
        .where(BrainRun.status == "done", BrainHorizonOutcome.status == "complete")
        .order_by(BrainRun.started_at, BrainHorizonDecision.id)
    )
    if since is not None:
        stmt = stmt.where(BrainHorizonOutcome.input_session >= since)
    names = ("horizon_days", "policy_code", "model_name", "model_version", "state")
    groups: dict[tuple, dict[tuple, tuple]] = {}
    for row, outcome in db.execute(stmt).all():
        key = tuple(getattr(row, name) for name in names)
        groups.setdefault(key, {})[row.symbol, outcome.input_session] = (row, outcome)

    out = []
    for key in sorted(groups, key=str):
        found = list(groups[key].values())
        n = len(found)
        out.append(
            {
                **dict(zip(names, key, strict=True)),
                "n": n,
                "mean_score": sum(r.score for r, _ in found) / n,
                "hit_rate": sum(o.exit_reason == "target" for _, o in found) / n,
                "stop_rate": sum(o.exit_reason == "stop" for _, o in found) / n,
                "avg_net_return": sum(o.net_return for _, o in found) / n,
                "avg_r": sum(o.net_return / r.stop_pct for r, o in found) / n,
                "note": f"Only {n} finished: too few to judge." if n < MIN_SCORED else None,
            }
        )
    return {"since": since, "rule_version": RULE_VERSION, "caveat": CAVEAT, "groups": out}


def open_trades(db: Session, upto: date) -> list[dict]:
    """Each unfinished practice TRADE record, in its own window, as of the closed session `upto`. Read only:
    no stored track, quantity, alert or order, and no similar-trade band (memory is 15-day only until L4)."""
    if not settings.BRAIN_MULTI_HORIZON:
        return []
    out = []
    for row, as_of in _records(db, BrainHorizonDecision.word == "TRADE"):
        bars = _bars(db, row.symbol, upto)
        signal, result = _evaluate(row, as_of, bars, upto)
        if result.status != "pending" or result.entry_price is None:
            continue
        # A pending record with a later gap has no bar yet for that session: count what has arrived.
        held = [d for d in _sessions(signal, row.horizon_days)[1:] if d <= upto and d in bars]
        entry = result.entry_price
        ret = bars[held[-1]][3] / entry - 1
        out.append(
            {
                "run_id": row.run_id,
                "symbol": row.symbol,
                "horizon_days": row.horizon_days,
                "policy_code": row.policy_code,
                "day_n": len(held),
                "ret": ret,
                "target": round(entry * (1 + row.target_pct), 2),
                "stop": round(entry * (1 - row.stop_pct), 2),
                "reason": (
                    f"Day {len(held)} of up to {row.horizon_days}: {ret:+.1%} "
                    f"(plan +{row.target_pct * 100:g}% / -{row.stop_pct * 100:g}%)."
                ),
            }
        )
    return out
