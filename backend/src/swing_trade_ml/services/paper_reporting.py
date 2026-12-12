# ruff: noqa: E501 (long explanatory lines)
"""Closed paper-trade results by period, with a CSV that adds up to the screen to the paisa (features 6 + 7).

One shared service for the Records period picker and the paper-trade export. Read only: it works on the `trades`
the app already stored (gross, charges, net as written at the exit) and writes nothing.

* **Filters:** exit date range (India time, both ends included), stock by its permanent `security_id`, and horizon
  (the prediction horizon of the model that made the strategy's ideas; a trade whose strategy names no model has
  no horizon and is left out of a horizon filter, never guessed).
* **Periods:** day, month, quarter (a quarter of the Indian financial year), calendar quarter (Jan-Mar, Apr-Jun,
  Jul-Sep, Oct-Dec), the Indian financial year (1 April to 31 March; FY 2025-26 = 1 Apr 2025 to 31 Mar 2026;
  its quarters: Q1 April-June ... Q4 January-March), or a custom date range.
* **Money:** every amount is held in whole paise (integers) once, from the stored rupee value, so a total is the
  exact sum of its rows on the screen and in the CSV. Net is gross minus charges, in paise. A stored net that
  differs from that by a paisa or more is counted (`net_differs_from_stored`), never silently changed.
* **Definitions** (`DEFINITIONS`): gross = (sell price - buy price) x shares; charges = brokerage and taxes as
  stored at the exit (worked out by `services.costs.compute_charges` when the trade closed); net = gross - charges.
* **Rule version:** a trade stores no rule version, so every row says "not recorded" (never a guess).
* **Isolation:** the caller passes the statement already scoped to what the account may see (book, plan history
  cutoff, strategy visibility), exactly as `/portfolio/trades` does. Nothing here widens it.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.services import report_metrics as rm

IST = ZoneInfo("Asia/Kolkata")
PERIODS = ("day", "month", "quarter", "cquarter", "fy", "custom")
NOT_RECORDED = "not recorded"
BOM = "\ufeff"

FY_NOTE = (
    "Financial year: 1 April to 31 March (FY 2025-26 is 1 Apr 2025 to 31 Mar 2026). Quarters follow it: "
    "Q1 April-June, Q2 July-September, Q3 October-December, Q4 January-March. A calendar quarter is "
    "January-March, April-June, July-September or October-December of one year."
)
DEFINITIONS = {
    "gross": "Gross = (sell price - buy price) x shares, before any charges.",
    "charges": "Charges = brokerage and taxes as stored when the trade closed (worked out by the app's cost rules).",
    "net": "Net = gross - charges.",
    "return": "Return % is the stored return of the trade at its exit.",
    "win": "A win is a trade whose net profit after charges is above zero as stored.",
    "rule_version": "A trade does not store the rule version it was made under, so it reads 'not recorded'.",
}
CSV_HEAD = (
    "exit_date", "symbol", "security_id", "strategy", "horizon_days", "shares", "buy_price", "sell_price",
    "gross_inr", "charges_inr", "net_inr", "return_pct", "exit_reason", "rule_version",
)  # fmt: skip


class ReportError(ValueError):
    """A filter that makes no sense (an unknown period, an end before the start)."""


def to_paise(value: float | None) -> int:
    return int((Decimal(str(value or 0.0)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def inr(paise: int) -> str:
    """Whole paise as a plain rupee amount with two decimals (no grouping, so a CSV cell stays a number)."""
    sign = "-" if paise < 0 else ""
    whole, frac = divmod(abs(paise), 100)
    return f"{sign}{whole}.{frac:02d}"


# ------------------------------------------------------------------------------------------------ periods


def fy_start_year(day: date) -> int:
    return day.year if day.month >= 4 else day.year - 1


def fy_bounds(start_year: int) -> tuple[date, date]:
    return date(start_year, 4, 1), date(start_year + 1, 3, 31)


def calendar_quarter_bounds(text: str) -> tuple[date, date]:
    """First and last day of a calendar quarter written 'YYYY-Qn' (2026-Q1 = 1 Jan to 31 Mar 2026)."""
    year_text, _, q_text = text.partition("-Q")
    if not (year_text.isdigit() and len(year_text) == 4 and q_text in ("1", "2", "3", "4")):
        raise ReportError("A calendar quarter is written like 2026-Q1 (Q1 = January to March).")
    year, q = int(year_text), int(q_text)
    first = date(year, 3 * q - 2, 1)
    end_first = date(year + (1 if q == 4 else 0), 1 if q == 4 else 3 * q + 1, 1)
    return first, end_first - timedelta(days=1)


def period_of(kind: str, day: date) -> tuple[str, str, date, date]:
    """(sort key, plain label, first day, last day) of the period that holds `day`."""
    if kind == "day":
        return day.isoformat(), day.strftime("%d %b %Y"), day, day
    if kind == "month":
        first = day.replace(day=1)
        last = (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        return first.strftime("%Y-%m"), first.strftime("%B %Y"), first, last
    if kind == "cquarter":
        q = (day.month - 1) // 3 + 1
        first, last = calendar_quarter_bounds(f"{day.year}-Q{q}")
        label = f"Q{q} {day.year} ({first.strftime('%b')}-{last.strftime('%b')})"
        return f"{day.year}-Q{q}", label, first, last
    if kind in ("quarter", "fy"):
        y = fy_start_year(day)
        first_fy, last_fy = fy_bounds(y)
        label_fy = f"FY {y}-{str(y + 1)[2:]}"
        if kind == "fy":
            return f"{y}", label_fy, first_fy, last_fy
        q = ((day.month - 4) % 12) // 3 + 1
        start_month = 4 + 3 * (q - 1)
        first = date(y + (1 if start_month > 12 else 0), (start_month - 1) % 12 + 1, 1)
        end_first = date(first.year + (1 if first.month + 3 > 12 else 0), (first.month + 2) % 12 + 1, 1)
        return f"{y}-Q{q}", f"Q{q} {label_fy}", first, end_first - timedelta(days=1)
    raise ReportError(f"unknown period {kind!r}")


# ------------------------------------------------------------------------------------------------ rows


@dataclass(frozen=True, slots=True)
class PaperRow:
    trade_id: int
    exit_day: date
    exit_at: datetime
    symbol: str
    security_id: int | None
    strategy: str | None
    horizon_days: int | None
    shares: int
    buy_price: float
    sell_price: float
    gross_p: int
    charges_p: int
    net_p: int
    return_pct: float
    exit_reason: str | None
    is_win: bool
    net_differs_from_stored: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "trade_id": self.trade_id,
            "exit_date": self.exit_day.isoformat(),
            "symbol": self.symbol,
            "security_id": self.security_id,
            "strategy": self.strategy,
            "horizon_days": self.horizon_days,
            "shares": self.shares,
            "buy_price": self.buy_price,
            "sell_price": self.sell_price,
            "gross_inr": inr(self.gross_p),
            "charges_inr": inr(self.charges_p),
            "net_inr": inr(self.net_p),
            "return_pct": self.return_pct,
            "exit_reason": self.exit_reason,
            "is_win": self.is_win,
            "rule_version": NOT_RECORDED,
        }


def _horizons(db: Session, names: set[str]) -> dict[str, int | None]:
    """model name -> its prediction horizon in days; None when the name is unknown or its versions disagree."""
    from swing_trade_ml.db.models.ml import MLModel

    if not names:
        return {}
    found: dict[str, set[int]] = defaultdict(set)
    for name, horizon in db.execute(
        select(MLModel.name, MLModel.prediction_horizon_days).where(MLModel.name.in_(sorted(names)))
    ):
        if horizon is not None:
            found[name].add(int(horizon))
    return {n: (next(iter(h)) if len(h) == 1 else None) for n, h in found.items()}


def load_rows(
    db: Session,
    scoped: Any,
    *,
    visible: Any = None,
    since: date | None = None,
    until: date | None = None,
    security_ids: list[int] | None = None,
    horizons: list[int] | None = None,
) -> list[PaperRow]:
    """Rows newest exit first. `scoped` is a `select(Trade, Strategy)` already limited to what this account may
    see; `visible(strategy)` is the plan's own rule for a strategy. Filters only narrow it further."""
    from swing_trade_ml.db.models.trading import Trade
    from swing_trade_ml.services.identity.consumers import security_for_instruments

    if since and until and until < since:
        raise ReportError("The end date is before the start date.")
    stmt = scoped
    if since is not None:
        stmt = stmt.where(Trade.exit_at >= datetime.combine(since, time.min, tzinfo=IST))
    if until is not None:
        stmt = stmt.where(Trade.exit_at < datetime.combine(until + timedelta(days=1), time.min, tzinfo=IST))
    pairs = [(t, s) for t, s in db.execute(stmt.order_by(Trade.exit_at.desc(), Trade.id.desc())).all()]
    if visible is not None:
        pairs = [(t, s) for t, s in pairs if visible(s)]
    securities = security_for_instruments(db, {t.instrument_id for t, _ in pairs})
    model_horizon = _horizons(db, {(s.params or {}).get("model_name") for _, s in pairs if s and s.params} - {None})
    wanted_sec = set(security_ids or [])
    wanted_h = set(horizons or [])
    rows: list[PaperRow] = []
    for trade, strategy in pairs:
        sec = securities.get(trade.instrument_id)
        horizon = model_horizon.get((strategy.params or {}).get("model_name")) if strategy and strategy.params else None
        if wanted_sec and sec not in wanted_sec:
            continue
        if wanted_h and horizon not in wanted_h:
            continue
        gross, charges = to_paise(trade.gross_pnl), to_paise(trade.charges)
        rows.append(
            PaperRow(
                trade_id=trade.id,
                exit_day=trade.exit_at.astimezone(IST).date(),
                exit_at=trade.exit_at,
                symbol=trade.symbol,
                security_id=sec,
                strategy=strategy.name if strategy else None,
                horizon_days=horizon,
                shares=int(trade.quantity),
                buy_price=trade.entry_price,
                sell_price=trade.exit_price,
                gross_p=gross,
                charges_p=charges,
                net_p=gross - charges,
                return_pct=trade.return_pct,
                exit_reason=trade.exit_reason,
                is_win=bool(trade.is_win),
                net_differs_from_stored=abs((gross - charges) - to_paise(trade.net_pnl)) >= 1,
            )
        )
    return rows


# ------------------------------------------------------------------------------------------------ totals


def _totals(rows: list[PaperRow]) -> dict[str, Any]:
    gross = sum(r.gross_p for r in rows)
    charges = sum(r.charges_p for r in rows)
    wins = sum(1 for r in rows if r.is_win)
    # The one closed-trades block (same definition as /portfolio/summary); its net is the exact paise sum.
    closed = rm.closed_block([(r.symbol, r.security_id, float(inr(r.net_p)), r.is_win) for r in rows])
    closed["net"] = float(inr(gross - charges))
    return {
        "closed": closed,
        "trades": len(rows),
        "wins": wins,
        "gross_inr": inr(gross),
        "charges_inr": inr(charges),
        "net_inr": inr(gross - charges),
        "gross_paise": gross,
        "charges_paise": charges,
        "net_paise": gross - charges,
        "net_differs_from_stored": sum(1 for r in rows if r.net_differs_from_stored),
    }


def summarise(rows: list[PaperRow], kind: str, *, dates_chosen: bool = False) -> dict[str, Any]:
    """The screen's numbers: one total per period (newest first) and the grand total, from the same rows."""
    if kind not in PERIODS:
        raise ReportError(f"period must be one of {', '.join(PERIODS)}")
    groups: dict[str, list[PaperRow]] = defaultdict(list)
    meta: dict[str, tuple[str, date, date]] = {}
    if kind == "custom":
        # One block over all rows: its first and last day are worked out once, not once per row. The label
        # says "Chosen dates" only when the person gave dates; with none it is the whole history.
        if rows:
            days = [r.exit_day for r in rows]
            groups["custom"] = list(rows)
            meta["custom"] = ("Chosen dates" if dates_chosen else "All dates", min(days), max(days))
    else:
        for r in rows:
            key, label, first, last = period_of(kind, r.exit_day)
            groups[key].append(r)
            meta[key] = (label, first, last)
    periods = [
        {"key": k, "label": meta[k][0], "first_day": meta[k][1].isoformat(), "last_day": meta[k][2].isoformat(), **_totals(g)}
        for k, g in sorted(groups.items(), reverse=True)
    ]
    return {
        "period": kind,
        "periods": periods,
        "totals": _totals(rows),
        "financial_year_note": FY_NOTE,
        "definitions": DEFINITIONS,
    }


# ------------------------------------------------------------------------------------------------ CSV


_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def _text_cell(value: str | None) -> str:
    """A TEXT cell (symbol, strategy, exit reason) that starts like a spreadsheet formula gets a leading single quote,
    so a spreadsheet shows it as text and never runs it (standard CSV-injection guidance). Number cells are never
    passed through here: a negative amount ("-12.50") must stay a number."""
    text = value or ""
    return "'" + text if text.startswith(_FORMULA_STARTS) else text


def to_csv(rows: list[PaperRow]) -> str:
    """The same rows as the screen, newest first, then one TOTAL row built from the same integers. UTF-8 with a BOM
    (like the tax export) so a spreadsheet opens it cleanly."""
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow(CSV_HEAD)
    for r in rows:
        w.writerow(
            [r.exit_day.isoformat(), _text_cell(r.symbol), r.security_id if r.security_id is not None else "", _text_cell(r.strategy),
             r.horizon_days if r.horizon_days is not None else "", r.shares, r.buy_price, r.sell_price,
             inr(r.gross_p), inr(r.charges_p), inr(r.net_p), f"{r.return_pct:.4f}", _text_cell(r.exit_reason), NOT_RECORDED]
        )  # fmt: skip
    t = _totals(rows)
    w.writerow(["TOTAL", f"{t['trades']} {'trade' if t['trades'] == 1 else 'trades'}", "", "", "", "", "", "", t["gross_inr"], t["charges_inr"], t["net_inr"], "", "", ""])
    return BOM + out.getvalue()
