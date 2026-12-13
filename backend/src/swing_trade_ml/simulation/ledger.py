# ruff: noqa: E501  (long plain-English docstrings)
"""A pure daily ledger for one paper portfolio (#321): for every session it records the fills, the exits, the blocks
(each with its reason), the cash, the open positions and their marks, and the day's equity.

Inputs are plain values: the session list (ISO dates), a price series (open, high, low, close per stock per session)
and the picks each policy decided at the CLOSE of a session. The engine buys those picks at the NEXT session's open,
applies the app's trading rules (`simulation.rules.TradingRules`, never loosened), and walks every open position
through each day's bar in the same order the brain's own portfolio replay uses (`brain/portfolio_sim.py`): the stop
first, then the half-out (when the rule has one), then the target, then the exit at the close of the last session.

OWNER DECISION (zero-trade accounts): a portfolio that never trades is kept and reported like any other. The ledger
never forces a trade, never relaxes a rule and never substitutes a rejected pick for another. Every session of every
portfolio has a record: cash, positions (none is fine), the day's equity, and every blocked pick WITH its reason.

Which of the app's entry rules (services/risk.py `check_entry`) the ledger applies:
  APPLIED:      drawdown halt (15%), already held, stop-loss cooldown (calendar days, from the app's setting), position
                limit, share-price ceiling, one stock per sector (small rungs) and the sector cap, minimum position,
                1%-risk sizing (`brain/portfolio_sim.entry_budget`), the cash floor, costs and slippage;
  GIVEN INPUTS: market mode per session (NORMAL; DEFENSIVE = half size and at most 2 buys; NO_NEW_TRADES = none; an
                unknown mode counts as NO_NEW_TRADES), liquidity limit (average daily traded value), cap tier and the
                small-company budget, the exchange avoid list. Each is applied only when its input is supplied; one that
                is not supplied is listed in `PortfolioLedger.not_applied`, so nothing claims it was applied;
  NOT APPLIED:  the regime deployable ceiling, the brain's reserved slot and the per-strategy slot share
                (`rules.ALWAYS_NOT_APPLIED`), whatever the inputs.
Where an input is supplied but has no value for a stock (an unknown tier, no traded value), the pick is BLOCKED with
the reason, never allowed: bad data never makes a decision more aggressive.

Properties the tests pin:
- no look-ahead: the record of a session depends only on bars up to and including that session, and a pick decided at
  the close of session s is never bought before the open of session s+1;
- cash never goes negative: every buy is checked, with its charges, against the cash left after the buys before it;
- repeatable: the same inputs give the same ledger, to the last digit; there is no clock and no randomness;
- two portfolios may hold the same stock (each account is its own world).

Nothing here touches a database, places an order or reads the clock. Persisting the ledger needs a table (owner
approval, later), and that table is in `simulation/store.py`.
A stock is its permanent `security_id` (services/identity) everywhere in this module: prices, liquidity, cap tiers,
the avoid list, positions, picks, fills, exits and blocks are all keyed by it. The symbol travels with each record
for DISPLAY only; nothing is looked up, matched or compared by symbol.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date

from swing_trade_ml.simulation.cohorts import PortfolioSpec
from swing_trade_ml.simulation.identity import Policy
from swing_trade_ml.simulation.rules import (
    ALWAYS_NOT_APPLIED,
    MODE_DEFENSIVE,
    MODE_NO_NEW_TRADES,
    MODE_NORMAL,
    MODES,
    OPTIONAL_INPUTS,
    TradingRules,
    require_one_version,
)

CASH_TOLERANCE = 1e-6  # float noise only; a real overspend is far larger


class LedgerInvariantError(AssertionError):
    """The engine broke one of its own promises (negative cash, a sold position still open). Never expected."""


class LedgerInputError(ValueError):
    """The inputs cannot be run (for example a session label that is not an ISO date)."""


@dataclass(frozen=True, slots=True)
class Bar:
    open: float
    high: float
    low: float
    close: float


@dataclass(frozen=True, slots=True)
class Candidate:
    """A pick decided at the close of a session. `block_reason` is set by the policy when it holds the pick back
    (for example a Brain safety check); the ledger records it as a block and buys nothing."""

    security_id: int  # the permanent stock id (services/identity): the only key the ledger uses
    symbol: str  # display only
    score: float
    sector: str | None = None  # an unmapped stock counts as its own sector
    block_reason: str | None = None
    record_id: int | None = None  # the horizon record the pick was read from
    rule_ref: str | None = None  # a policy with no record (momentum): the rule and version that made the pick
    # a stored prediction (Brain-plan runs, #284 G10) in place of a horizon record, and its provenance class
    prediction_id: int | None = None
    provenance: str | None = None


Bars = Mapping[int, Mapping[str, Bar]]  # security_id -> session -> bar
Decisions = Mapping[str, Sequence[Candidate]]  # session -> picks decided at that session's close
MarketModes = Mapping[str, str]  # session -> the mode decided at that session's close (governs the next open)
Liquidity = Mapping[int, Mapping[str, float]]  # security_id -> session -> average daily traded value (rupees)
CapTiers = Mapping[int, str]  # security_id -> "large" | "midcap" | "smallcap"
Avoid = Mapping[str, Mapping[int, str]]  # session -> {security_id: reason to stay out}


@dataclass(frozen=True, slots=True)
class FillRecord:
    security_id: int
    symbol: str  # display only
    qty: int
    price: float  # per share, slippage included
    charges: float
    cost: float  # cash out: price * qty + charges
    record_id: int | None = None  # the horizon record the buy was decided from
    rule_ref: str | None = None  # or, for momentum, the rule and version that made the pick
    # a stored prediction (Brain-plan runs, #284 G10) in place of a horizon record, and its provenance class
    prediction_id: int | None = None
    provenance: str | None = None


@dataclass(frozen=True, slots=True)
class ExitRecord:
    security_id: int
    symbol: str  # display only
    qty: int
    price: float  # the level or open the shares were sold at, before slippage
    reason: str  # stop | half_out | target | horizon
    proceeds: float  # cash in, after slippage and charges
    stale: bool = (
        False  # sold at the last known close because the stock had no bar for its whole holding window
    )
    record_id: int | None = None  # the horizon record the position was bought from
    rule_ref: str | None = None  # or, for momentum, the rule and version that made the pick
    # a stored prediction (Brain-plan runs, #284 G10) in place of a horizon record, and its provenance class
    prediction_id: int | None = None
    provenance: str | None = None


@dataclass(frozen=True, slots=True)
class BlockRecord:
    security_id: int
    symbol: str  # display only
    reason: str
    record_id: int | None = None
    rule_ref: str | None = None
    # a stored prediction (Brain-plan runs, #284 G10) in place of a horizon record, and its provenance class
    prediction_id: int | None = None
    provenance: str | None = None


@dataclass(frozen=True, slots=True)
class PositionMark:
    security_id: int
    symbol: str  # display only
    qty: int
    mark: float  # last close
    value: float
    half_done: bool
    stale: bool  # no bar today: marked at the last close, nothing evaluated


@dataclass(frozen=True, slots=True)
class SessionRecord:
    session: str
    fills: tuple[FillRecord, ...]
    exits: tuple[ExitRecord, ...]
    blocks: tuple[BlockRecord, ...]
    cash: float
    positions: tuple[PositionMark, ...]
    equity: float
    halted: bool  # the drawdown halt was on when today's buys were considered
    rule_version: str = ""  # the trade rule this record was made under (rules.TradingRules.version)
    market_mode: str = ""  # the mode that governed today's buys ("" when no market modes were supplied)
    research_only: bool = False  # made under a research configuration (10D, 15D): never a product result


@dataclass(frozen=True, slots=True)
class PortfolioLedger:
    spec: PortfolioSpec
    records: tuple[SessionRecord, ...] = field(default_factory=tuple)
    rule_version: str = (
        ""  # also set when the portfolio made no records, so a ledger always says which rule it ran
    )
    not_applied: tuple[str, ...] = ()  # the app rules this run did not apply (see the module docstring)
    research_only: bool = False

    @property
    def final_equity(self) -> float:
        return self.records[-1].equity if self.records else float(self.spec.balance_inr)

    @property
    def final_cash(self) -> float:
        return self.records[-1].cash if self.records else float(self.spec.balance_inr)

    @property
    def fill_count(self) -> int:
        return sum(len(r.fills) for r in self.records)

    @property
    def exit_count(self) -> int:
        return sum(len(r.exits) for r in self.records)

    @property
    def block_count(self) -> int:
        return sum(len(r.blocks) for r in self.records)


@dataclass(frozen=True, slots=True)
class OpenPosition:
    """One open position of a `PortfolioStepper`, as of the last stepped session's close (read-only)."""

    security_id: int
    symbol: str  # display only
    qty: int
    fill: float  # the buy price per share, slippage included
    stop_px: float
    target_px: float
    half_done: bool
    entry_session: str  # the session it was bought in (at the open)
    last_close: float  # the mark
    sector: (
        str  # the sector bucket the ledger counts it in; an unmapped stock is its own bucket, "security:<id>"
    )


@dataclass(slots=True)
class _Position:
    security_id: int
    symbol: str  # display only
    record_id: int | None
    rule_ref: str | None
    key: str  # sector bucket
    tier: str | None
    qty: int
    entry_index: int
    fill: float
    stop_px: float
    half_px: float | None  # None under a rule with no half-out
    target_px: float
    last_close: float
    half_done: bool = False
    prediction_id: int | None = None
    provenance: str | None = None


@dataclass(frozen=True, slots=True)
class _Sized:
    """A buy that passed every entry check: what `step` would spend on it."""

    qty: int
    fill: float
    charges: float
    cost: float
    key: str
    tier: str | None


def _sell(price: float, qty: int) -> float:
    """Cash received for selling `qty` shares at `price`, after slippage and charges (the same arithmetic as
    brain/replay_scoring._sell at normal cost)."""
    from swing_trade_ml.services.costs import apply_slippage, compute_charges

    gross = apply_slippage(price, "SELL") * qty
    brokerage, taxes = compute_charges(gross, "SELL")
    return gross - (brokerage + taxes)


def _exit(
    pos: _Position, qty: int, price: float, reason: str, proceeds: float, *, stale: bool = False
) -> ExitRecord:
    return ExitRecord(
        pos.security_id,
        pos.symbol,
        qty,
        price,
        reason,
        proceeds,
        stale,
        pos.record_id,
        pos.rule_ref,
        pos.prediction_id,
        pos.provenance,
    )


def _equity(cash: float, positions: Mapping[int, _Position]) -> float:
    return cash + sum(p.qty * p.last_close for p in positions.values())


def _exposure(positions: Mapping[int, _Position]) -> dict[str, float]:
    out: dict[str, float] = {}
    for p in positions.values():
        out[p.key] = out.get(p.key, 0.0) + p.qty * p.last_close
    return out


def _calendar(sessions: Sequence[str]) -> list[date]:
    try:
        return [date.fromisoformat(s) for s in sessions]
    except ValueError as exc:
        raise LedgerInputError("sessions must be ISO dates (YYYY-MM-DD)") from exc


def _resolve_mode(mode: str | None) -> str:
    """None = no market modes supplied (every session NORMAL); a mode we do not know is the cautious one."""
    if mode is None:
        return MODE_NORMAL
    return mode if mode in MODES else MODE_NO_NEW_TRADES


def not_applied_for(
    market_modes: object | None, liquidity: object | None, cap_tiers: object | None, avoid: object | None
) -> tuple[str, ...]:
    """The app rules a run did not apply: the ones never modelled, plus each optional input that was not supplied."""
    supplied = {"market_modes": market_modes, "liquidity": liquidity, "cap_tiers": cap_tiers, "avoid": avoid}
    missing = tuple(text for name, text in OPTIONAL_INPUTS.items() if supplied[name] is None)
    return (*ALWAYS_NOT_APPLIED, *missing)


class PortfolioStepper:
    """One paper portfolio, advanced one session at a time (#284 G4). `run_portfolio` is a loop over this class,
    so stepping by hand with the same picks and modes gives the same ledger, to the last digit.

    Each `step` is one session, in order, from the first session of `sessions`: it returns None before
    `spec.start_offset`, and a `SessionRecord` from then on. `picks` were decided at the close of `decided_on`
    (normally the previous session) and are bought at this session's open, in market mode `mode` (decided at that
    same close). `mode=None` means no market modes are supplied: the session is NORMAL and the record and ledger say
    the input was not applied. `liquidity`, `cap_tiers` and `avoid` are read as of `decided_on`. `run_portfolio`
    passes no picks, no decision session and NORMAL (or None) on the portfolio's first session.

    Between steps the account is readable (`cash`, `equity`, `peak`, `last_session`, `open_positions()`), and
    `refusal` answers, with the same code `step` runs, whether a pick would be refused at the next open. Nothing
    here reads the clock, touches a database or places an order."""

    def __init__(
        self,
        spec: PortfolioSpec,
        sessions: Sequence[str],
        bars: Bars,
        rules: TradingRules | None = None,
        *,
        liquidity: Liquidity | None = None,
        cap_tiers: CapTiers | None = None,
        avoid: Avoid | None = None,
    ) -> None:
        self._spec = spec
        self._sessions = tuple(sessions)
        self._dates = _calendar(self._sessions)
        self._bars = bars
        self._rules = rules or TradingRules.from_app()
        self._liquidity = liquidity
        self._cap_tiers = cap_tiers
        self._avoid = avoid
        self._next = 0  # index of the next session to step
        self._cash = float(spec.balance_inr)
        self._equity = self._cash
        self._peak = self._cash
        self._positions: dict[int, _Position] = {}
        self._last_stop: dict[int, date] = {}
        self._records: list[SessionRecord] = []
        self._every_step_had_a_mode = True

    # --- the account, read-only ---

    @property
    def cash(self) -> float:
        return self._cash

    @property
    def equity(self) -> float:
        """At the last stepped session's close (the starting balance before the first record)."""
        return self._equity

    @property
    def peak(self) -> float:
        return self._peak

    @property
    def last_session(self) -> str | None:
        return self._records[-1].session if self._records else None

    def open_positions(self) -> tuple[OpenPosition, ...]:
        return tuple(
            OpenPosition(
                p.security_id,
                p.symbol,
                p.qty,
                p.fill,
                p.stop_px,
                p.target_px,
                p.half_done,
                self._sessions[p.entry_index],
                p.last_close,
                p.key,
            )
            for p in self._positions.values()
        )

    def ledger(self) -> PortfolioLedger:
        """The ledger so far. Market modes count as applied only when every stepped session was given one."""
        modes_given = bool(self._records) and self._every_step_had_a_mode
        return PortfolioLedger(
            spec=self._spec,
            records=tuple(self._records),
            rule_version=self._rules.version,
            not_applied=not_applied_for(
                True if modes_given else None, self._liquidity, self._cap_tiers, self._avoid
            ),
            research_only=self._rules.research_only,
        )

    # --- the entry checks, shared by `step` and `refusal` ---

    def _halted(self) -> bool:
        peak, equity = self._peak, self._equity
        return peak > 0 and (peak - equity) / peak >= self._rules.drawdown_halt

    @staticmethod
    def _gate(cand: Candidate, mode: str) -> str | None:
        """The checks before the day's buy count: a pick the policy held back, a day with no new trades."""
        if cand.block_reason:
            return f"held_back: {cand.block_reason}"
        if mode == MODE_NO_NEW_TRADES:
            return "no_new_trades"
        return None

    def _entry(
        self,
        cand: Candidate,
        *,
        index: int,
        decided_on: str,
        mode: str,
        halted: bool,
        cash: float,
        now_equity: float,
        price: float | None,
        positions: Mapping[int, _Position],
    ) -> tuple[str | None, _Sized | None]:
        """Every entry check after the day's buy count, in `step`'s order, then the size. `price` is the share price
        the buy is sized at (None = no price); `cash` is the cash left for this buy; `positions` the account's open
        positions at that moment (with the buys before it in the batch)."""
        from swing_trade_ml.brain.portfolio_sim import entry_budget, entry_qty
        from swing_trade_ml.services.costs import apply_slippage, compute_charges
        from swing_trade_ml.services.limits import SMALL, limits_for

        rules = self._rules
        sid = cand.security_id
        if halted:
            return "drawdown_halt", None
        if sid in positions:
            return "already_held", None
        stopped_on = self._last_stop.get(sid)
        if stopped_on is not None and (self._dates[index] - stopped_on).days <= rules.stop_cooldown_days:
            return "stop_cooldown", None
        if self._avoid is not None:
            why = self._avoid.get(decided_on, {}).get(sid)
            if why:
                return f"avoid: {why}", None
        limits = limits_for(now_equity)
        if len(positions) >= limits.max_positions:
            return "no_free_slot", None
        if price is None:
            return "no_price", None
        tier: str | None = None
        small_room = math.inf
        if self._cap_tiers is not None:
            tier = self._cap_tiers.get(sid)
            if tier is None:
                return "cap_tier_unknown", None
            if tier not in limits.allowed_cap_tiers:
                return "cap_tier", None
            if tier == SMALL and limits.small_cap_budget_pct is not None:
                small_used = sum(p.qty * p.last_close for p in positions.values() if p.tier == SMALL)
                small_room = limits.small_cap_budget_pct * now_equity - small_used
                if small_room < limits.min_position_inr:
                    return "cap_tier", None
        if limits.max_share_price_inr is not None and float(price) > limits.max_share_price_inr:
            return "price_above_ladder_limit", None
        key = cand.sector or f"security:{sid}"
        exposure = _exposure(positions)
        if limits.sector_rule == "one_per_sector" and key in exposure:
            return "sector_cap", None
        if limits.sector_cap_pct is not None:
            sector_room = limits.sector_cap_pct * now_equity - exposure.get(key, 0.0)
            if sector_room < limits.min_position_inr:
                return "sector_cap", None
        liquidity_room = math.inf
        if self._liquidity is not None and limits.max_adv_pct is not None:
            adv = self._liquidity.get(sid, {}).get(decided_on)
            if adv is None:
                return "liquidity_unknown", None
            liquidity_room = limits.max_adv_pct * adv
            if liquidity_room < limits.min_position_inr:
                return "liquidity", None
        fill = apply_slippage(float(price), "BUY")
        used, stop, risk = exposure.get(key, 0.0), rules.stop, rules.risk_per_trade_pct
        risk_budget = entry_budget(
            now_equity, math.inf, limits, mode, used, stop=stop, risk_per_trade_pct=risk
        )
        # the size before any halving, every cap applied: a DEFENSIVE buy is never lifted above it
        full_budget = entry_budget(
            now_equity, math.inf, limits, MODE_NORMAL, used, stop=stop, risk_per_trade_pct=risk
        )
        ceiling = min(risk_budget, small_room, liquidity_room)
        cash_room = cash - limits.cash_floor_inr
        budget = min(ceiling, cash_room)
        room = min(full_budget, small_room, liquidity_room, cash_room)
        qty = entry_qty(budget, room, fill, limits, mode)
        if qty < 1 or qty * fill < limits.min_position_inr:
            # Cash is the reason only when the risk and ceiling limits alone would have allowed a minimum position.
            short_of_cash = ceiling >= limits.min_position_inr > cash_room
            return ("insufficient_cash" if short_of_cash else "below_minimum_position"), None
        brokerage, taxes = compute_charges(fill * qty, "BUY")
        cost = fill * qty + brokerage + taxes
        if cost > cash:
            return "insufficient_cash", None
        return None, _Sized(qty, fill, brokerage + taxes, cost, key, tier)

    def _opened(self, cand: Candidate, sized: _Sized, index: int) -> _Position:
        """The position a buy that passed `_entry` opens (marked at its fill until the day's close)."""
        rules, fill = self._rules, sized.fill
        return _Position(
            security_id=cand.security_id,
            symbol=cand.symbol,
            record_id=cand.record_id,
            rule_ref=cand.rule_ref,
            prediction_id=cand.prediction_id,
            provenance=cand.provenance,
            key=sized.key,
            tier=sized.tier,
            qty=sized.qty,
            entry_index=index,
            fill=fill,
            stop_px=fill * (1 - rules.stop),
            half_px=None if rules.half_out is None else fill * (1 + rules.half_out),
            target_px=fill * (1 + rules.target),
            last_close=fill,
        )

    def refusal(
        self,
        cand: Candidate,
        cash_left: float,
        mode: str | None,
        approved: Sequence[Candidate] = (),
    ) -> tuple[str | None, int]:
        """Whether `cand`, decided at the close of the last stepped session, would be refused at the next open:
        (the block reason `step` would record, 0) or (None, the quantity it would buy). Changes nothing.

        It runs `step`'s own checks (`_gate`, `_entry`), in the same order, on the account as if the picks in
        `approved` (already approved in this batch, in the order `step` would buy them: best score first) had been
        bought just before `cand`: their slots, sector exposure, small-company room and "already held" count, and
        the account value drops by their charges, as it does in `step`. An approved pick the ledger itself would
        refuse is not counted as bought. The differences that come from asking at the close: the price is that
        close (the next open is not known yet; no bar that day = "no_price"); `cash_left` is the cash still free
        (the caller takes off what it has already approved); and the day's buy count (`over_daily_limit`,
        `market_mode_limit`) is the caller's to apply, since `refusal` sees one pick at a time."""
        if self._next >= len(self._sessions):
            raise LedgerInputError(f"{self._spec.persona_key}: no session left to buy in")
        index = self._next
        decided_on = self.last_session or ""
        mode = _resolve_mode(mode)
        halted = self._halted()
        positions = dict(self._positions)
        cash = self._cash

        def check(c: Candidate, cash_for_buy: float) -> tuple[str | None, _Sized | None]:
            why = self._gate(c, mode)
            if why is not None:
                return why, None
            bar = self._bars.get(c.security_id, {}).get(decided_on) if decided_on else None
            return self._entry(
                c,
                index=index,
                decided_on=decided_on,
                mode=mode,
                halted=halted,
                cash=cash_for_buy,
                now_equity=_equity(cash, positions),
                price=None if bar is None else float(bar.close),
                positions=positions,
            )

        for earlier in approved:
            _why, sized = check(earlier, cash)
            if sized is not None:
                positions[earlier.security_id] = self._opened(earlier, sized, index)
                cash -= sized.cost
        why, sized = check(cand, cash_left)
        return (why, 0) if sized is None else (None, sized.qty)

    # --- one session ---

    def step(self, picks: Sequence[Candidate], decided_on: str, mode: str | None) -> SessionRecord | None:
        """Advance one session: buy `picks` at its open, walk every open position through its bar, mark at the
        close and record the day. Returns None (and does nothing) before the portfolio's start session."""
        if self._next >= len(self._sessions):
            raise LedgerInputError(f"{self._spec.persona_key}: no session left to step")
        index = self._next
        # No look-ahead: the picks were decided at the previous session's close; "" only up to the first stepped
        # session (no pick was decided before it).
        previous = self._sessions[index - 1] if index > 0 else None
        allowed = {previous} if index > self._spec.start_offset else {"", previous}
        if decided_on not in allowed:
            raise LedgerInputError(
                f"{self._spec.persona_key}: picks for {self._sessions[index]} must be decided at the previous "
                f"session's close ({previous}), not {decided_on!r}"
            )
        self._next += 1
        if index < self._spec.start_offset:
            return None
        rules, bars, positions = self._rules, self._bars, self._positions
        day = self._sessions[index]
        self._every_step_had_a_mode = self._every_step_had_a_mode and mode is not None
        resolved = _resolve_mode(mode)
        cash = self._cash
        fills: list[FillRecord] = []
        exits: list[ExitRecord] = []
        blocks: list[BlockRecord] = []
        halted = self._halted()
        buys_allowed = {MODE_NORMAL: rules.max_new_per_day, MODE_DEFENSIVE: rules.defensive_max_new}.get(
            resolved, 0
        )
        buys_allowed = min(buys_allowed, rules.max_new_per_day)

        def _blk(c: Candidate, why: str) -> BlockRecord:
            return BlockRecord(
                c.security_id, c.symbol, why, c.record_id, c.rule_ref, c.prediction_id, c.provenance
            )

        # 1. Buy the picks at today's open (best score first, then stock id, so the order is fixed).
        considered = 0
        for cand in sorted(picks, key=lambda c: (-c.score, c.security_id)):
            sid = cand.security_id
            why = self._gate(cand, resolved)
            if why is not None:
                blocks.append(_blk(cand, why))
                continue
            if considered >= buys_allowed:
                blocks.append(
                    _blk(cand, "market_mode_limit" if resolved == MODE_DEFENSIVE else "over_daily_limit")
                )
                continue
            considered += 1
            bar = bars.get(sid, {}).get(day)
            why, sized = self._entry(
                cand,
                index=index,
                decided_on=decided_on,
                mode=resolved,
                halted=halted,
                cash=cash,
                now_equity=_equity(cash, positions),
                price=None if bar is None else float(bar.open),
                positions=positions,
            )
            if sized is None:
                blocks.append(_blk(cand, why or ""))
                continue
            cash -= sized.cost
            positions[sid] = self._opened(cand, sized, index)
            fills.append(
                FillRecord(
                    sid,
                    cand.symbol,
                    sized.qty,
                    sized.fill,
                    sized.charges,
                    sized.cost,
                    cand.record_id,
                    cand.rule_ref,
                    cand.prediction_id,
                    cand.provenance,
                )
            )

        # 2. Walk every open position through today's bar: stop, then half-out, then target, then the horizon.
        stale: set[int] = set()
        for sid in list(positions):
            pos = positions[sid]
            bar = bars.get(sid, {}).get(day)
            if bar is None:
                if index - pos.entry_index + 1 >= rules.horizon_sessions:
                    # Held its whole window without a bar today: sold at the last known close, flagged stale. No
                    # price is invented, and the position does not stay open forever at a stale mark.
                    got = _sell(pos.last_close, pos.qty)
                    cash += got
                    exits.append(_exit(pos, pos.qty, pos.last_close, "horizon", got, stale=True))
                    del positions[sid]
                else:
                    stale.add(sid)
                continue
            o, h, lo, c = float(bar.open), float(bar.high), float(bar.low), float(bar.close)
            pos.last_close = c
            sold_out = False
            if lo <= pos.stop_px:  # a bar touching the stop and anything else counts as the stop
                price = o if o <= pos.stop_px else pos.stop_px
                got = _sell(price, pos.qty)
                cash += got
                exits.append(_exit(pos, pos.qty, price, "stop", got))
                self._last_stop[sid] = self._dates[index]
                pos.qty, sold_out = 0, True
            else:
                if pos.half_px is not None and not pos.half_done and pos.qty >= 2 and h >= pos.half_px:
                    half = pos.qty // 2
                    price = o if o >= pos.half_px else pos.half_px
                    got = _sell(price, half)
                    cash += got
                    exits.append(_exit(pos, half, price, "half_out", got))
                    pos.qty -= half
                    pos.half_done = True
                if h >= pos.target_px:
                    price = o if o >= pos.target_px else pos.target_px
                    got = _sell(price, pos.qty)
                    cash += got
                    exits.append(_exit(pos, pos.qty, price, "target", got))
                    pos.qty, sold_out = 0, True
                elif index - pos.entry_index + 1 >= rules.horizon_sessions:
                    got = _sell(c, pos.qty)
                    cash += got
                    exits.append(_exit(pos, pos.qty, c, "horizon", got))
                    pos.qty, sold_out = 0, True
            if sold_out:
                del positions[sid]

        # 3. Mark at the close and record the day.
        equity = _equity(cash, positions)
        if cash < -CASH_TOLERANCE:
            raise LedgerInvariantError(f"{self._spec.persona_key} {day}: cash went negative ({cash})")
        self._cash = cash
        self._equity = equity
        self._peak = max(self._peak, equity)
        marks = tuple(
            PositionMark(
                p.security_id,
                p.symbol,
                p.qty,
                p.last_close,
                p.qty * p.last_close,
                p.half_done,
                p.security_id in stale,
            )
            for p in positions.values()
        )
        record = SessionRecord(
            session=day,
            fills=tuple(fills),
            exits=tuple(exits),
            blocks=tuple(blocks),
            cash=cash,
            positions=marks,
            equity=equity,
            halted=halted,
            rule_version=rules.version,
            market_mode="" if mode is None else resolved,
            research_only=rules.research_only,
        )
        self._records.append(record)
        return record


def run_portfolio(
    spec: PortfolioSpec,
    sessions: Sequence[str],
    bars: Bars,
    decisions: Decisions,
    rules: TradingRules | None = None,
    *,
    market_modes: MarketModes | None = None,
    liquidity: Liquidity | None = None,
    cap_tiers: CapTiers | None = None,
    avoid: Avoid | None = None,
) -> PortfolioLedger:
    """Walk one portfolio from its start session to the last session and return its ledger.

    `sessions` are ISO dates in order. The portfolio starts `spec.start_offset` sessions into the list. Picks in
    `decisions[s]` were decided at the close of session s and are bought at the open of s+1, in the market mode in
    `market_modes[s]` (None = every session NORMAL, listed as not applied; a session missing from a given mapping
    counts as NO_NEW_TRADES). `liquidity[security_id][s]`, `cap_tiers[security_id]` and `avoid[s][security_id]` are point-in-time
    inputs as of the decision session. A loop over `PortfolioStepper`: nothing is bought on the first session."""
    rules = rules or TradingRules.from_app()
    stepper = PortfolioStepper(
        spec, sessions, bars, rules, liquidity=liquidity, cap_tiers=cap_tiers, avoid=avoid
    )
    for index in range(len(sessions)):
        if index <= spec.start_offset:  # the first session buys nothing: no pick was decided before it
            picks: Sequence[Candidate] = ()
            decided_on = ""
            # nothing was decided before it, so no mode governs it: the cautious mode, never an unsourced NORMAL
            mode = None if market_modes is None else MODE_NO_NEW_TRADES
        else:
            decided_on = sessions[index - 1]
            picks = decisions.get(decided_on, ())  # decided at that close, bought at this open
            mode = None if market_modes is None else market_modes.get(decided_on, MODE_NO_NEW_TRADES)
        stepper.step(picks, decided_on, mode)
    # The inputs as given decide what is listed as not applied (also when the portfolio made no records).
    return replace(stepper.ledger(), not_applied=not_applied_for(market_modes, liquidity, cap_tiers, avoid))


def run_cohort(
    specs: Sequence[PortfolioSpec],
    sessions: Sequence[str],
    bars: Bars,
    decisions_by_policy: Mapping[Policy, Decisions],
    rules: TradingRules | None = None,
    **inputs: object,
) -> dict[str, PortfolioLedger]:
    """Run every portfolio on the same prices with the picks of its own policy. Portfolios never share state, so two
    of them may hold the same stock, and a policy with no picks simply makes no trades. `inputs` are the optional
    point-in-time inputs of `run_portfolio` (market_modes, liquidity, cap_tiers, avoid), the same for every portfolio."""
    rules = rules or TradingRules.from_app()
    return {
        spec.persona_key: run_portfolio(
            spec,
            sessions,
            bars,
            decisions_by_policy.get(spec.policy, {}),
            rules,
            **inputs,  # type: ignore[arg-type]
        )
        for spec in specs
    }


def ledgers_rule_version(ledgers: Mapping[str, PortfolioLedger]) -> str:
    """The one rule version of a set of ledgers. Results made under different rules are never mixed: two versions
    in one comparison raise `rules.MixedRuleVersions`. Both the ledger's own version and every record's are checked."""
    versions = {ledger.rule_version for ledger in ledgers.values()}
    versions |= {record.rule_version for ledger in ledgers.values() for record in ledger.records}
    return require_one_version(versions)


def compare_by_policy(ledgers: Mapping[str, PortfolioLedger]) -> dict[Policy, dict[str, float]]:
    """Mean return, trade counts and blocked picks per policy over the COMPARED portfolios (the validation one is left
    out). Zero-trade portfolios are included, at their own return of zero. Refuses to mix rule versions."""
    ledgers_rule_version(ledgers)
    out: dict[Policy, dict[str, float]] = {}
    for policy in Policy:
        chosen = [
            ledger
            for ledger in ledgers.values()
            if ledger.spec.counts_in_comparison and ledger.spec.policy is policy
        ]
        if not chosen:
            continue
        returns = [ledger.final_equity / ledger.spec.balance_inr - 1 for ledger in chosen]
        out[policy] = {
            "portfolios": len(chosen),
            "zero_trade_portfolios": sum(1 for ledger in chosen if ledger.fill_count == 0),
            "mean_return": sum(returns) / len(returns),
            "fills": sum(ledger.fill_count for ledger in chosen),
            "exits": sum(ledger.exit_count for ledger in chosen),
            "blocked": sum(ledger.block_count for ledger in chosen),
            "research_only": any(ledger.research_only for ledger in chosen),
        }
    return out
