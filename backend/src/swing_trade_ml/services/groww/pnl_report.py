"""Groww "Stocks P&L report" (.xlsx) upload (#715). Reads Groww's matched buy-and-sell rows and its totals.

Standard library only (an .xlsx is a zip of XML). Only the "Trade Level" sheet is read. The owner's name and
client code at the top of the file are never stored, and the file itself is not kept. Uploading again replaces
the trades sold inside the new file's period, so nothing is counted twice. Display only.
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import date, datetime
from xml.etree import ElementTree as ET

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from swing_trade_ml.db.models.groww import GrowwPnlFile, GrowwPnlTrade

MAX_BYTES = 5 * 1024 * 1024
MAX_UNZIPPED = 40 * 1024 * 1024
SHEET = "Trade Level"
NOT_THIS_FILE = "This is not a Groww Stocks P&L report. In Groww: Reports, then Stocks P&L, then download."

_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
_PERIOD = re.compile(r"from (\d{2}-\d{2}-\d{4}) TO (\d{2}-\d{2}-\d{4})", re.IGNORECASE)
_ISIN = re.compile(r"^IN[A-Z0-9]{10}$")
_HEADER = ("Stock name", "ISIN", "Quantity", "Buy date", "Buy price", "Buy value", "Sell date")


class ReportError(ValueError):
    """The upload cannot be read; the message is safe to show."""


def _xml(archive: zipfile.ZipFile, name: str) -> ET.Element:
    data = archive.read(name)
    if b"<!DOCTYPE" in data[:2000] or b"<!ENTITY" in data:
        raise ReportError(NOT_THIS_FILE)
    return ET.fromstring(data)


def _sheet_path(archive: zipfile.ZipFile) -> str:
    rels = {r.get("Id"): r.get("Target") for r in _xml(archive, "xl/_rels/workbook.xml.rels")}
    for sheet in _xml(archive, "xl/workbook.xml").iter(f"{_NS}sheet"):
        if sheet.get("name") == SHEET:
            target = rels[sheet.get(_REL)].lstrip("/")
            return target if target.startswith("xl/") else f"xl/{target}"
    raise ReportError(NOT_THIS_FILE)


def _rows(raw: bytes) -> list[dict[str, str]]:
    """The sheet's rows as {column letter: text}, blank cells left out."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            if sum(i.file_size for i in archive.infolist()) > MAX_UNZIPPED:
                raise ReportError(NOT_THIS_FILE)
            shared: list[str] = []
            if "xl/sharedStrings.xml" in archive.namelist():
                for si in _xml(archive, "xl/sharedStrings.xml").findall(f"{_NS}si"):
                    shared.append("".join(t.text or "" for t in si.iter(f"{_NS}t")))
            rows = []
            for row in _xml(archive, _sheet_path(archive)).iter(f"{_NS}row"):
                cells: dict[str, str] = {}
                for cell in row.findall(f"{_NS}c"):
                    kind, value = cell.get("t"), cell.find(f"{_NS}v")
                    if kind == "inlineStr":
                        text = "".join(t.text or "" for t in cell.iter(f"{_NS}t"))
                    elif value is None or value.text is None:
                        continue
                    else:
                        text = shared[int(value.text)] if kind == "s" else value.text
                    if text.strip():
                        cells[re.sub(r"\d", "", cell.get("r", ""))] = text.strip()
                rows.append(cells)
            return rows
    except (zipfile.BadZipFile, ET.ParseError, KeyError, IndexError, ValueError) as exc:
        raise exc if isinstance(exc, ReportError) else ReportError(NOT_THIS_FILE) from None


def _number(text: str | None) -> float | None:
    try:
        return float(str(text).replace(",", ""))
    except ValueError:
        return None


def _day(text: str | None) -> date | None:
    try:
        return datetime.strptime(str(text), "%d-%m-%Y").date()
    except ValueError:
        return None


def parse(raw: bytes) -> dict:
    """{period_start, period_end, realised, unrealised, charges, trades, skipped} from the report bytes."""
    rows = _rows(raw)
    period = None
    summary: dict[str, float] = {}
    section = None
    header_at = None
    for i, row in enumerate(rows):
        label = row.get("A", "")
        if period is None and (m := _PERIOD.search(label)):
            period = (_day(m.group(1)), _day(m.group(2)))
        if label in ("P&L", "Charges"):
            section = label
        elif section and (value := _number(row.get("B"))) is not None:
            summary[label] = value
        if tuple(row.get(c) for c in "ABCDEFG") == _HEADER:
            header_at = i
            break
    if period is None or None in period or header_at is None:
        raise ReportError(NOT_THIS_FILE)
    trades, skipped = [], 0
    for row in rows[header_at + 1 :]:
        if row.get("A") in ("Unrealised trades", "Disclaimer:"):
            break
        isin = row.get("B", "")
        if not _ISIN.match(isin):
            continue
        quantity, buy_value = _number(row.get("C")), _number(row.get("F"))
        sell_value, pnl = _number(row.get("I")), _number(row.get("J"))
        sold = _day(row.get("G"))
        if sold is None or None in (quantity, buy_value, sell_value, pnl):
            skipped += 1
            continue
        trades.append(
            {
                "isin": isin,
                "name": row.get("A", isin)[:160],
                "quantity": quantity,
                "buy_date": _day(row.get("D")),
                "buy_price": _number(row.get("E")),
                "buy_value": buy_value,
                "sell_date": sold,
                "sell_price": _number(row.get("H")),
                "sell_value": sell_value,
                "pnl": pnl,
                "remark": row.get("K", "")[:64] or None,
            }
        )
    open_lots = _open_lots(rows[header_at + 1 :])
    charges = {k: v for k, v in summary.items() if k not in ("Realised P&L", "Unrealised P&L", "Total")}
    return {
        "period_start": period[0],
        "period_end": period[1],
        "realised": summary.get("Realised P&L"),
        "unrealised": summary.get("Unrealised P&L"),
        "charges": charges,
        "charges_total": summary.get("Total", sum(charges.values()) if charges else None),
        "trades": trades,
        "open": open_lots,
        "skipped": skipped,
    }


def _open_lots(rows: list[dict[str, str]]) -> list[dict]:
    """The report's unsold shares: the only place Groww gives a buy date for what is still held."""
    lots, inside = [], False
    for row in rows:
        label = row.get("A", "")
        if label == "Unrealised trades":
            inside = True
        elif label == "Disclaimer:":
            break
        elif inside and _ISIN.match(row.get("B", "")):
            quantity, bought = _number(row.get("C")), _day(row.get("D"))
            if quantity and bought:
                lot = {"isin": row["B"], "quantity": quantity, "buy_date": bought.isoformat()}
                priced_on, price = _day(row.get("G")), _number(row.get("H"))
                if priced_on and price:
                    lot |= {"price": price, "price_date": priced_on.isoformat()}
                lots.append(lot)
    return lots


def report_prices(db: Session, *, user_id: int) -> dict[str, dict]:
    """{isin: {price, date}}: the closing price the latest upload gives for each unsold share, to show a value
    where the app has no price of its own; never for advice."""
    return {
        lot["isin"]: {"price": lot["price"], "date": lot["price_date"]}
        for lot in _latest_open(db, user_id)
        if lot.get("price")
    }


def _latest_open(db: Session, user_id: int) -> list[dict]:
    summary = db.scalar(
        select(GrowwPnlFile.summary)
        .where(GrowwPnlFile.user_id == user_id)
        .order_by(GrowwPnlFile.id.desc())
        .limit(1)
    )
    return (summary or {}).get("open", [])


def buy_dates(db: Session, *, user_id: int, held: dict[str, float]) -> dict[str, date]:
    """{isin: first buy date} from the latest upload, only where its unsold shares add up to the shares held
    now: if the holding changed since the report, the date is not guessed. Read only."""
    lots: dict[str, list[dict]] = {}
    for lot in _latest_open(db, user_id):
        lots.setdefault(lot["isin"], []).append(lot)
    return {
        isin: date.fromisoformat(min(x["buy_date"] for x in found))
        for isin, found in lots.items()
        if isin in held and abs(sum(x["quantity"] for x in found) - (held[isin] or 0)) < 1e-6
    }


def store(db: Session, *, user_id: int, report: dict) -> dict:
    """Replace this person's trades sold inside the report's period with the report's. Does not commit."""
    start, end = report["period_start"], report["period_end"]
    db.execute(
        delete(GrowwPnlTrade).where(
            GrowwPnlTrade.user_id == user_id, GrowwPnlTrade.sell_date.between(start, end)
        )
    )
    db.add_all(GrowwPnlTrade(user_id=user_id, **t) for t in report["trades"])
    db.add(
        GrowwPnlFile(
            user_id=user_id,
            period_start=start,
            period_end=end,
            summary={k: report[k] for k in ("realised", "unrealised", "charges", "charges_total", "open")},
            trades_count=len(report["trades"]),
        )
    )
    db.flush()
    return {"added": len(report["trades"]), "skipped": report["skipped"]}


def load(db: Session, *, user_id: int) -> dict:
    """The latest upload's period and totals, and every stored trade (newest sale first)."""
    latest = db.scalar(
        select(GrowwPnlFile).where(GrowwPnlFile.user_id == user_id).order_by(GrowwPnlFile.id.desc()).limit(1)
    )
    trades = db.scalars(
        select(GrowwPnlTrade)
        .where(GrowwPnlTrade.user_id == user_id)
        .order_by(GrowwPnlTrade.sell_date.desc(), GrowwPnlTrade.id)
    )
    return {
        "file": None
        if latest is None
        else {
            "period_start": latest.period_start.isoformat(),
            "period_end": latest.period_end.isoformat(),
            "uploaded_at": latest.uploaded_at.isoformat(),
            "trades_count": latest.trades_count,
            **{k: v for k, v in latest.summary.items() if k != "open"},
        },
        "trades": [
            {
                "isin": t.isin,
                "name": t.name,
                "quantity": t.quantity,
                "buy_date": t.buy_date.isoformat() if t.buy_date else None,
                "buy_price": t.buy_price,
                "buy_value": t.buy_value,
                "sell_date": t.sell_date.isoformat(),
                "sell_price": t.sell_price,
                "sell_value": t.sell_value,
                "pnl": t.pnl,
                "remark": t.remark,
            }
            for t in trades
        ],
    }
