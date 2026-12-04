"""#284 G6-G8: a named model's stored predictions, the training-leak guard and strict provenance.

Needs the test DB. Provenance is strict: `original_stored` only when a live signal proves the exact
prediction. What a live ml_swing signal really records is `features["model"]` ("name:version"),
`features["probability"]` (rounded to 4 places) and `generated_at`; a Brain run time alone proves nothing.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pytest
from sqlalchemy import text

from brain_m18_fixtures import run as brain_run
from identity_fixtures import seed_renamed_stock
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models import MLModel, Prediction
from swing_trade_ml.db.models.trading import Signal, Strategy
from swing_trade_ml.simulation import predictions as p
from swing_trade_ml.simulation.source import ModelRef

SESSION = date(2026, 11, 12)
TRAIN_END = datetime(2026, 6, 30, tzinfo=UTC)
_n = [0]


def _model(db, *, role="prod", train_end=TRAIN_END, version="v9", name="f5c_model") -> MLModel:
    m = MLModel(
        name=name,
        version=version,
        algorithm="stub",
        status="TRAINED",
        model_role=role,
        train_end=train_end,
        prediction_horizon_days=5,
    )
    db.add(m)
    db.flush()
    return m


def _bar_ts(day: date, hh: int = 0) -> datetime:
    return datetime.combine(day, time(hh, 0), tzinfo=IST).astimezone(UTC)


def _pred(db, model, inst, day=SESSION, prob=0.61237, hh=0) -> Prediction:
    row = Prediction(
        model_id=model.id,
        instrument_id=inst.id,
        ts=_bar_ts(day, hh),
        predicted_class=1,
        probability=prob,
        price_at_prediction=100.0,
        features={},
    )
    db.add(row)
    db.flush()
    return row


def _signal(db, inst, model, prob=0.61237, *, at=None, tag=None) -> Signal:
    _n[0] += 1
    strat = Strategy(name=f"f5c-strat-{_n[0]}", strategy_type="ml_swing", mode="paper", params={})
    db.add(strat)
    db.flush()
    s = Signal(
        strategy_id=strat.id,
        instrument_id=inst.id,
        signal_type="BUY",
        mode="paper",
        price=100.0,
        confidence=round(prob, 3),
        features={"probability": round(prob, 4), "model": tag or f"{model.name}:{model.version}"},
        generated_at=at or datetime.combine(SESSION, time(16, 30), tzinfo=IST).astimezone(UTC),
    )
    db.add(s)
    db.flush()
    return s


@pytest.fixture()
def world(db_session):
    stock = seed_renamed_stock(db_session)
    model = _model(db_session)
    info = p.resolve_model(db_session, ModelRef("f5c_model", "v9"))
    return db_session, stock, model, info


def _counts(db):
    return [
        db.execute(text(f"select count(*) from {t}")).scalar()
        for t in ("horizon_records", "ml_models", "predictions")
    ]


def test_resolve_model_reads_a_prod_role_model_and_records_the_role(world):
    _, _, model, info = world
    assert (info.id, info.name, info.version, info.role) == (model.id, "f5c_model", "v9", "prod")
    assert info.prediction_horizon_days == 5
    assert info.train_end == date(2026, 6, 30)


def test_resolve_model_needs_exactly_one_row(db_session):
    _model(db_session, version="a")
    _model(db_session, version="b")
    with pytest.raises(p.ModelAmbiguousError):
        p.resolve_model(db_session, ModelRef("f5c_model"))
    with pytest.raises(p.ModelAmbiguousError):
        p.resolve_model(db_session, ModelRef("f5c_no_such_model"))


def test_window_touching_train_end_is_refused_and_missing_train_end_too(db_session):
    ok = p.resolve_model(db_session, ModelRef(_model(db_session, version="c").name, "c"))
    p.check_cutoff(ok, date(2026, 7, 1))
    with pytest.raises(p.TrainingLeakError):
        p.check_cutoff(ok, date(2026, 6, 30))
    with pytest.raises(p.TrainingLeakError):
        p.check_cutoff(ok, date(2026, 6, 1))
    none = p.resolve_model(db_session, ModelRef(_model(db_session, train_end=None, version="d").name, "d"))
    with pytest.raises(p.TrainingLeakError):
        p.check_cutoff(none, date(2030, 1, 1))


def test_scores_are_read_by_security_and_ist_session(world):
    db, stock, model, info = world
    row = _pred(db, model, stock.instrument)
    out = p.read_scores(db, info, [SESSION.isoformat()], [stock.security_id])
    got = out[SESSION.isoformat()][stock.security_id]
    assert got.prediction_id == row.id and got.symbol == stock.new_symbol
    assert got.score == pytest.approx(0.61237) and got.provenance == "unverified"
    assert got.session_cutoff == datetime.combine(SESSION, time(15, 40), tzinfo=IST)


def test_missing_day_is_absent_and_not_filled_from_another_model(world):
    db, stock, _, info = world
    other = _model(db, version="other")
    _pred(db, other, stock.instrument)
    out = p.read_scores(db, info, [SESSION.isoformat()], [stock.security_id])
    assert out.get(SESSION.isoformat(), {}) == {}


def test_stock_outside_the_universe_is_not_read(world):
    db, stock, model, info = world
    _pred(db, model, stock.instrument)
    assert (
        p.read_scores(db, info, [SESSION.isoformat()], [stock.security_id + 10_000]).get(
            SESSION.isoformat(), {}
        )
        == {}
    )


def test_two_rows_for_one_stock_and_session_raise(world):
    db, stock, model, info = world
    _pred(db, model, stock.instrument, hh=0)
    _pred(db, model, stock.instrument, hh=10)
    with pytest.raises(ValueError, match="more than one"):
        p.read_scores(db, info, [SESSION.isoformat()], [stock.security_id])


def _stored(db, stock, model, info):
    _pred(db, model, stock.instrument)
    return p.read_scores(db, info, [SESSION.isoformat()], [stock.security_id])[SESSION.isoformat()][
        stock.security_id
    ]


def test_unproven_row_is_unverified(world):
    db, stock, model, info = world
    assert p.classify(db, _stored(db, stock, model, info), info) == "unverified"


def test_a_four_decimal_signal_match_is_evidence_only_not_proof(world):
    db, stock, model, info = world
    s = _stored(db, stock, model, info)
    _signal(db, stock.instrument, model)
    assert p.signal_matches(db, s, info) is True
    assert p.classify(db, s, info) == "unverified"
    out = p.read_scores(db, info, [SESSION.isoformat()], [stock.security_id])
    got = out[SESSION.isoformat()][stock.security_id]
    assert got.signal_match is True and got.provenance == "unverified"


def test_original_stored_needs_the_exact_prediction_id_link(world):
    db, stock, model, info = world
    s = _stored(db, stock, model, info)
    sig = _signal(db, stock.instrument, model)
    sig.model_id = model.id
    sig.features = {**sig.features, p.LINK_KEY: s.prediction_id + 1}  # another prediction
    db.flush()
    assert p.classify(db, s, info) == "unverified"
    sig.features = {**sig.features, p.LINK_KEY: s.prediction_id}
    sig.model_id = model.id + 1  # another model
    db.flush()
    assert p.classify(db, s, info) == "unverified"
    sig.model_id = model.id
    db.flush()
    assert p.classify(db, s, info) == "original_stored"


def test_no_signal_the_app_writes_today_carries_the_link(world):
    import swing_trade_ml.strategies.ml_swing as ml_swing

    with open(ml_swing.__file__, encoding="utf-8") as f:
        assert p.LINK_KEY not in f.read()


def test_a_brain_run_timestamp_alone_stays_unverified(world):
    db, stock, model, info = world
    s = _stored(db, stock, model, info)
    brain_run(db, "f5c-p-run", SESSION, hh=16, mm=30)
    assert p.classify(db, s, info) == "unverified"


@pytest.mark.parametrize(
    "case",
    ["other_model", "other_score", "before_cutoff", "other_session", "other_stock"],
)
def test_signals_that_do_not_prove_the_exact_prediction_are_ignored(world, case):
    db, stock, model, info = world
    s = _stored(db, stock, model, info)
    at = None
    inst = stock.instrument
    kw = {}
    if case == "other_model":
        kw["tag"] = "f5c_model:v8"
    if case == "other_score":
        kw["prob"] = 0.62
    if case == "before_cutoff":
        at = datetime.combine(SESSION, time(15, 0), tzinfo=IST).astimezone(UTC)
    if case == "other_session":
        at = datetime.combine(SESSION + timedelta(days=1), time(16, 30), tzinfo=IST).astimezone(UTC)
    if case == "other_stock":
        inst = seed_renamed_stock(db).instrument
    _signal(db, inst, model, at=at, **kw)
    assert p.signal_matches(db, s, info) is False
    assert p.classify(db, s, info) == "unverified"


def test_a_signal_whose_model_id_names_another_model_does_not_prove(world):
    db, stock, model, info = world
    s = _stored(db, stock, model, info)
    sig = _signal(db, stock.instrument, model)
    sig.model_id = model.id + 1
    db.flush()
    assert p.signal_matches(db, s, info) is False
    assert p.classify(db, s, info) == "unverified"


def test_reading_changes_nothing(world):
    db, stock, model, info = world
    _pred(db, model, stock.instrument)
    _signal(db, stock.instrument, model)
    before = _counts(db)
    s = p.read_scores(db, info, [SESSION.isoformat()], [stock.security_id])[SESSION.isoformat()][
        stock.security_id
    ]
    p.classify(db, s, info)
    assert _counts(db) == before


def test_provenance_vocabulary():
    assert p.PROVENANCE == (
        "original_stored",
        "unverified",
        "post_training_replay",
        "reconstructed",
        "forward_paper",
    )
