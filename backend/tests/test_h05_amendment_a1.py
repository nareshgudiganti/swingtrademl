# ruff: noqa: E501, N812, F811 (fixtures are imported by name; long test sentences)
"""h05 protocol amendment A1 (TM-093): the #972 ml/predict.py re-pin is accepted for run 1 ONLY, and only that exact
old -> new change. Everything else about a model identity is still compared exactly."""

from __future__ import annotations

import copy
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select

from swing_trade_ml.brain.lanes import h05_job, h05_models, h05_report, h05_service
from swing_trade_ml.brain.lanes import h05_protocol as P
from swing_trade_ml.db.models.lanes import H05Event, H05GroupDay, H05Run, H05Signal
from test_h05_service import (
    add_stock,
    fake_models,
    lane,  # noqa: F401  (fixture)
    make_run,
    unguarded,
)

OLD = "4c1c53e8e2406dec3da697c1d467006794124a8a7a63b9e439910ce074113815"
NEW = "21df03580b4affe7b6f8ed0ba8c807cc6a786c2135ecf4b30154a4b625edfe25"
PRED = "ml/predict.py"


def _old_identities():
    """What run 1 froze before #972: identical to today's, except the old predict.py pin."""
    out = {}
    for g, m in fake_models().items():
        ident = copy.deepcopy(m.identity())
        ident["feature_code"][PRED] = OLD
        out[g] = ident
    return out


def test_the_amendment_record_is_exact_and_part_of_the_hash():
    (a,) = P.PROTOCOL_AMENDMENTS
    assert a["id"] == "A1" and a["applies_to_run"] == 1
    assert a["feature_code_repins"] == {PRED: {"from": OLD, "to": NEW}}
    assert P.FEATURE_CODE_SHA256[PRED] == NEW
    assert a["approved_by"] == "owner" and a["approved_on"] == "2026-12-23" and "#972" in a["reason"]
    assert P.frozen_params().amendments[0]["id"] == "A1"
    before = P.protocol_hash()
    saved = P.PROTOCOL_AMENDMENTS
    try:
        P.PROTOCOL_AMENDMENTS = ()
        assert P.protocol_hash() != before  # the amendment is part of what the owner accepts
    finally:
        P.PROTOCOL_AMENDMENTS = saved


def test_run_one_frozen_with_the_old_pin_still_matches_the_current_models():
    h05_models.assert_same_models(_old_identities(), fake_models(), frozen_run_no=1)


def test_the_exception_is_refused_for_any_run_but_one_and_when_the_run_is_unknown():
    with pytest.raises(P.ProtocolError, match="identity changed"):
        h05_models.assert_same_models(_old_identities(), fake_models(), frozen_run_no=2)
    with pytest.raises(P.ProtocolError, match="identity changed"):
        h05_models.assert_same_models(_old_identities(), fake_models())


def test_an_unmatched_predict_pin_is_refused():
    frozen = _old_identities()
    frozen["mid"]["feature_code"][PRED] = "9" * 64  # neither the old nor the new pin
    with pytest.raises(P.ProtocolError, match="mid model identity changed"):
        h05_models.assert_same_models(frozen, fake_models(), frozen_run_no=1)


def test_the_reverse_direction_is_refused():
    now = fake_models()
    for m in now.values():
        m.identity = lambda m=m: {**type(m).identity(m), "feature_code": {**P.FEATURE_CODE_SHA256, PRED: OLD}}
    frozen = {g: m.identity() for g, m in fake_models().items()}  # frozen at NEW
    with pytest.raises(P.ProtocolError, match="identity changed"):
        h05_models.assert_same_models(frozen, now, frozen_run_no=1)


def test_a_change_to_another_feature_file_is_still_refused_even_with_the_predict_repin():
    frozen = _old_identities()
    frozen["large"]["feature_code"]["ml/features.py"] = "0" * 64
    with pytest.raises(P.ProtocolError, match="large model identity changed"):
        h05_models.assert_same_models(frozen, fake_models(), frozen_run_no=1)


@pytest.mark.parametrize(
    "field", ["sha256", "n_features", "libraries", "primary_basis", "train_end", "version"]
)
def test_any_other_identity_difference_is_still_refused(field):
    frozen = _old_identities()
    frozen["small"][field] = {"scikit-learn": "0.0"} if field == "libraries" else "different"
    with pytest.raises(P.ProtocolError, match="small model identity changed"):
        h05_models.assert_same_models(frozen, fake_models(), frozen_run_no=1)


def test_a_missing_feature_code_key_is_refused():
    frozen = _old_identities()
    del frozen["mid"]["feature_code"]["ml/market_context.py"]
    with pytest.raises(P.ProtocolError):
        h05_models.assert_same_models(frozen, fake_models(), frozen_run_no=1)


def test_the_stored_run_models_are_not_mutated():
    frozen = _old_identities()
    snapshot = copy.deepcopy(frozen)
    h05_models.assert_same_models(frozen, fake_models(), frozen_run_no=1)
    assert frozen == snapshot


# ---- the daily job on 24 Dec 08:30 IST: only 23 Dec can be recorded; 21 and 22 Dec stay missed -----------------

DEC21, DEC22, DEC23 = date(2026, 12, 21), date(2026, 12, 22), date(2026, 12, 23)
AT_0830 = datetime(2026, 12, 24, 3, 0, tzinfo=UTC)  # 08:30 IST, before the 09:00 cut-off
AT_1000 = datetime(2026, 12, 24, 4, 30, tzinfo=UTC)  # 10:00 IST, after the cut-off


def _a1_run(db, lane):
    groups = {"LRG1": "large", "MID1": "mid", "SML1": "small"}
    for i, s in enumerate(groups):
        add_stock(db, s, last=DEC23)
        lane.scores[s] = 0.9 - i / 10
    run = make_run(db, groups)
    with unguarded(db):
        run.start_day = DEC21
        run.end_day = date(2026, 12, 31)
        run.models = _old_identities()
    return run


def test_a_morning_pass_records_only_23_dec_and_21_and_22_dec_stay_missed(db_session, lane):
    run = _a1_run(db_session, lane)
    out = h05_job.run_daily(db_session, AT_0830)
    assert out["actions"][0]["state"] == "recorded"
    days = set(db_session.scalars(select(H05GroupDay.signal_day).where(H05GroupDay.run_id == run.id)))
    assert days == {DEC23}
    report = h05_report.build_report(db_session, now=AT_0830)["runs"][0]
    assert DEC21.isoformat() in report["days_missed"] and DEC22.isoformat() in report["days_missed"]
    assert DEC23.isoformat() not in report["days_missed"]
    a1 = report["protocol_amendments"][0]
    assert a1["id"] == "A1" and a1["signal_days_recorded"] == [DEC23.isoformat()]
    assert "grading" in a1["effect_on_results"] and a1["applies_to_run"] == 1


def test_a_pass_after_the_cutoff_records_nothing_for_23_dec(db_session, lane):
    run = _a1_run(db_session, lane)
    out = h05_job.run_daily(db_session, AT_1000)
    assert DEC23.isoformat() in out["actions"][0]["newly_missed_sessions"]
    assert db_session.scalar(select(H05Signal).where(H05Signal.run_id == run.id)) is None
    assert not list(db_session.scalars(select(H05Event).where(H05Event.kind == "lane_stopped_model_check")))


def test_a_changed_model_file_still_stops_the_lane_under_the_amendment(db_session, lane, monkeypatch):
    run = _a1_run(db_session, lane)
    monkeypatch.setattr(h05_service, "verify_models", lambda db: fake_models(sha="c" * 64))
    result = h05_service.score_day(db_session, run, DEC23, now=AT_0830)
    assert result["stopped"] and "identity changed" in result["reason"]


def test_report_lists_the_amendment_even_with_no_run_recorded_yet(db_session):
    rep = h05_report.build_report(db_session)
    assert rep["protocol_amendments"][0]["id"] == "A1"
    assert rep["protocol_amendments"][0]["signal_days_recorded"] == []


def test_a_new_run_two_or_three_is_refused_when_run_one_froze_the_old_pin(db_session, monkeypatch):
    """Owner 24 Dec: A1 is for run 1 only. Starting run 2/3 uses the exact comparison, no A1 exception."""
    monkeypatch.setattr(P, "require_runnable", lambda *a, **k: None)
    monkeypatch.setattr(h05_service, "verify_models", lambda db: fake_models())
    monkeypatch.setattr(h05_service, "build_universe", lambda db: ({"A1": "large"}, {}, "u1"))
    monkeypatch.setattr(h05_service, "parity_report", lambda db, models: {"ok": True, "groups": {}})
    run1 = make_run(db_session, {"A1": "large"}, run_no=1)
    with unguarded(db_session):
        run1.models = _old_identities()
        run1.status = "closed"
        run1.end_day = date(2026, 12, 31)
    with pytest.raises(P.ProtocolError, match="identity changed"):
        h05_service.start_run(db_session, 2, date(2027, 1, 4), date(2027, 2, 26))
    assert db_session.scalar(select(H05Run).where(H05Run.run_no == 2)) is None
