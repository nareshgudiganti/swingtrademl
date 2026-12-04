# ruff: noqa: E501 (long lines in test code)
"""#616 row 7: a re-score of the same bar appends a revision and never overwrites a row that has an outcome."""

from __future__ import annotations

import ast
import itertools
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import func, select

from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.ml import MLModel, Prediction, PredictionRevision
from swing_trade_ml.ml import predict
from swing_trade_ml.ml.prediction_store import StoreOutcome, store_prediction

SRC = Path(__file__).resolve().parents[1] / "src" / "swing_trade_ml"
_TOKEN = itertools.count(91_616_000)
TS = datetime(2026, 12, 1, 18, 30, tzinfo=UTC)
RECIPE_A = {"recipe_id": "aaaaaaaaaaaaaaaa", "scorer": "x/v1", "bar_window": "400/400"}
RECIPE_B = {"recipe_id": "bbbbbbbbbbbbbbbb", "scorer": "x/v2", "bar_window": "400/400"}


def _world(db, tag, horizon=15):
    inst = Instrument(
        instrument_token=next(_TOKEN),
        tradingsymbol=tag,
        exchange="NSE",
        instrument_type="EQ",
        is_active=True,
        is_watchlisted=True,
    )
    model = MLModel(
        name="swing_classifier",
        version=tag,
        algorithm="stub",
        status="ACTIVE",
        artifact_path=f"/nonexistent/{tag}.joblib",
        prediction_horizon_days=horizon,
        activated_at=datetime.now(UTC),
    )
    db.add_all([inst, model])
    db.flush()
    return inst, model


def _result(inst, probability, price=100.0, ts=TS):
    return predict.PredictionResult(
        instrument_id=inst.id,
        symbol=inst.tradingsymbol,
        probability=probability,
        predicted_class=int(probability >= 0.5),
        price=price,
        ts=ts,
        features={"f1": probability},
    )


def _row(db, inst):
    return db.execute(select(Prediction).where(Prediction.instrument_id == inst.id)).scalar_one()


def _revs(db, inst):
    return list(
        db.execute(
            select(PredictionRevision)
            .where(PredictionRevision.instrument_id == inst.id)
            .order_by(PredictionRevision.revision)
        ).scalars()
    )


def test_first_score_inserts_the_row_and_revision_one_with_the_recipe(db_session):
    inst, model = _world(db_session, "R7FIRST")
    out = store_prediction(db_session, model, _result(inst, 0.8), recipe=RECIPE_A, bar_final=True)
    db_session.flush()
    assert out == StoreOutcome.INSERTED
    (rev,) = _revs(db_session, inst)
    assert (rev.revision, rev.probability, rev.recipe_id, rev.recipe, rev.bar_final) == (
        1,
        0.8,
        "aaaaaaaaaaaaaaaa",
        RECIPE_A,
        True,
    )
    assert _row(db_session, inst).probability == 0.8


def test_identical_rescore_writes_nothing(db_session):
    inst, model = _world(db_session, "R7SAME")
    store_prediction(db_session, model, _result(inst, 0.8), recipe=RECIPE_A)
    out = store_prediction(db_session, model, _result(inst, 0.8), recipe=RECIPE_A)
    db_session.flush()
    assert out == StoreOutcome.UNCHANGED
    assert len(_revs(db_session, inst)) == 1


def test_different_value_appends_a_revision_and_refreshes_the_unevaluated_row(db_session):
    inst, model = _world(db_session, "R7DIFF")
    store_prediction(db_session, model, _result(inst, 0.8, 100.0), recipe=RECIPE_A)
    out = store_prediction(db_session, model, _result(inst, 0.2, 90.0), recipe=RECIPE_B)
    db_session.flush()
    assert out == StoreOutcome.REFRESHED
    row = _row(db_session, inst)
    assert (row.probability, row.predicted_class, row.price_at_prediction, row.features) == (
        0.2,
        0,
        90.0,
        {"f1": 0.2},
    )
    first, second = _revs(db_session, inst)
    assert (first.probability, second.probability, second.revision, second.supersedes_id) == (
        0.8,
        0.2,
        2,
        first.id,
    )
    assert (first.recipe_id, second.recipe_id) == ("aaaaaaaaaaaaaaaa", "bbbbbbbbbbbbbbbb")


def test_evaluated_row_is_never_overwritten_but_the_later_score_is_logged(db_session):
    inst, model = _world(db_session, "R7FROZEN")
    store_prediction(db_session, model, _result(inst, 0.8, 100.0), recipe=RECIPE_A)
    db_session.flush()
    row = _row(db_session, inst)
    row.actual_return, row.was_correct, row.evaluated_at = 0.05, True, datetime.now(UTC)
    db_session.flush()

    out = store_prediction(db_session, model, _result(inst, 0.2, 90.0), recipe=RECIPE_B)
    db_session.flush()
    db_session.expire_all()

    assert out == StoreOutcome.LOGGED_ONLY
    row = _row(db_session, inst)
    assert (row.probability, row.predicted_class, row.price_at_prediction, row.features) == (
        0.8,
        1,
        100.0,
        {"f1": 0.8},
    )
    assert (row.actual_return, row.was_correct) == (0.05, True)
    assert [r.probability for r in _revs(db_session, inst)] == [0.8, 0.2]


def test_row_written_before_the_log_is_seeded_as_revision_one_without_a_recipe(db_session):
    inst, model = _world(db_session, "R7OLD")
    db_session.add(
        Prediction(
            model_id=model.id,
            instrument_id=inst.id,
            ts=TS,
            predicted_class=1,
            probability=0.7,
            price_at_prediction=100.0,
            features={"f1": 0.7},
            label_kind=model.label_kind,
        )
    )
    db_session.flush()
    out = store_prediction(db_session, model, _result(inst, 0.3, 95.0), recipe=RECIPE_A)
    db_session.flush()
    assert out == StoreOutcome.REFRESHED
    old, new = _revs(db_session, inst)
    assert (old.revision, old.probability, old.recipe_id, old.recipe) == (
        1,
        0.7,
        None,
        None,
    )  # "recipe not recorded"
    assert (new.revision, new.probability, new.recipe_id) == (2, 0.3, "aaaaaaaaaaaaaaaa")


def test_old_row_rescored_to_the_same_value_without_a_recipe_is_untouched(db_session):
    inst, model = _world(db_session, "R7OLDSAME")
    db_session.add(
        Prediction(
            model_id=model.id,
            instrument_id=inst.id,
            ts=TS,
            predicted_class=1,
            probability=0.7,
            price_at_prediction=100.0,
            features={"f1": 0.7},
            label_kind=model.label_kind,
        )
    )
    db_session.flush()
    assert store_prediction(db_session, model, _result(inst, 0.7)) == StoreOutcome.UNCHANGED
    assert _revs(db_session, inst) == []


def test_same_score_with_a_new_recipe_logs_a_revision_and_keeps_the_row(db_session):
    inst, model = _world(db_session, "R7RECIPE")
    store_prediction(db_session, model, _result(inst, 0.8), recipe=RECIPE_A)
    out = store_prediction(db_session, model, _result(inst, 0.8), recipe=RECIPE_B)
    db_session.flush()
    assert out == StoreOutcome.RECIPE_ONLY
    assert [r.recipe_id for r in _revs(db_session, inst)] == ["aaaaaaaaaaaaaaaa", "bbbbbbbbbbbbbbbb"]
    assert (
        db_session.scalar(
            select(func.count()).select_from(Prediction).where(Prediction.instrument_id == inst.id)
        )
        == 1
    )


def test_no_recipe_means_null_recipe(db_session):
    inst, model = _world(db_session, "R7NONE")
    store_prediction(db_session, model, _result(inst, 0.8))
    db_session.flush()
    (rev,) = _revs(db_session, inst)
    assert (rev.recipe_id, rev.recipe) == (None, None)


def test_watchlist_scan_stores_through_the_new_writer_and_passes_the_recipe_through(db_session, monkeypatch):
    from swing_trade_ml.services import watchlist_prediction as wp

    inst, model = _world(db_session, "R7SCAN")
    monkeypatch.setattr(wp, "get_active_model", lambda db, name: model)
    monkeypatch.setattr(wp.bar_gate, "skip_reason", lambda *a, **k: None)
    monkeypatch.setattr(wp.predict, "predict_instrument", lambda db, i, m, interval: _result(i, 0.9))
    monkeypatch.setattr(wp.real_question, "resolve_model_name", lambda n: n)
    seen = []
    real = wp.prediction_store.store_prediction
    monkeypatch.setattr(
        wp.prediction_store,
        "store_prediction",
        lambda *a, **k: (seen.append(k.get("recipe")), real(*a, **k))[1],
    )
    wp.predict_watchlist_fresh(db_session, interval="week", recipe=RECIPE_A)
    assert seen and all(r is RECIPE_A for r in seen)
    assert [r.recipe for r in _revs(db_session, inst)] == [RECIPE_A]


def test_watchlist_prediction_no_longer_calls_the_silent_overwrite():
    tree = ast.parse((SRC / "services" / "watchlist_prediction.py").read_text(encoding="utf-8"))
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr == "_upsert_prediction"]


def test_bar_final_is_taken_from_the_recipe_when_not_given(db_session):
    inst, model = _world(db_session, "R7BARFINAL")
    store_prediction(db_session, model, _result(inst, 0.8), recipe={**RECIPE_A, "bar_final": False})
    db_session.flush()
    (rev,) = _revs(db_session, inst)
    assert rev.bar_final is False


def test_revisions_store_the_models_horizon_for_5_10_and_15_day_models(db_session):
    for horizon in (5, 10, 15):
        inst, model = _world(db_session, f"R7H{horizon}", horizon=horizon)
        store_prediction(db_session, model, _result(inst, 0.8))
        store_prediction(db_session, model, _result(inst, 0.3))  # a second revision too
        db_session.flush()
        assert [r.horizon_days for r in _revs(db_session, inst)] == [horizon, horizon]


def test_seeded_revision_takes_the_horizon_too(db_session):
    inst, model = _world(db_session, "R7HSEED", horizon=5)
    db_session.add(
        Prediction(
            model_id=model.id,
            instrument_id=inst.id,
            ts=TS,
            predicted_class=1,
            probability=0.8,
            price_at_prediction=100.0,
            features={"f1": 0.8},
            label_kind=model.label_kind,
        )
    )
    db_session.flush()
    store_prediction(db_session, model, _result(inst, 0.2))
    db_session.flush()
    assert [r.horizon_days for r in _revs(db_session, inst)] == [5, 5]


def test_batch_processes_instruments_in_id_order(db_session, monkeypatch):
    from swing_trade_ml.services import watchlist_prediction as wp

    worlds = [_world(db_session, f"R7ORD{i}") for i in range(3)]
    model = worlds[0][1]
    insts = [w[0] for w in worlds]
    monkeypatch.setattr(wp, "get_active_model", lambda db, name: model)
    monkeypatch.setattr(wp.bar_gate, "skip_reason", lambda *a, **k: None)
    monkeypatch.setattr(wp.real_question, "resolve_model_name", lambda n: n)
    monkeypatch.setattr(wp.predict, "predict_instrument", lambda db, i, m, interval: _result(i, 0.9))
    order = []
    real = wp.prediction_store.store_prediction
    monkeypatch.setattr(
        wp.prediction_store,
        "store_prediction",
        lambda db, m, r, **k: (order.append(r.instrument_id), real(db, m, r, **k))[1],
    )
    real_execute = db_session.execute
    selects = []

    def spy(stmt, *a, **k):
        if "FROM instruments" in str(stmt) and "max(" not in str(stmt):
            selects.append(str(stmt))
        return real_execute(stmt, *a, **k)

    monkeypatch.setattr(db_session, "execute", spy)
    wp.predict_watchlist_fresh(db_session, interval="week")
    mine = [i for i in order if i in {x.id for x in insts}]
    assert mine == sorted(mine) and len(mine) == 3
    assert (
        selects and "ORDER BY instruments.id" in selects[0]
    )  # the database is told the order, not left to chance
