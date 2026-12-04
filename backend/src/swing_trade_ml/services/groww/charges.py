"""Estimated Groww charges for delivery (CNC) equity trades (#688). Display only.

ONE table, `SCHEDULE`, holds every rate. Every figure produced here is an ESTIMATE: Groww's API has no
charges endpoint, so nothing is broker-verified. If a broker contract note is ever imported, show those
numbers as "broker-verified" and keep these as the fallback.

Source: https://groww.in/pricing (Equity > Delivery), read on 2026-12-04. The page shows no effective date
and no "last updated" date, so the table's `effective_from` is open (applies to every date) and older trades
may have been charged at older rates. Rates read from the page:

- Brokerage: 0.1% of the order value or Rs 20, whichever is lower, minimum Rs 5, per executed order.
- STT: 0.1% on buy and on sell.
- NSE transaction charge: 0.00307% on buy and sell. SEBI turnover fee: 0.0001% on buy and sell.
- Stamp duty: 0.015% on buy only.
- GST: 18% on brokerage, exchange charge, SEBI fee and DP charges (not on STT or stamp duty).
- DP charges per sell transaction: Groww Rs 16.5 (Rs 0 when the debit value is under Rs 100) plus the
  depository's Rs 3.5 (Rs 3.25 for women clients).

Assumptions the page does not settle (stated, never hidden):
- "Per sell transaction" is taken as one DP charge per stock per sale day.
- The depository part uses the higher Rs 3.5 (the client's category is not known to the app).
- GST is applied to the depository part as well as Groww's part.
These are listed in `UNVERIFIED` and shown on the screen.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

SOURCE_URL = "https://groww.in/pricing"
CHECKED_ON = date(2026, 12, 4)


@dataclass(frozen=True)
class Schedule:
    effective_from: date | None  # None = open start: applies to every date
    brokerage_pct: float
    brokerage_cap: float
    brokerage_min: float
    stt_pct: float
    exchange_pct: float
    sebi_pct: float
    stamp_buy_pct: float
    gst_pct: float
    dp_groww: float
    dp_groww_waived_below: float
    dp_depository: float


SCHEDULE = Schedule(
    effective_from=None,
    brokerage_pct=0.1,
    brokerage_cap=20.0,
    brokerage_min=5.0,
    stt_pct=0.1,
    exchange_pct=0.00307,
    sebi_pct=0.0001,
    stamp_buy_pct=0.015,
    gst_pct=18.0,
    dp_groww=16.5,
    dp_groww_waived_below=100.0,
    dp_depository=3.5,
)

UNVERIFIED = (
    "DP charge is taken once per stock per sale day, with the depository part at Rs 3.5 and 18% GST on it.",
    "Groww's page gives no start date for these rates, so trades from before a rate change may differ.",
)

PARTS = ("brokerage", "stt", "exchange", "sebi", "stamp", "dp", "gst")


def schedule_for(_on: date) -> Schedule:
    """Rates in force on a date. One row for now; add a row with an `effective_from` when rates change."""
    return SCHEDULE


def _zero() -> dict[str, float]:
    return dict.fromkeys(PARTS, 0.0)


def brokerage_for_order(order_value: float, rates: Schedule = SCHEDULE) -> float:
    return max(rates.brokerage_min, min(rates.brokerage_cap, order_value * rates.brokerage_pct / 100.0))


def leg_charges(legs: list[dict]) -> dict[str, dict[str, float]]:
    """Estimated charges for each leg, keyed by leg id (unrounded).

    A leg is a dict with `id`, `order_id`, `isin`, `side` (BUY|SELL), `qty`, `price`, `date`. Brokerage is
    worked out per order and shared across that order's legs by value; DP is worked out per stock per sale
    day and shared across that day's sell legs by value."""
    out: dict[str, dict[str, float]] = {}
    by_order: dict[str, list[dict]] = {}
    by_day: dict[tuple[str, date], list[dict]] = {}
    for leg in legs:
        rates = schedule_for(leg["date"])
        value = leg["qty"] * leg["price"]
        c = _zero()
        c["stt"] = value * rates.stt_pct / 100.0
        c["exchange"] = value * rates.exchange_pct / 100.0
        c["sebi"] = value * rates.sebi_pct / 100.0
        if leg["side"] == "BUY":
            c["stamp"] = value * rates.stamp_buy_pct / 100.0
        out[leg["id"]] = c
        by_order.setdefault(leg["order_id"], []).append(leg)
        if leg["side"] == "SELL":
            by_day.setdefault((leg["isin"], leg["date"]), []).append(leg)
    for group in by_order.values():
        total = sum(g["qty"] * g["price"] for g in group)
        brokerage = brokerage_for_order(total, schedule_for(group[0]["date"]))
        for g in group:
            out[g["id"]]["brokerage"] = brokerage * (g["qty"] * g["price"]) / total
    for (_isin, day), group in by_day.items():
        rates = schedule_for(day)
        total = sum(g["qty"] * g["price"] for g in group)
        groww = 0.0 if total < rates.dp_groww_waived_below else rates.dp_groww
        dp = groww + rates.dp_depository
        for g in group:
            out[g["id"]]["dp"] = dp * (g["qty"] * g["price"]) / total
    for leg in legs:
        c = out[leg["id"]]
        rates = schedule_for(leg["date"])
        c["gst"] = (c["brokerage"] + c["exchange"] + c["sebi"] + c["dp"]) * rates.gst_pct / 100.0
    return out


def total(parts: dict[str, float]) -> float:
    return sum(parts.values())
