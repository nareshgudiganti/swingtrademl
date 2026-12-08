# ruff: noqa: E501
"""M3: why is every Brain practice idea "blocked by limits"? An isolated sizing simulation. ANALYSIS ONLY.

What this is
------------
A script that runs the REAL rule code on FICTIONAL accounts and prints what each rule does:

* ``services.limits.limits_for``                  the account-size ladder
* ``services.risk.check_entry`` / ``_size``       v1's entry gate and sizing (called, not copied)
* ``brain.modules.m07_risk.module.account_snapshot`` and ``_v1_check``   M07's own account view and v1 call
* ``brain.modules.m07_risk.allocator.allocate``   the batch allocator (DEFENSIVE halving, 2-idea cap, minimum)
* ``strategies.brain.to_signal`` is NOT used (it only reads stored decisions); the layer-2 call below is v1's
  ``check_entry`` for the brain strategy, which is what ``services/execution.py`` runs for every practice idea.

Only the database READS are replaced by fictional values (open holdings, open-position count, the market regime
fraction, drawdown, halt flag, cool-down, avoid list, 20-day traded value). No database is opened, no production
data is read, nothing is written, no rule is changed. Functions that read the database are patched for the
duration of one call only (``unittest.mock``) and restored afterwards.

Run:  env -u API_KEY -u JWT_SECRET_KEY -u TRADING_MODE PYTHONPATH=src python backend/scripts/analysis/m3_sizing_simulation.py
      add ``--csv out.csv`` for the full grid.   Format only this file.
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import sys
from collections import Counter
from contextlib import ExitStack
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "backend" / "src"))
# The settings object only needs a URL string to import; no connection is ever opened by this script.
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://sim:sim@localhost:1/never_connected")

from swing_trade_ml.brain.contracts import MarketMode  # noqa: E402
from swing_trade_ml.brain.modules.m07_risk import module as m07  # noqa: E402
from swing_trade_ml.brain.modules.m07_risk.allocator import Candidate, Policy, allocate  # noqa: E402
from swing_trade_ml.services import deployable, risk, system_state  # noqa: E402
from swing_trade_ml.services.limits import limits_for  # noqa: E402

STOP_PCT = m07.STOP_PCT  # the locked -4% stop
SYMBOL = "IDEA"
IDEA_BUCKET = "banks"

ACCOUNTS = [100_000, 300_000, 500_000, 973_058, 2_000_000]
BANNERS = {"NORMAL": MarketMode.NORMAL, "DEFENSIVE": MarketMode.DEFENSIVE}
# v1 deployable regime ("caution" in the brief = the weak band; stressed is shown in the production replica).
REGIMES = {"normal": 0.55, "caution(weak)": 0.30}
# (open positions, invested as a share of the account). 0.185 is the 8 Dec production reading (179,546 / 973,058).
BOOKS = [(0, 0.0), (5, 0.185), (5, 0.40), (7, 0.35), (7, 0.50)]
PRICES = [150.0, 800.0, 2500.0]
SECTOR_STATES = {"free": 0.0, "loaded(20%)": 0.20}
SIZING_MODES = ("risk_based", "fixed_amount")


@dataclass(frozen=True, slots=True)
class Scenario:
    pv: float
    banner: str
    regime: str
    open_n: int
    invested_frac: float
    price: float
    sector: str = "free"
    sizing: str = "risk_based"
    n_v1_strategies: int = 3

    @property
    def invested(self) -> float:
        return self.pv * self.invested_frac

    @property
    def cash(self) -> float:
        return self.pv - self.invested


class _Res:
    def scalar_one_or_none(self):
        return SYMBOL


class FakeDb:
    """Stands in for a Session. The only direct query left in check_entry is the symbol lookup."""

    def execute(self, *_a, **_k):
        return _Res()


def _holdings(s: Scenario) -> list:
    """Fictional open book: `open_n` equal holdings, each in its own sector; with a loaded sector, the first one
    sits in the idea's sector and is worth `sector` x the account (the rest share what is left)."""
    if s.open_n == 0:
        return []
    loaded = SECTOR_STATES[s.sector] * s.pv
    values = [s.invested / s.open_n] * s.open_n
    if loaded > 0:
        values[0] = min(loaded, s.invested)
        rest = (s.invested - values[0]) / max(s.open_n - 1, 1)
        values[1:] = [rest] * (s.open_n - 1)
    return [risk.Holding(100 + i, f"HELD{i}", v, "large") for i, v in enumerate(values)]


def _bucket_of(symbol: str) -> str | None:
    if symbol == SYMBOL or symbol.startswith("IDEA"):
        return IDEA_BUCKET
    if symbol == "HELD0":
        return (
            IDEA_BUCKET  # only matters when the sector is loaded; otherwise HELD0 is simply a small holding
        )
    return f"sector_{symbol}"


def _patches(s: Scenario, stack: ExitStack, banner_word: str | None = None) -> None:
    """Replace only the database READS with fictional values for this scenario."""
    holdings = _holdings(s)
    if s.sector == "free" and holdings:  # nothing held in the idea's sector
        holdings[0] = replace(holdings[0], tradingsymbol="HELD0_OTHER")
    frac = REGIMES[s.regime] if s.regime in REGIMES else float(s.regime)
    cap = deployable.DeployableCapital(regime="normal", fraction=frac, context_available=True)
    p = stack.enter_context
    p(mock.patch.object(system_state, "is_entries_halted", lambda db: False))
    p(mock.patch.object(risk, "has_open_position", lambda *a, **k: False))
    p(mock.patch.object(risk, "stopped_out_recently", lambda *a, **k: False))
    p(mock.patch.object(risk.avoid, "avoid_reason", lambda *a, **k: None))
    p(mock.patch.object(risk, "current_drawdown", lambda *a, **k: 0.0))
    p(mock.patch.object(risk, "average_daily_traded_value", lambda *a, **k: 5e8))  # liquid stock
    p(mock.patch.object(risk, "open_holdings", lambda db, mode: list(holdings)))
    p(
        mock.patch.object(
            risk, "open_position_count", lambda db, mode, strategy_id=None: 0 if strategy_id else s.open_n
        )
    )
    p(mock.patch.object(risk, "get_sector_bucket", lambda sym: _bucket_of(sym) if sym else None))
    p(mock.patch.object(risk.deployable, "current_deployable", lambda db: cap))
    p(mock.patch.object(risk.settings, "POSITION_SIZING_MODE", s.sizing))
    # M07's own account view reads these:
    p(mock.patch.object(m07, "portfolio_value_and_cash", lambda db, book: (s.pv, s.cash)))
    p(mock.patch.object(m07, "get_sector_bucket", lambda sym: _bucket_of(sym) if sym else None))
    # tv22 / v1-strategy layer:
    p(mock.patch.object(risk, "_brain_strategy_active", lambda db, mode: True))
    p(mock.patch.object(risk, "brain_banner", lambda db, mode: banner_word or "DEFENSIVE"))
    p(mock.patch.object(risk, "brain_holdings_value", lambda db, mode: 0.0))
    p(mock.patch.object(risk, "active_strategy_count", lambda db, mode: s.n_v1_strategies))


def run_m07(
    s: Scenario,
    candidates: list[Candidate] | None = None,
    *,
    factor: float = m07.DEFENSIVE_SIZE_FACTOR,
    max_new: int = m07.DEFENSIVE_MAX_NEW,
    min_position_scale: float = 1.0,
):
    """M07 exactly as `RiskGate.run` builds it (real account_snapshot, real _v1_check, real allocate)."""
    candidates = candidates or [Candidate(SYMBOL, s.price, 0.9, IDEA_BUCKET, instrument_id=1)]
    with ExitStack() as stack:
        _patches(s, stack)
        db = FakeDb()
        account = m07.account_snapshot(db, "paper", False)
        if min_position_scale != 1.0:
            account = replace(account, min_position_inr=account.min_position_inr * min_position_scale)
        policy = Policy(mode=BANNERS[s.banner], defensive_size_factor=factor, defensive_max_new=max_new)
        check = m07._v1_check(db, "paper", account.portfolio_value, False)
        verdicts = allocate(candidates, account, check, policy, risk.buy_cost)
    return account, verdicts


def run_layer2(s: Scenario, price: float):
    """v1's `check_entry` for the brain strategy (services/execution.py runs this for every practice idea)."""
    brain = SimpleNamespace(
        id=99, name="brain", strategy_type="brain", params={}, max_positions=None, capital_allocation=None
    )
    with ExitStack() as stack:
        _patches(s, stack, banner_word="NORMAL" if s.banner == "NORMAL" else "DEFENSIVE")
        return risk.check_entry(
            FakeDb(), "paper", 1, price, round(price * (1 - STOP_PCT), 2), s.pv, s.cash, strategy=brain
        )


def v1_direct(s: Scenario):
    """v1's check_entry alone (what M07 asks first): allowed? quantity? rule?"""
    with ExitStack() as stack:
        _patches(s, stack)
        return risk.check_entry(
            FakeDb(), "paper", 1, s.price, round(s.price * (1 - STOP_PCT), 2), s.pv, s.cash, strategy=None
        )


def outcome(s: Scenario, **kw) -> dict:
    account, verdicts = run_m07(s, **kw)
    v = verdicts[0]
    mn = account.min_position_inr
    if v.allowed:
        return {"pass": True, "rule": v.rule or "-", "amount": v.amount_inr or 0.0, "miss": 0.0, "min": mn}
    miss = max(0.0, mn - (v.amount_inr or 0.0)) if v.rule not in ("POSITION_LIMIT", "HALTED") else 0.0
    return {"pass": False, "rule": v.rule or "REFUSED", "amount": v.amount_inr, "miss": miss, "min": mn}


def inr(x: float | None) -> str:
    return "-" if x is None else f"{x:,.0f}"


def lakh(x: float) -> str:
    return f"{x / 100_000:.2f}L"


def explain(s: Scenario) -> dict:
    """The components that the real rules take the minimum of (arithmetic on real limits, for the narrative)."""
    lim = limits_for(s.pv)
    frac = REGIMES[s.regime] if s.regime in REGIMES else float(s.regime)
    risk_cap = s.pv * lim.risk_per_trade_pct / STOP_PCT
    comp = {
        "risk-per-trade (1% / 4% stop)": risk_cap,
        "single-stock cap": s.pv * lim.max_position_pct,
        "cash above cash floor": max(0.0, s.cash - lim.cash_floor_inr),
        "market-conditions room": max(0.0, frac * s.pv - s.invested),
    }
    if lim.sector_cap_pct is not None:
        comp["sector room"] = max(0.0, lim.sector_cap_pct * s.pv - SECTOR_STATES[s.sector] * s.pv)
    name, val = min(comp.items(), key=lambda kv: kv[1])
    return {"limits": lim, "components": comp, "binding": name, "full_size": val}


# ------------------------------------------------------------------------------------------------ report parts


def section(title: str) -> None:
    print(f"\n{'=' * 100}\n{title}\n{'=' * 100}")


def part_ladder() -> None:
    section("1. The ladder at each fictional account (real limits_for)")
    print(
        f"{'account':>10} {'rung':>9} {'slots':>5} {'1-stock cap':>12} {'cap Rs':>10} {'min pos':>9} {'cash floor':>11} {'sector':>8}"
    )
    for pv in ACCOUNTS:
        lim = limits_for(pv)
        print(
            f"{inr(pv):>10} {inr(lim.rung_value):>9} {lim.max_positions:>5} {lim.max_position_pct:>11.2%} "
            f"{inr(pv * lim.max_position_pct):>10} {inr(lim.min_position_inr):>9} {inr(lim.cash_floor_inr):>11} "
            f"{lim.sector_rule:>8}"
        )


def part_base_table(sizing: str) -> None:
    section(f"2. One idea, base book (5 open, 18.5% invested, price Rs 800, sector free), sizing={sizing}")
    print("cell = PASS amount  |  RULE (misses the minimum position by Rs X)\n")
    cols = [(b, r) for b in BANNERS for r in REGIMES]
    print(f"{'account':>10} " + " ".join(f"{b[:4]}/{r[:7]:<7}".rjust(30) for b, r in cols))
    for pv in ACCOUNTS:
        cells = []
        for b, r in cols:
            o = outcome(Scenario(pv, b, r, 5, 0.185, 800.0, sizing=sizing))
            cells.append(f"PASS {inr(o['amount'])}" if o["pass"] else f"{o['rule']} (miss {inr(o['miss'])})")
        print(f"{inr(pv):>10} " + " ".join(c.rjust(30) for c in cells))


def grid(sizing: str) -> list[tuple[Scenario, dict]]:
    out = []
    for pv in ACCOUNTS:
        for b in BANNERS:
            for r in REGIMES:
                for open_n, inv in BOOKS:
                    for price in PRICES:
                        for sec in SECTOR_STATES:
                            if open_n == 0 and sec != "free":
                                continue
                            s = Scenario(pv, b, r, open_n, inv, price, sec, sizing)
                            out.append((s, outcome(s)))
    return out


def part_grid_summary(rows: list[tuple[Scenario, dict]], sizing: str) -> None:
    section(f"3. Full grid summary, sizing={sizing}  ({len(rows)} scenarios: pass rate and what refuses)")
    print(f"{'account':>10} {'banner':>10} {'regime':>14} {'pass':>9}   refusals by rule")
    for pv in ACCOUNTS:
        for b in BANNERS:
            for r in REGIMES:
                sub = [o for s, o in rows if (s.pv, s.banner, s.regime) == (pv, b, r)]
                n_pass = sum(o["pass"] for o in sub)
                hist = Counter(o["rule"] for o in sub if not o["pass"])
                print(
                    f"{inr(pv):>10} {b:>10} {r:>14} {n_pass:>3}/{len(sub):<4}   "
                    + (", ".join(f"{k}:{v}" for k, v in hist.most_common()) or "-")
                )


def part_min_account() -> None:
    section(
        "4. Smallest account at which one DEFENSIVE idea can pass (empty book, regime normal, Rs 800 share)"
    )
    for sizing in SIZING_MODES:
        for banner in BANNERS:
            lo, hi = 20_000.0, 5_000_000.0
            if not outcome(Scenario(hi, banner, "normal", 0, 0.0, 800.0, sizing=sizing))["pass"]:
                print(f"  sizing={sizing:<12} {banner:<9}: never passes at any account up to Rs 50L")
                continue
            for _ in range(40):
                mid = (lo + hi) / 2
                if outcome(Scenario(mid, banner, "normal", 0, 0.0, 800.0, sizing=sizing))["pass"]:
                    hi = mid
                else:
                    lo = mid
            print(f"  sizing={sizing:<12} {banner:<9}: passes from about Rs {inr(hi)} ({lakh(hi)})")


def part_room_needed() -> None:
    section("5. DEFENSIVE at the production account: how much room must be left (price Rs 800, risk_based)")
    pv = 973_058
    for regime_frac in (0.20, 0.30, 0.55, 0.75):
        lo, hi = 0.0, 0.95
        for _ in range(40):
            mid = (lo + hi) / 2
            s = Scenario(pv, "DEFENSIVE", str(regime_frac), 5, mid, 800.0)
            if outcome(s)["pass"]:
                lo = mid
            else:
                hi = mid
        s_n = Scenario(pv, "NORMAL", str(regime_frac), 5, 0.0, 800.0)
        lo_n, hi_n = 0.0, 0.95
        for _ in range(40):
            mid = (lo_n + hi_n) / 2
            if outcome(replace(s_n, invested_frac=mid))["pass"]:
                lo_n = mid
            else:
                hi_n = mid
        print(
            f"  ceiling {regime_frac:.0%}: DEFENSIVE passes while invested <= Rs {inr(lo * pv)} "
            f"({lo:.1%} of account, room left Rs {inr(regime_frac * pv - lo * pv)});  "
            f"NORMAL passes while invested <= Rs {inr(lo_n * pv)} ({lo_n:.1%})"
        )


def prod_like(
    banner: str, sizing: str, n_ideas: int = 71, regime: str = "0.55", *, layer2: bool = False, **kw
):
    """The 8 Dec production reading, 71 TRADE ideas of mixed price in mixed sectors, strongest first."""
    s = Scenario(973_058, banner, regime, 5, 179_546 / 973_058, 800.0, sizing=sizing)
    cands = [
        Candidate(
            f"IDEA{i:02d}",
            [120.0, 450.0, 900.0, 1800.0][i % 4],
            0.99 - i * 0.005,
            f"sector_{i % 12}",
            instrument_id=i + 1,
        )
        for i in range(n_ideas)
    ]
    account, verdicts = run_m07(s, cands, **kw)
    approved = [v for v in verdicts if v.allowed]
    hist = Counter(v.rule or "-" for v in verdicts if not v.allowed)
    l2 = []
    if layer2:
        for v in approved:
            c = next(c for c in cands if c.symbol == v.symbol)
            d = run_layer2(s, c.price)
            l2.append((v.symbol, d.allowed, d.rule, d.reason))
    return s, account, verdicts, approved, hist, l2


def part_prod_replica() -> None:
    section(
        "6. Production replica: 71 TRADE ideas in one run (8 Dec account: Rs 9,73,058; 5 open; Rs 1,79,546 invested)"
    )
    for sizing in SIZING_MODES:
        for banner in BANNERS:
            _s, acct, _v, approved, hist, _ = prod_like(banner, sizing)
            print(
                f"  sizing={sizing:<12} banner={banner:<9}: approved {len(approved):>2} of 71; "
                f"refused by rule: {dict(hist.most_common())}  (free slots {acct.free_slots}, min position {inr(acct.min_position_inr)}, "
                f"deploy room {inr(acct.deploy_room)})"
            )
    print(
        "\n  Layer 2: for each idea M07 approved, v1's check_entry for the brain strategy (tv22 reserved slot, share):"
    )
    for sizing in SIZING_MODES:
        _s, _a, _v, approved, _h, l2 = prod_like("DEFENSIVE", sizing, layer2=True)
        for sym, ok, rule, _reason in l2:
            print(f"    sizing={sizing:<12} {sym}: {'allowed' if ok else 'REFUSED ' + str(rule)}")
        if not l2:
            print(f"    sizing={sizing:<12} (nothing approved by M07, so layer 2 is never reached)")
    print("\n  Regime sensitivity (DEFENSIVE, risk_based): deployable ceiling 20% / 30% / 55% / 75%")
    for frac in ("0.20", "0.30", "0.55", "0.75"):
        _s, _a, _v, approved, hist, _ = prod_like("DEFENSIVE", "risk_based", regime=frac)
        print(f"    ceiling {float(frac):.0%}: approved {len(approved)}; refused {dict(hist.most_common())}")


def part_one_idea_trace() -> None:
    section("7. One idea, production numbers: what each layer says (DEFENSIVE, regime normal, Rs 800 share)")
    for sizing in SIZING_MODES:
        s = Scenario(973_058, "DEFENSIVE", "normal", 5, 179_546 / 973_058, 800.0, sizing=sizing)
        e = explain(s)
        print(f"\n  sizing={sizing}")
        d = v1_direct(s)
        print(
            f"   v1 check_entry (M07's question): allowed={d.allowed} qty={d.quantity} value={inr(d.quantity * s.price)} rule={d.rule}"
        )
        o = outcome(s)
        print(
            f"   after allocate (DEFENSIVE x{m07.DEFENSIVE_SIZE_FACTOR}): "
            f"{'PASS ' + inr(o['amount']) if o['pass'] else o['rule'] + ' amount ' + inr(o['amount']) + ' (min ' + inr(o['min']) + ', miss ' + inr(o['miss']) + ')'}"
        )
        if sizing == "risk_based":
            for k, v in sorted(e["components"].items(), key=lambda kv: kv[1]):
                print(f"     component {k:<32} Rs {inr(v)}")
            print(
                f"     pre-halving size = min of the above = Rs {inr(e['full_size'])} (binding: {e['binding']});  half = Rs {inr(e['full_size'] / 2)}"
            )


def part_options(rows_risk: list[tuple[Scenario, dict]]) -> None:
    section(
        "8. Options simulated (NOT implemented). DEFENSIVE rows of the risk_based grid + the production replica"
    )
    defensive = [s for s, _ in rows_risk if s.banner == "DEFENSIVE"]

    def rate(fn) -> tuple[int, int]:
        ok = sum(fn(s) for s in defensive)
        return ok, len(defensive)

    def pass_default(s):
        return outcome(s)["pass"]

    def pass_factor(f):
        return lambda s: outcome(s, factor=f)["pass"]

    def pass_min(scale):
        return lambda s: outcome(s, min_position_scale=scale)["pass"]

    def pass_floor(s):
        # "halve, but never below the minimum position": the real allocate with factor 1.0, then arithmetic.
        o = outcome(s, factor=1.0)
        return o["pass"]

    options = [
        ("O0 today: halve (x0.5), minimum unchanged", pass_default),
        ("O1 softer halving x0.75", pass_factor(0.75)),
        ("O2 DEFENSIVE minimum position = 50% of normal", pass_min(0.5)),
        ("O3 halve, but never below the minimum position", pass_floor),
    ]
    print(
        f"{'option':<52} {'grid pass':>12}   prod replica approved/71   worst stop loss of one position (% account)"
    )
    for name, fn in options:
        ok, n = rate(fn)
        if name.startswith("O3"):
            _s, acct, _verdicts, approved, _h, _ = prod_like("DEFENSIVE", "risk_based", factor=1.0)
            amounts = []
            for v in approved:
                price = next(c.price for c in _cands(71) if c.symbol == v.symbol)
                qty_full = v.max_qty
                final_qty = max(
                    math.floor(qty_full * 0.5), min(qty_full, math.ceil(acct.min_position_inr / price))
                )
                amounts.append(final_qty * price)
            n_prod = len(approved)
            worst = max(amounts) if amounts else 0.0
        else:
            kw = {}
            if "x0.75" in name:
                kw = {"factor": 0.75}
            if "50% of normal" in name:
                kw = {"min_position_scale": 0.5}
            _s, acct, _v, approved, _h, _ = prod_like("DEFENSIVE", "risk_based", **kw)
            n_prod = len(approved)
            worst = max((v.amount_inr or 0.0) for v in approved) if approved else 0.0
        print(f"{name:<52} {ok:>5}/{n:<6}   {n_prod:>12}              {worst * STOP_PCT / 973_058:>8.2%}")
    print(
        "\n  Cap on new ideas per DEFENSIVE run (defensive_max_new): changes how many ideas can pass, not their size."
    )
    for k in (2, 3, 5):
        _s, _a, _v, approved, hist, _ = prod_like("DEFENSIVE", "risk_based", max_new=k)
        print(f"    max_new={k}: approved {len(approved)} of 71; refused {dict(hist.most_common())}")
    print(
        "\n  Reference: NORMAL banner, same book -> positions up to the single-stock cap "
        f"({lakh(973_058 * limits_for(973_058).max_position_pct)}), worst stop loss "
        f"{973_058 * limits_for(973_058).max_position_pct * STOP_PCT / 973_058:.2%} of the account"
    )


def _cands(n: int) -> list[Candidate]:
    return [
        Candidate(
            f"IDEA{i:02d}",
            [120.0, 450.0, 900.0, 1800.0][i % 4],
            0.99 - i * 0.005,
            f"sector_{i % 12}",
            instrument_id=i + 1,
        )
        for i in range(n)
    ]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--csv", help="write the full grid (both sizing modes) to this CSV file")
    args = ap.parse_args()

    part_ladder()
    part_base_table("risk_based")
    part_base_table("fixed_amount")
    rows_risk = grid("risk_based")
    rows_fixed = grid("fixed_amount")
    part_grid_summary(rows_risk, "risk_based")
    part_grid_summary(rows_fixed, "fixed_amount")
    part_min_account()
    part_room_needed()
    part_prod_replica()
    part_one_idea_trace()
    part_options(rows_risk)

    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(
                [
                    "sizing",
                    "account",
                    "banner",
                    "regime",
                    "open",
                    "invested_frac",
                    "price",
                    "sector",
                    "pass",
                    "rule",
                    "amount",
                    "miss",
                    "min_position",
                ]
            )
            for s, o in rows_risk + rows_fixed:
                w.writerow(
                    [
                        s.sizing,
                        s.pv,
                        s.banner,
                        s.regime,
                        s.open_n,
                        s.invested_frac,
                        s.price,
                        s.sector,
                        o["pass"],
                        o["rule"],
                        o["amount"],
                        round(o["miss"], 2),
                        round(o["min"], 2),
                    ]
                )
        print(f"\nfull grid written to {args.csv}")


if __name__ == "__main__":
    main()
