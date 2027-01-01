"""Signal history — the record of what the bot recommended and why."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta

from fastapi import APIRouter, Query
from sqlalchemy import Select, select
from sqlalchemy.orm import aliased

from swing_trade_ml.api.deps import DbSession, PlanAccessDep, Principal, PrincipalDep
from swing_trade_ml.brokers import get_broker
from swing_trade_ml.core.enums import PositionStatus
from swing_trade_ml.core.market_session import IST, last_closed_trading_day, previous_trading_day
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.trading import Position, Signal, Strategy, Trade
from swing_trade_ml.schemas import SignalOut
from swing_trade_ml.services import brain_score_privacy, public_verdict, recommendation_status, trial_seal
from swing_trade_ml.services.identity.consumers import security_for_instruments
from swing_trade_ml.services.plans import history_cutoff, owner_private_strategy_ids, strategy_visible
from swing_trade_ml.strategies.brain import BLOCKED_BY_RISK_KEY
from swing_trade_ml.strategies.tier import cap_tier

router = APIRouter(prefix="/signals", tags=["signals"])


def _practice_evidence(sig: Signal) -> bool:
    """A practice-brain idea the risk limits blocked: kept only as scored
    evidence for the Brain page, never shown as something to buy."""
    return bool((sig.features or {}).get(BLOCKED_BY_RISK_KEY))


def _status_dict(db, sig: Signal, cache: dict) -> dict | None:
    """The contract's `recommendation` object for a Brain signal; None for any other strategy's signal."""
    status = recommendation_status.classify_signal(db, sig.features, cache)
    return status.as_dict() if status is not None else None


def _brain_not_actionable(db, sig: Signal, cache: dict) -> bool:
    """True for a Brain signal whose idea is not a validated recommendation (#697): it never appears in a
    buy source list. Signals from other strategies are never affected."""
    status = recommendation_status.classify_signal(db, sig.features, cache)
    return status is not None and not status.actionable


def _score_private(principal: Principal, strategy: Strategy | None) -> bool:
    """True when this row carries the Brain's own score and the caller is not the owner (V3-E-06)."""
    return not principal.is_owner and brain_score_privacy.is_brain_strategy(strategy)


def _refusal(principal: Principal, sig: Signal) -> str | None:
    """Why the signal was not bought. The reason the owner typed for a pause is theirs only."""
    if principal.is_owner:
        return sig.rejection_reason
    return public_verdict.without_pause_reason(sig.rejection_reason)


def _shown(principal: Principal, strategy: Strategy | None, out: dict) -> dict:
    return brain_score_privacy.public_signal(out) if _score_private(principal, strategy) else out


def _private_last(principal: Principal, rows: list) -> list:
    """Rows are sorted by score. For a non-owner the Brain's rows go last, by symbol, so their place says
    nothing about their score. Rows are (signal, symbol, name, strategy)."""
    hidden = [r for r in rows if _score_private(principal, r[3])]
    if not hidden:
        return rows
    return [r for r in rows if not _score_private(principal, r[3])] + sorted(
        hidden, key=lambda r: (r[1], r[0].id)
    )


def _without_private(db: DbSession, principal: Principal, stmt: Select) -> Select:
    """A service key does not read the signals of the owner's private strategies (My Holdings, hand buys)."""
    if principal.service_scope is None:
        return stmt
    return stmt.where(Signal.strategy_id.not_in(owner_private_strategy_ids(db)))


@router.get("", response_model=list[SignalOut])
def list_signals(
    db: DbSession,
    principal: PrincipalDep,
    signal_type: str | None = Query(None, description="BUY | SELL | HOLD | EXIT"),
    executed_only: bool = False,
    days: int = Query(30, le=365),
    limit: int = Query(100, le=1000),
) -> list[dict]:
    since = datetime.now(UTC) - timedelta(days=days)
    stmt = (
        select(Signal, Instrument.tradingsymbol, Instrument.name)
        .join(Instrument, Instrument.id == Signal.instrument_id)
        .where(Signal.mode == get_broker().mode, Signal.generated_at >= since)
        .order_by(Signal.generated_at.desc())
        .limit(limit)
    )
    if not principal.is_owner:  # V3-E-06: the Brain's rows are saved best score first
        stmt = stmt.where(brain_score_privacy.not_brain(Signal.strategy_id))
    stmt = _without_private(db, principal, stmt)
    if signal_type:
        stmt = stmt.where(Signal.signal_type == signal_type.upper())
    if executed_only:
        stmt = stmt.where(Signal.was_executed.is_(True))
    cache: dict = {}
    found = db.execute(stmt).all()
    stock_ids = security_for_instruments(db, {r[0].instrument_id for r in found})  # INT-02, additive
    return [
        {
            "id": signal.id,
            "strategy_id": signal.strategy_id,
            "instrument_id": signal.instrument_id,
            "security_id": stock_ids.get(signal.instrument_id),
            "tradingsymbol": tradingsymbol,
            "name": name,
            "signal_type": signal.signal_type,
            "mode": signal.mode,
            "price": signal.price,
            "confidence": signal.confidence,
            "stop_loss": signal.stop_loss,
            "take_profit": signal.take_profit,
            "reason": signal.reason,
            **recommendation_status.signal_fields(db, signal, cache),  # quantity, features, recommendation
            "was_executed": signal.was_executed,
            "rejection_reason": _refusal(principal, signal),
            "advisory_only": signal.advisory_only,
            "generated_at": signal.generated_at,
            # #536 provenance already stored on the row; None = not recorded (never guessed).
            "model_id": signal.model_id,
            "model_version": signal.model_version,
            "run_id": signal.run_id,
            "horizon_days": signal.horizon_days,
        }
        for signal, tradingsymbol, name in found
    ]


@router.get("/latest", response_model=list[dict])
def latest_actionable(
    db: DbSession,
    principal: PrincipalDep,
    limit: int = Query(20, le=100),
    symbol: str | None = Query(
        None, description="Look up one symbol's full score history instead of the cross-strategy feed"
    ),
) -> list[dict]:
    """The most recent BUY/EXIT signals, symbol-resolved for the dashboard.

    HOLD signals are excluded by default — there is one per instrument per
    scan and they would bury the actionable ones. But when `symbol` narrows
    this to one stock, HOLD *is* the useful history (most days for most
    stocks are HOLD, not BUY/EXIT) — so it's included, and the limit ceiling
    opens up, for a "search this stock, see every score, newest first" view.
    """
    stmt = (
        select(Signal, Instrument.tradingsymbol, Instrument.name)
        .join(Instrument, Instrument.id == Signal.instrument_id)
        .where(
            Signal.mode == get_broker().mode,
            # In SQL, not after: the limit below must count only real signals.
            Signal.features[BLOCKED_BY_RISK_KEY].as_string().is_(None),
        )
        .order_by(Signal.generated_at.desc())
    )
    if not principal.is_owner:  # V3-E-06: the Brain's rows are saved best score first
        stmt = stmt.where(brain_score_privacy.not_brain(Signal.strategy_id))
    stmt = _without_private(db, principal, stmt)
    if symbol:
        stmt = stmt.where(Instrument.tradingsymbol == symbol.strip().upper())
        limit = max(limit, 200)
    else:
        stmt = stmt.where(Signal.signal_type.in_(["BUY", "SELL", "EXIT"]))
    rows = db.execute(stmt.limit(limit)).all()
    cache: dict = {}
    if not symbol:  # the cross-strategy feed lists BUYs to act on: a research experiment is not one (#697)
        rows = [r for r in rows if not (r[0].signal_type == "BUY" and _brain_not_actionable(db, r[0], cache))]

    # INT-02: the permanent stock id of each row's instrument, one bulk read (additive).
    stock_ids = security_for_instruments(db, {r[0].instrument_id for r in rows})
    return [
        {
            "id": signal.id,
            "symbol": symbol,
            "security_id": stock_ids.get(signal.instrument_id),
            "name": name,
            "signal": signal.signal_type,
            "recommendation": _status_dict(db, signal, cache),
            "price": signal.price,
            "confidence": signal.confidence,
            "quantity": recommendation_status.signal_fields(db, signal, cache)["suggested_quantity"],
            "stop_loss": signal.stop_loss,
            "take_profit": signal.take_profit,
            "reason": signal.reason,
            "executed": signal.was_executed,
            "advisory_only": signal.advisory_only,
            "rejection_reason": _refusal(principal, signal),
            "generated_at": signal.generated_at,
        }
        for signal, symbol, name in rows
    ]


# Buy list and top picks: a BUY is fresh while it is at most this many COMPLETED
# trading sessions old: ages 0-4 (owner decision 2026-11-26, #227/#281). A signal
# from session D is entered at the next open, and the 5-day protocol ends the trade
# by the close of D+5, so an age-5 BUY could only be entered outside its window.
MAX_BUY_AGE_SESSIONS = 4


def buy_fresh_since(now: datetime) -> datetime:
    """Earliest signal time still fresh for the buy list and top picks.

    Counts back from the last closed trading session (a session's own signals
    are age 0). Weekends and NSE holidays are skipped. Returned as IST midnight
    of the cutoff session, in UTC.
    """
    day = last_closed_trading_day(now)
    for _ in range(MAX_BUY_AGE_SESSIONS):
        day = previous_trading_day(day)
    return datetime.combine(day, time(0, 0), tzinfo=IST).astimezone(UTC)


@router.get("/picks", response_model=list[dict])
def picks(db: DbSession, access: PlanAccessDep, principal: PrincipalDep) -> list[dict]:
    """Today's BUY picks as the caller's plan shows them: the base model
    only unless the plan has every model, the plan's company sizes, and at
    most the plan's picks per day, highest confidence first.

    One row per stock: when several strategies say BUY, the most confident
    one is shown. Unlike /buy-list this doesn't hide stocks the bot already
    holds, because the pick is still today's pick for someone who doesn't.

    A BUY stays a pick for the same 0-4 completed trading sessions as the buy list.
    """
    latest_signal = (
        select(Signal)
        .where(Signal.mode == get_broker().mode)
        .distinct(Signal.strategy_id, Signal.instrument_id)
        .order_by(Signal.strategy_id, Signal.instrument_id, Signal.generated_at.desc())
    ).subquery()
    LatestSignal = aliased(Signal, latest_signal)  # noqa: N806 - matches buy_list's own convention below

    rows = db.execute(
        select(LatestSignal, Instrument.tradingsymbol, Instrument.name, Strategy)
        .join(Instrument, Instrument.id == LatestSignal.instrument_id)
        .join(Strategy, Strategy.id == LatestSignal.strategy_id)
        .where(
            LatestSignal.signal_type == "BUY",
            LatestSignal.generated_at >= buy_fresh_since(datetime.now(UTC)),
            Strategy.is_active.is_(True),
        )
        .order_by(LatestSignal.confidence.desc().nullslast())
    ).all()
    rows = _private_last(principal, list(rows))

    best: dict[str, dict] = {}
    cache: dict = {}
    stock_ids = security_for_instruments(db, {r[0].instrument_id for r in rows})  # INT-02, additive
    for sig, symbol, name, strategy in rows:
        if _practice_evidence(sig) or _brain_not_actionable(db, sig, cache):
            continue
        if symbol in best or not strategy_visible(strategy, access):
            continue
        best[symbol] = _shown(principal, strategy, {
            "symbol": symbol,
            "security_id": stock_ids.get(sig.instrument_id),
            "name": name,
            "cap_tier": cap_tier(strategy.params.get("model_name") if strategy.params else None),
            "strategy_name": strategy.name,
            "price": sig.price,
            "confidence": sig.confidence,
            "stop_loss": sig.stop_loss,
            "take_profit": sig.take_profit,
            "horizon_days": sig.horizon_days,
            "reason": sig.reason,
            "generated_at": sig.generated_at,
        })

    out = list(best.values())
    return out[: access.picks_per_day] if access.picks_per_day else out


@router.get("/top-picks", response_model=list[dict])
def top_picks(
    db: DbSession,
    access: PlanAccessDep,
    principal: PrincipalDep,
    budget: float = Query(25_000.0, gt=0, description="Total real-money rupees to allocate"),
    max_picks: int = Query(5, ge=1, le=20),
    min_confidence: float = Query(0.70, ge=0.5, le=0.99),
    include_smallcap: bool = Query(
        False, description="Small-caps are excluded by default: harder to exit cleanly with real money"
    ),
) -> list[dict]:
    """A short, risk-ranked shortlist for manually buying a few of today's
    paper signals with real money — not a new model, just a stricter filter
    plus a suggested rupee split over `buy_list`'s same fresh-BUY signals.

    Ranking, in order:
    1. Cap-tier: small-caps excluded by default (`include_smallcap=true` to
       include them) — the largest real risk with real money is not being
       able to exit cleanly, which small-caps carry more of regardless of
       model confidence.
    2. Confidence: only signals at/above `min_confidence`, which defaults
       well above the bot's own bare minimum (ML_MIN_CONFIDENCE=0.60) —
       "the model will paper-trade this" and "confident enough to risk real
       money on" are deliberately different bars.
    3. Composite score = confidence, minus a 10-point penalty if the
       signal's own `bear_market` flag is set (see ml_swing.py — it already
       required extra confidence to fire at all, so a signal that only
       barely cleared that raised bar is weaker than its raw confidence
       number suggests), minus the stop-loss distance as a fraction of price
       (capped at 15 points) — a signal with a tighter stop is safer at the
       same confidence, because it risks less if wrong.

    Sizing: `budget` is split across the picks in inverse proportion to each
    one's stop distance (tighter stop -> larger rupee allocation), not split
    evenly — this keeps the rupee amount actually at risk roughly equal
    across picks, which an equal-rupee split would not.

    This does not execute anything — it only ranks and suggests. Nothing
    here places an order; that stays a manual decision in Kite.
    """
    latest_signal = (
        select(Signal)
        .where(Signal.mode == "paper")
        .distinct(Signal.strategy_id, Signal.instrument_id)
        .order_by(Signal.strategy_id, Signal.instrument_id, Signal.generated_at.desc())
    ).subquery()
    LatestSignal = aliased(Signal, latest_signal)  # noqa: N806 — matches buy_list's own convention below

    held_instrument_ids = select(Position.instrument_id).where(
        Position.mode == "paper", Position.status == PositionStatus.OPEN
    )

    rows = db.execute(
        select(LatestSignal, Instrument.tradingsymbol, Instrument.name, Strategy)
        .join(Instrument, Instrument.id == LatestSignal.instrument_id)
        .join(Strategy, Strategy.id == LatestSignal.strategy_id)
        .where(
            LatestSignal.signal_type == "BUY",
            LatestSignal.confidence >= min_confidence,
            LatestSignal.instrument_id.not_in(held_instrument_ids),
            # An old BUY is not a pick today: 5 completed trading sessions (#239 gap f1).
            LatestSignal.generated_at >= buy_fresh_since(datetime.now(UTC)),
        )
    ).all()

    if access.picks_per_day:
        max_picks = min(max_picks, access.picks_per_day)

    candidates: list[dict] = []
    cache: dict = {}
    stock_ids = security_for_instruments(db, {r[0].instrument_id for r in rows})  # INT-02, additive
    for sig, symbol, name, strategy in rows:
        if _practice_evidence(sig) or _brain_not_actionable(db, sig, cache):
            continue
        if not strategy_visible(strategy, access):
            continue
        # This list is filtered and ranked by the score itself (`min_confidence` would let a caller find it by
        # trying values), so a Brain row is left out for anyone but the owner.
        if _score_private(principal, strategy):
            continue
        tier = cap_tier(strategy.params.get("model_name") if strategy.params else None)
        if tier == "smallcap" and not include_smallcap:
            continue
        # A share priced above the whole budget can never be bought regardless
        # of how the split works out — exclude it outright rather than let it
        # win a slot and then round down to a useless "buy 0 shares".
        if sig.price and sig.price > budget:
            continue

        stop_pct = (
            max((sig.price - sig.stop_loss) / sig.price, 0.0)
            if sig.stop_loss and sig.price
            else 0.10  # no stop on record — treat as an average-risk guess, not zero risk
        )
        bear_market = bool((sig.features or {}).get("bear_market"))
        score = float(sig.confidence or 0.0) - (0.10 if bear_market else 0.0) - min(stop_pct, 0.15)

        candidates.append(
            {
                "symbol": symbol,
                "security_id": stock_ids.get(sig.instrument_id),
                "name": name,
                "cap_tier": tier,
                "strategy_name": strategy.name,
                "price": sig.price,
                "confidence": sig.confidence,
                "stop_loss": sig.stop_loss,
                "take_profit": sig.take_profit,
                "stop_distance_pct": round(stop_pct, 4),
                "bear_market": bear_market,
                "score": round(score, 4),
                "reason": sig.reason,
                "generated_at": sig.generated_at,
                "_weight": 1.0 / max(stop_pct, 0.01),
            }
        )

    candidates.sort(key=lambda c: c["score"], reverse=True)

    # Selecting the top max_picks by score and splitting the budget can still
    # leave a low-priority, expensive pick rounding down to 0 shares once
    # split among several others — worthless as a recommendation. Rather than
    # show that, drop it and backfill from the next-best remaining candidate,
    # recomputing the split each time, until every surviving pick is
    # actually buyable or candidates run out.
    picks = candidates[:max_picks]
    backfill_pool = candidates[max_picks:]

    while picks:
        total_weight = sum(p["_weight"] for p in picks) or 1.0
        for p in picks:
            p["suggested_allocation_inr"] = round(budget * p["_weight"] / total_weight, 2)
            p["suggested_quantity"] = int(p["suggested_allocation_inr"] // p["price"]) if p["price"] else 0

        unbuyable = [p for p in picks if p["suggested_quantity"] < 1]
        if not unbuyable:
            break
        for p in unbuyable:
            picks.remove(p)
            if backfill_pool:
                picks.append(backfill_pool.pop(0))

    for p in picks:
        del p["_weight"]

    return picks


@router.get("/buy-list", response_model=list[dict])
def buy_list(db: DbSession, access: PlanAccessDep, principal: PrincipalDep) -> list[dict]:
    """Every symbol that is a fresh, still-current BUY right now — nothing else.

    Answers "the Signals page shows a BUY row for this stock, but is that
    still true today or from three days ago?" by construction: it's deduped
    to each strategy's most recent signal per stock, kept only if that signal is a
    BUY, then to one row per stock (the most confident BUY) and at most `MAX_BUY_AGE_SESSIONS` (4) completed
    trading sessions old. A stock
    that reconfirms BUY every day for a week stays on the list the whole week;
    the moment a later scan reads HOLD or weaker, it silently drops off next
    call — no manual dismissal needed for that case, since a stale row is
    structurally impossible here. Already-held symbols are excluded — this list
    is only for fresh entries, not stocks already bought (that's the Portfolio page).
    Plan members see every member-facing strategy (model, brain, rules) but
    never the owner's private books (`owner_private_strategy_ids`: real
    holdings and manual paper testing), whatever those strategies are named.
    Private books are removed BEFORE the per-stock dedupe, so a member sees the
    latest signal they are allowed to see, not one hidden from them (#239 gap f2).
    """
    private_ids = set() if access.unrestricted else owner_private_strategy_ids(db)

    latest_signal = (
        select(Signal)
        .where(Signal.mode == get_broker().mode, Signal.strategy_id.not_in(private_ids))
        # Each strategy's own latest signal per stock: a BUY is replaced only by the SAME strategy's newer
        # signal. Another strategy's HOLD does not erase it (the Brain records a HOLD every night for each
        # stock it does not mark TRADE, so a cross-strategy rule would depend on which job ran last).
        .distinct(Signal.strategy_id, Signal.instrument_id)
        .order_by(Signal.strategy_id, Signal.instrument_id, Signal.generated_at.desc(), Signal.id.desc())
    ).subquery()
    LatestSignal = aliased(Signal, latest_signal)  # noqa: N806 — same convention as top_picks

    held_instrument_ids = select(Position.instrument_id).where(
        Position.mode == get_broker().mode, Position.status == PositionStatus.OPEN
    )

    stmt = (
        select(LatestSignal, Instrument.tradingsymbol, Instrument.name, Strategy)
        .join(Instrument, Instrument.id == LatestSignal.instrument_id)
        .join(Strategy, Strategy.id == LatestSignal.strategy_id)
        .where(
            LatestSignal.signal_type == "BUY",
            LatestSignal.instrument_id.not_in(held_instrument_ids),
            LatestSignal.generated_at >= buy_fresh_since(datetime.now(UTC)),
        )
        .order_by(LatestSignal.confidence.desc().nullslast())
    )
    cache: dict = {}
    # Practice and research rows are dropped BEFORE the per-stock dedupe, so a hidden idea can never
    # hide another strategy's real BUY for the same stock.
    rows = [
        r
        for r in db.execute(stmt).all()
        if not _practice_evidence(r[0]) and not _brain_not_actionable(db, r[0], cache)
    ]
    rows = _private_last(principal, rows)
    # One row per stock: rows are ordered by confidence, so the first BUY seen for a stock is its best.
    seen: set[int] = set()
    rows = [r for r in rows if not (r[0].instrument_id in seen or seen.add(r[0].instrument_id))]

    stock_ids = security_for_instruments(db, {r[0].instrument_id for r in rows})  # INT-02, additive
    return [
        _shown(principal, strategy, {
            "symbol": symbol,
            "security_id": stock_ids.get(sig.instrument_id),
            "name": name,
            "strategy_name": strategy.name,
            "price": sig.price,
            "confidence": sig.confidence,
            "stop_loss": sig.stop_loss,
            "take_profit": sig.take_profit,
            "reason": sig.reason,
            "generated_at": sig.generated_at,
        })
        for sig, symbol, name, strategy in rows
    ]


def _model_score(sig: Signal) -> float | None:
    p = (sig.features or {}).get("probability") if isinstance(sig.features, dict) else None
    return float(p) if isinstance(p, (int, float)) and not isinstance(p, bool) else None


@router.get("/track-record", response_model=list[dict])
def track_record(db: DbSession, access: PlanAccessDep, principal: PrincipalDep) -> list[dict]:
    """Every signal with a stop/target set, scored or still open — the
    honest ledger behind the Scan Results tab. Unlike /buy-list (a
    same-day shortlist), this returns full history: wins, losses, and
    expirations together, never filtered down to only the flattering ones.
    See docs/superpowers/specs/2026-09-12-signal-track-record-design.md.

    Plan users see only the strategies and history their plan covers, and
    the bot's own profit on each only if the plan includes its trades.
    """
    stmt = (
        select(Signal, Instrument.tradingsymbol, Instrument.name, Strategy)
        .join(Instrument, Instrument.id == Signal.instrument_id)
        .join(Strategy, Strategy.id == Signal.strategy_id)
        .where(Signal.stop_loss.isnot(None), Signal.take_profit.isnot(None))
        .order_by(Signal.generated_at.desc())
    )
    if not principal.is_owner:  # V3-E-06: the Brain's rows are saved best score first
        stmt = stmt.where(brain_score_privacy.not_brain(Signal.strategy_id))
    cutoff = history_cutoff(access)
    if cutoff is not None:
        stmt = stmt.where(Signal.generated_at >= cutoff)
    rows = [row for row in db.execute(stmt).all() if strategy_visible(row[3], access)]
    show_trade = access.has("bot_performance")

    out: list[dict] = []
    cache: dict = {}
    for sig, symbol, name, strategy in rows:
        if _practice_evidence(sig):
            continue
        trade_row = None
        if sig.was_executed and show_trade:
            trade_row = db.execute(
                select(Trade).where(Trade.instrument_id == sig.instrument_id, Trade.entry_at >= sig.generated_at)
                .order_by(Trade.entry_at.asc())
                .limit(1)
            ).scalar_one_or_none()

        current_price = None
        latest_candle = db.execute(
            select(Candle.close)
            .where(Candle.instrument_id == sig.instrument_id, Candle.interval == "day")
            .order_by(Candle.ts.desc())
            .limit(1)
        ).scalar_one_or_none()
        if latest_candle is not None:
            current_price = float(latest_candle)

        age_days = (datetime.now(UTC) - sig.generated_at).days
        # The blind trial (services/trial_seal.py): a brain idea from the trial shows no result, and no
        # current price either (with the idea's own price it would show how the idea is doing).
        sealed = strategy.strategy_type == "brain" and trial_seal.is_sealed_dt(sig.generated_at)
        if sealed:
            current_price, trade_row = None, None

        out.append({
            "signal_id": sig.id,
            "symbol": symbol,
            "name": name,
            "cap_tier": cap_tier(strategy.params.get("model_name") if strategy.params else None),
            "strategy_name": strategy.name,
            "mode": sig.mode,
            "generated_at": sig.generated_at,
            "age_days": age_days,
            "price": sig.price,
            "stop_loss": sig.stop_loss,
            "take_profit": sig.take_profit,
            "current_price": current_price,
            "confidence": sig.confidence,
            # Display only (#325 M1b): a version 1 EXIT stores `confidence` as 1 - score, so the model's own
            # score travels separately. None for a brain signal or an older row without it.
            "model_score": _model_score(sig),
            "outcome": None if sealed else sig.outcome,
            "outcome_pct": None if sealed else sig.outcome_pct,
            "outcome_at": None if sealed else sig.outcome_at,
            "was_executed": sig.was_executed,
            "reason": sig.reason,
            "trade_net_pnl": trade_row.net_pnl if trade_row else None,
            "trade_return_pct": trade_row.return_pct if trade_row else None,
            "sealed": sealed,
            # #697: a Brain signal says whether it is a recommendation or a research experiment.
            "recommendation": _status_dict(db, sig, cache),
        })
    return out
