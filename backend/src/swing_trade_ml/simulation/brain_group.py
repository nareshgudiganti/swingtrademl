# ruff: noqa: E501  (long plain-English docstrings)
"""The Brain-filtered group on the real Brain (#284 G2, G3; spec 4.3-4.6).

Each Brain-filtered portfolio is one `ledger.PortfolioStepper` (the one execution engine, spec 4.5). After every
session's close the real M00-M17 Brain is run on THAT portfolio's account, through `brain/pit_replay.py`:

- `LedgerAccount` is the stepper in the shape `pit_replay.SimAccount` gives the Brain (holdings, numbers, M07's
  account and entry check), so the point-in-time risk gate (`PointInTimeRiskGate`) judges ideas against this account;
- `RunScoresReader` is a `pit_replay.PointInTimeReader` whose model score is the run's stored score for that day
  (`simulation/predictions.StoredScore.score`), the very scores the Model-only group uses, and whose buy level is the
  one the replay reader uses (`replay_buy_level`);
- `pit_replay.execute_with_holdings` runs the Brain inside a savepoint that is rolled back, so nothing is written;
- the TRADE ideas the risk gate approved become the next session's picks; ideas at or above the buy level that the
  Brain held back go to the ledger as blocked picks with the cause and the Brain's reason (`Candidate.block_reason`,
  `BLOCK_BRAIN_WORD` / `BLOCK_RISK_GATE`). Approved picks carry M07's order as their ledger score, so the ledger buys
  them in the risk gate's order (as `pit_replay.record_from`); the stored model score stays on `BrainDay.model_scores`.

Market mode (spec 4.6): the Brain group's buys are governed by `ModeHistory.modes` (recorded, else derived); a
session with neither is absent there and buys nothing (NO_NEW_TRADES). The replayed Brain's own banner is kept on
every `BrainDay`, and the days it disagrees with the governing mode are counted (`mode_disagreement`). The replayed
Brain's own caution still applies inside the run (on its NO_NEW_TRADES day it approves nothing), so the effective
mode is never bolder than either.

Shared work: modules whose result does not depend on the account (`SHARED_MODULES`) are computed once per session
and held-symbol set and reused across portfolios (`cached_registry`). Several of them add the account's held symbols
to the stocks they process, so the held symbols are part of the cache key. The account modules (M03, M06, M07, M08,
M14, M15) always run per portfolio.

Time budgets: every module in the simulation registry runs without the live runner's time budget (`_unbudgeted`), so
a module always gives its real answer and a re-run of the same window matches whatever the machine load (spec
criterion 12). The live runner and `pit_replay`'s own registry keep their budgets; the run lists this
(`NO_BUDGET_LIMITATION`). `tests/test_simulation_brain_group.py` proves each shared module gives the same
contribution for two accounts with the same holdings but different cash and quantities.

Prediction ids: every pick (approved, blocked, Model-only) carries its stored prediction's id and provenance class on
the ledger's `Candidate`, so fills, exits and blocks store them (#284 G10); `BrainDay.prediction_ids` keeps them too. Every app import is lazy, so importing this package loads no
database code (`test_simulation_identity`).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

from swing_trade_ml.simulation.cohorts import PortfolioSpec
from swing_trade_ml.simulation.ledger import (
    Bars,
    Candidate,
    LedgerInputError,
    PortfolioLedger,
    PortfolioStepper,
)
from swing_trade_ml.simulation.modes import ModeHistory
from swing_trade_ml.simulation.predictions import StoredScore
from swing_trade_ml.simulation.rules import MODE_NO_NEW_TRADES, MODE_NORMAL, TradingRules

# Verified per module (spec 4.4) and by test: their contributions do not depend on cash, quantities or prices paid.
SHARED_MODULES = frozenset({"M01", "M02", "M04", "M05", "M09", "M10", "M11", "M12", "M13"})
SCORE_LABEL = "stored predictions of the run's model"


@dataclass(frozen=True)
class StoredScoresModel:
    """Stands in for the run's model on the reader (`asof_model`), so the Brain's replay path asks for a score at
    all (`brain/fallbacks.reason` skips a replay with no model). Never scores anything itself: every score is the
    stored one. `simulation.predictions.ModelInfo` has the same three fields and can be passed instead."""

    name: str = "stored-scores"
    version: str = ""
    prediction_horizon_days: int | None = None


class _IdentifiedModel:
    """The run's model as the Brain's `score_evidence.model_identity` reads it. A slim `ModelInfo` or the
    `StoredScoresModel` stand-in has no feature list, metrics or trained question; those read as "not recorded"
    (empty / None, never invented), so the Brain can name the model by its version instead of failing quietly
    and holding every TRADE at WATCH (#664, constitution C13). Everything else is the wrapped model's own."""

    _NOT_RECORDED: Mapping[str, Any] = {
        "id": None,
        "feature_names": (),
        "metrics": {},
        "label_kind": None,
        "target_return_pct": None,
        "stop_return_pct": None,
    }

    def __init__(self, model: Any):
        self._model = model

    def __getattr__(self, name: str) -> Any:
        try:
            return getattr(self._model, name)
        except AttributeError:
            if name in self._NOT_RECORDED:
                return self._NOT_RECORDED[name]
            raise


def identified_model(model: Any) -> Any:
    """Wrap `model` once so the Brain can name it (see `_IdentifiedModel`)."""
    return model if isinstance(model, _IdentifiedModel) else _IdentifiedModel(model)


_CASH_EPS = 1e-6

# The ledger's refusal reasons in the words of v1's check_entry rule codes (as pit_replay._RULES).
_RULES = {
    "drawdown_halt": ("DRAWDOWN", "The simulated portfolio is past its 15% drawdown limit."),
    "already_held": ("ALREADY_OPEN", "Already held in the simulated portfolio."),
    "stop_cooldown": ("COOLDOWN", "Stopped out of this stock recently; the cooldown is still running."),
    "no_free_slot": ("POSITION_LIMIT", "Every position slot of the simulated portfolio is in use."),
    "no_price": ("NO_PRICE", "No price for this stock on the decision day."),
    "price_above_ladder_limit": ("PRICE_CAP", "The share price is above this account size's limit."),
    "sector_cap": ("SECTOR_CAP", "The simulated portfolio has no room left in this sector."),
    "insufficient_cash": ("MIN_POSITION", "Not enough cash left for the minimum position."),
    "below_minimum_position": ("MIN_POSITION", "The size limits leave less than the minimum position."),
}


def replay_buy_level() -> float:
    """The buy level the replay reader compares a score with (`brain/reader.DatedReader._asof_probability`): the plain
    setting, never the accepted (learned-later) level, which would leak outcomes into a past day. `pit_replay.run`
    uses the same value for its model-only baseline."""
    from swing_trade_ml.core.config import settings

    return float(settings.ML_MIN_CONFIDENCE)


# --- the portfolio's account, as the Brain reads it --------------------------------------------------


class LedgerAccount:
    """`pit_replay.SimAccount`'s interface over a `PortfolioStepper`, at the last stepped session's close.

    `security_of` maps the symbols the Brain names to the permanent stock id the ledger uses; `brain_day` fills it
    from the day's stored scores and the open positions. A symbol with no id is refused, never guessed."""

    def __init__(self, stepper: PortfolioStepper) -> None:
        self.stepper = stepper
        self.security_of: dict[str, int] = {}
        self._approved: list[Candidate] = []
        self._pending: tuple[Candidate, float] | None = (
            None  # last allowed check: (candidate, cash_left then)
        )

    @property
    def as_of(self) -> date | None:
        last = self.stepper.last_session
        return date.fromisoformat(last) if last else None

    def _limits(self):
        from swing_trade_ml.services.limits import limits_for

        return limits_for(self.stepper.equity)

    def holdings(self):
        from swing_trade_ml.brain import contracts as c

        return tuple(
            c.Holding(
                symbol=p.symbol,
                qty=int(p.qty),
                avg_price=float(p.fill),
                stop=float(p.stop_px),
                target=float(p.target_px),
                scaled_out=p.half_done,
                opened_on=date.fromisoformat(p.entry_session),
            )
            for p in sorted(self.stepper.open_positions(), key=lambda p: p.symbol)
        )

    def drawdown(self) -> float:
        peak, equity = self.stepper.peak, self.stepper.equity
        return max(0.0, (peak - equity) / peak) if peak > 0 else 0.0

    def numbers(self) -> dict:
        """What `DatedReader.portfolio_numbers` gives a live run: value, cash, drawdown, free slots."""
        st = self.stepper
        return {
            "value": st.equity,
            "cash": st.cash,
            "drawdown_pct": self.drawdown(),
            "free_slots": max(0, self._limits().max_positions - len(st.open_positions())),
        }

    def risk_account(self):
        """M07's account (allocator.Account) from the ledger. Exposure is grouped by the ledger's sector bucket; an
        unmapped stock (bucket "security:<id>") is never a sector M07 can match, so it is left out."""
        from swing_trade_ml.brain.modules.m07_risk.allocator import Account
        from swing_trade_ml.brain.pit_replay import NO_ROOM_LIMIT

        st, limits = self.stepper, self._limits()
        exposure: dict[str, float] = {}
        for p in st.open_positions():
            if not p.sector.startswith("security:"):
                exposure[p.sector] = exposure.get(p.sector, 0.0) + p.qty * p.last_close
        return Account(
            portfolio_value=st.equity,
            cash=st.cash,
            free_slots=max(0, limits.max_positions - len(st.open_positions())),
            min_position_inr=limits.min_position_inr,
            sector_rule=limits.sector_rule,
            sector_cap_pct=limits.sector_cap_pct,
            sector_exposure=exposure,
            deploy_room=NO_ROOM_LIMIT,
        )

    def start_batch(self) -> None:
        """Forget the previous run's approvals (called before every Brain run on this account)."""
        self._approved = []
        self._pending = None

    def _settle_pending(self, cash_left: float) -> None:
        # M07's allocator takes a buy's cost off `cash_left` only when it approves the candidate, so a lower
        # `cash_left` at the next check means the previous allowed candidate was approved.
        if self._pending is not None:
            cand, cash_then = self._pending
            if cash_left < cash_then - _CASH_EPS:
                self._approved.append(cand)
            self._pending = None

    def check(self, cand, cash_left: float):
        """The entry check M07 asks for each candidate: the ledger's own `refusal` (the same checks `step` runs) at
        the close, sized as a NORMAL day (M07 halves it on a DEFENSIVE day, as live), evaluated as if the batch
        approved so far were already bought."""
        from swing_trade_ml.brain.modules.m07_risk.allocator import CheckResult

        self._settle_pending(cash_left)
        sid = self.security_of.get(cand.symbol)
        if sid is None:
            return CheckResult(
                allowed=False, rule="NO_IDENTITY", reason="No permanent stock id for this symbol in the run."
            )
        lc = Candidate(security_id=sid, symbol=cand.symbol, score=float(cand.strength), sector=cand.bucket)
        # The batch M07 approved so far, in its approval order (the order the ledger buys in), so the
        # check sees the slots, sector room and holdings those buys would take.
        why, qty = self.stepper.refusal(lc, cash_left, MODE_NORMAL, approved=tuple(self._approved))
        if why is not None:
            rule, reason = _RULES.get(why, ("REFUSED", why))
            return CheckResult(allowed=False, rule=rule, reason=reason)
        self._pending = (lc, cash_left)
        return CheckResult(
            allowed=True,
            qty=qty,
            reason="Sized by the simulated portfolio's rules",
            amount_inr=qty * cand.price,
        )


# --- the reader: point in time, with the run's stored scores -----------------------------------------


def _make_reader_class():
    from swing_trade_ml.brain.pit_replay import PointInTimeReader

    class RunScoresReader(PointInTimeReader):
        """A point-in-time replay reader (every read bounded by `as_of`, account from `LedgerAccount`) whose model
        score is the run's stored score for that day: the same `StoredScore.score` Model-only uses. `None` when the
        run has no score for the stock that day (no score is ever invented). The buy level is `replay_buy_level`."""

        def __init__(
            self,
            db,
            as_of,
            account: LedgerAccount,
            scores: Mapping[int, StoredScore],
            *,
            buy_level: float,
            universe: Sequence[str] | None = None,
            model: Any = None,
        ):
            model = identified_model(StoredScoresModel() if model is None else model)
            super().__init__(db, as_of, account, asof_model=model, flat_score=None)
            label = f"{model.name} {model.version}".strip() or SCORE_LABEL
            self.by_symbol = {s.symbol: s for s in scores.values()}
            self.buy_level = float(buy_level)
            self.label = label
            self._universe = None if universe is None else tuple(universe)

        def universe(self) -> tuple[str, ...]:
            return super().universe() if self._universe is None else self._universe

        def stored_score(self, symbol: str) -> StoredScore | None:
            return self.by_symbol.get(symbol)

        def model_probability(self, symbol: str):
            stored = self.by_symbol.get(symbol)
            if stored is None:
                return None
            return stored.score, self.buy_level, self.label

    return RunScoresReader


_LAZY: dict[str, Any] = {}


def __getattr__(name: str) -> Any:
    # RunScoresReader subclasses a database reader, so it is built on first use (the package imports no DB code).
    if name == "RunScoresReader":
        if name not in _LAZY:
            _LAZY[name] = _make_reader_class()
        return _LAZY[name]
    raise AttributeError(name)


# --- shared modules, computed once per session and held-symbol set ------------------------------------


def modes_fingerprint(modes: Mapping | None) -> tuple[tuple[str, str], ...]:
    """A stable, hashable fingerprint of the Brain's module modes (module id -> on/shadow/off)."""
    return tuple(sorted((str(k), str(getattr(v, "value", v))) for k, v in (modes or {}).items()))


def _cached_module(cls, cache: dict, modes_fp: tuple):
    from swing_trade_ml.brain.reader import IST

    mid = cls.manifest.id

    def run(self, view):
        session = view.request.as_of.astimezone(IST).date().isoformat()
        key = (session, mid, frozenset(h.symbol for h in view.holdings), modes_fp)
        universe = tuple(view.request.universe)
        hit = cache.get(key)
        if hit is None:
            import time

            started = time.perf_counter()
            out = cls.run(self, view)  # an error is not cached: the next portfolio tries again
            cache[key] = hit = (universe, out, time.perf_counter() - started)
        stored_universe, out, elapsed = hit
        if stored_universe != universe:
            raise ValueError(f"{mid} cache for {session} was built for another stock list")
        budget = cls.manifest.budget(view.request.kind)
        if elapsed > budget:
            # Too slow when first computed: every portfolio gets the step's fallback, not only the first one.
            raise TimeoutError(
                f"too slow when first computed: {elapsed:.2f} s against a {budget:.2f} s budget"
            )
        return out

    return type(f"Cached{cls.__name__}", (cls,), {"run": run, "__doc__": cls.__doc__})


# Simulation runs give every Brain module as long as it needs (lead ruling, #284 criterion 12): the live runner drops
# a module that overruns its time budget, which made a re-run depend on machine load. The live runner and
# `pit_replay`'s own registry keep their budgets; only `cached_registry` (the simulation's registry) lifts them.
UNBUDGETED_S = 1e9  # about 31 years: no Brain day ever reaches it
NO_BUDGET_LIMITATION = (
    "Brain module time budgets are not applied in simulation runs (live runs keep them); a live day where a module "
    "timed out can differ"
)


def _unbudgeted(cls):
    """A subclass of the module class whose manifest is the original with both time budgets lifted (everything else,
    id, step, reads, writes, mode, version, unchanged). The module's own code is not touched."""
    manifest = replace(cls.manifest, budget_s=UNBUDGETED_S, intraday_budget_s=UNBUDGETED_S)
    return type(cls.__name__, (cls,), {"manifest": manifest, "__doc__": cls.__doc__})


def cached_registry(cache: dict, base=None, *, modes: Mapping | None = None):
    """`pit_replay.pit_registry(base)` with every module's time budget lifted (`_unbudgeted`, so a module always gives
    its real answer and a re-run matches) and each SHARED module also wrapped so its contribution is computed once per
    `(session, module_id, frozenset(held symbols), modes_fingerprint(modes))` and reused. Account modules are otherwise
    left exactly as they are. One `cache` belongs to one run (one stock list per session); a different list for a
    cached key is refused. The registry is bound to `modes`: `brain_day` refuses to run it with different module
    modes."""
    import swing_trade_ml.brain.modules  # noqa: F401  (registers M01-M15)
    from swing_trade_ml.brain.module import REGISTRY, ModuleRegistry
    from swing_trade_ml.brain.pit_replay import pit_registry

    fp = modes_fingerprint(modes)
    reg = ModuleRegistry()
    for cls in pit_registry(REGISTRY if base is None else base).all():
        free = _unbudgeted(cls)
        reg.register(_cached_module(free, cache, fp) if cls.manifest.id in SHARED_MODULES else free)
    reg.bound_modes = fp  # checked by brain_day
    return reg


# --- one Brain day on one portfolio ------------------------------------------------------------------


# Why a held-back idea was not bought, as the first field of its ledger block reason (after the ledger's own
# "held_back: " prefix), so the cause is read without parsing free text:
#   "brain_word: <WORD>: <reason>"  the Brain's own word kept it out (WATCH / WAIT / AVOID, or a downgrade);
#   "risk_gate: <RULE>: <reason>"   M07 refused it (its own rules or LedgerAccount.check's ledger refusal).
BLOCK_BRAIN_WORD = "brain_word"
BLOCK_RISK_GATE = "risk_gate"


@dataclass(frozen=True)
class HeldBack:
    """An idea the Brain did not approve for buying, with its cause and reason."""

    security_id: int | None
    symbol: str
    word: str  # the Brain's final word (WATCH/WAIT/AVOID, or TRADE the risk gate refused)
    reason: str
    score: float | None = None  # the stored model score, when the run has one
    cause: str = BLOCK_BRAIN_WORD  # BLOCK_BRAIN_WORD | BLOCK_RISK_GATE
    rule: str | None = None  # M07's rule code when cause is BLOCK_RISK_GATE

    @property
    def block_reason(self) -> str:
        label = self.rule if self.cause == BLOCK_RISK_GATE else self.word
        return f"{self.cause}: {label}: {self.reason}"


@dataclass(frozen=True)
class BrainDay:
    session: str
    banner: str  # the replayed Brain's own banner
    approved: tuple[Candidate, ...] = ()  # TRADE ideas the risk gate approved, in the gate's order
    held_back: tuple[HeldBack, ...] = ()  # every other idea, with the Brain's reason
    blocked: tuple[Candidate, ...] = ()  # held-back ideas at/above the buy level, as blocked ledger picks
    dropped: dict[str, str] = field(default_factory=dict)  # modules whose fallback answered, and why
    holding_reviews: dict[str, str] = field(default_factory=dict)  # held symbol -> HOLD/MONITOR/REDUCE/EXIT
    prediction_ids: dict[int, int] = field(default_factory=dict)  # security id -> stored prediction id
    # security id -> stored model score, for approved and blocked picks. An approved pick's Candidate.score is its
    # risk-gate order key ((n - i) / n, as pit_replay.record_from), so the ledger buys in M07's order.
    model_scores: dict[int, float] = field(default_factory=dict)
    seen: dict = field(default_factory=dict)  # the account the Brain saw (no-look-ahead evidence)
    # The mode that governed the next open's buys and where it came from. The ledger records the mode itself on each
    # SessionRecord; the store keeps this source in `sim_brain_days.mode_source` (and each day's in
    # `sim_days.market_mode_source`).
    governing_mode: str | None = None  # ModeHistory's mode for this session (None = unknown)
    mode_source: str | None = None  # recorded | derived | unknown

    def picks(self) -> tuple[Candidate, ...]:
        """What the ledger gets at the next open: the approved buys plus the held-back ideas as blocks."""
        return (*self.approved, *self.blocked)


def _held_back_reason(decision, verdict) -> tuple[str, str | None, str]:
    """(cause, M07 rule or None, reason)."""
    if verdict is not None and not verdict.allowed:
        return BLOCK_RISK_GATE, verdict.rule or "REFUSED", verdict.reason
    if decision is None:
        return BLOCK_BRAIN_WORD, None, "The Brain made no decision on this stock."
    if (
        decision.word.value == "TRADE"
    ):  # a TRADE word with no approving verdict: the gate did not let it through
        return BLOCK_RISK_GATE, "NOT_APPROVED", "The risk gate did not approve this idea."
    if decision.downgrade_reason:
        return BLOCK_BRAIN_WORD, None, decision.downgrade_reason
    if decision.reasons:
        return BLOCK_BRAIN_WORD, None, decision.reasons[0]
    return BLOCK_BRAIN_WORD, None, f"The Brain said {decision.word.value}."


def _day_from(
    session: str, ctx, account: LedgerAccount, scores: Mapping[int, StoredScore], buy_level: float, sector_of
) -> BrainDay:
    from swing_trade_ml.brain import contracts as c

    by_symbol = {s.symbol: s for s in scores.values()}
    held = {h.symbol for h in account.holdings()}
    ideas = {s: d for s, d in ctx.decisions.items() if d.kind == "idea"}
    trades = {s for s, d in ideas.items() if d.word is c.IdeaWord.TRADE}
    order = [s for s, v in ctx.verdicts.items() if v.allowed and s in trades]
    chosen = set(order)

    held_back: list[HeldBack] = []
    # A TRADE with no stored score cannot happen (no model opinion, no TRADE); if it does, stay out.
    for s in order:
        if s not in by_symbol:
            held_back.append(HeldBack(None, s, "TRADE", "No stored score for this stock in the run."))
    order = [s for s in order if s in by_symbol]
    n = len(order)
    approved = [
        Candidate(
            by_symbol[s].security_id,
            s,
            (n - i) / n,
            sector=sector_of(s),
            prediction_id=by_symbol[s].prediction_id,
            provenance=by_symbol[s].provenance,
        )
        for i, s in enumerate(order)
    ]
    considered = sorted(set(ideas) | (set(by_symbol) - held))
    for s in considered:
        if s in chosen:
            continue
        d, stored = ideas.get(s), by_symbol.get(s)
        word = d.word.value if d is not None else "NONE"
        cause, rule, reason = _held_back_reason(d, ctx.verdicts.get(s))
        held_back.append(
            HeldBack(
                stored.security_id if stored else None,
                s,
                word,
                reason,
                stored.score if stored else None,
                cause=cause,
                rule=rule,
            )
        )
    blocked = tuple(
        Candidate(
            h.security_id,
            h.symbol,
            h.score,
            sector=sector_of(h.symbol),
            block_reason=h.block_reason,
            prediction_id=by_symbol[h.symbol].prediction_id,
            provenance=by_symbol[h.symbol].provenance,
        )
        for h in held_back
        if h.security_id is not None and h.score is not None and h.score >= buy_level
    )
    traced = [by_symbol[x] for x in [*(a.symbol for a in approved), *(b.symbol for b in blocked)]]
    pids = {t.security_id: t.prediction_id for t in traced}
    return BrainDay(
        session=session,
        banner=ctx.banner.mode.value if ctx.banner else MODE_NO_NEW_TRADES,
        approved=tuple(approved),
        held_back=tuple(held_back),
        blocked=blocked,
        dropped={
            e.module_id: e.reason
            for e in ctx.trace
            if e.module_id != "fallback" and e.status in ("fallback", "rejected")
        },
        holding_reviews={s: d.word.value for s, d in ctx.decisions.items() if d.kind == "holding"},
        prediction_ids=pids,
        model_scores={t.security_id: t.score for t in traced},
        seen={
            "as_of": account.as_of.isoformat() if account.as_of else None,
            **{k: round(v, 2) if isinstance(v, float) else v for k, v in account.numbers().items()},
            "held": sorted(held),
        },
    )


def _sector_bucket(symbol: str) -> str | None:
    from swing_trade_ml.ml.sector_map import get_sector_bucket

    return get_sector_bucket(symbol)


def brain_day(
    db,
    session: str,
    account: LedgerAccount,
    scores: Mapping[int, StoredScore],
    *,
    registry,
    modes: Mapping,
    universe: Sequence[str] | None = None,
    buy_level: float | None = None,
    sector_of: Callable[[str], str | None] | None = None,
    model: Any = None,
    release: bool = True,
) -> BrainDay:
    """Run the whole Brain after `session`'s close on `account` (stepped to that close). `scores` are the run's
    stored scores for that session (security id -> StoredScore); `modes` are the Brain's module modes
    (`brain.service.load_modes`); `universe` is the day's declared stock list (default: the replay reader's
    snapshot); `model` is the run's model identity (`ModelInfo`, default `StoredScoresModel`).
    Read-only: the run happens inside a savepoint that is rolled back (as `pit_replay.run_brain_day`)."""
    from swing_trade_ml.brain import contracts as c
    from swing_trade_ml.brain.pit_replay import execute_with_holdings
    from swing_trade_ml.brain.replay_week import as_of_end_of_ist_day

    bound = getattr(registry, "bound_modes", None)
    if bound is not None and bound != modes_fingerprint(modes):
        raise ValueError("this cached registry was built for other module modes; build one per run's modes")
    if account.as_of is None or account.as_of.isoformat() != session:
        raise ValueError(f"the account is at {account.as_of}, not at the close of {session}")
    level = replay_buy_level() if buy_level is None else float(buy_level)
    sector_of = sector_of or _sector_bucket
    account.security_of.update({s.symbol: s.security_id for s in scores.values()})
    account.security_of.update({p.symbol: p.security_id for p in account.stepper.open_positions()})
    account.start_batch()
    as_of = as_of_end_of_ist_day(date.fromisoformat(session))
    reader = __getattr__("RunScoresReader")(
        db, as_of, account, scores, buy_level=level, universe=universe, model=model
    )
    request = c.RunRequest(
        run_id=f"sim-{session}", kind="nightly", as_of=as_of, universe=tuple(reader.universe()), live=False
    )
    savepoint = db.begin_nested()  # read-only: anything a module might have written is undone
    try:
        ctx = execute_with_holdings(request, reader, registry, modes)
    finally:
        savepoint.rollback()
        if release:
            db.rollback()  # never leave a transaction open between days (tests keep theirs)
    return _day_from(session, ctx, account, scores, level, sector_of)


def model_only_candidates(
    scores_for_day: Mapping[int, StoredScore],
    buy_level: float,
    *,
    sector_of: Callable[[str], str | None] | None = None,
) -> list[Candidate]:
    """The Model-only group's picks for one session: every stored score at or above the buy level, best first (then
    stock id). `buy_level` is `replay_buy_level()`, the value the Brain's reader uses."""
    sector = sector_of or (lambda s: None)
    chosen = [s for s in scores_for_day.values() if s.score >= buy_level]
    return [
        Candidate(
            s.security_id,
            s.symbol,
            s.score,
            sector=sector(s.symbol),
            prediction_id=s.prediction_id,
            provenance=s.provenance,
        )
        for s in sorted(chosen, key=lambda s: (-s.score, s.security_id))
    ]


# --- a whole Brain-filtered portfolio ----------------------------------------------------------------


def run_brain_portfolio(
    db,
    spec: PortfolioSpec,
    sessions: Sequence[str],
    bars: Bars,
    scores: Mapping[str, Mapping[int, StoredScore]],
    modes: ModeHistory,
    rules: TradingRules | None = None,
    *,
    registry=None,
    cache: dict | None = None,
    module_modes: Mapping | None = None,
    universe: Mapping[str, Sequence[str]] | None = None,
    buy_level: float | None = None,
    sector_of: Callable[[str], str | None] | None = None,
    model: Any = None,
    release: bool = True,
) -> tuple[PortfolioLedger, list[BrainDay]]:
    """Step one Brain-filtered portfolio through `sessions`. After each session's close (from its start session to
    the last but one; the last close has no next open) the Brain is run on the portfolio as it stands and its
    picks are bought at the next open in the governing market mode (`modes.modes`; absent = NO_NEW_TRADES).

    Pass the same `cache` to every portfolio of a run to share the account-independent modules. `universe` maps a
    session to its declared stock list (default: the replay reader's snapshot)."""
    if module_modes is None:
        from swing_trade_ml.brain import service

        module_modes = service.load_modes(db)
    rules = rules or TradingRules.brain_plan()
    level = replay_buy_level() if buy_level is None else float(buy_level)
    if registry is None:
        registry = cached_registry({} if cache is None else cache, modes=module_modes)
    stepper = PortfolioStepper(spec, sessions, bars, rules)
    account = LedgerAccount(stepper)
    days: list[BrainDay] = []
    pending: Sequence[Candidate] = ()
    if universe is not None:
        missing = [s for s in sessions[spec.start_offset : -1] if s not in universe]
        if missing:
            raise LedgerInputError(f"no declared stock list for sessions {missing}")
    for index, session in enumerate(sessions):
        if index <= spec.start_offset:
            # no decision precedes the first session: it buys nothing and runs as NO_NEW_TRADES (never an
            # unsourced NORMAL; the store records its source as unknown)
            stepper.step((), "", MODE_NO_NEW_TRADES)
        else:
            decided_on = sessions[index - 1]
            stepper.step(pending, decided_on, modes.modes.get(decided_on, MODE_NO_NEW_TRADES))
        pending = ()
        if index < spec.start_offset or index == len(sessions) - 1:
            continue
        day = brain_day(
            db,
            session,
            account,
            scores.get(session, {}),
            registry=registry,
            modes=module_modes,
            universe=None if universe is None else universe[session],
            buy_level=level,
            sector_of=sector_of,
            model=model,
            release=release,
        )
        day = replace(
            day, governing_mode=modes.modes.get(session), mode_source=modes.sources.get(session, "unknown")
        )
        days.append(day)
        pending = day.picks()
    return stepper.ledger(), days


def mode_disagreement(days: Sequence[BrainDay]) -> dict[str, int]:
    """Days the replayed Brain's banner agreed / disagreed with the governing mode, and days with no known mode."""
    out = {"agree": 0, "disagree": 0, "unknown": 0}
    for d in days:
        if d.governing_mode is None:
            out["unknown"] += 1
        else:
            out["agree" if d.governing_mode == d.banner else "disagree"] += 1
    return out
