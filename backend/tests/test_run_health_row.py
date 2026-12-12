# ruff: noqa: E501  (long plain-English text)
"""Phase B R4 (#266): one daily row for the h05 lane, the shadow lane and the paper forward job. Read only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from swing_trade_ml.services import brain_daily_check as daily
from swing_trade_ml.services import run_health as rh

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
IDS = ("h05_daily", "lane_shadow_daily", "paper_forward_daily")


def _rec(hours_ago=3, status="ok", kind=None):
    return {
        "last_finished_at": (NOW - timedelta(hours=hours_ago)).isoformat(),
        "last_status": status,
        "last_error_kind": kind,
    }


def _on(monkeypatch, enabled=IDS):
    lanes = tuple(rh.Lane(lane.job_id, lane.label, (lambda j=lane.job_id: j in enabled)) for lane in rh.LANES)
    monkeypatch.setattr(rh, "LANES", lanes)


def _row(db, records, redis_ok=True):
    return rh.check_run_health(db, NOW, read_runs=lambda: (records, redis_ok))


def test_a_fresh_finished_record_is_outcome_unverified_never_ok(db_session, monkeypatch):
    _on(monkeypatch)
    row = _row(db_session, {j: _rec() for j in IDS})
    assert row["ok"] is False and row["level"] == "info"
    assert row["detail"].count("· outcome unverified.") == 3 and "ok" not in row["detail"].lower().split()
    # 12:00 UTC is 17:30 IST; the record finished 3 hours earlier
    assert (
        "5-day evaluation lane: Finished at 11 Dec 14:30 IST, 3 h ago · outcome unverified." in row["detail"]
    )


def test_a_failed_last_run_is_a_warning_naming_the_error_kind(db_session, monkeypatch):
    _on(monkeypatch)
    records = {j: _rec() for j in IDS} | {"lane_shadow_daily": _rec(status="failed", kind="OperationalError")}
    row = _row(db_session, records)
    assert row["ok"] is False and row["level"] == "warn"
    assert "Shadow lane: last run FAILED (OperationalError)" in row["detail"]


def test_a_missing_record_is_unknown_never_ok(db_session, monkeypatch):
    _on(monkeypatch)
    row = _row(db_session, {"h05_daily": _rec(), "lane_shadow_daily": _rec()})
    assert row["ok"] is False and row["level"] == "info"
    assert "Paper forward: unknown (no run record)" in row["detail"]


def test_a_redis_read_failure_is_unknown_for_every_lane(db_session, monkeypatch):
    _on(monkeypatch)
    row = _row(db_session, {}, redis_ok=False)
    assert row["ok"] is False and row["level"] == "info" and row["detail"].count("unknown") == 3

    def boom():
        raise ConnectionError("redis down")

    assert rh.check_run_health(db_session, NOW, read_runs=boom)["ok"] is False  # never raises


def test_a_lane_that_is_switched_off_says_off_and_an_old_run_is_late(db_session, monkeypatch):
    _on(monkeypatch, enabled=("h05_daily",))
    row = _row(db_session, {"h05_daily": _rec()})
    assert row["ok"] is False and row["level"] == "info" and "Shadow lane: switched off." in row["detail"]
    old = _row(db_session, {"h05_daily": _rec(hours_ago=24 * 6)})
    assert old["ok"] is False and old["level"] == "warn" and "last run is old" in old["detail"]


def test_the_daily_row_never_raises_and_is_part_of_compute(db_session, monkeypatch):
    def boom(db, now=None, read_runs=None):
        raise RuntimeError("x")

    monkeypatch.setattr(rh, "check_run_health", boom)
    row = daily.check_run_health_row(db_session, NOW)
    assert row["ok"] is False and row["level"] == "warn" and "RuntimeError" in row["detail"]


def _no_dotenv(monkeypatch, env_file=None):
    """Make the three switches ignore the developer's .env and environment (or read only `env_file`)."""
    from swing_trade_ml.core.config import settings
    from swing_trade_ml.services import paper_forward_job

    for name in ("LANE_H05_ENABLED", "PAPER_FORWARD_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    for cls in (rh._H05Switch, paper_forward_job.PaperForwardSettings):
        monkeypatch.setattr(cls, "model_config", {**cls.model_config, "env_file": env_file})
    monkeypatch.setattr(settings, "LANE_SHADOW_ENABLED", False)


def test_the_real_lanes_default_to_off(db_session, monkeypatch):
    _no_dotenv(monkeypatch)
    row = rh.check_run_health(db_session, NOW, read_runs=lambda: ({}, True))
    assert row["ok"] is True and row["level"] == "info" and row["detail"].count("switched off") == 3


def test_a_developer_dotenv_with_the_switches_on_does_not_reach_the_default_test(
    db_session, monkeypatch, tmp_path
):
    from swing_trade_ml.services import paper_forward_job

    dotenv = tmp_path / ".env"
    dotenv.write_text("LANE_H05_ENABLED=true\nPAPER_FORWARD_ENABLED=true\n", encoding="utf-8")
    _no_dotenv(monkeypatch, env_file=dotenv)  # a .env like a developer's: the switches read it
    assert rh._h05_enabled() is True and paper_forward_job.PaperForwardSettings().ENABLED is True
    _no_dotenv(monkeypatch)  # the isolation the default test uses: the same file no longer counts
    assert rh._h05_enabled() is False and paper_forward_job.PaperForwardSettings().ENABLED is False


def test_the_h05_switch_reads_the_same_place_as_the_lane():
    from swing_trade_ml.brain.lanes.h05_protocol import H05Settings

    for key in ("env_file", "env_prefix", "case_sensitive"):
        assert rh._H05Switch.model_config[key] == H05Settings.model_config[key], key


def test_the_h05_switch_on_without_a_run_record_is_unknown_never_ok(db_session, monkeypatch):
    _no_dotenv(monkeypatch)
    monkeypatch.setenv("LANE_H05_ENABLED", "true")
    row = rh.check_run_health(db_session, NOW, read_runs=lambda: ({}, True))
    assert row["ok"] is False and "5-day evaluation lane: unknown (no run record)" in row["detail"]


def test_a_malformed_finish_time_is_unknown_never_ok(db_session, monkeypatch):
    _on(monkeypatch)
    bad = {"last_finished_at": "not-a-time", "last_status": "ok", "last_error_kind": None}
    row = _row(db_session, {j: _rec() for j in IDS} | {"paper_forward_daily": bad})
    assert row["ok"] is False and row["level"] == "info"
    assert "Paper forward: unknown (no run record)" in row["detail"]


def test_a_switch_that_cannot_be_read_is_unknown_never_off(db_session, monkeypatch):
    def broken():
        raise ValueError("bad LANE_H05_ENABLED value")

    lanes = (rh.Lane("h05_daily", "5-day evaluation lane", broken),)
    monkeypatch.setattr(rh, "LANES", lanes)
    row = _row(db_session, {"h05_daily": _rec()})
    assert row["ok"] is False and row["level"] == "info"
    assert row["detail"] == "5-day evaluation lane: unknown (its switch could not be read)."


def _crash_inside(monkeypatch, job_id):
    """Run the real lane job with its first step forced to crash; it swallows the error and returns normally."""
    import swing_trade_ml.db.session as db_session_module

    def crash(*a, **k):
        raise RuntimeError("lane crashed")

    if job_id == "paper_forward_daily":
        from swing_trade_ml.services import paper_forward_job

        monkeypatch.setattr(db_session_module, "engine", type("E", (), {"connect": staticmethod(crash)})())
        return paper_forward_job.job_paper_forward
    monkeypatch.setattr(db_session_module, "session_scope", crash)
    if job_id == "h05_daily":
        from swing_trade_ml.brain.lanes import h05_job

        return h05_job.job_h05_daily
    from swing_trade_ml.shadow_lanes import lane_job

    return lane_job.job_lane_daily


import pytest  # noqa: E402


@pytest.mark.parametrize("job_id", IDS)
def test_a_lane_crash_the_job_swallows_is_never_shown_as_ok(db_session, monkeypatch, job_id):
    """Review M1 on 10a4d05c: the lane jobs catch their own errors, so the run recorder writes 'ok' after a crash."""
    from apscheduler.events import EVENT_JOB_EXECUTED, JobExecutionEvent

    from swing_trade_ml.workers.job_runs import JobRunRecorder

    job = _crash_inside(monkeypatch, job_id)
    started = datetime.now(UTC)
    assert job() is None  # crashed inside, returned normally
    recorder = JobRunRecorder(client_factory=lambda: None)
    recorder.listener(JobExecutionEvent(EVENT_JOB_EXECUTED, job_id, None, started))
    record = recorder.snapshot(job_id)
    assert record["last_status"] == "ok"  # what the recorder believes: the reason this row cannot say ok
    lane = rh.Lane(job_id, "Lane", lambda: True)
    state = rh.lane_state(lane, {job_id: record}, True, datetime.now(UTC))
    assert state["state"] == "finished" and state["text"].endswith("· outcome unverified.")
    assert "ok" not in state["text"].lower().split()


def test_the_row_reads_no_lane_code_or_lane_table():
    import pathlib

    text = pathlib.Path(rh.__file__).read_text("utf-8")
    for fenced in (
        "brain.lanes",
        "shadow_lanes",
        "db.models.lane",
        "db.models.simulation",
        "H05GroupDay",
        "LanePick",
        "SimJobDay",
    ):
        assert fenced not in text, fenced


# --------------------------------------------------------------------------------------------------- daily chain

import ast  # noqa: E402
import re  # noqa: E402
from pathlib import Path  # noqa: E402

from swing_trade_ml.services import why_mismatch_alert as alert  # noqa: E402

FRIDAY_EVENING = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)  # 17:30 IST, a trading day, every step is due
CHAIN_JOBS = {
    "daily_ingest": (10, 15),
    "predict_watchlist": (10, 20),
    "signal_scan": (10, 25),
    "brain_nightly": (10, 40),
    "daily_summary": (10, 45),
    "evaluate_predictions": (10, 50),
    "evaluate_signals": (10, 52),
}


def _chain(**over):
    out = {
        j: {
            "last_finished_at": datetime(2026, 12, 11, h, m, tzinfo=UTC).isoformat(),
            "last_status": "ok",
            "last_error_kind": None,
        }
        for j, (h, m) in CHAIN_JOBS.items()
    }
    out.update(over)
    return out


def _chain_row(db, records, redis_ok=True, now=FRIDAY_EVENING, evidence=None):
    return rh.check_daily_chain(
        db, now, read_runs=lambda: (records, redis_ok), evidence=evidence or (lambda s: None)
    )


def test_a_chain_where_every_step_ran_is_ok(db_session):
    row = _chain_row(db_session, _chain())
    assert row["ok"] is True and row["level"] == "ok" and row["detail"].count("ran ok") == 7


def test_a_failed_scan_warns_and_the_brain_run_says_it_did_not_start(db_session):
    records = _chain(
        signal_scan={
            **_chain()["signal_scan"],
            "last_status": "failed",
            "last_error_kind": "OperationalError",
        }
    )
    records.pop("brain_nightly")
    row = _chain_row(db_session, records)
    assert row["ok"] is False and row["level"] == "warn"
    assert (
        "Daily scan: FAILED (OperationalError)" in row["detail"]
        and "Brain run: did not start" in row["detail"]
    )
    assert row["symbols"] == ["Daily scan", "Brain run"]


def test_one_alert_per_run_for_failed_steps_and_none_for_information(db_session, monkeypatch):
    alert.reset_dedupe()
    bad = _chain_row(db_session, _chain(daily_ingest={**_chain()["daily_ingest"], "last_status": "failed"}))
    result = {"day": "2026-12-11", "checks": [bad]}
    sent = []
    assert alert.alert_for_result(result, send=lambda t: sent.append(t) or True) is True
    assert (
        alert.alert_for_result(result, send=lambda t: sent.append(t) or True) is False
    )  # same run: nothing more
    assert len(sent) == 1 and "1 step needs a look: Prices in" in sent[0]
    quiet = _chain_row(db_session, {}, redis_ok=False)  # unknown is information only
    assert (
        alert.alert_for_result(
            {"day": "2026-12-12", "checks": [quiet]}, send=lambda t: sent.append(t) or True
        )
        is False
    )


def test_late_after_the_grace_waiting_inside_it_and_a_retry_that_succeeded_is_ok(db_session):
    old = {"last_finished_at": datetime(2026, 12, 10, 10, 0, tzinfo=UTC).isoformat(), "last_status": "ok"}
    records = _chain()
    records["daily_ingest"] = old  # yesterday's record only: nothing finished today
    late = _chain_row(db_session, records)  # 17:30 is far past 15:40 + 30 min
    assert late["level"] == "warn" and "Prices in: LATE" in late["detail"]
    inside = _chain_row(db_session, records, now=datetime(2026, 12, 11, 10, 20, tzinfo=UTC))  # 15:50 IST
    assert "Prices in: due at 15:40, not finished yet" in inside["detail"]
    retry = _chain(
        predict_watchlist={**_chain()["predict_watchlist"], "last_status": "failed"},
        predict_retry={**_chain()["predict_watchlist"], "last_status": "ok"},
    )
    assert "Scores made: ran ok" in _chain_row(db_session, retry)["detail"]


def test_never_ok_by_default_no_record_and_no_redis_are_unknown(db_session):
    none = _chain_row(db_session, {})
    assert (
        none["ok"] is False
        and none["level"] == "info"
        and none["detail"].count("unknown (no run record)") == 7
    )
    down = _chain_row(db_session, _chain(), redis_ok=False)
    assert (
        down["ok"] is False and down["level"] == "info" and "run records could not be read" in down["detail"]
    )


def test_database_evidence_can_say_ran_but_never_hides_a_failure(db_session):
    def facts(step):
        return (rh.RAN_OK, "a nightly run finished at 15:58.") if step.key == "brain" else None

    row = _chain_row(db_session, {}, redis_ok=False, evidence=facts)
    assert "Brain run: a nightly run finished at 15:58." in row["detail"]
    failed = _chain(
        brain_nightly={**_chain()["brain_nightly"], "last_status": "failed", "last_error_kind": "X"}
    )
    assert "Brain run: FAILED (X)" in _chain_row(db_session, failed, evidence=facts)["detail"]


def test_before_the_time_it_is_not_due_and_a_weekend_has_no_session(db_session):
    early = _chain_row(db_session, {}, now=datetime(2026, 12, 11, 8, 0, tzinfo=UTC))  # 13:30 IST
    assert early["level"] == "info" and early["detail"].count("not due yet") == 7
    saturday = _chain_row(db_session, _chain(), now=datetime(2026, 12, 12, 12, 0, tzinfo=UTC))
    assert saturday["ok"] is False and saturday["detail"].count("no market today") == 7


def test_the_expected_times_match_the_real_scheduler():
    """The chain's times are copied from workers/scheduler.py; this reads the scheduler source so they cannot drift."""
    tree = ast.parse((Path(rh.__file__).parents[1] / "workers" / "scheduler.py").read_text(encoding="utf-8"))
    found = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "add_job":
            jid = next(
                (
                    ast.literal_eval(k.value)
                    for k in n.keywords
                    if k.arg == "id" and isinstance(k.value, ast.Constant)
                ),
                None,
            )
            trig = ast.unparse(n.args[1]) if len(n.args) > 1 else ""
            h, m = re.search(r"hour=(\d+)", trig), re.search(r"minute=(\d+)", trig)
            if jid and h and m:
                found[jid] = (int(h[1]), int(m[1]))
    for step in rh.chain_steps():
        if step.key == "scan":
            continue  # follows settings.SIGNAL_SCAN_CRON_*, read by chain_steps itself
        assert found[step.job_ids[0]] == (step.hour, step.minute), step.key


def test_database_evidence_reads_the_real_schema_and_the_row_never_raises(db_session, monkeypatch):
    ev = rh.database_evidence(db_session, FRIDAY_EVENING)
    steps = {s.key: s for s in rh.chain_steps()}
    assert ev(steps["brain"]) is None and ev(steps["ingest"]) is None  # an empty database proves nothing

    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(rh, "chain_steps", boom)
    assert daily.check_daily_chain_row(db_session, FRIDAY_EVENING)["level"] == "warn"
