"""#526: drift is checked for EVERY active model, weekly, and a finding shows in the daily check.

The weekly job writes one dated file (like the reliability report); the daily check reads the newest one.
Nothing here touches a decision, a threshold or a model, and no frozen file changes: `drift_report` is only
called.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import pytest

from swing_trade_ml.brain.modules.m09_learn import drift as drift_mod
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import ModelStatus
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.services import brain_daily_check as daily
from swing_trade_ml.services import model_drift as md
from swing_trade_ml.services.brain_weekly_health import DRIFT_ALARM_PSI

NOW = datetime(2026, 10, 14, 10, 50, tzinfo=UTC)  # a Wednesday, 16:20 IST
SUNDAY = date(2026, 10, 11)
NAME = md.CHECK_NAME


def _model(db, name, status=ModelStatus.ACTIVE, version="v1"):
    db.add(
        MLModel(
            name=name,
            version=version,
            algorithm="stub",
            status=status,
            artifact_path=f"/x/{name}_{version}.joblib",
        )
    )
    db.flush()


def _drift(**psi):
    return [
        {"feature": f, "psi": v, "level": "large" if v >= 0.25 else "stable"}
        for f, v in sorted(psi.items(), key=lambda kv: -kv[1])
    ]


@pytest.fixture()
def reports(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "RELIABILITY_REPORT_DIR", str(tmp_path))
    return tmp_path


def _fake_reports(monkeypatch, by_model):
    seen = []

    def fake(db, model_name="swing_classifier", recent_days=20):
        seen.append(model_name)
        return by_model[model_name]

    monkeypatch.setattr(drift_mod, "drift_report", fake)
    return seen


def test_every_active_model_is_checked_and_only_active_ones(db_session, monkeypatch):
    for name in ("mdr_large", "mdr_mid", "mdr_small"):
        _model(db_session, name)
    _model(db_session, "mdr_old", ModelStatus.ARCHIVED)
    seen = _fake_reports(
        monkeypatch,
        {n: _drift(vix_percentile_rank=0.05) for n in ("mdr_large", "mdr_mid", "mdr_small")},
    )
    out = md.scan_models(db_session, SUNDAY)
    names = {m["name"] for m in out["models"]}
    assert {"mdr_large", "mdr_mid", "mdr_small"} <= names and "mdr_old" not in names
    assert set(seen) == names, "every active model goes through the same drift report"
    assert all(m["status"] == "ok" for m in out["models"] if m["name"].startswith("mdr_"))


def test_the_threshold_is_the_weekly_alarm_level(db_session, monkeypatch):
    _model(db_session, "mdr_a")
    _model(db_session, "mdr_b")
    _fake_reports(
        monkeypatch,
        {
            "mdr_a": _drift(vix_percentile_rank=DRIFT_ALARM_PSI, rsi_14=0.1),  # exactly at the level: alarm
            "mdr_b": _drift(vix_percentile_rank=DRIFT_ALARM_PSI - 0.01),  # just below: fine
        },
    )
    models = {m["name"]: m for m in md.scan_models(db_session, SUNDAY)["models"]}
    assert models["mdr_a"]["status"] == "alarm"
    assert [a["feature"] for a in models["mdr_a"]["alarms"]] == ["vix_percentile_rank"]
    assert models["mdr_b"]["status"] == "ok"


def test_a_model_with_no_recent_history_is_no_data_not_ok(db_session, monkeypatch):
    _model(db_session, "mdr_new")
    _fake_reports(monkeypatch, {"mdr_new": []})
    m = next(m for m in md.scan_models(db_session, SUNDAY)["models"] if m["name"] == "mdr_new")
    assert m["status"] == "no_data"


def test_one_models_error_never_hides_the_others(db_session, monkeypatch):
    _model(db_session, "mdr_bad")
    _model(db_session, "mdr_good")

    def fake(db, model_name="swing_classifier", recent_days=20):
        if model_name == "mdr_bad":
            raise RuntimeError("boom")
        return _drift(vix_percentile_rank=0.4)

    monkeypatch.setattr(drift_mod, "drift_report", fake)
    models = {m["name"]: m for m in md.scan_models(db_session, SUNDAY)["models"]}
    assert models["mdr_bad"]["status"] == "error" and models["mdr_good"]["status"] == "alarm"


def test_the_weekly_run_writes_one_dated_file_and_skips_when_it_exists(db_session, monkeypatch, reports):
    _model(db_session, "mdr_a")
    _fake_reports(monkeypatch, {"mdr_a": _drift(vix_percentile_rank=0.4)})
    path = md.run_weekly(db_session, reports, SUNDAY)
    assert path is not None and path.name == "model-drift-2026-W41.json"
    assert json.loads(path.read_text(encoding="utf-8"))["week"] == "2026-W41"
    assert md.run_weekly(db_session, reports, SUNDAY) is None, "this week's file exists: nothing is redone"


# --- the daily check row -----------------------------------------------------------------------


def test_no_report_yet_is_information_not_a_failure(reports):
    row = md.check_model_drift(NOW)
    assert row["name"] == NAME and row["ok"] is True and row["level"] == "info"


def test_a_clean_report_is_ok(db_session, monkeypatch, reports):
    _model(db_session, "mdr_a")
    _fake_reports(monkeypatch, {"mdr_a": _drift(vix_percentile_rank=0.05)})
    md.run_weekly(db_session, reports, SUNDAY)
    row = md.check_model_drift(NOW)
    assert row["ok"] is True and row["level"] == "ok" and "mdr_a" in row["detail"]


def test_an_alarm_is_a_warning_naming_the_model_and_the_input(db_session, monkeypatch, reports):
    _model(db_session, "mdr_mid")
    _model(db_session, "mdr_fine")
    _fake_reports(
        monkeypatch,
        {"mdr_mid": _drift(vix_percentile_rank=0.41), "mdr_fine": _drift(vix_percentile_rank=0.02)},
    )
    md.run_weekly(db_session, reports, SUNDAY)
    row = md.check_model_drift(NOW)
    assert row["ok"] is False and row["level"] == "warn"
    assert (
        "mdr_mid" in row["detail"]
        and "market fear level" in row["detail"].lower()
        and "0.41" in row["detail"]
    )
    assert "mdr_fine" not in row["detail"]
    assert "no trading change" in row["detail"].lower()


@pytest.mark.parametrize(
    ("days_old", "level", "ok", "words"),
    [
        (9, "ok", True, "No drift above"),  # still this week's report: read as usual
        (10, "info", True, "not this week"),
        (14, "info", True, "not this week"),
        (15, "warn", False, "hasn't run for over two weeks"),
    ],
)
def test_a_report_is_current_to_9_days_then_not_this_week_to_14_then_a_warning(
    db_session, monkeypatch, reports, days_old, level, ok, words
):
    _model(db_session, "mdr_a")
    _fake_reports(monkeypatch, {"mdr_a": _drift(vix_percentile_rank=0.02)})  # nothing drifted
    md.run_weekly(db_session, reports, NOW.date() - timedelta(days=days_old))
    row = md.check_model_drift(NOW)
    assert (row["level"], row["ok"]) == (level, ok)
    assert words.lower() in row["detail"].lower()


def test_a_three_week_old_report_is_a_warning_not_information(db_session, monkeypatch, reports):
    _model(db_session, "mdr_a")
    _fake_reports(monkeypatch, {"mdr_a": _drift(vix_percentile_rank=0.9)})
    md.run_weekly(db_session, reports, date(2026, 9, 20))  # three weeks before NOW
    row = md.check_model_drift(NOW)
    assert row["ok"] is False and row["level"] == "warn"
    assert "hasn't run for over two weeks" in row["detail"] and "2026-09-20" in row["detail"]


def test_a_damaged_newest_report_says_so_and_is_a_warning_not_no_report_yet(reports):
    (reports / "model-drift-2026-W41.json").write_text("{not json", encoding="utf-8")
    row = md.check_model_drift(NOW)
    assert row["ok"] is False and row["level"] == "warn"
    assert "could not be read" in row["detail"] and "model-drift-2026-W41.json" in row["detail"]
    assert "no model drift report yet" not in row["detail"].lower()


def test_a_report_with_missing_fields_is_also_unreadable(reports):
    (reports / "model-drift-2026-W41.json").write_text('{"week": "2026-W41"}', encoding="utf-8")
    row = md.check_model_drift(NOW)
    assert row["level"] == "warn" and "could not be read" in row["detail"]


def test_a_check_that_errors_for_every_model_is_a_warning_never_ok(db_session, monkeypatch, reports):
    _model(db_session, "mdr_a")
    _model(db_session, "mdr_b")

    def boom(db, model_name="swing_classifier", recent_days=20):
        raise RuntimeError("x")

    monkeypatch.setattr(drift_mod, "drift_report", boom)
    md.run_weekly(db_session, reports, SUNDAY)
    row = md.check_model_drift(NOW)
    assert row["ok"] is False and row["level"] == "warn"
    assert "mdr_a" in row["detail"] and "mdr_b" in row["detail"] and "failed" in row["detail"]
    assert "so they are not checked" in row["detail"] and "so it is not checked" not in row["detail"]
    assert "No drift above" not in row["detail"]


def test_one_model_failing_is_a_warning_even_when_the_others_are_fine(db_session, monkeypatch, reports):
    _model(db_session, "mdr_good")
    _model(db_session, "mdr_bad")

    def fake(db, model_name="swing_classifier", recent_days=20):
        if model_name == "mdr_bad":
            raise RuntimeError("x")
        return _drift(vix_percentile_rank=0.02)

    monkeypatch.setattr(drift_mod, "drift_report", fake)
    md.run_weekly(db_session, reports, SUNDAY)
    row = md.check_model_drift(NOW)
    assert row["level"] == "warn" and "mdr_bad" in row["detail"] and "mdr_good" not in row["detail"]
    assert "The drift check failed for mdr_bad, so it is not checked." in row["detail"]  # one model: singular


def test_only_no_data_is_information_not_ok(db_session, monkeypatch, reports):
    _model(db_session, "mdr_a")
    _model(db_session, "mdr_b")
    _fake_reports(monkeypatch, {"mdr_a": [], "mdr_b": []})
    md.run_weekly(db_session, reports, SUNDAY)
    row = md.check_model_drift(NOW)
    assert row["ok"] is True and row["level"] == "info"
    assert "mdr_a" in row["detail"] and "No drift above" not in row["detail"]


def test_one_checked_model_and_one_without_history_is_ok_with_a_note(db_session, monkeypatch, reports):
    _model(db_session, "mdr_a")
    _model(db_session, "mdr_b")
    _fake_reports(monkeypatch, {"mdr_a": _drift(vix_percentile_rank=0.02), "mdr_b": []})
    md.run_weekly(db_session, reports, SUNDAY)
    row = md.check_model_drift(NOW)
    assert row["level"] == "ok" and "mdr_a" in row["detail"] and "Not checked" in row["detail"]


def test_the_row_does_not_claim_what_the_reference_is(db_session, monkeypatch, reports):
    _model(db_session, "mdr_a")
    _fake_reports(monkeypatch, {"mdr_a": _drift(vix_percentile_rank=0.41)})
    md.run_weekly(db_session, reports, SUNDAY)
    assert "learnt on" not in md.check_model_drift(NOW)["detail"]


def test_the_daily_check_carries_the_row_and_alerts_on_an_alarm(db_session, monkeypatch, reports, tmp_path):
    _model(db_session, "mdr_mid")
    _fake_reports(monkeypatch, {"mdr_mid": _drift(vix_percentile_rank=0.41)})
    md.run_weekly(db_session, reports, SUNDAY)
    result = daily.compute(db_session, NOW, backup_dir=str(tmp_path / "nobackups"))
    row = next(c for c in result["checks"] if c["name"] == NAME)
    assert row["level"] == "warn" and result["status"] == "check"
    assert "mdr_mid" in daily.message_if_problem(result)


def test_a_crashing_row_does_not_fail_the_day_or_hide_others(db_session, monkeypatch, tmp_path):
    def boom(now):
        raise RuntimeError("x")

    monkeypatch.setattr(md, "check_model_drift", boom)
    result = daily.compute(db_session, NOW, backup_dir=str(tmp_path))
    row = next(c for c in result["checks"] if c["name"] == NAME)
    assert row["level"] == "warn" and "Could not check" in row["detail"]
    assert any(c["name"] == "Modules ran" for c in result["checks"])


# --- the schedule ------------------------------------------------------------------------------


def test_the_weekly_job_is_scheduled_on_sunday_and_labelled():
    import importlib

    from apscheduler.schedulers.background import BackgroundScheduler

    from swing_trade_ml.workers import job_runs

    scheduler = importlib.import_module("swing_trade_ml.workers.scheduler")

    target = BackgroundScheduler()
    scheduler.add_weekly_model_drift_job(target)
    job = target.get_job("weekly_model_drift")
    assert job is not None
    fields = {f.name: str(f) for f in job.trigger.fields}
    assert fields["day_of_week"] == "sun" and fields["hour"] == "10" and fields["minute"] == "30"
    assert job_runs.label_for("weekly_model_drift")[0] == "Weekly model drift check"


def test_the_job_runs_the_scan_and_never_raises(monkeypatch, reports):
    from swing_trade_ml.workers import jobs

    called = []
    monkeypatch.setattr(md, "run_weekly", lambda db, directory, today: called.append(directory) or None)
    jobs.job_weekly_model_drift()
    assert called and str(called[0]) == str(reports)

    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(md, "run_weekly", boom)
    jobs.job_weekly_model_drift()  # an error is reported, never raised
