# ruff: noqa: E501 (long test sentences)
"""Workstream B1 (#218): one synthetic proof that the 5, 10 and 15 session decision workflows each behave on their own.

Fixture model outputs only (role `final`, in memory or in the rolled-back test transaction). No real model, no
training, no production setting, no change to `DEFAULT_POLICIES` or the research config.

Gaps this fills (the B0 list in the PR). The existing tests prove the guard, the research-only gate, evaluation
and storage in separate pieces, mostly for one horizon at a time. Not yet proven together:
- the literal policy numbers of each horizon, on the record and in the stored row (the old test only compared
  against the lane's own copy of them);
- the due session of each horizon on one exchange calendar with a holiday, written out as dates;
- every wrong-horizon pairing (all six) refused with no model recorded;
- the same fixture bars evaluated under each horizon's own target, stop and time exit, including the 15D half-out
  that is stored but not evaluated;
- a model-registry row of each horizon feeding its workflow, with `ml_models` and the lane setting unchanged after.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from itertools import count

import pytest
from sqlalchemy import select

from swing_trade_ml.brain.horizons import (
    DEFAULT_POLICIES,
    NO_DECISION,
    HorizonStore,
    ModelOutput,
    evaluate_record,
    run_all_horizons,
    run_horizon,
)
from swing_trade_ml.core.config import settings
from swing_trade_ml.db.models.horizon import HorizonRecordRow
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.services import horizon_records as hr
from swing_trade_ml.services.identity import writer

SIGNAL = date(2026, 3, 2)  # a Monday
HOLIDAY = date(2026, 3, 10)  # fixture exchange holiday inside the 5-session window
SESSIONS = tuple(d for i in range(45) if (d := SIGNAL + timedelta(days=i)).weekday() < 5 and d != HOLIDAY)
POLICY_NUMBERS = {  # horizon: (code, target, stop, half-out): written out here on purpose, not read from the table
    5: ("h5-policy-v1", 0.02, 0.04, None),
    10: ("h10-policy-v1", 0.06, 0.035, None),
    15: ("h15-policy-v1", 0.08, 0.04, 0.05),
}
_tokens = count(218_100_000)


def out(
    horizon: int, *, forecast: int | None = None, role: str = "final", symbol: str = "PROOF"
) -> ModelOutput:
    return ModelOutput(
        model_name=f"fixture_h{horizon}",
        model_version=f"fx{horizon}",
        forecast_horizon_sessions=horizon if forecast is None else forecast,
        role=role,
        symbol=symbol,
        input_session=SIGNAL,
        input_close=100.0,
        score=0.9,
    )


def decide(horizon: int, outputs, *, research: bool = True):
    return run_horizon(horizon, outputs, SIGNAL, SESSIONS, symbol="PROOF", research_caller=research)


# ---------------------------------------------------------------- calendar and policy numbers


def test_the_due_session_of_each_horizon_is_written_out_on_a_calendar_with_a_holiday():
    assert HOLIDAY not in SESSIONS
    # Mon 2 Mar is the input session. +5 sessions = Mon 9 Mar. Tue 10 Mar is the holiday, so +10 = Tue 17 Mar
    # and +15 = Tue 24 Mar (a plain weekday count would land one day earlier for 10 and 15).
    assert [decide(h, [out(h)]).evaluation_due_session for h in (5, 10, 15)] == [
        date(2026, 3, 9),
        date(2026, 3, 17),
        date(2026, 3, 24),
    ]


@pytest.mark.parametrize("horizon", [5, 10, 15])
def test_each_record_carries_its_own_literal_policy_numbers(horizon):
    code, target, stop, half = POLICY_NUMBERS[horizon]
    record = decide(horizon, [out(horizon)])
    assert (record.policy_code, record.target_pct, record.stop_pct, record.half_out_pct) == (
        code,
        target,
        stop,
        half,
    )
    assert record.decision == "TRADE" and record.model_version == f"fx{horizon}"
    policy = DEFAULT_POLICIES[horizon]
    assert (policy.target_pct, policy.stop_pct, policy.half_out_pct, policy.max_sessions) == (
        target,
        stop,
        half,
        horizon,
    )
    assert policy.eligible_roles == frozenset({"final"})


# ---------------------------------------------------------------- guard and research-only gate


@pytest.mark.parametrize(("model", "asked"), [(m, a) for m in (5, 10, 15) for a in (5, 10, 15) if m != a])
def test_a_model_of_the_wrong_horizon_is_refused_in_all_six_pairings(model, asked):
    record = decide(asked, [out(model, forecast=model)])
    assert record.decision == NO_DECISION and record.model_name is None and record.model_version is None
    assert record.score is None and record.target_pct is None
    assert f"forecasts {model} sessions" in record.reason and f"{asked}-session forecast" in record.reason


@pytest.mark.parametrize("horizon", [10, 15])
def test_research_only_horizons_record_no_decision_unless_the_caller_is_research(horizon):
    default = decide(horizon, [out(horizon)], research=False)
    assert default.decision == NO_DECISION and "research-only" in default.reason
    assert default.model_version is None and default.evaluation_due_session is not None
    assert decide(horizon, [out(horizon)], research=True).decision == "TRADE"
    assert decide(5, [out(5)], research=False).decision == "TRADE"  # the 5D horizon is the product horizon


# ---------------------------------------------------------------- evaluation under each horizon's own policy


def bars_with(overrides: dict[int, tuple[float, float, float, float]], through: int = 15):
    """Flat bars (100 in, 100 out, +-0.5% range) for sessions 1..through after SIGNAL, with a few days replaced."""
    after = [d for d in SESSIONS if d > SIGNAL]
    bars = dict.fromkeys(after[:through], (100.0, 100.5, 99.5, 100.0))
    for n, bar in overrides.items():
        bars[after[n - 1]] = bar
    return bars, after


@pytest.mark.parametrize("horizon", [5, 10, 15])
def test_target_stop_and_time_exit_use_that_horizons_own_levels_and_session(horizon):
    _, target, stop, _ = POLICY_NUMBERS[horizon]
    record = decide(horizon, [out(horizon)])
    as_of_far = SESSIONS[-1]
    # target: session 3's high reaches the horizon's own target from an entry open of 100
    bars, after = bars_with({3: (100.0, 100.0 * (1 + target), 99.9, 100.0)})
    hit = evaluate_record(record, SESSIONS, bars, as_of=as_of_far)
    assert (hit.status, hit.exit_reason, hit.exit_session, hit.label) == ("complete", "target", after[2], 1)
    # one tick short of the target is not a hit and the trade runs to its time exit on the due session
    bars, after = bars_with({3: (100.0, 100.0 * (1 + target) - 0.01, 99.9, 100.0)})
    miss = evaluate_record(record, SESSIONS, bars, as_of=as_of_far)
    assert (miss.exit_reason, miss.exit_session, miss.label) == ("time", record.evaluation_due_session, 0)
    # stop: session 2's low reaches the horizon's own stop
    bars, after = bars_with({2: (100.0, 100.1, 100.0 * (1 - stop), 99.0)})
    hit = evaluate_record(record, SESSIONS, bars, as_of=as_of_far)
    assert (hit.exit_reason, hit.exit_session, hit.label) == ("stop", after[1], 0)
    # time exit: nothing reached, so it ends on the horizon's own due session
    bars, _ = bars_with({})
    timed = evaluate_record(record, SESSIONS, bars, as_of=as_of_far)
    assert (timed.exit_reason, timed.exit_session) == ("time", record.evaluation_due_session)
    assert timed.entry_price == 100.0  # next session's open


def test_the_15d_half_out_is_stored_but_does_not_change_the_label():
    record = decide(15, [out(15)])
    assert record.half_out_pct == 0.05
    # +5.6% high on session 4 (past the half-out), then the stop on session 8: label 0, as the module documents
    bars, after = bars_with({4: (100.0, 105.6, 100.0, 101.0), 8: (100.0, 100.0, 95.0, 96.0)})
    result = evaluate_record(record, SESSIONS, bars, as_of=SESSIONS[-1])
    assert (result.exit_reason, result.exit_session, result.label) == ("stop", after[7], 0)


def test_the_same_spike_decides_each_horizon_differently_and_a_session_short_of_due_is_pending():
    # +6.5% high on session 3: past the 10D target (+6%), the 5D target (+2%), below the 15D target (+8%)
    bars, _ = bars_with({3: (100.0, 106.5, 100.0, 101.0)})
    result = {
        h: evaluate_record(decide(h, [out(h)]), SESSIONS, bars, as_of=SESSIONS[-1]).exit_reason
        for h in (5, 10, 15)
    }
    assert result == {5: "target", 10: "target", 15: "time"}
    for h in (5, 10, 15):
        record = decide(h, [out(h)])
        due_index = SESSIONS.index(record.evaluation_due_session)
        before = evaluate_record(record, SESSIONS, bars, as_of=SESSIONS[due_index - 1])
        assert before.status in {"pending", "complete"}  # a stock that already exited early is complete
        bars_flat, _ = bars_with({})
        short = evaluate_record(record, SESSIONS, bars_flat, as_of=SESSIONS[due_index - 1])
        assert short.status == "pending"
        done = evaluate_record(record, SESSIONS, bars_flat, as_of=SESSIONS[due_index])
        assert (done.status, done.exit_session) == ("complete", record.evaluation_due_session)


def test_running_all_three_stores_three_separate_histories_and_labels():
    store = HorizonStore()
    run_all_horizons(
        SIGNAL, [out(5), out(10), out(15)], SESSIONS, store, symbol="PROOF", research_caller=True
    )
    bars, _ = bars_with({3: (100.0, 106.5, 100.0, 101.0)})
    store.evaluate_due(SESSIONS, {"PROOF": bars}, as_of=SESSIONS[-1])
    assert {h: len(store.runs(h)) for h in (5, 10, 15)} == {5: 1, 10: 1, 15: 1}
    assert {h: list(store.labels(h).values()) for h in (5, 10, 15)} == {5: [1], 10: [1], 15: [0]}
    assert {h: store.evaluation_summary(h) for h in (5, 10, 15)} == {
        key: {"complete": 1} for key in (5, 10, 15)
    }


# ---------------------------------------------------------------- registry rows in, stored rows out, nothing else moves


def _registry_model(db, horizon: int) -> MLModel:
    m = MLModel(
        name=f"fixture_h{horizon}",
        version=f"fx{horizon}",
        algorithm="lightgbm",
        status="TRAINED",
        prediction_horizon_days=horizon,
        model_role="final",
        feature_names=["a"],
        training_symbols=["X"],
    )
    db.add(m)
    db.flush()
    return m


def _registry_state(db) -> list[tuple]:
    db.expire_all()
    return [
        (
            m.id,
            m.name,
            m.version,
            m.status,
            m.model_role,
            m.prediction_horizon_days,
            m.metrics,
            m.artifact_path,
            m.notes,
        )
        for m in db.scalars(select(MLModel).order_by(MLModel.id))
    ]


def test_registry_models_feed_their_workflows_and_the_stored_rows_round_trip_without_touching_the_registry(
    db_session,
):
    models = {h: _registry_model(db_session, h) for h in (5, 10, 15)}
    inst = Instrument(
        instrument_token=next(_tokens),
        tradingsymbol="PROOF",
        exchange="NSE",
        instrument_type="EQ",
        is_active=True,
    )
    db_session.add(inst)
    db_session.flush()
    security_id = writer.ensure_for_instrument(db_session, inst)
    before = _registry_state(db_session)
    lane_flag = settings.LANE_SHADOW_ENABLED

    outputs = [
        ModelOutput(m.name, m.version, m.prediction_horizon_days, m.model_role, "PROOF", SIGNAL, 100.0, 0.9)
        for m in models.values()
    ]
    results = run_all_horizons(
        SIGNAL, outputs, SESSIONS, HorizonStore(), symbol="PROOF", research_caller=True
    )
    for h, record in results.items():
        hr.save_record(db_session, record, security_id=security_id, model_id=models[h].id)

    db_session.expire_all()
    rows = {
        r.horizon_days: r
        for r in db_session.scalars(
            select(HorizonRecordRow).where(HorizonRecordRow.security_id == security_id)
        )
    }
    assert sorted(rows) == [5, 10, 15]
    for h, row in rows.items():
        code, target, stop, half = POLICY_NUMBERS[h]
        assert (row.policy_code, row.target_pct, row.stop_pct, row.half_out_pct) == (code, target, stop, half)
        assert (row.model_id, row.model_name, row.model_version) == (models[h].id, f"fixture_h{h}", f"fx{h}")
        assert (row.decision, row.session_date, row.evaluation_due_session) == (
            "TRADE",
            SIGNAL,
            results[h].evaluation_due_session,
        )
        assert row.research_only is (h != 5)
    # a record built from a wrong-horizon registry row is stored as "No decision", with no model attached
    wrong = replace(decide(15, [out(5)]), symbol="PROOF")
    assert wrong.decision == NO_DECISION
    hr.save_record(db_session, wrong, security_id=security_id)
    assert _registry_state(db_session) == before  # no ml_models row changed, none added or removed
    assert settings.LANE_SHADOW_ENABLED is lane_flag is False
