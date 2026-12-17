"""V2-M03-T03 slice 1: the admin model screen shows the three weekly train/serve reports as evidence.

Each report reads one of four states: passing, mismatch (a mismatch or a failed check), stale, unavailable.
Missing evidence (no file, a damaged file, a model that was not checked) is never passing. No DB, files only.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from swing_trade_ml.services import train_serve_evidence as tse

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
TODAY = NOW.date()


def _write(directory: Path, name: str, body: dict | str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(body if isinstance(body, str) else json.dumps(body), encoding="utf-8")
    return path


def _parity(day: date, groups: dict, **extra) -> dict:
    return {"day": day.isoformat(), "week": "2026-W51", "status": "checked", "groups": groups, **extra}


def _drift(day: date, models: list[dict]) -> dict:
    return {
        "day": day.isoformat(),
        "week": "2026-W51",
        "generated_at": f"{day.isoformat()}T03:00:00+00:00",
        "models": models,
    }


def _basis(day: date, models: list[dict]) -> dict:
    return {"day": day.isoformat(), "week": "2026-W51", "models": models}


def _all_passing(directory: Path, day: date = TODAY) -> None:
    _write(directory, "model-parity-2026-W51.json", _parity(day, {"swing_5d": {"status": "matches"}}))
    _write(
        directory,
        "model-drift-2026-W51.json",
        _drift(day, [{"name": "swing_5d", "status": "ok", "alarms": []}]),
    )
    _write(
        directory,
        "model-basis-drift-2026-W51.json",
        _basis(day, [{"name": "swing_5d", "status": "ok", "days_used": 20}]),
    )


def _by_key(result: dict) -> dict[str, dict]:
    return {r["key"]: r for r in result["reports"]}


def test_all_three_reports_are_listed_in_a_fixed_order(tmp_path: Path) -> None:
    result = tse.build(tmp_path, NOW)
    assert [r["key"] for r in result["reports"]] == ["parity", "drift", "basis_drift"]
    assert result["stale_after_days"] == 9


def test_missing_evidence_is_unavailable_never_passing(tmp_path: Path) -> None:
    for report in tse.build(tmp_path / "does-not-exist", NOW)["reports"]:
        assert report["state"] == tse.UNAVAILABLE
        assert report["report_day"] is None
        assert report["written_at"] is None
        assert report["file"] is None


def test_damaged_file_is_unavailable(tmp_path: Path) -> None:
    _write(tmp_path, "model-parity-2026-W51.json", "{not json")
    _write(tmp_path, "model-drift-2026-W51.json", {"day": "not a date", "models": []})
    _write(tmp_path, "model-basis-drift-2026-W51.json", {"models": []})  # no day
    reports = _by_key(tse.build(tmp_path, NOW))
    assert {r["state"] for r in reports.values()} == {tse.UNAVAILABLE}
    assert reports["parity"]["file"] == "model-parity-2026-W51.json"
    assert "could not be read" in reports["parity"]["summary"]


def test_fresh_matching_reports_pass_and_show_their_timestamp(tmp_path: Path) -> None:
    _all_passing(tmp_path)
    reports = _by_key(tse.build(tmp_path, NOW))
    assert {r["state"] for r in reports.values()} == {tse.PASSING}
    drift = reports["drift"]
    assert drift["report_day"] == TODAY.isoformat()
    assert drift["written_at"] == f"{TODAY.isoformat()}T03:00:00+00:00"
    assert drift["written_at_source"] == "report"
    # The parity file stores no write time: the file's own time is shown and says so.
    assert reports["parity"]["written_at_source"] == "file"
    assert reports["parity"]["written_at"] is not None
    assert reports["parity"]["models"] == [{"name": "swing_5d", "state": tse.PASSING, "note": "matches"}]


@pytest.mark.parametrize("status", ["differs_served", "cannot_reproduce", "order_differs", "error"])
def test_synthetic_parity_mismatch_or_failure(tmp_path: Path, status: str) -> None:
    group = {"status": status, "production_path_failing_count": 1, "reason": "boom"}
    _write(
        tmp_path,
        "model-parity-2026-W51.json",
        _parity(TODAY, {"swing_5d": {"status": "matches"}, "swing_15d": group}),
    )
    parity = _by_key(tse.build(tmp_path, NOW))["parity"]
    assert parity["state"] == tse.MISMATCH
    assert {m["name"]: m["state"] for m in parity["models"]} == {
        "swing_15d": tse.MISMATCH,
        "swing_5d": tse.PASSING,
    }


def test_parity_that_could_not_verify_the_models_is_a_failure(tmp_path: Path) -> None:
    body = {"day": TODAY.isoformat(), "status": "cannot_verify", "reason": "hash differs", "groups": {}}
    _write(tmp_path, "model-parity-2026-W51.json", body)
    parity = _by_key(tse.build(tmp_path, NOW))["parity"]
    assert parity["state"] == tse.MISMATCH
    assert "hash differs" in parity["summary"]


def test_synthetic_drift_alarm_and_basis_finding_are_mismatches(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "model-drift-2026-W51.json",
        _drift(
            TODAY, [{"name": "swing_5d", "status": "alarm", "alarms": [{"feature": "rsi_14", "psi": 0.4}]}]
        ),
    )
    _write(
        tmp_path,
        "model-basis-drift-2026-W51.json",
        _basis(TODAY, [{"name": "swing_5d", "status": "finding", "stock_findings_count": 2, "total": 30}]),
    )
    reports = _by_key(tse.build(tmp_path, NOW))
    assert reports["drift"]["state"] == tse.MISMATCH
    assert reports["basis_drift"]["state"] == tse.MISMATCH


def test_stale_report_is_stale_not_passing_even_when_it_matched(tmp_path: Path) -> None:
    _all_passing(tmp_path, TODAY - timedelta(days=10))
    reports = _by_key(tse.build(tmp_path, NOW))
    assert {r["state"] for r in reports.values()} == {tse.STALE}
    assert reports["drift"]["report_day"] == (TODAY - timedelta(days=10)).isoformat()


def test_nine_days_old_is_still_current(tmp_path: Path) -> None:
    _all_passing(tmp_path, TODAY - timedelta(days=9))
    assert {r["state"] for r in tse.build(tmp_path, NOW)["reports"]} == {tse.PASSING}


def test_a_report_dated_in_the_future_is_unavailable(tmp_path: Path) -> None:
    _all_passing(tmp_path, TODAY + timedelta(days=1))
    assert {r["state"] for r in tse.build(tmp_path, NOW)["reports"]} == {tse.UNAVAILABLE}


def test_the_newest_file_is_read(tmp_path: Path) -> None:
    _write(tmp_path, "model-drift-2026-W49.json", _drift(TODAY, [{"name": "a", "status": "ok"}]))
    _write(
        tmp_path, "model-drift-2026-W51.json", _drift(TODAY, [{"name": "a", "status": "alarm", "alarms": []}])
    )
    drift = _by_key(tse.build(tmp_path, NOW))["drift"]
    assert drift["file"] == "model-drift-2026-W51.json"
    assert drift["state"] == tse.MISMATCH


def test_partly_checked_is_unavailable_with_each_model_shown(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "model-drift-2026-W51.json",
        _drift(TODAY, [{"name": "a", "status": "ok"}, {"name": "b", "status": "no_data"}]),
    )
    _write(
        tmp_path,
        "model-basis-drift-2026-W51.json",
        _basis(
            TODAY,
            [
                {"name": "a", "status": "ok"},
                {"name": "b", "status": "not_enough_days", "reason": "only 3 day(s)"},
            ],
        ),
    )
    reports = _by_key(tse.build(tmp_path, NOW))
    for key in ("drift", "basis_drift"):
        assert reports[key]["state"] == tse.UNAVAILABLE
        assert {m["name"]: m["state"] for m in reports[key]["models"]} == {
            "a": tse.PASSING,
            "b": tse.UNAVAILABLE,
        }
    assert "1 of 2" in reports["drift"]["summary"]


def test_a_report_with_no_models_is_unavailable(tmp_path: Path) -> None:
    _write(tmp_path, "model-parity-2026-W51.json", _parity(TODAY, {}))
    _write(tmp_path, "model-drift-2026-W51.json", _drift(TODAY, []))
    _write(tmp_path, "model-basis-drift-2026-W51.json", _basis(TODAY, []))
    assert {r["state"] for r in tse.build(tmp_path, NOW)["reports"]} == {tse.UNAVAILABLE}


def test_unknown_status_words_are_unavailable(tmp_path: Path) -> None:
    _write(tmp_path, "model-drift-2026-W51.json", _drift(TODAY, [{"name": "a", "status": "something_new"}]))
    drift = _by_key(tse.build(tmp_path, NOW))["drift"]
    assert drift["state"] == tse.UNAVAILABLE


def test_active_models_the_parity_check_does_not_cover_are_shown_as_unavailable(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "model-parity-2026-W51.json",
        _parity(TODAY, {"swing_5d": {"status": "matches"}}, other_active_models=["mid_cap_v3"]),
    )
    parity = _by_key(tse.build(tmp_path, NOW))["parity"]
    assert parity["state"] == tse.UNAVAILABLE
    assert {"name": "mid_cap_v3", "state": tse.UNAVAILABLE, "note": "not covered by this check"} in parity[
        "models"
    ]


def test_the_status_words_match_the_report_writers() -> None:
    from swing_trade_ml.services import model_basis_drift, model_parity

    assert {model_parity.MATCHES} == tse.PARITY_PASS
    assert {
        model_parity.DIFFERS_SERVED,
        model_parity.CANNOT_REPRODUCE,
        model_parity.ORDER_DIFFERS,
        model_parity.ERROR,
    } == tse.PARITY_BAD
    assert {model_basis_drift.OK} == tse.BASIS_PASS
    assert {model_basis_drift.FINDING} == tse.BASIS_BAD


def test_the_admin_overview_carries_the_evidence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from swing_trade_ml.core.config import settings
    from swing_trade_ml.services import admin_model_overview

    _all_passing(tmp_path)
    monkeypatch.setattr(settings, "RELIABILITY_REPORT_DIR", str(tmp_path))
    got = admin_model_overview._train_serve(NOW)
    assert {r["state"] for r in got["reports"]} == {tse.PASSING}


def test_the_admin_overview_shows_unavailable_when_reading_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    from swing_trade_ml.services import admin_model_overview

    def boom(*_a, **_k):
        raise RuntimeError("disk gone")

    monkeypatch.setattr(tse, "build", boom)
    got = admin_model_overview._train_serve(NOW)
    assert [r["key"] for r in got["reports"]] == ["parity", "drift", "basis_drift"]
    assert {r["state"] for r in got["reports"]} == {tse.UNAVAILABLE}
    assert all("RuntimeError" in r["summary"] for r in got["reports"])


def test_age_is_counted_in_ist_days_like_the_report_writers(tmp_path: Path) -> None:
    # 17 Dec 20:00 UTC is 18 Dec 01:30 IST. A report stamped 8 Dec (IST) is 10 IST days old: stale,
    # although only 9 UTC days have passed.
    late_night = datetime(2026, 12, 17, 20, 0, tzinfo=UTC)
    _all_passing(tmp_path, date(2026, 12, 8))
    assert {r["state"] for r in tse.build(tmp_path, late_night)["reports"]} == {tse.STALE}


def test_stale_outranks_a_mismatch_and_keeps_the_old_rows(tmp_path: Path) -> None:
    old = TODAY - timedelta(days=12)
    _write(
        tmp_path,
        "model-drift-2026-W49.json",
        _drift(old, [{"name": "swing_5d", "status": "alarm", "alarms": [{"feature": "rsi_14", "psi": 0.4}]}]),
    )
    _write(
        tmp_path,
        "model-parity-2026-W49.json",
        {"day": old.isoformat(), "status": "cannot_verify", "reason": "hash differs", "groups": {}},
    )
    reports = _by_key(tse.build(tmp_path, NOW))
    assert reports["drift"]["state"] == tse.STALE
    assert reports["drift"]["models"] == [{"name": "swing_5d", "state": tse.MISMATCH, "note": "alarm"}]
    assert reports["parity"]["state"] == tse.STALE
