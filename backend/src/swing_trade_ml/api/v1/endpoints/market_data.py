"""Historical candles, live quotes, and backfill triggers."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, status
from sqlalchemy import select

from swing_trade_ml.api.deps import DbSession, PrincipalDep
from swing_trade_ml.brokers import get_broker
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.core.market_session import last_closed_trading_day
from swing_trade_ml.db.models.market import Candle, Instrument, Quote
from swing_trade_ml.db.session import session_scope
from swing_trade_ml.ml.market_context import current_regime
from swing_trade_ml.schemas import (
    BackfillRequest,
    CandleOut,
    MessageResponse,
    PriceSnapshotOut,
    QuoteOut,
)
from swing_trade_ml.services import ingestion, market_feeds
from swing_trade_ml.services.quote_snapshot import (
    STALE_AFTER_SECONDS,
    QuotePoint,
    build_snapshot,
    candle_points,
)

IST = ZoneInfo("Asia/Kolkata")
log = get_logger(__name__)

router = APIRouter(prefix="/market-data", tags=["market-data"])


def _resolve(db, symbol: str, exchange: str = "NSE") -> Instrument:
    instrument = db.execute(
        select(Instrument).where(
            Instrument.tradingsymbol == symbol.upper(), Instrument.exchange == exchange
        )
    ).scalar_one_or_none()
    if instrument is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"Unknown instrument {exchange}:{symbol.upper()} — run POST /instruments/sync",
        )
    return instrument


@router.get("/candles/{symbol}", response_model=list[CandleOut])
def get_candles(
    symbol: str,
    db: DbSession,
    interval: str = "day",
    limit: int = Query(500, le=5000),
    exchange: str = "NSE",
) -> list[CandleOut]:
    """Stored candles, newest last — the order charts and indicators expect."""
    instrument = _resolve(db, symbol, exchange)
    rows = list(
        db.execute(
            select(Candle)
            .where(Candle.instrument_id == instrument.id, Candle.interval == interval)
            .order_by(Candle.ts.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )
    from swing_trade_ml.services.identity.consumers import security_for_instrument

    security_id = security_for_instrument(db, instrument.id)  # D25: the permanent identity
    return [
        CandleOut(
            security_id=security_id, ts=r.ts, open=r.open, high=r.high, low=r.low, close=r.close, volume=r.volume
        )
        for r in reversed(rows)
    ]


@router.get("/quote/{symbol}", response_model=QuoteOut)
def get_quote(symbol: str, db: DbSession, exchange: str = "NSE") -> Quote:
    instrument = _resolve(db, symbol, exchange)
    quote = db.execute(
        select(Quote).where(Quote.instrument_id == instrument.id)
    ).scalar_one_or_none()
    if quote is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "No quote cached yet — the poller runs during market hours, "
            "or call POST /market-data/refresh-quotes",
        )
    return quote


@router.get("/snapshot/{symbol}", response_model=PriceSnapshotOut)
def get_price_snapshot(symbol: str, db: DbSession, exchange: str = "NSE") -> PriceSnapshotOut:
    """The price to show for a stock, labelled with what it is and as of when.

    Read-only. A stored brain decision keeps the price it was made on; this is
    the separate, current price. A stale or mismatched quote is flagged here,
    never silently shown as live.
    """
    instrument = _resolve(db, symbol, exchange)
    quote_row = db.execute(
        select(Quote).where(Quote.instrument_id == instrument.id)
    ).scalar_one_or_none()
    candle_rows = list(
        db.execute(
            select(Candle)
            .where(Candle.instrument_id == instrument.id, Candle.interval == "day")
            .order_by(Candle.ts.desc())
            .limit(10)
        )
        .scalars()
        .all()
    )
    quote = (
        QuotePoint(last_price=quote_row.last_price, prev_close=quote_row.close, ts=quote_row.ts)
        if quote_row is not None
        else None
    )
    snap = build_snapshot(
        datetime.now(IST), quote, candle_points(list(reversed(candle_rows)))
    )
    return PriceSnapshotOut(symbol=instrument.tradingsymbol, **{**asdict(snap), "state": snap.state.value})


def _stored_prices(keys: list[str], db: DbSession, now: datetime | None = None) -> dict[str, float]:
    """The cached quote of each stock, or its last finished daily close where that is later and the quote
    is not a current one (the rule of the paper broker's own fallback). Never asks the broker."""
    now = now or datetime.now(IST)
    last_day = last_closed_trading_day(now)
    finished = datetime.combine(last_day + timedelta(days=1), time(0, 0), tzinfo=IST)
    out: dict[str, float] = {}
    for key in keys:
        exchange, _, symbol = key.partition(":")
        stock = select(Instrument.id).where(
            Instrument.tradingsymbol == symbol, Instrument.exchange == exchange
        )
        quote = db.scalar(select(Quote).where(Quote.instrument_id.in_(stock), Quote.last_price > 0).limit(1))
        bar = db.scalar(
            select(Candle)
            .where(Candle.instrument_id.in_(stock), Candle.interval == "day", Candle.ts < finished)
            .order_by(Candle.ts.desc())
            .limit(1)
        )
        if bar is not None and quote is not None:
            closed_at = datetime.combine(bar.ts.astimezone(IST).date(), settings.market_close, tzinfo=IST)
            same_day = quote.ts.astimezone(IST).date() == now.astimezone(IST).date()
            current = same_day and 0 <= (now - quote.ts).total_seconds() <= STALE_AFTER_SECONDS
            bar = bar if closed_at > quote.ts and not current else None
        if bar is not None or quote is not None:
            out[key] = float(bar.close if bar is not None else quote.last_price)
    return out


@router.get("/ltp", response_model=dict[str, float])
def get_ltp(
    db: DbSession,
    principal: PrincipalDep,
    symbols: str = Query(..., description="Comma-separated, e.g. NSE:INFY,NSE:TCS"),
) -> dict[str, float]:
    keys = [s.strip().upper() for s in symbols.split(",") if s.strip()]
    if principal.service_scope is not None:
        # A broker call may sign in again and store the new session: a read-only key must not cause that.
        return _stored_prices(keys, db)
    return get_broker().get_ltp(keys, db)


@router.get("/feeds/status", response_model=dict)
def feeds_status(db: DbSession) -> dict:
    """When each NSE information feed last updated, and how much is stored."""
    return market_feeds.feed_status(db)


@router.post("/feeds/refresh", response_model=dict)
def feeds_refresh(db: DbSession) -> dict:
    run = market_feeds.run_daily_feeds(db)
    return {"added": run.added, "errors": run.errors}


@router.post("/feeds/backfill", response_model=MessageResponse, status_code=status.HTTP_202_ACCEPTED)
def feeds_backfill(background: BackgroundTasks, days: int = 365) -> MessageResponse:
    """Download delivery history, one NSE file per trading day. Runs in the
    background — a year is a few hundred files and takes minutes."""
    days = max(1, min(days, 1500))

    def _run() -> None:
        with session_scope() as db:
            today = datetime.now(IST).date()
            result = market_feeds.backfill_bhavcopy(db, today - timedelta(days=days), today)
            log.info("feeds.backfill.done", **result)

    background.add_task(_run)
    return MessageResponse(message=f"Downloading {days} days of delivery history in the background")


@router.post("/refresh-quotes", response_model=MessageResponse)
def refresh_quotes(db: DbSession) -> MessageResponse:
    count = ingestion.refresh_quotes(db)
    return MessageResponse(message=f"Refreshed {count} quotes")


@router.post("/backfill", response_model=MessageResponse, status_code=status.HTTP_202_ACCEPTED)
def backfill(payload: BackfillRequest, background: BackgroundTasks) -> MessageResponse:
    """Fetch historical candles.

    Always backgrounded: five years of daily bars across a 10-symbol watchlist
    takes minutes once Kite's rate limit is respected, far past any sensible
    HTTP timeout.
    """

    def _run() -> None:
        with session_scope() as db:
            if payload.symbols:
                for symbol in payload.symbols:
                    instrument = db.execute(
                        select(Instrument).where(Instrument.tradingsymbol == symbol.upper())
                    ).scalar_one_or_none()
                    if instrument:
                        ingestion.backfill_instrument(
                            db, instrument, payload.interval, payload.days, payload.incremental
                        )
            else:
                ingestion.backfill_watchlist(
                    db, payload.interval, payload.days, payload.incremental
                )

    background.add_task(_run)
    target = ", ".join(payload.symbols) if payload.symbols else "the full watchlist"
    return MessageResponse(
        message=f"Backfill started for {target}",
        detail="This can take several minutes; watch the server logs for progress.",
    )


@router.get("/regime", response_model=dict)
def market_regime(db: DbSession, interval: str = "day") -> dict:
    """Bullish/bearish trend and a volatility level for the broad market —
    not a new model, just the NIFTY-relative context ml_swing already uses
    internally (see strategies/ml_swing.py's bear-market/falling-knife
    filters), surfaced directly instead of buried inside a feature column.
    """
    return current_regime(db, interval)


@router.get("/sectors", response_model=dict[str, str | None])
def sectors(symbols: str = "") -> dict[str, str | None]:
    """Plain sector name per stock (comma-separated symbols); null if unmapped.

    A pure lookup in ml/sector_map.py, the same map the risk layer groups
    by. Nothing is read from the database and nothing is guessed.
    """
    from swing_trade_ml.ml.sector_map import get_sector_bucket, sector_display_name

    out: dict[str, str | None] = {}
    for raw in symbols.split(","):
        symbol = raw.strip().upper()
        if not symbol:
            continue
        bucket = get_sector_bucket(symbol)
        out[symbol] = sector_display_name(bucket) if bucket else None
    return out


@router.get("/coverage", response_model=list[dict])
def coverage(db: DbSession, interval: str = "day") -> list[dict]:
    """Per-symbol candle counts and date ranges.

    The first thing to check when training complains about insufficient data.
    """
    from sqlalchemy import func

    rows = db.execute(
        select(
            Instrument.tradingsymbol,
            # candles has a composite natural key and no surrogate id column
            func.count(),
            func.min(Candle.ts),
            func.max(Candle.ts),
        )
        .join(Candle, Candle.instrument_id == Instrument.id)
        .where(Candle.interval == interval, Instrument.is_watchlisted.is_(True))
        .group_by(Instrument.tradingsymbol)
        .order_by(Instrument.tradingsymbol)
    ).all()

    return [
        {
            "symbol": symbol,
            "candles": count,
            # A daily bar is stamped at India midnight (18:30 UTC the day before): its day is the IST date.
            "from": start.astimezone(IST).date().isoformat() if start else None,
            "to": end.astimezone(IST).date().isoformat() if end else None,
        }
        for symbol, count, start, end in rows
    ]
