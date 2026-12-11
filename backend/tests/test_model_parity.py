# ruff: noqa: E501  (long plain-English text)
"""#526 R1: the weekly train/serve parity row. Fictional models and results only; nothing real is rebuilt here."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import pytest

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
    return mp.build_report(db, TODAY, verify=lambda d: dict(results), check_group=lambda d, m: m, **kw)


@pytest.fixture()
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "RELIABILITY_REPORT_DIR", str(tmp_path))
    return tmp_path


def _write(folder, report, day=TODAY):
    mp.report_path(folder, day).write_text(json.dumps(report), encoding="utf-8")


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

    report = mp.build_report(db_session, TODAY, verify=refuse, check_group=lambda d, m: {})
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
    mp.report_path(folder, TODAY).write_text("{not json", encoding="utf-8")
    assert mp.check_model_parity(NOW)["level"] == "warn"


def test_the_time_budget_and_a_failing_model_leave_the_rest_checked_and_the_row_not_ok(db_session, folder):
    ticks = iter([0.0, 1.0, 999.0, 999.0])
    report = mp.build_report(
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

    report = mp.build_report(db_session, TODAY, verify=lambda d: {"large": 1, "mid": 2}, check_group=flaky)
    assert report["groups"]["large"]["status"] == mp.MATCHES and report["groups"]["mid"]["status"] == mp.ERROR


def test_the_weekly_file_is_written_once_and_a_held_lock_writes_nothing(db_session, folder):
    kw = {"verify": lambda d: {"large": 1}, "check_group": lambda d, m: _group()}
    held = mp.run_weekly(db_session, folder, TODAY, locked=False, **kw)
    assert held is None and not list(folder.glob("model-parity-*"))
    path = mp.run_weekly(db_session, folder, TODAY, locked=True, **kw)
    assert path is not None and path.exists() and not list(folder.glob("*.tmp"))
    assert mp.run_weekly(db_session, folder, TODAY, locked=True, **kw) is None  # this week's file exists
    assert mp.run_weekly(db_session, folder, TODAY, **kw) is None  # and the real lock path also answers None


def test_the_real_advisory_lock_is_taken_when_free(db_session, folder):
    kw = {"verify": lambda d: {"large": 1}, "check_group": lambda d, m: _group()}
    assert mp.run_weekly(db_session, folder, TODAY, **kw) is not None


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
