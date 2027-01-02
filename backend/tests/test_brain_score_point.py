"""V2-M02-T03 (TM-051) last slice: the ledger-backed score point of one past day in the C1 comparison.

The point for day D is the Brain's own ledger row for D as it was written by the end of D (IST), for the
book being read. A later re-run or backfill never changes it; with no such row it is "not recorded", never
a zero and never a nearby day. Read only. Fictional data."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from itertools import count

import pytest
from sqlalchemy import event, update

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.identity import ScoreLedger
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.services import brain_score_trail
from swing_trade_ml.services.identity import ledger, writer
from swing_trade_ml.strategies import brain as brain_strategy

HEADERS = {"X-API-Key": "test-api-key"}
# Past trading days (Tue, Wed, Thu, 8-10 Mar 2011), far from any real run.
D1, D2, D3 = date(2011, 3, 8), date(2011, 3, 9), date(2011, 3, 10)
_tok = count(951_000)


def _at(day: date, hour: int = 15, minute: int = 50) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST)


def _security(db, symbol: str) -> int:
    inst = Instrument(
        instrument_token=next(_tok),
        tradingsymbol=symbol,
        exchange="NSE",
        instrument_type="EQ",
        is_active=True,
    )
    db.add(inst)
    db.flush()
    return writer.ensure_for_instrument(db, inst)


def _run(
    db,
    rid,
    day,
    *,
    book="paper",
    live=True,
    kind="nightly",
    model="swing_classifier v2",
    hour=15,
    symbol="SPAAA",
):
    run = BrainRun(
        id=f"sp-{rid}",
        kind=kind,
        as_of=_at(day, hour),
        book=book,
        live=live,
        status="done",
        started_at=_at(day, hour),
        banner_mode="NORMAL",
    )
    db.add(run)
    db.flush()
    db.add(
        BrainDecision(
            run_id=run.id,
            symbol=symbol,
            kind="idea",
            word="WATCH",
            reasons=[f"The active model ({model}) scored it."],
            confidence=0.5,
            score_source="model",
        )
    )
    db.flush()
    return run


def _row(db, sid, run, score, written, *, day=None, horizon=5):
    """One ledger row as append_from_brain_run writes it, stamped as written at `written`."""
    day = day or run.as_of.astimezone(IST).date()
    common = {
        "security_id": sid,
        "session_date": day,
        "source": "brain",
        "horizon_days": horizon,
        "scan_key": f"brain:{run.kind}:{day.isoformat()}:{run.book}",
        "run_ref": run.id,
        "note": "brain idea; score_source=model",
    }
    if score is None:
        res = ledger.append_score(db, score=None, status=ledger.LEDGER_MISSING, **common)
    else:
        res = ledger.append_score(db, score=score, **common)
    assert res.created
    # Test schema only: production ledger rows are append-only.
    db.execute(update(ScoreLedger).where(ScoreLedger.id == res.row_id).values(scored_at=written))
    db.expire_all()


def _point(db, sid, day, book="paper"):
    """As the comparison reads it: for the run it shows for that day."""
    run = brain_strategy.todays_run(db, day, book)
    return brain_score_trail.ledger_point_on(db, sid, day, book, run.id if run else None)


def _not_recorded(point: dict, day: date, note: str = "not recorded") -> bool:
    return point == {
        "recorded": False,
        "date": day.isoformat(),
        "score": None,
        "score_source": None,
        "model_version": None,
        "note": note,
    }


NOT_SEPARATE = "not recorded for this run by the end of the day"


@pytest.fixture()
def sid(db_session) -> int:
    return _security(db_session, "SPAAA")


def test_the_point_is_the_days_ledger_row(db_session, sid):
    _row(db_session, sid, _run(db_session, "d1", D1), 0.61, _at(D1, 16))
    assert _point(db_session, sid, D1) == {
        "recorded": True,
        "date": "2011-03-08",
        "score": 0.61,
        "score_source": "model",
        "model_version": "swing_classifier v2",
        "note": None,
    }


# Look-ahead: what was written after the day never changes the day ----------------------------------


def test_a_later_rerun_or_backfill_revision_does_not_change_the_days_point(db_session, sid):
    first = _run(db_session, "d1", D1)
    _row(db_session, sid, first, 0.61, _at(D1, 16))
    before = _point(db_session, sid, D1)
    assert before["score"] == 0.61
    rerun = _run(db_session, "d1-rerun", D1, model="swing_classifier v3", hour=17)
    _row(db_session, sid, rerun, 0.12, _at(D3, 10))  # revision 2 of D1, written two days later
    assert ledger.history(db_session, sid, source="brain")[0].score == 0.12  # the ledger's latest moved
    assert brain_score_trail.ledger_point_on(db_session, sid, D1, "paper", first.id) == before
    # The comparison now shows the re-run, whose row came too late: its score is not passed off as D1's.
    assert _not_recorded(_point(db_session, sid, D1), D1, NOT_SEPARATE)


def test_a_day_first_written_later_is_not_recorded(db_session, sid):
    _row(db_session, sid, _run(db_session, "d1", D1), 0.61, _at(D2, 9))
    assert _not_recorded(_point(db_session, sid, D1), D1)


def test_a_rerun_on_the_same_ist_day_is_what_the_day_showed(db_session, sid):
    _row(db_session, sid, _run(db_session, "d1", D1), 0.61, _at(D1, 16))
    _row(db_session, sid, _run(db_session, "d1-again", D1, hour=18), 0.44, _at(D1, 18))
    assert _point(db_session, sid, D1)["score"] == 0.44


def test_the_point_is_never_another_runs_score(client, db_session, sid):
    """Review of #1182: paper and live share one revision chain, so a paper re-run that scores what the live
    book just recorded writes no row. The older paper row is not that re-run's score."""
    _row(db_session, sid, _run(db_session, "d1-a", D1, hour=10), 0.61, _at(D1, 10))
    _row(db_session, sid, _run(db_session, "d1-live", D1, book="live", hour=12), 0.88, _at(D1, 12))
    again = _run(db_session, "d1-again", D1, hour=16)
    res = ledger.append_score(
        db_session,
        security_id=sid,
        session_date=D1,
        source="brain",
        score=0.88,
        horizon_days=5,
        scan_key=f"brain:nightly:{D1.isoformat()}:paper",
        run_ref=again.id,
    )
    assert res.created is False
    _run(db_session, "d3", D3)
    explain = client.get(_url(D1, D3), headers=HEADERS).json()["explain"]
    assert explain["previous"]["run_id"] == again.id
    point = explain["previous"]["score_point"]
    assert point["recorded"] is False and point["score"] is None
    assert point["note"] == "not recorded for this run by the end of the day"


# IST day boundaries ------------------------------------------------------------------------------


def test_the_cutoff_is_the_last_instant_of_the_ist_day(db_session, sid):
    run = _run(db_session, "d1", D1)
    last = _at(D2, 0, 0) - timedelta(microseconds=1)  # 23:59:59.999999 IST on D1
    _row(db_session, sid, run, 0.61, last)
    late = _run(db_session, "d1-midnight", D1, hour=17)
    _row(db_session, sid, late, 0.12, _at(D2, 0, 0))
    assert brain_score_trail.ledger_point_on(db_session, sid, D1, "paper", run.id)["score"] == 0.61
    assert _not_recorded(_point(db_session, sid, D1), D1, NOT_SEPARATE)


# Missing data: never a zero, never the nearest day -----------------------------------------------


def test_no_row_for_the_day_is_not_recorded_and_no_other_day_stands_in(db_session, sid):
    _row(db_session, sid, _run(db_session, "d1", D1), 0.61, _at(D1, 16))
    _row(db_session, sid, _run(db_session, "d3", D3), 0.70, _at(D3, 16))
    assert _not_recorded(_point(db_session, sid, D2), D2)


def test_an_unknown_stock_is_not_recorded(db_session):
    assert _not_recorded(_point(db_session, None, D1), D1)


def test_a_gap_row_is_not_recorded_never_zero(db_session, sid):
    _row(db_session, sid, _run(db_session, "d1", D1), None, _at(D1, 16))
    assert _not_recorded(_point(db_session, sid, D1), D1)


def test_other_sources_never_stand_in(db_session, sid):
    res = ledger.append_score(
        db_session, security_id=sid, session_date=D1, source="prediction", score=0.9, horizon_days=5
    )
    db_session.execute(update(ScoreLedger).where(ScoreLedger.id == res.row_id).values(scored_at=_at(D1, 16)))
    assert _not_recorded(_point(db_session, sid, D1), D1)


# Book isolation -----------------------------------------------------------------------------------


def test_live_rows_never_reach_a_paper_read(db_session, sid):
    _row(db_session, sid, _run(db_session, "d1-live", D1, book="live"), 0.88, _at(D1, 16))
    assert _not_recorded(_point(db_session, sid, D1, "paper"), D1)
    assert _point(db_session, sid, D1, "live")["score"] == 0.88


def test_a_later_live_revision_does_not_hide_the_paper_row(db_session, sid):
    _row(db_session, sid, _run(db_session, "d1", D1), 0.61, _at(D1, 16))
    _row(db_session, sid, _run(db_session, "d1-live", D1, book="live"), 0.88, _at(D1, 17))
    assert _point(db_session, sid, D1, "paper")["score"] == 0.61
    assert _point(db_session, sid, D1, "live")["score"] == 0.88


def test_a_replay_run_recorded_by_hand_never_counts(db_session, sid):
    _row(db_session, sid, _run(db_session, "d1-replay", D1, live=False), 0.99, _at(D1, 16))
    assert _not_recorded(_point(db_session, sid, D1), D1)


# The real writer ----------------------------------------------------------------------------------


def test_a_row_written_by_append_from_brain_run_is_read_back(db_session, sid):
    """Not the hand-built row: if the writer's run_ref or scan_key changes, this fails."""
    now = datetime.now(IST)
    run = BrainRun(
        id="sp-writer",
        kind="nightly",
        as_of=now,
        book="paper",
        live=True,
        status="done",
        started_at=now,
        banner_mode="NORMAL",
    )
    db_session.add(run)
    db_session.flush()
    db_session.add(
        BrainDecision(
            run_id=run.id,
            symbol="SPAAA",
            kind="idea",
            word="WATCH",
            reasons=["The active model (swing_classifier v2) scored it."],
            confidence=0.57,
            score_source="model",
            prediction_horizon_days=5,
        )
    )
    db_session.flush()
    assert ledger.append_from_brain_run(db_session, run.id) == 1
    point = brain_score_trail.ledger_point_on(db_session, sid, now.date(), "paper", run.id)
    assert (point["recorded"], point["score"], point["score_source"]) == (True, 0.57, "model")
    # The writer's scan_key is what the "by the end of the day" note reads.
    other = brain_score_trail.ledger_point_on(db_session, sid, now.date(), "paper", "sp-other-run")
    assert _not_recorded(other, now.date(), NOT_SEPARATE)


# Read only ----------------------------------------------------------------------------------------


def test_reading_the_point_only_selects(db_session, sid):
    _row(db_session, sid, _run(db_session, "d1", D1), 0.61, _at(D1, 16))
    statements: list[str] = []

    def spy(conn, cursor, statement, *args):
        statements.append(statement.lstrip().split()[0].upper())

    engine = db_session.get_bind().engine
    event.listen(engine, "before_cursor_execute", spy)
    try:
        assert _point(db_session, sid, D1)["recorded"] is True
    finally:
        event.remove(engine, "before_cursor_execute", spy)
    assert statements and set(statements) <= {"SELECT"}


# The comparison -----------------------------------------------------------------------------------


def _url(day_from, day_to, explain="SPAAA") -> str:
    return f"/api/v1/brain/changes?from={day_from}&to={day_to}&explain={explain}"


def test_explain_carries_each_days_score_point(client, db_session, sid):
    _row(db_session, sid, _run(db_session, "d1", D1), 0.61, _at(D1, 16))
    _run(db_session, "d3", D3)  # a stored run with no ledger row
    explain = client.get(_url(D1, D3), headers=HEADERS).json()["explain"]
    assert explain["previous"]["score_point"]["score"] == 0.61
    assert _not_recorded(explain["current"]["score_point"], D3)


def test_explain_on_a_day_without_a_stored_run_has_no_point(client, db_session, sid):
    run = _run(db_session, "d1", D1)
    _run(db_session, "d3", D3)
    _row(db_session, sid, run, 0.61, _at(D1, 16))
    run.status = "failed"
    db_session.flush()
    explain = client.get(_url(D1, D3), headers=HEADERS).json()["explain"]
    assert _not_recorded(explain["previous"]["score_point"], D1)


def test_the_stored_why_of_one_past_day_is_unchanged(client, db_session, sid):
    """Only the two-day comparison carries the point: GET /brain/why answers as before."""
    _run(db_session, "d1", D1)
    body = client.get(f"/api/v1/brain/why/SPAAA?on={D1}", headers=HEADERS).json()
    assert "score_point" not in body


def test_a_stock_renamed_between_the_days_keeps_one_id_and_both_points(client, db_session):
    """brain_changes keys the point by the permanent stock id of each day's stored answer: asked under the new
    name, the day before the rename still finds the row written under the old one."""
    from identity_fixtures import seed_renamed_stock

    r = seed_renamed_stock(db_session, renamed_on=D2)
    _row(db_session, r.security_id, _run(db_session, "ren1", D1, symbol=r.old_symbol), 0.61, _at(D1, 16))
    _row(db_session, r.security_id, _run(db_session, "ren3", D3, symbol=r.new_symbol), 0.72, _at(D3, 16))
    db_session.commit()
    explain = client.get(_url(D1, D3, explain=r.new_symbol), headers=HEADERS).json()["explain"]
    assert explain["previous"]["score_point"]["score"] == 0.61
    assert explain["current"]["score_point"]["score"] == 0.72


# One stock that is both an idea and a holding in one run (V3-A-13) -----------------------------------


@pytest.mark.parametrize("idea_score", [0.61, None])
@pytest.mark.parametrize("idea_first", [True, False])
def test_the_point_is_the_ideas_score_when_the_stock_is_also_a_holding(
    client, db_session, sid, monkeypatch, idea_first, idea_score
):
    """The words beside the point are the idea's, so the score must be too, through the real ledger writer."""
    run = _run(db_session, "both", D1)
    db_session.query(BrainDecision).filter_by(run_id=run.id).delete()
    kinds = [("idea", "WATCH", idea_score), ("holding", "HOLD", 0.23)]
    for kind, word, score in kinds if idea_first else kinds[::-1]:
        db_session.add(
            BrainDecision(
                run_id=run.id,
                symbol="SPAAA",
                kind=kind,
                word=word,
                confidence=score,
                score_source="model",
                prediction_horizon_days=5,
            )
        )
        db_session.flush()
    assert ledger.append_from_brain_run(db_session, run.id) == 2
    db_session.execute(update(ScoreLedger).where(ScoreLedger.run_ref == run.id).values(scored_at=_at(D1, 16)))
    db_session.expire_all()
    _run(db_session, "d3", D3)
    shown = client.get(_url(D1, D3), headers=HEADERS).json()["explain"]["previous"]
    assert shown["nightly"]["word"] == "WATCH"
    assert shown["score_point"]["score"] == idea_score
    assert shown["score_point"]["recorded"] is (idea_score is not None)
