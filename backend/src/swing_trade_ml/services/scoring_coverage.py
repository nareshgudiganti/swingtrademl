"""How many of the stocks we meant to score were actually scored? (#259) Read only.

"295 stocks checked" is not "295 stocks scored". This report keeps the two apart, from stored evidence only:

* **intended**: for every active model-scoring strategy, the stocks the scan sends to it (its own
  symbol list, else the watchlist), exactly as `services/engine.eligible_instruments` picks them;
* **with a price**: the intended stocks that have the expected session's daily candle (a stock cannot
  be scored without one);
* **scored**: a `stock_score_history` row for that model on the expected session;
* **stale**: the stock's newest score for that model is from an earlier session (never copied forward);
* **missing**: no score for that model at all.

Per model and per market-cap tier, plus the latest successful scoring time of each model, plus the
Brain's own nightly count (ideas decided versus ideas with a model score) so a "checked" count is never
shown as "scored".

Display only. Nothing here changes a score, a model, a threshold or a decision.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from swing_trade_ml.core import market_session as ms
from swing_trade_ml.db.models.brain import BrainDecision
from swing_trade_ml.db.models.identity import ScoreLedger
from swing_trade_ml.db.models.trading import StockScore, Strategy
from swing_trade_ml.strategies.tier import cap_tier

#: What ml_swing scores with when its strategy row names no model (strategies/ml_swing.py).
DEFAULT_MODEL = "swing_classifier"
#: A model below this share of its intended stocks scored on the session needs a look.
MIN_COVERAGE = 0.95
#: Scoring runs after the 15:45 IST scan; before this time on the session day a gap may still be filling in.
SCORING_DONE = (16, 45)
LISTED = 20


def _share(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def _intended(db: Session) -> dict[str, dict[str, Any]]:
    """model name -> {strategies, instruments: {id: symbol}} for every active model-scoring strategy."""
    from swing_trade_ml.ml import real_question
    from swing_trade_ml.services import engine

    out: dict[str, dict[str, Any]] = {}
    strategies = db.execute(
        select(Strategy).where(Strategy.is_active.is_(True), Strategy.strategy_type == "ml_swing")
    ).scalars()
    for strategy in strategies:
        name = real_question.resolve_model_name((strategy.params or {}).get("model_name") or DEFAULT_MODEL)
        entry = out.setdefault(name or DEFAULT_MODEL, {"strategies": [], "instruments": {}})
        entry["strategies"].append(strategy.name)
        for inst in engine.eligible_instruments(db, strategy):
            if inst.instrument_type != "INDEX":
                entry["instruments"][inst.id] = inst.tradingsymbol
    return out


def _brain_nightly(db: Session) -> dict[str, Any] | None:
    """The newest live nightly run: ideas it decided versus ideas that carry a model score."""
    from swing_trade_ml.brain import service

    run = service.latest_run(db, "nightly")
    if run is None:
        return None
    ideas, with_score = db.execute(
        select(
            func.count(),
            func.count().filter(
                BrainDecision.confidence.is_not(None), BrainDecision.score_source.in_(("model", "combined"))
            ),
        ).where(BrainDecision.run_id == run.id, BrainDecision.kind == "idea")
    ).one()
    return {
        "run_id": run.id,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "ideas_decided": int(ideas),
        "with_model_score": int(with_score),
        "without_model_score": int(ideas) - int(with_score),
        "note": "Ideas decided is not ideas scored: only those with a model score count as scored.",
    }


def _ledger_gaps(db: Session, session: date) -> dict[str, int]:
    """Gap rows the scan recorded in the score ledger for the session. The scan does not write one for every
    unscored stock, so a count of 0 is not proof that nothing is missing: the model counts above are."""
    rows = db.execute(
        select(ScoreLedger.status, func.count())
        .where(
            ScoreLedger.session_date == session,
            ScoreLedger.source == "v1_scan",
            ScoreLedger.status.in_(("missing", "stale")),
        )
        .group_by(ScoreLedger.status)
    ).all()
    return {status: int(n) for status, n in rows}


def build(db: Session, now: datetime | None = None) -> dict[str, Any]:
    from swing_trade_ml.services import scan_readiness

    now = now or datetime.now(ms.IST)
    session = scan_readiness.target_session(now)
    intended = _intended(db)
    all_ids = sorted({i for m in intended.values() for i in m["instruments"]})
    with_price = scan_readiness._has_bar(db, all_ids, session)

    # The newest score each (stock, model) has, and when each model last wrote one.
    latest: dict[tuple[int, str], date] = {}
    last_written: dict[str, datetime] = {}
    last_session: dict[str, date] = {}
    if intended:
        for iid, model, as_of in db.execute(
            select(StockScore.instrument_id, StockScore.model_name, func.max(StockScore.as_of))
            .where(StockScore.model_name.in_(list(intended)))
            .group_by(StockScore.instrument_id, StockScore.model_name)
        ):
            latest[(iid, model)] = as_of
        for model, written, newest in db.execute(
            select(StockScore.model_name, func.max(StockScore.updated_at), func.max(StockScore.as_of))
            .where(StockScore.model_name.in_(list(intended)))
            .group_by(StockScore.model_name)
        ):
            last_written[model], last_session[model] = written, newest

    models: list[dict[str, Any]] = []
    for model, entry in sorted(intended.items()):
        scored, stale, missing = [], [], []
        for iid, symbol in sorted(entry["instruments"].items(), key=lambda kv: kv[1]):
            as_of = latest.get((iid, model))
            if as_of is None:
                missing.append(symbol)
            elif as_of >= session:
                scored.append(symbol)
            else:
                stale.append(symbol)
        total = len(entry["instruments"])
        written = last_written.get(model)
        models.append(
            {
                "model": model,
                "tier": cap_tier(model),
                "strategies": sorted(entry["strategies"]),
                "intended": total,
                "with_price": sum(1 for i in entry["instruments"] if i in with_price),
                "scored": len(scored),
                "stale": len(stale),
                "missing": len(missing),
                "coverage": _share(len(scored), total),
                "stale_symbols": stale[:LISTED],
                "missing_symbols": missing[:LISTED],
                "latest_scoring_at": written.astimezone(ms.IST).isoformat() if written else None,
                "latest_scored_session": last_session[model].isoformat() if model in last_session else None,
            }
        )

    tiers: dict[str, dict[str, int]] = {}
    for m in models:
        t = tiers.setdefault(m["tier"], {"intended": 0, "scored": 0, "stale": 0, "missing": 0})
        for key in ("intended", "scored", "stale", "missing"):
            t[key] += m[key]
    totals = {k: sum(m[k] for m in models) for k in ("intended", "scored", "stale", "missing")}
    return {
        "generated_at": now.astimezone(ms.IST).isoformat(),
        "session": session.isoformat(),
        "universe": {
            "stocks": len(all_ids),
            "with_price_on_session": len(with_price),
            "note": "Stocks are counted once here; a stock scored by two models counts once per model below.",
        },
        "totals": {**totals, "coverage": _share(totals["scored"], totals["intended"])},
        "models": models,
        "tiers": [
            {"tier": t, **v, "coverage": _share(v["scored"], v["intended"])} for t, v in sorted(tiers.items())
        ],
        "ledger_gaps": _ledger_gaps(db, session),
        "brain_nightly": _brain_nightly(db),
        "note": (
            "Checked is not scored. A stock counts as scored only with a stored score for the session; "
            "an older score is shown as stale and no missing score is ever filled in."
        ),
    }


def check(db: Session, now: datetime | None = None) -> dict[str, Any]:
    """The daily-check row: every model must have scored at least `MIN_COVERAGE` of its intended stocks on the
    session. Before the scoring window has ended on the session day, a gap is information, not a fault."""
    from swing_trade_ml.services.brain_weekly_health import _check

    now = now or datetime.now(ms.IST)
    report = build(db, now)
    name = "Scoring coverage"
    models = report["models"]
    if not models:
        detail = "No active model-scoring strategy, so nothing is expected to be scored."
        return _check(name, True, detail, "info")
    session = date.fromisoformat(report["session"])
    short = [m for m in models if (m["coverage"] or 0) < MIN_COVERAGE]
    parts = [f"{m['model']} {m['scored']} of {m['intended']}" for m in models]
    head = f"Scored on {session:%a %d %b}: " + "; ".join(parts) + "."
    if not short:
        return _check(name, True, head)
    local = now.astimezone(ms.IST)
    window_open = local.date() == session and (local.hour, local.minute) < SCORING_DONE
    gaps = "; ".join(
        f"{m['model']}: {m['missing']} never scored, {m['stale']} with only an older score" for m in short
    )
    if window_open:
        return _check(name, True, f"{head} Scoring may still be running ({gaps}).", "info")
    return _check(name, False, f"{head} Below {MIN_COVERAGE:.0%}: {gaps}.", "warn")


__all__ = ["DEFAULT_MODEL", "MIN_COVERAGE", "build", "check"]
