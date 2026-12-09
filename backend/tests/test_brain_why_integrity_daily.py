"""INT-06: the daily check compares WHY answers with the stored nightly decision (read only).

A WHY answer is a stored "why" run (made when someone opened a stock's "Why?"). The check reads those
stored runs; it never asks the brain a new question and never stores a run. Only WHY runs made the same
IST day, after the nightly, are compared: the market is closed then, so a different word is a real
disagreement, not new data.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from swing_trade_ml.brain import validation
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.services import brain_daily_check as daily

NOW = datetime(2026, 10, 14, 11, 0, tzinfo=UTC)  # 16:30 IST, a trading day
NIGHTLY_AT = datetime(2026, 10, 14, 10, 20, tzinfo=UTC)  # 15:50 IST
TRACE = [{"module_id": "M07"}, {"module_id": "fallback"}]
NAME = "WHY answers match the nightly"


def _run(db, run_id, kind, started, *, live=True, trace=None):
    db.add(
        BrainRun(
            id=run_id,
            kind=kind,
            status="done",
            live=live,
            book="paper",
            as_of=started,
            started_at=started,
            modules={},
            trace=TRACE if trace is None else trace,
            banner_mode="NORMAL",
        )
    )
    db.flush()


def _idea(db, run_id, symbol, word="WAIT", kind="idea"):
    db.add(BrainDecision(run_id=run_id, symbol=symbol, kind=kind, word=word, reasons=["x"]))
    db.flush()


def _nightly(db, symbols, word="WAIT"):
    _run(db, "iw-nightly", "nightly", NIGHTLY_AT)
    for s in symbols:
        _idea(db, "iw-nightly", s, word)


def _why(db, symbol, word, minutes_after=30, run_id=None, **kw):
    rid = run_id or f"iw-why-{symbol}-{minutes_after}"
    _run(db, rid, "why", NIGHTLY_AT + timedelta(minutes=minutes_after), **kw)
    _idea(db, rid, symbol, word)
    return rid


def _row(db, tmp_path):
    result = daily.compute(db, NOW, backup_dir=str(tmp_path))
    return next((c for c in result["checks"] if c["name"] == NAME), None)


def _runs(db):
    return db.query(BrainRun).count(), db.query(BrainDecision).count()


def test_matching_why_answers_are_ok(db_session, tmp_path):
    _nightly(db_session, ["AAA", "BBB"])
    _why(db_session, "AAA", "WAIT")
    _why(db_session, "BBB", "WAIT")
    row = _row(db_session, tmp_path)
    assert row["ok"] is True and row["level"] == "ok"
    assert "AAA" in row["detail"] and "BBB" in row["detail"]


def test_a_mismatch_needs_a_look_and_names_the_stock(db_session, tmp_path):
    _nightly(db_session, ["AAA", "BBB"])
    _why(db_session, "AAA", "WAIT")
    _why(db_session, "BBB", "TRADE")
    row = _row(db_session, tmp_path)
    assert row["ok"] is False and row["level"] == "warn"
    assert "BBB" in row["detail"] and "TRADE" in row["detail"] and "WAIT" in row["detail"]
    assert "AAA" not in row["detail"]  # only the stocks that disagree are named
    full = daily.compute(db_session, NOW, backup_dir=str(tmp_path))
    assert full["status"] == "check" and "BBB" in daily.message_if_problem(full)


def test_a_why_answer_with_an_invented_module_is_flagged(db_session, tmp_path):
    _nightly(db_session, ["AAA"])
    _why(db_session, "AAA", "WAIT", trace=[{"module_id": "M99"}])
    row = _row(db_session, tmp_path)
    assert row["ok"] is False and "AAA" in row["detail"] and "M99" in row["detail"]


def test_no_nightly_run_is_information_not_a_failure(db_session, tmp_path):
    row = _row(db_session, tmp_path)
    assert row["ok"] is True and row["level"] == "info"
    assert "nightly" in row["detail"].lower()


def test_no_why_answers_since_the_nightly_is_information(db_session, tmp_path):
    _nightly(db_session, ["AAA"])
    _why(db_session, "AAA", "TRADE", minutes_after=-60)  # asked BEFORE the nightly: not comparable
    row = _row(db_session, tmp_path)
    assert row["ok"] is True and row["level"] == "info" and "nothing to compare" in row["detail"].lower()


def test_a_why_answer_from_the_next_morning_is_not_compared(db_session, tmp_path):
    _nightly(db_session, ["AAA"])
    _why(db_session, "AAA", "TRADE", minutes_after=24 * 60)  # next day, the market has moved
    assert _row(db_session, tmp_path)["level"] == "info"


def test_the_newest_why_answer_for_a_stock_is_the_one_compared(db_session, tmp_path):
    _nightly(db_session, ["AAA"])
    _why(db_session, "AAA", "TRADE", minutes_after=10)
    _why(db_session, "AAA", "WAIT", minutes_after=40)
    assert _row(db_session, tmp_path)["ok"] is True


def test_the_sample_is_small_fixed_and_the_same_every_time(db_session):
    symbols = [f"S{i:02d}" for i in range(12)]
    _nightly(db_session, symbols)
    for s in symbols:
        _why(db_session, s, "TRADE")  # every one disagrees, so every sampled stock shows up
    run, first = validation.stored_why_integrity(db_session, book="paper")
    _, second = validation.stored_why_integrity(db_session, book="paper")
    assert run.id == "iw-nightly"
    assert len(first) == validation.WHY_SAMPLE == 5
    assert [r.symbol for r in first] == [r.symbol for r in second]


def test_it_is_read_only(db_session, tmp_path):
    _nightly(db_session, ["AAA"])
    _why(db_session, "AAA", "TRADE")
    before = _runs(db_session)
    _row(db_session, tmp_path)
    assert _runs(db_session) == before, "no run and no idea is stored by the check"


def test_a_failing_check_never_hides_the_other_rows(db_session, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(validation, "stored_why_integrity", boom)
    result = daily.compute(db_session, NOW, backup_dir=str(tmp_path))
    row = next(c for c in result["checks"] if c["name"] == NAME)
    assert row["ok"] is False and "Could not check" in row["detail"]
    assert any(c["name"] == "Modules ran" for c in result["checks"])
