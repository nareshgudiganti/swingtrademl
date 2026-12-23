# ruff: noqa: E501 (plain-English test text)
"""V2-M02-T02 E1 follow-ups m1-m3 (owner-approved 23 Dec 2026; independent review of #1155).

`intelligence_reads.brain_assessments(known_by=..., book=...)`:

* m1: a run is known at `known_by` only once it has FINISHED by then (a run that started before and finished after is not
  known yet; a run with no recorded finish, i.e. before 4 Oct 2026 when the column arrived, is never known: owner m1-D).
* m2: with `book`, a run is judged as it stood at `known_by`: a run superseded LATER still counts in a view before that,
  and the run that superseded it counts only from its own finish.
* m3: `known_by` alone limits WHEN, not WHICH kind of run: a replay or why run finished by then is still returned
  (pass `book` for finished live nightly runs only). Defaults (no keyword) are unchanged throughout.
Fictional data.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainRun
from test_evidence_cutoff_m02t02 import S, _assess, _read, _security


def _at(hour: int, minute: int = 0) -> datetime:
    return datetime(S.year, S.month, S.day, hour, minute, tzinfo=IST)


def _run(db, run_id, *, started, finished, status="done", live=True, kind="nightly", book="paper"):
    as_of = datetime(S.year, S.month, S.day, 16, tzinfo=UTC)  # 21:30 IST on S: its session is S
    db.add(BrainRun(id=run_id, kind=kind, as_of=as_of, book=book, live=live, started_at=started, finished_at=finished, status=status, context={"data_manifest": {"universe_count": 50}}))  # fmt: skip  (a full run: A2 reads scope from the stored manifest)
    db.flush()
    return run_id


# --- m1: known only once finished -------------------------------------------------------------------------------------
def test_a_run_is_known_only_after_it_finished(db_session):
    sid = _security(db_session, "E1FM1A")
    _assess(db_session, _run(db_session, "fu-m1-a", started=_at(21, 30), finished=_at(21, 50)), "E1FM1A")
    assert _read(db_session, sid, known_by=_at(21, 40)) == []  # started, not finished: not known yet
    assert [a.run_id for a in _read(db_session, sid, known_by=_at(21, 51))] == ["fu-m1-a"]
    assert [a.run_id for a in _read(db_session, sid)] == ["fu-m1-a"]  # default unchanged


def test_a_run_with_no_recorded_finish_is_never_known(db_session):
    sid = _security(db_session, "E1FM1B")
    _assess(db_session, _run(db_session, "fu-m1-b", started=_at(21, 30), finished=None), "E1FM1B")
    assert _read(db_session, sid, known_by=_at(23, 59)) == []  # owner m1-D: no finish time -> not known
    assert _read(db_session, sid, known_by=_at(23, 59), book="paper") == []
    assert [a.run_id for a in _read(db_session, sid)] == ["fu-m1-b"]  # default unchanged


# --- m2: a run judged as it stood at known_by --------------------------------------------------------------------------
def _replaced_day(db, symbol):
    """Run A finished 21:10 and was the live run until run B (same day and book) finished at 22:10 and superseded it."""
    _assess(
        db, _run(db, f"{symbol}-a", started=_at(21, 0), finished=_at(21, 10), status="superseded"), symbol
    )
    _assess(db, _run(db, f"{symbol}-b", started=_at(22, 0), finished=_at(22, 10)), symbol)


def test_a_run_superseded_later_still_counts_before_that(db_session):
    sid = _security(db_session, "E1FM2A")
    _replaced_day(db_session, "E1FM2A")
    assert [a.run_id for a in _read(db_session, sid, known_by=_at(21, 30), book="paper")] == ["E1FM2A-a"]
    assert [a.run_id for a in _read(db_session, sid, known_by=_at(22, 30), book="paper")] == ["E1FM2A-b"]
    assert _read(db_session, sid, known_by=_at(21, 5), book="paper") == []  # nothing finished yet


def test_book_without_known_by_is_unchanged(db_session):
    sid = _security(db_session, "E1FM2B")
    _replaced_day(db_session, "E1FM2B")
    assert [a.run_id for a in _read(db_session, sid, book="paper")] == [
        "E1FM2B-b"
    ]  # status "done" now, as before
    assert sorted(a.run_id for a in _read(db_session, sid)) == ["E1FM2B-a", "E1FM2B-b"]


def test_a_failed_or_other_kind_run_never_counts_with_book(db_session):
    sid = _security(db_session, "E1FM2C")
    _assess(
        db_session,
        _run(db_session, "fu-m2-failed", started=_at(21, 0), finished=_at(21, 5), status="failed"),
        "E1FM2C",
    )
    _assess(
        db_session,
        _run(db_session, "fu-m2-replay", started=_at(21, 0), finished=_at(21, 5), live=False),
        "E1FM2C",
    )
    _assess(
        db_session,
        _run(db_session, "fu-m2-live-book", started=_at(21, 0), finished=_at(21, 5), book="live"),
        "E1FM2C",
    )
    assert _read(db_session, sid, known_by=_at(23, 0), book="paper") == []


def test_another_books_run_never_supersedes(db_session):
    sid = _security(db_session, "E1FM2D")
    _assess(db_session, _run(db_session, "fu-m2-paper", started=_at(21, 0), finished=_at(21, 10)), "E1FM2D")
    _assess(
        db_session,
        _run(db_session, "fu-m2-live", started=_at(22, 0), finished=_at(22, 10), book="live"),
        "E1FM2D",
    )
    assert [a.run_id for a in _read(db_session, sid, known_by=_at(22, 30), book="paper")] == ["fu-m2-paper"]


# --- m3: known_by limits when, book limits which ---------------------------------------------------------------------
def test_known_by_alone_keeps_a_replay_finished_by_then_and_book_removes_it(db_session):
    sid = _security(db_session, "E1FM3")
    _assess(db_session, _run(db_session, "fu-m3-live", started=_at(21, 0), finished=_at(21, 10)), "E1FM3")
    _assess(
        db_session,
        _run(db_session, "fu-m3-replay", started=_at(21, 20), finished=_at(21, 25), live=False),
        "E1FM3",
    )
    assert sorted(a.run_id for a in _read(db_session, sid, known_by=_at(22, 0))) == [
        "fu-m3-live",
        "fu-m3-replay",
    ]
    assert [a.run_id for a in _read(db_session, sid, known_by=_at(22, 0), book="paper")] == ["fu-m3-live"]


def test_the_docstring_says_known_by_limits_when_and_book_limits_which():
    from swing_trade_ml.services.identity import intelligence_reads

    doc = " ".join((intelligence_reads.brain_assessments.__doc__ or "").split())
    assert "finished by then" in doc and "pass `book`" in doc
    assert "what was known then" not in doc  # the overstatement found by the review (m3)


def test_the_old_cutoff_still_drops_an_outcome_graded_later(db_session):
    from test_evidence_cutoff_m02t02 import _grade

    sid = _security(db_session, "E1FMOUT")
    dec = _assess(db_session, _run(db_session, "fu-out", started=_at(21, 0), finished=_at(21, 10)), "E1FMOUT")
    _grade(db_session, dec, _at(23, 0) + timedelta(days=3))
    (a,) = _read(db_session, sid, known_by=_at(23, 0), book="paper")
    assert a.outcome is None
