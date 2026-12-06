"""Daily forward observation (#284): paper portfolios that carry on from one trading day to the next.

For each session: store the day's prices and every group's decisions, rebuild each portfolio from the
STORED prices and decisions with the one ledger engine, run the real Brain for the new day only,
store the ledger rows and the day's checks. Stored prices are what the ledger reads, so a later price
correction cannot rewrite a past day. One day is one transaction: interrupted means nothing was
written, and the next run does it again.

A day processed on its own IST date is `forward_paper`; processed later it is `late` and its decisions
are `reconstructed`. That is provenance. Completeness is separate: a genuine day with missing model scores
is still genuine, marked `inputs_complete: false` and failing a check. Missing prices stop the run at that
day (`incomplete`, retried). Nothing is invented. Nothing here places an order or writes outside
the sim_* tables.

    python -m swing_trade_ml.simulation.forward start --run-key f5-obs --model swing_classifier@v2 \\
        --universe FILE --from 2026-12-07
    python -m swing_trade_ml.simulation.forward run
"""

from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from typing import Any

from swing_trade_ml.simulation import forward_store as fs
from swing_trade_ml.simulation.cohorts import PortfolioSpec, build_matrix
from swing_trade_ml.simulation.identity import Policy
from swing_trade_ml.simulation.ledger import Bar, PortfolioLedger, PortfolioStepper, run_portfolio
from swing_trade_ml.simulation.rules import MODE_NO_NEW_TRADES, TradingRules

DEFAULT_SETUPS = ("setup-10", "setup-16", "setup-19")  # Rs 1 lakh, 5 lakh, 10 lakh, start offset 0
PLANNED_SESSIONS = 60
MIN_PRICE_COVERAGE = 0.9
MIN_SCORE_COVERAGE = 0.9
ELIGIBILITY_LOOKBACK_SESSIONS = 10  # the model must have scored a stock in this many sessions before the start
NOT_SCORED_REASON = "the model stored no score for this stock in the 10 sessions before the start"
SPLIT_JUMP = 0.3  # an open this far from the previous close on a held stock looks like a split or bonus
LIMITATIONS = (
    "Prices are the ones stored on the day; a later correction is not applied to past days",
    "Momentum and Model-only do not use the market mode (treated as NORMAL, looser than the app)",
    "The stock list is the one fixed when the observation started",
)


class ForwardError(ValueError):
    """The forward run cannot start or continue as asked."""


@dataclass(frozen=True, slots=True)
class DayResult:
    run_key: str
    session: str
    status: str
    reason: str = ""
    failed_checks: tuple[str, ...] = ()


def specs_for(setups: Sequence[str]) -> tuple[PortfolioSpec, ...]:
    """The chosen setups' three portfolios each, plus the validation portfolio. All must start on day 0."""
    from swing_trade_ml.simulation.runner import select_specs

    specs = select_specs(build_matrix(), setups=list(setups))
    late = sorted({s.setup_key for s in specs if s.start_offset})
    if late:
        names = ", ".join(late)
        raise ForwardError(f"forward observation starts every portfolio together; {names} starts later")
    return specs


def start(
    db: Any,
    *,
    run_key: str,
    model: str,
    universe: Sequence[int],
    start_session: date,
    setups: Sequence[str] = DEFAULT_SETUPS,
    planned_sessions: int = PLANNED_SESSIONS,
    eligible: Sequence[int] | None = None,
) -> dict:
    """Fix the observation's model, stocks, portfolios and first session. No commit, no day run.

    `universe` is the declared list. The eligible universe, fixed here for good and shared by every portfolio, is
    the declared stocks the model had scored in the sessions before the start (or the `eligible` ids given). It
    is stored as `universe`; the declared list and the reason for each excluded stock are stored beside it."""
    from swing_trade_ml.core.market_session import is_trading_day
    from swing_trade_ml.simulation import predictions
    from swing_trade_ml.simulation.runner import declared_universe, parse_model

    if not run_key or len(run_key) > 64:
        raise ForwardError("run_key must be 1 to 64 characters")
    if fs.get_config(db, run_key) is not None:
        raise ForwardError(f"run {run_key!r} already exists; its settings never change")
    from swing_trade_ml.simulation import store

    if store.run_exists(db, run_key):
        raise ForwardError(f"the name {run_key!r} is already used by a stored simulation run")
    if not is_trading_day(start_session):
        raise ForwardError(f"{start_session} is not a trading day")
    info = predictions.resolve_model(db, parse_model(model))
    predictions.check_cutoff(info, start_session)
    specs_for(setups)
    declared = declared_universe(list(universe))
    if eligible is None:
        scored = _recently_scored(db, info, declared, start_session)
        eligible = tuple(sid for sid in declared if sid in scored)
    eligible = declared_universe(list(eligible))
    if not set(eligible) <= set(declared):
        raise ForwardError("the eligible stocks must all be declared stocks")
    from swing_trade_ml.simulation import source

    symbol_of = {sid: source.symbol_on(db, sid, start_session) or str(sid) for sid in declared}
    config = {
        "model": f"{info.name}@{info.version}",
        "universe": list(eligible),
        "declared": {str(sid): symbol_of[sid] for sid in declared},
        "not_eligible": {str(sid): NOT_SCORED_REASON for sid in declared if sid not in eligible},
        "setups": list(setups),
        "start_session": start_session.isoformat(),
        "planned_sessions": int(planned_sessions),
        # fixed now, so a later settings change or model relabel cannot rebuild past days differently
        "rules": asdict(TradingRules.brain_plan()),
        "role_at_start": info.role,
    }
    fs.create_run(db, run_key, config)
    return config


def _recently_scored(db: Any, info: Any, declared: Sequence[int], start_session: date) -> set[int]:
    """Declared stocks the model stored a score for in the sessions just before the start."""
    from swing_trade_ml.core.market_session import previous_trading_day
    from swing_trade_ml.simulation import predictions

    sessions: list[str] = []
    day = start_session
    for _ in range(ELIGIBILITY_LOOKBACK_SESSIONS):
        day = previous_trading_day(day)
        sessions.append(day.isoformat())
    found = predictions.read_scores(db, info, sessions, declared)
    return {sid for by_stock in found.values() for sid in by_stock}


def _read_bars(db: Any, universe: Sequence[int], session: str) -> dict[int, Bar]:
    from swing_trade_ml.simulation import source

    found = source.bars_from_candles(db, universe, [session])
    return {sid: days[session] for sid, days in found.items() if session in days}


def _read_decisions(db: Any, info: Any, universe: Sequence[int], session: str, provenance: str):
    """(scores, momentum picks, model-only picks, symbols) decided at `session`'s close."""
    from swing_trade_ml.simulation import brain_group as bg
    from swing_trade_ml.simulation import momentum, predictions, source

    day = date.fromisoformat(session)
    symbols = {sid: sym for sid in universe if (sym := source.symbol_on(db, sid, day))}
    found = predictions.read_scores(db, info, [session], universe).get(session, {})
    scores = {sid: replace(score, provenance=provenance) for sid, score in found.items()}
    closes = source.closes_from_candles(db, universe, session, session)
    ranked = momentum.momentum_result(closes, [session], symbols=symbols, universe=universe)
    momentum_picks = []
    for pick in ranked.decisions.get(session, []):
        symbol = symbols.get(pick.security_id) or pick.symbol
        momentum_picks.append(replace(pick, symbol=symbol, sector=bg._sector_bucket(symbol)))
    model_picks = bg.model_only_candidates(scores, bg.replay_buy_level(), sector_of=bg._sector_bucket)
    return scores, momentum_picks, model_picks, symbols


def _read_mode(db: Any, session: str) -> tuple[str | None, str]:
    from swing_trade_ml.simulation import modes

    history = modes.modes_for_sessions(db, [session], derive=True)
    return history.modes.get(session), history.sources.get(session, "unknown")


def _run_brain(
    db: Any,
    session: str,
    stepper: PortfolioStepper,
    scores: Mapping,
    symbols: Mapping,
    info: Any,
    context: dict,
):
    """The real Brain on one portfolio as it stands after `session`'s close."""
    from swing_trade_ml.brain import service
    from swing_trade_ml.simulation import brain_group as bg

    if "registry" not in context:
        context["modes"] = service.load_modes(db)
        context["registry"] = bg.cached_registry({}, modes=context["modes"])
    return bg.brain_day(
        db,
        session,
        bg.LedgerAccount(stepper),
        scores,
        registry=context["registry"],
        modes=context["modes"],
        universe=tuple(sorted(symbols.values())),
        model=info,
        release=False,  # the day is one transaction; the Brain's own savepoint undoes anything it writes
    )


def _step_brain(spec, sessions, bars, rules, picks: Mapping, modes: Mapping, upto: int) -> PortfolioStepper:
    """The stepper rebuilt through `sessions[upto]`, exactly as `brain_group.run_brain_portfolio` steps it.
    The session list goes one trading day further so the Brain's entry check has a next open to ask about."""
    stepper = PortfolioStepper(spec, sessions, bars, rules)
    for index in range(upto + 1):
        if index == 0:
            stepper.step((), "", MODE_NO_NEW_TRADES)
        else:
            previous = sessions[index - 1]
            stepper.step(picks.get(previous, ()), previous, modes.get(previous, MODE_NO_NEW_TRADES))
    return stepper


def _enough_scores(scored: int, stocks: int) -> bool:
    return scored > 0 and scored >= MIN_SCORE_COVERAGE * stocks


def stop(db: Any, run_key: str) -> None:
    """Close an observation: no more days are processed. Its stored rows stay. No commit."""
    if not fs.set_active(db, run_key, False):
        raise ForwardError(f"no forward run {run_key!r}")


def _price_gap(universe: Sequence[int], today: Mapping, *, needed: set[int], late: bool) -> str:
    """Why the day cannot be processed with these prices, or "". On the day itself any gap waits for the
    next evening. Later, only a stock nobody holds or picked may be missing, never more than a tenth."""
    missing = set(universe) - set(today)
    if not missing:
        return ""
    if late and not missing & needed and len(today) >= MIN_PRICE_COVERAGE * len(universe):
        return ""
    return f"prices for only {len(today)} of {len(universe)} stocks"


def _duplicate_rows(ledgers: Mapping[str, PortfolioLedger]) -> list[str]:
    """Portfolios with a day, a held stock or a buy written twice."""
    bad = []
    for key, ledger in ledgers.items():
        sessions = [r.session for r in ledger.records]
        repeated = len(set(sessions)) != len(sessions) or any(
            len({row.security_id for row in rows}) != len(rows)
            for r in ledger.records
            for rows in (r.positions, r.fills)
        )
        if repeated:
            bad.append(key)
    return bad


def _untraced_fills(
    ledgers: Mapping[str, PortfolioLedger],
    policies: Mapping[str, str],
    decisions: Mapping,
    sessions: Sequence[str],
) -> list[str]:
    """Buys with no stored pick behind them: the portfolio's own scope, decided the session before."""
    previous = dict(zip(sessions[1:], sessions[:-1], strict=True))
    bad = []
    for key, ledger in ledgers.items():
        scope = key if policies[key] == Policy.BRAIN_FILTERED.value else policies[key]
        for record in ledger.records:
            picks = decisions.get(scope, {}).get(previous.get(record.session, ""), ())
            picked = {c.security_id for c in picks}
            bad += [f"{key} {record.session} {f.symbol}" for f in record.fills if f.security_id not in picked]
    return bad


def _unowned_shares(ledgers: Mapping[str, PortfolioLedger]) -> list[str]:
    """Days on which a portfolio holds anything other than what its own buys less its own sales leave."""
    bad = []
    for key, ledger in ledgers.items():
        owned: Counter = Counter()
        for record in ledger.records:
            for fill in record.fills:
                owned[fill.security_id] += fill.qty
            for sale in record.exits:
                owned[sale.security_id] -= sale.qty
            held = {m.security_id: m.qty for m in record.positions}
            if held != {sid: qty for sid, qty in owned.items() if qty}:
                bad.append(f"{key} {record.session}")
    return bad


def _unchanged_prices(bars: Mapping, today: Mapping[int, Bar], previous: str | None) -> int:
    """Stocks whose open, high, low and close all equal the previous session's: a sign of a copied day."""
    return sum(1 for sid, bar in today.items() if bars.get(sid, {}).get(previous) == bar)


def _listed(name: str, component: str, expected: str, bad: Sequence[str]) -> dict:
    return _check(name, component, expected, "; ".join(bad[:5]) or "none", not bad)


def _check(name: str, component: str, expected: str, actual: Any, passed: bool) -> dict:
    return {
        "name": name,
        "component": component,
        "expected": expected,
        "actual": str(actual),
        "passed": bool(passed),
    }


def _checks(
    *,
    coverage: tuple[int, int],
    scores: int,
    mode_source: str,
    brain_errors: Mapping[str, str],
    dropped: Mapping[str, str],
    ledgers: Mapping[str, PortfolioLedger],
    jumps: Sequence[str],
    isolated: bool,
) -> list[dict]:
    """The day's application checks. A loss is never a failed check."""
    from swing_trade_ml.simulation.runner import _integrity

    integrity = _integrity(ledgers)
    have, wanted = coverage
    failures = "; ".join(sorted(set(brain_errors.values())))
    fallbacks = "; ".join(f"{k}: {v}" for k, v in sorted(dropped.items()))
    return [
        _check(
            "prices_present",
            "market data",
            f"a price for all {wanted} stocks",
            f"{have} of {wanted}",
            have == wanted,
        ),
        _check(
            "model_scores_present",
            "model",
            "scores for at least 9 in 10 stocks",
            f"{scores} of {wanted}",
            _enough_scores(scores, wanted),
        ),
        _check("market_mode_known", "brain", "recorded or derived", mode_source, mode_source != "unknown"),
        _check("brain_ran", "brain", "every Brain portfolio ran", failures or "all ran", not brain_errors),
        _check("brain_modules", "brain", "no module fell back", fallbacks or "none", not dropped),
        _check(
            "accounting",
            "portfolios",
            "cash plus holdings equals value; cash never negative",
            {k: v for k, v in integrity.items() if k != "ok"},
            integrity["ok"],
        ),
        _check(
            "no_split_suspected",
            "market data",
            "no held stock jumps like a split or bonus",
            ", ".join(jumps) or "none",
            not jumps,
        ),
        _check(
            "customer_tables_unchanged",
            "safety",
            "orders, positions, signals and models untouched",
            "unchanged" if isolated else "CHANGED",
            isolated,
        ),
    ]


def _split_suspects(
    ledgers: Mapping[str, PortfolioLedger],
    bars: Mapping,
    today: Mapping[int, Bar],
    previous: str | None,
) -> list[str]:
    held = {
        mark.security_id: mark.symbol
        for ledger in ledgers.values()
        for record in ledger.records
        if record.session == previous
        for mark in record.positions
    }
    return sorted(
        symbol
        for sid, symbol in held.items()
        if sid in today
        and previous in bars.get(sid, {})
        and abs(today[sid].open / bars[sid][previous].close - 1) > SPLIT_JUMP
    )


def process_day(db: Any, run_key: str, session: str, *, now: datetime | None = None) -> DayResult:
    """Process one session of a forward run. Idempotent: a finished day is returned as it was.
    Does not commit."""
    from swing_trade_ml.core.market_session import (
        IST,
        is_trading_day,
        last_closed_trading_day,
        next_trading_day,
    )
    from swing_trade_ml.simulation import predictions, store
    from swing_trade_ml.simulation.runner import parse_model, table_fingerprints, trading_sessions

    started = time.perf_counter()
    now = now or datetime.now(IST)
    config = fs.get_config(db, run_key)
    if config is None:
        raise ForwardError(f"no forward run {run_key!r}")
    day = date.fromisoformat(session)
    if not is_trading_day(day) or session < config["start_session"]:
        raise ForwardError(f"{session} is not a trading day of this observation")
    if day > last_closed_trading_day(now):
        raise ForwardError(f"{session} has not closed yet")
    fs.lock(db)  # held until this day's transaction ends: a second caller waits, then finds it done
    done = fs.job_days(db, run_key)
    if session in done and done[session].status in fs.DONE:
        return DayResult(run_key, session, done[session].status, done[session].reason)
    sessions = trading_sessions(date.fromisoformat(config["start_session"]), day)
    missing = [s for s in sessions[:-1] if s not in done or done[s].status not in fs.DONE]
    if missing:
        raise ForwardError(f"process {missing[0]} first: days are processed oldest first")

    universe = tuple(config["universe"])
    today = _read_bars(db, universe, session)
    late = now.astimezone(IST).date() > day
    before_day = sessions[-2] if len(sessions) > 1 else ""
    needed = store.stored_holdings(db, run_key, before_day) if before_day else set()
    needed |= {
        pick.security_id
        for by_day in fs.load_decisions(db, run_key).values()
        for pick in by_day.get(before_day, ())
    }
    reason = _price_gap(universe, today, needed=needed, late=late)
    if reason:
        fs.set_job_day(db, run_key, session, "incomplete", reason=reason)
        return DayResult(run_key, session, "incomplete", reason)

    provenance = "reconstructed" if late else "forward_paper"
    before = table_fingerprints(db)
    info = predictions.resolve_model(db, parse_model(config["model"]))
    if "role_at_start" in config:
        info = replace(info, role=config["role_at_start"])
    mode, mode_source = _read_mode(db, session)
    scores, momentum_picks, model_picks, symbols = _read_decisions(db, info, universe, session, provenance)
    # Provenance and completeness are separate: a day on its own date is genuine forward evidence even when
    # scores are missing. The gap stays visible (a failed check, `inputs_complete`); nothing is dropped.
    inputs_complete = len(today) == len(universe) and _enough_scores(len(scores), len(universe))
    missing_scores = sorted(symbols.get(sid) or str(sid) for sid in universe if sid not in scores)

    fs.save_inputs(db, run_key, session, today)
    fs.save_decisions(db, run_key, session, Policy.MOMENTUM.value, momentum_picks)
    fs.save_decisions(db, run_key, session, Policy.MODEL_ONLY.value, model_picks)

    bars = fs.load_bars(db, run_key)
    decisions = fs.load_decisions(db, run_key)
    modes = {s: done[s].market_mode for s in sessions[:-1] if done[s].market_mode}
    mode_sources = {s: done[s].mode_source for s in sessions[:-1]}
    mode_sources[session] = mode_source
    rules = TradingRules(**config["rules"]) if "rules" in config else TradingRules.brain_plan()
    ahead = [*sessions, next_trading_day(day).isoformat()]

    ledgers: dict[str, PortfolioLedger] = {}
    brain_days: dict[str, list] = {}
    brain_errors: dict[str, str] = {}
    dropped: dict[str, str] = {}
    context: dict = {}
    for spec in specs_for(config["setups"]):
        key = spec.persona_key
        if spec.policy is not Policy.BRAIN_FILTERED:
            picks = decisions.get(spec.policy.value, {})
            ledgers[key] = run_portfolio(spec, sessions, bars, picks, rules, market_modes=None)
            continue
        stepper = _step_brain(spec, ahead, bars, rules, decisions.get(key, {}), modes, len(sessions) - 1)
        ledgers[key] = stepper.ledger()
        try:
            with db.begin_nested():
                brain = _run_brain(db, session, stepper, scores, symbols, info, context)
        except Exception as exc:  # a Brain failure is retried or recorded, never a made-up decision
            if not late:  # nothing of today is kept (the caller rolls back); the next evening tries again
                why = f"{type(exc).__name__}: {str(exc)[:200]}"
                raise ForwardError(f"the Brain failed, will retry: {why}") from exc
            brain_errors[key] = f"{type(exc).__name__}: {str(exc)[:200]}"
            continue
        brain = replace(brain, governing_mode=mode, mode_source=mode_source)
        brain_days[key] = [brain]
        dropped.update(brain.dropped)
        fs.save_decisions(db, run_key, session, key, brain.picks())

    classes = Counter(
        pick.provenance
        for by_day in fs.load_decisions(db, run_key).values()
        for picks in by_day.values()
        for pick in picks
        if pick.provenance
    )
    store.persist_run(
        db,
        run_key,
        ledgers,
        rules,
        momentum_universe=universe,
        meta=store.RunMeta(
            policy_version=rules.version,
            holding_period_sessions=rules.horizon_sessions,
            run_kind="forward",
            model=info,
            prediction_horizon_days=info.prediction_horizon_days,
            limitations=LIMITATIONS,
            mode_sources=mode_sources,
            provenance_counts=dict(sorted(classes.items())),
        ),
        brain_days=brain_days,
        partial_brain_days=True,
    )

    previous = sessions[-2] if len(sessions) > 1 else None
    checks = _checks(
        coverage=(len(today), len(universe)),
        scores=len(scores),
        mode_source=mode_source,
        brain_errors=brain_errors,
        dropped=dropped,
        ledgers=ledgers,
        jumps=_split_suspects(ledgers, bars, today, previous),
        isolated=before == table_fingerprints(db),
    )
    policies = {spec.persona_key: spec.policy.value for spec in specs_for(config["setups"])}
    same = _unchanged_prices(bars, today, previous)
    checks += [
        _listed("no_duplicate_rows", "portfolios", "no row written twice", _duplicate_rows(ledgers)),
        _listed(
            "fills_traced",
            "portfolios",
            "every buy has a stored pick from the day before",
            _untraced_fills(ledgers, policies, fs.load_decisions(db, run_key), sessions),
        ),
        _listed(
            "portfolios_separate",
            "portfolios",
            "each portfolio holds only what it bought itself",
            _unowned_shares(ledgers),
        ),
        _check(
            "prices_fresh",
            "market data",
            "most prices differ from the previous day",
            f"{same} of {len(today)} unchanged",
            same <= len(today) / 2,
        ),
    ]
    fs.save_checks(db, run_key, session, checks)
    status = "late" if late else "complete"
    reason = "processed after its own date" if late else ""
    fs.set_job_day(
        db,
        run_key,
        session,
        status,
        reason=reason,
        market_mode=mode,
        mode_source=mode_source,
        runtime_s=round(time.perf_counter() - started, 3),
        data={
            "stocks": len(universe),
            "declared": len(config.get("declared") or universe),
            "missing_scores": missing_scores,
            "prices": len(today),
            "scores": len(scores),
            "inputs_complete": inputs_complete,
            "brain_errors": brain_errors,
        },
    )
    return DayResult(run_key, session, status, reason, tuple(c["name"] for c in checks if not c["passed"]))


def run_pending(db: Any, *, now: datetime | None = None) -> list[DayResult]:
    """Every active run's unprocessed sessions, oldest first, up to the last closed trading day. Commits after
    each day; a day that is incomplete or fails stops its run until the next call."""
    from swing_trade_ml.core.market_session import IST, last_closed_trading_day
    from swing_trade_ml.simulation.runner import trading_sessions
    from swing_trade_ml.simulation.store import ReplayMismatchError

    now = now or datetime.now(IST)
    results: list[DayResult] = []
    for run_key in fs.active_runs(db):
        config = fs.get_config(db, run_key)
        sessions = trading_sessions(
            date.fromisoformat(config["start_session"]), last_closed_trading_day(now)
        )
        for session in sessions[: config["planned_sessions"]]:
            known = fs.job_days(db, run_key).get(session)
            if known is not None and known.status in fs.DONE:
                continue
            try:
                result = process_day(db, run_key, session, now=now)
                db.commit()
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                reason = f"{type(exc).__name__}: {str(exc)[:300]}"
                if isinstance(exc, ReplayMismatchError):
                    reason = f"past days rebuild differently (costs, limits or code changed). {reason}"
                known = fs.job_days(db, run_key).get(session)
                if known is not None and known.status in fs.DONE:
                    break  # someone else finished it: never overwrite a finished day
                fs.set_job_day(db, run_key, session, "failed", reason=reason)
                db.commit()
                result = DayResult(run_key, session, "failed", reason)
            results.append(result)
            if result.status not in fs.DONE:
                break
        finished = sum(1 for d in fs.job_days(db, run_key).values() if d.status in fs.DONE)
        if finished >= config["planned_sessions"]:
            stop(db, run_key)
            db.commit()
    return results


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m swing_trade_ml.simulation.forward", description="Admin only."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    new = sub.add_parser("start", help="fix a new observation's settings")
    new.add_argument("--run-key", required=True)
    new.add_argument("--model", required=True, help="NAME@VERSION")
    new.add_argument("--universe", required=True, help="a file of symbols, or a comma list")
    new.add_argument("--from", dest="start", required=True, type=date.fromisoformat)
    sub.add_parser("run", help="process every pending day")
    sub.add_parser("stop", help="close an observation").add_argument("--run-key", required=True)
    for child in sub.choices.values():
        child.add_argument("--allow-non-test-database", action="store_true", help="owner only")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)

    from swing_trade_ml.core.config import settings
    from swing_trade_ml.db.session import SessionLocal
    from swing_trade_ml.simulation.runner import check_database, resolve_universe

    try:
        check_database(settings.DATABASE_URL, allow=args.allow_non_test_database)
        with SessionLocal() as db:
            if args.command == "start":
                universe = resolve_universe(db, args.universe, args.start)
                config = start(
                    db,
                    run_key=args.run_key,
                    model=args.model,
                    universe=universe,
                    start_session=args.start,
                )
                db.commit()
                print(
                    f"started {args.run_key}: {len(config['declared'])} declared stocks, "
                    f"{len(config['universe'])} eligible, model {config['model']}"
                )
            elif args.command == "stop":
                stop(db, args.run_key)
                db.commit()
                print(f"stopped {args.run_key}")
            else:
                for result in run_pending(db):
                    failed = ",".join(result.failed_checks)
                    print(result.run_key, result.session, result.status, result.reason, failed)
    except ValueError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
