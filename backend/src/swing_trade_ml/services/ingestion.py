"""Market data ingestion: instrument master, historical backfill, live quotes.

Kite rate-limits historical requests to roughly 3/second and caps each call's
date span by interval. Both constraints are handled here so callers can request
"five years of daily bars" without knowing either.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from swing_trade_ml.brokers.kite import kite_broker
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import PositionStatus
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.db.models.market import Candle, CandleArrival, CandleCorrection, Instrument, Quote
from swing_trade_ml.db.models.trading import Position
from swing_trade_ml.services.feature_snapshots import invalidate_snapshots_for_candle_corrections
from swing_trade_ml.services.identity import same_company
from swing_trade_ml.services.ingest_report import classify_error

log = get_logger(__name__)

IST = ZoneInfo("Asia/Kolkata")

# Kite's per-request span limit by interval, in calendar days. Exceeding these
# returns an error rather than truncated data, so a long backfill must be
# chunked into windows this size.
MAX_DAYS_PER_REQUEST: dict[str, int] = {
    "minute": 60,
    "3minute": 100,
    "5minute": 100,
    "10minute": 100,
    "15minute": 200,
    "30minute": 200,
    "60minute": 400,
    "day": 2000,
}

# Kite allows ~3 historical calls/second; 0.35s keeps a margin.
RATE_LIMIT_SLEEP = 0.35


def is_market_open(now: datetime | None = None) -> bool:
    """NSE equity session check: weekday, clock, and known holidays.

    A holiday not yet in core.holidays.NSE_HOLIDAYS still degrades safely —
    the session just looks open and an ingestion run finds no new bars.
    """
    from swing_trade_ml.core import market_session

    return market_session.is_open(now or datetime.now(UTC), include_close=True)


def _apply_reissued_tokens(db: Session, batch: list[dict]) -> tuple[list[dict], int]:
    """Handle the rows the token upsert cannot (#389 S0). Returns (rows left for the upsert, tokens moved).

    The upsert conflicts on `instrument_token` alone, but a stock also has a unique (exchange, symbol). Kite
    re-issues tokens, so a NEW token for a symbol already stored would violate that second constraint, the
    sync would raise, and every other stock in the batch would be lost. For each row:

    * token known, symbol known, SAME row, or token known only: the ordinary upsert handles it (a rename by
      token works as it always did);
    * symbol known with a DIFFERENT token and the new token is free, and the stored row is the SAME company
      (the same normalised name; a missing name cannot be compared): the new token is written onto the
      stock's existing row, so one instrument stays per symbol and its candles, positions and scores stay
      attached; a different or unverifiable company is skipped with a warning (the symbol may be reused);
    * token and symbol belong to DIFFERENT stored rows: ambiguous, so nothing is moved and the row is skipped
      with a warning (never guessed, never raises).
    """
    tokens = [r["instrument_token"] for r in batch]
    symbols = [(r["exchange"], r["tradingsymbol"]) for r in batch]
    by_token = {
        row.instrument_token: row
        for row in db.execute(select(Instrument).where(Instrument.instrument_token.in_(tokens))).scalars()
    }
    by_symbol = {
        (row.exchange, row.tradingsymbol): row
        for row in db.execute(
            select(Instrument).where(
                or_(
                    *[
                        (Instrument.exchange == ex) & (Instrument.tradingsymbol == sym)
                        for ex, sym in set(symbols)
                    ]
                )
            )
        ).scalars()
    }
    keep: list[dict] = []
    moved = 0
    for r in batch:
        holder = by_token.get(r["instrument_token"])
        stored = by_symbol.get((r["exchange"], r["tradingsymbol"]))
        if stored is None or (holder is not None and holder.id == stored.id):
            keep.append(r)
            continue
        if not same_company(name_a=stored.name, name_b=r.get("name")):
            # A symbol can be handed to a different company. Its token is not moved onto the old company's
            # row (that would give the new company the old one's candles and scores): skipped, for review.
            log.warning(
                "ingestion.instruments.symbol_reused_or_unverified",
                symbol=r["tradingsymbol"],
                token=r["instrument_token"],
            )
            continue
        if holder is not None:  # the new token and the symbol are held by two different stored stocks
            log.warning(
                "ingestion.instruments.token_conflict",
                symbol=r["tradingsymbol"],
                token=r["instrument_token"],
                stored_symbol=holder.tradingsymbol,
            )
            continue
        db.execute(
            update(Instrument)
            .where(Instrument.id == stored.id)
            .values(
                instrument_token=r["instrument_token"],
                exchange_token=r.get("exchange_token"),
                name=r.get("name"),
                segment=r.get("segment"),
                lot_size=r["lot_size"],
                tick_size=r["tick_size"],
                is_active=True,
            )
        )
        log.info(
            "ingestion.instruments.token_reissued",
            symbol=r["tradingsymbol"],
            old_token=stored.instrument_token,
            new_token=r["instrument_token"],
        )
        moved += 1
    return keep, moved


def sync_instruments(db: Session, exchange: str = "NSE", equity_only: bool = True) -> int:
    """Refresh the instrument master from Kite's daily dump.

    Instrument tokens are reassigned on corporate actions, so this must be
    re-run periodically or historical requests start failing on stale tokens.
    """
    log.info("ingestion.instruments.start", exchange=exchange)
    raw = kite_broker.get_instruments(exchange)

    rows = []
    for item in raw:
        if equity_only and item.get("instrument_type") != "EQ":
            continue
        rows.append(
            {
                "instrument_token": item["instrument_token"],
                "exchange_token": item.get("exchange_token"),
                "tradingsymbol": item["tradingsymbol"],
                "name": item.get("name"),
                "exchange": item.get("exchange", exchange),
                "segment": item.get("segment"),
                "instrument_type": item.get("instrument_type"),
                "lot_size": item.get("lot_size") or 1,
                "tick_size": item.get("tick_size") or 0.05,
                "expiry": item.get("expiry") or None,
            }
        )

    if not rows:
        log.warning("ingestion.instruments.empty", exchange=exchange)
        return 0

    # Postgres caps a single query at 65535 bind parameters. NSE's "EQ" dump
    # (main board + SME + ETFs, all typed EQ) comfortably exceeds
    # 65535 / 10 columns ≈ 6553 rows in one INSERT, so this must be batched —
    # a single-statement bulk insert broke outright the first time this ran
    # against a real Kite instrument dump.
    batch_size = 3000
    reissued = 0
    for i in range(0, len(rows), batch_size):
        batch, moved = _apply_reissued_tokens(db, rows[i : i + batch_size])
        reissued += moved
        if not batch:
            continue
        # Upsert on instrument_token: the same symbol may reappear with
        # updated metadata, and is_watchlisted must survive the refresh.
        stmt = pg_insert(Instrument).values(batch)
        stmt = stmt.on_conflict_do_update(
            index_elements=[Instrument.instrument_token],
            set_={
                "tradingsymbol": stmt.excluded.tradingsymbol,
                "name": stmt.excluded.name,
                "segment": stmt.excluded.segment,
                "lot_size": stmt.excluded.lot_size,
                "tick_size": stmt.excluded.tick_size,
                "is_active": True,
            },
        )
        db.execute(stmt)
    db.commit()

    log.info("ingestion.instruments.done", exchange=exchange, count=len(rows), reissued_tokens=reissued)
    return len(rows)


def set_watchlist(db: Session, symbols: list[str], exchange: str = "NSE") -> list[str]:
    """Mark exactly these symbols as watchlisted, clearing any previous set."""
    db.query(Instrument).filter(Instrument.is_watchlisted.is_(True)).update(
        {"is_watchlisted": False}
    )

    wanted = [s.strip().upper() for s in symbols if s.strip()]
    matched = list(
        db.execute(
            select(Instrument).where(
                Instrument.tradingsymbol.in_(wanted), Instrument.exchange == exchange
            )
        )
        .scalars()
        .all()
    )
    for inst in matched:
        inst.is_watchlisted = True
    from swing_trade_ml.services.watchlist_snapshots import record_watchlist_snapshot

    record_watchlist_snapshot(db)

    found = {i.tradingsymbol for i in matched}
    missing = sorted(set(wanted) - found)
    if missing:
        log.warning("ingestion.watchlist.unmatched", symbols=missing)
    log.info("ingestion.watchlist.set", count=len(matched))
    return sorted(found)


def ensure_context_index(db: Session, symbol: str, exchange: str = "NSE") -> Instrument:
    """Get (or create) the Instrument row for a feature-input index symbol —
    the primary benchmark, a sector index (ml.sector_map), or INDIA VIX.

    Deliberately bypasses sync_instruments()/equity_only: Kite's own dump
    reports every index with instrument_type="EQ" (confirmed live — same
    value every real equity carries), so that filter can't distinguish it.
    Matched by exact tradingsymbol instead, which is unambiguous.

    Never watchlisted — is_watchlisted drives every automatic backfill/scan/
    training instrument loop in this codebase, and every one of these is a
    feature input, not a trading candidate.
    """
    existing = db.execute(
        select(Instrument).where(
            Instrument.tradingsymbol == symbol, Instrument.exchange == exchange
        )
    ).scalar_one_or_none()
    if existing is not None:
        # A prior plain sync-instruments run may already have this row —
        # Kite's own instrument_type for an index is an unhelpful "EQ" (same
        # as every real equity), so a row created that way needs correcting
        # rather than trusted as-is. Also guard against a stale accidental
        # watchlisting the same way.
        changed = False
        if existing.instrument_type != "INDEX":
            existing.instrument_type = "INDEX"
            changed = True
        if existing.is_watchlisted:
            existing.is_watchlisted = False
            changed = True
        if changed:
            db.commit()
            db.refresh(existing)
        return existing

    raw = kite_broker.get_instruments(exchange)
    match = next((item for item in raw if item.get("tradingsymbol") == symbol), None)
    if match is None:
        raise ValueError(f"'{symbol}' not found in Kite's {exchange} instrument dump")

    instrument = Instrument(
        instrument_token=match["instrument_token"],
        exchange_token=match.get("exchange_token"),
        tradingsymbol=symbol,
        name=match.get("name"),
        exchange=match.get("exchange", exchange),
        segment=match.get("segment"),
        # Distinct from Kite's own (unhelpful) "EQ" value, so any future
        # instrument_type != "INDEX" guard doesn't depend on Kite's quirk.
        instrument_type="INDEX",
        lot_size=match.get("lot_size") or 1,
        tick_size=match.get("tick_size") or 0.05,
        is_watchlisted=False,
        is_active=True,
    )
    db.add(instrument)
    db.commit()
    db.refresh(instrument)
    log.info("ingestion.context_index.created", symbol=symbol, token=instrument.instrument_token)
    return instrument


def ensure_benchmark_index(db: Session, exchange: str = "NSE") -> Instrument:
    """Get (or create) the Instrument row for settings.BENCHMARK_INDEX_SYMBOL."""
    return ensure_context_index(db, settings.BENCHMARK_INDEX_SYMBOL, exchange)


def backfill_context_index(
    db: Session, symbol: str, interval: str = "day", days: int | None = None
) -> int:
    """Top up one feature-input index's own candle history — same mechanics
    as a regular instrument (backfill_instrument doesn't check
    is_watchlisted), just reached by a dedicated call since these are never
    watchlisted."""
    instrument = ensure_context_index(db, symbol)
    return backfill_instrument(db, instrument, interval, days, incremental=True)


def backfill_index(db: Session, interval: str = "day", days: int | None = None) -> int:
    """Top up the primary benchmark's own candle history."""
    return backfill_context_index(db, settings.BENCHMARK_INDEX_SYMBOL, interval, days)


def backfill_context_indices(
    db: Session, interval: str = "day", days: int | None = None
) -> dict[str, int]:
    """Top up every sector index + INDIA VIX the feature pipeline needs,
    beyond the primary benchmark (see ml.sector_map.CONTEXT_INDEX_SYMBOLS).
    One bad symbol doesn't abort the rest, same pattern as _backfill_many."""
    from swing_trade_ml.ml.sector_map import CONTEXT_INDEX_SYMBOLS

    results: dict[str, int] = {}
    for symbol in CONTEXT_INDEX_SYMBOLS:
        try:
            results[symbol] = backfill_context_index(db, symbol, interval, days)
        except Exception as exc:  # noqa: BLE001
            log.error(
                "ingestion.context_index.failed",
                symbol=symbol,
                error_kind=type(exc).__name__,
                reason=classify_error(exc),
            )
            results[symbol] = 0

    log.info(
        "ingestion.context_indices.done", symbols=len(results), bars=sum(results.values())
    )
    return results


def _upsert_candles(db: Session, instrument_id: int, interval: str, bars: list[dict]) -> int:
    """Insert bars, updating any that already exist.

    Backfill windows overlap by design (the last stored bar is re-requested to
    catch a partially-formed candle), so this must be idempotent.
    """
    if not bars:
        return 0

    rows = [
        {
            "instrument_id": instrument_id,
            "interval": interval,
            "ts": bar["date"],
            "open": float(bar["open"]),
            "high": float(bar["high"]),
            "low": float(bar["low"]),
            "close": float(bar["close"]),
            "volume": int(bar.get("volume") or 0),
        }
        for bar in bars
    ]

    ts_keys = [r["ts"] for r in rows]
    existing = {
        c.ts: c
        for c in db.execute(
            select(Candle).where(
                Candle.instrument_id == instrument_id,
                Candle.interval == interval,
                Candle.ts.in_(ts_keys),
            )
        ).scalars()
    }
    now = datetime.now(UTC)
    correction_ts: list[datetime] = []
    for row in rows:
        old = existing.get(row["ts"])
        if old is None:
            continue
        changed = (
            old.open != row["open"]
            or old.high != row["high"]
            or old.low != row["low"]
            or old.close != row["close"]
            or int(old.volume or 0) != row["volume"]
        )
        if changed:
            correction_ts.append(row["ts"])
            db.add(
                CandleCorrection(
                    instrument_id=instrument_id,
                    interval=interval,
                    ts=row["ts"],
                    old_open=old.open,
                    old_high=old.high,
                    old_low=old.low,
                    old_close=old.close,
                    old_volume=int(old.volume or 0),
                    new_open=row["open"],
                    new_high=row["high"],
                    new_low=row["low"],
                    new_close=row["close"],
                    new_volume=row["volume"],
                    corrected_at=now,
                )
            )

    stmt = pg_insert(Candle).values(rows)
    stmt = stmt.on_conflict_do_update(
        # Conflict target is the primary key (instrument_id, interval, ts).
        index_elements=["instrument_id", "interval", "ts"],
        set_={
            "open": stmt.excluded.open,
            "high": stmt.excluded.high,
            "low": stmt.excluded.low,
            "close": stmt.excluded.close,
            "volume": stmt.excluded.volume,
        },
    )
    db.execute(stmt)
    # First arrival of each bar; a bar already recorded keeps its original time (audit F-07).
    arrivals = pg_insert(CandleArrival).values(
        [
            {"instrument_id": instrument_id, "interval": interval, "ts": r["ts"], "received_at": now}
            for r in rows
        ]
    )
    db.execute(arrivals.on_conflict_do_nothing(index_elements=["instrument_id", "interval", "ts"]))
    try:
        invalidate_snapshots_for_candle_corrections(db, instrument_id, interval, correction_ts)
    except Exception:
        # The saved inputs could not be copied or removed. Store none of this stock's bars rather than a
        # correction without it, and leave the session usable for the next stock of the batch.
        db.rollback()
        raise
    db.commit()
    return len(rows)


def backfill_instrument(
    db: Session,
    instrument: Instrument,
    interval: str = "day",
    days: int | None = None,
    incremental: bool = True,
    *,
    failures: dict[str, str] | None = None,
) -> int:
    """Fetch history for one instrument, chunked to respect Kite's span limits.

    With `incremental`, only the gap since the newest stored bar is requested —
    a daily top-up costs one small call instead of re-downloading five years.

    `failures`, if given, collects symbol -> reason (services/ingest_report.REASONS) for a window
    that failed; the last failure wins. The return value is unchanged.
    """
    days = days or settings.HISTORICAL_BACKFILL_DAYS
    to_date = datetime.now(IST)
    from_date = to_date - timedelta(days=days)

    if incremental:
        latest = db.execute(
            select(Candle.ts)
            .where(Candle.instrument_id == instrument.id, Candle.interval == interval)
            .order_by(Candle.ts.desc())
            .limit(1)
        ).scalar_one_or_none()
        if latest is not None:
            # Step back a day so the most recent (possibly incomplete) bar is
            # re-fetched and corrected rather than left stale.
            from_date = max(from_date, latest.astimezone(IST) - timedelta(days=1))

    if from_date >= to_date:
        return 0

    chunk_days = MAX_DAYS_PER_REQUEST.get(interval, 200)
    total = 0
    cursor = from_date

    while cursor < to_date:
        window_end = min(cursor + timedelta(days=chunk_days), to_date)
        try:
            bars = kite_broker.get_historical_data(
                instrument.instrument_token, cursor, window_end, interval, db
            )
        except Exception as exc:  # noqa: BLE001 — skip this window, keep the rest
            log.error(
                "ingestion.backfill.window_failed",
                symbol=instrument.tradingsymbol,
                start=cursor.date().isoformat(),
                # Never the message: a Kite error can quote the api_key or access token.
                error_kind=type(exc).__name__,
                reason=classify_error(exc),
            )
            if failures is not None:
                failures[instrument.tradingsymbol] = classify_error(exc)
            cursor = window_end
            continue

        total += _upsert_candles(db, instrument.id, interval, bars)
        cursor = window_end
        time.sleep(RATE_LIMIT_SLEEP)

    log.info(
        "ingestion.backfill.done",
        symbol=instrument.tradingsymbol,
        interval=interval,
        bars=total,
    )
    return total


def backfill_watchlist(
    db: Session,
    interval: str = "day",
    days: int | None = None,
    incremental: bool = True,
    *,
    failures: dict[str, str] | None = None,
) -> dict[str, int]:
    """Backfill every watchlisted instrument. Long-running — call as a job."""
    instruments = list(
        db.execute(select(Instrument).where(Instrument.is_watchlisted.is_(True)))
        .scalars()
        .all()
    )
    if not instruments:
        log.warning("ingestion.backfill.no_watchlist")
        return {}

    return _backfill_many(db, instruments, interval, days, incremental, failures=failures)


def backfill_symbols(
    db: Session, symbols: list[str], interval: str = "day",
    days: int | None = None, incremental: bool = True, exchange: str | None = None,
    *, failures: dict[str, str] | None = None,
) -> dict[str, int]:
    """Backfill an explicit symbol list, independent of the watchlist flag —
    the daily top-up for a strategy that deliberately keeps its own
    instruments unwatchlisted (see strategies/ml_swing.py's model_name param
    and the mid-cap strategy, which stays out of every is_watchlisted=True
    path — predict_watchlist/Recommendations, refresh_quotes, coverage — on
    purpose, so it's never scored with the wrong model)."""
    wanted = [s.strip().upper() for s in symbols if s.strip()]
    query = select(Instrument).where(Instrument.tradingsymbol.in_(wanted))
    if exchange is not None:  # e.g. Groww holdings: only the NSE listing they were matched to
        query = query.where(Instrument.exchange == exchange)
    instruments = list(db.execute(query).scalars().all())
    if not instruments:
        log.warning("ingestion.backfill.no_symbols_matched", symbols=wanted)
        return {}

    return _backfill_many(db, instruments, interval, days, incremental, failures=failures)


def _backfill_many(
    db: Session, instruments: list[Instrument], interval: str,
    days: int | None, incremental: bool,
    *, failures: dict[str, str] | None = None,
) -> dict[str, int]:
    results: dict[str, int] = {}
    for inst in instruments:
        try:
            results[inst.tradingsymbol] = backfill_instrument(
                db, inst, interval, days, incremental, failures=failures
            )
        except Exception as exc:  # noqa: BLE001
            reason = classify_error(exc)
            log.error(
                "ingestion.backfill.failed",
                symbol=inst.tradingsymbol,
                error_kind=type(exc).__name__,
                reason=reason,
            )
            if failures is not None:
                failures[inst.tradingsymbol] = reason
            results[inst.tradingsymbol] = 0

    log.info("ingestion.backfill.batch_done", instruments=len(results), bars=sum(results.values()))
    return results


def refresh_quotes(db: Session) -> int:
    """Poll live quotes for the watchlist *and every open position* into the
    `quotes` table.

    One row per instrument, updated in place — this is the "what is it worth
    right now" source for mark-to-market and the dashboard.

    Open positions are included deliberately. Polling only the watchlist meant
    a position in a symbol that isn't watchlisted — every holding imported
    from a real Zerodha account, for instance — had no quote row at all, so
    mark_to_market had nothing to write and `current_price` sat frozen at the
    entry price forever. The position read as flat no matter what the market
    did, and day P&L and the equity snapshot were computed off that stale
    number. Anything this app tracks, it should be able to price.
    """
    if not kite_broker.is_authenticated:
        log.debug("ingestion.quotes.no_session")
        return 0

    instruments = list(
        db.execute(
            select(Instrument).where(
                or_(
                    Instrument.is_watchlisted.is_(True),
                    Instrument.id.in_(
                        select(Position.instrument_id).where(
                            Position.status == PositionStatus.OPEN
                        )
                    ),
                )
            )
        )
        .scalars()
        .all()
    )
    if not instruments:
        return 0

    by_key = {i.symbol_key: i for i in instruments}
    try:
        quotes = kite_broker.get_quote(list(by_key), db)
    except Exception as exc:  # noqa: BLE001
        log.error("ingestion.quotes.failed", error=str(exc))
        return 0

    now = datetime.now(UTC)
    rows = []
    for key, data in quotes.items():
        inst = by_key.get(key)
        if inst is None:
            continue
        ohlc = data.get("ohlc", {})
        prev_close = ohlc.get("close") or 0
        # A quote with no price is skipped, never stored as a fresh 0.0 (#471): the last good quote stays,
        # honestly old, and the paper broker's freshness check handles it.
        raw_price = data.get("last_price")
        if raw_price is None or float(raw_price) <= 0:
            log.warning("ingestion.quotes.no_price", symbol=key)
            continue
        last_price = float(raw_price)
        rows.append(
            {
                "instrument_id": inst.id,
                "last_price": last_price,
                "open": ohlc.get("open"),
                "high": ohlc.get("high"),
                "low": ohlc.get("low"),
                "close": prev_close,
                "volume": data.get("volume"),
                "change_pct": ((last_price / prev_close - 1) * 100) if prev_close else None,
                "ts": now,
            }
        )

    if not rows:
        return 0

    stmt = pg_insert(Quote).values(rows)
    stmt = stmt.on_conflict_do_update(
        index_elements=[Quote.instrument_id],
        set_={
            "last_price": stmt.excluded.last_price,
            "open": stmt.excluded.open,
            "high": stmt.excluded.high,
            "low": stmt.excluded.low,
            "close": stmt.excluded.close,
            "volume": stmt.excluded.volume,
            "change_pct": stmt.excluded.change_pct,
            "ts": stmt.excluded.ts,
        },
    )
    db.execute(stmt)
    db.commit()

    log.info("ingestion.quotes.refreshed", count=len(rows))
    return len(rows)
