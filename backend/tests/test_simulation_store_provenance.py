# ruff: noqa: E501  (long plain-English test text)
"""#284 G10: a Brain-plan run is stored with its provenance. Model-only and Brain-filtered rows cite the stored prediction
(id and provenance class) instead of a horizon record; the run row names its policy, model and kind, its limitations and
its market-mode source counts; each day records where its market mode came from; each block its cause; each
Brain-filtered portfolio-session the replayed Brain's day. Storing the same run again adds nothing; a changed past is
refused and writes nothing; the validation portfolio stays out of every figure; no app table is touched.

Uses the synthetic world of the end-to-end test. The prediction ids are synthetic (no `predictions` rows exist for
them, and none are needed: no foreign key, by design). Needs the test database; every write rolls back with the test."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from itertools import pairwise

import pytest
from sqlalchemy import func, select, text

from swing_trade_ml.db.models import (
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
from swing_trade_ml.simulation import source, store
from swing_trade_ml.simulation.brain_group import BrainDay, HeldBack
from swing_trade_ml.simulation.cohorts import build_matrix
from swing_trade_ml.simulation.identity import Policy
from swing_trade_ml.simulation.ledger import Candidate, run_cohort
from swing_trade_ml.simulation.predictions import ModelInfo
from swing_trade_ml.simulation.rules import TradingRules
from test_p0_end_to_end import MODEL_5D, SESSIONS, _momentum, world  # noqa: F401 - `world` is a fixture

SIM_MODELS = (SimRun, SimPortfolio, SimNotApplied, SimDay, SimFill, SimExit, SimBlock, SimMark, SimBrainDay)
RUN = "run-brain-provenance"
PID = 900_000  # synthetic prediction ids: PID + the horizon record id the pick was first read from
MODEL = ModelInfo(
    id=7, name=MODEL_5D, version="v1", role="final", prediction_horizon_days=5, train_end=date(2026, 11, 1)
)
UNKNOWN_DAY = SESSIONS[5]  # no recorded or derived mode: absent from the modes, so the next open buys nothing
MODES = {s: "NORMAL" for s in SESSIONS if s != UNKNOWN_DAY}
SOURCES = {s: ("recorded" if i < 8 else "derived") for i, s in enumerate(SESSIONS)} | {UNKNOWN_DAY: "unknown"}
APP_TABLES = ("horizon_records", "positions", "orders", "signals", "ml_models")


def _count(db) -> dict[str, int]:
    return {m.__tablename__: db.scalar(select(func.count()).select_from(m)) for m in SIM_MODELS}


def _as_prediction(c: Candidate) -> Candidate:
    return replace(c, record_id=None, prediction_id=PID + c.record_id, provenance="unverified")


def _brain_days(ledger) -> list[BrainDay]:
    days = []
    for session in SESSIONS[:3]:
        approved = Candidate(101, "P0E0", 1.0, prediction_id=PID + 1, provenance="unverified")
        held = HeldBack(102, "P0E4", "WATCH", "The score is below the buy level.", 0.70)
        gate = HeldBack(
            103, "P0E1", "TRADE", "Too many open positions.", 0.88, cause="risk_gate", rule="MAX_POS"
        )
        days.append(
            BrainDay(
                session=session,
                banner="NORMAL",
                approved=(approved,),
                held_back=(held, gate),
                dropped={"M05": "shadow module: fallback answered"},
                prediction_ids={101: PID + 1, 102: PID + 2, 103: PID + 3},
                model_scores={101: 0.90},
                governing_mode="NORMAL",
                mode_source=SOURCES[session],
            )
        )
    return days


@pytest.fixture()
def brain_run(world):  # noqa: F811
    """The 10K and 10L setups at offset 0 under all three policies plus the validation portfolio, run under the Brain
    plan on prediction-sourced picks (Brain-filtered: the records' held-back picks, plus one risk-gate block)."""
    db = world["db"]
    hz = source.decisions_by_policy(
        db,
        TradingRules.plan_5d(),
        models=[MODEL_5D],
        momentum=_momentum(world["by_symbol"], world["ids"]),
        sessions=SESSIONS,
    )
    model_only = {s: [_as_prediction(c) for c in picks] for s, picks in hz[Policy.MODEL_ONLY].items()}
    brain = {s: [_as_prediction(c) for c in picks] for s, picks in hz[Policy.BRAIN_FILTERED].items()}
    first = min(brain)
    i = next(k for k, c in enumerate(brain[first]) if not c.block_reason)
    brain[first][i] = replace(
        brain[first][i], block_reason="risk_gate: MAX_POS: The account already holds its maximum."
    )
    decisions = {
        Policy.MOMENTUM: hz[Policy.MOMENTUM],
        Policy.MODEL_ONLY: model_only,
        Policy.BRAIN_FILTERED: brain,
    }
    specs = [
        s
        for s in build_matrix()
        if (s.balance_inr in (10_000, 1_000_000) and s.start_offset == 0 and s.counts_in_comparison)
        or not s.counts_in_comparison
    ]
    rules = TradingRules.brain_plan()
    ledgers = run_cohort(specs, SESSIONS, world["bars"], decisions, rules, market_modes=MODES)
    meta = store.RunMeta(
        policy_version=rules.version,
        holding_period_sessions=rules.horizon_sessions,
        run_kind="historical",
        model=MODEL,
        limitations=(
            "Regime deployable ceiling is not simulated.",
            "Development database: diagnostics only.",
        ),
        mode_sources=SOURCES,
        provenance_counts={"unverified": 48},
    )
    brain_days = {
        k: _brain_days(led) for k, led in ledgers.items() if led.spec.policy is Policy.BRAIN_FILTERED
    }
    return {
        **world,
        "rules": rules,
        "ledgers": ledgers,
        "meta": meta,
        "brain_days": brain_days,
        "specs": specs,
    }


def _persist(r, run_key=RUN, **overrides):
    kwargs = {"meta": r["meta"], "brain_days": r["brain_days"], **overrides}
    ledgers = kwargs.pop("ledgers", r["ledgers"])
    return store.persist_run(r["db"], run_key, ledgers, r["rules"], **kwargs)


def test_a_brain_plan_run_is_stored_with_model_policy_kind_limitations_and_mode_sources(brain_run):
    db = brain_run["db"]
    _persist(brain_run)
    run = db.scalar(select(SimRun).where(SimRun.run_key == RUN))
    assert (
        run.rule_version,
        run.policy_version,
        run.prediction_horizon_days,
        run.holding_period_sessions,
        run.model_id,
        run.model_name,
        run.model_version,
        run.model_role,
        run.model_train_end,
        run.run_kind,
    ) == (
        "brain-plan:v1",
        "brain-plan:v1",
        5,
        15,
        7,
        MODEL_5D,
        "v1",
        "final",
        date(2026, 11, 1),
        "historical",
    )
    assert run.limitations == list(brain_run["meta"].limitations)
    assert run.mode_source_counts == {"recorded": 7, "derived": 8, "unknown": 1}
    assert run.provenance_counts == {"unverified": 48}
    assert run.created_at is not None


def test_model_rows_cite_their_prediction_and_class_and_momentum_rows_their_rule(brain_run):
    db = brain_run["db"]
    _persist(brain_run)
    fills = list(db.scalars(select(SimFill)))
    model_fills = [f for f in fills if f.policy != "momentum"]
    assert model_fills and all(
        f.prediction_id
        and f.prediction_id > PID
        and f.horizon_record_id is None
        and f.provenance == "unverified"
        for f in model_fills
    )
    assert all(f.prediction_id is None and f.rule_ref for f in fills if f.policy == "momentum")
    assert all(f.created_at is not None for f in fills)
    exits = [x for x in db.scalars(select(SimExit)) if x.policy != "momentum"]
    assert exits and all(
        x.prediction_id and x.provenance == "unverified" for x in exits
    )  # carried from the buy
    traced = [t for t in store.trace_fills(db, RUN) if t.policy != "momentum"]
    assert {t.prediction_id for t in traced} == {f.prediction_id for f in model_fills}
    assert all(t.provenance == "unverified" and t.horizon_record_id is None for t in traced)


def test_every_block_has_its_cause(brain_run):
    db = brain_run["db"]
    _persist(brain_run)
    blocks = list(db.scalars(select(SimBlock)))
    assert all(b.cause == store.block_cause(b.reason) for b in blocks)
    causes = {b.cause for b in blocks if b.policy == "brain_filtered"}
    assert {"brain_word", "risk_gate"} <= causes
    assert {b.cause for b in blocks if b.policy != "brain_filtered"} <= {"account_rule"}
    gate = next(b for b in blocks if b.cause == "risk_gate")
    assert "MAX_POS" in gate.reason and gate.prediction_id and gate.provenance == "unverified"


def test_each_day_records_where_its_market_mode_came_from(brain_run):
    db = brain_run["db"]
    _persist(brain_run)
    by_portfolio = {}
    for p in db.scalars(select(SimPortfolio)):
        by_portfolio[p.persona_key] = {
            d.session_date.isoformat(): (d.market_mode, d.market_mode_source)
            for d in db.scalars(select(SimDay).where(SimDay.portfolio_id == p.id))
        }
    for key, days in by_portfolio.items():
        # the first day follows no decision: no buys, an explicit unknown source, never an unsourced NORMAL
        assert days[SESSIONS[0]] == ("NO_NEW_TRADES", "unknown"), key
        for prev, session in pairwise(SESSIONS):
            mode, source_ = days[session]
            assert source_ == SOURCES[prev], (key, session)  # the mode decided at the previous close
            if source_ == "unknown":
                assert mode == "NO_NEW_TRADES"  # never NORMAL without a recorded or derived source
            else:
                assert mode == "NORMAL"


def test_the_brain_days_are_stored_per_portfolio_and_session(brain_run):
    db = brain_run["db"]
    _persist(brain_run)
    rows = list(db.scalars(select(SimBrainDay)))
    assert len(rows) == 3 * len(brain_run["brain_days"]) > 0
    row = rows[0]
    assert row.banner == "NORMAL" and row.mode_source == "recorded" and row.created_at is not None
    assert row.approved == [
        {"security_id": 101, "symbol": "P0E0", "order": 1.0, "model_score": 0.9, "prediction_id": PID + 1}
    ]
    assert [(h["word"], h["cause"], h["rule"], h["prediction_id"]) for h in row.held_back] == [
        ("WATCH", "brain_word", None, PID + 2),
        ("TRADE", "risk_gate", "MAX_POS", PID + 3),
    ]
    assert row.dropped == {"M05": "shadow module: fallback answered"}
    policies = {
        p.id: p.policy for p in db.scalars(select(SimPortfolio))
    }  # Brain days belong to Brain-filtered portfolios only
    assert {policies[r.portfolio_id] for r in rows} == {"brain_filtered"}


def test_storing_the_same_run_again_adds_nothing(brain_run):
    db = brain_run["db"]
    first = _persist(brain_run)
    before = _count(db)
    again = _persist(brain_run)
    assert again.run_id == first.run_id and again.total_created == 0
    assert again.existing["sim_brain_days"] == before["sim_brain_days"] and _count(db) == before


def _changed_fill(ledgers, **fields):
    key = next(k for k, led in ledgers.items() if led.spec.policy is Policy.MODEL_ONLY and led.fill_count)
    led = ledgers[key]
    i = next(i for i, r in enumerate(led.records) if r.fills)
    rec = led.records[i]
    rec = replace(rec, fills=(replace(rec.fills[0], **fields), *rec.fills[1:]))
    return {**ledgers, key: replace(led, records=(*led.records[:i], rec, *led.records[i + 1 :]))}


def test_a_changed_past_is_refused_and_writes_nothing(brain_run):
    db, ledgers, meta = brain_run["db"], brain_run["ledgers"], brain_run["meta"]
    _persist(brain_run)
    before = _count(db)
    stored = db.scalar(select(SimRun).where(SimRun.run_key == RUN))
    fill = next(f for f in db.scalars(select(SimFill)) if f.policy == "model_only")
    key = next(iter(brain_run["brain_days"]))
    days = brain_run["brain_days"][key]
    changes = {
        "another prediction": {"ledgers": _changed_fill(ledgers, prediction_id=fill.prediction_id + 10_000)},
        "another class": {
            "ledgers": _changed_fill(ledgers, provenance="reconstructed"),
            "meta": replace(meta, provenance_counts={"unverified": 48, "reconstructed": 1}),
        },
        "another model version": {"meta": replace(meta, model=replace(MODEL, version="v2"))},
        "another policy version": {"meta": replace(meta, policy_version="brain-plan:v2")},
        "another kind": {"meta": replace(meta, run_kind="forward")},
        "no run metadata": {"meta": None},
        "other mode sources": {"meta": replace(meta, mode_sources={**SOURCES, SESSIONS[9]: "recorded"})},
        "other limitations": {"meta": replace(meta, limitations=())},
        "another Brain banner": {
            "brain_days": {
                **brain_run["brain_days"],
                key: [replace(days[0], banner="DEFENSIVE"), *days[1:]],
            }
        },
        "a Brain day left out": {"brain_days": {**brain_run["brain_days"], key: days[1:]}},
    }
    for what, change in changes.items():
        with pytest.raises(store.StoreError):
            _persist(brain_run, **change)
        assert _count(db) == before, what
    db.refresh(stored)
    assert stored.mode_source_counts == {"recorded": 7, "derived": 8, "unknown": 1}


def test_the_validation_portfolio_stays_out_of_every_figure(brain_run):
    db = brain_run["db"]
    _persist(brain_run)
    figures = store.performance_by_policy(db, RUN)
    compared = sum(1 for s in brain_run["specs"] if s.counts_in_comparison)
    assert sum(row["portfolios"] for row in figures.values()) == compared
    validation = db.scalar(select(SimPortfolio).where(SimPortfolio.counts_in_comparison.is_(False)))
    assert validation is not None  # stored, but in no denominator


# ---------------------------------------------------------------------------------- what is refused before writing


def _refused(r, match, **change):
    before = _count(r["db"])
    with pytest.raises(store.StoreError, match=match):
        _persist(r, run_key="run-refused", **change)
    assert _count(r["db"]) == before


def test_a_brain_plan_row_must_cite_exactly_one_prediction_with_its_class(brain_run):
    ledgers = brain_run["ledgers"]
    _refused(
        brain_run,
        "neither a horizon record nor a stored prediction",
        ledgers=_changed_fill(ledgers, prediction_id=None, provenance=None),
    )
    _refused(brain_run, "both a horizon record and a prediction", ledgers=_changed_fill(ledgers, record_id=1))
    _refused(  # brain-plan rows cite predictions, never horizon records
        brain_run,
        "cites a horizon record; under brain-plan:v1",
        ledgers=_changed_fill(ledgers, record_id=1, prediction_id=None, provenance=None),
    )
    _refused(brain_run, "without its provenance class", ledgers=_changed_fill(ledgers, provenance=None))
    _refused(brain_run, "unknown provenance class", ledgers=_changed_fill(ledgers, provenance="guessed"))


def test_run_metadata_must_agree_with_the_rows_and_the_rule(brain_run):
    meta = brain_run["meta"]
    _refused(brain_run, "naming its model", meta=None)
    _refused(brain_run, "names no model", meta=replace(meta, model=None))
    _refused(brain_run, "holding_period_sessions", meta=replace(meta, holding_period_sessions=5))
    _refused(brain_run, "prediction_horizon_days", meta=replace(meta, prediction_horizon_days=15))
    _refused(brain_run, "forward run holds only forward_paper", meta=replace(meta, run_kind="forward"))
    _refused(brain_run, "does not count", meta=replace(meta, provenance_counts={"reconstructed": 3}))
    _refused(
        brain_run,
        "historical run cannot hold forward_paper",
        ledgers=_changed_fill(brain_run["ledgers"], provenance="forward_paper"),
        meta=replace(meta, provenance_counts={"unverified": 47, "forward_paper": 1}),
    )
    # a day that bought under NORMAL may not rest on an unknown mode
    _refused(
        brain_run,
        "only a recorded or derived mode",
        meta=replace(meta, mode_sources={**SOURCES, SESSIONS[3]: "unknown"}),
    )


def test_brain_days_belong_to_brain_filtered_portfolios_of_the_call(brain_run):
    ledgers = brain_run["ledgers"]
    model_key = next(k for k, led in ledgers.items() if led.spec.policy is Policy.MODEL_ONLY)
    days = next(iter(brain_run["brain_days"].values()))
    _refused(brain_run, "a model_only portfolio", brain_days={model_key: days})
    _refused(brain_run, "not a portfolio of this call", brain_days={"syn-999": days})
    key = next(iter(brain_run["brain_days"]))
    _refused(brain_run, "given twice", brain_days={key: [days[0], days[0]]})


def test_a_5d_research_run_stores_prediction_cited_rows_judged_by_what_each_row_cites(brain_run):
    """Run R (P3, hz-rules-v1:5D) takes Model-only and Brain picks from stored predictions: those rows cite their
    prediction and class and are stored. The trace rule is by what the row cites, not by rule version: both a record
    and a prediction, or neither, is refused, and a row that cites a horizon record is still checked against it."""
    db = brain_run["db"]
    rules = TradingRules.plan_5d()
    hz = source.decisions_by_policy(
        db,
        rules,
        models=[MODEL_5D],
        momentum=_momentum(brain_run["by_symbol"], brain_run["ids"]),
        sessions=SESSIONS,
    )
    specs = [s for s in brain_run["specs"] if s.policy is not Policy.MOMENTUM]
    predicted = {
        Policy.MOMENTUM: hz[Policy.MOMENTUM],
        Policy.MODEL_ONLY: {s: [_as_prediction(c) for c in p] for s, p in hz[Policy.MODEL_ONLY].items()},
        Policy.BRAIN_FILTERED: {
            s: [_as_prediction(c) for c in p] for s, p in hz[Policy.BRAIN_FILTERED].items()
        },
    }
    ledgers = run_cohort(specs, SESSIONS, brain_run["bars"], predicted, rules)
    meta = store.RunMeta(
        policy_version=rules.version,
        holding_period_sessions=rules.horizon_sessions,
        run_kind="historical",
        model=MODEL,
        limitations=("Development database: diagnostics only.",),
        provenance_counts={"unverified": 48},
    )
    stored = store.persist_run(db, "run-p3", ledgers, rules, meta=meta)
    assert stored.created["sim_fills"] > 0
    run = db.scalar(select(SimRun).where(SimRun.run_key == "run-p3"))
    fills = list(
        db.scalars(
            select(SimFill)
            .join(SimPortfolio, SimPortfolio.id == SimFill.portfolio_id)
            .where(SimPortfolio.run_id == run.id)
        )
    )
    assert fills and all(
        f.prediction_id and f.horizon_record_id is None and f.provenance == "unverified" for f in fills
    )
    assert (run.rule_version, run.policy_version, run.holding_period_sessions) == (
        "hz-rules-v1:5D",
        "hz-rules-v1:5D",
        5,
    )
    assert store.persist_run(db, "run-p3", ledgers, rules, meta=meta).total_created == 0

    def refused(match, bad, run_key="run-p3-refused", **kw):
        before = _count(db)
        with pytest.raises(store.StoreError, match=match):
            store.persist_run(db, run_key, bad, rules, **kw)
        assert _count(db) == before

    refused("both a horizon record and a prediction", _changed_fill(ledgers, record_id=1), meta=meta)
    refused(
        "neither a horizon record nor a stored prediction",
        _changed_fill(ledgers, prediction_id=None, provenance=None),
        meta=meta,
    )
    refused("without its provenance class", _changed_fill(ledgers, provenance=None), meta=meta)
    # the older record-sourced 5D runs still store, and their records are still checked
    recorded = run_cohort(specs, SESSIONS, brain_run["bars"], hz, rules)
    assert store.persist_run(db, "run-hz", recorded, rules).created["sim_fills"] > 0
    refused("does not exist for this stock", _changed_fill(recorded, record_id=987_654_321))
    refused(
        "provenance class but cites no stored prediction",
        _changed_fill(recorded, provenance="unverified"),
        meta=meta,
    )


# ------------------------------------------------------------------------------------------------- isolation


def _fingerprint(db) -> dict[str, tuple]:
    out = {}
    for table in APP_TABLES:
        out[table] = tuple(
            db.execute(
                text(
                    f"SELECT count(*), md5(coalesce(string_agg(t::text, '|' ORDER BY t::text), '')) FROM {table} t"
                )
            ).one()
        )
    return out


def test_storing_a_brain_plan_run_touches_no_app_table(brain_run):
    db = brain_run["db"]
    before = _fingerprint(db)
    _persist(brain_run)
    _persist(brain_run)
    db.flush()
    assert _fingerprint(db) == before
