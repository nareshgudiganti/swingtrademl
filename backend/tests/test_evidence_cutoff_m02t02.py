# ruff: noqa: E501 (plain-English test text)
"""V2-M02-T02 slice E1 (owner-approved 23 Dec 2026): the written-at cutoff on the existing evidence reads.

"What did the system hold about this stock as of time C?" Each read gains one optional keyword with an unchanged
default, applied in the SQL BEFORE the view is resolved, so "latest" means the newest revision WRITTEN BY C:

* `ledger.history` / `latest_per_horizon` / `session_state`: `written_by` (ScoreLedger.scored_at <= C)
* `horizon_records.records_for` / `latest_per_horizon`: `written_by` (HorizonRecordRow.scored_at <= C)
* `score_history.bounded_ledger_history`: `as_of` (window from C, not the wall clock; the fallback keeps the cutoff)
* `intelligence_reads.brain_assessments`: `known_by` (no run started after C, no outcome graded after C) and `book`
  (finished live nightly runs of that book only)

A row written after C is "not recorded", never shown and never a zero. Fictional data.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pytest
from sqlalchemy import event, update

from identity_fixtures import seed_renamed_stock
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainHorizonDecision, BrainHorizonOutcome, BrainRun
from swing_trade_ml.db.models.horizon import HorizonRecordRow
from swing_trade_ml.db.models.identity import ScoreLedger
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.services import horizon_records as hr
from swing_trade_ml.services import score_history
from swing_trade_ml.services.identity import intelligence_reads, ledger, writer
from test_horizon_records import SESSION as HR_SESSION
from test_horizon_records import _record

S = date(2026, 11, 20)  # a Friday session
C = datetime.combine(S, time(23, 59, 59), tzinfo=IST)  # the cutoff: the end of the session, IST
BEFORE, AFTER = C - timedelta(hours=6), C + timedelta(days=2)
_tok = iter(range(902_100, 902_900))


def _security(db, symbol: str) -> int:
    inst = Instrument(instrument_token=next(_tok), tradingsymbol=symbol, exchange="NSE", instrument_type="EQ", is_active=True)  # fmt: skip
    db.add(inst)
    db.flush()
    return writer.ensure_for_instrument(db, inst)


def _stamp(db, model, row_id: int, when: datetime) -> None:
    """Set when a row was written (the column a cutoff reads). Test schema only: production tables are append-only."""
    db.execute(update(model).where(model.id == row_id).values(scored_at=when))
    db.expire_all()


def _score(db, sid, session, score, written, *, horizon=5, source="prediction"):
    res = ledger.append_score(
        db, security_id=sid, session_date=session, source=source, score=score, horizon_days=horizon,
        model_name="m", model_version="1",
    )  # fmt: skip
    _stamp(db, ScoreLedger, res.row_id, written)
    return res


# --- ledger.history ------------------------------------------------------------------------------------------------
def test_latest_is_the_newest_revision_written_by_the_cutoff(db_session):
    sid = _security(db_session, "E1HIST")
    _score(db_session, sid, S, 0.61, BEFORE)
    _score(db_session, sid, S, 0.42, AFTER)  # a re-run written two days later: revision 2
    got = ledger.history(db_session, sid, written_by=C)
    assert [(r.revision, r.score) for r in got] == [(1, 0.61)]
    assert [r.revision for r in ledger.history(db_session, sid, view="all", written_by=C)] == [1]
    assert [(r.revision, r.score) for r in ledger.history(db_session, sid)] == [
        (2, 0.42)
    ]  # default unchanged


def test_a_row_first_written_after_the_cutoff_is_not_recorded(db_session):
    sid = _security(db_session, "E1LATE")
    _score(db_session, sid, S, 0.55, AFTER)  # a backfill or a late scan: dated S, written after C
    for view in ("latest", "first", "all"):
        assert ledger.history(db_session, sid, view=view, written_by=C) == []
    assert [r.score for r in ledger.history(db_session, sid, written_by=AFTER + timedelta(minutes=1))] == [
        0.55
    ]


def test_first_view_never_shows_a_revision_written_after_the_cutoff(db_session):
    sid = _security(db_session, "E1FIRST")
    _score(db_session, sid, S, 0.70, BEFORE)
    _score(db_session, sid, S, 0.30, AFTER)
    assert [r.revision for r in ledger.history(db_session, sid, view="first", written_by=C)] == [1]
    assert [
        r.revision
        for r in ledger.history(db_session, sid, view="first", written_by=BEFORE - timedelta(seconds=1))
    ] == []


# --- ledger.latest_per_horizon / session_state ----------------------------------------------------------------------
def test_latest_per_horizon_ignores_rows_written_after_the_cutoff(db_session):
    sid = _security(db_session, "E1LPH")
    _score(db_session, sid, S - timedelta(days=1), 0.50, BEFORE - timedelta(days=1))
    _score(db_session, sid, S, 0.61, BEFORE)
    _score(db_session, sid, S, 0.42, AFTER)  # revision 2 of S, later
    _score(db_session, sid, S + timedelta(days=3), 0.99, AFTER)  # a later session, written later
    got = ledger.latest_per_horizon(db_session, [sid], [5], written_by=C)
    row = got[(sid, 5, "prediction")]
    assert (row.session_date, row.revision, row.score) == (S, 1, 0.61)
    assert (
        ledger.latest_per_horizon(db_session, [sid], [5])[(sid, 5, "prediction")].score == 0.99
    )  # default unchanged


def test_session_state_is_the_newest_revision_written_by_the_cutoff(db_session):
    sid = _security(db_session, "E1SST")
    other = _security(db_session, "E1SSU")
    _score(db_session, sid, S, 0.61, BEFORE)
    _score(db_session, sid, S, 0.42, AFTER)
    _score(db_session, other, S, 0.77, AFTER)  # only written after C
    got = ledger.session_state(db_session, [sid, other], S, horizon_days=5, written_by=C)
    assert got[sid].score == 0.61 and got[other] is None  # None: not recorded by then, never a zero
    plain = ledger.session_state(db_session, [sid, other], S, horizon_days=5)
    assert plain[sid].score == 0.42 and plain[other].score == 0.77


# --- horizon_records ----------------------------------------------------------------------------------------------------
def test_horizon_records_are_read_as_written_by_the_cutoff(db_session):
    sid = _security(db_session, "E1HZA")
    cut = datetime.combine(HR_SESSION, time(23, 59, 59), tzinfo=IST)
    first = hr.save_record(db_session, _record("E1HZA", score=0.90), security_id=sid, model_id=7)
    second = hr.save_record(db_session, _record("E1HZA", score=0.65), security_id=sid, model_id=7)
    _stamp(db_session, HorizonRecordRow, first.row_id, cut - timedelta(hours=2))
    _stamp(db_session, HorizonRecordRow, second.row_id, cut + timedelta(days=1))
    assert [(r.revision, r.score) for r in hr.records_for(db_session, sid, written_by=cut)] == [(1, 0.90)]
    assert [r.revision for r in hr.records_for(db_session, sid, view="all", written_by=cut)] == [1]
    assert [r.revision for r in hr.records_for(db_session, sid)] == [2]  # default unchanged
    got = hr.latest_per_horizon(db_session, [sid], [5], written_by=cut)
    assert got[(sid, 5)].revision == 1
    assert (
        hr.latest_per_horizon(db_session, [sid], [5], written_by=cut - timedelta(days=1)) == {}
    )  # not recorded
    assert hr.latest_per_horizon(db_session, [sid], [5])[(sid, 5)].revision == 2


# --- score_history.bounded_ledger_history -------------------------------------------------------------------------------
class _NoClock(datetime):
    @classmethod
    def now(cls, tz=None):
        raise AssertionError("an as-of read must not look at the wall clock")


def test_bounded_history_as_of_ignores_the_clock_and_keeps_the_cutoff_in_the_fallback(
    db_session, monkeypatch
):
    sid = _security(db_session, "E1BND")
    _score(db_session, sid, S, 0.61, BEFORE)
    _score(db_session, sid, S, 0.42, AFTER)  # revision written after C
    _score(db_session, sid, S + timedelta(days=3), 0.90, AFTER)  # a later session
    old = S - timedelta(days=200)  # far outside the window: only the full-history fallback reaches it
    _score(db_session, sid, old, 0.33, datetime.combine(old, time(20, 0), tzinfo=IST))
    _score(db_session, sid, old - timedelta(days=1), 0.11, AFTER)  # a backfill of an old day, loaded after C
    monkeypatch.setattr(score_history, "datetime", _NoClock)
    rows = score_history.bounded_ledger_history(db_session, sid, 5, view="latest", as_of=C)
    assert [(r.session_date, r.score) for r in rows] == [(old, 0.33), (S, 0.61)]


def test_bounded_history_refuses_a_second_cutoff_next_to_as_of(db_session):
    sid = _security(db_session, "E1BNX")
    with pytest.raises(ValueError):
        score_history.bounded_ledger_history(db_session, sid, 5, as_of=C, until=S)
    with pytest.raises(ValueError):
        score_history.bounded_ledger_history(db_session, sid, 5, as_of=C, written_by=C)


# --- brain_assessments -------------------------------------------------------------------------------------------------
def _brain_run(db, run_id, *, started=None, book="paper", live=True, kind="nightly", status="done"):
    as_of = datetime(S.year, S.month, S.day, 16, tzinfo=UTC)  # 21:30 IST on S: its session is S
    # a finished run: it ends when it starts (follow-up m1: a run is known only once finished; see the follow-up tests)
    db.add(BrainRun(id=run_id, kind=kind, as_of=as_of, book=book, live=live, started_at=started or as_of, finished_at=started or as_of, status=status))  # fmt: skip
    db.flush()
    return run_id


def _assess(db, run_id, symbol, horizon=5):
    dec = BrainHorizonDecision(
        run_id=run_id, symbol=symbol, horizon_days=horizon, prediction_id=f"{run_id}:idea:{symbol}:{horizon}d",
        state="decided", state_reason="x", word="WATCH", score=0.7,
    )  # fmt: skip
    db.add(dec)
    db.flush()
    return dec


def _grade(db, dec, graded_at):
    db.add(BrainHorizonOutcome(horizon_decision_id=dec.id, rule_version="r1", status="complete", input_session=S, label=1, net_return=0.05, graded_at=graded_at))  # fmt: skip
    db.flush()


def _read(db, sid, **kw):
    return intelligence_reads.brain_assessments(db, [sid], [5], since=S, until=S, **kw)


def test_an_outcome_graded_after_the_cutoff_is_absent_and_the_assessment_stays(db_session):
    sid = _security(db_session, "E1OUT")
    run = _brain_run(db_session, "e1-out")
    dec = _assess(db_session, run, "E1OUT")
    _grade(db_session, dec, AFTER)
    (a,) = _read(db_session, sid, known_by=C)
    assert a.decision_id == dec.id and a.outcome is None  # no outcome, never a "pending" guess
    (b,) = _read(db_session, sid, known_by=AFTER + timedelta(minutes=1))
    assert b.outcome is not None and b.outcome["label"] == 1
    (c,) = _read(db_session, sid)
    assert c.outcome is not None  # default unchanged


def test_a_run_started_after_the_cutoff_is_not_known_then(db_session):
    sid = _security(db_session, "E1RUN")
    _assess(db_session, _brain_run(db_session, "e1-run-live"), "E1RUN")
    # a later run about the same session (for example a replay made two days later)
    _assess(db_session, _brain_run(db_session, "e1-run-later", started=AFTER), "E1RUN")
    assert [a.run_id for a in _read(db_session, sid, known_by=C)] == ["e1-run-live"]
    assert sorted(a.run_id for a in _read(db_session, sid)) == ["e1-run-later", "e1-run-live"]


def test_book_keeps_only_finished_live_nightly_runs_of_that_book(db_session):
    sid = _security(db_session, "E1BOOK")
    _assess(db_session, _brain_run(db_session, "e1-b-ok"), "E1BOOK")
    _assess(db_session, _brain_run(db_session, "e1-b-live", book="live"), "E1BOOK")
    _assess(db_session, _brain_run(db_session, "e1-b-replay", live=False), "E1BOOK")
    _assess(db_session, _brain_run(db_session, "e1-b-why", kind="why"), "E1BOOK")
    _assess(db_session, _brain_run(db_session, "e1-b-failed", status="failed"), "E1BOOK")
    assert [a.run_id for a in _read(db_session, sid, book="paper")] == ["e1-b-ok"]
    assert len(_read(db_session, sid)) == 5  # default unchanged


def test_a_renamed_stock_keeps_its_assessments_under_the_old_symbol(db_session):
    r = seed_renamed_stock(db_session, renamed_on=S + timedelta(days=10))  # traded as OLD on S
    _assess(db_session, _brain_run(db_session, "e1-ren"), r.old_symbol)
    got = _read(db_session, r.security_id, known_by=C, book="paper")
    assert [(a.security_id, a.run_id) for a in got] == [(r.security_id, "e1-ren")]


# --- rules for every cutoff ----------------------------------------------------------------------------------------------
def test_a_naive_cutoff_is_refused(db_session):
    sid = _security(db_session, "E1NAIVE")
    naive = datetime(2026, 11, 20, 23, 59)
    calls = [
        lambda: ledger.history(db_session, sid, written_by=naive),
        lambda: ledger.latest_per_horizon(db_session, [sid], [5], written_by=naive),
        lambda: ledger.session_state(db_session, [sid], S, horizon_days=5, written_by=naive),
        lambda: hr.records_for(db_session, sid, written_by=naive),
        lambda: hr.latest_per_horizon(db_session, [sid], [5], written_by=naive),
        lambda: score_history.bounded_ledger_history(db_session, sid, 5, as_of=naive),
        lambda: _read(db_session, sid, known_by=naive),
    ]
    for call in calls:
        with pytest.raises(ValueError):
            call()


def test_cutoff_reads_write_nothing_add_no_statement_and_repeat_exactly(db_session):
    sid = _security(db_session, "E1RO")
    _score(db_session, sid, S, 0.61, BEFORE)
    _assess(db_session, _brain_run(db_session, "e1-ro"), "E1RO")
    engine = db_session.get_bind()
    seen: list[str] = []
    listener = lambda conn, cur, statement, *a, **k: seen.append(statement)  # noqa: E731

    def count(fn):
        before = len(seen)
        out = fn()
        return out, len(seen) - before

    event.listen(engine, "before_cursor_execute", listener)
    try:
        for plain, cut in [
            (lambda: ledger.history(db_session, sid), lambda: ledger.history(db_session, sid, written_by=C)),
            (
                lambda: ledger.latest_per_horizon(db_session, [sid], [5]),
                lambda: ledger.latest_per_horizon(db_session, [sid], [5], written_by=C),
            ),
            (
                lambda: ledger.session_state(db_session, [sid], S, horizon_days=5),
                lambda: ledger.session_state(db_session, [sid], S, horizon_days=5, written_by=C),
            ),
            (lambda: hr.records_for(db_session, sid), lambda: hr.records_for(db_session, sid, written_by=C)),
            (lambda: _read(db_session, sid), lambda: _read(db_session, sid, known_by=C, book="paper")),
        ]:
            _, n_plain = count(plain)
            first, n_cut = count(cut)
            again, _ = count(cut)
            assert n_cut == n_plain
            assert [getattr(x, "id", getattr(x, "decision_id", None)) for x in first] == [
                getattr(x, "id", getattr(x, "decision_id", None)) for x in again
            ]
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    assert not [s for s in seen if s.lstrip().split(None, 1)[0].upper() in {"INSERT", "UPDATE", "DELETE"}]
