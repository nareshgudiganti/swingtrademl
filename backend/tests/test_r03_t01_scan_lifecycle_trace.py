# ruff: noqa: E501, F811 (long plain-English test text; fixtures are imported by name)
"""R03-T01 audit trace: one synthetic day across the data load, the scan and the persisted results, with the legacy
trading path and the research record path told apart (evidence only, #357, #266; tests only, no production code).

The day is built on the existing joined fixture of `test_5d_flow_scenarios_356.py` (stored history one session short,
the newest bar arriving only through the stubbed Kite load, then `predict_watchlist_fresh` and `engine.run_strategy` on
a fixed clock and the real paper broker). That fixture is the LEGACY path: it writes predictions, signals, orders and
positions. This file then runs the RESEARCH record path on the same day (`horizon_nightly.record_day`, then
`scan_rank_writer.write_final_pass`) and checks, row by row, that:

- the legacy path wrote no horizon record, no scan_runs row and no rank;
- the research path wrote a record linked back to the legacy prediction, a scan_runs row per horizon and a rank for 5
  sessions only (10 and 15 say "no ranking model"), and wrote no signal, order or position;
- when the data load brings nothing, no prediction, signal, order or rank is written; the research lane leaves one
  visible no-data record (NO_DECISION, run_ref "no-data") and the 5-session scan_runs row that record makes possible.

Kite is never called; the model is a stub; every write rolls back. Needs the test database.
"""

from __future__ import annotations

import json

from sqlalchemy import func, select, text

from swing_trade_ml.db.models.horizon import HorizonRecordRow
from swing_trade_ml.db.models.ml import MLModel, Prediction
from swing_trade_ml.db.models.scan import HorizonRankRow, ScanRunRow
from swing_trade_ml.db.models.trading import Order, Position, Signal
from swing_trade_ml.services import horizon_nightly as hn
from swing_trade_ml.services import scan_rank_writer as srw

# Reused on purpose: the joined fixture, its stub model world and its "Kite logged out" guard.
from test_5d_flow_scenarios_356 import (  # noqa: F401  (fixtures are used by name)
    _ingest_day_then_scan,
    _no_live_kite,
    stub_model_world,
)


def _count(db, model, *where) -> int:
    return db.scalar(select(func.count()).select_from(model).where(*where))


def _legacy_counts(db, inst) -> dict[str, int]:
    """Only this test's stock, so rows left in a non-empty test database cannot change the answer."""
    return {
        m.__name__: _count(db, m, m.instrument_id == inst.id) for m in (Prediction, Signal, Order, Position)
    }


def _research_counts(db, current) -> dict[str, int]:
    """Only this test's session."""
    return {
        m.__name__: _count(db, m, m.session_date == current)
        for m in (HorizonRecordRow, ScanRunRow, HorizonRankRow)
    }


def _follow_only(db, inst) -> None:
    """The writer ranks the followed stocks; keep only this test's stock followed (as test_scan_rank_writer does)."""
    db.execute(text("UPDATE instruments SET is_watchlisted = false WHERE id <> :i"), {"i": inst.id})
    db.flush()


def _make_the_stub_model_a_five_day_model(db, tag: str, role: str | None = "final") -> MLModel:
    """Production's model 2 is a 5-session model. The fixture's stub model has the column default (15), which the
    research lane correctly refuses for 5 sessions, so set the horizon the way the registry row would have it."""
    model = db.scalars(select(MLModel).where(MLModel.version == tag)).one()
    model.prediction_horizon_days = 5
    model.model_role = role  # a model with no role is "not approved for decisions" (see the third test)
    db.flush()
    return model


def test_r03_the_legacy_scan_and_the_research_records_leave_separate_rows_for_one_day(
    db_session, stub_model_world, monkeypatch
):
    inst, current, stored, scored, result = _ingest_day_then_scan(
        db_session, monkeypatch, "R03TRACE", delivered=True
    )
    model = _make_the_stub_model_a_five_day_model(db_session, "r03-r03trace")
    _follow_only(db_session, inst)

    # 1. LEGACY path: load -> prediction -> signal -> paper fill, and nothing from the research lane.
    assert stored["R03TRACE"] == 1 and [r.symbol for r in scored] == ["R03TRACE"]
    assert result.errors == [] and result.buys == 1 and result.executed == 1
    legacy = _legacy_counts(db_session, inst)
    assert legacy["Prediction"] == 1 and legacy["Signal"] >= 1 and legacy["Position"] >= 1
    assert _research_counts(db_session, current) == {
        "HorizonRecordRow": 0,
        "ScanRunRow": 0,
        "HorizonRankRow": 0,
    }
    prediction = db_session.execute(
        select(Prediction).where(Prediction.instrument_id == inst.id)
    ).scalar_one()

    # 2. RESEARCH path on the same day: records, then the scan record and ranks.
    summary = hn.record_day(db_session, current, finalize=True)
    assert summary.recorded == 1
    record = db_session.execute(
        select(HorizonRecordRow).where(HorizonRecordRow.session_date == current)
    ).scalar_one()
    assert (record.horizon_days, record.session_date, record.model_id) == (5, current, model.id)
    assert record.run_ref == f"prediction:{prediction.id}"  # the link back to the legacy prediction row
    assert record.score == prediction.probability

    passes = {s.horizon: s for s in srw.write_final_pass(db_session, current)}
    assert [passes[h].written for h in (5, 10, 15)] == [True, True, True]
    assert (passes[5].universe, passes[5].scored, passes[5].ranked) == (1, 1, 1)
    assert passes[10].no_model and passes[15].no_model and passes[10].ranked == passes[15].ranked == 0
    runs = {
        r.horizon_days: r
        for r in db_session.scalars(select(ScanRunRow).where(ScanRunRow.session_date == current))
    }
    assert set(runs) == {5, 10, 15} and all(r.is_final and r.session_date == current for r in runs.values())
    assert json.loads(runs[5].model_versions) == [f"{model.id}:{model.name}:{model.version}"]
    assert json.loads(runs[10].model_versions) == [srw.no_model_text(10)]
    (rank,) = db_session.scalars(select(HorizonRankRow).where(HorizonRankRow.session_date == current)).all()
    assert (rank.horizon_days, rank.rank_no, rank.cohort_size, rank.horizon_record_id) == (5, 1, 1, record.id)

    # 3. The research path changed nothing the legacy path owns.
    assert _legacy_counts(db_session, inst) == legacy


def test_r03_control_when_the_data_load_brings_nothing_only_a_visible_no_data_record_and_scan_row_remain(
    db_session, stub_model_world, monkeypatch
):
    inst, current, stored, scored, result = _ingest_day_then_scan(
        db_session, monkeypatch, "R03TRNONE", delivered=False
    )
    _make_the_stub_model_a_five_day_model(db_session, "r03-r03trnone")
    _follow_only(db_session, inst)
    legacy = _legacy_counts(db_session, inst)

    summary = hn.record_day(db_session, current, finalize=True)
    passes = {s.horizon: s for s in srw.write_final_pass(db_session, current)}

    assert stored["R03TRNONE"] == 0 and scored == [] and legacy["Prediction"] == 0
    assert result.buys == 0 and result.executed == 0
    # no prediction, signal, order or rank. The research lane's finalize step writes ONE explicit no-data record
    # (NO_DECISION, run_ref "no-data", no score); that record is what lets the 5-session scan_runs row be written.
    assert summary.recorded == 0 and summary.no_data == 1
    record = db_session.execute(
        select(HorizonRecordRow).where(HorizonRecordRow.session_date == current)
    ).scalar_one()
    assert record.decision == "NO_DECISION" and record.run_ref == "no-data" and record.score is None
    assert _count(db_session, HorizonRankRow, HorizonRankRow.session_date == current) == 0
    # the pass is recorded and says plainly that the stock was stale, not scored
    assert passes[5].written and (passes[5].universe, passes[5].scored, passes[5].stale) == (1, 0, 1)
    assert _legacy_counts(db_session, inst) == legacy


def test_r03_safe_fallback_the_legacy_path_scores_a_roleless_model_but_the_research_record_has_no_decision_score_or_rank(
    db_session, stub_model_world, monkeypatch
):
    inst, current, *_ = _ingest_day_then_scan(db_session, monkeypatch, "R03TRROLE", delivered=True)
    _make_the_stub_model_a_five_day_model(db_session, "r03-r03trrole", role=None)
    _follow_only(db_session, inst)

    hn.record_day(db_session, current, finalize=True)
    srw.write_final_pass(db_session, current)

    record = db_session.execute(
        select(HorizonRecordRow).where(HorizonRecordRow.session_date == current)
    ).scalar_one()
    prediction = db_session.execute(
        select(Prediction).where(Prediction.instrument_id == inst.id)
    ).scalar_one()
    assert record.run_ref == f"prediction:{prediction.id}"  # from the real prediction, not the no-data path
    assert record.decision == "NO_DECISION" and record.score is None
    assert "not approved for decisions" in record.reason
    assert _count(db_session, HorizonRankRow, HorizonRankRow.session_date == current) == 0
