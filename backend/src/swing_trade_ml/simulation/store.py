# ruff: noqa: E501  (long plain-English docstrings)
"""Persist a finished simulation run (#321, #379) into the `sim_*` tables, idempotently, and read it back.

`persist_run` takes the ledgers `ledger.run_cohort` made and writes them under one `run_key`. The promises:

- IDEMPOTENT: writing the same run again changes nothing and duplicates nothing (one run per `run_key`, one portfolio
  per persona, one row per portfolio-session, one fill per portfolio-session-stock). It reports how many rows were
  created and how many already existed.
- NEVER REWRITES: a replay whose values differ from what is stored (a different fill, cash, rule version, set of
  not-applied rules) raises `ReplayMismatchError` and writes nothing at all (the whole call is one savepoint). History is
  never edited to match a new run; start a new `run_key` instead.
- CASH CANNOT BE NEGATIVE: checked here and by the database. Float noise below zero (within the ledger's own
  tolerance) is stored as 0.0; anything larger refuses the write.
- ONE RULE VERSION PER RUN: ledgers of another rule version are refused (`rules.MixedRuleVersions`).
- THE VALIDATION PORTFOLIO is stored with `counts_in_comparison = false` and is left out of every figure
  `performance_by_policy` returns (the same promise as `ledger.compare_by_policy`).
- BLOCKED PICKS and NOT-APPLIED RULES are stored in full, with their reasons.
- TRACEABLE: every fill, exit and block carries `security_id`, policy and rule version, and what it was decided from.
  Momentum, which has no record, carries the `rule_ref` (rule name and version) that made the pick (required).
  Model-only and Brain-filtered rows cite EXACTLY ONE source, chosen by what the row cites, not by the rule version:
  the `horizon_record_id` it was read from (checked against the horizon records service), or the stored PREDICTION
  (`prediction_id`, #284) with its provenance class. Neither may carry a rule reference. Under the Brain plan
  (`brain-plan:v1`) rows must cite a prediction (`source.py` already refuses horizon records there); under the 5D
  research rule (`hz-rules-v1:5D`) both kinds are stored, so the Feature 5 run R can be kept next to the older
  record-sourced runs. The database checks the same rule. `trace_fills` joins them back to the stock and the record,
  prediction or rule.
- PROVENANCE (#284 G10): a run may carry `RunMeta`, its policy version, prediction horizon, holding period, the named
  model (id, name, version, role, training end), its kind (historical or forward), its limitations, its market-mode
  sources and its provenance counts. Each day row records where its market mode came from, each block its cause
  (`brain_word`, `risk_gate`, `account_rule`), and each Brain-filtered portfolio-session the replayed Brain's day
  (`sim_brain_days`). All of it is covered by the same idempotency and replay-mismatch rules. Every new row gets the
  database's creation time; rows stored before that column existed keep NULL (never invented).

Synthetic data only: nothing here has a user or account, sends a message or places an order. Importing this module loads
no database code; everything database-related is imported when a function is called. It does NOT commit: the caller
owns the transaction.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from swing_trade_ml.simulation.identity import Policy
from swing_trade_ml.simulation.ledger import CASH_TOLERANCE, PortfolioLedger
from swing_trade_ml.simulation.modes import SOURCES as MODE_SOURCES
from swing_trade_ml.simulation.predictions import PROVENANCE
from swing_trade_ml.simulation.rules import (
    MODE_NO_NEW_TRADES,
    RULE_BRAIN_PLAN,
    TradingRules,
    config_version_of,
    require_one_version,
)

SCHEMA_VERSION = 1


class StoreError(ValueError):
    """The run cannot be stored as given (negative cash, two validation portfolios, a mixed rule version, ...)."""


class ReplayMismatchError(StoreError):
    """A row already stored under this key has different values. Nothing was written."""


RUN_KINDS = ("historical", "forward")
# Spec section 9: the replay limitations recorded on every Feature 5 run. The one copy: the runner records it, and the
# Paper Trading Observatory shows it for runs stored before runs carried their own list.
REPLAY_LIMITATIONS: tuple[str, ...] = (
    "M04 situation recognition is absent on derived market-mode days (a derived NORMAL may have been DEFENSIVE live).",
    "Regime deployable ceiling (services/deployable.py) is not simulated.",
    "The Brain's reserved slot and per-strategy slot share are not simulated.",
    "Historical watchlist membership is not available; today's list is used (survivor bias).",
    "Data corrected after a day is read as corrected.",
    "Shadow modules (M05, M06, M12 in production) use their fallbacks, as live.",
    "Liquidity, cap tier and avoid-list inputs: applied only where point-in-time data exists, otherwise listed as not applied.",
    "Development database: diagnostics only.",
)
CAUSE_BRAIN_WORD = "brain_word"
CAUSE_RISK_GATE = "risk_gate"
CAUSE_ACCOUNT_RULE = "account_rule"
_HELD_BACK = (
    "held_back: "  # the ledger's prefix for a pick the policy held back (ledger.PortfolioStepper._gate)
)


@dataclass(frozen=True, slots=True)
class RunMeta:
    """What made the run, stored on its `sim_runs` row (#284 G10, spec 4.1). Optional: a run stored without it keeps
    these columns empty, and a replay must then also come without it (and the other way round).

    - `policy_version`: the policy the run obeys (for example "brain-plan:v1" or "hz-rules-v1:5D"), at most 32 chars.
    - `holding_period_sessions`: must equal the rule's `horizon_sessions`.
    - `run_kind`: "historical" (replayed days; no row may be `forward_paper`) or "forward" (decided on the day; every
      row that carries a provenance class must be `forward_paper`).
    - `model`: the named model, a `predictions.ModelInfo` (id, name, version, role, prediction_horizon_days,
      train_end). Required when any row cites a prediction.
    - `prediction_horizon_days`: the model's prediction horizon; taken from `model` when not given, and must agree.
    - `limitations`: plain-English replay limitations (spec section 9), stored in order.
    - `mode_sources`: decision session (ISO) -> recorded | derived | unknown, exactly `modes.ModeHistory.sources`.
      Each day row gets the source of the mode that governed its buys (the previous session's, as the ledger uses
      it; a portfolio's first day, which follows no decision, is 'unknown'); the run row gets the counts. A day whose
      buys ran under NORMAL or DEFENSIVE without a recorded or derived source is refused (spec criterion 7).
    - `provenance_counts`: provenance class -> number of decisions of the run's model in that class. Every class a
      stored row carries must be counted here.

    The identity fields must match exactly on a replay. `limitations`, `mode_sources` and `provenance_counts` must match
    too, except on a replay that carries the run on past its stored last session, which replaces them."""

    policy_version: str
    holding_period_sessions: int
    run_kind: str
    model: Any = None
    prediction_horizon_days: int | None = None
    limitations: tuple[str, ...] = ()
    mode_sources: Mapping[str, str] | None = None
    provenance_counts: Mapping[str, int] | None = None

    @property
    def horizon_days(self) -> int | None:
        if self.prediction_horizon_days is not None:
            return int(self.prediction_horizon_days)
        return None if self.model is None else int(self.model.prediction_horizon_days)

    def mode_source_counts(self) -> dict[str, int] | None:
        if self.mode_sources is None:
            return None
        values = list(self.mode_sources.values())
        return {source: values.count(source) for source in MODE_SOURCES}

    def identity(self) -> tuple:
        m = self.model
        return (
            self.policy_version,
            self.horizon_days,
            int(self.holding_period_sessions),
            None if m is None else int(m.id),
            None if m is None else m.name,
            None if m is None else m.version,
            None if m is None else m.role,
            None if m is None else m.train_end,
            self.run_kind,
        )

    def summaries(self) -> tuple:
        return (
            list(self.limitations),
            self.mode_source_counts(),
            None
            if self.provenance_counts is None
            else {k: int(v) for k, v in self.provenance_counts.items()},
        )


def block_cause(reason: str) -> str:
    """Who held a pick back, from the ledger's block reason: the Brain's word (`held_back: brain_word: ...`, or a
    horizon record's `held_back: brain check: WATCH`), M07's risk gate (`held_back: risk_gate: ...`), or else the
    simulated account's own rules (no free slot, daily limit, market mode, cash, sector cap, ...)."""
    if reason.startswith(_HELD_BACK):
        rest = reason[len(_HELD_BACK) :]
        return CAUSE_RISK_GATE if rest.startswith(f"{CAUSE_RISK_GATE}:") else CAUSE_BRAIN_WORD
    return CAUSE_ACCOUNT_RULE


def day_mode_sources(ledger: PortfolioLedger, mode_sources: Mapping[str, str] | None) -> dict[str, str]:
    """session ISO -> the source of the mode that governed that session's buys, for one portfolio. The mode that
    governs a session's buys was decided at the previous session's close. A record with no market mode (a group that
    does not use the Brain banner) has no source (''). A portfolio's first record follows no decision, so nothing
    governs it: its source is 'unknown' (the ledger runs that day as NO_NEW_TRADES), never an unsourced NORMAL."""
    out: dict[str, str] = {}
    previous = None
    for record in ledger.records:
        if mode_sources is None or not record.market_mode:
            out[record.session] = ""
        elif previous is None:
            out[record.session] = "unknown"
        else:
            out[record.session] = mode_sources.get(previous, "unknown")
        previous = record.session
    return out


@dataclass(slots=True)
class StoreResult:
    run_id: int
    created: dict[str, int] = field(default_factory=dict)
    existing: dict[str, int] = field(default_factory=dict)

    def _count(self, bucket: dict[str, int], table: str) -> None:
        bucket[table] = bucket.get(table, 0) + 1

    def made(self, table: str) -> None:
        self._count(self.created, table)

    def found(self, table: str) -> None:
        self._count(self.existing, table)

    @property
    def total_created(self) -> int:
        return sum(self.created.values())


def _clean_cash(value: float, where: str) -> float:
    if value >= 0:
        return float(value)
    if value >= -CASH_TOLERANCE:
        return 0.0  # float noise only
    raise StoreError(f"{where}: cash is negative ({value})")


def _validate(
    run_key: str,
    ledgers: Mapping[str, PortfolioLedger],
    rules: TradingRules,
    meta: RunMeta | None = None,
    brain_days: Mapping[str, Sequence[Any]] | None = None,
) -> None:
    if not run_key or len(run_key) > 64:
        raise StoreError("run_key must be 1 to 64 characters")
    if not ledgers:
        raise StoreError("no ledgers to store")
    require_one_version({rules.version, *(ledger.rule_version for ledger in ledgers.values())})
    for key, ledger in ledgers.items():
        if key != ledger.spec.persona_key:
            raise StoreError(f"ledger key {key!r} is not its persona {ledger.spec.persona_key!r}")
        require_one_version({rules.version, *(record.rule_version for record in ledger.records)})
    if sum(1 for ledger in ledgers.values() if not ledger.spec.counts_in_comparison) > 1:
        raise StoreError("a run holds at most one validation portfolio")
    for ledger in ledgers.values():
        for record in ledger.records:
            _clean_cash(record.cash, f"{ledger.spec.persona_key} {record.session}")
            for item in (*record.fills, *record.exits, *record.blocks, *record.positions):
                if not isinstance(item.security_id, int) or isinstance(item.security_id, bool):
                    raise StoreError(f"{ledger.spec.persona_key} {record.session}: a row has no security_id")
            for item in (*record.fills, *record.exits, *record.blocks):
                where = f"{ledger.spec.persona_key} {record.session}: a {ledger.spec.policy.value} row for security {item.security_id}"
                _validate_trace(item, ledger.spec.policy, rules, where)
    _validate_meta(ledgers, rules, meta)
    _validate_brain_days(ledgers, brain_days)


def _validate_trace(item: Any, policy: Policy, rules: TradingRules, where: str) -> None:
    """Where one fill, exit or block traces to, judged by what the row cites. Momentum: the rule and version that
    made the pick. Every other policy: exactly one of its horizon record or its stored prediction (with a provenance
    class), never a rule reference. Under the Brain plan the source must be a prediction."""
    prediction_id = item.prediction_id
    provenance = item.provenance
    if provenance is not None and provenance not in PROVENANCE:
        raise StoreError(f"{where} has an unknown provenance class {provenance!r}; known: {PROVENANCE}")
    if policy is Policy.MOMENTUM:
        # momentum has no horizon record: it is traced to the rule and version that made the pick
        if not item.rule_ref or len(item.rule_ref) > 64:
            raise StoreError(f"{where} has no rule reference, so it could not be traced")
        if prediction_id is not None:
            raise StoreError(f"{where} cites a prediction, which momentum rows never do")
        return
    if item.rule_ref is not None:
        raise StoreError(f"{where} carries a rule reference, which only momentum rows may have")
    cites_record, cites_prediction = item.record_id is not None, prediction_id is not None
    if cites_record and cites_prediction:
        raise StoreError(f"{where} cites both a horizon record and a prediction; exactly one is allowed")
    if not cites_record and not cites_prediction:
        raise StoreError(
            f"{where} cites neither a horizon record nor a stored prediction, so it could not be traced"
        )
    if cites_prediction:
        if isinstance(prediction_id, bool) or not isinstance(prediction_id, int):
            raise StoreError(f"{where} cites a prediction id that is not a whole number ({prediction_id!r})")
        if provenance is None:
            raise StoreError(f"{where} cites prediction {prediction_id} without its provenance class")
        return
    if provenance is not None:
        raise StoreError(f"{where} carries a provenance class but cites no stored prediction")
    if rules.version == RULE_BRAIN_PLAN:
        raise StoreError(
            f"{where} cites a horizon record; under {RULE_BRAIN_PLAN} rows cite the stored prediction they were "
            "decided from"
        )


def _row_items(ledgers: Mapping[str, PortfolioLedger]):
    for ledger in ledgers.values():
        for record in ledger.records:
            yield from (*record.fills, *record.exits, *record.blocks)


def _validate_meta(ledgers: Mapping[str, PortfolioLedger], rules: TradingRules, meta: RunMeta | None) -> None:
    classes = {item.provenance for item in _row_items(ledgers) if item.provenance is not None}
    cites_prediction = any(item.prediction_id is not None for item in _row_items(ledgers))
    if meta is None:
        if cites_prediction or classes:
            raise StoreError(
                "rows cite stored predictions or provenance classes but the run has no RunMeta naming its model"
            )
        return
    if not meta.policy_version or len(meta.policy_version) > 32:
        raise StoreError("RunMeta.policy_version must be 1 to 32 characters")
    if meta.run_kind not in RUN_KINDS:
        raise StoreError(f"RunMeta.run_kind must be one of {RUN_KINDS}, not {meta.run_kind!r}")
    if int(meta.holding_period_sessions) != rules.horizon_sessions:
        raise StoreError(
            f"RunMeta.holding_period_sessions {meta.holding_period_sessions} is not the rule's "
            f"{rules.horizon_sessions} sessions ({rules.version})"
        )
    model = meta.model
    if model is not None:
        if not model.name or len(model.name) > 128 or not model.version or len(model.version) > 32:
            raise StoreError("the run's model needs a name (at most 128 chars) and a version (at most 32)")
        if model.role is not None and len(model.role) > 8:
            raise StoreError(f"the run's model role {model.role!r} is longer than 8 characters")
        if (
            meta.prediction_horizon_days is not None
            and int(meta.prediction_horizon_days) != model.prediction_horizon_days
        ):
            raise StoreError(
                f"RunMeta.prediction_horizon_days {meta.prediction_horizon_days} is not the model's "
                f"{model.prediction_horizon_days}"
            )
    elif cites_prediction:
        raise StoreError("rows cite stored predictions but RunMeta names no model")
    if meta.run_kind == "historical" and "forward_paper" in classes:
        raise StoreError(
            "a historical run cannot hold forward_paper rows; forward results are a separate run"
        )
    # `reconstructed` is a day processed after its own date (a late day), labelled as such.
    other = classes - {"forward_paper", "reconstructed"}
    if meta.run_kind == "forward" and other:
        raise StoreError(
            f"a forward run holds only forward_paper rows or late (reconstructed) ones, found {sorted(other)}"
        )
    if any(not isinstance(text_, str) or not text_ for text_ in meta.limitations):
        raise StoreError("every limitation must be a non-empty sentence")
    if meta.mode_sources is not None:
        bad = {v for v in meta.mode_sources.values() if v not in MODE_SOURCES}
        if bad:
            raise StoreError(f"unknown market-mode sources {sorted(bad)}; known: {MODE_SOURCES}")
        for ledger in ledgers.values():
            sources = day_mode_sources(ledger, meta.mode_sources)
            for record in ledger.records:
                source_ = sources[record.session]
                if record.market_mode not in ("", MODE_NO_NEW_TRADES) and source_ not in (
                    "recorded",
                    "derived",
                ):
                    raise StoreError(
                        f"{ledger.spec.persona_key} {record.session}: bought under {record.market_mode} with an "
                        f"{source_} market mode; only a recorded or derived mode may allow buys"
                    )
    if meta.provenance_counts is not None:
        counts = dict(meta.provenance_counts)
        if set(counts) - set(PROVENANCE) or any(
            not isinstance(v, int) or isinstance(v, bool) or v < 0 for v in counts.values()
        ):
            raise StoreError(f"provenance_counts needs known classes {PROVENANCE} and counts of 0 or more")
        uncounted = sorted(c for c in classes if counts.get(c, 0) <= 0)
        if uncounted:
            raise StoreError(f"rows carry provenance classes the run does not count: {uncounted}")
    elif classes:
        raise StoreError("rows carry provenance classes but RunMeta.provenance_counts is missing")


def _validate_brain_days(
    ledgers: Mapping[str, PortfolioLedger], brain_days: Mapping[str, Sequence[Any]] | None
) -> None:
    for key, days in (brain_days or {}).items():
        ledger = ledgers.get(key)
        if ledger is None:
            raise StoreError(f"Brain days for {key!r}, which is not a portfolio of this call")
        if ledger.spec.policy is not Policy.BRAIN_FILTERED:
            raise StoreError(f"Brain days for {key}, a {ledger.spec.policy.value} portfolio")
        sessions = {r.session for r in ledger.records}
        seen: set[str] = set()
        for day in days:
            if day.session not in sessions or day.session in seen:
                raise StoreError(
                    f"{key}: Brain day {day.session} is not a stored session of it, or is given twice"
                )
            seen.add(day.session)
            if not day.banner or len(day.banner) > 24:
                raise StoreError(f"{key} {day.session}: the Brain day's banner must be 1 to 24 characters")
            if (day.mode_source or "") not in (*MODE_SOURCES, ""):
                raise StoreError(f"{key} {day.session}: unknown market-mode source {day.mode_source!r}")


def _check_records(db: Any, ledgers: Mapping[str, PortfolioLedger], rules: TradingRules) -> None:
    """Every row that names a horizon record must name one that exists, belongs to the same stock and is of this rule's
    horizon and kind. Read through the horizon records service. Refuses the whole run, before anything is written."""
    from swing_trade_ml.simulation import source

    horizon = int(rules.horizon_label.rstrip("D"))
    config_version = config_version_of(rules.version)
    items = [
        (ledger.spec.persona_key, record.session, item)
        for ledger in ledgers.values()
        for record in ledger.records
        for item in (*record.fills, *record.exits, *record.blocks)
        if item.record_id is not None
    ]
    records = source.records_by_id(db, [item.security_id for _, _, item in items])
    for who, session, item in items:
        row = records.get(item.record_id)
        problem = None
        if row is None:
            problem = "does not exist for this stock"
        elif row.security_id != item.security_id:
            problem = f"belongs to security {row.security_id}"
        elif row.horizon_days != horizon:
            problem = f"is a {row.horizon_days}D record, this run is {horizon}D"
        elif row.research_only != rules.research_only or row.research_config_version != config_version:
            problem = "was made under another research configuration"
        if problem:
            raise StoreError(
                f"{who} {session}: horizon record {item.record_id} for security {item.security_id} {problem}"
            )


def _same(stored: tuple, new: tuple, what: str) -> None:
    if stored != new:
        raise ReplayMismatchError(f"{what} is already stored with other values: stored {stored}, new {new}")


def universe_fingerprint(ids: Sequence[int] | None) -> tuple[str | None, str | None]:
    """(the sorted ids as JSON text, its sha256), or (None, None) when no universe is declared."""
    import hashlib
    import json

    if ids is None:
        return None, None
    text = json.dumps(sorted(int(i) for i in ids), separators=(",", ":"))
    return text, hashlib.sha256(text.encode("utf-8")).hexdigest()


def persist_run(
    db: Any,
    run_key: str,
    ledgers: Mapping[str, PortfolioLedger],
    rules: TradingRules,
    *,
    momentum_universe: Sequence[int] | None = None,
    momentum_not_ranked: Mapping[int, str] | None = None,
    meta: RunMeta | None = None,
    brain_days: Mapping[str, Sequence[Any]] | None = None,
    partial_brain_days: bool = False,
) -> StoreResult:
    """Write the run (and everything under it) that is not stored yet; check what is. See the module docstring.

    `meta` (`RunMeta`) is the run's policy, model, kind, limitations, market-mode sources and provenance counts.
    `brain_days` maps a Brain-filtered persona key to its `brain_group.BrainDay`s (from `run_brain_portfolio`); each is
    stored once per portfolio and session in `sim_brain_days`, and a replay must give the same days.

    `momentum_universe` (the security ids Momentum ranks) is stored on the run row with its sha256 so the run can be
    reproduced; a replay under another universe is refused like any other difference. `momentum_not_ranked` names the
    declared stocks that were not ranked and why; each is stored once per run (`sim_not_ranked`), and a replay that gives
    another set is refused."""
    from sqlalchemy import select

    from swing_trade_ml.db.models.simulation import (
        SimBlock,
        SimBrainDay,
        SimDay,
        SimExit,
        SimFill,
        SimMark,
        SimNotApplied,
        SimPortfolio,
        SimRun,
    )

    _validate(run_key, ledgers, rules, meta, brain_days)
    _check_records(db, ledgers, rules)
    horizon = int(rules.horizon_label.rstrip("D"))
    config_version = config_version_of(rules.version)
    dates = sorted({date.fromisoformat(r.session) for ledger in ledgers.values() for r in ledger.records})
    first, last = (dates[0], dates[-1]) if dates else (None, None)
    policy_of = {key: ledger.spec.policy.value for key, ledger in ledgers.items()}
    out = StoreResult(run_id=0)

    with db.begin_nested():
        run = db.scalar(select(SimRun).where(SimRun.run_key == run_key))
        universe_text, universe_sha = universe_fingerprint(momentum_universe)
        wanted = (SCHEMA_VERSION, rules.version, config_version, rules.research_only, horizon, universe_sha)
        meta_identity = meta.identity() if meta is not None else (None,) * len(_META_COLUMNS)
        meta_summaries = meta.summaries() if meta is not None else (None, None, None)
        if run is None:
            run = SimRun(
                run_key=run_key,
                schema_version=SCHEMA_VERSION,
                rule_version=rules.version,
                research_config_version=config_version,
                research_only=rules.research_only,
                horizon_days=horizon,
                momentum_universe=universe_text,
                momentum_universe_sha256=universe_sha,
                synthetic=True,
                first_session=first,
                last_session=last,
            )
            _set_meta(run, meta_identity, meta_summaries)
            db.add(run)
            db.flush()
            out.made("sim_runs")
        else:
            _same(
                (
                    run.schema_version,
                    run.rule_version,
                    run.research_config_version,
                    run.research_only,
                    run.horizon_days,
                    run.momentum_universe_sha256,
                ),
                wanted,
                f"run {run_key!r}",
            )
            _same(_meta_identity_of(run), meta_identity, f"run {run_key!r} policy, model and kind")
            if first is not None and (run.first_session is None or first < run.first_session):
                raise ReplayMismatchError(
                    f"run {run_key!r} would start earlier than it did ({first} < {run.first_session})"
                )
            if last is not None and (run.last_session is None or last > run.last_session):
                run.last_session = last  # a replay that carries on past the stored end only extends it
                _set_meta(run, meta_identity, meta_summaries)  # and its summaries now cover the longer window
            else:
                _same(
                    (run.limitations, run.mode_source_counts, run.provenance_counts),
                    meta_summaries,
                    f"run {run_key!r} limitations, market-mode sources and provenance counts",
                )
            out.found("sim_runs")
        out.run_id = run.id
        if momentum_not_ranked is not None:
            _store_not_ranked(db, run, momentum_not_ranked, out)

        stored_portfolios = {
            p.persona_key: p for p in db.scalars(select(SimPortfolio).where(SimPortfolio.run_id == run.id))
        }
        for key, ledger in ledgers.items():
            spec = ledger.spec
            values = (
                spec.setup_key,
                spec.policy.value,
                int(spec.balance_inr),
                int(spec.start_offset),
                bool(spec.counts_in_comparison),
                ledger.rule_version,
                ledger.research_only,
            )
            portfolio = stored_portfolios.get(key)
            if portfolio is None:
                portfolio = SimPortfolio(
                    run_id=run.id,
                    persona_key=key,
                    setup_key=values[0],
                    policy=values[1],
                    balance_inr=values[2],
                    start_offset=values[3],
                    counts_in_comparison=values[4],
                    rule_version=values[5],
                    research_only=values[6],
                    synthetic=True,
                )
                db.add(portfolio)
                db.flush()
                out.made("sim_portfolios")
            else:
                _same(
                    (
                        portfolio.setup_key,
                        portfolio.policy,
                        portfolio.balance_inr,
                        portfolio.start_offset,
                        portfolio.counts_in_comparison,
                        portfolio.rule_version,
                        portfolio.research_only,
                    ),
                    values,
                    f"portfolio {key}",
                )
                out.found("sim_portfolios")
            _store_not_applied(db, portfolio, ledger, out, SimNotApplied)
            _store_records(
                db,
                portfolio,
                ledger,
                policy_of[key],
                out,
                (SimDay, SimFill, SimExit, SimBlock, SimMark),
                day_mode_sources(ledger, None if meta is None else meta.mode_sources),
            )
            if brain_days is not None and key in brain_days:
                _store_brain_days(
                    db, portfolio, key, brain_days[key], out, SimBrainDay, partial=partial_brain_days
                )
        db.flush()
    return out


_META_COLUMNS = (
    "policy_version",
    "prediction_horizon_days",
    "holding_period_sessions",
    "model_id",
    "model_name",
    "model_version",
    "model_role",
    "model_train_end",
    "run_kind",
)


def _meta_identity_of(run: Any) -> tuple:
    return tuple(getattr(run, column) for column in _META_COLUMNS)


def _set_meta(run: Any, identity: tuple, summaries: tuple) -> None:
    for column, value in zip(_META_COLUMNS, identity, strict=True):
        setattr(run, column, value)
    run.limitations, run.mode_source_counts, run.provenance_counts = summaries


def _json(value: Any) -> Any:
    """The value as the database gives it back (JSON round trip), so a replay compares like with like."""
    import json

    return json.loads(json.dumps(value, sort_keys=True))


def brain_day_row(day: Any) -> tuple[str, str, list, list, dict]:
    """(banner, mode source, approved, held back, dropped) of one `brain_group.BrainDay`, as stored."""
    pids = dict(day.prediction_ids or {})
    model_scores = dict(day.model_scores or {})
    approved = [
        {
            "security_id": c.security_id,
            "symbol": c.symbol,
            "order": c.score,  # M07's order key ((n - i) / n)
            "model_score": model_scores.get(c.security_id),
            "prediction_id": pids.get(c.security_id),
        }
        for c in day.approved
    ]
    held_back = [
        {
            "security_id": h.security_id,
            "symbol": h.symbol,
            "word": h.word,
            "cause": h.cause,
            "rule": h.rule,
            "reason": h.reason,
            "score": h.score,
            "prediction_id": pids.get(h.security_id) if h.security_id is not None else None,
        }
        for h in day.held_back
    ]
    return (
        day.banner,
        day.mode_source or "",
        _json(approved),
        _json(held_back),
        _json(dict(day.dropped or {})),
    )


def _store_brain_days(
    db: Any,
    portfolio: Any,
    key: str,
    days: Sequence[Any],
    out: StoreResult,
    model: Any,
    *,
    partial: bool = False,
) -> None:
    from sqlalchemy import select

    stored = {r.session_date: r for r in db.scalars(select(model).where(model.portfolio_id == portfolio.id))}
    seen = set()
    for day in days:
        session = date.fromisoformat(day.session)
        seen.add(session)
        new = brain_day_row(day)
        row = stored.get(session)
        if row is None:
            banner, source_, approved, held_back, dropped = new
            db.add(
                model(
                    portfolio_id=portfolio.id,
                    session_date=session,
                    banner=banner,
                    mode_source=source_,
                    approved=approved,
                    held_back=held_back,
                    dropped=dropped,
                )
            )
            out.made("sim_brain_days")
        else:
            _same(
                (row.banner, row.mode_source, row.approved, row.held_back, row.dropped),
                new,
                f"{key} {session} Brain day",
            )
            out.found("sim_brain_days")
    left_out = set(stored) - seen
    if left_out and not partial:  # a forward day passes only its new Brain day
        raise ReplayMismatchError(
            f"{key}: the replay leaves out {len(left_out)} stored Brain days (first: {sorted(left_out)[0]}); "
            "a replay must contain everything already stored"
        )


def _store_not_ranked(db: Any, run: Any, not_ranked: Mapping[int, str], out: StoreResult) -> None:
    from sqlalchemy import select

    from swing_trade_ml.db.models.simulation import SimNotRanked

    for security_id, reason in not_ranked.items():
        if (
            not isinstance(security_id, int)
            or isinstance(security_id, bool)
            or not reason
            or len(reason) > 255
        ):
            raise StoreError(
                f"a not-ranked stock needs a security id and a reason (got {security_id!r}, {reason!r})"
            )
    stored = {
        r.security_id: r.reason for r in db.scalars(select(SimNotRanked).where(SimNotRanked.run_id == run.id))
    }
    if stored and stored != dict(not_ranked):
        raise ReplayMismatchError(
            f"run {run.run_key!r}: the declared stocks that were not ranked differ from those stored "
            f"(stored {sorted(stored)}, now {sorted(not_ranked)})"
        )
    for security_id, reason in sorted(not_ranked.items()):
        if security_id in stored:
            out.found("sim_not_ranked")
        else:
            db.add(SimNotRanked(run_id=run.id, security_id=security_id, reason=reason))
            out.made("sim_not_ranked")


def _store_not_applied(
    db: Any, portfolio: Any, ledger: PortfolioLedger, out: StoreResult, model: Any
) -> None:
    from sqlalchemy import select

    have = set(db.scalars(select(model.rule_text).where(model.portfolio_id == portfolio.id)))
    want = set(ledger.not_applied)
    if have and have != want:
        raise ReplayMismatchError(
            f"portfolio {ledger.spec.persona_key}: the not-applied rules differ from those stored"
        )
    for text_ in sorted(want - have):
        db.add(model(portfolio_id=portfolio.id, rule_text=text_))
        out.made("sim_not_applied")
    for _ in have & want:
        out.found("sim_not_applied")


def _store_records(
    db: Any,
    portfolio: Any,
    ledger: PortfolioLedger,
    policy: str,
    out: StoreResult,
    models: tuple,
    mode_source_of: Mapping[str, str] | None = None,
) -> None:
    from sqlalchemy import select

    day_m, fill_m, exit_m, block_m, mark_m = models
    pid = portfolio.id
    days = {r.session_date: r for r in db.scalars(select(day_m).where(day_m.portfolio_id == pid))}
    fills = {
        (r.session_date, r.security_id): r
        for r in db.scalars(select(fill_m).where(fill_m.portfolio_id == pid))
    }
    exits = {
        (r.session_date, r.security_id, r.reason): r
        for r in db.scalars(select(exit_m).where(exit_m.portfolio_id == pid))
    }
    blocks = {
        (r.session_date, r.seq): r for r in db.scalars(select(block_m).where(block_m.portfolio_id == pid))
    }
    marks = {
        (r.session_date, r.security_id): r
        for r in db.scalars(select(mark_m).where(mark_m.portfolio_id == pid))
    }
    who = ledger.spec.persona_key
    seen: dict[str, set] = {name: set() for name in ("days", "fills", "exits", "blocks", "marks")}

    for record in ledger.records:
        day = date.fromisoformat(record.session)
        cash = _clean_cash(record.cash, f"{who} {record.session}")
        mode_source = (mode_source_of or {}).get(record.session, "")
        new_day = (
            cash,
            float(record.equity),
            bool(record.halted),
            record.market_mode,
            record.rule_version,
            record.research_only,
            mode_source,
        )
        seen["days"].add(day)
        row = days.get(day)
        if row is None:
            db.add(
                day_m(
                    portfolio_id=pid,
                    session_date=day,
                    cash=cash,
                    equity=float(record.equity),
                    halted=bool(record.halted),
                    market_mode=record.market_mode,
                    rule_version=record.rule_version,
                    research_only=record.research_only,
                    market_mode_source=mode_source,
                )
            )
            out.made("sim_days")
        else:
            _same(
                (
                    row.cash,
                    row.equity,
                    row.halted,
                    row.market_mode,
                    row.rule_version,
                    row.research_only,
                    row.market_mode_source,
                ),
                new_day,
                f"{who} {day} day",
            )
            out.found("sim_days")

        for f in record.fills:
            new = (
                f.symbol,
                f.record_id,
                f.rule_ref,
                policy,
                record.rule_version,
                f.qty,
                f.price,
                f.charges,
                f.cost,
                f.prediction_id,
                f.provenance,
            )
            seen["fills"].add((day, f.security_id))
            row = fills.get((day, f.security_id))
            if row is None:
                db.add(
                    fill_m(
                        portfolio_id=pid,
                        session_date=day,
                        security_id=f.security_id,
                        symbol=f.symbol,
                        horizon_record_id=f.record_id,
                        rule_ref=f.rule_ref,
                        policy=policy,
                        rule_version=record.rule_version,
                        qty=f.qty,
                        price=f.price,
                        charges=f.charges,
                        cost=f.cost,
                        prediction_id=f.prediction_id,
                        provenance=f.provenance,
                    )
                )
                out.made("sim_fills")
            else:
                stored = (
                    row.symbol,
                    row.horizon_record_id,
                    row.rule_ref,
                    row.policy,
                    row.rule_version,
                    row.qty,
                    row.price,
                    row.charges,
                    row.cost,
                    row.prediction_id,
                    row.provenance,
                )
                _same(stored, new, f"{who} {day} fill of security {f.security_id}")
                out.found("sim_fills")

        for x in record.exits:
            new = (
                x.symbol,
                x.record_id,
                x.rule_ref,
                policy,
                record.rule_version,
                x.qty,
                x.price,
                x.proceeds,
                x.stale,
                x.prediction_id,
                x.provenance,
            )
            seen["exits"].add((day, x.security_id, x.reason))
            row = exits.get((day, x.security_id, x.reason))
            if row is None:
                db.add(
                    exit_m(
                        portfolio_id=pid,
                        session_date=day,
                        security_id=x.security_id,
                        symbol=x.symbol,
                        horizon_record_id=x.record_id,
                        rule_ref=x.rule_ref,
                        policy=policy,
                        rule_version=record.rule_version,
                        reason=x.reason,
                        qty=x.qty,
                        price=x.price,
                        proceeds=x.proceeds,
                        stale=x.stale,
                        prediction_id=x.prediction_id,
                        provenance=x.provenance,
                    )
                )
                out.made("sim_exits")
            else:
                stored = (
                    row.symbol,
                    row.horizon_record_id,
                    row.rule_ref,
                    row.policy,
                    row.rule_version,
                    row.qty,
                    row.price,
                    row.proceeds,
                    row.stale,
                    row.prediction_id,
                    row.provenance,
                )
                _same(stored, new, f"{who} {day} {x.reason} exit of security {x.security_id}")
                out.found("sim_exits")

        for seq, b in enumerate(record.blocks):
            cause = block_cause(b.reason)
            new = (
                b.security_id,
                b.symbol,
                b.record_id,
                b.rule_ref,
                policy,
                record.rule_version,
                b.reason,
                b.prediction_id,
                b.provenance,
                cause,
            )
            seen["blocks"].add((day, seq))
            row = blocks.get((day, seq))
            if row is None:
                db.add(
                    block_m(
                        portfolio_id=pid,
                        session_date=day,
                        seq=seq,
                        security_id=b.security_id,
                        symbol=b.symbol,
                        horizon_record_id=b.record_id,
                        rule_ref=b.rule_ref,
                        policy=policy,
                        rule_version=record.rule_version,
                        reason=b.reason,
                        prediction_id=b.prediction_id,
                        provenance=b.provenance,
                        cause=cause,
                    )
                )
                out.made("sim_blocks")
            else:
                stored = (
                    row.security_id,
                    row.symbol,
                    row.horizon_record_id,
                    row.rule_ref,
                    row.policy,
                    row.rule_version,
                    row.reason,
                    row.prediction_id,
                    row.provenance,
                    # a block stored before causes were recorded keeps '' (never rewritten); it matches any cause
                    row.cause or cause,
                )
                _same(stored, new, f"{who} {day} blocked pick #{seq}")
                out.found("sim_blocks")

        for m in record.positions:
            new = (m.symbol, m.qty, m.mark, m.value, m.half_done, m.stale)
            seen["marks"].add((day, m.security_id))
            row = marks.get((day, m.security_id))
            if row is None:
                db.add(
                    mark_m(
                        portfolio_id=pid,
                        session_date=day,
                        security_id=m.security_id,
                        symbol=m.symbol,
                        qty=m.qty,
                        mark=m.mark,
                        value=m.value,
                        half_done=m.half_done,
                        stale=m.stale,
                    )
                )
                out.made("sim_marks")
            else:
                _same(
                    (row.symbol, row.qty, row.mark, row.value, row.half_done, row.stale),
                    new,
                    f"{who} {day} position of security {m.security_id}",
                )
                out.found("sim_marks")

    for name, stored in (
        ("days", days),
        ("fills", fills),
        ("exits", exits),
        ("blocks", blocks),
        ("marks", marks),
    ):
        left_out = set(stored) - seen[name]
        if left_out:
            raise ReplayMismatchError(
                f"{who}: the replay leaves out {len(left_out)} stored {name} (first: {sorted(left_out)[0]}); "
                "a replay must contain everything already stored"
            )


# ------------------------------------------------------------------------------------------------ reading back
# `performance_by_policy` and `trace_fills` are the command line's and the tests' readers. The owner's page reads the
# same tables through `services/paper_observatory.py` (read-only, reflected tables), which works its figures out from
# the stored rows itself.


def stored_values(db: Any, run_key: str) -> dict[tuple[str, str], tuple[float, float]]:
    """(persona key, session) -> (cash, value) as stored, for checking the rows against a rebuild."""
    from sqlalchemy import select

    from swing_trade_ml.db.models.simulation import SimDay, SimPortfolio, SimRun

    query = (
        select(SimPortfolio.persona_key, SimDay.session_date, SimDay.cash, SimDay.equity)
        .join(SimDay, SimDay.portfolio_id == SimPortfolio.id)
        .join(SimRun, SimRun.id == SimPortfolio.run_id)
        .where(SimRun.run_key == run_key)
    )
    return {(key, day.isoformat()): (cash, equity) for key, day, cash, equity in db.execute(query)}


def stored_holdings(db: Any, run_key: str, session: str) -> set[int]:
    """The stocks any portfolio of the run held at that session's close."""
    from sqlalchemy import select

    from swing_trade_ml.db.models.simulation import SimMark, SimPortfolio, SimRun

    query = (
        select(SimMark.security_id)
        .join(SimPortfolio, SimPortfolio.id == SimMark.portfolio_id)
        .join(SimRun, SimRun.id == SimPortfolio.run_id)
        .where(SimRun.run_key == run_key, SimMark.session_date == date.fromisoformat(session))
    )
    return set(db.scalars(query))


def performance_by_policy(db: Any, run_key: str) -> dict[str, dict[str, float]]:
    """Per policy: portfolios, zero-trade portfolios, mean return, over the COMPARED portfolios only. The validation
    portfolio is in no denominator. Zero-trade portfolios count, at their own return (zero if they never moved)."""
    from sqlalchemy import func, select

    from swing_trade_ml.db.models.simulation import SimDay, SimFill, SimPortfolio, SimRun

    run = db.scalar(select(SimRun).where(SimRun.run_key == run_key))
    if run is None:
        return {}
    portfolios = list(
        db.scalars(
            select(SimPortfolio).where(
                SimPortfolio.run_id == run.id, SimPortfolio.counts_in_comparison.is_(True)
            )
        )
    )
    out: dict[str, dict[str, float]] = {}
    for p in portfolios:
        last = db.scalar(
            select(SimDay.equity)
            .where(SimDay.portfolio_id == p.id)
            .order_by(SimDay.session_date.desc())
            .limit(1)
        )
        equity = float(last) if last is not None else float(p.balance_inr)
        fills = db.scalar(select(func.count()).select_from(SimFill).where(SimFill.portfolio_id == p.id)) or 0
        row = out.setdefault(p.policy, {"portfolios": 0, "zero_trade_portfolios": 0, "return_sum": 0.0})
        row["portfolios"] += 1
        row["zero_trade_portfolios"] += 1 if fills == 0 else 0
        row["return_sum"] += equity / p.balance_inr - 1
    for row in out.values():
        row["mean_return"] = row.pop("return_sum") / row["portfolios"]
    return out


@dataclass(frozen=True, slots=True)
class TraceRow:
    """One simulated fill traced back: stock -> horizon record -> policy and rule version -> the fill."""

    persona_key: str
    session_date: date
    security_id: int
    symbol: str
    horizon_record_id: int | None
    record_decision: str | None
    record_horizon_days: int | None
    record_session: date | None
    record_config_version: str | None
    record_security_id: int | None
    policy: str
    rule_version: str
    qty: int
    price: float
    rule_ref: str | None = None  # momentum fills trace to the rule and version instead of a horizon record
    prediction_id: int | None = None  # Brain-plan fills trace to the stored prediction instead
    provenance: str | None = None


def trace_fills(db: Any, run_key: str) -> list[TraceRow]:
    """Every stored fill of the run joined back to its stock and horizon record (read through the horizon records
    service), in persona, session, stock order."""
    from sqlalchemy import select

    from swing_trade_ml.db.models.simulation import SimFill, SimPortfolio, SimRun
    from swing_trade_ml.simulation import source

    query = (
        select(SimPortfolio.persona_key, SimFill)
        .join(SimPortfolio, SimPortfolio.id == SimFill.portfolio_id)
        .join(SimRun, SimRun.id == SimPortfolio.run_id)
        .where(SimRun.run_key == run_key)
        .order_by(SimPortfolio.persona_key, SimFill.session_date, SimFill.security_id)
    )
    pairs = list(db.execute(query))
    records = source.records_by_id(
        db, [fill.security_id for _, fill in pairs if fill.horizon_record_id is not None]
    )
    rows = []
    for persona_key, fill in pairs:
        rec = records.get(fill.horizon_record_id) if fill.horizon_record_id is not None else None
        rows.append(
            TraceRow(
                persona_key=persona_key,
                session_date=fill.session_date,
                security_id=fill.security_id,
                symbol=fill.symbol,
                horizon_record_id=fill.horizon_record_id,
                record_decision=None if rec is None else rec.decision,
                record_horizon_days=None if rec is None else rec.horizon_days,
                record_session=None if rec is None else rec.session_date,
                record_config_version=None if rec is None else rec.research_config_version,
                record_security_id=None if rec is None else rec.security_id,
                policy=fill.policy,
                rule_version=fill.rule_version,
                qty=fill.qty,
                price=fill.price,
                rule_ref=fill.rule_ref,
                prediction_id=fill.prediction_id,
                provenance=fill.provenance,
            )
        )
    return rows
