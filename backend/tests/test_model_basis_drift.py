# ruff: noqa: E501  (long plain-English text)
"""#526 R2: recent inputs against what the model learnt (its own saved scaler). Fictional bundles and snapshots only."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from sklearn.preprocessing import StandardScaler

from swing_trade_ml.brain.modules.m02_perception.snapshot import feature_set_version
from swing_trade_ml.brain.modules.m09_learn.drift import psi
from swing_trade_ml.core.config import settings
from swing_trade_ml.db.models.brain import FeatureSnapshot
from swing_trade_ml.services import brain_daily_check as daily
from swing_trade_ml.services import model_basis_drift as mbd

TODAY = date(2026, 12, 13)
NOW = datetime(2026, 12, 14, 4, 0, tzinfo=UTC)
NAMES = ["rsi_14", "obv_slope", "volume_ratio_20", "vix_percentile_rank"]
RNG = np.random.default_rng(7)


def _training():
    return np.column_stack(
        [
            RNG.normal(50, 10, 4000),
            RNG.normal(0.0, 0.3, 4000),
            RNG.normal(1.0, 0.4, 4000),
            RNG.normal(40, 15, 4000),
        ]
    )


def _bundle():
    return {"feature_names": NAMES, "scaler": StandardScaler().fit(_training())}


def _days(n=20):
    start = date(2026, 11, 2)
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def _frame(days, *, obv_sd=0.3, vix_mean=40.0, drop=()):
    rows = []
    for d in days:
        vix = vix_mean + float(RNG.normal(0, 1))  # one value per day: a market input
        for s in range(30):
            row = {
                "bar_date": d,
                "symbol": f"S{s}",
                "rsi_14": float(RNG.normal(50, 10)),
                "obv_slope": float(RNG.normal(0.0, obv_sd)),
                "volume_ratio_20": float(RNG.normal(1.0, 0.4)),
                "vix_percentile_rank": vix,
            }
            for k in drop:
                row.pop(k)
            rows.append(row)
    return pd.DataFrame(rows)


def _model(name="m1", mid=1):
    return SimpleNamespace(id=mid, name=name, version="v1")


def _report(db, frame, days, models, loader=None):
    return mbd.build_report(
        db, TODAY, models=models, loader=loader or (lambda m: _bundle()), frame_and_dates=(frame, days)
    )


@pytest.fixture()
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "RELIABILITY_REPORT_DIR", str(tmp_path))
    return tmp_path


def _write(folder, report, day=TODAY):
    mbd.report_path(folder, day).write_text(json.dumps(report), encoding="utf-8")


def test_inputs_that_look_like_training_are_ok(db_session, folder):
    days = _days()
    report = _report(db_session, _frame(days), days, [_model()])
    m = report["models"][0]
    assert m["status"] == mbd.OK and m["comparable"] == 4 and m["days_used"] == 20 and not m["stock_findings"]
    _write(folder, report)
    row = mbd.check_model_basis_drift(NOW)
    assert row["ok"] is True and row["level"] == "ok" and "20 days compared" in row["detail"]


def test_a_changed_spread_is_a_finding_that_the_rebuilt_reference_check_cannot_see(db_session, folder):
    """The blind spot: the existing check rebuilds its reference with today's code, so it compares like with like."""
    days = _days()
    frame = _frame(days, obv_sd=0.03)  # the served input now spreads 0.1x of what the model learnt
    report = _report(db_session, frame, days, [_model()])
    m = report["models"][0]
    assert m["status"] == mbd.FINDING and m["stock_findings"][0]["input"] == "obv_slope"
    assert m["stock_findings"][0]["sd_ratio"] < 0.5
    reference_rebuilt_with_todays_code = RNG.normal(0.0, 0.03, 4000)  # what the old reference would hold
    recent = frame["obv_slope"].to_numpy()
    assert (psi(reference_rebuilt_with_todays_code, recent) or 0.0) < 0.1  # the old check sees nothing
    _write(folder, report)
    row = mbd.check_model_basis_drift(NOW)
    assert row["ok"] is False and row["level"] == "warn" and "spread 0.1" in row["detail"]


def test_a_market_input_away_from_training_is_shown_but_never_warns_alone(db_session, folder):
    days = _days()
    report = _report(db_session, _frame(days, vix_mean=70.0), days, [_model()])  # +2 SD
    m = report["models"][0]
    assert m["status"] == mbd.OK and m["market_inputs"][0]["input"] == "vix_percentile_rank"
    _write(folder, report)
    row = mbd.check_model_basis_drift(NOW)
    assert (
        row["ok"] is True
        and "Market inputs away from training" in row["detail"]
        and "a market move, not a fault" in row["detail"]
    )


def test_too_few_days_or_too_few_inputs_never_read_ok(db_session, folder):
    few = _days(10)
    short = _report(db_session, _frame(few), few, [_model()])
    assert short["models"][0]["status"] == mbd.NOT_ENOUGH_DAYS
    days = _days()
    missing = _report(db_session, _frame(days, drop=("obv_slope", "volume_ratio_20")), days, [_model()])
    assert missing["models"][0]["status"] == mbd.NOT_COMPARABLE
    _write(folder, missing)
    row = mbd.check_model_basis_drift(NOW)
    assert row["ok"] is False and row["level"] == "info" and "not compared" in row["detail"]


def test_a_model_file_that_cannot_be_read_does_not_hide_the_others(db_session, folder):
    days = _days()

    def loader(m):
        if m.id == 2:
            raise OSError("gone")
        return _bundle()

    report = _report(db_session, _frame(days), days, [_model("a", 1), _model("b", 2)], loader)
    assert [m["status"] for m in report["models"]] == [mbd.OK, mbd.NOT_CHECKED]
    _write(folder, report)
    row = mbd.check_model_basis_drift(NOW)
    assert (
        row["ok"] is False and "b: not compared" in row["detail"]
    )  # one fine, one unknown: never a plain ok


def test_no_report_old_report_stale_report_and_a_damaged_file(folder):
    assert mbd.check_model_basis_drift(NOW)["level"] == "info"
    base = {"models": [{"name": "m", "status": mbd.OK, "days_used": 20}]}
    _write(folder, {**base, "day": (TODAY - timedelta(days=11)).isoformat()}, TODAY - timedelta(days=11))
    assert "not this week" in mbd.check_model_basis_drift(NOW)["detail"]
    for p in folder.glob("*.json"):
        p.unlink()
    _write(folder, {**base, "day": (TODAY - timedelta(days=20)).isoformat()}, TODAY - timedelta(days=20))
    assert mbd.check_model_basis_drift(NOW)["level"] == "warn"
    mbd.report_path(folder, TODAY).write_text("{bad", encoding="utf-8")
    assert mbd.check_model_basis_drift(NOW)["level"] == "warn"


def test_the_stored_snapshots_are_read_for_the_current_feature_set_only(db_session):
    version = feature_set_version()
    days = _days(16)
    for d in days:
        for s in range(2):
            db_session.add(
                FeatureSnapshot(
                    symbol=f"R2S{s}",
                    bar_date=d,
                    feature_set_version=version,
                    close=1.0,
                    features={"rsi_14": 50.0 + s},
                )
            )
    db_session.add(
        FeatureSnapshot(
            symbol="R2OLD",
            bar_date=days[-1],
            feature_set_version="oldoldoldold",
            close=1.0,
            features={"rsi_14": 1.0},
        )
    )
    db_session.flush()
    frame, dates = mbd.recent_frame(db_session, 20)
    assert len(dates) == 16 and set(frame["symbol"]) == {"R2S0", "R2S1"} and len(frame) == 32


def test_the_weekly_file_is_written_once_and_a_held_lock_writes_nothing(db_session, folder):
    days = _days()
    kw = {"models": [_model()], "loader": lambda m: _bundle(), "frame_and_dates": (_frame(days), days)}
    assert mbd.run_weekly(db_session, folder, TODAY, locked=False, **kw) is None
    path = mbd.run_weekly(db_session, folder, TODAY, locked=True, **kw)
    assert path is not None and not list(folder.glob("*.tmp"))
    assert mbd.run_weekly(db_session, folder, TODAY, locked=True, **kw) is None
    assert mbd.run_weekly(db_session, folder, TODAY, **kw) is None  # real lock path, file exists


def test_the_backtest_slides_a_window_and_counts_what_the_bands_would_flag():
    days = _days(25)
    quiet = mbd.backtest(_frame(days), days, _bundle(), window_days=20, step_days=5)
    assert quiet and all(w["stock_findings"] == 0 for w in quiet)
    loud = mbd.backtest(_frame(days, obv_sd=0.03), days, _bundle(), window_days=20, step_days=5)
    assert all(w["stock_findings"] == 1 for w in loud)


def test_the_daily_row_never_raises(monkeypatch):
    def boom(now):
        raise RuntimeError("x")

    monkeypatch.setattr(mbd, "check_model_basis_drift", boom)
    row = daily.check_model_basis_drift_row(NOW)
    assert row["ok"] is False and row["level"] == "warn" and "RuntimeError" in row["detail"]
