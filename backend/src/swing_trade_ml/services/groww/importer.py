"""Backfill Groww trade history from an exported report (#687, part of #388).

The owner downloads an order/trade history report from Groww and uploads it. The file is first PREVIEWED
(nothing is written), then APPLIED with the preview's token; apply writes exactly what the preview showed, and
refuses a file or ledger that changed in between. Display and bookkeeping only: nothing here places an order.

!! The column names below are an ASSUMPTION. No real Groww export has been seen yet. All that depends on
!! the report's layout lives in `FIELD_ALIASES`, `DATE_FORMATS` and `SIDE_WORDS`: once the owner provides a
!! sanitized sample (headers and one or two fictional-looking rows), only those three tables need correcting.

Rules (never guess):
- A row that cannot be read (missing or bad stock, side, quantity, price or date; not executed) is `invalid`.
- A readable row whose stock cannot be identified, or that repeats an identical row of the same file, is
  `unresolved` and is not stored.
- A row with a broker trade id is `already_present` when that id is in the ledger. A row with none gets a
  deterministic key (a hash of stock, side, quantity, price and time) and is `already_present` when the ledger
  already holds that execution, whatever its source (so live capture and a report never double-count).
- Everything else is `new`: stored as an import fill with its provenance (batch id, hashes, never the file).
- A buy date is backfilled onto a tracker row only when the stored history adds up exactly to the shares held.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
from collections import deque
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.base import utcnow
from swing_trade_ml.db.models.groww import (
    FILL_SOURCE_IMPORT,
    REC_LINKED,
    SIDE_BUY,
    SIDE_SELL,
    SYNC_COMPLETE,
    GrowwFill,
    GrowwHolding,
    GrowwImportBatch,
    GrowwSync,
)
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem, UserWatchlistItemChange
from swing_trade_ml.services.groww import fills as groww_fills
from swing_trade_ml.services.groww import recommendation
from swing_trade_ml.services.groww import security as groww_security

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 5000
SHOWN_ROWS = 500
CHANGED_BY = "groww_import"
HELD = "held"
_EPS = 1e-6

NEW, PRESENT, UNRESOLVED, INVALID = "new", "already_present", "unresolved", "invalid"

# canonical field -> accepted header names (compared lower-case, letters and digits only)
FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "symbol": ("symbol", "stockname", "stock", "tradingsymbol", "scripname", "companyname", "name"),
    "isin": ("isin", "isincode"),
    "side": ("type", "tradetype", "transactiontype", "side", "buysell", "action"),
    "quantity": ("quantity", "qty", "tradedquantity", "executedquantity", "filledquantity"),
    "price": (
        "price",
        "tradeprice",
        "executionprice",
        "executedprice",
        "averageprice",
        "rate",
        "filledprice",
    ),
    "datetime": (
        "executiondateandtime",
        "executiondatetime",
        "tradedatetime",
        "datetime",
        "executedat",
        "timestamp",
    ),
    "date": ("tradedate", "executiondate", "date", "orderdate"),
    "time": ("time", "executiontime", "tradetime", "ordertime"),
    "trade_id": ("tradeid", "exchangetradeid", "growwtradeid", "tradenumber"),
    "order_id": ("orderid", "growworderid", "ordernumber", "exchangeorderid"),
    "status": ("status", "orderstatus", "tradestatus"),
    "product": ("product", "producttype", "segment"),
}
SIDE_WORDS = {
    "BUY": SIDE_BUY,
    "B": SIDE_BUY,
    "PURCHASE": SIDE_BUY,
    "SELL": SIDE_SELL,
    "S": SIDE_SELL,
    "SALE": SIDE_SELL,
}
# (format, has a clock time)
DATE_FORMATS: tuple[tuple[str, bool], ...] = (
    ("%Y-%m-%dT%H:%M:%S", True),
    ("%Y-%m-%d %H:%M:%S", True),
    ("%Y-%m-%d %H:%M", True),
    ("%d-%m-%Y %H:%M:%S", True),
    ("%d-%m-%Y %H:%M", True),
    ("%d/%m/%Y %H:%M:%S", True),
    ("%d/%m/%Y %H:%M", True),
    ("%d-%b-%Y %H:%M:%S", True),
    ("%d %b %Y %I:%M %p", True),
    ("%d %b %Y %I:%M:%S %p", True),
    ("%d-%m-%Y %I:%M %p", True),
    ("%Y-%m-%d", False),
    ("%d-%m-%Y", False),
    ("%d/%m/%Y", False),
    ("%d-%b-%Y", False),
    ("%d %b %Y", False),
)
EXECUTED_WORDS = {"EXECUTED", "COMPLETE", "COMPLETED", "FILLED", "TRADED", "SUCCESS"}

REASON_TEXT = {
    "bad_stock": "The stock name or ISIN is missing.",
    "bad_side": "The row does not say clearly whether it was a buy or a sell.",
    "bad_quantity": "The quantity is missing or not a positive number.",
    "bad_price": "The price is missing or not a positive number.",
    "bad_time": "The date or time could not be read.",
    "future_time": "The date is in the future.",
    "not_executed": "The order was not executed.",
    "stock_not_identified": "This stock could not be matched to a Groww stock, so it was not added.",
    "repeated_in_file": "An identical row appears earlier in this file. It was not added twice.",
    "in_ledger": "Already recorded (same broker trade id).",
    "same_execution": "Already recorded (same stock, side, quantity, price and time).",
}


class ImportFileError(ValueError):
    """The file as a whole cannot be used (not a readable table, or required columns are missing)."""


class ChangedSincePreview(Exception):  # noqa: N818 - name fixed by the task interface
    """The file or the stored fills are not what the preview showed."""


@dataclass
class Row:
    number: int
    symbol: str | None
    isin: str | None
    side: str
    quantity: float
    price: float
    traded_at: datetime
    time_known: bool
    trade_id: str | None
    order_id: str | None
    product: str | None


# --- reading the file ---------------------------------------------------------------------------------------


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _decode(raw: bytes) -> str:
    if len(raw) > MAX_BYTES:
        raise ImportFileError("The file is too large (limit 5 MB).")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ImportFileError("The file could not be read as text. Export it as CSV.")


def _column_map(header: list[str]) -> dict[str, int]:
    """canonical field -> column index. A header name is used for one field only; the more specific field
    (date-time, trade id) claims it before the generic one."""
    cells = [_norm(c) for c in header]
    mapping: dict[str, int] = {}
    taken: set[int] = set()
    for field in FIELD_ALIASES:
        for alias in FIELD_ALIASES[field]:
            if alias in cells and cells.index(alias) not in taken:
                mapping[field] = cells.index(alias)
                taken.add(mapping[field])
                break
    return mapping


def _usable(mapping: dict[str, int]) -> bool:
    return (
        ("symbol" in mapping or "isin" in mapping)
        and {"side", "quantity", "price"} <= set(mapping)
        and ("datetime" in mapping or "date" in mapping)
    )


def read_table(raw: bytes) -> tuple[dict[str, int], list[tuple[int, list[str]]]]:
    """(column map, [(file line number, cells)]) below the header. Lines above the header (a report title, the
    account holder's name) are skipped and never kept."""
    text = _decode(raw)
    sample = text[:4096]
    delimiter = max(",;\t", key=sample.count)
    lines = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    for index, cells in enumerate(lines[:40]):
        mapping = _column_map(cells)
        if _usable(mapping):
            body = [
                (i + 1, row)
                for i, row in enumerate(lines[index + 1 :], start=index + 1)
                if any(c.strip() for c in row)
            ]
            if len(body) > MAX_ROWS:
                raise ImportFileError(f"The file has more than {MAX_ROWS} rows. Import it in smaller parts.")
            return mapping, body
    raise ImportFileError(
        "Could not find the trade table. The file needs columns for the stock, buy or sell, quantity, "
        "price and the trade date. Export the trade history from Groww as CSV."
    )


def _number(value: str) -> float | None:
    cleaned = re.sub(r"[^0-9.\-]", "", value.replace(",", ""))
    try:
        number = float(cleaned)
    except ValueError:
        return None
    return number if math.isfinite(number) and number > 0 else None


def parse_when(text: str) -> tuple[datetime, bool] | None:
    """(IST datetime, has a clock time). A date alone becomes IST midnight with has-time False."""
    cleaned = " ".join(text.split())
    for fmt, has_time in DATE_FORMATS:
        try:
            parsed = datetime.strptime(cleaned, fmt)
        except ValueError:
            continue
        return parsed.replace(tzinfo=IST), has_time
    try:  # ISO with a zone, e.g. 2026-12-04T10:07:38+05:30
        parsed = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    return (parsed.replace(tzinfo=IST) if parsed.tzinfo is None else parsed), True


def _cell(cells: list[str], mapping: dict[str, int], field: str) -> str:
    index = mapping.get(field)
    return cells[index].strip() if index is not None and index < len(cells) else ""


def parse_row(number: int, cells: list[str], mapping: dict[str, int], now: datetime) -> Row | str:
    """A Row, or the reason code why the line is invalid."""
    symbol = re.sub(r"-(EQ|BE|BZ|SM|ST)$", "", _cell(cells, mapping, "symbol").upper()) or None
    isin = _cell(cells, mapping, "isin").upper() or None
    if symbol is None and isin is None:
        return "bad_stock"
    status = _cell(cells, mapping, "status").upper()
    if status and status not in EXECUTED_WORDS:
        return "not_executed"
    side = SIDE_WORDS.get(_cell(cells, mapping, "side").upper())
    if side is None:
        return "bad_side"
    quantity = _number(_cell(cells, mapping, "quantity"))
    if quantity is None:
        return "bad_quantity"
    price = _number(_cell(cells, mapping, "price"))
    if price is None:
        return "bad_price"
    when_text = _cell(cells, mapping, "datetime")
    if not when_text:
        when_text = f"{_cell(cells, mapping, 'date')} {_cell(cells, mapping, 'time')}".strip()
    when = parse_when(when_text)
    if when is None:
        return "bad_time"
    if when[0] > now:
        return "future_time"
    return Row(
        number=number,
        symbol=symbol,
        isin=isin,
        side=side,
        quantity=quantity,
        price=price,
        traded_at=when[0],
        time_known=when[1],
        trade_id=_cell(cells, mapping, "trade_id") or None,
        order_id=_cell(cells, mapping, "order_id") or None,
        product=_cell(cells, mapping, "product").upper() or None,
    )


# --- identifying and de-duplicating ---------------------------------------------------------------------


def import_key(isin: str, row: Row) -> str:
    """Deterministic key for a row with no broker trade id."""
    when = row.traded_at.isoformat() if row.time_known else row.traded_at.date().isoformat()
    text = f"{isin}|{row.side}|{row.quantity:.6f}|{row.price:.6f}|{when}"
    return groww_fills.IMPORT_KEY_PREFIX + hashlib.sha256(text.encode()).hexdigest()[:40]


def _isin_for(db: Session, user_id: int, row: Row) -> str | None:
    """The stock's ISIN: the report's own, else the one the tracker or the last Groww holdings list names for
    that symbol, when exactly one does."""
    if row.isin:
        return row.isin
    found = set(
        db.scalars(
            select(UserWatchlistItem.groww_isin).where(
                UserWatchlistItem.user_id == user_id,
                UserWatchlistItem.symbol == row.symbol,
                UserWatchlistItem.groww_isin.is_not(None),
            )
        )
    )
    if not found:
        last = db.scalar(
            select(GrowwSync.id)
            .where(GrowwSync.status == SYNC_COMPLETE)
            .order_by(GrowwSync.id.desc())
            .limit(1)
        )
        if last is not None:
            found = {
                i
                for i in db.scalars(
                    select(GrowwHolding.isin).where(
                        GrowwHolding.sync_id == last,
                        GrowwHolding.trading_symbol.in_({row.symbol, f"{row.symbol}-EQ"}),
                    )
                )
                if i
            }
    return next(iter(found)) if len(found) == 1 else None


def _values(isin: str, row: Row, key: str) -> dict:
    return {
        "groww_trade_id": key,
        "groww_order_id": row.order_id,
        "isin": isin,
        "trading_symbol": row.symbol,
        "side": row.side,
        "product": row.product,
        "quantity": row.quantity,
        "price": row.price,
        "traded_at": row.traded_at,
        "trade_date": row.traded_at.astimezone(IST).date(),
        "time_known": row.time_known,
    }


def _present_reason(
    db: Session, values: dict, has_trade_id: bool, consumed: set[int]
) -> tuple[str, GrowwFill | None] | None:
    """(why, the keyless ledger row to give the real trade id) when the ledger already holds this row, else
    None. A ledger row answers one report row only."""
    if has_trade_id and db.scalar(
        select(GrowwFill.id).where(GrowwFill.groww_trade_id == values["groww_trade_id"])
    ):
        return "in_ledger", None
    match = db.scalars(
        select(GrowwFill).where(*groww_fills.same_execution_filter(values)).order_by(GrowwFill.id)
    ).all()
    for fill in match:
        if fill.id in consumed:
            continue
        # A keyed report row meets a keyless import row of the same execution: the key is upgraded by apply.
        if has_trade_id and not fill.groww_trade_id.startswith(groww_fills.IMPORT_KEY_PREFIX):
            continue
        consumed.add(fill.id)
        return "same_execution", fill if has_trade_id else None
    return None


# --- the run --------------------------------------------------------------------------------------------


def _row_out(row: Row, state: str, reason: str | None) -> dict:
    return {
        "row": row.number,
        "state": state,
        "reason": reason,
        "reason_text": REASON_TEXT.get(reason or ""),
        "symbol": row.symbol,
        "side": row.side,
        "quantity": row.quantity,
        "price": row.price,
        "traded_at": row.traded_at.astimezone(IST).isoformat() if row.time_known else None,
        "trade_date": row.traded_at.astimezone(IST).date().isoformat(),
    }


def _dropped_ever(db: Session, item: UserWatchlistItem) -> bool:
    for old, new in db.execute(
        select(UserWatchlistItemChange.old_value, UserWatchlistItemChange.new_value).where(
            UserWatchlistItemChange.item_id == item.id, UserWatchlistItemChange.field == "quantity"
        )
    ):
        try:
            if float(new) < float(old):
                return True
        except (TypeError, ValueError):
            continue
    return False


def open_lot_date(db: Session, isin: str, held: float) -> date | None:
    """The buy date of the oldest shares still held, when the stored buys and sells (first in, first out) add
    up exactly to `held`; None when they do not (the history is incomplete)."""
    lots: deque[list] = deque()
    fills = db.scalars(
        select(GrowwFill)
        .where(GrowwFill.isin == isin, (GrowwFill.product.is_(None)) | (GrowwFill.product == "CNC"))
        .order_by(GrowwFill.traded_at, GrowwFill.id)
    )
    for f in fills:
        if f.side == SIDE_BUY:
            lots.append([f.trade_date, f.quantity])
            continue
        left = f.quantity
        while left > _EPS and lots:
            take = min(left, lots[0][1])
            lots[0][1] -= take
            left -= take
            if lots[0][1] <= _EPS:
                lots.popleft()
        if left > _EPS:
            return None  # sold more than the history ever bought
    if not lots or abs(sum(q for _, q in lots) - held) > _EPS:
        return None
    return lots[0][0]


def _backfill_dates(db: Session, user_id: int, isins: set[str]) -> list[dict]:
    out = []
    for isin in sorted(isins):
        item = db.scalar(
            select(UserWatchlistItem)
            .where(
                UserWatchlistItem.user_id == user_id,
                UserWatchlistItem.groww_isin == isin,
                UserWatchlistItem.removed_at.is_(None),
                UserWatchlistItem.held_state == HELD,
            )
            .order_by(UserWatchlistItem.id)
            .limit(1)
        )
        if item is None:
            continue
        if item.buy_date_known:
            out.append({"symbol": item.symbol, "state": "already_known", "date": None})
            continue
        day = (
            None
            if item.quantity is None or _dropped_ever(db, item)
            else open_lot_date(db, isin, item.quantity)
        )
        if day is None:
            out.append({"symbol": item.symbol, "state": "incomplete", "date": None})
            continue
        old_added = item.added_at
        item.added_at = datetime.combine(day, time.min, tzinfo=IST)
        item.buy_date_known = True
        for field, old, new in (
            ("added_at", old_added.isoformat() if old_added else None, item.added_at.isoformat()),
            ("buy_date_known", "False", "True"),
        ):
            db.add(
                UserWatchlistItemChange(
                    item_id=item.id,
                    field=field,
                    old_value=old,
                    new_value=new,
                    changed_by=CHANGED_BY,
                    sync_id=None,
                )
            )
        recommendation.link(db, item)
        out.append({"symbol": item.symbol, "state": "set", "date": day.isoformat()})
    return out


def _process(db: Session, user_id: int, raw: bytes, file_name: str | None, now: datetime) -> dict:
    file_hash = hashlib.sha256(raw).hexdigest()
    mapping, body = read_table(raw)
    rows_out: list[dict] = []
    new_fills: list[GrowwFill] = []
    batch: GrowwImportBatch | None = None
    seen: set[str] = set()
    consumed: set[int] = set()
    for number, cells in body:
        parsed = parse_row(number, cells, mapping, now)
        if isinstance(parsed, str):
            rows_out.append(
                {
                    "row": number,
                    "state": INVALID,
                    "reason": parsed,
                    "reason_text": REASON_TEXT[parsed],
                    "symbol": None,
                    "side": None,
                    "quantity": None,
                    "price": None,
                    "traded_at": None,
                    "trade_date": None,
                }
            )
            continue
        isin = _isin_for(db, user_id, parsed)
        if isin is None:
            rows_out.append(_row_out(parsed, UNRESOLVED, "stock_not_identified"))
            continue
        key = parsed.trade_id or import_key(isin, parsed)
        if key in seen:
            rows_out.append(_row_out(parsed, UNRESOLVED, "repeated_in_file"))
            continue
        seen.add(key)
        values = _values(isin, parsed, key)
        present = _present_reason(db, values, parsed.trade_id is not None, consumed)
        if present is not None:
            reason, keyless = present
            if keyless is not None:
                keyless.groww_trade_id = key
                keyless.groww_order_id = keyless.groww_order_id or parsed.order_id
            rows_out.append(_row_out(parsed, PRESENT, reason))
            continue
        rows_out.append(_row_out(parsed, NEW, None))
        if batch is None:
            batch = GrowwImportBatch(
                file_hash=file_hash,
                file_name_hash=hashlib.sha256(file_name.encode()).hexdigest() if file_name else None,
                preview_token="pending",
            )
            db.add(batch)
            db.flush()
        fill = GrowwFill(
            source=FILL_SOURCE_IMPORT,
            import_batch_id=batch.id,
            security_id=groww_security.security_for_groww(db, isin=isin),
            **values,
        )
        db.add(fill)
        new_fills.append(fill)
    db.flush()
    # Links after every row is stored: a buy's earlier lots are then all in the ledger.
    links = {"linked": 0, "unlinked": 0, "unresolved": 0}
    for fill in sorted(new_fills, key=lambda f: (f.traded_at, f.id)):
        if fill.side != SIDE_BUY:
            continue
        found = recommendation.link_fill(db, fill)
        recommendation.store_link(fill, found)
        links[found.state] += 1
    db.flush()
    dates = _backfill_dates(db, user_id, {f.isin for f in new_fills})
    counts = {s: sum(1 for r in rows_out if r["state"] == s) for s in (NEW, PRESENT, UNRESOLVED, INVALID)}
    digest = json.dumps(
        {
            "file": file_hash,
            "rows": [(r["row"], r["state"], r["reason"]) for r in rows_out],
            "links": links,
            "dates": dates,
        },
        sort_keys=True,
    )
    token = hashlib.sha256(digest.encode()).hexdigest()
    if batch is not None:
        batch.preview_token = token
        batch.rows_total = len(rows_out)
        batch.rows_new = counts[NEW]
        batch.rows_present = counts[PRESENT]
        batch.rows_unresolved = counts[UNRESOLVED]
        batch.rows_invalid = counts[INVALID]
    return {
        "token": token,
        "counts": counts,
        "total": len(rows_out),
        "rows": rows_out[:SHOWN_ROWS],
        "rows_truncated": len(rows_out) > SHOWN_ROWS,
        "links": links,
        "buy_dates": dates,
        "batch_id": batch.id if batch is not None else None,
    }


def run_import(
    db: Session,
    *,
    user_id: int,
    raw: bytes,
    file_name: str | None,
    token: str | None,
    now: datetime | None = None,
) -> dict:
    """Preview (token None): all of it is worked out, then rolled back. Apply (token given): the same work
    is kept only if it comes out with the same token; otherwise nothing is written and ChangedSincePreview
    is raised. Commits on a successful apply."""
    nested = db.begin_nested()
    try:
        result = _process(db, user_id, raw, file_name, now or utcnow())
    except BaseException:
        nested.rollback()
        raise
    if token is None:
        nested.rollback()
        result["batch_id"] = None
        return result
    if token != result["token"]:
        nested.rollback()
        raise ChangedSincePreview
    nested.commit()
    db.commit()
    return result


def trade_list(db: Session, limit: int = 200) -> list[dict[str, Any]]:
    """Trade Activity rows, newest first. Broker ids are never returned."""
    fills = db.scalars(
        select(GrowwFill).order_by(GrowwFill.traded_at.desc(), GrowwFill.id.desc()).limit(limit)
    ).all()
    out = []
    for f in fills:
        state, reason, found = f.rec_state, f.rec_reason, None
        decision_id, signal_id = f.rec_brain_decision_id, f.rec_signal_id
        if f.side == SIDE_BUY and state is None:
            found = recommendation.link_fill(db, f)
            state, reason = found.state, found.reason
            decision_id, signal_id = found.brain_decision_id, found.signal_id
        out.append(
            {
                "stock": f.trading_symbol or f.isin,
                "traded_at": f.traded_at.astimezone(IST).isoformat() if f.time_known else None,
                "trade_date": f.trade_date.isoformat(),
                "side": f.side,
                "quantity": f.quantity,
                "price": f.price,
                "source": f.source,
                "link": None
                if f.side != SIDE_BUY
                else {
                    "state": state,
                    "reason": reason,
                    "text": recommendation.REASON_TEXT.get(reason or "") if state != REC_LINKED else None,
                    **recommendation.research_label(db, decision_id, signal_id),
                },
            }
        )
    return out
