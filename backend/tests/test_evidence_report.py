# ruff: noqa: E501 (plain-English test text)
"""V2-M02-T04 D1: the evidence-completeness report for one stock and session. Descriptive only; fictional FICTO4* stocks."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import delete, event, update

from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.horizon import HorizonRecordRow
from swing_trade_ml.db.models.identity import ScoreLedger
from swing_trade_ml.db.models.market import Candle, WatchlistSnapshot
from swing_trade_ml.services import score_consistency as sc
from swing_trade_ml.services.identity import ledger
from test_s4_stock_intelligence import D2, D3, NOW, _brain, _ficto, _models

SCORE = 0.77
BEFORE = NOW - timedelta(hours=1)


@pytest.fixture()
def models(db_session):
    return _models(db_session)


def _world(db, models, snapshot=True):
    inst, sid = _ficto(db, models)
    hd = _brain(db, inst, 5, SCORE)
    db.add(
        BrainDecision(
            run_id=hd.run_id, symbol=inst.tradingsymbol, kind="idea", word="WATCH", confidence=SCORE,
            reasons=[], prediction_horizon_days=5,
        )
    )  # fmt: skip
    db.flush()
    ledger.append_from_brain_run(db, hd.run_id)
    from swing_trade_ml.db.models.market import CandleArrival
    from swing_trade_ml.services.candle_asof import daily_bar_ts

    for d in (D2, D3):
        db.add(CandleArrival(instrument_id=inst.id, interval="day", ts=daily_bar_ts(d), received_at=BEFORE))
    if snapshot:
        db.add(WatchlistSnapshot(snapshot_date=D3, symbol=inst.tradingsymbol))
    _stamp(db)
    return inst, sid, hd


def _stamp(db):
    db.execute(update(ScoreLedger).values(scored_at=BEFORE))
    db.execute(update(HorizonRecordRow).values(scored_at=BEFORE))
    db.execute(update(BrainRun).where(BrainRun.finished_at.is_(None)).values(finished_at=BEFORE))
    db.flush()
    db.expire_all()


def _report(db, sid, **kw):
    return sc.evidence_report(db, sid, D3, 5, **kw)


def _by(report):
    return {s.source: s for s in report.sources}


def test_complete_stock_has_every_source_present_and_every_trace_names_a_stored_row(db_session, models):
    _, sid, _ = _world(db_session, models)
    r = _report(db_session, sid, as_known_at=NOW)
    src = _by(r)
    assert [s.source for s in r.sources] == [
        "ledger",
        "brain_decision",
        "horizon_record",
        "daily_bar",
        "watchlist_snapshot",
    ]
    assert {s.state for s in r.sources} == {sc.PRESENT}
    assert r.contradictions == ()
    assert {t["table"] for t in src["ledger"].trace} == {"score_ledger"}
    for s in r.sources:
        assert s.trace and all(t["table"] and t["key"] is not None and "time_kind" in t for t in s.trace)
    key = src["ledger"].trace[0]["key"]
    assert db_session.get(ScoreLedger, key) is not None
    assert db_session.get(HorizonRecordRow, src["horizon_record"].trace[0]["key"]) is not None
    assert src["ledger"].as_of == BEFORE
    assert r.basis.startswith("as known at")


def test_each_missing_source_is_missing_alone_with_no_invented_value(db_session, models):
    _, sid, _ = _world(db_session, models)
    db_session.execute(delete(ScoreLedger).where(ScoreLedger.source == "v1_scan"))
    db_session.execute(delete(ScoreLedger).where(ScoreLedger.source == "brain"))
    db_session.execute(delete(Candle).where(Candle.interval == "day"))
    db_session.execute(delete(WatchlistSnapshot))
    db_session.flush()
    db_session.expire_all()
    src = _by(_report(db_session, sid, as_known_at=NOW))
    assert src["ledger"].state == sc.MISSING and src["ledger"].trace == () and src["ledger"].as_of is None
    assert "Not recorded" in src["ledger"].detail
    assert src["daily_bar"].state == sc.MISSING and src["daily_bar"].trace == ()
    assert src["watchlist_snapshot"].state == sc.MISSING
    assert src["brain_decision"].state == sc.PRESENT and src["horizon_record"].state == sc.PRESENT


def test_a_missing_decision_and_record(db_session, models):
    _, sid, _ = _world(db_session, models)
    db_session.execute(delete(HorizonRecordRow))
    db_session.execute(update(BrainRun).values(finished_at=NOW + timedelta(days=1)))
    db_session.flush()
    db_session.expire_all()
    src = _by(_report(db_session, sid, as_known_at=NOW))
    assert src["horizon_record"].state == sc.MISSING
    assert src["brain_decision"].state == sc.MISSING  # the run finished after the asked time


def test_a_late_written_row_is_missing_before_its_write_time_and_present_after(db_session, models):
    _, sid, _ = _world(db_session, models)
    db_session.execute(update(ScoreLedger).values(scored_at=NOW + timedelta(days=1)))
    db_session.execute(update(HorizonRecordRow).values(scored_at=NOW + timedelta(days=1)))
    db_session.flush()
    db_session.expire_all()
    early = _by(_report(db_session, sid, as_known_at=NOW))
    assert early["ledger"].state == sc.MISSING and early["horizon_record"].state == sc.MISSING
    late = _by(_report(db_session, sid, as_known_at=NOW + timedelta(days=2)))
    assert late["ledger"].state == sc.PRESENT and late["horizon_record"].state == sc.PRESENT


def test_without_a_cutoff_the_report_says_it_is_todays_view(db_session, models):
    _, sid, _ = _world(db_session, models)
    r = _report(db_session, sid)
    assert r.as_known_at is None and "today's view" in r.basis


def test_a_naive_cutoff_is_refused(db_session, models):
    _, sid, _ = _world(db_session, models)
    with pytest.raises(ValueError):
        _report(db_session, sid, as_known_at=datetime(2026, 11, 18, 17, 0))


def test_a_bar_that_arrived_after_the_asked_time_is_not_present(db_session, models):
    inst, sid, _ = _world(db_session, models)
    from swing_trade_ml.db.models.market import CandleArrival
    from swing_trade_ml.services.candle_asof import daily_bar_ts

    db_session.execute(
        update(CandleArrival)
        .where(CandleArrival.instrument_id == inst.id, CandleArrival.ts == daily_bar_ts(D3))
        .values(received_at=NOW + timedelta(days=5))
    )
    db_session.flush()
    s = _by(_report(db_session, sid, as_known_at=NOW))["daily_bar"]
    assert s.state == sc.STALE and "2026-11-17" in s.detail  # the newest bar known then is the earlier one
    assert s.trace == ()


def test_an_older_snapshot_is_stale_and_says_which_day(db_session, models):
    inst, sid, _ = _world(db_session, models, snapshot=False)
    db_session.add(WatchlistSnapshot(snapshot_date=D2, symbol=inst.tradingsymbol))
    db_session.flush()
    s = _by(_report(db_session, sid, as_known_at=NOW))["watchlist_snapshot"]
    assert s.state == sc.STALE and str(D2) in s.detail
    assert s.trace[0]["time"] is None and "not recorded" in s.trace[0]["time_kind"]  # no invented write time


def test_a_stock_with_no_price_instrument_is_unavailable(db_session, models):
    from swing_trade_ml.db.models.market import Instrument

    _, sid, _ = _world(db_session, models)
    db_session.execute(update(Instrument).values(security_id=None, tradingsymbol="GONE1"))
    db_session.flush()
    db_session.expire_all()
    assert _by(_report(db_session, sid, as_known_at=NOW))["daily_bar"].state == sc.UNAVAILABLE


def test_a_ledger_gap_row_is_missing_not_zero(db_session, models):
    _, sid, _ = _world(db_session, models)
    db_session.execute(update(ScoreLedger).values(status="missing", score=None))
    db_session.flush()
    db_session.expire_all()
    s = _by(_report(db_session, sid, as_known_at=NOW))["ledger"]
    assert s.state == sc.MISSING and "no score" in s.detail and s.trace  # the gap row itself is traced


def test_ledger_vs_headline_difference_is_the_existing_kind(db_session, models):
    _, sid, hd = _world(db_session, models)
    from swing_trade_ml.db.models.brain import BrainHorizonDecision

    db_session.get(BrainHorizonDecision, hd.id).score = 0.31
    db_session.flush()
    kinds = [m.kind for m in _report(db_session, sid, as_known_at=NOW).contradictions]
    assert kinds == [sc.VALUE_DIFFERS]


def test_two_ledger_revisions_that_differ_are_listed_and_equal_ones_are_not(db_session, models):
    _, sid, _ = _world(db_session, models)
    row = ledger.history(db_session, sid, view="latest", horizon_days=5, source="v1_scan")[-1]
    kw = {
        "security_id": sid,
        "session_date": D3,
        "source": "v1_scan",
        "horizon_days": 5,
        "model_name": row.model_name,
        "model_version": row.model_version,
        "scan_key": row.scan_key,
    }
    ledger.append_score(db_session, score=0.2, **kw)
    _stamp(db_session)
    found = [
        m for m in _report(db_session, sid, as_known_at=NOW).contradictions if m.kind == sc.REVISIONS_DIFFER
    ]
    assert len(found) == 1 and found[0].other_score == 0.2 and found[0].ledger_score == row.score
    # before the second revision was written, nothing disagrees
    db_session.execute(
        update(ScoreLedger).where(ScoreLedger.score == 0.2).values(scored_at=NOW + timedelta(days=1))
    )
    db_session.flush()
    db_session.expire_all()
    assert [
        m for m in _report(db_session, sid, as_known_at=NOW).contradictions if m.kind == sc.REVISIONS_DIFFER
    ] == []


def test_a_skipped_comparison_keeps_its_reason_and_is_not_a_pass(db_session, models):
    _, sid, _ = _world(db_session, models)
    r = sc.evidence_report(db_session, sid, D2, 5, as_known_at=NOW)
    assert any("another session" in s for s in r.skipped_comparisons)
    assert r.contradictions == ()


def test_the_report_reads_only_and_repeats(db_session, models):
    _, sid, _ = _world(db_session, models)
    statements: list[str] = []

    @event.listens_for(db_session.get_bind(), "before_cursor_execute")
    def spy(conn, cursor, statement, *a):
        statements.append(statement.lstrip().split(None, 1)[0].upper())

    try:
        a = _report(db_session, sid, as_known_at=NOW)
        b = _report(db_session, sid, as_known_at=NOW)
    finally:
        event.remove(db_session.get_bind(), "before_cursor_execute", spy)
    assert set(statements) <= {"SELECT", "WITH", "SAVEPOINT", "RELEASE"}
    assert a == b
    assert not db_session.new and not db_session.dirty and not db_session.deleted


def test_no_score_or_outcome_figure_in_any_trace(db_session, models):
    _, sid, _ = _world(db_session, models)
    banned = {"score", "outcome", "label", "gross_return", "net_return", "close", "input_close"}
    for s in _report(db_session, sid, as_known_at=NOW).sources:
        for t in s.trace:
            assert not banned & set(t)


def test_a_replay_or_why_run_alone_is_not_a_decision_and_a_paper_nightly_run_is(db_session, models):
    _, sid, hd = _world(db_session, models)
    assert _by(_report(db_session, sid, as_known_at=NOW))["brain_decision"].state == sc.PRESENT
    for kind in ("replay", "why"):
        db_session.execute(update(BrainRun).where(BrainRun.id == hd.run_id).values(kind=kind))
        db_session.flush()
        db_session.expire_all()
        s = _by(_report(db_session, sid, as_known_at=NOW))["brain_decision"]
        assert s.state == sc.MISSING and "Not recorded" in s.detail and s.trace == ()
    db_session.execute(update(BrainRun).where(BrainRun.id == hd.run_id).values(kind="nightly", book="live"))
    db_session.flush()
    db_session.expire_all()
    assert _by(_report(db_session, sid, as_known_at=NOW))["brain_decision"].state == sc.MISSING
    assert _by(_report(db_session, sid, as_known_at=NOW, book="live"))["brain_decision"].state == sc.PRESENT


@pytest.mark.parametrize("arrival", ["before", "after", "none"])
@pytest.mark.parametrize("correction", ["none", "before", "after"])
@pytest.mark.parametrize("stored", [True, False])
def test_the_daily_bar_answer_matches_the_as_known_audit_tool(
    db_session, models, arrival, correction, stored
):
    """The report may not import the audit tool, so its presence rule is held equal to it here, case by case."""
    from swing_trade_ml.db.models.market import CandleArrival, CandleCorrection
    from swing_trade_ml.services import candle_asof

    inst, sid, _ = _world(db_session, models)
    ts = candle_asof.daily_bar_ts(D3)
    mine = (CandleArrival.instrument_id == inst.id) & (CandleArrival.ts == ts)
    when = {"before": BEFORE, "after": NOW + timedelta(days=1)}
    if arrival == "none":
        db_session.execute(delete(CandleArrival).where(mine))
    else:
        db_session.execute(update(CandleArrival).where(mine).values(received_at=when[arrival]))
    if correction != "none":
        values = {
            f"{side}_{f}": 1 for side in ("old", "new") for f in ("open", "high", "low", "close", "volume")
        }
        db_session.add(
            CandleCorrection(
                instrument_id=inst.id, interval="day", ts=ts, corrected_at=when[correction], **values
            )
        )
    if not stored:
        db_session.execute(delete(Candle).where(Candle.instrument_id == inst.id, Candle.ts == ts))
    db_session.flush()
    db_session.expire_all()
    known = candle_asof.bar_as_known(db_session, inst.id, "day", ts, NOW)
    held = known.state != candle_asof.NOT_YET_ARRIVED and known.values is not None
    s = _by(_report(db_session, sid, as_known_at=NOW))["daily_bar"]
    assert (s.state == sc.PRESENT) is held
    if held:
        assert s.as_of == candle_asof.bar_known_at(db_session, inst.id, "day", ts)
