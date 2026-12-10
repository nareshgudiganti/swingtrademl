# ruff: noqa: E501 (long plain-English test text)
"""#773, the parts #779 did not cover: the SCHEDULED jobs, and the written-down gate rule.

#779 proved the chain on fictional ideas by calling the functions directly. It listed two things as not covered:
the job wrappers (`job_evaluate_signals`, `job_brain_learn`, which open their own sessions) and a place in the repo
where "what the 30-idea gate counts versus what is scored" is written down (its test header points at a summary
that lives only in the PR text). Here:

* each job runs through its real wrapper, with only the session pointed at the test transaction, and does what the
  schedule promises (scores an idea; records a proposal and applies nothing; skips while M09 is off);
* `docs/brain/GO_LIVE.md` states the rule, and a test pins that text to the code constants, so it cannot drift.

Nothing is stubbed that scores or learns. All data is fictional and dated relative to today (the wrappers read the
clock). Synthetic data stays apart from real evidence: it lives only in the rolled-back test transaction.
The stale-bar defect (`ml/predict.py:449,460`, strict xfail in `test_feedback_loop_e2e_773.py`) is NOT touched here.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from brain_m18_fixtures import brain_strategy, instrument, no_broker, signal
from swing_trade_ml.brain import service
from swing_trade_ml.brain.modules.m09_learn import store
from swing_trade_ml.brain.reader import DatedReader
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import previous_trading_day
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.services.brain_golive import compare
from swing_trade_ml.workers import jobs
from test_feedback_loop_e2e_773 import QUIET, _active_model, _plant_bars

GO_LIVE = Path(__file__).resolve().parents[2] / "docs" / "brain" / "GO_LIVE.md"


@pytest.fixture()
def same_session(db_session, monkeypatch):
    """The job wrappers open their own session; point them at the test's transaction (nothing else changes)."""

    @contextmanager
    def scope():
        yield db_session

    monkeypatch.setattr(jobs, "session_scope", scope)
    return db_session


def _sessions_ago(n: int):
    day = datetime.now(UTC).astimezone().date()
    for _ in range(n):
        day = previous_trading_day(day)
    return day


# ----------------------------------------------------------------------------- evaluate_signals job


def test_the_scheduled_evaluate_signals_job_scores_ideas_and_leaves_open_ones_open(same_session, monkeypatch):
    db = same_session
    no_broker(monkeypatch)
    strategy = brain_strategy(db, name="gap773-brain")
    day = _sessions_ago(8)
    hit, openi = instrument(db, "GAPA", 978001), instrument(db, "GAPB", 978002)
    sig_hit = signal(db, strategy, hit, day)  # entry 100, stop 96, target 108, 15 trading days
    sig_open = signal(db, strategy, openi, day)
    _plant_bars(db, hit, day, (QUIET, (105.0, 101.0, 104.0), (108.5, 103.0, 107.0)))  # target on bar 3
    _plant_bars(db, openi, day, (QUIET, QUIET, QUIET))  # nothing happened yet, horizon not over
    decisions_before = db.query(BrainDecision).count()

    jobs.job_evaluate_signals()  # the real wrapper, as the 16:17 IST schedule calls it

    assert (sig_hit.outcome, round(sig_hit.outcome_pct, 4)) == ("TARGET_HIT", 0.08)
    assert sig_open.outcome is None  # not scored before it has an answer
    assert db.query(BrainDecision).count() == decisions_before  # scoring never touches a decision


def test_a_failing_evaluate_signals_job_alerts_and_never_raises(monkeypatch):
    from swing_trade_ml.ml import predict

    sent: list[str] = []
    monkeypatch.setattr(jobs, "_report_error", lambda name, exc: sent.append(f"{name}: {exc}"))

    def boom(*_a, **_k):
        raise RuntimeError("scorer exploded")

    monkeypatch.setattr(predict, "evaluate_pending_signals", boom)
    jobs.job_evaluate_signals()  # must not raise into the worker
    assert sent == ["evaluate_signals: scorer exploded"]


# ----------------------------------------------------------------------------- brain_learn job


def _history_now(db, prefix: str) -> None:
    """30 finished model-scored ideas dated in the past: 20 at 65% (15 targets, 5 stops), 10 at 60% (all stops)."""
    plan = [(0.65, "target", 0.08)] * 15 + [(0.65, "stop", -0.04)] * 5 + [(0.60, "stop", -0.04)] * 10
    as_of = datetime.now(UTC) - timedelta(days=45)
    for i, (conf, outcome, ret) in enumerate(plan):
        rid = f"{prefix}-{i}"
        db.add(
            BrainRun(
                id=rid, kind="nightly", as_of=as_of, book="paper", live=True, started_at=as_of, status="done"
            )
        )
        db.flush()
        db.add(
            BrainDecision(
                run_id=rid, symbol=f"HIST{i}", kind="idea", word="TRADE", confidence=conf,
                score_source="model", outcome=outcome, outcome_return=ret, reasons=["r"],
            )
        )  # fmt: skip
    db.flush()


class _Result:
    probability = 0.77


def test_the_scheduled_brain_learn_job_records_a_proposal_and_applies_nothing(same_session, monkeypatch):
    from swing_trade_ml.ml import predict

    db = same_session
    assert settings.ML_MIN_CONFIDENCE == 0.60
    inst = instrument(db, "GAPBUY", 978101)
    _active_model(db)
    _history_now(db, "gap773-hist")
    monkeypatch.setattr(predict, "predict_instrument", lambda *a, **k: _Result())
    modes_before = service.load_modes(db)

    def threshold() -> float:
        return DatedReader(db, as_of=datetime.now(UTC), live=True).model_probability(inst.tradingsymbol)[1]

    assert store.accepted_buy_level(db) is None and threshold() == settings.ML_MIN_CONFIDENCE
    jobs.job_brain_learn()  # the real weekly wrapper (Saturday 10:00 IST)

    proposals = store.list_proposals(db, status="open")
    assert [p.title for p in proposals] == ["Raise the buy level to 65%"]
    assert store.latest_learning_run(db) is not None  # the run was stored for the console
    # A proposal is only a suggestion: no live threshold or mode moved.
    assert store.accepted_buy_level(db) is None and threshold() == settings.ML_MIN_CONFIDENCE
    assert service.load_modes(db) == modes_before
    jobs.job_brain_learn()  # next Saturday: no duplicate pile-up
    assert len(store.list_proposals(db)) == 1 and store.accepted_buy_level(db) is None


def test_the_scheduled_brain_learn_job_does_nothing_while_the_owner_has_m09_off(same_session, monkeypatch):
    from swing_trade_ml.ml import predict

    db = same_session
    _active_model(db)
    _history_now(db, "gap773-off")
    monkeypatch.setattr(predict, "predict_instrument", lambda *a, **k: _Result())
    service.set_mode(db, "M09", "off", by="test-suite")

    jobs.job_brain_learn()

    assert store.list_proposals(db) == [] and store.latest_learning_run(db) is None


# ----------------------------------------------------------------------------- the written-down gate rule


def _rule_text() -> str:
    text = GO_LIVE.read_text(encoding="utf-8")
    start = text.index("## What counts toward the 30")
    end = text.find("\n## ", start + 5)
    return text[start : end if end != -1 else None]


def test_go_live_guide_states_what_the_gate_counts_and_what_is_only_scored():
    rule = _rule_text()
    # the numbers and the switch are the code's, not a copy that can drift
    assert f"{compare.NEEDED_FINISHED} finished" in rule
    assert "COUNT_BLOCKED_TOWARD_GATE" in rule and "services/brain_golive/compare.py" in rule
    assert compare.COUNT_BLOCKED_TOWARD_GATE is False and "currently off" in rule
    # the three kinds of idea that are scored but not counted, and the empty validated list
    for needle in ("refused by a risk limit", "beyond the one daily", "validated", "research"):
        assert needle in rule, needle
    assert "never counted, even if the switch above is turned on" in rule
    # the open defect is named with its exact dependency, not hidden
    assert "ml/predict.py" in rule and "owner decision" in rule


def test_the_rule_text_matches_what_the_code_does_today():
    """The words above are about these keys and defaults; if the code's names change, this fails loudly."""
    assert (
        compare.BLOCKED_KEY == "blocked_by_risk_limit" and compare.BEYOND_SLOT_KEY == "beyond_reserved_slot"
    )
    from swing_trade_ml.core.research_config import VALIDATED_MODELS_V1

    assert VALIDATED_MODELS_V1 == ()  # "no model is validated today" in the guide


# ----------------------------------------------------------------------------- which ideas are scored at all


def _decision(**kw):
    base = dict(
        id=1, kind="idea", word="TRADE", overruled_word=None, stop=96.0, target=108.0, confidence=0.6,
        horizon_days=15, reasons=["r"], qty=10, entry_low=99.0, entry_high=101.0,
    )  # fmt: skip
    base.update(kw)
    return BrainDecision(**base)


def test_the_guide_says_only_buy_ideas_with_levels_are_scored_and_names_the_rest():
    rule = _rule_text()
    assert "Only an idea the brain wants to **buy**, with a stop and a target, is scored" in rule
    assert "Every idea the brain makes in Practice is recorded and scored" not in rule
    assert "Recorded but never scored" in rule
    for needle in ("WATCH", "WAIT", "AVOID", "no stop or target", "never count toward the 30"):
        assert needle in rule, needle


def test_only_a_trade_with_levels_becomes_a_scoreable_buy_everything_else_is_a_hold():
    from swing_trade_ml.core.enums import SignalType
    from swing_trade_ml.strategies import brain as strat

    run = BrainRun(id=7)
    buy = strat.to_signal(_decision(), run, 100.0)
    assert buy.signal == SignalType.BUY and buy.stop_loss == 96.0 and buy.take_profit == 108.0
    for d in (
        _decision(word="WATCH"),
        _decision(word="WAIT"),
        _decision(word="AVOID"),
        _decision(kind="holding", word="HOLD"),
        _decision(stop=None),
        _decision(target=None),
    ):
        assert strat.to_signal(d, run, 100.0).signal == SignalType.HOLD, (d.kind, d.word)
    assert strat.to_signal(None, run, 100.0).signal == SignalType.HOLD  # not looked at
    assert strat.to_signal(_decision(), None, 100.0).signal == SignalType.HOLD  # no brain run today


def test_the_gate_load_counts_a_buy_with_levels_and_ignores_a_hold_or_a_buy_without_levels(db_session):
    db = db_session
    strat_row = brain_strategy(db, "g773-scored")
    a, b, c = (
        instrument(db, "SYN7731", 9_773_001),
        instrument(db, "SYN7732", 9_773_002),
        instrument(db, "SYN7733", 9_773_003),
    )
    signal(db, strat_row, a)  # BUY with stop and target
    signal(db, strat_row, b, signal_type="HOLD")  # a non-TRADE idea is saved as HOLD
    no_levels = signal(db, strat_row, c)  # BUY, but the levels are missing
    no_levels.stop_loss = None
    db.flush()

    rows, _ = compare.load(db)
    mine = [r for r in rows if r.strategy == "g773-scored"]
    assert sorted(r.symbol for r in mine) == ["SYN7731"]
