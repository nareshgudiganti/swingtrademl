"""Score history of one Groww holding (#686): the Brain's word and the model's score for each market
session since the holding started, read back from what was saved at the time (daily marks, Brain
reviews, stock scores). Display only: nothing is written and nothing is recomputed or copied forward.

A holding starts at its row's buy date (`added_at`), which a re-buy after a full exit restarts, so
older marks and reviews of the same row are not part of the new holding. A change of model or horizon
starts a new segment: no score change is shown across that boundary.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.core import market_session
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.groww import GrowwDailyMark
from swing_trade_ml.db.models.groww_review import GrowwBrainReview
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.db.models.trading import StockScore
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem
from swing_trade_ml.services import score_history, watchlist_tracker
from swing_trade_ml.services.groww import recommendation

MAX_SESSIONS = 90

ACTION_TEXT = {
    "HOLD": "Keep it",
    "MONITOR": "Keep it, watch closely",
    "REDUCE": "Sell some",
    "EXIT": "Sell it all",
}


def ist_date(ts: datetime) -> date:
    return ts.astimezone(IST).date()


def _sessions(start: date, last: date) -> list[date]:
    days: list[date] = []
    d = start
    while d <= last:
        if market_session.is_trading_day(d):
            days.append(d)
        d += timedelta(days=1)
    return days[-MAX_SESSIONS:] if len(days) > MAX_SESSIONS else days


def _horizons(db: Session, versions: set[str]) -> dict[str, int]:
    """Prediction horizon of each stored 'name:version' string, from the model registry."""
    out: dict[str, int] = {}
    for mv in versions:
        name, _, version = mv.partition(":")
        if not version:
            continue
        h = db.scalar(
            select(MLModel.prediction_horizon_days)
            .where(MLModel.name == name, MLModel.version == version)
            .limit(1)
        )
        if h is not None:
            out[mv] = h
    return out


def _holding(db: Session, item: UserWatchlistItem, start: date) -> dict:
    return {
        "item_id": item.id,
        "symbol": item.symbol,
        "isin": item.groww_isin,
        "start_date": start.isoformat(),
        "start_known": bool(item.buy_date_known),
        "held": item.held_state != "not_held" and (item.quantity or 0) > 0,
        # kept apart on purpose: the holding is not the recommendation that may have led to it
        "recommendation": {
            "brain_decision_id": item.rec_brain_decision_id,
            "signal_id": item.rec_signal_id,
            "state": item.rec_state,
            **recommendation.research_label(db, item.rec_brain_decision_id, item.rec_signal_id),
        },
    }


def build(db: Session, user_id: int, symbol: str, now: datetime) -> dict | None:
    """The history of the caller's current Groww holding of `symbol`, or None when there is none."""
    item = db.scalars(
        select(UserWatchlistItem)
        .where(
            UserWatchlistItem.user_id == user_id,
            UserWatchlistItem.symbol == symbol,
            UserWatchlistItem.groww_isin.is_not(None),
            UserWatchlistItem.removed_at.is_(None),
        )
        .order_by(UserWatchlistItem.added_at.desc())
        .limit(1)
    ).first()
    if item is None:
        return None
    start = ist_date(item.added_at)
    inst = db.scalars(
        select(Instrument).where(Instrument.exchange == "NSE", Instrument.tradingsymbol == symbol)
    ).first()
    out = {
        "holding": _holding(db, item, start),
        "instrument": {"id": inst.id, "symbol": inst.tradingsymbol, "name": inst.name} if inst else None,
        "analysis_available": inst is not None,
        "coverage_start": None,
        "latest": None,
        "sessions": [],
    }
    if inst is None:
        return out
    last = market_session.last_closed_trading_day(now)
    days = _sessions(start, last)
    if not days:
        return out
    first = days[0]
    marks = {
        m.session_date: m
        for m in db.scalars(
            select(GrowwDailyMark).where(
                GrowwDailyMark.item_id == item.id, GrowwDailyMark.session_date >= first
            )
        )
    }
    reviews = {
        r.session_date: r
        for r in db.scalars(
            select(GrowwBrainReview).where(
                GrowwBrainReview.item_id == item.id,
                GrowwBrainReview.session_date >= first,
                GrowwBrainReview.buy_date == start,  # only this holding's reviews
            )
        )
    }
    stored = list(
        db.scalars(
            select(StockScore)
            .where(StockScore.instrument_id == inst.id, StockScore.as_of >= first, StockScore.as_of <= last)
            .order_by(StockScore.as_of)
        )
    )
    chosen = {r.as_of: r for r in score_history.one_model_rows(stored)}
    horizons = _horizons(db, {r.model_version for r in stored if r.model_version})
    rows: list[dict] = []
    prev_key = None
    prev_score = None
    for n, day in enumerate(days, start=1):
        mark, review = marks.get(day), reviews.get(day)
        model = None
        if mark is not None and mark.model_score is not None:
            ver = next(
                (r.model_version for r in stored if r.as_of == day and r.model_name == mark.model_name), None
            )
            model = {
                "score": watchlist_tracker.points(mark.model_score),
                "name": mark.model_name,
                "version": ver,
                "source": "daily_marks",
            }
        elif day in chosen:
            r = chosen[day]
            model = {
                "score": watchlist_tracker.points(r.score),
                "name": r.model_name,
                "version": r.model_version,
                "source": "stock_scores",
            }
        if model is not None:
            model["horizon_days"] = horizons.get(model["version"] or "")
        word = (review.word if review else None) or (mark.brain_word if mark else None)
        brain = {"word": word, "market_mode": review.market_mode if review else None} if word else None
        reasons = list(review.reasons or []) if review else []
        action = (
            {"text": ACTION_TEXT.get(word, word), "reason": reasons[0] if reasons else None}
            if word and review is not None
            else None
        )
        delta, new_segment = None, False
        if model is not None:
            key = (model["name"], model["version"], model["horizon_days"])
            if prev_key is not None and key != prev_key:
                new_segment = True
            elif prev_score is not None:
                delta = round(model["score"] - prev_score, 2)
            prev_key, prev_score = key, model["score"]
        rows.append(
            {
                "session_date": day.isoformat(),
                # Day 1 is the buy day; unknown when the buy date is only the day Groww first showed it
                "plan_day": n if item.buy_date_known else None,
                "missing": model is None and brain is None,
                "brain": brain,
                "model": model,
                "delta": delta,
                "new_segment": new_segment,
                "action": action,
            }
        )
    seen = [r for r in rows if not r["missing"]]
    out["sessions"] = rows
    out["coverage_start"] = seen[0]["session_date"] if seen else None
    if seen:
        s = seen[-1]
        out["latest"] = {"session_date": s["session_date"], "brain": s["brain"], "model": s["model"]}
    return out
