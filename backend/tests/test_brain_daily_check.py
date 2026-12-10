"""The daily brain check: after every trading day's nightly run, store one record of the brain's health,
its wiring (dropped modules, intraday too) and the trial so far, so any day can be looked up later."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from brain_m18_fixtures import DAY as M18_DAY
from brain_m18_fixtures import at, brain_strategy, candle, decision, instrument, no_broker
from brain_m18_fixtures import run as m18_run
from swing_trade_ml.db.models.brain import BrainDailyCheck, BrainDecision, BrainRun
from swing_trade_ml.db.models.trading import Signal
from swing_trade_ml.services import brain_daily_check as daily
from swing_trade_ml.services import engine, execution
from swing_trade_ml.services.brain_golive import shadow
from swing_trade_ml.services.risk import RiskDecision
from swing_trade_ml.strategies import brain as brain_mod
from swing_trade_ml.workers import jobs

API_KEY = {"X-API-Key": "test-api-key"}
DAY = date(2026, 10, 14)  # a Wednesday, a trading day
NOW = datetime(2026, 10, 14, 10, 50, tzinfo=UTC)  # 16:20 IST


def _run(db, run_id, kind, trace, modules, started=NOW):
    db.add(
        BrainRun(
            id=run_id,
            kind=kind,
            status="done",
            live=True,
            book="paper",
            as_of=started,
            started_at=started,
            modules=modules,
            trace=trace,
            banner_mode="DEFENSIVE",
            ms=360000,
        )
    )
    db.flush()


def _ev(module_id, status, reason=""):
    return {"step": "x", "module_id": module_id, "status": status, "reason": reason, "ms": 1, "version": "1"}


def test_compute_has_checks_run_summary_and_trial(db_session, tmp_path):
    _run(db_session, "dc-n", "nightly", [_ev("M02", "used")], {"M02": "on"})
    r = daily.compute(db_session, NOW, backup_dir=str(tmp_path))
    assert r["day"] == DAY.isoformat() and r["status"] in ("ok", "check")
    assert any(c["name"] == "Modules ran" for c in r["checks"])
    assert r["run"]["run_id"] == "dc-n" and r["run"]["modules_dropped"] == []
    assert r["trial"]["start"] == "2026-10-14" and "gate" in r["trial"]


def test_intraday_drops_today_make_the_day_a_check(db_session, tmp_path):
    _run(db_session, "dc-n2", "nightly", [_ev("M02", "used")], {"M02": "on"})
    _run(db_session, "dc-i1", "intraday", [_ev("M08", "fallback", "too slow: 1.6 s")], {"M08": "on"})
    r = daily.compute(db_session, NOW, backup_dir=str(tmp_path))
    assert r["status"] == "check"
    assert {"module": "M08", "reason": "too slow: 1.6 s", "runs": 1} in r["intraday"]["dropped"]


def test_store_keeps_one_row_per_day(db_session, tmp_path):
    _run(db_session, "dc-n3", "nightly", [], {})
    first = daily.compute(db_session, NOW, backup_dir=str(tmp_path))
    daily.store(db_session, first)
    daily.store(db_session, {**first, "status": "check"})
    rows = db_session.query(BrainDailyCheck).filter(BrainDailyCheck.day == DAY).all()
    assert len(rows) == 1 and rows[0].status == "check"


def test_message_only_when_something_is_wrong():
    ok = {"day": "2026-10-14", "status": "ok", "checks": [], "intraday": {"dropped": []}}
    assert daily.message_if_problem(ok) is None
    bad = {
        "day": "2026-10-14",
        "status": "check",
        "checks": [{"name": "Modules ran", "ok": False, "detail": "M02 dropped"}],
        "intraday": {"dropped": [{"module": "M08", "reason": "too slow", "runs": 3}]},
    }
    text = daily.message_if_problem(bad)
    assert "Modules ran" in text and "M08" in text


def test_job_skips_days_without_trading(db_session, monkeypatch):
    monkeypatch.setattr(jobs, "_ist_today", lambda: date(2026, 10, 17))  # a Saturday
    called = []
    monkeypatch.setattr(daily, "compute", lambda *a, **k: called.append(1))
    jobs._brain_daily_check_body()
    assert called == []


def test_job_never_raises(monkeypatch):
    monkeypatch.setattr(jobs, "_ist_today", lambda: DAY)
    monkeypatch.setattr(daily, "compute", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    jobs._brain_daily_check_body()  # must not raise


def test_endpoints_list_and_latest(client, db_session, tmp_path):
    _run(db_session, "dc-n4", "nightly", [], {})
    daily.store(db_session, daily.compute(db_session, NOW, backup_dir=str(tmp_path)))
    latest = client.get("/api/v1/brain/daily-checks/latest", headers=API_KEY)
    assert latest.status_code == 200 and latest.json()["day"] == "2026-10-14"
    listed = client.get("/api/v1/brain/daily-checks?days=30", headers=API_KEY).json()
    assert [r["day"] for r in listed] == ["2026-10-14"]


# --- tv3: the daily trial-health checklist -------------------------------------------------------------


@pytest.fixture()
def safe_scan(monkeypatch):
    no_broker(monkeypatch)
    monkeypatch.setattr(brain_mod, "today_ist", lambda: M18_DAY)
    monkeypatch.setattr(engine, "_buy_slot_budget", lambda db, strategy, mode: 5)
    monkeypatch.setattr(execution, "portfolio_value_and_cash", lambda db, mode: (1_000_000.0, 1_000_000.0))
    monkeypatch.setattr(execution.risk, "check_entry", lambda **kw: RiskDecision(True, 10))


def _idea_day(db, symbol, token, run_id):
    inst = instrument(db, symbol, token)
    candle(db, inst, M18_DAY, 101.0)
    brain_strategy(db, symbols=[symbol])
    m18_run(db, run_id)
    decision(db, run_id, symbol, "TRADE")


def test_an_idea_that_never_reaches_the_counter_fails(db_session):
    _idea_day(db_session, "TVTHREEA", 930001, "tv3-a")  # the brain said TRADE; the strategy never ran
    c = daily.check_ideas_reached_counter(db_session, M18_DAY)
    assert not c["ok"] and c["level"] == "fail" and "none reached the practice record" in c["detail"]


def test_a_recorded_idea_passes_the_counter_check(db_session, safe_scan):
    _idea_day(db_session, "TVTHREEB", 930002, "tv3-b")
    shadow.run_brain_strategy(db_session)
    for sig in db_session.query(Signal).all():
        sig.generated_at = at(M18_DAY)
    db_session.flush()
    c = daily.check_ideas_reached_counter(db_session, M18_DAY)
    assert c["ok"] and c["level"] == "ok" and c["detail"].startswith("1 of 1")


def test_a_zero_idea_day_is_shown_not_failed(db_session):
    m18_run(db_session, "tv3-c")
    decision(db_session, "tv3-c", "TVTHREEC", "WAIT")
    c = daily.check_ideas_reached_counter(db_session, M18_DAY)
    assert c["ok"] and c["level"] == "info" and "Zero-idea day" in c["detail"]


def test_no_nightly_today_is_left_to_the_nightly_check(db_session):
    assert daily.check_ideas_reached_counter(db_session, M18_DAY) is None


@pytest.mark.parametrize(
    ("runs", "failed", "ok", "level"),
    [(0, 0, False, "fail"), (20, 2, False, "fail"), (5, 0, False, "warn"), (26, 0, True, "ok")],
)
def test_intraday_runs_missing_or_failed(runs, failed, ok, level):
    c = daily.check_intraday_runs({"runs": runs, "failed": failed, "dropped": []})
    assert (c["ok"], c["level"]) == (ok, level)


def test_stale_stocks_are_named_even_when_the_market_counts_as_fresh(db_session):
    stale = [f"S{i}" for i in range(7)]
    r = BrainRun(
        id="tv3-s",
        kind="nightly",
        status="done",
        live=True,
        book="paper",
        as_of=NOW,
        started_at=NOW,
        quality={"overall": {"fresh": True}, "stale": stale},
    )
    c = daily.check_stale_stocks(r)
    assert not c["ok"] and c["level"] == "warn" and "7 stock(s)" in c["detail"] and "2 more" in c["detail"]
    r.quality = {"overall": {"fresh": True}, "stale": []}
    assert daily.check_stale_stocks(r)["ok"]
    assert daily.check_stale_stocks(None) is None


def test_a_full_day_with_no_intraday_runs_is_a_check_with_a_message(db_session, tmp_path):
    _run(db_session, "dc-n5", "nightly", [_ev("M02", "used")], {"M02": "on"})
    r = daily.compute(db_session, NOW, backup_dir=str(tmp_path))
    names = {c["name"]: c for c in r["checks"]}
    assert not names["Intraday runs"]["ok"]
    assert r["status"] == "check" and "Intraday runs" in daily.message_if_problem(r)


def _model(name, kind, target, days, stop=None):
    from types import SimpleNamespace

    return SimpleNamespace(
        name=name,
        label_kind=kind,
        target_return_pct=target,
        prediction_horizon_days=days,
        stop_return_pct=stop,
    )


def test_endpoint_models_do_not_match_the_plan_and_are_named():
    c = daily.check_model_question([_model("swing_classifier", "endpoint", 0.02, 5)])
    assert not c["ok"] and c["level"] == "info"
    assert "NOT matched" in c["detail"] and "swing_classifier" in c["detail"] and "+2%" in c["detail"]


def test_barrier_models_with_the_plan_numbers_match():
    c = daily.check_model_question([_model("swing_classifier_barrier", "barrier", 0.08, 15, 0.04)])
    assert c["ok"]
    assert not daily.check_model_question([_model("x", "barrier", 0.08, 15, 0.05)])["ok"]


def test_no_live_model_is_shown_not_failed():
    c = daily.check_model_question([])
    assert not c["ok"] and c["level"] == "info"


def test_the_model_check_never_makes_the_day_a_problem(db_session, tmp_path):
    r = daily.compute(db_session, NOW, backup_dir=str(tmp_path))
    names = {c["name"]: c for c in r["checks"]}
    assert names["Score matches the trade plan"]["level"] == "info"
    assert "Score matches the trade plan" not in (daily.message_if_problem(r) or "")


# --- ps6 decision stability ------------------------------------------------------------------

YESTERDAY = datetime(2026, 10, 13, 10, 50, tzinfo=UTC)


def _two_nights(db, words_then: dict, words_now: dict, closes: dict):
    """A nightly run on 13 Oct and one on 14 Oct; closes = {symbol: (13 Oct close, 14 Oct close)}."""
    _run(db, "ps6-then", "nightly", [], [], started=YESTERDAY)
    _run(db, "ps6-now", "nightly", [], [], started=NOW)
    for n, (sym, (c13, c14)) in enumerate(closes.items()):
        inst = instrument(db, sym, 960100 + n)
        candle(db, inst, date(2026, 10, 13), c13)
        candle(db, inst, DAY, c14)
    for sym, w in words_then.items():
        decision(db, "ps6-then", sym, w)
    for sym, w in words_now.items():
        decision(db, "ps6-now", sym, w)
    db.flush()


def test_a_jump_to_the_opposite_answer_on_a_flat_price_is_a_flip(db_session):
    _two_nights(
        db_session,
        {"PSA": "TRADE", "PSB": "TRADE", "PSC": "WAIT", "PSD": "TRADE"},
        {"PSA": "AVOID", "PSB": "AVOID", "PSC": "WATCH", "PSD": "TRADE"},
        {"PSA": (100.0, 100.5), "PSB": (100.0, 95.0), "PSC": (100.0, 100.0), "PSD": (100.0, 100.0)},
    )
    run = db_session.get(BrainRun, "ps6-now")
    st = daily.decision_flips(db_session, run)
    # PSA flipped on a 0.5% move; PSB's flip followed a real 5% fall; PSC changed mildly; PSD held.
    assert [f["symbol"] for f in st["flips"]] == ["PSA"]
    assert (st["compared"], st["changed"]) == (4, 3)
    check = daily.check_decision_stability(st)
    assert check["level"] == "info" and check["ok"]
    assert "1 of 4 stocks jumped to the opposite answer" in check["detail"]
    assert "PSA TRADE→AVOID" in check["detail"] and "Normal range not set yet" in check["detail"]


def test_more_flips_than_the_owners_normal_range_is_a_warning(db_session, monkeypatch):
    monkeypatch.setattr(daily, "NORMAL_MAX_FLIPS", 0)
    _two_nights(db_session, {"PSE": "TRADE"}, {"PSE": "AVOID"}, {"PSE": (100.0, 100.0)})
    check = daily.check_decision_stability(
        daily.decision_flips(db_session, db_session.get(BrainRun, "ps6-now"))
    )
    assert check["level"] == "warn" and not check["ok"]


def test_the_flip_count_is_kept_in_the_daily_record(db_session, tmp_path):
    _two_nights(db_session, {"PSF": "TRADE"}, {"PSF": "AVOID"}, {"PSF": (100.0, 100.0)})
    result = daily.compute(db_session, NOW, backup_dir=str(tmp_path))
    assert any(c["name"] == "Decision flips" for c in result["checks"])
    assert result["run"]["stability"]["flips"][0]["symbol"] == "PSF"
    daily.store(db_session, result)
    stored = db_session.query(BrainDailyCheck).filter_by(day=DAY).one()
    assert stored.run["stability"]["compared"] == 1


def test_the_first_nightly_run_has_nothing_to_compare(db_session):
    _run(db_session, "ps6-only", "nightly", [], [], started=NOW)
    assert daily.decision_flips(db_session, db_session.get(BrainRun, "ps6-only")) is None


# --- #261: which required checks were missing in the run (read-only, works with the evidence switch off) ----


def _checks_run(trace, modules):
    return BrainRun(
        id="rc-1", kind="nightly", status="done", live=True, book="paper", as_of=NOW, started_at=NOW,
        modules=modules, trace=trace,
    )  # fmt: skip


def test_required_checks_row_all_present():
    run = _checks_run(
        [_ev(m, "used") for m in ("M01", "M06", "M07", "M08", "M10")],
        dict.fromkeys(("M01", "M06", "M07", "M08", "M10"), "on"),
    )
    c = daily.check_required_checks(run)
    assert c["ok"] and c["level"] == "ok" and "Every required check" in c["detail"]


def test_required_checks_row_names_a_dropped_check():
    run = _checks_run(
        [_ev("M08", "fallback", "too slow"), _ev("M07", "used")], {"M08": "on", "M07": "on", "M01": "on"}
    )
    c = daily.check_required_checks(run)
    assert not c["ok"] and c["level"] == "warn"
    assert "decision rules" in c["detail"] and "too slow" in c["detail"]
    assert "risk gate" not in c["detail"]


def test_required_checks_row_names_a_switched_off_check():
    run = _checks_run([], {"M07": "off", "M08": "on"})
    c = daily.check_required_checks(run)
    assert not c["ok"] and "risk gate" in c["detail"] and "switched off" in c["detail"]


def test_required_checks_row_unknown_module_is_not_a_false_alarm():
    assert daily.check_required_checks(_checks_run([], {}))["ok"]


def test_required_checks_row_no_run_is_no_row():
    assert daily.check_required_checks(None) is None


def test_required_checks_row_shadow_m06_is_answered_by_the_fallback_model(db_session):
    """IM Major on #874: M06 in trial (the default) or off still gets an answer from the fallback model
    (brain/evidence.py), so the row must not warn every day."""
    run = _checks_run(
        [_ev(m, "used") for m in ("M01", "M07", "M08", "M10")] + [_ev("M06", "shadow")],
        {"M01": "on", "M06": "shadow", "M07": "on", "M08": "on", "M10": "on"},
    )
    db_session.add(run)
    db_session.flush()
    checks = [
        {"check": "model_opinion", "state": "PASS", "module": "fallback"},
        {"check": "prediction_identity", "state": "PASS", "module": "run"},
    ]
    db_session.add(
        BrainDecision(run_id=run.id, symbol="SHA", kind="idea", word="WAIT", reasons=["x"], checks=checks)
    )
    db_session.flush()
    c = daily.check_required_checks(run, db_session)
    assert c["ok"], c["detail"]
    run.modules = {**run.modules, "M06": "off"}
    assert daily.check_required_checks(run, db_session)["ok"]
    assert daily.check_required_checks(run)["ok"]  # no database: never a false alarm


def test_required_checks_row_reports_a_missing_model_score_from_the_stored_evidence(db_session):
    run = _checks_run([_ev("M06", "shadow")], {"M06": "shadow"})
    run.id = "rc-2"
    db_session.add(run)
    db_session.flush()
    db_session.add(
        BrainDecision(
            run_id=run.id, symbol="SHB", kind="idea", word="WAIT", reasons=["x"],
            checks=[{"check": "model_opinion", "state": "UNAVAILABLE"}],
        )
    )  # fmt: skip
    db_session.flush()
    c = daily.check_required_checks(run, db_session)
    assert not c["ok"] and "model opinion" in c["detail"] and "1 idea" in c["detail"]
