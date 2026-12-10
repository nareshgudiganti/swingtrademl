"""One truthful state per favourite stock, worked out on read (#382 slice S1).

A favourite is a stock someone added to their own list. It may not be in Discover, so nobody may be
collecting its prices or scoring it. This module says, in plain English and in a fixed order, what is
actually true about it. It only READS data already stored (candles, the `tracker` rows of the score
ledger, the active model strategies). It writes nothing, fetches nothing, and never says TRADE or BUY:
a favourite has a score at most, never a trade word.

Order of checks, the first match wins:
  1 not_a_share, 2 waiting_for_data, 3 insufficient_history, 4 stale_data, 5 unsupported_model,
  6 could_not_score, 7 waiting_for_scan, 8 analyzed.
`identity_pending` is informational and never blocks the others. The design's `provider_failure` needs a
table of fetch attempts (slice S2). Until then a failed fetch cannot be told from "no data yet" and is
never shown as a provider failure.

TODO(#382 S2): add `provider_failure` between waiting_for_data and insufficient_history once attempts
are recorded.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from swing_trade_ml.core import bar_freshness, research_config
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem

EXCHANGE = "NSE"
#: Daily bars the reference model needs before it can score anything (`strategies/ml_swing.py`, 260).
MIN_BARS = 260
TRACKER_SOURCE = "tracker"

NOT_A_SHARE = "not_a_share"
WAITING_FOR_DATA = "waiting_for_data"
INSUFFICIENT_HISTORY = "insufficient_history"
STALE_DATA = "stale_data"
UNSUPPORTED_MODEL = "unsupported_model"
COULD_NOT_SCORE = "could_not_score"
WAITING_FOR_SCAN = "waiting_for_scan"
ANALYZED = "analyzed"

#: Reasons `held_read.score_tracked_stocks` writes into the ledger note when it cannot score a favourite.
NOTE_NO_HISTORY = "no price history"
NOTE_TOO_FEW_BARS = "too few bars"  # followed by ": N of M"
NOTE_NO_SCORE = "model gave no score"
NOTE_FAILED = "scoring failed"


@dataclass(frozen=True)
class LedgerFact:
    """The newest `tracker` ledger row for the stock (what `favourite_state` needs of it)."""

    session_date: date
    status: str
    score: float | None
    model_name: str
    model_version: str
    horizon_days: int | None
    note: str | None


@dataclass(frozen=True)
class Facts:
    is_share: bool
    bars: int
    latest_bar: date | None
    model_available: bool
    ledger: LedgerFact | None
    identity_resolved: bool


def _d(day: date) -> str:
    return f"{day.day} {day:%b}"


def _block(state: str, text: str, facts: Facts, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "state": state,
        "text": text,
        "bars": facts.bars,
        "bars_needed": MIN_BARS,
        "last_bar": facts.latest_bar.isoformat() if facts.latest_bar else None,
        "identity_pending": not facts.identity_resolved,
        "as_of": None,
        "score": None,
        "model": None,
        "horizon_days": None,
    }
    out.update(extra)
    return out


def decide(facts: Facts, now: datetime) -> dict[str, Any]:
    """The state block for one favourite. Pure: same facts and clock, same answer."""
    if not facts.is_share:
        return _block(NOT_A_SHARE, "This is not a company share, so it cannot be scored.", facts)
    if facts.bars == 0 or facts.latest_bar is None:
        return _block(
            WAITING_FOR_DATA,
            "Added. We have no price history for this stock yet, so it cannot be scored.",
            facts,
        )
    if facts.bars < MIN_BARS:
        return _block(
            INSUFFICIENT_HISTORY,
            f"Too new to score: it needs about a year of trading history ({MIN_BARS} days) "
            f"and we have {facts.bars}.",
            facts,
        )
    fresh = bar_freshness.assess(facts.latest_bar, now)
    if fresh.status in (bar_freshness.BarStatus.STALE, bar_freshness.BarStatus.MISSING):
        return _block(
            STALE_DATA,
            f"Last price is from {_d(facts.latest_bar)}. We will not score on old prices.",
            facts,
        )
    if not facts.model_available:
        return _block(
            UNSUPPORTED_MODEL,
            "We do not have a model that covers this kind of stock yet, so we show no score.",
            facts,
        )
    row = facts.ledger
    current = row is not None and row.session_date >= facts.latest_bar
    if current and row.status != "scored":
        reason = (row.note or "").strip()
        note = f" Reason: {reason}." if reason else " The reason was not recorded."
        return _block(COULD_NOT_SCORE, f"The latest scan could not score this stock.{note}", facts)
    if not current or row.score is None:
        return _block(
            WAITING_FOR_SCAN,
            "Prices are ready. Its score comes with the next evening scan (after 16:30).",
            facts,
        )
    model = f"{row.model_name} {row.model_version}".strip() or None
    horizon = f"{row.horizon_days}-day view" if row.horizon_days else "horizon not recorded"
    points = round(max(0.0, min(1.0, row.score)) * 100)
    return _block(
        ANALYZED,
        f"Score {points} from the {_d(row.session_date)} close. Model: {model or 'not recorded'}, {horizon}. "
        "A score is not a buy signal.",
        facts,
        as_of=row.session_date.isoformat(),
        score=row.score,
        model=model,
        horizon_days=row.horizon_days,
    )


def _research_horizon(horizon_days: int | None) -> bool:
    """True for a research-only horizon (10D, 15D). None or an unlisted horizon is not."""
    if horizon_days is None:
        return False
    try:
        return research_config.is_research_only(horizon_days)
    except research_config.ResearchConfigError:
        return False


def _newest_ledger(rows: Iterable[Any]) -> LedgerFact | None:
    """The newest session's row; a scored row outranks a gap in the same session, then the newest revision."""
    best = max(rows, key=lambda r: (r.session_date, r.status == "scored", r.revision, r.id), default=None)
    if best is None:
        return None
    return LedgerFact(
        best.session_date,
        best.status,
        best.score,
        best.model_name,
        best.model_version,
        best.horizon_days,
        best.note,
    )


def read_states(
    db: Session, items: list[UserWatchlistItem], now: datetime | None = None
) -> dict[str, dict[str, Any]]:
    """symbol -> state block, for the ACTIVE items given (a removed one gets none). A handful of queries
    for the whole list. Read only. The identity key is used to read the ledger and is never returned."""
    from swing_trade_ml.services.held_read import _reference_strategies
    from swing_trade_ml.services.identity import consumers, ledger
    from swing_trade_ml.services.identity.intelligence_reads import instrument_ids_for

    active = [i for i in items if i.removed_at is None]
    if not active:
        return {}
    now = now or datetime.now(UTC)
    symbols = [i.symbol for i in active]
    inst = {
        t: (iid, typ, is_active)
        for iid, t, typ, is_active in db.execute(
            select(
                Instrument.id, Instrument.tradingsymbol, Instrument.instrument_type, Instrument.is_active
            ).where(Instrument.exchange == EXCHANGE, Instrument.tradingsymbol.in_(symbols))
        ).all()
    }
    # A row with a stock id is resolved through it, so a renamed stock shows the state of its new symbol; the
    # saved symbol is the fallback only when the row has no id (or the id has no listing).
    by_item: dict[str, tuple[int, str | None, bool]] = {}
    by_sid = instrument_ids_for(db, {i.security_id for i in active if i.security_id is not None})
    wanted = {iid for ids in by_sid.values() for iid in ids}
    listed = {
        iid: (iid, typ, is_active)
        for iid, typ, is_active in db.execute(
            select(Instrument.id, Instrument.instrument_type, Instrument.is_active).where(
                Instrument.id.in_(wanted), Instrument.exchange == EXCHANGE
            )
        ).all()
    } if wanted else {}
    for item in active:
        cands = [listed[i] for i in set(by_sid.get(item.security_id, ())) if i in listed]
        cands.sort(key=lambda c: (not c[2], c[0]))  # the active listing first
        if cands:
            by_item[item.symbol] = cands[0]
        elif item.symbol in inst:
            by_item[item.symbol] = inst[item.symbol]
    ids = [v[0] for v in by_item.values()]
    bars: dict[int, tuple[int, date]] = {}
    if ids:
        for iid, n, newest in db.execute(
            select(Candle.instrument_id, func.count(), func.max(Candle.ts))
            .where(Candle.instrument_id.in_(ids), Candle.interval == "day")
            .group_by(Candle.instrument_id)
        ).all():
            bars[iid] = (n, newest.astimezone(IST).date())
    model_available = bool(_reference_strategies(db))
    # Identity and the ledger are read through the read API (consumers, ledger.history), not the tables.
    identity: dict[str, int | None] = {
        i.symbol: i.security_id if i.security_id is not None else consumers.security_for_symbol(db, i.symbol)
        for i in active
    }
    tracker_rows: dict[str, LedgerFact | None] = {}
    for symbol, sid in identity.items():
        newest = bars.get(by_item[symbol][0], (0, None))[1] if symbol in by_item else None
        if sid is None or newest is None:
            continue  # nothing to read: no identity, or no prices to be scored from
        # Only a row for the newest bar's session or later counts: older ones are not tonight's answer.
        rows = ledger.history(db, sid, view="latest", source=TRACKER_SOURCE, since=newest)
        # Research horizons (10D/15D, #352) never reach a member's screen: keep only rows of a product horizon
        # (5D, or none recorded).
        rows = [r for r in rows if not _research_horizon(r.horizon_days)]
        tracker_rows[symbol] = _newest_ledger(rows)
    out: dict[str, dict[str, Any]] = {}
    for item in active:
        found = by_item.get(item.symbol)
        iid, typ, is_active = found if found else (None, None, False)
        n, newest = bars.get(iid, (0, None)) if iid is not None else (0, None)
        resolved = identity[item.symbol] is not None
        facts = Facts(
            # Daily-bar shares are typed EQ; a row with no type recorded is given the benefit of the doubt.
            is_share=found is not None and bool(is_active) and typ in (None, "EQ"),
            bars=n,
            latest_bar=newest,
            model_available=model_available,
            ledger=tracker_rows.get(item.symbol),
            identity_resolved=resolved,
        )
        out[item.symbol] = decide(facts, now)
    return out
