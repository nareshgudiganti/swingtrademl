"""#697 L3: one outcome rule for every horizon; M09 grades each horizon record by its own horizon and policy,
and M15 tracks a horizon's practice trade over its own window. Synthetic data only.

The rule (brain/horizons/evaluate.py): entry at the open of the first session after the decision, stop checked
before target, closed at the last session's close; the result is stated after costs.
"""

from __future__ import annotations

import importlib.util
from contextlib import contextmanager
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, select, text

from swing_trade_ml.brain import horizon_outcomes as ho
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import next_trading_day
from swing_trade_ml.db.models.brain import (
    BrainDecision,
    BrainHorizonDecision,
    BrainHorizonOutcome,
    BrainRun,
    BrainTrack,
)
from swing_trade_ml.db.models.market import Candle, Instrument

IST = ZoneInfo("Asia/Kolkata")
BACKEND = Path(__file__).resolve().parents[1]
SIGNAL = date(2026, 9, 1)  # a Tuesday
EVENING = datetime.combine(SIGNAL, time(18, 0), tzinfo=IST)
RULES = {
    5: (0.02, 0.04, "h5-policy-v1"),
    10: (0.06, 0.035, "h10-policy-v1"),
    15: (0.08, 0.04, "h15-policy-v1"),
}


def sessions(n: int, after: date = SIGNAL) -> list[date]:
    out, day = [], after
    for _ in range(n):
        day = next_trading_day(day)
        out.append(day)
    return out


def candles(db, symbol: str, token: int, rows: dict[date, tuple[float, float, float, float]]) -> None:
    inst = Instrument(instrument_token=token, tradingsymbol=symbol, exchange="NSE", is_active=True)
    db.add(inst)
    db.flush()
    for day, (o, h, low, c) in rows.items():
        ts = datetime.combine(day, time(0, 0), tzinfo=IST)
        db.add(
            Candle(
                instrument_id=inst.id, interval="day", ts=ts, open=o, high=h, low=low, close=c, volume=1000
            )
        )
    db.flush()


def flat(days: list[date], price: float = 100.0) -> dict:
    return dict.fromkeys(days, (price, price * 1.005, price * 0.995, price))


def run_row(db, run_id: str, *, as_of=EVENING, kind="nightly", live=True, status="done") -> None:
    db.add(
        BrainRun(id=run_id, kind=kind, as_of=as_of, book="paper", live=live, started_at=as_of, status=status)
    )
    db.flush()


def record(db, run_id: str, symbol: str, horizon: int, state="decided", word="TRADE", **changes):
    target, stop, code = RULES[horizon]
    values = {
        "run_id": run_id,
        "symbol": symbol,
        "horizon_days": horizon,
        "prediction_id": f"{run_id}:idea:{symbol}:{horizon}d",
        "state": state,
        "state_reason": "x",
        "word": word if state == "decided" else None,
        "score": 0.9,
        "model_name": f"m{horizon}",
        "model_version": "v1",
        "policy_code": code,
        "target_pct": target,
        "stop_pct": stop,
    }
    row = BrainHorizonDecision(**{**values, **changes})
    db.add(row)
    db.flush()
    return row


def outcomes(db) -> dict[int, BrainHorizonOutcome]:
    rows = db.execute(
        select(BrainHorizonDecision.horizon_days, BrainHorizonOutcome).join(
            BrainHorizonOutcome, BrainHorizonOutcome.horizon_decision_id == BrainHorizonDecision.id
        )
    ).all()
    return dict(rows)


@pytest.fixture()
def switched_on(monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_MULTI_HORIZON", True)


# --- the switch ------------------------------------------------------------


def test_switch_off_grades_nothing(db_session, monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_MULTI_HORIZON", False)
    days = sessions(15)
    candles(db_session, "AAA", 970001, flat(days))
    run_row(db_session, "r1")
    record(db_session, "r1", "AAA", 5)
    assert ho.grade_if_enabled(db_session, now=datetime.combine(days[-1], time(18), tzinfo=IST)) is None
    assert outcomes(db_session) == {}


# --- one rule, each record's own horizon and policy ----------------------


def test_each_horizon_is_graded_over_its_own_window_and_rule(db_session, switched_on):
    days = sessions(15)
    rows = flat(days)
    rows[days[6]] = (101.0, 107.0, 100.5, 106.5)  # session 7: +7%, past 5D, a 10D target, short of 15D's
    candles(db_session, "AAA", 970002, rows)
    run_row(db_session, "r1")
    for horizon in (5, 10, 15):
        record(db_session, "r1", "AAA", horizon)

    assert ho.grade_pending(db_session, days[-1]) == 3

    got = outcomes(db_session)
    assert [got[h].exit_reason for h in (5, 10, 15)] == ["time", "target", "time"]
    assert [got[h].label for h in (5, 10, 15)] == [0, 1, 0]
    assert [got[h].exit_session for h in (5, 10, 15)] == [days[4], days[6], days[14]]
    assert got[10].gross_return == pytest.approx(0.06)
    assert got[15].gross_return == pytest.approx(0.0)
    assert {o.entry_session for o in got.values()} == {days[0]}
    assert {o.input_session for o in got.values()} == {SIGNAL}
    assert {o.rule_version for o in got.values()} == {ho.RULE_VERSION}


def test_costs_are_taken_off_and_entry_is_the_next_open(db_session, switched_on):
    days = sessions(5)
    rows = flat(days)
    rows[days[0]] = (200.0, 205.0, 199.0, 204.0)  # entry 200; +2.5% touches the 5D target
    candles(db_session, "AAA", 970003, rows)
    run_row(db_session, "r1")
    record(db_session, "r1", "AAA", 5)
    ho.grade_pending(db_session, days[0])
    got = outcomes(db_session)[5]
    assert (got.entry_price, got.exit_reason) == (200.0, "target")
    assert got.exit_price == pytest.approx(204.0)
    assert got.cost_return > 0
    assert got.net_return == pytest.approx(got.gross_return - got.cost_return)


def test_stop_is_checked_first_and_a_gap_through_it_fills_at_the_open(db_session, switched_on):
    days = sessions(5)
    both = flat(days)
    both[days[1]] = (100.0, 103.0, 95.0, 100.0)  # touches +2% and -4%: counts as the stop
    candles(db_session, "AAA", 970004, both)
    gap = flat(days)
    gap[days[1]] = (90.0, 91.0, 89.0, 90.0)  # opens far below the -4% line
    candles(db_session, "BBB", 970005, gap)
    run_row(db_session, "r1")
    a = record(db_session, "r1", "AAA", 5)
    b = record(db_session, "r1", "BBB", 5)
    ho.grade_pending(db_session, days[-1])
    got = {r.horizon_decision_id: r for r in db_session.execute(select(BrainHorizonOutcome)).scalars()}
    assert (got[a.id].exit_reason, got[a.id].label) == ("stop", 0)
    assert got[a.id].gross_return == pytest.approx(-0.04)
    assert got[b.id].gross_return == pytest.approx(-0.10)


@pytest.mark.parametrize(
    "as_of, entry",
    [
        (datetime.combine(SIGNAL, time(8, 0), tzinfo=IST), SIGNAL),  # before the open: that day's open
        (datetime.combine(SIGNAL, time(14, 0), tzinfo=IST), sessions(1)[0]),  # never an earlier price
        (EVENING, sessions(1)[0]),
    ],
)
def test_entry_is_never_before_the_decision(as_of, entry):
    assert ho.entry_session(as_of) == entry


def test_unfinished_stays_ungraded_and_is_graded_once_later(db_session, switched_on):
    days = sessions(5)
    candles(db_session, "AAA", 970006, flat(days))
    run_row(db_session, "r1")
    record(db_session, "r1", "AAA", 5)
    assert ho.grade_pending(db_session, days[3]) == 0
    assert outcomes(db_session) == {}
    assert ho.grade_pending(db_session, days[4]) == 1
    first = outcomes(db_session)[5].id
    assert ho.grade_pending(db_session, days[4]) == 0
    assert outcomes(db_session)[5].id == first


def test_a_real_gap_is_unmeasurable_never_a_result(db_session, switched_on):
    days = sessions(5)
    candles(db_session, "AAA", 970007, flat([days[0], days[2]]))  # session 2 is missing
    run_row(db_session, "r1")
    record(db_session, "r1", "AAA", 5)
    ho.grade_pending(db_session, days[-1])
    got = outcomes(db_session)[5]
    assert (got.status, got.label, got.net_return) == ("unmeasurable", None, None)


@pytest.mark.parametrize(
    "run_changes, record_changes",
    [
        ({"live": False}, {}),
        ({"kind": "why"}, {}),
        ({"status": "superseded"}, {}),
        ({}, {"state": "missing", "score": None}),
        ({}, {"state": "incompatible"}),
        ({}, {"state": "no_policy", "policy_code": None, "target_pct": None, "stop_pct": None}),
    ],
)
def test_only_live_nightly_evidence_for_the_horizon_is_graded(
    db_session, switched_on, run_changes, record_changes
):
    days = sessions(5)
    candles(db_session, "AAA", 970008, flat(days))
    run_row(db_session, "r1", **run_changes)
    record(db_session, "r1", "AAA", 5, **record_changes)
    assert ho.grade_pending(db_session, days[-1]) == 0


def test_the_experiments_decisions_are_not_touched(db_session, switched_on):
    days = sessions(15)
    candles(db_session, "AAA", 970009, flat(days))
    run_row(db_session, "r1")
    experiment = BrainDecision(run_id="r1", symbol="AAA", kind="idea", word="TRADE", reasons=["r"])
    db_session.add(experiment)
    record(db_session, "r1", "AAA", 5)
    ho.grade_if_enabled(db_session, now=datetime.combine(days[-1], time(18), tzinfo=IST))
    db_session.refresh(experiment)
    assert (experiment.outcome, experiment.outcome_return, experiment.resolved_on) == (None, None, None)


# --- M09: learning per horizon --------------------------------------------


def test_report_never_pools_horizons_or_models_and_counts_a_stock_once_a_day(db_session, switched_on):
    days = sessions(15)
    rows = flat(days)
    rows[days[1]] = (101.0, 103.0, 100.0, 102.0)  # +3%: a 5D target only
    candles(db_session, "AAA", 970010, rows)
    run_row(db_session, "r1")
    record(db_session, "r1", "AAA", 5)
    record(db_session, "r1", "AAA", 15, state="research_only")
    run_row(db_session, "r2", as_of=datetime.combine(SIGNAL, time(19, 0), tzinfo=IST))
    record(db_session, "r2", "AAA", 5)  # the same stock, day, horizon and model again
    ho.grade_pending(db_session, days[-1])

    report = ho.horizon_report(db_session)

    groups = {(g["horizon_days"], g["model_name"], g["state"]): g for g in report["groups"]}
    assert set(groups) == {(5, "m5", "decided"), (15, "m15", "research_only")}
    five = groups[5, "m5", "decided"]
    assert (five["n"], five["hit_rate"], five["policy_code"]) == (1, 1.0, "h5-policy-v1")
    assert five["avg_r"] == pytest.approx(five["avg_net_return"] / 0.04)
    assert "too few" in five["note"]
    assert "risk" in report["caveat"]
    assert not any("word" in g for g in report["groups"])  # words inherit another score's risk answer


# --- M15: a practice trade over its own horizon --------------------------


def test_tracking_follows_each_trades_own_horizon(db_session, switched_on):
    days = sessions(8)
    rows = flat(days)
    rows[days[7]] = (101.0, 101.5, 100.5, 101.0)
    candles(db_session, "AAA", 970011, rows)
    candles(db_session, "BBB", 970012, flat(days))
    run_row(db_session, "r1")
    for horizon in (5, 10, 15):
        record(db_session, "r1", "AAA", horizon)
    record(db_session, "r1", "BBB", 10, word="WATCH")  # not a trade: not tracked

    got = {t["horizon_days"]: t for t in ho.open_trades(db_session, days[7])}

    assert set(got) == {10, 15}  # the 5-session trade is over by day 8
    assert {t["symbol"] for t in got.values()} == {"AAA"}
    assert (got[10]["day_n"], got[15]["day_n"]) == (8, 8)
    assert got[10]["reason"].startswith("Day 8 of up to 10: +1.0%")
    assert got[15]["reason"].startswith("Day 8 of up to 15: +1.0%")
    assert (got[10]["target"], got[10]["stop"]) == (106.0, 96.5)
    assert db_session.execute(select(BrainTrack)).first() is None  # real holdings' tracks untouched


def test_tracking_is_empty_with_the_switch_off(db_session, monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_MULTI_HORIZON", False)
    days = sessions(3)
    candles(db_session, "AAA", 970013, flat(days))
    run_row(db_session, "r1")
    record(db_session, "r1", "AAA", 10)
    assert ho.open_trades(db_session, days[-1]) == []


# --- #697 T3: the owner report has a caller for unfinished trades ---------


def test_the_owner_report_lists_unfinished_trades_in_their_own_window(db_session, monkeypatch, capsys):
    from swing_trade_ml import cli
    from swing_trade_ml.services import trial_seal

    seen = []
    row = {
        "symbol": "AAA",
        "horizon_days": 10,
        "policy_code": "h10-policy-v1",
        "reason": "Day 3 of up to 10: +1.0%",
    }
    monkeypatch.setattr(ho, "open_trades", lambda db, upto: seen.append(upto) or [row])
    monkeypatch.setattr(trial_seal, "SEALED", False)
    monkeypatch.setattr(settings, "BRAIN_MULTI_HORIZON", True)
    cli._grade_horizons(db_session, None)
    out = capsys.readouterr().out
    assert len(seen) == 1 and "AAA 10d (h10-policy-v1): Day 3 of up to 10: +1.0%" in out

    seen.clear()
    monkeypatch.setattr(trial_seal, "SEALED", True)  # sealed trial: nothing result-like is printed
    cli._grade_horizons(db_session, None)
    assert seen == [] and "AAA" not in capsys.readouterr().out

    monkeypatch.setattr(trial_seal, "SEALED", False)
    monkeypatch.setattr(settings, "BRAIN_MULTI_HORIZON", False)  # switch off: silent, nothing read
    cli._grade_horizons(db_session, None)
    assert seen == [] and capsys.readouterr().out == ""


# --- the weekly job ------------------------------------------------------


def test_the_weekly_job_grades_horizons_only_when_switched_on(db_session, monkeypatch):
    from swing_trade_ml.brain.modules.m09_learn import learn
    from swing_trade_ml.workers import jobs

    @contextmanager
    def scope():
        yield db_session

    calls, errors = [], []
    monkeypatch.setattr(jobs, "session_scope", scope)
    monkeypatch.setattr(jobs, "_report_error", lambda name, exc: errors.append(name))
    monkeypatch.setattr(learn, "run_learning", lambda db: {"n_scored": 0, "new_proposals": []})
    monkeypatch.setattr(ho, "grade_pending", lambda db, upto: calls.append(upto) or 0)
    monkeypatch.setattr(settings, "BRAIN_MULTI_HORIZON", False)
    jobs.job_brain_learn()
    assert calls == []
    monkeypatch.setattr(settings, "BRAIN_MULTI_HORIZON", True)
    jobs.job_brain_learn()
    assert len(calls) == 1 and errors == []


# --- migration -------------------------------------------------------------


def test_migration_adds_one_table_and_downgrades(db_engine):
    path = next((BACKEND / "alembic" / "versions").glob("*_brain_horizon_outcomes.py"))
    spec = importlib.util.spec_from_file_location("brainhzout_mig", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert (mig.revision, mig.down_revision) == ("brainhzout01", "brainhz01")
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    assert len(ScriptDirectory.from_config(config).get_heads()) == 1

    schema = "mig_brainhzout_test"
    with db_engine.connect() as connection:
        transaction = connection.begin()
        try:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))
            connection.execute(text("CREATE TABLE brain_horizon_decisions (id bigint primary key)"))
            with Operations.context(MigrationContext.configure(connection)):
                mig.upgrade()
            created = inspect(connection).get_columns(mig.TABLE, schema=schema)
            table = BrainHorizonOutcome.__table__
            assert {c["name"]: c["nullable"] for c in created} == {c.name: c.nullable for c in table.columns}
            with Operations.context(MigrationContext.configure(connection)):
                mig.downgrade()
            assert inspect(connection).get_table_names(schema=schema) == ["brain_horizon_decisions"]
        finally:
            transaction.rollback()
