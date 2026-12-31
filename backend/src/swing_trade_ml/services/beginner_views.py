"""Read-only helpers that turn trade plans into beginner-friendly numbers.

`money_at_stake` is pure; the event helpers below only read the database.
"""

from __future__ import annotations

from datetime import date, datetime, time

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from swing_trade_ml.brain.modules.m08_decide.policy import DEFAULT_POLICY
from swing_trade_ml.brain.modules.m13_news.calendar import trading_days_until
from swing_trade_ml.brain.trial_journal import TRIAL_START as BRAIN_TRIAL_START
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import PositionStatus, TradingMode
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.core.strategy_policy import outside_tester_book
from swing_trade_ml.db.models.feeds import UpcomingEvent
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.trading import PortfolioSnapshot, Position, Strategy, Trade
from swing_trade_ml.services import brain_runs
from swing_trade_ml.services.brain_golive.compare import NEEDED_FINISHED, finished_brain_ideas
from swing_trade_ml.services.costs import compute_charges
from swing_trade_ml.services.portfolio import (
    exclude_hand_books,
    exclude_real_trading,
    performance_stats,
    trial_start,
)
from swing_trade_ml.services.recommendation_status import ELIGIBILITY_NOTE


def _charges(turnover: float, side: str) -> float:
    brokerage, taxes = compute_charges(turnover, side)
    return brokerage + taxes


def _unavailable(why: str) -> dict:
    return {
        "available": False,
        "why": why,
        "invested": 0.0,
        "loss_if_stop": 0.0,
        "gain_if_target": 0.0,
        "gain_if_half_out": 0.0,
        "charges_round_trip": 0.0,
    }


def money_at_stake(
    entry: float | None,
    stop: float | None,
    target: float | None,
    qty: int,
) -> dict:
    """Rupees at stake for a plan, after real charges.

    `loss_if_stop` and `gain_if_target` are net of the buy leg plus the sell
    leg at their own exit price. `charges_round_trip` is the buy leg plus the
    sell leg at the TARGET price. `gain_if_half_out` sells qty // 2 at
    entry * (1 + ML_FIRST_TARGET_PCT) and the rest at target, each sell leg
    paying its own charges (including the flat depository fee).
    """
    if qty is None or qty <= 0:
        return _unavailable("No shares allowed")
    if entry is None or stop is None or target is None or stop >= entry or target <= entry:
        return _unavailable("Plan incomplete")

    invested = qty * entry
    buy = _charges(invested, "BUY")
    sell_stop = _charges(qty * stop, "SELL")
    sell_target = _charges(qty * target, "SELL")

    loss = (entry - stop) * qty + buy + sell_stop
    gain = (target - entry) * qty - buy - sell_target

    first_qty = qty // 2
    rest_qty = qty - first_qty
    first_price = entry * (1 + DEFAULT_POLICY.first_target_pct)
    half = (first_price - entry) * first_qty + (target - entry) * rest_qty - buy
    if first_qty > 0:
        half -= _charges(first_qty * first_price, "SELL")
    half -= _charges(rest_qty * target, "SELL")

    return {
        "available": True,
        "why": None,
        "invested": round(invested, 2),
        "loss_if_stop": round(loss, 2),
        "gain_if_target": round(gain, 2),
        "gain_if_half_out": round(half, 2),
        "charges_round_trip": round(buy + sell_target, 2),
    }


# ---------------------------------------------------------------------------
# Upcoming events (bx8) — read-only
# ---------------------------------------------------------------------------


def _event_when(day: date, today: date, days_away: int) -> str:
    """Calendar facts only: "today" means the calendar day, never a trading-day count."""
    if day == today:
        return "today"
    on = f"on {day:%a} {day.day} {day:%b}"
    if days_away == 0:  # a weekend or holiday before the next market day
        return f"{on} (before the next market day)"
    unit = "trading day" if days_away == 1 else "trading days"
    return f"{on} ({days_away} {unit} away)"


def _event_plain(kind: str, detail: str, day: date, today: date, days_away: int) -> str:
    """One plain-English line for an upcoming event."""
    when = _event_when(day, today, days_away)
    if kind == "results":
        return f"Results {when} — prices can jump either way"
    return f"{detail or 'Corporate action'} {when}"


def watchlist_symbols(db: Session) -> list[str]:
    rows = db.scalars(select(Instrument.tradingsymbol).where(Instrument.is_watchlisted.is_(True)).distinct())
    return sorted(rows)


def held_symbols(db: Session) -> list[str]:
    """Open PAPER positions of the bot's own book (no My Holdings, no tester)."""
    rows = db.scalars(
        select(Instrument.tradingsymbol)
        .join(Position, Position.instrument_id == Instrument.id)
        .where(
            Position.status == PositionStatus.OPEN,
            Position.mode == TradingMode.PAPER,
            exclude_real_trading(Position.strategy_id),
            exclude_hand_books(Position.strategy_id),
        )
        .distinct()
    )
    return sorted(rows)


def upcoming_events(
    db: Session, symbols: list[str] | None, today: date, trading_days: int = 15
) -> list[dict]:
    """Results and corporate actions within `trading_days` trading days.

    `symbols=None` means every stock; an empty list means none. Days are
    counted on the market calendar (weekends and holidays do not count).
    """
    if symbols is not None and not symbols:
        return []
    stmt = select(UpcomingEvent).where(UpcomingEvent.event_date >= today)
    if symbols is not None:
        stmt = stmt.where(UpcomingEvent.symbol.in_(symbols))
    out = []
    for ev in db.scalars(stmt):
        away = trading_days_until(today, ev.event_date)
        if not 0 <= away <= trading_days:
            continue
        out.append(
            {
                "symbol": ev.symbol,
                "kind": ev.kind,
                "date": ev.event_date.isoformat(),
                "trading_days_away": away,
                "detail": ev.detail or "",
                "plain": _event_plain(ev.kind, ev.detail or "", ev.event_date, today, away),
            }
        )
    out.sort(key=lambda r: (r["date"], r["symbol"]))
    return out


# ---- bx4: evidence summary -------------------------------------------------

PAPER_LABEL = "Practice money (paper)"
ENOUGH_TRADES = 30
FEW_TRADES_NOTE = "Too few finished trades to judge — this could be luck."
SEALED_NOTE = "Results stay hidden until the planned review so the test stays fair."


def period_change_pct(db: Session, instrument_ids: list[int], since: datetime) -> float | None:
    """Equal-weight mean % change of daily closes, from the first stored day on/after `since`
    to the latest stored day. Only instruments with a candle on BOTH of those days count.
    None when there is no data or the period is a single day, never 0 as a guess."""
    if not instrument_ids:
        return None
    rows = db.execute(
        select(Candle.instrument_id, Candle.ts, Candle.close).where(
            Candle.instrument_id.in_(instrument_ids), Candle.interval == "day", Candle.ts >= since
        )
    ).all()
    closes: dict[int, dict[date, float]] = {}
    for iid, ts, close in rows:
        closes.setdefault(iid, {})[ts.astimezone(IST).date()] = close
    days = {d for per in closes.values() for d in per}
    if len(days) < 2:
        return None
    first, last = min(days), max(days)
    changes = [
        (per[last] / per[first] - 1) * 100
        for per in closes.values()
        if first in per and last in per and per[first]
    ]
    return round(sum(changes) / len(changes), 2) if changes else None


def _not_brain(strategy_id_col):
    """Rows that are not the TradeMind brain's own (its trial is sealed). Rows with no strategy
    are version 1's. Matched by name and by type, like `ensure_brain_strategy` finds it."""
    from swing_trade_ml.services.brain_golive.shadow import BRAIN_STRATEGY_NAME

    brain_ids = select(Strategy.id).where(
        or_(Strategy.name == BRAIN_STRATEGY_NAME, Strategy.strategy_type == "brain")
    )
    return or_(strategy_id_col.is_(None), strategy_id_col.not_in(brain_ids))


def bot_paper_figures(db: Session, since: datetime | None) -> dict:
    """Version 1's practice-money trades: the same filters as
    `performance_stats(mode=PAPER, bot_book_only=True)` (paper, no tester book, no hand books,
    closed on/after the trial start) PLUS the brain strategy excluded, so the sealed brain trial
    can never reach these figures — whatever stage the brain is in."""
    trades_stmt = select(Trade).where(
        Trade.mode == TradingMode.PAPER,
        outside_tester_book(Trade.strategy_id),
        exclude_hand_books(Trade.strategy_id),
        _not_brain(Trade.strategy_id),
    )
    if since is not None:
        trades_stmt = trades_stmt.where(Trade.exit_at >= since)
    trades = list(db.scalars(trades_stmt))
    open_positions = db.scalars(
        select(Position).where(
            Position.mode == TradingMode.PAPER,
            Position.status == PositionStatus.OPEN,
            outside_tester_book(Position.strategy_id),
            exclude_hand_books(Position.strategy_id),
            _not_brain(Position.strategy_id),
        )
    )
    return {
        "finished": len(trades),
        "wins": sum(1 for t in trades if t.is_win),
        "realized": sum(t.net_pnl for t in trades),
        "charges": sum(t.charges for t in trades),
        "unrealized": sum(p.unrealized_pnl for p in open_positions),
    }


def evidence_summary(db: Session) -> dict:
    """Plain-figure summary of the version 1 paper bot since the trial began, plus a SEALED
    brain-trial count. No brain win rate, profit or comparison is ever returned here: the trade
    figures exclude the brain strategy (`bot_paper_figures`)."""
    # Used only for the snapshot-based worst fall (account-wide by design, see portfolio.py).
    stats = performance_stats(db, mode=TradingMode.PAPER, bot_book_only=True)
    since = trial_start(TradingMode.PAPER)
    fig = bot_paper_figures(db, since)
    finished = fig["finished"]
    enough = finished >= ENOUGH_TRADES

    # Account-wide even with bot_book_only: snapshots hold one total per mode (portfolio.py).
    # Fewer than 2 trial snapshots means no fall can be measured: None, never 0.
    n_snaps = (
        db.scalar(
            select(func.count())
            .select_from(PortfolioSnapshot)
            .where(PortfolioSnapshot.mode == TradingMode.PAPER, PortfolioSnapshot.ts >= since)
        )
        if since is not None
        else 0
    )
    worst_fall = round(stats["max_drawdown_pct"] * 100, 2) if n_snaps > 1 else None

    nifty = every = None
    if since is not None:
        nifty_ids = list(
            db.scalars(
                select(Instrument.id).where(Instrument.tradingsymbol == settings.BENCHMARK_INDEX_SYMBOL)
            )
        )
        watch_ids = list(db.scalars(select(Instrument.id).where(Instrument.is_watchlisted.is_(True))))
        nifty = period_change_pct(db, nifty_ids, since)
        every = period_change_pct(db, watch_ids, since)

    brain_finished = finished_brain_ideas(db)
    return {
        "paper_label": PAPER_LABEL,
        "bot": {
            "since": since.date().isoformat() if since else None,
            "profit_booked": fig["realized"],
            "profit_open": fig["unrealized"],
            "costs_paid": fig["charges"],
            "worst_fall_from_peak_pct": worst_fall,
            "finished_trades": finished,
            "win_rate_pct": round(fig["wins"] / finished * 100, 1) if finished else None,
            "nifty_same_period_pct": nifty,
            "every_stock_same_period_pct": every,
            "enough_trades": enough,
            "note": "" if enough else FEW_TRADES_NOTE,
        },
        "brain_trial": {
            "since": BRAIN_TRIAL_START.isoformat(),
            "finished": brain_finished,  # only validated recommendations count (#697)
            "eligibility_note": ELIGIBILITY_NOTE if not brain_finished else None,
            "needed": NEEDED_FINISHED,
            "sealed": True,
            "sealed_note": SEALED_NOTE,
        },
    }


# ---- bx1: stock brief (six plain questions) --------------------------------

EVIDENCE_CLAIM = "model_ranking_predictive"


def _day_text(d: date) -> str:
    return f"{d.day} {d:%b %Y}"


def _gap(answer: str, why: str, **extra) -> dict:
    return {"answer": answer, "available": False, "why": why, **extra}


def _company(db: Session, inst: Instrument) -> dict:
    from swing_trade_ml.db.models.ml import MLModel, ModelStatus
    from swing_trade_ml.ml.sector_map import get_sector_bucket, sector_display_name
    from swing_trade_ml.strategies.tier import cap_tier

    sym = inst.tradingsymbol
    bucket = get_sector_bucket(sym)
    sector = sector_display_name(bucket) if bucket else None
    size = None
    for m in db.scalars(select(MLModel).where(MLModel.status == ModelStatus.ACTIVE)):
        if sym in (m.training_symbols or []):
            size = {"large": "Large", "midcap": "Mid", "smallcap": "Small"}[cap_tier(m.name)]
            break
    if not inst.name:
        return _gap(
            "Company details not available",
            "No company name is stored for this stock",
            sector=sector,
            size=size,
        )
    parts = [inst.name, f"{sector} sector" if sector else "sector not available"]
    parts.append(f"{size} size" if size else "size not available")
    return {
        "answer": " · ".join(parts),
        "available": True,
        "why": None,
        "name": inst.name,
        "sector": sector,
        "size": size,
    }


def latest_nightly(db: Session):
    """The latest finished LIVE nightly run of the PAPER book (any date). Replays, why-runs,
    intraday runs, failed runs and any other book never count (as `strategies.brain.todays_run`)."""
    return brain_runs.newest(db, TradingMode.PAPER)


_latest_nightly = latest_nightly


def _run_is_current(run, today: date) -> bool:
    """A run counts as "today's" view only if it was made on the latest expected trading day
    (market_session.expected_latest_trading_day: the previous trading day, all day) or later — i.e.
    yesterday's nightly before today's 15:50 run, or today's once it has run. Older is stale."""
    from swing_trade_ml.core.market_session import expected_latest_trading_day

    expected = expected_latest_trading_day(datetime.combine(today, time(12, 0), tzinfo=IST))
    return run.as_of.astimezone(IST).date() >= expected


def _evidence_answer() -> dict:
    from swing_trade_ml.services.brain_observatory import verdicts

    claims = {c["claim"]: c for c in verdicts.evaluate(verdicts.load_registry())}
    c = claims[EVIDENCE_CLAIM]
    return {
        "answer": c["word"],
        "available": True,
        "why": None,
        "claim": EVIDENCE_CLAIM,
        "claim_label": c["label"],
    }


def _plan_in_order(dec) -> bool:
    """stop < buy zone low <= buy zone high < target, all present (bad data never gives a plan)."""
    lo, hi, stop, target = dec.entry_low, dec.entry_high, dec.stop, dec.target
    if None in (lo, hi, stop, target):
        return False
    return stop < lo <= hi < target


def _rank_in_run(db: Session, run_id: str, decision_id: int):
    """The decision's place among all the run's ideas, the same as on the run screens (V3-D-03)."""
    from swing_trade_ml.db.models.brain import BrainDecision
    from swing_trade_ml.services import brain_rank

    ideas = db.scalars(
        select(BrainDecision).where(BrainDecision.run_id == run_id, BrainDecision.kind == "idea")
    )
    return brain_rank.ranks(ideas).get(decision_id)


def _brief_no_score_reason(db: Session, dec, run, current: bool) -> dict | None:
    from swing_trade_ml.services import no_score_reason

    if dec is None:
        if run is None:
            return no_score_reason.brain_not_run(today=False)
        if not current:
            return no_score_reason.brain_not_run(today=True)
        return no_score_reason.not_checked_by_brain()
    if dec.kind in ("idea", "holding") and dec.confidence is None:
        return no_score_reason.for_decision(db, dec.symbol, dec.reasons, run)
    return None


def stock_brief(db: Session, symbol: str, today: date, *, owner: bool = True) -> dict:
    """Six plain answers about one stock, from stored data only (never runs the brain).

    Raises LookupError for a symbol that is not an instrument we hold.
    """
    from swing_trade_ml.core.market_session import next_trading_day
    from swing_trade_ml.db.models.brain import BrainDecision
    from swing_trade_ml.services import (
        brain_score_privacy,
        holding_privacy,
        public_verdict,
        recommendation_status,
    )
    from swing_trade_ml.strategies.brain import effective_word, why

    symbol = symbol.upper()
    inst = db.scalars(select(Instrument).where(Instrument.tradingsymbol == symbol).limit(1)).first()
    if inst is None:
        raise LookupError(symbol)

    run = _latest_nightly(db)
    current = run is not None and _run_is_current(run, today)
    dec = None
    if current:
        # Prefer the idea over a holding row, like strategies.brain.todays_decisions. A holding row is the
        # house book's own position: the owner's only, never a non-owner's (as on the /brain routes).
        stmt = select(BrainDecision).where(BrainDecision.run_id == run.id, BrainDecision.symbol == symbol)
        if not owner:
            stmt = stmt.where(BrainDecision.kind == "idea")
        dec = db.scalars(
            stmt.order_by(case((BrainDecision.kind == "idea", 0), else_=1), BrainDecision.id.desc()).limit(1)
        ).first()

    events = upcoming_events(db, [symbol], today)
    if events:
        q5 = {"answer": events[0]["plain"], "available": True, "why": None, "events": events}
    else:
        q5 = {
            "answer": "Nothing scheduled in the next 15 trading days",
            "available": True,
            "why": None,
            "events": [],
        }

    out = {
        "symbol": symbol,
        "as_of": run.as_of.isoformat() if run else None,
        "q1_company": _company(db, inst),
        # Display only (#618): why there is no score; None when the brain's decision carries one.
        "no_score_reason": _brief_no_score_reason(db, dec, run, current),
    }
    if dec is None:
        if run is None:
            why_text = "There is no brain run on record yet"
        else:
            why_text = f"The brain's last run was on {_day_text(run.as_of.astimezone(IST).date())}"
        no = "The brain has not looked at this stock today"
        out["q2_brain"] = _gap(no, why_text)
        out["q3_plan"] = _gap("No plan without a brain decision", why_text)
        out["q4_money"] = _gap("No figures without a plan", why_text)
    else:
        # The owner's overrule (always more careful) wins over the brain's own word.
        word = effective_word(dec)
        # #697: a research experiment is never presented as a buy idea, whatever word it carries.
        status = recommendation_status.classify_in_run(dec, run)
        research = status.status == recommendation_status.RESEARCH_EXPERIMENT
        shown_word = f"{word} ({recommendation_status.RESEARCH_SHORT.lower()})" if research else word
        # A non-owner reads the reasons without the owner's typed text or the account's own room (the same
        # `public_verdict` rule the idea screens use), and never the owner's overrule reason.
        shown = (
            {
                "reasons": list(dec.reasons or []),
                "downgraded_from": dec.downgraded_from,
                "downgrade_reason": dec.downgrade_reason,
            }
            if owner
            else public_verdict.public_fields(
                kind=dec.kind,
                word=dec.word,
                downgraded_from=dec.downgraded_from,
                downgrade_reason=dec.downgrade_reason,
                reasons=dec.reasons,
                overruled_word=dec.overruled_word,
                banner_mode=run.banner_mode,
                shared_holdings=holding_privacy.lazy(db, run),
            )
        )
        if not owner:  # V3-E-06: the words without the Brain's score
            shown["reasons"] = brain_score_privacy.public_lines(shown["reasons"])
        if dec.overruled_word:
            said = (
                f"{shown_word} — {why(dec)} (the brain itself said {dec.word})"
                if owner
                else f"{shown_word} — made more careful by the owner (the brain itself said {dec.word})"
            )
        else:
            said = f"{shown_word}: " + ("; ".join(shown["reasons"]) or "no reasons recorded")
        rank = _rank_in_run(db, run.id, dec.id) if owner else None
        out["q2_brain"] = {
            "answer": said,
            "available": True,
            "why": None,
            "word": word,
            "decision": {
                "id": dec.id,
                "run_id": dec.run_id,
                "symbol": dec.symbol,
                "kind": dec.kind,
                "word": dec.word,
                "reasons": list(shown["reasons"]),
                "entry_low": dec.entry_low,
                "entry_high": dec.entry_high,
                "target": dec.target,
                "stop": dec.stop,
                # The quantity is sized to the house book's account: the owner's only (0 for anyone else, as
                # api/v1/endpoints/brain.py::_decision_out gives a non-owner).
                "qty": None if (dec.kind == "idea" and not status.actionable) else (dec.qty if owner else 0),
                "horizon_days": dec.horizon_days,
                **recommendation_status.contract_fields(dec, status),
                "confidence": dec.confidence,
                "rank": rank.as_dict() if rank is not None else None,
                "honest_score": None,
                "evidence_text": dec.evidence_text,
                "downgraded_from": shown["downgraded_from"],
                "downgrade_reason": shown["downgrade_reason"],
                "overruled_word": dec.overruled_word,
                "overrule_reason": dec.overrule_reason if owner else None,
                "overruled_by": dec.overruled_by if owner else None,
                "overruled_at": dec.overruled_at if owner else None,
            },
        }
        if not owner:
            brain_score_privacy.public_decision(out["q2_brain"]["decision"])
            if dec.confidence is not None:
                out["no_score_reason"] = dict(brain_score_privacy.NOT_SHOWN)
        if dec.kind != "idea" or word != "TRADE":
            no_plan = f"The brain says {word}, so there is no buy plan"
            out["q3_plan"] = _gap(f"No buy plan — the brain says {word}", no_plan)
            out["q4_money"] = _gap("No money figures — there is no buy plan", no_plan)
        elif not _plan_in_order(dec):
            bad = "Plan incomplete — the buy zone, target and stop are missing or not in order"
            out["q3_plan"] = _gap("The plan is incomplete", bad)
            out["q4_money"] = _gap("Money figures not available", bad)
        else:
            entry = (dec.entry_low + dec.entry_high) / 2
            day = run.as_of.astimezone(IST).date()
            for _ in range(dec.horizon_days):
                day = next_trading_day(day)
            # The percentages are the Brain's own policy, the same numbers that set dec.target and dec.stop
            # (#239 gap G10). The v1 ml_swing settings are a different book and must not reach this plan.
            out["q3_plan"] = {
                "answer": ("Research plan, not a recommendation: " if research else "")
                + f"Buy between {dec.entry_low:g} and {dec.entry_high:g}, sell half at +"
                f"{DEFAULT_POLICY.first_target_pct:.0%}, target {dec.target:g}, stop {dec.stop:g}, "
                f"out by {_day_text(day)}",
                "available": True,
                "why": None,
                "buy_zone": [dec.entry_low, dec.entry_high],
                "sell_half_price": round(entry * (1 + DEFAULT_POLICY.first_target_pct), 2),
                "sell_half_pct": DEFAULT_POLICY.first_target_pct,
                "target": dec.target,
                "target_pct": DEFAULT_POLICY.target_pct,
                "stop": dec.stop,
                "stop_pct": DEFAULT_POLICY.stop_pct,
                "last_exit_day": day.isoformat(),
                "label": "plan",
            }
            money = money_at_stake(entry, dec.stop, dec.target, dec.qty or 0)
            if research:
                money = _gap(
                    "No money figures: this is a research experiment, not a recommendation",
                    "No buy is suggested, so there is nothing to size",
                )
            elif not owner:
                money = _gap(
                    "No money figures: they come from the size of the owner's own practice account",
                    "The amounts are worked out from one account's size, which is private to its owner",
                )
            elif money["available"]:
                money = {
                    "answer": f"About ₹{money['invested']:,.0f} in; ₹{money['loss_if_stop']:,.0f} lost "
                    f"if the stop hits; ₹{money['gain_if_target']:,.0f} gained at the target (after charges)",
                    **money,
                }
            else:
                money = {"answer": "Money figures not available", **money}
            out["q4_money"] = money
    out["q5_events"] = q5
    out["q6_evidence"] = _evidence_answer()
    return out
