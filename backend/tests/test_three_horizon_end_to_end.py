# ruff: noqa: E501 (long lines in test code)
"""Owner check 10 (#218): one synthetic end-to-end run proving the 5D, 10D and 15D chains stay separate.

One database, three real `ml_models` rows (horizons 5, 10 and 15, each with its own target and stop), two stocks, and
synthetic candles. No model is trained and no artifact is loaded: scores are fixed numbers handed to
`ml.prediction_store.store_prediction`. The chain under test, once per horizon, in one run:

    store_prediction -> predictions + prediction_revisions
      -> evaluate_pending_predictions   (the h05-pinned grader, unmodified)
      -> brain/horizons run_all_horizons + HorizonStore.evaluate_due (research_caller=True: 10D and 15D are research-only)
      -> services/horizon_records.save_record (horizon_records)
      -> services/scan_rank_writer.write_final_pass (scan_runs + horizon_ranks)
      -> score ledger rows -> GET /ml/score-recipes/{symbol}

Every horizon gets scores from its own disjoint set of sentinel numbers (see SCORES, REVISED), so a 5D score showing up
in a 10D or 15D record, rank, revision or ledger group is caught by value, not only by label.

What this proves
* Each horizon's rows carry only that horizon's model and horizon (records, ranks, scan runs, revisions, ledger groups).
* `evaluate_pending_predictions` grades a 10D and a 15D `predictions` row at the model's own `prediction_horizon_days`,
  `target_return_pct` and `stop_return_pct`: the same candles give different answers for the two models, and a 15D row
  with only 10 bars after it stays pending while the 10D row is graded.
* A re-score of the same bar before evaluation keeps revision 1's score and stores the model's `horizon_days`; after
  evaluation a re-score is logged but the scored `predictions` row stays frozen.

What it cannot prove
* The production pipeline only produces 5D predictions today (`ml/predict.py` scores one model and the nightly path has no
  10D or 15D model), so the 10D and 15D chains run on synthetic models and fixed scores, not on real model output.
* The step from a stored prediction to a horizon record is done here by the test (it builds `ModelOutput` from the stored
  prediction and calls the workflow); no production code does that hand-over yet. Likewise the ledger rows are appended by
  the test from the stored horizon records.
* The two graders are different questions (see `brain/horizons/evaluate.py`): the prediction grader walks the model's own
  target and stop, the horizon record uses the policy's. The models here are given the same numbers as the policies so
  the two can be compared; that match is a test setup choice, not something production enforces.

The reviewer's gap list this file covers
1. No chain test with three real `ml_models` rows of horizons 5, 10 and 15 in one run, with no 5D score in any 10D or 15D
   record, rank, revision or ledger group.
2. `evaluate_pending_predictions` was never shown to grade 10D and 15D rows at their own horizon, target and stop.
3. Revision handling (revision 1 keeps its score and horizon; a re-score after evaluation does not move the scored row).

Already covered elsewhere and not repeated: ledger card grouping (#682), CRLF and recipe-id determinism (#665),
scan-writer concurrency and the empty-pass fix.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text

from swing_trade_ml.brain.horizons import HorizonStore, ModelOutput
from swing_trade_ml.brain.horizons import run_all_horizons as _run_all_horizons
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.horizon import HorizonRecordRow
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.ml import MLModel, Prediction, PredictionRevision
from swing_trade_ml.db.models.scan import HorizonRankRow, ScanRunRow
from swing_trade_ml.ml import predict
from swing_trade_ml.ml.prediction_store import StoreOutcome, store_prediction
from swing_trade_ml.services import horizon_records as hr
from swing_trade_ml.services import scan_rank_writer as srw
from swing_trade_ml.services.identity import ledger, writer

HEADERS = {"X-API-Key": "test-api-key"}
HORIZONS = (5, 10, 15)
_TOKENS = iter(range(218_000, 218_900))

# Weekday sessions from Monday 2026-09-07; the signal session is the first. Long past, so every window has elapsed.
SESSIONS = tuple(d for i in range(45) if (d := date(2026, 9, 7) + timedelta(days=i)).weekday() < 5)
SIGNAL = SESSIONS[0]
AS_OF = SESSIONS[25]

# Each model's own rule. Same numbers as the horizon policies so the two graders can be compared.
RULES = {5: (0.02, 0.04), 10: (0.06, 0.035), 15: (0.08, 0.04)}

# Sentinel scores, one disjoint set per horizon. (stock A, stock B)
SCORES = {5: (0.91, 0.64), 10: (0.62, 0.83), 15: (0.55, 0.88)}
REVISED = {5: (0.71, 0.66), 10: (0.58, 0.81), 15: (0.52, 0.86)}


def _stamp(day: date) -> datetime:
    """Daily candles are stamped IST midnight."""
    return datetime.combine(day, time(0), tzinfo=IST)


def _bars(
    spikes: dict[int, tuple[float, float]] | None = None,
) -> dict[date, tuple[float, float, float, float]]:
    """Sessions 1..15 after the signal: flat inside +-1% unless `spikes` says {session: (high, low)}."""
    out = {}
    for n in range(1, 16):
        high, low = (spikes or {}).get(n, (100.9, 99.2))
        out[SESSIONS[n]] = (100.0, high, low, 100.3)
    return out


# Stock A: +2.5% on session 3 (5D target), +6.5% on session 8 (10D target), +8.5% on session 12 (15D target).
BARS_A = _bars({3: (102.5, 99.2), 8: (106.5, 99.2), 12: (108.5, 99.2)})
# Stock B: -3.8% on session 7: past the 5-session window, through the 10D stop (3.5%), not through the 15D stop (4%).
BARS_B = _bars({7: (100.9, 96.2)})


def _instrument(db, symbol: str) -> Instrument:
    inst = Instrument(
        instrument_token=next(_TOKENS),
        tradingsymbol=symbol,
        exchange="NSE",
        name=f"{symbol} Ltd",
        instrument_type="EQ",
        segment="NSE",
        is_active=True,
        is_watchlisted=True,
    )
    db.add(inst)
    db.flush()
    return inst


def _add_candles(db, inst, bars) -> None:
    db.add(
        Candle(
            instrument_id=inst.id, interval="day", ts=_stamp(SIGNAL), open=100, high=100, low=100, close=100
        )
    )
    for day, (o, h, low, c) in bars.items():
        db.add(
            Candle(instrument_id=inst.id, interval="day", ts=_stamp(day), open=o, high=h, low=low, close=c)
        )
    db.flush()


def _model(db, horizon: int, tag: str, *, kind: str = "barrier") -> MLModel:
    target, stop = RULES[horizon]
    row = MLModel(
        name=f"e2e_{tag}_h{horizon}",
        version="v1",
        algorithm="synthetic",
        status="ACTIVE",
        prediction_horizon_days=horizon,
        target_return_pct=target,
        stop_return_pct=stop if kind == "barrier" else None,
        label_kind=kind,
        model_role="final",
        feature_names=["a"],
        training_symbols=["X"],
        activated_at=datetime.now(UTC),
    )
    db.add(row)
    db.flush()
    return row


def _result(inst, probability: float, *, ts: datetime | None = None, price: float = 100.0):
    return predict.PredictionResult(
        instrument_id=inst.id,
        symbol=inst.tradingsymbol,
        probability=probability,
        predicted_class=int(probability >= 0.5),
        price=price,
        ts=ts or _stamp(SIGNAL),
        features={"sentinel": probability},
    )


def _world(db, tag: str = "chain"):
    """Two stocks, three models (5, 10, 15), every model's score stored for both stocks."""
    db_unwatch(db)
    a, b = _instrument(db, f"E2EA{tag}".upper()), _instrument(db, f"E2EB{tag}".upper())
    _add_candles(db, a, BARS_A)
    _add_candles(db, b, BARS_B)
    models = {h: _model(db, h, tag) for h in HORIZONS}
    for h in HORIZONS:
        for inst, score in zip((a, b), SCORES[h], strict=True):
            outcome = store_prediction(db, models[h], _result(inst, score), recipe=None)
            assert outcome == StoreOutcome.INSERTED
    db.flush()
    return SimpleNamespace(a=a, b=b, models=models)


def db_unwatch(db) -> None:
    """Only the stocks this test creates are followed: clear the flag on anything already in the database."""
    db.execute(text("UPDATE instruments SET is_watchlisted = false"))
    db.flush()


def _preds(db, model: MLModel) -> list[Prediction]:
    db.expire_all()
    return list(
        db.scalars(
            select(Prediction).where(Prediction.model_id == model.id).order_by(Prediction.instrument_id)
        )
    )


def _revs(db, model: MLModel) -> list[PredictionRevision]:
    db.expire_all()
    return list(
        db.scalars(
            select(PredictionRevision)
            .where(PredictionRevision.model_id == model.id)
            .order_by(PredictionRevision.instrument_id, PredictionRevision.revision)
        )
    )


def _other_scores(h: int) -> set[float]:
    """Every sentinel score that belongs to some horizon other than `h` (original and revised)."""
    return {s for k in HORIZONS if k != h for s in SCORES[k] + REVISED[k]}


# ----------------------------------------------------------------------------------------- the full chain


def test_three_horizon_chain_keeps_every_stage_separate(db_session, client):
    db = db_session
    w = _world(db)
    by_id = {m.id: h for h, m in w.models.items()}

    # 1. stored predictions and their revision 1 carry only their own model and horizon
    for h, model in w.models.items():
        preds, revs = _preds(db, model), _revs(db, model)
        assert [p.probability for p in preds] == list(SCORES[h])
        assert [(r.revision, r.horizon_days, r.probability) for r in revs] == [
            (1, h, SCORES[h][0]),
            (1, h, SCORES[h][1]),
        ]
        assert not {p.probability for p in preds} & _other_scores(h)

    # 2. the (unmodified) grader scores each row at its own horizon
    assert predict.evaluate_pending_predictions(db) == 6
    graded = {h: {p.instrument_id: p for p in _preds(db, m)} for h, m in w.models.items()}
    for h in HORIZONS:
        for p in graded[h].values():
            assert p.evaluated_at is not None and p.actual_return is not None
    target = {h: RULES[h][0] for h in HORIZONS}
    # stock A reaches each horizon's own target, at a different session for each horizon
    for h in HORIZONS:
        assert graded[h][w.a.id].was_correct is True
        assert graded[h][w.a.id].actual_return == pytest.approx(target[h])
    # stock B: stopped out only under the 10D rule (3.5%); 5D and 15D end without a hit
    assert graded[10][w.b.id].actual_return == pytest.approx(-0.035)
    assert graded[10][w.b.id].was_correct is False
    for h in (5, 15):
        assert graded[h][w.b.id].actual_return > -0.01 and graded[h][w.b.id].was_correct is False

    # 3. the three Brain workflows, one run, outputs built from the stored predictions
    store = HorizonStore()
    for inst in (w.a, w.b):
        outputs = []
        for model in w.models.values():
            pred = next(p for p in _preds(db, model) if p.instrument_id == inst.id)
            outputs.append(
                ModelOutput(
                    model_name=model.name,
                    model_version=model.version,
                    forecast_horizon_sessions=model.prediction_horizon_days,
                    role=model.model_role,
                    symbol=inst.tradingsymbol,
                    input_session=SIGNAL,
                    input_close=pred.price_at_prediction,
                    score=pred.probability,
                )
            )
        records = _run_all_horizons(
            SIGNAL, outputs, SESSIONS, store, symbol=inst.tradingsymbol, research_caller=True
        )
        for h, rec in records.items():
            assert (rec.decision_horizon, rec.model_name, rec.score) == (
                h,
                w.models[h].name,
                SCORES[h][0 if inst is w.a else 1],
            )
    store.evaluate_due(SESSIONS, {w.a.tradingsymbol: BARS_A, w.b.tradingsymbol: BARS_B}, as_of=AS_OF)
    exits = {
        (h, rec.symbol): (ev.exit_reason, ev.exit_session, ev.label)
        for h in HORIZONS
        for rec, ev in zip(store.runs(h), store.evaluations(h), strict=True)
    }
    sym_a, sym_b = w.a.tradingsymbol, w.b.tradingsymbol
    assert exits == {
        (5, sym_a): ("target", SESSIONS[3], 1),
        (10, sym_a): ("target", SESSIONS[8], 1),
        (15, sym_a): ("target", SESSIONS[12], 1),
        (5, sym_b): ("time", SESSIONS[5], 0),
        (10, sym_b): ("stop", SESSIONS[7], 0),
        (15, sym_b): ("time", SESSIONS[15], 0),
    }
    # the horizon label and the prediction grade agree on which stock reached its target
    for h in HORIZONS:
        assert (exits[(h, sym_a)][2] == 1) == graded[h][w.a.id].was_correct

    # 4. persist the records and check each horizon's rows
    sid = {inst.id: writer.ensure_for_instrument(db, inst) for inst in (w.a, w.b)}
    for h in HORIZONS:
        for rec in store.runs(h):
            inst = w.a if rec.symbol == sym_a else w.b
            hr.save_record(db, rec, security_id=sid[inst.id], model_id=w.models[h].id)
    db.flush()
    rows = list(db.scalars(select(HorizonRecordRow).order_by(HorizonRecordRow.id)))
    assert len(rows) == 6
    for row in rows:
        h = row.horizon_days
        assert (row.model_id, row.model_name) == (w.models[h].id, w.models[h].name)
        assert row.score in SCORES[h] and row.score not in _other_scores(h)
        assert row.research_only is (h != 5)

    # 5. ranks: one scan run per horizon, ranked only from that horizon's model
    summaries = srw.write_final_pass(db, SIGNAL)
    assert [(s.horizon, s.written, s.ranked) for s in summaries] == [
        (5, True, 2),
        (10, True, 2),
        (15, True, 2),
    ]
    runs = {r.horizon_days: r for r in db.scalars(select(ScanRunRow))}
    assert len(runs) == 3
    expected_first = {5: w.a.id, 10: w.b.id, 15: w.b.id}  # who each horizon's own scores put first
    for h in HORIZONS:
        m = w.models[h]
        assert json.loads(runs[h].model_versions) == [f"{m.id}:{m.name}:{m.version}"]
        ranked = list(
            db.scalars(
                select(HorizonRankRow)
                .where(HorizonRankRow.horizon_days == h)
                .order_by(HorizonRankRow.rank_no)
            )
        )
        assert [r.rank_no for r in ranked] == [1, 2]
        assert {r.model_id for r in ranked} == {m.id} and {r.scan_run_id for r in ranked} == {runs[h].id}
        for r in ranked:
            rec = db.get(HorizonRecordRow, r.horizon_record_id)
            assert (rec.horizon_days, rec.model_id) == (h, m.id)
            assert rec.score in SCORES[h] and rec.score not in _other_scores(h)
        first = db.get(HorizonRecordRow, ranked[0].horizon_record_id)
        assert first.security_id == sid[expected_first[h]]
    assert {r.model_id for r in db.scalars(select(HorizonRankRow))} == set(by_id)

    # 6. ledger rows built from the horizon records, then the owner-facing groups
    for row in rows:
        ledger.append_score(
            db,
            security_id=row.security_id,
            session_date=SIGNAL,
            source="v1_scan",
            score=row.score,
            horizon_days=row.horizon_days,
            model_name=row.model_name,
            model_version=row.model_version,
            model_id=row.model_id,
        )
    db.commit()
    for inst, idx in ((w.a, 0), (w.b, 1)):
        body = client.get(f"/api/v1/ml/score-recipes/{inst.tradingsymbol}", headers=HEADERS)
        assert body.status_code == 200, body.text
        groups = body.json()["groups"]
        assert [g["horizon_days"] for g in groups] == [5, 10, 15]
        for g in groups:
            h = g["horizon_days"]
            assert [r["score"] for r in g["rows"]] == [SCORES[h][idx]]
            assert {r["horizon_days"] for r in g["rows"]} == {h}
            assert not {r["score"] for r in g["rows"]} & _other_scores(h)


# ------------------------------------------- gap 2: the grader uses each model's own horizon, target and stop


def test_the_grader_uses_each_models_own_target_and_stop_on_the_same_candles(db_session):
    """One stock, one signal bar, one set of candles, a 10D and a 15D barrier model.

    Session 7 dips 3.8% (through the 10D model's 3.5% stop, not the 15D model's 4%). Session 8 reaches +6.5% (through the
    10D target, not the 15D one). Session 12 reaches +8.5% (inside the 15-bar window only). Graded at the wrong horizon,
    target or stop, one of the two answers would change."""
    db = db_session
    inst = _instrument(db, "E2EOWNRULE")
    _add_candles(db, inst, _bars({7: (100.9, 96.2), 8: (106.5, 99.2), 12: (108.5, 99.2)}))
    m10, m15 = _model(db, 10, "own"), _model(db, 15, "own")
    store_prediction(db, m10, _result(inst, 0.9))
    store_prediction(db, m15, _result(inst, 0.9))
    db.flush()

    assert predict.evaluate_pending_predictions(db) == 2
    (p10,), (p15,) = _preds(db, m10), _preds(db, m15)
    # 10D: stop first (session 7), at its own 3.5%, not the target reached a session later
    assert (p10.was_correct, p10.actual_return) == (False, pytest.approx(-0.035))
    # 15D: its own 4% stop is not touched; its own 8% target is reached on session 12, beyond a 10-bar window
    assert (p15.was_correct, p15.actual_return) == (True, pytest.approx(0.08))


def test_a_ten_day_target_hit_is_not_a_fifteen_day_target_hit(db_session):
    db = db_session
    inst = _instrument(db, "E2ETARGET")
    _add_candles(db, inst, _bars({8: (106.5, 99.2)}))
    m10, m15 = _model(db, 10, "tgt"), _model(db, 15, "tgt")
    store_prediction(db, m10, _result(inst, 0.9))
    store_prediction(db, m15, _result(inst, 0.9))
    db.flush()
    assert predict.evaluate_pending_predictions(db) == 2
    (p10,), (p15,) = _preds(db, m10), _preds(db, m15)
    assert (p10.was_correct, p10.actual_return) == (True, pytest.approx(0.06))
    assert p15.was_correct is False and p15.actual_return < 0.06  # +6.5% never reaches the 15D model's 8%


def test_a_fifteen_day_row_waits_for_fifteen_bars_while_a_ten_day_row_is_graded(db_session):
    db = db_session
    inst = _instrument(db, "E2EWAIT")
    # Only 10 bars after the signal, none touching any line. The signal is recent, so the "settle with what traded"
    # guard (past 2 x horizon + 10 calendar days) does not apply: only the missing bars keep the 15D row pending.
    cursor = datetime.now(UTC).astimezone(IST).date() - timedelta(days=14)
    days = []
    while len(days) < 11:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor += timedelta(days=1)
    db.add(
        Candle(
            instrument_id=inst.id, interval="day", ts=_stamp(days[0]), open=100, high=100, low=100, close=100
        )
    )
    for d in days[1:]:
        db.add(
            Candle(
                instrument_id=inst.id,
                interval="day",
                ts=_stamp(d),
                open=100,
                high=100.9,
                low=99.2,
                close=100.3,
            )
        )
    db.flush()
    m10, m15 = _model(db, 10, "wait"), _model(db, 15, "wait")
    store_prediction(db, m10, _result(inst, 0.9, ts=_stamp(days[0])))
    store_prediction(db, m15, _result(inst, 0.9, ts=_stamp(days[0])))
    db.flush()
    assert predict.evaluate_pending_predictions(db) == 1
    (p10,), (p15,) = _preds(db, m10), _preds(db, m15)
    assert p10.evaluated_at is not None
    assert p15.evaluated_at is None and p15.was_correct is None


def test_endpoint_rows_are_graded_at_their_own_horizon_and_target(db_session):
    """Endpoint-kind models: the return is read at the model's own horizon, compared with its own target."""
    db = db_session
    inst = _instrument(db, "E2EENDPT")
    ts = _stamp(SIGNAL)
    for days_after, close in ((3, 101.0), (10, 107.0), (17, 90.0)):  # calendar days after the signal
        d = ts + timedelta(days=days_after)
        db.add(
            Candle(
                instrument_id=inst.id, interval="day", ts=d, open=close, high=close, low=close, close=close
            )
        )
    db.flush()
    m10, m15 = _model(db, 10, "endpt", kind="endpoint"), _model(db, 15, "endpt", kind="endpoint")
    store_prediction(db, m10, _result(inst, 0.9))
    store_prediction(db, m15, _result(inst, 0.9))
    db.flush()
    assert predict.evaluate_pending_predictions(db) == 2
    (p10,), (p15,) = _preds(db, m10), _preds(db, m15)
    assert p10.actual_return == pytest.approx(0.07) and p10.was_correct is True  # +7% >= its 6% target
    assert (
        p15.actual_return == pytest.approx(-0.10) and p15.was_correct is False
    )  # read ~15 days out, not at day 10


# ---------------------------------------------------------------------------------- gap 3: revisions


def test_a_rescore_before_evaluation_keeps_revision_one_and_stores_the_right_horizon(db_session):
    db = db_session
    w = _world(db, "rev")
    for h in HORIZONS:
        for inst, new in zip((w.a, w.b), REVISED[h], strict=True):
            assert store_prediction(db, w.models[h], _result(inst, new)) == StoreOutcome.REFRESHED
    db.flush()
    for h, model in w.models.items():
        revs = _revs(db, model)
        assert [(r.revision, r.horizon_days) for r in revs] == [(1, h), (2, h), (1, h), (2, h)]
        first_a, second_a, first_b, second_b = revs
        assert (first_a.probability, second_a.probability) == (SCORES[h][0], REVISED[h][0])
        assert (first_b.probability, second_b.probability) == (SCORES[h][1], REVISED[h][1])
        assert second_a.supersedes_id == first_a.id and second_b.supersedes_id == first_b.id
        # nothing from another horizon, original or revised
        assert not {r.probability for r in revs} & _other_scores(h)
        # the current row shows the re-score, not the original
        assert [p.probability for p in _preds(db, model)] == list(REVISED[h])


def test_a_rescore_after_evaluation_is_logged_but_the_scored_row_stays_frozen(db_session):
    db = db_session
    w = _world(db, "frz")
    assert predict.evaluate_pending_predictions(db) == 6
    before = {
        h: [(p.probability, p.actual_return, p.was_correct) for p in _preds(db, m)]
        for h, m in w.models.items()
    }
    for h in HORIZONS:
        for inst, new in zip((w.a, w.b), REVISED[h], strict=True):
            assert store_prediction(db, w.models[h], _result(inst, new)) == StoreOutcome.LOGGED_ONLY
    db.flush()
    for h, model in w.models.items():
        assert [(p.probability, p.actual_return, p.was_correct) for p in _preds(db, model)] == before[h]
        revs = _revs(db, model)
        assert [(r.revision, r.horizon_days) for r in revs] == [(1, h), (2, h), (1, h), (2, h)]
        assert [r.probability for r in revs] == [SCORES[h][0], REVISED[h][0], SCORES[h][1], REVISED[h][1]]
        assert not {r.probability for r in revs} & _other_scores(h)
