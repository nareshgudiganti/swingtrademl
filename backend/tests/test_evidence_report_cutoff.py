"""V2-M02-T04 D1: a report "as known at T" must not list a disagreement built from rows written after T.
Fictional FICTO4* stocks only."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import delete, update

from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.identity import ScoreLedger
from swing_trade_ml.services import brain_score_trail
from swing_trade_ml.services import score_consistency as sc
from swing_trade_ml.services.identity import ledger
from test_evidence_report import BEFORE, SCORE, _report, _stamp, _world
from test_s4_stock_intelligence import D3, NOW, _models

LATER = NOW + timedelta(days=1)


@pytest.fixture()
def models(db_session):
    return _models(db_session)


def _revise(db, sid, source, score, written_at, **extra):
    row = ledger.history(db, sid, view="latest", horizon_days=5, source=source, since=D3, until=D3)[-1]
    new = ledger.append_score(
        db,
        security_id=sid,
        session_date=D3,
        source=source,
        horizon_days=5,
        model_name=row.model_name,
        model_version=row.model_version,
        scan_key=row.scan_key,
        score=score,
        **extra,
    )
    assert new.created
    _stamp(db)
    db.execute(
        update(ScoreLedger)
        .where(ScoreLedger.source == source, ScoreLedger.session_date == D3, ScoreLedger.revision == 2)
        .values(scored_at=written_at)
    )
    db.flush()
    db.expire_all()


def _between(report):
    return {(m.kind, m.between) for m in report.contradictions}


def test_a_brain_ledger_revision_after_the_cutoff_makes_no_disagreement(db_session, models):
    _, sid, _ = _world(db_session, models)
    _revise(db_session, sid, "brain", 0.2, LATER)
    assert _report(db_session, sid, as_known_at=NOW).contradictions == ()


def test_the_same_brain_revision_written_before_the_cutoff_is_listed(db_session, models):
    _, sid, _ = _world(db_session, models)
    _revise(db_session, sid, "brain", 0.2, BEFORE)
    found = _between(_report(db_session, sid, as_known_at=NOW))
    assert (sc.VALUE_DIFFERS, "ledger_vs_brain_headline") in found
    assert (sc.REVISIONS_DIFFER, "ledger_revisions") in found


def test_a_record_line_revision_after_the_cutoff_makes_no_disagreement(db_session, models):
    _, sid, _ = _world(db_session, models)
    _revise(db_session, sid, "v1_scan", 0.2, LATER)
    assert _report(db_session, sid, as_known_at=NOW).contradictions == ()


def test_a_record_line_revision_before_the_cutoff_is_listed(db_session, models):
    _, sid, _ = _world(db_session, models)
    _revise(db_session, sid, "v1_scan", 0.2, BEFORE)
    found = _between(_report(db_session, sid, as_known_at=NOW))
    assert (sc.VALUE_DIFFERS, "ledger_vs_record_headline") in found


def test_a_later_gap_revision_does_not_empty_the_score_line_of_an_earlier_report(db_session, models):
    _, sid, _ = _world(db_session, models)
    db_session.execute(delete(BrainDecision))  # no fallback point: the line comes from the ledger alone
    _revise(db_session, sid, "brain", None, LATER, status="missing")
    assert _report(db_session, sid, as_known_at=NOW).contradictions == ()


def test_without_a_cutoff_the_later_revision_is_still_listed(db_session, models):
    _, sid, _ = _world(db_session, models)
    _revise(db_session, sid, "brain", 0.2, LATER)
    out = sc.check_stock_session(db_session, sid, D3, 5, now=NOW)
    assert {m.between for m in out.mismatches} == {"ledger_vs_brain_headline"}
    assert sc.REVISIONS_DIFFER in {m.kind for m in _report(db_session, sid).contradictions}


def test_a_bounded_score_line_takes_only_runs_finished_by_then(db_session, models):
    inst, _, hd = _world(db_session, models)
    db_session.execute(delete(ScoreLedger))  # the line falls back to the stored decisions

    def days(**run):
        db_session.execute(update(BrainRun).where(BrainRun.id == hd.run_id).values(**run))
        db_session.flush()
        db_session.expire_all()
        trail = brain_score_trail.brain_trail(db_session, inst.tradingsymbol, as_known_at=NOW)
        return [p["score"] for p in trail]

    assert days(finished_at=LATER) == []
    assert days(finished_at=None) == []
    assert days(finished_at=BEFORE) == [SCORE]
    assert days(status="superseded") == [SCORE]  # replaced later: it still stood at the asked time
