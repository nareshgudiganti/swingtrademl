# ruff: noqa: E501  (long plain-English docstrings)
"""Run the research simulation from STORED data and persist it (#321, #379): the one caller of the simulation store.

    python -m swing_trade_ml.simulation.runner --run-key 5d-2026-12 --from 2026-12-01 --to 2026-12-31 \
        --model NAME[@VERSION] --momentum-universe FILE_OR_SYMBOLS [--dry-run]

`run_and_persist` does, in order:
  1. picks the trade rule by version (default "hz-rules-v1/5D", the approved 5D paper rule; "/" and ":" both work).
     A research version (10D, 15D) is refused unless the caller says `allow_research=True`;
  2. reads the STORED horizon records of those sessions through `services/horizon_records` (the product reader for a
     product rule: a research-only record never reaches 5D), first revision only, via `source.py`. The run NAMES its
     model(s) (`models`, no default): records of other models are ignored, and if more than one record is left for a
     stock and session the run is refused (`source.AmbiguousRecordsError`), never resolved by picking one;
  3. reads the stored daily candles for exactly the stocks those records name (matched by `security_id` through the
     identity read API, not by symbol alone), unless prices are passed in;
  4. runs the 99 compared + 1 validation portfolios (`cohorts.build_matrix`) through the ledger;
  5. writes them with `store.persist_run`, which is idempotent: a second call adds nothing, and a call with more
     sessions adds only the new days. A call whose past differs from what is stored is refused, and nothing is written.

What it does NOT do: place orders, send a message, run on a schedule, touch a user or an account, or commit (the
caller owns the transaction; the command line commits, or rolls back with --dry-run). Momentum's 33 portfolios trade on
the app's existing momentum rule (`simulation/momentum.py`: the 5 strongest 20-bar risers at each close) over Momentum's
own DECLARED universe (`momentum_universe`, required, no default, stored on the run row), each pick carrying its rule
reference in place of a horizon record; picks can instead be passed in.

Feature 5 (#284) policy runs (`run_brain_plan`): a dry run by default (computed in memory, nothing stored); with
`--store` the finished run is also written by `store.persist_run` (sim_* tables only, idempotent) and committed:

    python -m swing_trade_ml.simulation.runner --run-key f5-p1 --from 2026-11-02 --to 2026-11-27 \
        --model NAME@VERSION --policy brain-plan --universe FILE_OR_SYMBOLS [--portfolios N] [--setup setup-19] \
        [--report p1.json] [--store]

`--policy brain-plan` is the customer-facing Brain plan (P1, primary); `--policy hz-rules-v1/5D` the 5D research policy
(P3, secondary, its own run key). All three groups use the one `--universe` on every session, the named model's stored
predictions (`simulation/predictions.py`; a window not strictly after its training end is refused before any work),
next-open fills, costs and ladder limits. Momentum and Model-only get no market modes (listed as not applied); the
Brain group runs the real Brain per portfolio (`simulation/brain_group.py`) under the mode history. The JSON report
(`DryRunReport`) holds figures per group, blocks by cause, limitations, integrity, a repeat check and customer-table
row counts and checksums before and after. A stored run carries its policy, model, kind, limitations (including the
training-cutoff and input-availability check results), market-mode sources and provenance counts on its run row.

The command line is admin-only and refuses to run unless DATABASE_URL names a database ending in `_test`, or the
explicit flag --allow-non-test-database is given (to be passed by the owner, later). There is no job and no schedule.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from itertools import pairwise
from typing import Any

from swing_trade_ml.simulation import store as _store
from swing_trade_ml.simulation.cohorts import PortfolioSpec, build_matrix
from swing_trade_ml.simulation.identity import Policy
from swing_trade_ml.simulation.ledger import Bar, Candidate, run_cohort
from swing_trade_ml.simulation.rules import DEFINITIONS, RULE_BRAIN_PLAN, TradingRules
from swing_trade_ml.simulation.source import ModelRef, named_models

DEFAULT_RULE_VERSION = "hz-rules-v1/5D"


class RunnerError(ValueError):
    """The run cannot start as asked (unknown or research rule without permission, bad sessions, refused database)."""


@dataclass(frozen=True, slots=True)
class RunReport:
    run_id: int
    run_key: str
    rule_version: str
    first_session: str
    last_session: str
    session_count: int
    portfolios: int
    compared: int
    validation: int
    picks: dict[str, int]  # policy -> number of picks decided over the window
    fills: int
    blocks: int
    zero_trade_portfolios: int
    created: dict[str, int]
    existing: dict[str, int]
    models: tuple[str, ...] = ()
    notes: tuple[str, ...] = field(default_factory=tuple)
    momentum_declared: int = 0  # stocks the run declared for Momentum
    momentum_ranked: int = 0  # of those, the ones with stored prices that the rule ranked
    momentum_not_ranked: dict[int, str] = field(default_factory=dict)  # security id -> why it was not ranked

    @property
    def rows_created(self) -> int:
        return sum(self.created.values())

    def summary(self) -> str:
        made = ", ".join(f"{k}={v}" for k, v in sorted(self.created.items())) or "nothing new"
        lines = [
            f"run {self.run_key!r} ({self.rule_version}), {self.session_count} sessions {self.first_session} to {self.last_session}",
            f"models named: {', '.join(self.models)}",
            f"portfolios: {self.portfolios} ({self.compared} compared, {self.validation} validation); {self.zero_trade_portfolios} made no trade",
            f"momentum universe: {self.momentum_ranked} of {self.momentum_declared} declared stocks ranked",
            f"picks by policy: {self.picks}; fills: {self.fills}; blocked picks: {self.blocks}",
            f"rows created: {made}",
            *self.notes,
        ]
        return "\n".join(lines)


def declared_universe(ids: Sequence[int] | None) -> tuple[int, ...]:
    """The momentum universe as sorted, distinct permanent security ids. Missing, empty, repeated or non-integer ids are
    refused: the universe is part of the run spec and is never guessed."""
    if not ids:
        raise RunnerError("the run must declare Momentum's universe (security ids); there is no default")
    if any(not isinstance(i, int) or isinstance(i, bool) or i <= 0 for i in ids):
        raise RunnerError("the momentum universe must be positive integer security ids")
    if len(set(ids)) != len(ids):
        raise RunnerError("the momentum universe lists a stock twice")
    return tuple(sorted(ids))


def resolve_universe(db: Any, spec: str, on: date) -> tuple[int, ...]:
    """A universe given as a file (symbols separated by commas, spaces or lines; `#` starts a comment) or as a comma list
    of symbols, resolved to security ids on `on` through the identity service. An unknown or ambiguous symbol, or two
    symbols of one stock, refuses the run: nothing is guessed."""
    from pathlib import Path

    from swing_trade_ml.simulation import source

    path = Path(spec)
    text = path.read_text(encoding="utf-8") if path.is_file() else spec
    symbols = [
        token for line in text.splitlines() for token in line.split("#", 1)[0].replace(",", " ").split()
    ]
    if not symbols:
        raise RunnerError("the momentum universe names no symbol")
    if len({s.upper() for s in symbols}) != len(symbols):
        raise RunnerError("the momentum universe lists a symbol twice")
    try:
        resolved = source.security_ids_for(db, symbols, on)
    except source.UnknownStockError as exc:
        raise RunnerError(f"momentum universe refused: {exc}") from exc
    return declared_universe(list(resolved.values()))


def rules_for(rule_version: str, *, allow_research: bool = False) -> TradingRules:
    """The trade rule of a version such as "hz-rules-v1/5D" (or "hz-rules-v1:5D"). Unknown versions and research
    versions without permission are refused."""
    name = rule_version.strip().replace("/", ":")
    if name == "brain-plan":
        name = RULE_BRAIN_PLAN
    if name not in DEFINITIONS:
        raise RunnerError(f"unknown rule version {rule_version!r}; known: {', '.join(sorted(DEFINITIONS))}")
    if name == RULE_BRAIN_PLAN:
        rules = TradingRules.brain_plan()
    else:
        rules = TradingRules.for_horizon(int(DEFINITIONS[name][4].rstrip("D")))
    if rules.research_only and not allow_research:
        raise RunnerError(f"{rules.version} is research-only; pass allow_research=True to run it on purpose")
    return rules


def _check_sessions(sessions: Sequence[str]) -> list[date]:
    from swing_trade_ml.core.market_session import is_trading_day

    if not sessions:
        raise RunnerError("no sessions given")
    try:
        days = [date.fromisoformat(s) for s in sessions]
    except ValueError as exc:
        raise RunnerError("sessions must be ISO dates (YYYY-MM-DD)") from exc
    if any(b <= a for a, b in pairwise(days)):
        raise RunnerError("sessions must be in strictly increasing order")
    if not all(is_trading_day(d) for d in days):
        raise RunnerError("every session must be an NSE trading day")
    return days


def trading_sessions(start: date, end: date) -> list[str]:
    """The NSE trading days from `start` to `end`, inclusive, as ISO dates."""
    from swing_trade_ml.core.market_session import is_trading_day

    out, day = [], start
    while day <= end:
        if is_trading_day(day):
            out.append(day.isoformat())
        day += timedelta(days=1)
    return out


def run_and_persist(
    db: Any,
    *,
    run_key: str,
    sessions: Sequence[str],
    models: Sequence[ModelRef | str],
    momentum_universe: Sequence[int],
    rule_version: str = DEFAULT_RULE_VERSION,
    allow_research: bool = False,
    bars: Mapping[int, Mapping[str, Bar]] | None = None,
    momentum: Mapping[str, Sequence[Candidate]] | None = None,
    sectors: Mapping[int, str] | None = None,
    specs: Sequence[PortfolioSpec] | None = None,
) -> RunReport:
    """Read stored records (and candles), run the cohort, persist it. See the module docstring. Does not commit.

    Momentum's picks come from the app's existing momentum rule over stored closes (`simulation.momentum`), ranking
    `momentum_universe`: the stocks Momentum is declared to rank, as permanent security ids. It has no default (it is
    never "whatever the models scored"), it is stored on the run row, and a replay with another universe is refused. If
    `momentum` picks are passed in, they are used as they are and the universe is only recorded."""
    from swing_trade_ml.simulation import momentum as momentum_rule
    from swing_trade_ml.simulation import source, store

    _check_sessions(sessions)
    rules = rules_for(rule_version, allow_research=allow_research)
    specs = tuple(specs) if specs is not None else build_matrix()
    universe = declared_universe(momentum_universe)
    ranked_count, not_ranked = 0, {}
    if momentum is None:
        closes = source.closes_from_candles(db, universe, sessions[0], sessions[-1])
        last_day = date.fromisoformat(sessions[-1])
        symbols = {sid: source.symbol_on(db, sid, last_day) or "" for sid in closes}
        ranked_result = momentum_rule.momentum_result(closes, sessions, symbols=symbols, universe=universe)
        momentum, ranked_count, not_ranked = (
            ranked_result.decisions,
            len(ranked_result.ranked),
            dict(ranked_result.not_ranked),
        )
    else:
        # Picks passed in must carry a reference of their own. Only the momentum rule's own picks (made just above) may
        # carry the rule's reference, so a caller cannot dress a list up as the app's momentum rule.
        official = momentum_rule.rule_ref()
        for picks in momentum.values():
            for pick in picks:
                if not pick.rule_ref or not pick.rule_ref.strip() or pick.rule_ref == official:
                    raise RunnerError(
                        f"a pick passed in must carry its own rule reference, and not {official!r}, which only the "
                        "app's momentum rule may use"
                    )
    decisions = source.decisions_by_policy(
        db, rules, models=models, momentum=momentum, sectors=sectors, sessions=sessions
    )
    if bars is None:
        wanted = {
            c.security_id for by_session in decisions.values() for picks in by_session.values() for c in picks
        }
        bars = source.bars_from_candles(db, sorted(wanted), sessions)
    ledgers = run_cohort(specs, sessions, bars, decisions, rules)
    result = store.persist_run(
        db,
        run_key,
        ledgers,
        rules,
        momentum_universe=universe,
        momentum_not_ranked=not_ranked if ranked_count or not_ranked else None,
    )

    notes = []
    if ranked_count or not_ranked:
        reasons = ", ".join(sorted(set(not_ranked.values())))
        notes.append(
            f"momentum: {momentum_rule.rule_ref()} ranked {ranked_count} of {len(universe)} declared stocks "
            "(the app's existing momentum rule, closes up to each decision day only)"
            + (f"; {len(not_ranked)} not ranked: {reasons}" if not_ranked else "")
        )
    if not any(decisions[Policy.MOMENTUM].values()):
        notes.append(
            "momentum: the rule made no picks in these sessions (too little stored candle history, or no stocks); "
            "its portfolios are still stored"
        )
    if not decisions[Policy.MODEL_ONLY]:
        notes.append(f"no stored {rules.horizon_label} horizon records in these sessions: nothing was picked")
    return RunReport(
        run_id=result.run_id,
        run_key=run_key,
        rule_version=rules.version,
        first_session=sessions[0],
        last_session=sessions[-1],
        session_count=len(sessions),
        portfolios=len(ledgers),
        compared=sum(1 for s in specs if s.counts_in_comparison),
        validation=sum(1 for s in specs if not s.counts_in_comparison),
        picks={
            policy.value: sum(len(p) for p in by_session.values()) for policy, by_session in decisions.items()
        },
        fills=sum(ledger.fill_count for ledger in ledgers.values()),
        blocks=sum(ledger.block_count for ledger in ledgers.values()),
        zero_trade_portfolios=sum(1 for ledger in ledgers.values() if ledger.fill_count == 0),
        created=dict(result.created),
        existing=dict(result.existing),
        models=tuple(str(m) for m in named_models(models)),
        notes=tuple(notes),
        momentum_declared=len(universe),
        momentum_ranked=ranked_count,
        momentum_not_ranked=not_ranked,
    )


# ------------------------------------------------------------------- #284: brain-plan and 5D dry runs (in memory)

POLICY_CHOICES = ("brain-plan", "hz-rules-v1/5D", "hz-rules-v1:5D")  # P1 (primary) and P3 (secondary), spec 3
MODES_NOT_APPLIED = "not applied (does not use the Brain banner)"
MODES_APPLIED = "applied (recorded, else derived; unknown = no new trades)"
DIAGNOSTICS_ONLY = "Development database: diagnostics only."
REPLAY_LIMITATIONS: tuple[str, ...] = _store.REPLAY_LIMITATIONS  # spec section 9, recorded on every run
RUN_NOTES: tuple[str, ...] = (
    "Every Model-only and Brain-filtered pick cites the stored prediction it was decided from (id and provenance "
    "class); Momentum picks cite the rule and version that made them.",
    "Momentum and Model-only do not use the Brain banner: market mode is listed as not applied for them.",
)
# What the run does differently from live, for the customer-facing Brain plan (G1: the run states its exit policy).
BRAIN_PLAN_EXIT_FACTS: tuple[str, ...] = (
    "Half-out follows the strategy ExitPolicy default (ML_FIRST_TARGET_PCT), on at every account size, as live (the "
    "ladder's scale_out_enabled is display-only).",
    "The live time stop is 30 calendar days; this replay exits after 15 sessions, the Brain plan's holding period.",
)
_ISOLATED_TABLES = ("horizon_records", "positions", "orders", "signals", "ml_models")
_IN_MEMORY_ONLY = ("ledgers", "brain_days", "mode_sources", "momentum_not_ranked")
_MONEY_EPS = 1e-6


@dataclass(frozen=True)
class DryRunReport:
    """The in-memory result of `run_brain_plan`. `to_dict()` is JSON-serialisable; `ledgers` and `brain_days` stay
    in memory (they are what the figures were computed from) and are never written."""

    run_key: str
    policy_version: str
    config_version: str = ""
    research_only: bool = False
    model: dict[str, Any] = field(default_factory=dict)
    prediction_horizon_days: int | None = None
    holding_period_sessions: int | None = None
    window: dict[str, Any] = field(default_factory=dict)
    universe: list[int] = field(default_factory=list)
    leakage_check: dict[str, Any] = field(default_factory=dict)
    portfolios: dict[str, Any] = field(default_factory=dict)
    groups: dict[str, dict[str, Any]] = field(default_factory=dict)
    provenance_counts: dict[str, int] = field(default_factory=dict)
    sessions_without_scores: list[str] = field(default_factory=list)
    mode_source_counts: dict[str, int] = field(default_factory=dict)
    banner_disagreement: dict[str, int] = field(default_factory=dict)
    figures: dict[str, dict[str, Any]] = field(default_factory=dict)
    validation: dict[str, Any] = field(default_factory=dict)
    blocks_by_cause: dict[str, dict[str, Any]] = field(default_factory=dict)
    dropped_modules: dict[str, dict[str, Any]] = field(default_factory=dict)
    limitations: list[str] = field(default_factory=list)
    facts: list[str] = field(default_factory=list)
    integrity: dict[str, Any] = field(default_factory=dict)
    reproducibility: dict[str, Any] = field(default_factory=dict)
    isolation: dict[str, Any] = field(default_factory=dict)
    timings: dict[str, Any] = field(default_factory=dict)
    persisted: bool = False
    stored: dict[str, Any] = field(default_factory=dict)  # run id, rows created and found, when persisted
    label: str = "diagnostics"
    ledgers: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)
    brain_days: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)
    mode_sources: dict[str, str] = field(default_factory=dict, repr=False, compare=False)
    momentum_not_ranked: dict[int, str] = field(default_factory=dict, repr=False, compare=False)

    def to_dict(self) -> dict[str, Any]:
        from dataclasses import fields

        return {f.name: getattr(self, f.name) for f in fields(self) if f.name not in _IN_MEMORY_ONLY}

    def to_json(self) -> str:
        import json

        return json.dumps(self.to_dict(), indent=2, sort_keys=True)

    def summary(self) -> str:
        lines = [
            f"dry run {self.run_key!r} ({self.policy_version}), {self.window.get('sessions', 0)} sessions "
            f"{self.window.get('first_session')} to {self.window.get('last_session')}; label: {self.label}",
            f"model: {self.model.get('name')}:{self.model.get('version')} (predicts {self.prediction_horizon_days} "
            f"sessions; holding period {self.holding_period_sessions} sessions)",
            f"portfolios: {self.portfolios.get('total', 0)} ({self.portfolios.get('compared', 0)} compared, "
            f"{self.portfolios.get('validation', 0)} validation); universe: {len(self.universe)} stocks",
            f"market mode days: {self.mode_source_counts}; Brain banner vs governing mode: {self.banner_disagreement}",
            f"provenance: {self.provenance_counts}",
        ]
        for policy, figures in self.figures.items():
            lines.append(f"{policy}: {figures}")
        lines.append(f"blocks by cause: {self.blocks_by_cause}")
        lines.append(
            f"integrity ok: {self.integrity.get('ok')}; reproducible: {self.reproducibility.get('identical')}; "
            f"customer tables unchanged (row counts and checksums): {self.isolation.get('unchanged')}"
        )
        if self.persisted:
            lines.append(
                f"stored: run id {self.stored.get('run_id')}, rows created {self.stored.get('created')}"
            )
        lines.append(f"timings: {self.timings}")
        lines.extend(f"limitation: {text}" for text in self.limitations)
        return "\n".join(lines)


def write_report(report: DryRunReport, path: Any) -> None:
    from pathlib import Path

    Path(path).write_text(report.to_json() + "\n", encoding="utf-8")


def select_specs(
    specs: Sequence[PortfolioSpec], *, portfolios: int | None = None, setups: Sequence[str] | None = None
) -> tuple[PortfolioSpec, ...]:
    """A small subset of the matrix: the matched setups named in `setups` (default: every setup, in key order), cut to
    the first `portfolios` of them. Each chosen setup keeps all three groups; the validation portfolio is always kept.
    `portfolios` counts matched SETUPS (3 portfolios each), as the owner's "small subset first" idea asks."""
    from swing_trade_ml.simulation.cohorts import matched_groups

    groups = matched_groups(specs)
    if setups is not None:
        chosen = list(dict.fromkeys(setups))
        if not chosen:
            raise RunnerError("name at least one setup")
        unknown = [key for key in chosen if key not in groups]
        if unknown:
            raise RunnerError(f"unknown setup(s): {', '.join(unknown)}")
    else:
        chosen = sorted(groups)
    if portfolios is not None:
        if not 1 <= portfolios <= len(chosen):
            raise RunnerError(f"--portfolios must be from 1 to {len(chosen)} matched setups")
        chosen = chosen[:portfolios]
    keep = set(chosen)
    return tuple(s for s in specs if not s.counts_in_comparison or s.setup_key in keep)


def combine_figures(reports: Sequence[DryRunReport]) -> dict[str, dict[str, Any]]:
    """The per-policy figures of one run. Several reports are only combined when they share one rule version (and one
    model); a P1 report next to a P3 report raises `MixedRuleVersions`, never a blended number."""
    from swing_trade_ml.simulation.rules import require_one_version

    if not reports:
        raise RunnerError("no report to combine")
    require_one_version({r.policy_version for r in reports})
    if len({(r.model.get("id"), r.run_key) for r in reports}) != 1:
        raise RunnerError("figures of different runs or models are never combined")
    return reports[0].figures


def table_fingerprints(db: Any, tables: Sequence[str] = _ISOLATED_TABLES) -> dict[str, dict[str, Any]]:
    """Per table: its row count and a checksum of every row (md5 over each row's text, in id order). A row changed in
    place keeps the count but changes the checksum (spec criterion 10). Read-only; meant for the test or local copy."""
    from sqlalchemy import text

    out: dict[str, dict[str, Any]] = {}
    for t in tables:
        count, checksum = db.execute(
            text(f"select count(*), md5(coalesce(string_agg(md5(x::text), '' order by x.id), '')) from {t} x")
        ).one()
        out[t] = {"count": int(count), "checksum": checksum}
    return out


def _universe_sha(ids: Sequence[int]) -> str:
    import hashlib

    return hashlib.sha256(",".join(str(i) for i in sorted(ids)).encode()).hexdigest()


def _block_cause(reason: str) -> tuple[str, str]:
    """(cause, label) of a ledger block reason. The cause is the store's own (`store.block_cause`, what is stored on
    the row; the report names the account bucket "account_rules"); the label is the Brain's word, M07's rule or the
    account rule."""
    cause = _store.block_cause(reason)
    if cause == _store.CAUSE_ACCOUNT_RULE:
        return "account_rules", reason.split(":")[0].strip()
    inner = reason[len("held_back: ") :]
    parts = inner.split(":")
    label = parts[1] if inner.startswith(cause + ":") and len(parts) > 1 else parts[0]
    return cause, label.strip()


def _blocks(ledgers: Sequence[Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"brain_word": 0, "risk_gate": 0, "account_rules": {}}
    labels: dict[str, dict[str, int]] = {"brain_word": {}, "risk_gate": {}}
    for ledger in ledgers:
        for record in ledger.records:
            for block in record.blocks:
                cause, label = _block_cause(block.reason)
                if cause == "account_rules":
                    out[cause][label] = out[cause].get(label, 0) + 1
                else:
                    out[cause] += 1
                    labels[cause][label] = labels[cause].get(label, 0) + 1
    out["by_label"] = labels
    return out


def _integrity(ledgers: Mapping[str, Any]) -> dict[str, Any]:
    days = mismatches = negative = cash_flow = 0
    for ledger in ledgers.values():
        cash = float(ledger.spec.balance_inr)
        for record in ledger.records:
            days += 1
            held = sum(p.value for p in record.positions)
            if abs(record.cash + held - record.equity) > _MONEY_EPS * max(1.0, abs(record.equity)):
                mismatches += 1
            if record.cash < -_MONEY_EPS:
                negative += 1
            cash += sum(e.proceeds for e in record.exits) - sum(f.cost for f in record.fills)
        if abs(cash - ledger.final_cash) > _MONEY_EPS * max(1.0, abs(cash)):
            cash_flow += 1
    return {
        "portfolio_days": days,
        "equity_mismatches": mismatches,
        "negative_cash": negative,
        "cash_flow_mismatches": cash_flow,
        "ok": not (mismatches or negative or cash_flow),
    }


def _dry_run(
    db: Any,
    *,
    run_key: str,
    sessions: Sequence[str],
    rules: TradingRules,
    info: Any,
    universe: tuple[int, ...],
    specs: Sequence[PortfolioSpec],
    module_modes: Mapping | None,
    derive_modes: bool,
    buy_level: float | None,
    release: bool,
) -> DryRunReport:
    """One whole in-memory run (see `run_brain_plan`). Reads only."""
    import time
    from collections import Counter

    from swing_trade_ml.simulation import brain_group as bg
    from swing_trade_ml.simulation import modes as modes_mod
    from swing_trade_ml.simulation import momentum as momentum_rule
    from swing_trade_ml.simulation import predictions, source
    from swing_trade_ml.simulation.ledger import compare_by_policy, run_portfolio
    from swing_trade_ml.simulation.rules import config_version_of

    started = time.perf_counter()
    groups_s: dict[str, float] = {p.value: 0.0 for p in Policy}
    clock = time.perf_counter()
    scores = predictions.read_scores(db, info, sessions, universe)
    scores_s = time.perf_counter() - clock
    clock = time.perf_counter()
    history = modes_mod.modes_for_sessions(db, sessions, derive=derive_modes)
    modes_s = time.perf_counter() - clock
    level = bg.replay_buy_level() if buy_level is None else float(buy_level)
    if module_modes is None:
        from swing_trade_ml.brain import service

        module_modes = service.load_modes(db)

    # One declared universe per session, for every group. The Brain names stocks by symbol, read on that day.
    symbols_on: dict[str, dict[int, str]] = {}
    for s in sessions:
        day = date.fromisoformat(s)
        symbols_on[s] = {sid: sym for sid in universe if (sym := source.symbol_on(db, sid, day))}
    brain_universe = {s: tuple(sorted(by_id.values())) for s, by_id in symbols_on.items()}
    sector_of = bg._sector_bucket
    last_symbols = symbols_on[sessions[-1]]

    def on_decision_day(session, picks):
        """Each momentum pick named by its symbol on the DECISION session (as Model-only and the Brain name it), and
        bucketed into that symbol's sector, so the sector cap treats one stock alike in every group."""
        from dataclasses import replace

        out = []
        for c in picks:
            symbol = symbols_on.get(session, {}).get(c.security_id) or c.symbol
            out.append(replace(c, symbol=symbol, sector=sector_of(symbol) if symbol else None))
        return out

    bars = source.bars_from_candles(db, universe, sessions)
    closes = source.closes_from_candles(db, universe, sessions[0], sessions[-1])
    ranked = momentum_rule.momentum_result(closes, sessions, symbols=last_symbols, universe=universe)
    momentum_decisions = {s: on_decision_day(s, p) for s, p in ranked.decisions.items()}
    model_decisions = {
        s: bg.model_only_candidates(scores.get(s, {}), level, sector_of=sector_of) for s in sessions
    }

    ledgers: dict[str, Any] = {}
    brain_days: dict[str, list] = {}
    cache: dict = {}
    registry = bg.cached_registry(cache, modes=module_modes)
    brain_portfolio_days = 0
    for spec in specs:
        clock = time.perf_counter()
        if spec.policy is Policy.BRAIN_FILTERED:
            ledger, days = bg.run_brain_portfolio(
                db,
                spec,
                sessions,
                bars,
                scores,
                history,
                rules,
                registry=registry,
                module_modes=module_modes,
                universe=brain_universe,
                buy_level=level,
                sector_of=sector_of,
                model=info,
                release=release,
            )
            brain_days[spec.persona_key] = days
            brain_portfolio_days += len(days)
        else:
            picks = momentum_decisions if spec.policy is Policy.MOMENTUM else model_decisions
            ledger = run_portfolio(spec, sessions, bars, picks, rules, market_modes=None)
        ledgers[spec.persona_key] = ledger
        group = "validation" if not spec.counts_in_comparison else spec.policy.value
        groups_s[group] = groups_s.get(group, 0.0) + time.perf_counter() - clock

    compared = {k: v for k, v in ledgers.items() if v.spec.counts_in_comparison}
    validation = [v for v in ledgers.values() if not v.spec.counts_in_comparison]
    figures = {p.value: dict(f) for p, f in compare_by_policy(ledgers).items()}
    for policy, fig in figures.items():
        fig.update(_drawdown_figures([v for v in compared.values() if v.spec.policy.value == policy]))

    disagreement = {"agree": 0, "disagree": 0, "unknown": 0}
    dropped: dict[str, dict[str, Any]] = {}
    for key, days in brain_days.items():
        if ledgers[key].spec.counts_in_comparison:
            for k, v in bg.mode_disagreement(days).items():
                disagreement[k] += v
        for day in days:
            for module_id, why in day.dropped.items():
                entry = dropped.setdefault(module_id, {"portfolio_days": 0, "reasons": []})
                entry["portfolio_days"] += 1
                if why not in entry["reasons"]:
                    entry["reasons"].append(why)
    for entry in dropped.values():
        entry["reasons"] = sorted(entry["reasons"])[:5]

    def group_info(policy: Policy, used: Sequence[int], picks: int) -> dict[str, Any]:
        return {
            "market_modes": MODES_APPLIED if policy is Policy.BRAIN_FILTERED else MODES_NOT_APPLIED,
            "universe_size": len(used),
            "universe_sha256": _universe_sha(used),
            "portfolios": sum(1 for s in specs if s.policy is policy and s.counts_in_comparison),
            "picks": picks,
        }

    brain_ids = sorted({sid for by_id in symbols_on.values() for sid in by_id})
    groups = {
        Policy.MOMENTUM.value: {
            **group_info(Policy.MOMENTUM, universe, sum(len(p) for p in momentum_decisions.values())),
            "ranked": len(ranked.ranked),
            "not_ranked": {str(k): v for k, v in sorted(ranked.not_ranked.items())},
        },
        Policy.MODEL_ONLY.value: group_info(
            Policy.MODEL_ONLY, universe, sum(len(p) for p in model_decisions.values())
        ),
        Policy.BRAIN_FILTERED.value: group_info(
            Policy.BRAIN_FILTERED,
            brain_ids,
            sum(len(d.approved) for k, days in brain_days.items() if k in compared for d in days),
        ),
    }

    not_applied: dict[str, set[str]] = {}
    for ledger in ledgers.values():
        group = ledger.spec.policy.value if ledger.spec.counts_in_comparison else "validation"
        for text in ledger.not_applied:
            not_applied.setdefault(text, set()).add(group)
    missing_scores = [s for s in sessions if not scores.get(s)]
    limitations = [
        *REPLAY_LIMITATIONS,
        bg.NO_BUDGET_LIMITATION,
        *history.limitations(),
        *RUN_NOTES,
        # spec 4.7: the checks made before the replay, stored with the run
        f"Training-cutoff check: passed. {info.name}:{info.version} was trained until {info.train_end}; the first "
        f"session {sessions[0]} is strictly after it.",
        "Prediction timestamps: each score is the named model's stored prediction for its IST session "
        "(predictions.ts); a creation time is never inferred, so every score keeps its provenance class.",
        f"Input availability: the named model has stored scores on {len(sessions) - len(missing_scores)} of "
        f"{len(sessions)} sessions"
        + (
            f"; none on {', '.join(missing_scores[:10])}{' and more' if len(missing_scores) > 10 else ''} "
            "(Model-only and the Brain had nothing to act on there)."
            if missing_scores
            else "."
        ),
    ]
    limitations += [
        f"Not applied ({', '.join(sorted(who))}): {text}" for text, who in sorted(not_applied.items())
    ]
    if len(brain_ids) != len(universe):
        limitations.append(
            f"{len(universe) - len(brain_ids)} declared stock(s) had no symbol on any session and were left out of "
            "the Brain's list"
        )
    for module_id, entry in sorted(dropped.items()):
        limitations.append(
            f"{module_id} answered with its fallback on {entry['portfolio_days']} portfolio-day(s): "
            + "; ".join(entry["reasons"])
        )
    facts = list(BRAIN_PLAN_EXIT_FACTS) if rules.version.startswith("brain-plan") else []
    if rules.version.startswith("brain-plan") and info.prediction_horizon_days != rules.horizon_sessions:
        facts.append(
            f"The live Brain applies its {rules.horizon_sessions}-day plan to a {info.prediction_horizon_days}-session "
            "model score; the simulation reproduces that mismatch and does not fix it."
        )
    total_s = time.perf_counter() - started
    validation_info: dict[str, Any] = {}
    if validation:
        (v,) = validation
        days = brain_days.get(v.spec.persona_key, [])
        validation_info = {
            "persona_key": v.spec.persona_key,
            "setup_key": v.spec.setup_key,
            "policy": v.spec.policy.value,
            "counts_in_comparison": False,
            "fills": v.fill_count,
            "exits": v.exit_count,
            "blocked": v.block_count,
            "final_equity": v.final_equity,
            "max_drawdown": ledger_max_drawdown(v),
            "banner_disagreement": bg.mode_disagreement(days),
            "blocks_by_cause": _blocks([v]),
        }
    return DryRunReport(
        run_key=run_key,
        policy_version=rules.version,
        config_version=config_version_of(rules.version),
        research_only=rules.research_only,
        model={
            "id": info.id,
            "name": info.name,
            "version": info.version,
            "role": info.role,
            "prediction_horizon_days": info.prediction_horizon_days,
            "train_end": info.train_end.isoformat() if info.train_end else None,
        },
        prediction_horizon_days=info.prediction_horizon_days,
        holding_period_sessions=rules.horizon_sessions,
        window={"first_session": sessions[0], "last_session": sessions[-1], "sessions": len(sessions)},
        universe=list(universe),
        leakage_check={
            "passed": True,
            "train_end": info.train_end.isoformat(),
            "first_session": sessions[0],
            "rule": "the first session must be strictly after the model's training end",
        },
        portfolios={
            "total": len(ledgers),
            "compared": len(compared),
            "validation": len(validation),
            "setups": sorted({s.setup_key for s in specs if s.counts_in_comparison}),
        },
        groups=groups,
        provenance_counts=dict(
            sorted(Counter(sc.provenance for by in scores.values() for sc in by.values()).items())
        ),
        sessions_without_scores=missing_scores,
        mode_source_counts=history.counts(),
        banner_disagreement=disagreement,
        figures=figures,
        validation=validation_info,
        blocks_by_cause={
            p.value: _blocks([v for v in compared.values() if v.spec.policy is p]) for p in Policy
        },
        dropped_modules=dropped,
        limitations=limitations,
        facts=facts,
        integrity=_integrity(ledgers),
        timings={
            "groups_s": {k: round(v, 3) for k, v in groups_s.items()},
            "scores_s": round(scores_s, 3),
            "modes_s": round(modes_s, 3),
            "brain_portfolio_days": brain_portfolio_days,
            "brain_s_per_portfolio_day": round(
                (groups_s[Policy.BRAIN_FILTERED.value] + groups_s.get("validation", 0.0))
                / brain_portfolio_days,
                3,
            )
            if brain_portfolio_days
            else None,
            "total_s": round(total_s, 3),
        },
        ledgers=ledgers,
        brain_days=brain_days,
        mode_sources=dict(history.sources),
        momentum_not_ranked=dict(ranked.not_ranked),
    )


def ledger_max_drawdown(ledger: Any) -> float:
    """The worst peak-to-trough fall of one portfolio's daily closing equity, as a fraction >= 0 (the starting
    balance is the first peak). Same rule as the Paper Trading Observatory's `paper_observatory.max_drawdown`."""
    peak, worst = float(ledger.spec.balance_inr), 0.0
    for record in ledger.records:
        peak = max(peak, record.equity)
        if peak > 0:
            worst = max(worst, (peak - record.equity) / peak)
    return worst


def _drawdown_figures(ledgers: Sequence[Any]) -> dict[str, Any]:
    """Max drawdown of each compared portfolio of one group (persona key -> fraction), and the group's worst and
    median. The validation portfolio is never passed in."""
    from statistics import median

    by_portfolio = {
        ledger.spec.persona_key: ledger_max_drawdown(ledger)
        for ledger in sorted(ledgers, key=lambda x: x.spec.persona_key)
    }
    values = list(by_portfolio.values())
    return {
        "max_drawdown_worst": max(values) if values else None,
        "max_drawdown_median": median(values) if values else None,
        "max_drawdown_by_portfolio": by_portfolio,
    }


_MAX_DIFFERENCES = 20


def report_differences(a: Any, b: Any, path: str = "", out: list[str] | None = None) -> list[str]:
    """The paths (for example "figures.momentum.mean_return" or "dropped_modules.M12") where two reports' compared
    data differ, at most `_MAX_DIFFERENCES` of them; empty when they are identical."""
    out = [] if out is None else out
    if len(out) >= _MAX_DIFFERENCES:
        return out
    if isinstance(a, DryRunReport) and isinstance(b, DryRunReport):
        return report_differences(_without_timings(a), _without_timings(b), path, out)
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) | set(b), key=str):
            sub = f"{path}.{key}" if path else str(key)
            if key not in a or key not in b:
                out.append(f"{sub} (only in the {'first' if key in a else 'repeat'} run)")
            else:
                report_differences(a[key], b[key], sub, out)
            if len(out) >= _MAX_DIFFERENCES:
                break
        return out
    if isinstance(a, list | tuple) and isinstance(b, list | tuple):
        if len(a) != len(b):
            out.append(f"{path or '<report>'} (length {len(a)} vs {len(b)})")
            return out
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            report_differences(x, y, f"{path}[{i}]", out)
            if len(out) >= _MAX_DIFFERENCES:
                break
        return out
    if a != b:
        out.append(path or "<report>")
    return out


def _without_timings(report: DryRunReport) -> dict[str, Any]:
    data = report.to_dict()
    data.pop("timings", None)
    data.pop("reproducibility", None)
    data.pop("isolation", None)
    return data


def run_brain_plan(
    db: Any,
    *,
    run_key: str,
    start: date,
    end: date,
    model: ModelRef | str,
    universe: Sequence[int],
    rule_version: str = "brain-plan",
    portfolios: int | None = None,
    setups: Sequence[str] | None = None,
    specs: Sequence[PortfolioSpec] | None = None,
    module_modes: Mapping | None = None,
    derive_modes: bool = True,
    buy_level: float | None = None,
    check_reproducible: bool = True,
    report_path: Any = None,
    release: bool = True,
    dry_run: bool = True,
) -> DryRunReport:
    """The customer-facing Brain policy run (P1, "brain-plan") or the 5D research run (P3, "hz-rules-v1/5D") over the
    100-portfolio matrix (or a small subset: `portfolios` matched setups and/or named `setups`; the validation
    portfolio, setup-19 on the Brain path, is always run and never compared).

    All three groups share one declared `universe` (security ids) on every session, the same rule version, the same
    named model's stored scores (Model-only and Brain), next-open fills, costs and ladder limits. Momentum and
    Model-only get no market modes (listed as not applied); the Brain group is governed by the mode history.

    Order: the rule and the model are resolved and the training-leak check runs BEFORE any other read; then customer
    table row counts and checksums are taken, the run is computed, (by default) computed again from scratch to prove
    it repeats, (with `dry_run=False`) stored, and the counts and checksums are taken again.

    `dry_run=True` (the default) writes nothing. `dry_run=False` writes the run with `store.persist_run` under
    `run_key`, with its `RunMeta` (policy version, holding period, kind "historical", the model, its prediction
    horizon, the limitations including the training-cutoff and input-availability results, the market-mode sources,
    the provenance counts) and the Brain days. It is idempotent (storing it again adds nothing) and does NOT commit:
    the caller owns the transaction (the command line commits with --store). Which database may be used is the
    command line's check (`check_database`). With `report_path` the JSON report is written there."""
    from swing_trade_ml.simulation import predictions

    if not run_key or not run_key.strip():
        raise RunnerError("a run key is required")
    if end < start:
        raise RunnerError("the window ends before it starts")
    sessions = trading_sessions(start, end)
    if len(sessions) < 2:
        raise RunnerError(
            "the window needs at least two trading sessions (decide at a close, buy at the next open)"
        )
    _check_sessions(sessions)
    rules = rules_for(rule_version)
    ref = model if isinstance(model, ModelRef) else parse_model(str(model))
    info = predictions.resolve_model(db, ref)
    predictions.check_cutoff(info, date.fromisoformat(sessions[0]))  # refuse before any work
    ids = declared_universe(list(universe))
    chosen = select_specs(
        tuple(specs) if specs is not None else build_matrix(), portfolios=portfolios, setups=setups
    )

    before = table_fingerprints(db)
    kw = {
        "run_key": run_key,
        "sessions": sessions,
        "rules": rules,
        "info": info,
        "universe": ids,
        "specs": chosen,
        "module_modes": module_modes,
        "derive_modes": derive_modes,
        "buy_level": buy_level,
        "release": release,
    }
    report = _dry_run(db, **kw)
    reproducibility: dict[str, Any] = {"checked": False, "identical": None}
    if check_reproducible:
        import time

        clock = time.perf_counter()
        again = _dry_run(db, **kw)
        identical = _without_timings(again) == _without_timings(report)
        reproducibility = {
            "checked": True,
            "identical": identical,
            # where the repeat differed (empty when identical), so a mismatch can be traced to its figure or field
            "differences": [] if identical else report_differences(report, again),
            "repeat_s": round(time.perf_counter() - clock, 3),
        }
    from dataclasses import replace

    stored: dict[str, Any] = {}
    if not dry_run:
        meta = _store.RunMeta(
            policy_version=rules.version,
            holding_period_sessions=rules.horizon_sessions,
            run_kind="historical",
            model=info,
            prediction_horizon_days=info.prediction_horizon_days,
            limitations=(*report.limitations, *report.facts),
            mode_sources=report.mode_sources,
            provenance_counts=report.provenance_counts,
        )
        result = _store.persist_run(
            db,
            run_key,
            report.ledgers,
            rules,
            momentum_universe=ids,
            momentum_not_ranked=report.momentum_not_ranked,
            meta=meta,
            brain_days=report.brain_days,
        )
        stored = {"run_id": result.run_id, "created": dict(result.created), "existing": dict(result.existing)}
    after = table_fingerprints(db)
    report = replace(
        report,
        persisted=not dry_run,
        stored=stored,
        reproducibility=reproducibility,
        isolation={
            "tables": list(_ISOLATED_TABLES),
            "before": before,
            "after": after,
            "unchanged": before == after,
        },
    )
    if report_path is not None:
        write_report(report, report_path)
    return report


# ------------------------------------------------------------------------------------------- admin command line


def check_database(url: str | None, *, allow: bool = False) -> None:
    """Refuse a database whose name does not end in `_test`, unless the explicit allow flag is given."""
    from sqlalchemy.engine import make_url

    if allow:
        return
    try:
        name = make_url(url or "").database or ""
    except Exception as exc:  # a malformed URL is a refusal, whatever it raised
        raise RunnerError("DATABASE_URL could not be read; refusing to run") from exc
    if not name.endswith("_test"):
        raise RunnerError(
            f"refusing to run: the database name {name!r} does not end in '_test' "
            "(the owner can pass --allow-non-test-database later)"
        )
    # A *_test name on a remote host is not enough: use the repo's guard (local host, test database).
    from swing_trade_ml.core.db_guard import assert_local_test_database

    try:
        assert_local_test_database(url or "")
    except RuntimeError as exc:  # the guard's refusal; its message never echoes the URL
        raise RunnerError(f"refusing to run: {exc}") from None


def parse_model(text: str) -> ModelRef:
    """`NAME` or `NAME@VERSION` from the command line."""
    name, _, version = text.partition("@")
    if not name.strip():
        raise RunnerError("a model name must not be blank")
    return ModelRef(name.strip(), version.strip() or None)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m swing_trade_ml.simulation.runner",
        description="Admin only: run the 99+1 research simulation from stored horizon records and store it.",
    )
    parser.add_argument("--run-key", required=True, help="the name of this run (up to 64 characters)")
    parser.add_argument(
        "--from", dest="start", required=True, type=date.fromisoformat, help="first session (YYYY-MM-DD)"
    )
    parser.add_argument(
        "--to", dest="end", required=True, type=date.fromisoformat, help="last session (YYYY-MM-DD)"
    )
    parser.add_argument(
        "--model",
        dest="models",
        action="append",
        required=True,
        help="a model whose records decide the picks, NAME or NAME@VERSION; repeat for several. There is no default",
    )
    parser.add_argument(
        "--momentum-universe",
        help="the stocks Momentum ranks: a file of symbols, or a comma list; resolved on the first session, an unknown "
        "symbol refuses the run. There is no default",
    )
    parser.add_argument(
        "--rule", default=DEFAULT_RULE_VERSION, help=f"rule version (default {DEFAULT_RULE_VERSION})"
    )
    parser.add_argument("--allow-research", action="store_true", help="allow a research-only rule (10D, 15D)")
    parser.add_argument(
        "--dry-run", action="store_true", help="run and report, then roll back: nothing is kept"
    )
    parser.add_argument(
        "--policy",
        choices=POLICY_CHOICES,
        help="run a Feature 5 policy (brain-plan = the customer-facing Brain plan, hz-rules-v1/5D = the 5D research "
        "policy) with one declared --universe for all three groups; nothing is stored unless --store is given",
    )
    parser.add_argument(
        "--universe",
        help="with --policy: the one stock list every group uses, a file of symbols or a comma list (required)",
    )
    parser.add_argument(
        "--portfolios",
        type=int,
        help="with --policy: run only the first N matched setups (3 portfolios each) plus the validation portfolio",
    )
    parser.add_argument(
        "--setup",
        dest="setups",
        action="append",
        help="with --policy: run only this matched setup (repeat for several), e.g. setup-19",
    )
    parser.add_argument("--report", help="with --policy: write the JSON report to this path")
    parser.add_argument(
        "--no-repeat-check",
        action="store_true",
        help="with --policy: skip computing the run a second time to prove it repeats (halves the run time)",
    )
    parser.add_argument(
        "--store",
        action="store_true",
        help="with --policy: also store the finished run in the sim_* tables and commit (default: a dry run, nothing "
        "kept). The database rule still applies: *_test only, unless --allow-non-test-database",
    )
    parser.add_argument(
        "--allow-non-test-database",
        action="store_true",
        help="run against a database that is not named *_test (owner only, later)",
    )
    return parser


def main(argv: Sequence[str] | None = None, *, database_url: str | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.policy is not None:
        if not args.universe:
            parser.error("--policy needs --universe (one declared stock list for all three groups)")
        if len(args.models) != 1:
            parser.error("--policy runs exactly one named --model")
    elif not args.momentum_universe:
        parser.error("--momentum-universe is required")
    if args.store and args.policy is None:
        parser.error("--store goes with --policy (the older runs store unless --dry-run is given)")
    url = database_url or os.environ.get("DATABASE_URL")
    if url is None:
        from swing_trade_ml.core.config import settings

        url = settings.DATABASE_URL
    try:
        check_database(url, allow=args.allow_non_test_database)
        models = [parse_model(text) for text in args.models]
        if args.end < args.start:
            raise RunnerError("--to is before --from")
        sessions = trading_sessions(args.start, args.end)
        from swing_trade_ml.db.session import SessionLocal

        db = SessionLocal()
        if args.policy is not None:
            return _main_policy(db, args, models[0], sessions)
        try:
            universe = resolve_universe(
                db, args.momentum_universe, date.fromisoformat(sessions[0]) if sessions else args.start
            )
            report = run_and_persist(
                db,
                run_key=args.run_key,
                sessions=sessions,
                models=models,
                momentum_universe=universe,
                rule_version=args.rule,
                allow_research=args.allow_research,
            )
            if args.dry_run:
                db.rollback()
            else:
                db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()
    except (RunnerError, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    print(report.summary())
    print("dry run: nothing was kept" if args.dry_run else "stored")
    return 0


def _main_policy(db: Any, args: argparse.Namespace, model: ModelRef, sessions: Sequence[str]) -> int:
    """`--policy`: a dry run (rolled back, nothing kept), or with `--store` a stored run that is committed. The session
    is always closed; any failure rolls back."""
    kept = False
    try:
        if not sessions:
            raise RunnerError("no trading session between --from and --to")
        universe = resolve_universe(db, args.universe, date.fromisoformat(sessions[0]))
        report = run_brain_plan(
            db,
            run_key=args.run_key,
            start=args.start,
            end=args.end,
            model=model,
            universe=universe,
            rule_version=args.policy,
            portfolios=args.portfolios,
            setups=args.setups,
            report_path=args.report,
            check_reproducible=not args.no_repeat_check,
            dry_run=not args.store,
        )
        if args.store:
            # Keep nothing unless the run left the customer tables untouched and its ledgers add up: a write the
            # isolation check caught must be rolled back with the sim rows, never committed (caution first).
            if not (report.isolation.get("unchanged") and report.integrity.get("ok")):
                print("refused: isolation or integrity check failed; nothing was stored", file=sys.stderr)
                return 2
            db.commit()
            kept = True
    except (RunnerError, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    finally:
        if not kept:
            db.rollback()
        db.close()
    print(report.summary())
    done = "stored and committed" if kept else "dry run: nothing was stored"
    print(done + (f"; report written to {args.report}" if args.report else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
