# ruff: noqa: E501  (long plain-English text)
"""#526 R1: the weekly train/serve parity row. Fictional models and results only; nothing real is rebuilt here."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import pytest

from swing_trade_ml.brain.lanes import h05_weekly_parity as wp
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import ModelStatus
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.services import brain_daily_check as daily
from swing_trade_ml.services import model_parity as mp

TODAY = date(2026, 12, 13)  # a Sunday
NOW = datetime(2026, 12, 14, 4, 0, tzinfo=UTC)


def _group(*, train_ok=True, prod_bad=(), order_ok=True):
    return {
        "rows_compared": 5000,
        "n_inputs": 46,
        "order_matches_code": order_ok,
        "training_basis": {
            "ok": train_ok,
            "inputs_failing": []
            if train_ok
            else [{"input": "rsi_14", "mean_shift_sd": 0.6, "sd_ratio": 1.0}],
        },
        "production_path": {"ok": not prod_bad, "inputs_failing": list(prod_bad)},
    }


OBV = {"input": "obv_slope", "mean_shift_sd": 0.9, "sd_ratio": 0.1}


def _build(db, results, **kw):
    return wp.build_report(db, TODAY, verify=lambda d: dict(results), check_group=lambda d, m: m, **kw)


@pytest.fixture()
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "RELIABILITY_REPORT_DIR", str(tmp_path))
    return tmp_path


def _write(folder, report, day=TODAY):
    wp.report_path(folder, day).write_text(json.dumps(report), encoding="utf-8")


def test_a_served_difference_is_a_finding_even_when_the_training_rebuild_passes(db_session, folder):
    """The h05 report's overall ok flag reads only the training table; the row must read both."""
    report = _build(db_session, {"large": _group(prod_bad=[OBV]), "mid": _group(), "small": _group()})
    assert (
        report["groups"]["large"]["status"] == mp.DIFFERS_SERVED
        and report["groups"]["mid"]["status"] == mp.MATCHES
    )
    _write(folder, report)
    row = daily.check_model_parity_row(NOW)
    assert row["ok"] is False and row["level"] == "warn"
    assert (
        "obv_slope (+0.9 standard deviations, spread 0.10x)" in row["detail"]
        and "large: 1 input(s)" in row["detail"]
    )


def test_a_training_rebuild_that_does_not_match_is_a_different_finding(db_session, folder):
    report = _build(db_session, {"large": _group(train_ok=False)})
    assert report["groups"]["large"]["status"] == mp.CANNOT_REPRODUCE
    _write(folder, report)
    row = mp.check_model_parity(NOW)
    assert row["level"] == "warn" and "cannot reproduce what the model learnt" in row["detail"]
    order = _build(db_session, {"large": _group(order_ok=False)})
    assert order["groups"]["large"]["status"] == mp.ORDER_DIFFERS


def test_every_pinned_model_matching_is_the_only_ok(db_session, folder):
    _write(folder, _build(db_session, {"large": _group(), "mid": _group(), "small": _group()}))
    row = mp.check_model_parity(NOW)
    assert row["ok"] is True and row["level"] == "ok" and "large, mid, small" in row["detail"]


def test_a_refusal_to_verify_is_a_warning_not_a_crash(db_session, folder):
    def refuse(db):
        raise RuntimeError("feature code changed since the protocol froze it: ['ml/features.py']")

    report = wp.build_report(db_session, TODAY, verify=refuse, check_group=lambda d, m: {})
    assert report["status"] == mp.CANNOT_VERIFY
    _write(folder, report)
    row = mp.check_model_parity(NOW)
    assert (
        row["level"] == "warn"
        and "could not be verified" in row["detail"]
        and "ml/features.py" in row["detail"]
    )


def test_no_file_old_file_stale_file_and_a_damaged_file_never_read_ok(folder):
    assert mp.check_model_parity(NOW)["level"] == "info"  # no report yet
    good = {
        "day": (TODAY - timedelta(days=11)).isoformat(),
        "status": "checked",
        "groups": {"l": {"status": mp.MATCHES}},
    }
    _write(folder, good, TODAY - timedelta(days=11))
    old = mp.check_model_parity(NOW)
    assert old["level"] == "info" and "not this week" in old["detail"]
    for p in folder.glob("*.json"):
        p.unlink()
    stale = {**good, "day": (TODAY - timedelta(days=20)).isoformat()}
    _write(folder, stale, TODAY - timedelta(days=20))
    assert mp.check_model_parity(NOW)["level"] == "warn"
    wp.report_path(folder, TODAY).write_text("{not json", encoding="utf-8")
    assert mp.check_model_parity(NOW)["level"] == "warn"


def test_the_time_budget_and_a_failing_model_leave_the_rest_checked_and_the_row_not_ok(db_session, folder):
    ticks = iter([0.0, 1.0, 999.0, 999.0])
    report = wp.build_report(
        db_session,
        TODAY,
        verify=lambda d: {"large": 1, "mid": 2},
        check_group=lambda d, m: _group(),
        budget_seconds=10,
        clock=lambda: next(ticks),
    )
    assert (
        report["groups"]["large"]["status"] == mp.MATCHES
        and report["groups"]["mid"]["status"] == mp.NOT_CHECKED
    )
    _write(folder, report)
    row = mp.check_model_parity(NOW)
    assert (
        row["ok"] is False
        and row["level"] == "info"
        and "mid: not checked (the time budget was used up)" in row["detail"]
    )

    def flaky(d, m):
        if m == 2:
            raise ValueError("data")
        return _group()

    report = wp.build_report(db_session, TODAY, verify=lambda d: {"large": 1, "mid": 2}, check_group=flaky)
    assert report["groups"]["large"]["status"] == mp.MATCHES and report["groups"]["mid"]["status"] == mp.ERROR


def test_the_weekly_file_is_written_once_and_a_held_lock_writes_nothing(db_session, folder):
    kw = {"verify": lambda d: {"large": 1}, "check_group": lambda d, m: _group()}
    held = wp.run_weekly(db_session, folder, TODAY, locked=False, **kw)
    assert held is None and not list(folder.glob("model-parity-*"))
    path = wp.run_weekly(db_session, folder, TODAY, locked=True, **kw)
    assert path is not None and path.exists() and not list(folder.glob("*.tmp"))
    assert wp.run_weekly(db_session, folder, TODAY, locked=True, **kw) is None  # this week's file exists
    assert wp.run_weekly(db_session, folder, TODAY, **kw) is None  # and the real lock path also answers None


def test_the_real_advisory_lock_is_taken_when_free(db_session, folder):
    kw = {"verify": lambda d: {"large": 1}, "check_group": lambda d, m: _group()}
    assert wp.run_weekly(db_session, folder, TODAY, **kw) is not None


def test_other_active_models_are_named_as_not_covered(db_session, folder):
    db_session.add(
        MLModel(
            name="parity_other_model",
            version="v1",
            algorithm="stub",
            status=ModelStatus.ACTIVE,
            artifact_path="/nonexistent/x.joblib",
            activated_at=datetime.now(UTC),
        )
    )
    db_session.flush()
    report = _build(db_session, {"large": _group()})
    assert "parity_other_model" in report["other_active_models"]
    _write(folder, report)
    assert "parity_other_model" in mp.check_model_parity(NOW)["detail"]


def test_the_daily_row_never_raises(monkeypatch):
    def boom(now):
        raise RuntimeError("x")

    monkeypatch.setattr(mp, "check_model_parity", boom)
    row = daily.check_model_parity_row(NOW)
    assert row["ok"] is False and row["level"] == "warn" and "RuntimeError" in row["detail"]


def test_the_reader_and_the_lane_builder_use_the_same_words_and_file_name(folder):
    """services/model_parity.py may not import the lane, so it keeps its own copy of the report's words."""
    names = (
        "MATCHES",
        "DIFFERS_SERVED",
        "CANNOT_REPRODUCE",
        "ORDER_DIFFERS",
        "NOT_CHECKED",
        "ERROR",
        "CANNOT_VERIFY",
    )
    assert {n: getattr(mp, n) for n in names} == {n: getattr(wp, n) for n in names}
    assert wp.report_path(folder, TODAY).name.startswith(mp.FILE_PREFIX)


def test_the_daily_check_side_never_imports_the_lane():
    import ast
    import pathlib

    tree = ast.parse(pathlib.Path(mp.__file__).read_text(encoding="utf-8"))
    mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    mods |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not [m for m in mods if m.startswith("swing_trade_ml.brain")]


def test_the_weekly_job_runs_sunday_after_the_drift_file_and_has_a_name():
    from importlib import import_module

    from apscheduler.schedulers.background import BackgroundScheduler

    from swing_trade_ml.workers import job_runs

    scheduler = import_module("swing_trade_ml.workers.scheduler")

    target = BackgroundScheduler()
    scheduler.add_weekly_model_drift_job(target)
    scheduler.add_weekly_model_parity_job(target)
    job = target.get_job("weekly_model_parity")
    fields = {f.name: str(f) for f in job.trigger.fields}
    # Owner, 13 Dec 2026: Sunday 11:00 IST, after the 10:30 drift job and its 300 s basis-drift budget (#941).
    assert fields["day_of_week"] == "sun" and fields["hour"] == "11" and fields["minute"] == "0"
    assert job_runs.label_for("weekly_model_parity")[0] == "Weekly train/serve parity check"


def test_the_rebuild_budget_default_is_the_owner_approved_300_seconds():
    from swing_trade_ml.core.config import Settings

    assert Settings.model_fields["MODEL_PARITY_BUDGET_SECONDS"].default == 300


def test_the_weekly_job_never_raises(monkeypatch):
    from importlib import import_module

    from swing_trade_ml.workers import jobs

    scheduler = import_module("swing_trade_ml.workers.scheduler")

    seen = []

    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(wp, "run_weekly", boom)
    monkeypatch.setattr(jobs, "_report_error", lambda ctx, exc: seen.append((ctx, type(exc).__name__)))
    scheduler.job_weekly_model_parity()
    assert seen == [("weekly_model_parity", "RuntimeError")]
