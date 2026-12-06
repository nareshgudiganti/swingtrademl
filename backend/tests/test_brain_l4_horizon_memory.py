"""#697 L4: memory and evidence per horizon. Synthetic data only.

Each horizon recalls cases graded under its own rule, known by the run's date; its stock profile and score
evidence are its own too. Nothing is borrowed from another horizon, and the experiment's rows do not change.
"""

# ruff: noqa: F811 — `validated` is an imported pytest fixture
from __future__ import annotations

import importlib.util
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import func, inspect, select, text

from brain_fakes import (
    AS_OF,
    FakeReader,
    allow_all_risk_gate,
    fresh_quality,
    make_module,
    normal_market_judge,
    registry,
    request,
)
from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain import horizon_memory, score_evidence, service
from swing_trade_ml.brain.horizons.policy import DEFAULT_POLICIES
from swing_trade_ml.brain.module import Mode, Step
from swing_trade_ml.brain.modules.m05_memory import cases as case_rules
from swing_trade_ml.brain.modules.m05_memory import store as memory_store
from swing_trade_ml.brain.modules.m08_decide.module import DecisionEngine
from swing_trade_ml.brain.modules.m12_stock import profile
from swing_trade_ml.brain.reader import IST, DatedReader
from swing_trade_ml.brain.runner import execute
from swing_trade_ml.core.config import settings
from swing_trade_ml.db.models.brain import BrainExperience, BrainHorizonDecision, BrainHorizonExperience
from test_brain_l1_horizons import entry, opinion, validated  # noqa: F401 — validated is a fixture

BACKEND = Path(__file__).resolve().parents[1]
TODAY = AS_OF.astimezone(IST).date()


def _sessions_ending(end, n):
    """The last `n` exchange sessions up to `end` on the app's own calendar (holidays are not sessions)."""
    from swing_trade_ml.core.market_session import is_trading_day, previous_trading_day

    out = [end if is_trading_day(end) else previous_trading_day(end)]
    while len(out) < n:
        out.append(previous_trading_day(out[-1]))
    return out[::-1]


def bars(n=320, step=0.004, end=TODAY) -> pd.DataFrame:
    """A steady climb: +0.4% a day, so +2% comes within 5 days but +8% does not within 15."""
    days = _sessions_ending(end, n)
    close = 100.0 * (1 + step) ** np.arange(n)
    return pd.DataFrame(
        {"day": days, "open": close, "high": close * 1.001, "low": close * 0.999, "close": close,
         "volume": np.full(n, 1000.0)}
    )  # fmt: skip


def test_outcomes_use_the_horizons_own_rule():
    b = bars()
    five = case_rules.barrier_outcomes(b, horizon=5, target=0.02, stop=0.04)
    fifteen = case_rules.barrier_outcomes(b)
    assert len(five) == len(b) - 5 and len(fifteen) == len(b) - 15
    assert set(five["outcome"]) == {"target"} and set(fifteen["outcome"]) == {"timeout"}
    assert {len(p) for p in five["path"]} == {5}


def test_the_default_rule_is_still_the_experiments():
    b = bars()
    explicit = case_rules.barrier_outcomes(b, horizon=15, target=0.08, stop=0.04)
    pd.testing.assert_frame_equal(case_rules.barrier_outcomes(b), explicit)


def test_the_profile_line_states_the_horizon_it_measured():
    assert "reached +2% within 5 trading days" in profile.profile_line(bars(), target=0.02, horizon=5)
    assert "reached +8% within 15 trading days" in profile.profile_line(bars())
    assert profile.profile_line(bars()).startswith(horizon_memory.PROFILE_PREFIX)


class HistoryReader(FakeReader):
    """FakeReader with synthetic bars and a market series."""

    def dated_bars(self, symbol):
        return bars()

    def ohlcv(self, symbol, n=400):
        b = bars().tail(n).reset_index(drop=True)
        return b.rename(columns={"day": "ts"})

    def horizon_experience(self, horizon, target, stop):
        b = bars()
        labels = pd.Series("calm", index=b["day"])
        found = case_rules.build_cases("OLD", b, labels, horizon=horizon, target=target, stop=stop)
        return found[found["outcome_day"] <= TODAY]


def _memory_modules(m05=True, m12=True):
    situation = c.Situation(scope="market", subject="NIFTY", label="calm", confidence=1.0, evidence=("x",))
    out = [make_module("M04", Step.RECOGNISE, writes=("Situation@1",),
                       run=lambda v: c.Contribution(situations=(situation,)))]  # fmt: skip
    if m05:
        out.append(make_module("M05", Step.REMEMBER, writes=()))
    if m12:
        line = profile.profile_line(bars())
        setup = c.Opinion(source="setup", symbol="ABC", stance=0.0, confidence=0.3, reasons=(line,))
        out.append(make_module("M12", Step.RECOGNISE, writes=("Opinion@1",),
                               run=lambda v: c.Contribution(opinions=(setup,))))  # fmt: skip
    return out


def run(*opinions, multi=True, modes=None, reader=None):
    source = make_module(
        "M99", Step.REASON, writes=("Opinion@1",), run=lambda v: c.Contribution(opinions=opinions)
    )
    modules = [fresh_quality(), normal_market_judge(), allow_all_risk_gate(), source, DecisionEngine]
    req = replace(request(universe=("ABC",)), multi_horizon=multi)
    reader = reader or HistoryReader(symbols=("ABC",))
    return execute(
        req, reader, registry(*modules, *_memory_modules()), modes or {"M05": Mode.ON, "M12": Mode.ON}
    )


def test_each_horizon_recalls_its_own_cases(validated):
    validated(entry(5), entry(10), entry(15))
    ctx = run(opinion(5), opinion(10), opinion(15))
    five, fifteen = ctx.horizon_recalls["ABC", 5], ctx.horizon_recalls["ABC", 15]
    assert five.recall.hit_rate == 1.0 and fifteen.recall.hit_rate == 0.0 and five.used
    assert "reached +2% before -4% in 100%" in ctx.horizon_decisions["ABC", 5].decision.evidence_text
    assert ctx.horizon_decisions["ABC", 5].memory["target_pct"] == 0.02
    assert ctx.horizon_decisions["ABC", 15].memory["horizon_days"] == 15


def test_the_15_day_reliability_figure_is_not_borrowed(validated):
    ctx = run(opinion(5))
    assert ctx.horizon_recalls["ABC", 5].recall.honest_hit_rate is None
    assert ctx.horizon_recalls["ABC", 5].recall.honest_mean_return is None
    assert ctx.horizon_recalls["ABC", 15].recall.honest_hit_rate is not None


def test_memory_in_trial_is_recorded_but_not_used(validated):
    validated(entry(5))
    ctx = run(opinion(5), modes={"M05": Mode.SHADOW, "M12": Mode.ON})
    record = ctx.horizon_decisions["ABC", 5]
    assert record.memory["used"] is False
    assert "Similar cases:" not in record.decision.evidence_text


def test_memory_switched_off_records_nothing(validated):
    validated(entry(5))
    ctx = run(opinion(5), modes={"M05": Mode.OFF, "M12": Mode.ON})
    assert ctx.horizon_recalls == {} and ctx.horizon_decisions["ABC", 5].memory is None


def test_each_horizon_card_carries_only_its_own_profile_line(validated):
    validated(entry(5))
    reasons = run(opinion(5)).horizon_decisions["ABC", 5].decision.reasons
    lines = [r for r in reasons if r.startswith(horizon_memory.PROFILE_PREFIX)]
    assert len(lines) == 1 and "+2% within 5 trading days" in lines[0]


def test_the_experiment_is_the_same_with_the_switch_on_or_off(validated):
    on, off = run(opinion(15), multi=True), run(opinion(15), multi=False)
    assert off.horizon_recalls == {} and off.horizon_profiles == {}
    assert on.decisions == off.decisions and on.recalls == off.recalls
    assert on.opinions == off.opinions


def test_a_broken_memory_pass_never_changes_the_run(validated):
    class Broken(HistoryReader):
        def horizon_experience(self, *a):
            raise RuntimeError("x")

    ctx = run(opinion(5), reader=Broken(symbols=("ABC",)))
    assert ctx.horizon_recalls == {}
    assert ctx.decisions == run(opinion(5), multi=False).decisions
    assert {h for _, h in ctx.horizon_decisions} == {5, 10, 15}


# --- storage ---------------------------------------------------------------------------------------


class CandleSource:
    def __init__(self, b):
        self.b = b

    def universe(self):
        return ("ABC",)

    def dated_bars(self, symbol):
        return self.b

    def dated_closes(self, symbol):
        return pd.Series(self.b["close"].to_numpy(), index=self.b["day"])


def test_rebuild_stores_each_horizon_apart_and_leaves_the_experiment_table_alone(db_session):
    before = db_session.scalar(select(func.count()).select_from(BrainExperience))
    assert horizon_memory.rebuild_from_reader(db_session, CandleSource(bars())) > 0
    again = horizon_memory.rebuild_from_reader(db_session, CandleSource(bars()))
    t = BrainHorizonExperience
    rows = db_session.execute(
        select(t.horizon_days, t.target_pct, t.stop_pct, func.count()).group_by(
            t.horizon_days, t.target_pct, t.stop_pct
        )
    ).all()
    assert {(h, tp, sp) for h, tp, sp, _ in rows} == {
        (p.horizon, p.target_pct, p.stop_pct) for p in DEFAULT_POLICIES.values()
    }
    assert sum(n for *_, n in rows) == again
    assert db_session.scalar(select(func.count()).select_from(BrainExperience)) == before


def test_reading_is_bounded_by_the_run_date_and_the_exact_rule(db_session):
    horizon_memory.rebuild_from_reader(db_session, CandleSource(bars()))
    past = AS_OF - timedelta(days=60)
    found = DatedReader(db_session, past, live=False).horizon_experience(5, 0.02, 0.04)
    assert len(found) and found["outcome_day"].max() <= past.astimezone(IST).date()
    assert {len(p) for p in found["path"]} == {5}
    reader = DatedReader(db_session, AS_OF, live=False)
    assert reader.horizon_experience(5, 0.03, 0.04).empty  # another rule's cases are never lent


def test_horizon_memory_and_score_evidence_are_stored_with_the_record(db_session, validated):
    validated(entry(5))
    ctx = run(opinion(5))
    ctx = replace(ctx, request=replace(ctx.request, run_id="l4"))
    service._store(db_session, ctx, registry(DecisionEngine), {}, 0)
    row = db_session.execute(
        select(BrainHorizonDecision).where(
            BrainHorizonDecision.run_id == "l4", BrainHorizonDecision.horizon_days == 5
        )
    ).scalar_one()
    assert row.memory["horizon_days"] == 5 and row.memory["used"] is True
    assert row.score_evidence["status"] == "none"
    assert row.score_evidence["horizon_evidence"]["status"] == "missing"  # #697 T4: no 5-day evidence on file


# --- score evidence ---------------------------------------------------------------------------------


def _identity(horizon):
    p = DEFAULT_POLICIES[horizon]
    return {
        "model_id": 7, "name": "m", "version": "v1", "label_kind": "barrier", "horizon_days": horizon,
        "target_return": p.target_pct, "stop_return": p.stop_pct,
    }  # fmt: skip


def test_the_15_day_evidence_is_never_lent_to_another_horizon():
    for horizon in (5, 10):
        p = DEFAULT_POLICIES[horizon]
        choice = score_evidence.evidence_for_rule(_identity(horizon), horizon, p.target_pct, p.stop_pct)
        assert choice.status == "none" and choice.evidence is None
    other = score_evidence.evidence_for_rule(_identity(15), 15, 0.10, 0.04)
    assert other.evidence is None


def test_a_horizons_own_evidence_file_is_matched_to_its_model(tmp_path, monkeypatch):
    rows = [
        {"fold": f"w{i % 4}", "end": "2026-01-01", "day": f"2026-01-{1 + i % 28:02d}", "p": 0.5, "hit": i % 2}
        for i in range(400)
    ]
    applies = score_evidence.applies_to(5, 0.02, 0.04)
    built = score_evidence.build(
        rows, "2026-12-05", {**_identity(5), "protocol": "synthetic"}, applies=applies, rule="+2% in 5"
    )
    path = tmp_path / "five.json"
    path.write_text(__import__("json").dumps(built), encoding="utf-8")
    monkeypatch.setitem(score_evidence.EVIDENCE_FILES, 5, path)
    assert score_evidence.evidence_for_rule(_identity(5), 5, 0.02, 0.04).status == "match"
    other = {**_identity(5), "model_id": 8}
    assert score_evidence.evidence_for_rule(other, 5, 0.02, 0.04).status == "other_model"


# --- migration ---------------------------------------------------------------------------------------


def _migration(pattern):
    path = next((BACKEND / "alembic" / "versions").glob(pattern))
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_is_additive_and_reversible(db_engine):
    first = _migration("*_brain_horizon_decisions.py")
    mig = _migration("*_brain_horizon_memory.py")
    assert (mig.revision, mig.down_revision) == ("brainhzmem01", "pospolicy01")
    with db_engine.connect() as connection:
        transaction = connection.begin()
        try:
            connection.execute(text('CREATE SCHEMA "mig_hzmem_test"'))
            connection.execute(text('SET LOCAL search_path TO "mig_hzmem_test"'))
            connection.execute(text("CREATE TABLE brain_runs (id varchar(40) primary key)"))

            def columns(table):
                found = inspect(connection).get_columns(table, schema="mig_hzmem_test")
                return {col["name"]: col["nullable"] for col in found}

            with Operations.context(MigrationContext.configure(connection)):
                first.upgrade()
            before = columns("brain_horizon_decisions")
            with Operations.context(MigrationContext.configure(connection)):
                mig.upgrade()
            for model in (BrainHorizonDecision, BrainHorizonExperience):
                table = model.__table__
                assert columns(table.name) == {col.name: col.nullable for col in table.columns}
            with Operations.context(MigrationContext.configure(connection)):
                mig.downgrade()
            assert columns("brain_horizon_decisions") == before
            names = set(inspect(connection).get_table_names(schema="mig_hzmem_test"))
            assert names == {"brain_runs", "brain_horizon_decisions"}
        finally:
            transaction.rollback()


@pytest.mark.parametrize("on", [True, False])
def test_the_nightly_rebuild_of_horizon_cases_follows_the_switch(db_session, monkeypatch, on):
    called = []
    monkeypatch.setattr(settings, "BRAIN_MULTI_HORIZON", on)
    monkeypatch.setattr(horizon_memory, "rebuild_from_reader", lambda db, reader: called.append(1))
    monkeypatch.setattr(memory_store, "rebuild_from_reader", lambda db, reader: None)
    m05 = make_module("M05", Step.REMEMBER)
    service._sync_episodes(db_session, CandleSource(bars()), registry(m05), {})
    assert called == ([1] if on else [])


# --- #697 T2: past cases are graded by the live records' rule (brain/horizon_outcomes.py) ----------------


def _bars_from(opens, highs, lows, closes):
    days = _sessions_ending(date(2026, 3, 31), len(closes))
    return pd.DataFrame({"day": days, "open": opens, "high": highs, "low": lows, "close": closes})


def test_past_cases_enter_at_the_next_open_not_the_close():
    # day 0 closes 100, day 1 opens 110: a +2% target is measured from 110, so day 1's high 111 is no hit.
    b = _bars_from(
        [100, 110, 110, 110, 110, 110, 110],
        [100, 111, 111, 111, 111, 111, 111],
        [100, 109, 109, 109, 109, 109, 109],
        [100, 110, 110, 110, 110, 110, 110],
    )
    got = horizon_memory.graded_outcomes(b, horizon=5, target=0.02, stop=0.04)
    first = got.iloc[0]
    assert first["outcome"] == "timeout" and first["exit_return"] == pytest.approx(0.0)
    assert first["days"] == 5 and first["path"][0] == pytest.approx(0.0)


def test_past_cases_check_the_stop_first_and_fill_a_gap_at_the_open():
    # entry open 100; session 2 opens at 90 (below the 96 stop) and also reaches the target: the stop wins,
    # filled at the open.
    b = _bars_from(
        [100, 100, 90, 100, 100, 100, 100],
        [100, 101, 130, 101, 101, 101, 101],
        [100, 99, 89, 99, 99, 99, 99],
        [100, 100, 95, 100, 100, 100, 100],
    )
    first = horizon_memory.graded_outcomes(b, horizon=5, target=0.02, stop=0.04).iloc[0]
    assert first["outcome"] == "stop" and first["days"] == 2
    assert first["exit_return"] == pytest.approx(-0.10)


def test_a_missing_candle_is_not_a_session_and_its_cases_are_skipped():
    # Session 3 has no candle. The stock's own bar list would count the next bar as session 3 and grade the
    # case; the trading calendar says session 3 is missing, so the case is unmeasurable and left out.
    closes = [100.0] * 12
    full = _bars_from(closes, [101.0] * 12, [99.0] * 12, closes)
    cut = full.drop(index=3).reset_index(drop=True)
    days = list(full["day"])
    assert len(horizon_memory.graded_outcomes(full, 5, 0.02, 0.04)) == 7
    got = horizon_memory.graded_outcomes(cut, 5, 0.02, 0.04)
    # a signal whose five sessions include the missing day (signals on sessions 0..2) cannot be graded
    assert not ({days[0], days[1], days[2]} & set(got["day"]))
    assert days[3] not in set(got["day"])  # no candle, so no case of its own either
    assert set(got["day"]) == set(days[4:7])  # the rest still are


def test_past_cases_and_live_records_agree_on_every_exit_on_the_calendar():
    from swing_trade_ml.brain import horizon_outcomes as ho
    from swing_trade_ml.brain.horizons.evaluate import evaluate_record
    from swing_trade_ml.brain.horizons.workflow import HorizonRecord

    rng = np.random.default_rng(3)
    close = 100 * np.cumprod(1 + rng.normal(0, 0.02, 80))
    opens = close * (1 + rng.normal(0, 0.01, 80))
    b = _bars_from(opens, np.maximum(opens, close) * 1.01, np.minimum(opens, close) * 0.99, close)
    b = b.drop(index=[20, 21, 50]).reset_index(drop=True)  # gaps in the series
    by_day = {d: (o, h, lo, c) for d, o, h, lo, c in zip(b.day, b.open, b.high, b.low, b.close, strict=True)}
    last = b["day"].iloc[-1]
    for horizon, target, stop in ((5, 0.02, 0.04), (10, 0.06, 0.035), (15, 0.08, 0.04)):
        got = horizon_memory.graded_outcomes(b, horizon, target, stop)
        assert len(got) > 20
        for _, case in got.iterrows():
            rec = HorizonRecord(
                horizon, "X", case["day"], None, "TRADE", "", target_pct=target, stop_pct=stop
            )
            res = evaluate_record(rec, ho._sessions(case["day"], horizon), by_day, as_of=last)
            assert res.status == "complete"
            o, _, _, c = by_day[res.exit_session]
            expect = ho.exit_price(res.entry_price, o, c, res.exit_reason, target, stop) / res.entry_price - 1
            assert case["exit_return"] == pytest.approx(expect)
            assert case["outcome_day"] == res.exit_session
        # and no gap-spanning case slipped in: every graded case has a candle on each of its sessions
        for _, case in got.iterrows():
            assert all(d in by_day for d in ho._sessions(case["day"], horizon)[1:])
