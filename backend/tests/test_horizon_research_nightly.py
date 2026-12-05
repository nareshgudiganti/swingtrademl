"""10D / 15D research records from stored predictions, switched off (#352). Integration."""

from __future__ import annotations

import importlib
from datetime import date, datetime

import pytest
from sqlalchemy import select

from swing_trade_ml.brain.horizons import DEFAULT_POLICIES
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.horizon import HorizonRecordRow
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.ml import MLModel, Prediction
from swing_trade_ml.services import horizon_nightly as hn
from swing_trade_ml.services import horizon_research_nightly as hrn
from swing_trade_ml.services.identity import writer

sched_mod = importlib.import_module("swing_trade_ml.workers.scheduler")

SESSION = date(2026, 11, 20)
STAMP = datetime(2026, 11, 20, tzinfo=IST)
_tokens = iter(range(352_300, 352_900))


class FakeScheduler:
    def __init__(self):
        self.jobs = []

    def add_job(self, *a, **k):
        self.jobs.append((a, k))


def stock(db, symbol: str) -> Instrument:
    inst = Instrument(
        instrument_token=next(_tokens),
        tradingsymbol=symbol,
        exchange="NSE",
        instrument_type="EQ",
        is_active=True,
    )
    db.add(inst)
    db.flush()
    writer.ensure_for_instrument(db, inst)
    return inst


def model(
    db, name: str, horizon: int, *, target="policy", stop="policy", role="final", status="ACTIVE"
) -> MLModel:
    p = DEFAULT_POLICIES[horizon]
    row = MLModel(
        name=name,
        version="v1",
        algorithm="lightgbm",
        status=status,
        prediction_horizon_days=horizon,
        target_return_pct=p.target_pct if target == "policy" else target,
        stop_return_pct=p.stop_pct if stop == "policy" else stop,
        label_kind="barrier",
        model_role=role,
        feature_names=["a"],
        training_symbols=["X"],
    )
    db.add(row)
    db.flush()
    return row


def predict(db, mdl: MLModel, inst: Instrument, p: float = 0.9) -> Prediction:
    row = Prediction(
        model_id=mdl.id,
        instrument_id=inst.id,
        ts=STAMP,
        predicted_class=1,
        probability=p,
        price_at_prediction=100.0,
        label_kind="barrier",
    )
    db.add(row)
    db.flush()
    return row


def rows(db) -> list[HorizonRecordRow]:
    db.expire_all()
    return list(db.scalars(select(HorizonRecordRow).order_by(HorizonRecordRow.id)))


# ------------------------------------------------------------------------------------------------ the records


@pytest.mark.parametrize("horizon", [10, 15])
def test_a_matching_model_becomes_a_research_only_record(db_session, horizon):
    inst = stock(db_session, f"RN{horizon}A")
    m = model(db_session, f"m{horizon}", horizon)
    pred = predict(db_session, m, inst)
    summary = hrn.record_day(db_session, horizon, SESSION)
    assert (summary.predictions, summary.recorded) == (1, 1)
    (row,) = rows(db_session)
    assert (row.horizon_days, row.decision, row.model_id, row.research_only) == (horizon, "TRADE", m.id, True)
    assert row.run_ref == f"prediction:{pred.id}" and row.scan_key == f"h{horizon}:{SESSION}"
    assert (row.target_pct, row.stop_pct) == (
        DEFAULT_POLICIES[horizon].target_pct,
        DEFAULT_POLICIES[horizon].stop_pct,
    )


def test_each_horizon_reads_only_its_own_model_and_a_five_day_model_is_never_used(db_session):
    inst = stock(db_session, "RNMIX")
    m5, m10, m15 = (model(db_session, f"mix{h}", h) for h in (5, 10, 15))
    for m in (m5, m10, m15):
        predict(db_session, m, inst)
    hrn.record_day(db_session, 10, SESSION)
    assert {(r.horizon_days, r.model_id) for r in rows(db_session)} == {(10, m10.id)}
    hrn.record_day(db_session, 15, SESSION)
    assert {(r.horizon_days, r.model_id) for r in rows(db_session)} == {(10, m10.id), (15, m15.id)}
    assert all(r.model_id != m5.id for r in rows(db_session))


@pytest.mark.parametrize("horizon", [10, 15])
def test_a_5d_model_prediction_handed_directly_is_refused(db_session, horizon):
    inst = stock(db_session, f"RN5X{horizon}")
    m5 = model(db_session, "five", 5)
    pred = predict(db_session, m5, inst)
    assert hrn.record_prediction(db_session, horizon, pred, m5, inst, SESSION) is None
    assert rows(db_session) == []


@pytest.mark.parametrize("horizon", [10, 15])
@pytest.mark.parametrize("field", ["target", "stop"])
def test_a_policy_mismatch_is_recorded_as_no_decision_with_the_reason(db_session, horizon, field):
    inst = stock(db_session, f"RNM{horizon}{field[0].upper()}")
    other = getattr(DEFAULT_POLICIES[horizon], f"{field}_pct") + 0.02
    m = model(db_session, f"mm{horizon}{field}", horizon, **{field: other})
    predict(db_session, m, inst)
    hrn.record_day(db_session, horizon, SESSION)
    (row,) = rows(db_session)
    assert row.decision == "NO_DECISION" and row.score is None and row.research_only is True
    assert row.reason.startswith("No decision for this horizon") and "was trained for" in row.reason
    assert row.model_id == m.id and row.model_version == "v1"


@pytest.mark.parametrize("horizon", [10, 15])
def test_a_model_with_no_recorded_stop_is_no_decision(db_session, horizon):
    inst = stock(db_session, f"RNU{horizon}")
    m = model(db_session, f"unk{horizon}", horizon, stop=None)
    predict(db_session, m, inst)
    hrn.record_day(db_session, horizon, SESSION)
    (row,) = rows(db_session)
    assert row.decision == "NO_DECISION" and "not recorded" in row.reason


@pytest.mark.parametrize("role", ["prod", "fold", None])
def test_only_a_final_model_decides(db_session, role):
    inst = stock(db_session, f"RNR{role}")
    m = model(db_session, f"role{role}", 10, role=role)
    predict(db_session, m, inst)
    hrn.record_day(db_session, 10, SESSION)
    (row,) = rows(db_session)
    assert row.decision == "NO_DECISION" and "not approved for decisions" in row.reason


def test_only_active_models_are_read(db_session):
    inst = stock(db_session, "RNACT")
    predict(db_session, model(db_session, "retired", 15, status="RETIRED"), inst)
    assert hrn.record_day(db_session, 15, SESSION).predictions == 0 and rows(db_session) == []


@pytest.mark.parametrize("horizon", [10, 15])
def test_a_rerun_adds_nothing(db_session, horizon):
    inst = stock(db_session, f"RNI{horizon}")
    predict(db_session, model(db_session, f"idem{horizon}", horizon), inst)
    assert hrn.record_day(db_session, horizon, SESSION).recorded == 1
    again = hrn.record_day(db_session, horizon, SESSION)
    assert (again.recorded, again.unchanged) == (0, 1) and len(rows(db_session)) == 1


def test_the_job_only_covers_10_and_15(db_session):
    with pytest.raises(ValueError):
        hrn.record_day(db_session, 5, SESSION)


def test_the_five_day_job_is_unchanged_it_ignores_10d_and_15d_predictions(db_session):
    inst = stock(db_session, "RN5JOB")
    predict(db_session, model(db_session, "ten", 10), inst)
    predict(db_session, model(db_session, "fifteen", 15), inst)
    assert hn.record_day(db_session, SESSION).predictions == 0 and rows(db_session) == []


# --------------------------------------------------------------------------------------------- the off switch


def test_not_registered_by_default(monkeypatch):
    for h in (10, 15):
        monkeypatch.delenv(f"HORIZON{h}_NIGHTLY_ENABLED", raising=False)
    s = FakeScheduler()
    assert hrn.register_all(s) == {10: False, 15: False} and s.jobs == []
    assert sched_mod.add_horizon_research_jobs(s) == {10: False, 15: False} and s.jobs == []


@pytest.mark.parametrize("horizon", [10, 15])
def test_only_its_own_switch_registers_its_own_job(monkeypatch, horizon):
    for h in (10, 15):
        monkeypatch.delenv(f"HORIZON{h}_NIGHTLY_ENABLED", raising=False)
    monkeypatch.delenv("HORIZON_NIGHTLY_ENABLED", raising=False)
    monkeypatch.setenv(f"HORIZON{horizon}_NIGHTLY_ENABLED", "true")
    s = FakeScheduler()
    assert hrn.register_all(s)[horizon] is True
    ((_, kwargs),) = s.jobs
    assert kwargs["id"] == f"horizon{horizon}_nightly" and kwargs["max_instances"] == 1


def test_the_five_day_switch_does_not_turn_on_the_research_jobs(monkeypatch):
    for h in (10, 15):
        monkeypatch.delenv(f"HORIZON{h}_NIGHTLY_ENABLED", raising=False)
    monkeypatch.setenv("HORIZON_NIGHTLY_ENABLED", "true")
    s = FakeScheduler()
    assert hrn.register_all(s) == {10: False, 15: False}


def test_registration_never_raises_even_if_it_breaks(monkeypatch):
    def boom(_target):
        raise RuntimeError("x")

    monkeypatch.setattr(hrn, "register_all", boom)
    assert sched_mod.add_horizon_research_jobs(FakeScheduler()) == {}


def test_the_real_scheduler_wires_it_only_through_the_guarded_function():
    from pathlib import Path

    source = Path(sched_mod.__file__).read_text(encoding="utf8")
    assert "add_horizon_research_jobs(scheduler)" in source
    assert "horizon10_nightly" not in source and "horizon15_nightly" not in source


def test_the_research_job_always_calls_the_workflow_as_a_research_caller_with_the_strict_check():
    import inspect

    source = inspect.getsource(hrn.record_prediction)
    assert "research_caller=True" in source and "require_policy_match=True" in source


def test_the_five_day_job_source_is_not_given_the_strict_check():
    import inspect

    assert "require_policy_match" not in inspect.getsource(hn)
