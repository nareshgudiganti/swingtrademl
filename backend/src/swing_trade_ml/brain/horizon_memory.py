"""#697 L4: memory (M05) and stock profile (M12) evidence for each horizon. Only with BRAIN_MULTI_HORIZON on.

Past cases are graded once per horizon under that horizon's own rule (horizons/policy.py) and kept in
brain_horizon_experience, apart from the experiment's brain_experience. A horizon is only ever lent cases
graded under exactly its horizon, target and stop.

The runner calls `attach` after the remember step (it also brings in each horizon's own score, #697 L2).
It runs outside every module's time budget and never raises, so it cannot drop M05 or M08 or change the
experiment's answers. It honours the module switches:
M05 used = the cases may inform that horizon's record; M05 in trial = recorded beside it, not used; off =
nothing. M12 profile lines are shown only when M12 is used.

M05's "honest" figures (how much of a recall held up on unseen months) were measured for the +8% / -4% /
15-day question only, so every other rule carries its raw history and no honest figure.
"""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, replace
from datetime import date

import pandas as pd
from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session

from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.horizons.policy import DEFAULT_POLICIES, RULE_TOLERANCE, HorizonPolicy
from swing_trade_ml.brain.reader import IST
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.db.models.brain import BrainHorizonExperience

log = get_logger(__name__)

# How M12's profile line starts (modules/m12_stock/profile.py); a test checks it.
PROFILE_PREFIX = "Usually moves about"
CASE_COLUMNS = (
    "symbol",
    "day",
    "market",
    "stock",
    "trend",
    "vol",
    "outcome",
    "exit_return",
    "days",
    "outcome_day",
    "path_day",
    "path",
)


@dataclass(frozen=True, slots=True)
class HorizonRecall:
    """One stock's similar past cases for one horizon's rule. `used` = M05 is switched on."""

    horizon: int
    target_pct: float
    stop_pct: float
    recall: c.Recall
    used: bool

    def record(self) -> dict:
        r = self.recall
        return {
            "used": self.used,
            "horizon_days": self.horizon,
            "target_pct": self.target_pct,
            "stop_pct": self.stop_pct,
            "n_similar": r.n_similar,
            "hit_rate": r.hit_rate,
            "mean_return": r.mean_return,
            "honest_hit_rate": r.honest_hit_rate,
            "honest_mean_return": r.honest_mean_return,
            "median_days": r.median_days,
            "key": r.key,
            "widened": list(r.widened),
        }


def _rules() -> list[HorizonPolicy]:
    return [p for p in DEFAULT_POLICIES.values() if p.approved]


# --- the table -----------------------------------------------------------------


def rebuild_from_reader(db: Session, reader) -> int:
    """Rebuild every horizon's cases from candles, like M05's own experience table."""
    from swing_trade_ml.brain.modules.m04_situations.rules import label_days
    from swing_trade_ml.brain.modules.m05_memory.cases import build_cases

    nifty = reader.dated_closes(settings.BENCHMARK_INDEX_SYMBOL)
    if nifty.empty:
        return 0
    labels = label_days(nifty, reader.dated_closes("INDIA VIX"))["label"]
    history = {s: bars for s in reader.universe() if len(bars := reader.dated_bars(s)) >= 220}
    if not history:
        return 0
    db.execute(delete(BrainHorizonExperience))
    count = 0
    for rule in _rules():
        parts = [
            build_cases(s, bars, labels, horizon=rule.horizon, target=rule.target_pct, stop=rule.stop_pct)
            for s, bars in history.items()
        ]
        rows = [
            {
                **{k: row[k] for k in CASE_COLUMNS},
                "path": [float(x) for x in row["path"]],
                "horizon_days": rule.horizon,
                "target_pct": rule.target_pct,
                "stop_pct": rule.stop_pct,
            }
            for row in pd.concat(parts, ignore_index=True)[list(CASE_COLUMNS)].to_dict("records")
        ]
        for start in range(0, len(rows), 5000):
            db.execute(insert(BrainHorizonExperience), rows[start : start + 5000])
        count += len(rows)
    db.flush()
    log.info("brain.horizon_memory.rebuilt", cases=count, stocks=len(history))
    return count


def load(db: Session, upto: date, horizon: int, target_pct: float, stop_pct: float) -> pd.DataFrame:
    """Cases of exactly this rule whose outcome was known by `upto`. Use `DatedReader.horizon_experience`."""
    t = BrainHorizonExperience
    rows = db.execute(
        select(*(getattr(t, k) for k in CASE_COLUMNS)).where(
            t.horizon_days == horizon,
            func.abs(t.target_pct - target_pct) <= RULE_TOLERANCE,
            func.abs(t.stop_pct - stop_pct) <= RULE_TOLERANCE,
            t.outcome_day <= upto,
        )
    ).all()
    return pd.DataFrame(rows, columns=list(CASE_COLUMNS))


# --- one run ------------------------------------------------------------------


def _status(ctx, module_id: str) -> str | None:
    return next((e.status for e in ctx.trace if e.module_id == module_id), None)


def _recalls(ctx, symbols: list[str], used: bool) -> dict[tuple[str, int], HorizonRecall]:
    from swing_trade_ml.brain.modules.m05_memory import cases as case_rules
    from swing_trade_ml.brain.modules.m05_memory.module import KEY_BARS, _market_label
    from swing_trade_ml.brain.modules.m05_memory.recall import recall

    market = _market_label(ctx)
    if market is None:
        return {}
    keys: dict[str, dict] = {}
    for symbol in symbols:
        bars = ctx.reader.dated_bars(symbol).tail(KEY_BARS).reset_index(drop=True)
        if len(bars) < 200:
            continue
        last = case_rules.state_keys(bars, pd.Series(market, index=bars["day"])).iloc[-1]
        if all(last[p] is not None for p in ("stock", "trend", "vol")):
            keys[symbol] = {"market": market, **{p: last[p] for p in ("stock", "trend", "vol")}}

    today = ctx.request.as_of.astimezone(IST).date()
    measured = (case_rules.HORIZON, case_rules.TARGET, case_rules.STOP)
    out: dict[tuple[str, int], HorizonRecall] = {}
    for rule in _rules():
        cases = ctx.reader.horizon_experience(rule.horizon, rule.target_pct, rule.stop_pct)
        if cases.empty:
            continue
        by_key: dict[tuple, c.Recall] = {}
        for symbol, key in keys.items():
            shared = by_key.get(tuple(key.values()))
            if shared is None:
                shared = recall(cases, symbol, key, today)
                if (rule.horizon, rule.target_pct, rule.stop_pct) != measured:
                    shared = replace(shared, honest_hit_rate=None, honest_mean_return=None)
                by_key[tuple(key.values())] = shared
            out[(symbol, rule.horizon)] = HorizonRecall(
                rule.horizon, rule.target_pct, rule.stop_pct, replace(shared, symbol=symbol), used
            )
    return out


def _profiles(ctx, symbols: list[str]) -> dict[tuple[str, int], str]:
    from swing_trade_ml.brain.modules.m12_stock.profile import profile_line

    out: dict[tuple[str, int], str] = {}
    for symbol in symbols:
        bars = ctx.reader.ohlcv(symbol, 300)
        for rule in _rules():
            line = profile_line(bars, target=rule.target_pct, horizon=rule.horizon)
            if line:
                out[(symbol, rule.horizon)] = line
    return out


def attach(ctx) -> None:
    """Put each idea's horizon evidence on the context. Never raises; memory and profile fail apart."""
    from swing_trade_ml.brain import horizon_scores

    horizon_scores.attach(ctx)  # #697 L2: the runner's one multi-horizon call, before the reasoning step
    try:
        held = {h.symbol for h in ctx.holdings}
        symbols = [s for s in ctx.request.universe if s not in held]
        memory = _status(ctx, "M05")
    except Exception as exc:  # noqa: BLE001
        log.warning("brain.horizon_memory.not_read", what="run", error=str(exc))
        return
    if memory in ("used", "shadow"):
        ctx.horizon_recalls.update(_safe(ctx, "memory", lambda: _recalls(ctx, symbols, memory == "used")))
    if _status(ctx, "M12") == "used":
        ctx.horizon_profiles.update(_safe(ctx, "profile", lambda: _profiles(ctx, symbols)))


def _safe(ctx, what: str, build) -> dict:
    db = getattr(ctx.reader, "db", None)
    try:
        # A savepoint: a failed query must not leave the run's transaction unusable.
        with db.begin_nested() if db is not None else nullcontext():
            return build()
    except Exception as exc:  # noqa: BLE001
        log.warning("brain.horizon_memory.not_read", what=what, run_id=ctx.request.run_id, error=str(exc))
        return {}
