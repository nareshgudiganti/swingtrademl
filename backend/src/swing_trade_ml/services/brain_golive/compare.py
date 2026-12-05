"""M18: the brain strategy vs version 1 on the same days, from Signal outcomes
(scored by ml/predict.py::evaluate_pending_signals — the same scorer for both).
Pure functions on `Row`s plus one loader."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import distinct, func, select
from sqlalchemy.orm import Session

from swing_trade_ml.core.enums import SignalType
from swing_trade_ml.core.strategy_policy import (
    HAND_BOOK_STRATEGY_NAMES,
    NON_SCAN_STRATEGY_TYPES,
    STAGED_TYPES,
)
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.trading import Signal, Strategy
from swing_trade_ml.strategies.brain import IST, ist_day_bounds

TARGET = "TARGET_HIT"
STOP = "STOP_LOSS_HIT"
NEEDED_FINISHED = 30
MIN_FINISHED_TO_COMPARE = 10
# Practice ideas that version 1's risk limits (market-stress cap, slots, cash...) refused are still
# recorded and scored, tagged in Signal.features (execution.BLOCKED_BY_RISK_KEY). They are counted
# SEPARATELY and, conservatively, do NOT count toward the 30-idea gate: only ideas that could really
# have been placed do. Flip this one switch (owner's call) to count them toward the gate as well.
COUNT_BLOCKED_TOWARD_GATE = False
BLOCKED_KEY = "blocked_by_risk_limit"  # == services.execution.BLOCKED_BY_RISK_KEY (not imported: cycle)
# tv22 / fx2: practice ideas beyond the brain's one counted slot a day (services.execution.BEYOND_SLOT_KEY).
# Recorded and scored, reported on their own, never counted toward the gate (not even with the switch above).
BEYOND_SLOT_KEY = "beyond_reserved_slot"
EXCLUDED_TYPES = ("long_term_value",)  # a one-year horizon is not comparable
# Stocks a person chose (evidence plan amendment 1, A3) are never the brain's, nor version 1's baseline:
# the manual paper-testing book and the My Holdings / Real Trading book are left out by type and by name.
HUMAN_TYPES = tuple(sorted(NON_SCAN_STRATEGY_TYPES))
SEALED_NOTE = "Sealed until the trial's evaluation (blind test): counts only."  # == trial_seal.SEALED_TEXT


@dataclass(frozen=True, slots=True)
class Row:
    strategy: str
    is_brain: bool
    symbol: str
    day: date
    generated_at: datetime
    outcome: str | None
    outcome_pct: float | None
    blocked: bool = False  # brain idea refused by a v1 risk limit (practice evidence only)
    beyond_slot: bool = False  # brain idea past its one counted slot that day (tv22 / fx2)
    # The rule this idea was scored on, from the Signal's own price / target / stop / horizon.
    target_pct: float | None = None
    stop_pct: float | None = None
    horizon_days: int | None = None
    # #697: False = the brain decision behind this idea is a research experiment (or cannot be found), so it
    # never counts toward the go-live gate. Always set by `load`; True by default for hand-built rows.
    eligible: bool = True


def one_per_day(rows: list[Row]) -> list[Row]:
    latest: dict[tuple[str, str, date], Row] = {}
    for r in rows:
        key = (r.strategy, r.symbol, r.day)
        if key not in latest or r.generated_at > latest[key].generated_at:
            latest[key] = r
    return sorted(latest.values(), key=lambda r: (r.day, r.strategy, r.symbol))


def summarise(rows: list[Row], sealed: bool = False) -> dict:
    """`sealed` (the blind trial, services/trial_seal.py): counts only, every result None."""
    finished = [r for r in rows if r.outcome is not None]
    n = len(finished)
    if sealed:
        return {
            "ideas": len(rows),
            "finished": n,
            "hit_rate": None,
            "stopped": None,
            "avg_outcome_pct": None,
            "sealed": True,
        }
    pcts = [r.outcome_pct for r in finished if r.outcome_pct is not None]
    return {
        "ideas": len(rows),
        "finished": n,
        "hit_rate": sum(r.outcome == TARGET for r in finished) / n if n else None,
        "stopped": sum(r.outcome == STOP for r in finished) / n if n else None,
        "avg_outcome_pct": sum(pcts) / len(pcts) if pcts else None,
    }


def _median(values: list[float]) -> float | None:
    vals = sorted(values)
    if not vals:
        return None
    mid = len(vals) // 2
    return vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2


def _pct_text(x: float) -> str:
    return f"{x * 100:.1f}".rstrip("0").rstrip(".") + "%"


def scored_on(rows: list[Row]) -> str:
    """Plain-English rule these ideas were scored on, read from the ideas' own stored
    target, stop and horizon (the numbers the scorer really used), never assumed."""
    t = _median([r.target_pct for r in rows if r.target_pct is not None])
    st = _median([r.stop_pct for r in rows if r.stop_pct is not None])
    h = _median([float(r.horizon_days) for r in rows if r.horizon_days is not None])
    if t is None or st is None or h is None:
        return "Not known yet (no ideas to read the rule from)"
    days = round(h)
    return f"+{_pct_text(t)} before -{_pct_text(abs(st))} within {days} trading day" + (
        "s" if days != 1 else ""
    )


SCORED_ON_WARNING = "These two numbers measure different things and should not be compared directly."


def _week(day: date) -> str:
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


def _note(n_days: int, brain: dict, v1: dict, min_finished: int) -> str:
    if n_days == 0:
        return (
            "The brain strategy has not run yet. Once it runs after the nightly brain run, "
            "its ideas appear here and are scored as they finish."
        )
    if brain.get("sealed"):
        # Never the brain's figures while the trial is blind; version 1's own figures stay.
        v1_part = (
            f"Version 1's ideas on the same days reached their target {v1['hit_rate']:.0%} of the time "
            f"(average {v1['avg_outcome_pct'] or 0.0:+.1%})."
            if v1["finished"] >= min_finished and v1["hit_rate"] is not None
            else f"{v1['finished']} of version 1's ideas on the same days have finished."
        )
        return (
            f"{brain['finished']} of the brain's ideas on these days have finished. {SEALED_NOTE} {v1_part}"
        )
    if brain["finished"] < min_finished or v1["finished"] < min_finished:
        return (
            f"Only {brain['finished']} of the brain's ideas and {v1['finished']} of version 1's have "
            "finished on the same days — too few to compare yet."
        )
    days = f"{n_days} day" + ("s" if n_days != 1 else "")
    return (
        f"On the same {days}, the brain's ideas reached their target {brain['hit_rate']:.0%} of the time "
        f"(average result {brain['avg_outcome_pct'] or 0.0:+.1%}); "
        f"version 1's reached it {v1['hit_rate']:.0%} of the time "
        f"(average {v1['avg_outcome_pct'] or 0.0:+.1%})."
    )


def compare(
    rows: list[Row],
    brain_days: set[date],
    min_finished: int = MIN_FINISHED_TO_COMPARE,
    sealed_from: date | None = None,
) -> dict:
    """`sealed_from` (the blind trial, services/trial_seal.py): any brain group holding an idea from
    that day on shows counts only, and `brain_before_trial` gives the brain's results before it."""
    rows = [r for r in one_per_day(rows) if r.day in brain_days]
    brain = [r for r in rows if r.is_brain and not r.blocked and not r.beyond_slot]
    blocked = [r for r in rows if r.is_brain and r.blocked]
    beyond = [r for r in rows if r.is_brain and r.beyond_slot and not r.blocked]
    v1 = [r for r in rows if not r.is_brain]
    names = sorted({r.strategy for r in brain}) + sorted({r.strategy for r in v1})
    brain_names = {r.strategy for r in brain}
    days = sorted(brain_days)

    def sealed(group: list[Row]) -> bool:
        return sealed_from is not None and any(r.is_brain and r.day >= sealed_from for r in group)

    def brain_summary(group: list[Row]) -> dict:
        return summarise(group, sealed=sealed(group))

    b, v = brain_summary(brain), summarise(v1)
    out = {
        "days": len(days),
        "first_day": days[0].isoformat() if days else None,
        "last_day": days[-1].isoformat() if days else None,
        "strategies": [
            {"name": n, "is_brain": n in brain_names, **brain_summary([r for r in rows if r.strategy == n])}
            for n in names
        ],
        "brain": {**b, "scored_on": scored_on([r for r in rows if r.is_brain])},
        "brain_blocked": brain_summary(blocked),
        "brain_beyond_slot": brain_summary(beyond),
        "version1": {**v, "scored_on": scored_on(v1)},
        "scored_on_warning": SCORED_ON_WARNING,
        "by_week": [
            {
                "week": w,
                "brain": brain_summary([r for r in brain if _week(r.day) == w]),
                "version1": summarise([r for r in v1 if _week(r.day) == w]),
            }
            for w in sorted({_week(r.day) for r in rows})
        ],
        "note": _note(len(days), b, v, min_finished),
        "sealed": sealed(brain + blocked + beyond),
    }
    if out["sealed"]:
        before = [r for r in brain if r.day < sealed_from]
        out["sealed_from"] = sealed_from.isoformat()
        out["sealed_text"] = SEALED_NOTE
        out["brain_before_trial"] = {**summarise(before), "to": (sealed_from - timedelta(days=1)).isoformat()}
    return out


def load(db: Session, since: date | None = None) -> tuple[list[Row], set[date]]:
    staged = sorted(STAGED_TYPES)
    stmt = (
        select(
            Signal.generated_at,
            Signal.outcome,
            Signal.outcome_pct,
            Signal.features,
            Signal.price,
            Signal.take_profit,
            Signal.stop_loss,
            Signal.horizon_days,
            Strategy.name,
            Strategy.strategy_type,
            Instrument.tradingsymbol,
        )
        .join(Strategy, Strategy.id == Signal.strategy_id)
        .join(Instrument, Instrument.id == Signal.instrument_id)
        .where(
            Signal.signal_type == SignalType.BUY,
            Signal.stop_loss.isnot(None),
            Signal.take_profit.isnot(None),
            Strategy.strategy_type.not_in(EXCLUDED_TYPES + HUMAN_TYPES),
            Strategy.name.not_in(HAND_BOOK_STRATEGY_NAMES),
        )
    )
    ist_date = func.date(func.timezone("Asia/Kolkata", Signal.generated_at))
    days_stmt = (
        select(distinct(ist_date))
        .join(Strategy, Strategy.id == Signal.strategy_id)
        .where(Strategy.strategy_type.in_(staged))
    )
    if since is not None:
        start = ist_day_bounds(since)[0]
        stmt = stmt.where(Signal.generated_at >= start)
        days_stmt = days_stmt.where(Signal.generated_at >= start)
    rows_raw = list(db.execute(stmt))
    # Which brain ideas are validated recommendations (#697), via the decision id the signal carries.
    from swing_trade_ml.services.recommendation_status import recommendation_ids

    wanted = [
        r[3].get("brain_decision_id") for r in rows_raw if r[9] in STAGED_TYPES and isinstance(r[3], dict)
    ]
    ok_ids = recommendation_ids(db, wanted)
    rows = [
        Row(
            strategy=name,
            is_brain=stype in STAGED_TYPES,
            symbol=symbol,
            day=generated.astimezone(IST).date(),
            generated_at=generated,
            outcome=outcome,
            outcome_pct=pct,
            blocked=bool(stype in STAGED_TYPES and isinstance(features, dict) and features.get(BLOCKED_KEY)),
            beyond_slot=bool(
                stype in STAGED_TYPES and isinstance(features, dict) and features.get(BEYOND_SLOT_KEY)
            ),
            target_pct=(tp - price) / price if price and tp is not None else None,
            stop_pct=(sl - price) / price if price and sl is not None else None,
            horizon_days=horizon,
            eligible=(
                stype not in STAGED_TYPES
                or (isinstance(features, dict) and features.get("brain_decision_id") in ok_ids)
            ),
        )
        for generated, outcome, pct, features, price, tp, sl, horizon, name, stype, symbol in rows_raw
    ]
    return rows, {d for (d,) in db.execute(days_stmt)}


def _finished_brain(db: Session, group: str) -> int:
    """Finished brain ideas of one group. Only ideas classified as a validated `recommendation` (#697) are
    counted toward any group; research experiments are counted apart in `finished_research_brain_ideas`."""

    def kind(r: Row) -> str:
        return "blocked" if r.blocked else "beyond" if r.beyond_slot else "placeable"

    rows, _ = load(db)
    return sum(
        1
        for r in one_per_day(rows)
        if r.is_brain and r.eligible and r.outcome is not None and kind(r) == group
    )


def finished_research_brain_ideas(db: Session) -> int:
    """Finished brain ideas that are research experiments: recorded and scored, never counted for the gate."""
    rows, _ = load(db)
    return sum(1 for r in one_per_day(rows) if r.is_brain and not r.eligible and r.outcome is not None)


def finished_placeable_brain_ideas(db: Session) -> int:
    """Finished brain ideas that could really have been placed (not blocked, not beyond the one slot)."""
    return _finished_brain(db, "placeable")


def finished_blocked_brain_ideas(db: Session) -> int:
    """Finished practice ideas that a v1 risk limit blocked (shown separately)."""
    return _finished_brain(db, "blocked")


def finished_beyond_slot_brain_ideas(db: Session) -> int:
    """Finished practice ideas past the brain's one counted slot that day (shown separately)."""
    return _finished_brain(db, "beyond")


def finished_brain_ideas(db: Session) -> int:
    """The number the go-live gate uses (see COUNT_BLOCKED_TOWARD_GATE)."""
    n = finished_placeable_brain_ideas(db)
    return n + finished_blocked_brain_ideas(db) if COUNT_BLOCKED_TOWARD_GATE else n


def report(db: Session, since: date | None = None) -> dict:
    from swing_trade_ml.services import trial_seal
    from swing_trade_ml.services.recommendation_status import ELIGIBILITY_NOTE

    rows, days = load(db, since)
    eligible_finished = finished_brain_ideas(db)
    research_finished = finished_research_brain_ideas(db)
    return {
        **compare(rows, days, sealed_from=trial_seal.sealed_from()),
        "brain_finished": eligible_finished,
        # #697: only validated recommendations count. The zero is on purpose and says why, in plain English.
        "brain_finished_research_only": research_finished,
        "eligibility_note": ELIGIBILITY_NOTE if not eligible_finished else None,
        "brain_finished_placeable": finished_placeable_brain_ideas(db),
        "brain_finished_blocked": finished_blocked_brain_ideas(db),
        "brain_finished_beyond_slot": finished_beyond_slot_brain_ideas(db),
        "needed": NEEDED_FINISHED,
    }
