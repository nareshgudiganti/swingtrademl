# ruff: noqa: E501 (plain-English test text)
"""V2-M02-T02 A2: a partial or unknown-scope run never hides a full nightly run (review of #1160, M-1 and m-a..m-c).

`intelligence_reads.brain_assessments(known_by=..., book=...)` judges a run "superseded" only once a newer FULL live
nightly run of the same IST day and book had finished. Real supersession (brain/service.py) is full-list only.
Scope is read from what is already stored (no migration, no frozen file):

* a queued run stores `request["symbols"]`: a list means named stocks -> partial, never supersedes;
* a run with no stored request (CLI, scheduled job) is a full list only when its stored data manifest says it covered
  at least as many stocks as the run it would replace; no manifest or fewer stocks -> unknown/partial, never supersedes.

Every doubt returns MORE rows (the older run stays visible), never future data. Fictional data.
"""

from __future__ import annotations

from datetime import UTC, datetime

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainRun
from test_evidence_cutoff_m02t02 import S, _assess, _read, _security

FULL = 50  # stocks in a full nightly universe (fictional)


def _at(hour, minute=0, day=S.day):
    return datetime(S.year, S.month, day, hour, minute, tzinfo=IST)


def _run(
    db,
    run_id,
    finished,
    *,
    status="done",
    book="paper",
    live=True,
    kind="nightly",
    request=None,
    count=FULL,
    day=S.day,
):
    as_of = datetime(S.year, S.month, day, 16, tzinfo=UTC)  # 21:30 IST of that day
    context = None if count is None else {"data_manifest": {"universe_count": count}}
    db.add(BrainRun(id=run_id, kind=kind, as_of=as_of, book=book, live=live, started_at=finished.replace(minute=0), finished_at=finished, status=status, request=request, context=context))  # fmt: skip
    db.flush()
    return run_id


def _ids(db, sid, known_by):
    return sorted(a.run_id for a in _read(db, sid, known_by=known_by, book="paper"))


def _setup(db, symbol, *, partial_request=None, partial_count=3, b_request=None, b_count=FULL, b_live=True):
    sid = _security(db, symbol)
    p_full = (
        partial_request in (None, {"symbols": None, "as_of": None}, {"symbols": [], "as_of": None})
        and partial_count == FULL
    )  # a real full P: B replaced it
    for name, finished, status, req, cnt in (
        ("a", _at(21, 10), "superseded", None, FULL),
        ("p", _at(21, 40), "superseded" if p_full else "done", partial_request, partial_count),
        ("b", _at(22, 10), "done", b_request, b_count),
    ):
        live = b_live if name == "b" else True
        _assess(
            db,
            _run(db, f"{symbol}-{name}", finished, status=status, request=req, count=cnt, live=live),
            symbol,
        )
    return sid


# --- M-1: the A / P / B scenario ---------------------------------------------------------------------------------------
def test_api_named_stock_run_does_not_supersede_full_run(db_session):
    sid = _setup(
        db_session, "A2M1API", partial_request={"symbols": ["A2M1API"], "as_of": None}, partial_count=1
    )
    assert _ids(db_session, sid, _at(21, 50)) == ["A2M1API-a", "A2M1API-p"]  # A stays: P was partial
    assert _ids(db_session, sid, _at(22, 30)) == ["A2M1API-b", "A2M1API-p"]  # full B finished: A is replaced


def test_a_named_run_with_a_full_sized_universe_count_does_not_supersede(db_session):
    """Post-review of #1162 (m1): the `named` test alone keeps A visible, even when P's stored count equals a full run's."""
    sid = _setup(
        db_session, "A2M1NAM", partial_request={"symbols": ["A2M1NAM"], "as_of": None}, partial_count=FULL
    )
    assert _ids(db_session, sid, _at(21, 50)) == ["A2M1NAM-a", "A2M1NAM-p"]


def test_a_queued_run_with_an_empty_symbols_list_is_a_full_run_and_supersedes(db_session):
    """Post-review of #1162 (m2): brain/service.py treats `not symbols` as the full list, so `[]` is not named."""
    sid = _setup(db_session, "A2M1EMP", partial_request={"symbols": [], "as_of": None}, partial_count=FULL)
    assert _ids(db_session, sid, _at(21, 50)) == ["A2M1EMP-p"]
    assert _ids(db_session, sid, _at(22, 30)) == ["A2M1EMP-b"]


def test_cli_run_without_a_stored_request_but_fewer_stocks_does_not_supersede(db_session):
    sid = _setup(db_session, "A2M1CLI", partial_request=None, partial_count=3)
    assert _ids(db_session, sid, _at(21, 50)) == ["A2M1CLI-a", "A2M1CLI-p"]


def test_unknown_scope_run_with_no_manifest_never_supersedes(db_session):
    sid = _setup(db_session, "A2M1UNK", partial_request=None, partial_count=None)
    assert _ids(db_session, sid, _at(21, 50)) == ["A2M1UNK-a", "A2M1UNK-p"]


def test_a_real_full_run_without_a_request_still_supersedes(db_session):
    """The scheduled nightly stores no request: full by its stored universe size, so it still replaces."""
    sid = _setup(db_session, "A2M1FULL", partial_request=None, partial_count=FULL)
    assert _ids(db_session, sid, _at(21, 50)) == ["A2M1FULL-p"]  # a full run P replaced A
    assert _ids(db_session, sid, _at(22, 30)) == ["A2M1FULL-b"]


def test_a_queued_full_run_with_null_symbols_still_supersedes(db_session):
    sid = _setup(db_session, "A2M1QF", partial_request={"symbols": None, "as_of": None}, partial_count=FULL)
    assert _ids(db_session, sid, _at(21, 50)) == ["A2M1QF-p"]


def test_a_full_run_that_is_unknown_scope_keeps_older_run_visible_but_never_future_data(db_session):
    sid = _setup(db_session, "A2M1FUT", partial_request=None, partial_count=3)
    assert _ids(db_session, sid, _at(21, 5)) == []  # nothing finished yet: no look-ahead


# --- m-a: one test per surviving mutant (A is "superseded" in each, so only B's own fields decide) --------------------
def _a_then(db, symbol, **b):
    sid = _security(db, symbol)
    _assess(db, _run(db, f"{symbol}-a", _at(21, 10), status="superseded"), symbol)
    _assess(db, _run(db, f"{symbol}-b", b.pop("finished", _at(22, 10)), **b), symbol)
    return sid


def test_other_book_run_does_not_supersede(db_session):
    sid = _a_then(db_session, "A2MAB", book="live")
    assert _ids(db_session, sid, _at(22, 30)) == ["A2MAB-a"]


def test_run_of_another_ist_day_does_not_supersede(db_session):
    sid = _a_then(db_session, "A2MAD", day=S.day + 1, finished=_at(22, 10, S.day + 1))
    assert "A2MAD-a" in _ids(db_session, sid, _at(23, 0, S.day + 1))


def test_replay_run_does_not_supersede(db_session):
    sid = _a_then(db_session, "A2MAL", live=False)
    assert "A2MAL-a" in _ids(db_session, sid, _at(22, 30))


def test_other_kind_run_does_not_supersede(db_session):
    sid = _a_then(db_session, "A2MAK", kind="why")
    assert "A2MAK-a" in _ids(db_session, sid, _at(22, 30))


def test_failed_run_does_not_supersede(db_session):
    sid = _a_then(db_session, "A2MAF", status="failed")
    assert _ids(db_session, sid, _at(22, 30)) == ["A2MAF-a"]


def test_a_run_that_finished_before_does_not_supersede_it(db_session):
    """finished_at must be LATER than the superseded run's (kills `>` -> `<`)."""
    sid = _security(db_session, "A2MAO")
    _assess(db_session, _run(db_session, "A2MAO-a", _at(22, 10), status="superseded"), "A2MAO")
    _assess(db_session, _run(db_session, "A2MAO-b", _at(21, 10)), "A2MAO")
    assert _ids(db_session, sid, _at(22, 30)) == ["A2MAO-a", "A2MAO-b"]


def test_a_run_finished_after_the_cutoff_does_not_supersede_yet(db_session):
    sid = _a_then(db_session, "A2MAC")
    assert _ids(db_session, sid, _at(22, 0)) == ["A2MAC-a"]


# --- m-b: equal finish times -------------------------------------------------------------------------------------------
def test_equal_finish_times_keep_both_runs(db_session):
    """Neither run is later than the other, so neither supersedes: both are returned (completeness over a guess)."""
    sid = _security(db_session, "A2MB")
    _assess(db_session, _run(db_session, "A2MB-a", _at(21, 10), status="superseded"), "A2MB")
    _assess(db_session, _run(db_session, "A2MB-b", _at(21, 10)), "A2MB")
    assert _ids(db_session, sid, _at(22, 0)) == ["A2MB-a", "A2MB-b"]
