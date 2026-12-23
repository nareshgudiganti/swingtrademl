# ruff: noqa: E501 (plain-English test text)
"""INT-06: ledger row = score-line point = headline for one stock and session. Mismatches are listed.

Fictional FICTO4* stocks only (the S4 stock-intelligence fixtures).
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from swing_trade_ml.db.models.brain import BrainDecision, BrainHorizonDecision, BrainRun
from swing_trade_ml.db.models.horizon import HorizonRecordRow
from swing_trade_ml.db.models.identity import ScoreLedger
from swing_trade_ml.services import score_consistency as sc
from swing_trade_ml.services.identity import ledger
from test_s4_stock_intelligence import D2, D3, NOW, _brain, _ficto, _models

SCORE = 0.77


@pytest.fixture()
def models(db_session):
    return _models(db_session)


def _world(db, models):
    """A stock with records and ledger rows for 3 sessions, and the Brain's run on D3 in all three stores."""
    inst, sid = _ficto(db, models)
    horizon_decision = _brain(db, inst, 5, SCORE)
    db.add(
        BrainDecision(
            run_id=horizon_decision.run_id,
            symbol=inst.tradingsymbol,
            kind="idea",
            word="WATCH",
            confidence=SCORE,
            reasons=[],
            prediction_horizon_days=5,
        )
    )
    db.flush()
    assert ledger.append_from_brain_run(db, horizon_decision.run_id) == 1
    return inst, sid, horizon_decision


def _check(db, sid, session=D3, horizon=5):
    # The world is built at today's wall clock but checked as of NOW (a past moment): mark all of it written
    # before NOW, as it would have been, so the point-in-time headline (known_by=NOW) sees it.
    before = NOW - timedelta(hours=1)
    db.execute(update(ScoreLedger).values(scored_at=before))
    db.execute(update(HorizonRecordRow).values(scored_at=before))
    db.execute(update(BrainRun).where(BrainRun.finished_at.is_(None)).values(finished_at=before))
    db.expire_all()
    return sc.check_stock_session(db, sid, session, horizon, now=NOW)


def test_all_three_agree_and_every_comparison_is_made(db_session, models):
    _, sid, _ = _world(db_session, models)
    out = _check(db_session, sid)
    assert out.mismatches == () and out.consistent
    assert set(out.checked) == {"ledger_vs_trail", "ledger_vs_brain_headline", "ledger_vs_record_headline"}
    assert out.skipped == ()


def test_the_score_line_follows_the_ledger_so_a_changed_decision_row_cannot_split_them(db_session, models):
    # Since #834 the score line reads the ledger itself (the decision rows only fill days it lacks), so
    # ledger_vs_trail cannot be made to differ by editing the stored decision. The comparison stays as a
    # guard on the horizon the line shows; the real disagreements are tested against the headlines below.
    _, sid, hd = _world(db_session, models)
    db_session.execute(
        BrainDecision.__table__.update().where(BrainDecision.run_id == hd.run_id).values(confidence=0.55)
    )
    db_session.flush()
    out = _check(db_session, sid)
    assert out.consistent and "ledger_vs_trail" in out.checked


def test_a_finished_run_marked_not_live_still_has_its_ledger_point_on_the_score_line(db_session, models):
    _, sid, hd = _world(db_session, models)
    db_session.get(BrainRun, hd.run_id).live = False
    db_session.flush()
    assert _check(db_session, sid).consistent


def test_a_brain_headline_that_differs_from_the_ledger_is_listed(db_session, models):
    _, sid, hd = _world(db_session, models)
    db_session.get(BrainHorizonDecision, hd.id).score = 0.31
    db_session.flush()
    out = _check(db_session, sid)
    assert [(m.kind, m.between, m.ledger_score, m.other_score) for m in out.mismatches] == [
        (sc.VALUE_DIFFERS, "ledger_vs_brain_headline", SCORE, 0.31)
    ]


def test_a_record_headline_that_differs_from_the_ledger_is_listed(db_session, models):
    _, sid, _ = _world(db_session, models)
    row = ledger.history(db_session, sid, view="latest", horizon_days=5, source="v1_scan")[-1]
    ledger.append_score(  # a later revision: the append-only ledger now says something else
        db_session,
        security_id=sid,
        session_date=D3,
        source="v1_scan",
        score=0.2,
        horizon_days=5,
        model_name=row.model_name,
        model_version=row.model_version,
        scan_key=row.scan_key,
    )
    out = _check(db_session, sid)
    assert [(m.kind, m.between, m.ledger_score) for m in out.mismatches] == [
        (sc.VALUE_DIFFERS, "ledger_vs_record_headline", 0.2)
    ]


def test_a_record_headline_with_no_ledger_row_is_listed(db_session, models):
    _, sid, _ = _world(db_session, models)
    db_session.execute(ScoreLedger.__table__.delete().where(ScoreLedger.source == "v1_scan"))
    out = _check(db_session, sid)
    assert [(m.kind, m.between) for m in out.mismatches] == [
        (sc.MISSING_HEADLINE_LEDGER_ROW, "ledger_vs_record_headline")
    ]


def test_an_older_session_is_not_compared_with_todays_headline(db_session, models):
    _, sid, _ = _world(db_session, models)
    out = _check(db_session, sid, session=D2)
    assert out.mismatches == () and out.checked == ()
    assert any("another session" in s for s in out.skipped)


def test_checking_writes_nothing(db_session, models):
    _, sid, _ = _world(db_session, models)
    before = db_session.scalar(select(func.count()).select_from(ScoreLedger))
    _check(db_session, sid)
    assert db_session.scalar(select(func.count()).select_from(ScoreLedger)) == before
    assert not db_session.new and not db_session.dirty and not db_session.deleted


# --- point in time: the headline is read as known by `now` (data-integrity fix) -------------------------------------
def _headline(db, sid, now=NOW):
    return sc._headline_block(db, sid, 5, now)


def _stamp_world_before_now(db, hd):
    before = NOW - timedelta(hours=1)
    db.execute(update(ScoreLedger).values(scored_at=before))
    db.execute(update(HorizonRecordRow).values(scored_at=before))
    db.execute(update(BrainRun).where(BrainRun.id == hd.run_id).values(finished_at=before))
    db.expire_all()


def test_a_record_written_after_now_does_not_become_the_headline(db_session, models):
    inst, sid, hd = _world(db_session, models)
    _stamp_world_before_now(db_session, hd)
    from swing_trade_ml.services import horizon_records as hr
    from test_s4_stock_intelligence import _record

    late = hr.save_record(
        db_session, _record(inst.tradingsymbol, 5, D3, 0.99), security_id=sid, model_id=models[5].id, scan_key=f"h5:{D3}"
    )  # fmt: skip
    db_session.execute(
        update(HorizonRecordRow).where(HorizonRecordRow.id == late.row_id).values(scored_at=NOW + timedelta(days=3))
    )
    db_session.expire_all()
    kept = 0.5 + 0.01 * 2 + 0.001 * 5
    assert _headline(db_session, sid)["latest"]["score"] == pytest.approx(kept)  # the late re-run is absent
    # a read with no cutoff (the live/default detail path) is unchanged and does see the newest revision
    live = sc.stock_intelligence.detail(db_session, sid, now=NOW, include_research=True, horizons=[5], limit=1)
    assert live["horizons"]["5"]["latest"]["score"] == pytest.approx(0.99)


def test_a_brain_run_finished_after_now_is_not_the_headline_and_one_finished_before_is(db_session, models):
    _, sid, hd = _world(db_session, models)
    _stamp_world_before_now(db_session, hd)
    assert _headline(db_session, sid)["brain_latest"]["score"] == SCORE  # finished before: kept
    db_session.execute(update(BrainRun).where(BrainRun.id == hd.run_id).values(finished_at=NOW + timedelta(days=3)))
    db_session.expire_all()
    assert _headline(db_session, sid)["brain_latest"] is None  # finished after: not known at NOW
