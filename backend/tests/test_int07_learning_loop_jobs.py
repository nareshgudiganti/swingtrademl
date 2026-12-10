# ruff: noqa: E501 (long plain-English test text)
"""INT-07: the learning loop through the REAL scheduled job functions, in the order the schedule runs them.

    job_brain_nightly -> job_evaluate_signals -> job_brain_learn   (outcome grading, drift row, proposals)

#779 proved the chain by calling the functions directly and #843 ran `job_evaluate_signals` and `job_brain_learn`
each on their own. This is the one missing piece: all three wrappers, one after the other, on fictional data, with
the real nightly run in front, and a check that the whole chain is read-only toward production settings.

What is real: the three job wrappers, the brain's nightly run (real modules on a fictional watchlist), the signal
scorer, the M09 grader, the drift check and the proposal rules. What is set up by the test: fictional stocks and
bars, one past nightly run holding a TRADE idea (no model is validated, so the live nightly run produces no
buyable idea on fictional data), the model row, the learnt-feature reference and 30 finished ideas.
All dates are relative to today because the wrappers read the clock; data lives in the rolled-back test transaction.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from brain_m18_fixtures import brain_strategy, decision, instrument, no_broker, run, signal
from swing_trade_ml.brain import service
from swing_trade_ml.brain.modules.m02_perception.snapshot import feature_set_version
from swing_trade_ml.brain.modules.m09_learn import drift as drift_mod
from swing_trade_ml.brain.modules.m09_learn import store
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import next_trading_day, previous_trading_day
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.market import Candle
from swing_trade_ml.db.models.trading import Order, Position
from swing_trade_ml.workers import jobs
from test_feedback_loop_e2e_773 import QUIET, _active_model, _plant_bars

# test_feedback_loop_e2e_773 and brain_m18_fixtures share the one `candle` helper through _plant_bars.


@pytest.fixture()
def same_session(db_session, monkeypatch):
    @contextmanager
    def scope():
        yield db_session

    monkeypatch.setattr(jobs, "session_scope", scope)
    # The nightly job normally waits for the day's scan record (a local scheduler file). Run its real body directly
    # so this test neither reads nor writes that file.
    monkeypatch.setattr(jobs, "run_followup", lambda name: jobs.FOLLOWUP_BODIES[name]())
    return db_session


def _sessions_ago(n: int) -> date:
    day = datetime.now(UTC).astimezone().date()
    for _ in range(n):
        day = previous_trading_day(day)
    return day


def _plant_drift(db, monkeypatch) -> None:
    """RSI jumped to 80-95 while the model learnt 40-60 (same plan as #779); the other feature is steady."""
    from swing_trade_ml.db.models.brain import FeatureSnapshot  # local: only this test plants snapshots

    reference = pd.DataFrame(
        {"rsi_14": np.linspace(40, 60, 400), "sma_50_ratio": np.linspace(0.9, 1.1, 400), "day": range(400)}
    )
    monkeypatch.setattr(drift_mod, "_reference_frame", lambda db_, model: reference)
    rsi, sma = np.linspace(80, 95, 80), np.linspace(0.9, 1.1, 80)
    day, n = date(2031, 1, 6), 0
    for _ in range(16):
        for s in range(5):
            db.add(
                FeatureSnapshot(
                    symbol=f"I7D{s}",
                    bar_date=day,
                    feature_set_version=feature_set_version(),
                    close=100.0,
                    features={"rsi_14": float(rsi[n]), "sma_50_ratio": float(sma[n])},
                )
            )
            n += 1
        day = next_trading_day(day)
    db.flush()


def _thirty_finished_ideas(db) -> None:
    plan = [(0.65, "target", 0.08)] * 15 + [(0.65, "stop", -0.04)] * 5 + [(0.60, "stop", -0.04)] * 10
    as_of = datetime.now(UTC) - timedelta(days=45)
    for i, (conf, outcome, ret) in enumerate(plan):
        rid = f"i07-hist-{i}"
        db.add(
            BrainRun(
                id=rid, kind="nightly", as_of=as_of, book="paper", live=True, started_at=as_of, status="done"
            )
        )
        db.flush()
        db.add(
            BrainDecision(
                run_id=rid, symbol=f"I7H{i}", kind="idea", word="TRADE", confidence=conf,
                score_source="model", outcome=outcome, outcome_return=ret, reasons=["r"],
            )
        )  # fmt: skip
    db.flush()


def _settings_snapshot() -> dict:
    return {
        k: getattr(settings, k)
        for k in ("TRADING_MODE", "ML_MIN_CONFIDENCE", "BRAIN_ENABLED", "MAX_PORTFOLIO_DRAWDOWN_PCT")
    }


def test_nightly_then_evaluate_then_learn_through_the_real_jobs(same_session, monkeypatch):
    from swing_trade_ml.ml import predict

    db = same_session
    no_broker(monkeypatch)  # any order attempt fails the test loudly
    monkeypatch.setattr(jobs, "_report_error", lambda name, exc: pytest.fail(f"{name}: {exc}"))
    _active_model(db)
    _plant_drift(db, monkeypatch)
    _thirty_finished_ideas(db)

    # A past nightly run holds one TRADE idea whose stop/target the bars below resolve (target on bar 3).
    day = _sessions_ago(8)
    strategy = brain_strategy(db, name="i07-brain")
    stock = instrument(db, "I7WIN", 979001)
    past = run(db, "i07-past-night", day)
    idea = decision(db, past.id, "I7WIN", confidence=0.65)
    idea.score_source, idea.entry_low, idea.entry_high = "model", 99.0, 101.0
    sig = signal(db, strategy, stock, day)
    _plant_bars(db, stock, day, (QUIET, (105.0, 101.0, 104.0), (108.5, 103.0, 107.0)))
    # Fictional stocks for the live nightly run to look at; no bars before today, so it can find no buy.
    instrument(db, "I7LIVE1", 979002)
    instrument(db, "I7LIVE2", 979003)
    db.flush()

    modes_before = service.load_modes(db)
    settings_before = _settings_snapshot()
    monkeypatch.setattr(predict, "predict_instrument", lambda *a, **k: type("R", (), {"probability": 0.77})())

    # 1. the nightly job: a real run is stored, and nothing is ordered
    jobs.job_brain_nightly()
    tonight = (
        db.query(BrainRun)
        .filter(BrainRun.id != past.id, BrainRun.kind == "nightly", BrainRun.live.is_(True))
        .all()
    )
    assert any(r.status == "done" for r in tonight), [(r.id, r.status, r.error) for r in tonight]

    # The brain's own after-run step already grades a finished idea (target on day 3); the drift row is the weekly job's.
    assert (idea.outcome, round(idea.outcome_return, 4), idea.outcome_days) == ("target", 0.08, 3)
    assert store.latest_learning_run(db) is None

    # 2. the signal scorer grades the idea's signal; 3. the weekly learn job grades the decision and checks drift
    jobs.job_evaluate_signals()
    assert (sig.outcome, round(sig.outcome_pct, 4)) == ("TARGET_HIT", 0.08)
    assert idea.outcome == "target"  # the signal scorer leaves the decision's own grade as it was

    jobs.job_brain_learn()
    db.refresh(idea)
    assert (idea.outcome, round(idea.outcome_return, 4), idea.outcome_days) == ("target", 0.08, 3)

    stored = store.latest_learning_run(db)
    assert stored is not None
    by_feature = {d["feature"]: d for d in stored.drift}
    assert by_feature["rsi_14"]["level"] == "major" and by_feature["sma_50_ratio"]["level"] == "stable"
    assert len(stored.drift_lines) == 1 and stored.drift_lines[0].startswith("Short-term momentum (RSI)")
    assert [p.title for p in store.list_proposals(db, status="open")] == ["Raise the buy level to 65%"]

    # Read-only toward production: no setting, mode, gate or live threshold moved, and no order or position exists.
    assert _settings_snapshot() == settings_before
    assert service.load_modes(db) == modes_before
    assert store.accepted_buy_level(db) is None
    assert db.query(Order).count() == 0 and db.query(Position).count() == 0


def test_the_chain_survives_a_failing_nightly_run_and_still_learns(same_session, monkeypatch):
    """A nightly run that blows up is reported and swallowed; the grading and learning jobs after it still work."""
    db = same_session
    reported: list[str] = []
    monkeypatch.setattr(jobs, "_report_error", lambda name, exc: reported.append(name))
    _active_model(db)
    _thirty_finished_ideas(db)

    def boom(*_a, **_k):
        raise RuntimeError("nightly exploded")

    monkeypatch.setattr(service, "run_brain", boom)
    jobs.job_brain_nightly()  # must not raise
    assert reported and "nightly" in reported[0]
    assert db.query(Candle).count() == 0  # nothing leaked from the failed run

    jobs.job_evaluate_signals()
    jobs.job_brain_learn()
    assert store.latest_learning_run(db) is not None
