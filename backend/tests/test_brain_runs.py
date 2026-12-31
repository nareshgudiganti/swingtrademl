# ruff: noqa: E501 (one line per situation reads best)
"""V3-D-03 slice 2: services/brain_runs.py, the one reading of "the run that counts".

A run counts when it is nightly, live and finished, and belongs to the book the caller names. The trading files keep
their own copy; the tests here prove that both give the same answer. Fictional data on a day in 2039.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from swing_trade_ml.db.models.brain import BrainRun
from swing_trade_ml.services import beginner_views, brain_changes, brain_runs, risk
from swing_trade_ml.services.identity.intelligence_reads import _not_yet_superseded
from swing_trade_ml.strategies import brain as brain_strategy

IST = ZoneInfo("Asia/Kolkata")
D = datetime(2039, 3, 10, 15, 50, tzinfo=IST)
DAY = D.date()
QUEUED_FULL = {"symbols": None, "as_of": None}
NAMED = {"symbols": ["ZZPROBE"], "as_of": None}


def _later(**kw):
    return D + timedelta(**kw)


def _run(db, run_id, *, kind="nightly", live=True, status="done", book="paper", as_of=D, started=None, request=QUEUED_FULL, count=50):  # fmt: skip
    started = started or as_of
    ended = status in ("done", "superseded", "failed")
    run = BrainRun(
        id=run_id, kind=kind, live=live, status=status, book=book, as_of=as_of, started_at=started,
        finished_at=started + timedelta(minutes=5) if ended else None, banner_mode=run_id, modules={}, trace=[],
        quality={}, context=None if count is None else {"data_manifest": {"universe_count": count}}, request=request,
    )  # fmt: skip
    db.add(run)
    db.flush()
    return run


def _id(run):
    return None if run is None else run.id


def _replaced(db):
    db.get(BrainRun, "FULL").status = "superseded"
    _run(db, "NEW", as_of=_later(hours=2))


#: name -> (what is added to one full night, the run that counts for the paper book)
SITUATIONS = {
    "one night": (lambda db: None, "FULL"),
    "replaced by a second full night": (_replaced, "NEW"),
    "replay made later": (lambda db: _run(db, "NEW", live=False, as_of=D.replace(hour=23, minute=59), started=_later(hours=18)), "FULL"),
    "the other book": (lambda db: _run(db, "NEW", book="live", as_of=_later(hours=1)), "FULL"),
    "newest queued": (lambda db: _run(db, "NEW", status="queued", as_of=_later(hours=1)), "FULL"),
    "newest running": (lambda db: _run(db, "NEW", status="running", as_of=_later(hours=1)), "FULL"),
    "newest failed": (lambda db: _run(db, "NEW", status="failed", as_of=_later(hours=1)), "FULL"),
    "why run later": (lambda db: _run(db, "NEW", kind="why", as_of=_later(hours=1), request=NAMED), "FULL"),
    "daytime run later": (lambda db: _run(db, "NEW", kind="intraday", as_of=_later(hours=1)), "FULL"),
    "named stocks later": (lambda db: _run(db, "NEW", as_of=_later(hours=1), request=NAMED), "NEW"),
}  # fmt: skip


@pytest.mark.parametrize("situation", SITUATIONS)
def test_the_run_that_counts_is_the_one_trading_uses(db_session, situation):
    _run(db_session, "FULL")
    add, expected = SITUATIONS[situation]
    add(db_session)
    assert _id(brain_runs.newest(db_session, "paper")) == expected
    assert _id(brain_runs.for_day(db_session, DAY, "paper")) == expected
    assert {d: r.id for d, r in brain_runs.by_day(db_session, DAY, DAY, "paper").items()} == {DAY: expected}
    # the trading files' own copies
    assert _id(brain_strategy.todays_run(db_session, DAY, "paper")) == expected
    assert risk.brain_banner(db_session, "paper") == expected
    # the readers that moved
    assert _id(beginner_views.latest_nightly(db_session)) == expected
    assert _id(brain_changes.latest_live_nightly(db_session, "paper")) == expected


def test_the_book_is_the_callers_choice(db_session):
    _run(db_session, "FULL")
    _run(db_session, "LIVE", book="live", as_of=_later(hours=1))
    assert _id(brain_runs.newest(db_session, "live")) == "LIVE"
    assert _id(brain_runs.for_day(db_session, DAY, "live")) == "LIVE"
    with pytest.raises(TypeError):
        brain_runs.newest(db_session)


def test_no_run_gives_none_and_never_a_nearby_day(db_session):
    _run(db_session, "FULL")
    assert brain_runs.for_day(db_session, DAY + timedelta(days=1), "paper") is None
    assert brain_runs.newest(db_session, "nobook") is None
    assert brain_runs.by_day(db_session, DAY + timedelta(days=1), DAY + timedelta(days=5), "paper") == {}


def test_the_day_is_the_indian_day_the_run_was_made_for(db_session):
    _run(db_session, "LATE", as_of=D.replace(hour=23, minute=59), started=_later(hours=9))
    _run(db_session, "EARLY", as_of=D.replace(hour=0, minute=1) + timedelta(days=1), started=_later(hours=10))
    assert _id(brain_runs.for_day(db_session, DAY, "paper")) == "LATE"
    assert _id(brain_runs.for_day(db_session, DAY + timedelta(days=1), "paper")) == "EARLY"
    found = brain_runs.by_day(db_session, DAY, DAY + timedelta(days=1), "paper")
    assert [(d, r.id) for d, r in found.items()] == [(DAY, "LATE"), (DAY + timedelta(days=1), "EARLY")]


def test_equal_start_times_are_settled_by_the_run_id(db_session):
    for run_id in ("B", "C", "A"):
        _run(db_session, run_id)
    assert _id(brain_runs.newest(db_session, "paper")) == "C"
    assert _id(brain_runs.for_day(db_session, DAY, "paper")) == "C"
    assert brain_runs.by_day(db_session, DAY, DAY, "paper")[DAY].id == "C"


def test_previous_is_the_newest_run_of_an_earlier_day_in_the_same_book(db_session):
    _run(db_session, "OLDER", as_of=D - timedelta(days=2))
    _run(db_session, "PREV1", as_of=D - timedelta(days=1, hours=2))
    _run(db_session, "PREV2", as_of=D - timedelta(days=1))
    _run(db_session, "PREVLIVE", book="live", as_of=D - timedelta(days=1, hours=-1))
    _run(db_session, "SAMEDAY", as_of=D - timedelta(hours=2))
    run = _run(db_session, "FULL")
    assert _id(brain_runs.previous(db_session, run)) == "PREV2"
    assert _id(brain_changes.previous_live_nightly(db_session, run)) == "PREV2"


def test_previous_is_none_for_the_first_night_of_a_book(db_session):
    assert brain_runs.previous(db_session, _run(db_session, "FIRST", book="nobook")) is None


# ---------------------------------------------------------------------------------- as it stood at a past time
def test_a_run_counts_from_its_finish_and_until_its_replacement_has_finished(db_session):
    _run(db_session, "FULL")  # finished 15:55
    _replaced(db_session)  # finished 17:55
    at = lambda **kw: _id(brain_runs.newest_known_by(db_session, "paper", _later(**kw)))  # noqa: E731
    assert at(minutes=4) != "FULL"  # not finished yet
    assert at(minutes=5) == "FULL"
    assert at(hours=2, minutes=4) == "FULL"
    assert at(hours=2, minutes=5) == "NEW"


def test_a_replaced_run_does_not_come_back_because_it_started_later(db_session):
    """Two overlapping full nights: the one that finished last replaced the other, whichever started first."""
    slow = _run(db_session, "SLOW")
    slow.finished_at = _later(hours=3)
    _run(db_session, "QUICK", status="superseded", as_of=_later(hours=1))  # finished 1 h 5 min after D
    db_session.flush()
    for hours, expected in ((2, "QUICK"), (4, "SLOW")):
        at = _later(hours=hours)
        assert _id(brain_runs.newest_known_by(db_session, "paper", at)) == expected
        assert brain_runs.by_day(db_session, DAY, DAY, "paper", known_by=at)[DAY].id == expected


@pytest.mark.parametrize("request_", [QUEUED_FULL, {"symbols": [], "as_of": None}])
def test_a_full_night_with_fewer_stocks_replaces_an_overlapping_larger_one(db_session, request_):
    """X1 (Codex, 31 Dec 2026): a stored full run replaces earlier runs whatever its size, as when it was saved."""
    slow = _run(db_session, "SLOW", request=request_, count=30)
    slow.finished_at = _later(hours=3)
    _run(db_session, "QUICK", status="superseded", as_of=_later(hours=1), count=50)
    db_session.flush()
    for hours, expected in ((2, "QUICK"), (4, "SLOW")):
        at = _later(hours=hours)
        assert _id(brain_runs.newest_known_by(db_session, "paper", at)) == expected
        assert brain_runs.by_day(db_session, DAY, DAY, "paper", known_by=at)[DAY].id == expected


def test_newest_full_passes_over_a_night_of_named_stocks(db_session):
    _run(db_session, "FULL")
    _run(db_session, "NAMED", as_of=_later(days=1), request=NAMED)
    # What counts for screens and trading does not change.
    assert _id(brain_runs.newest(db_session, "paper")) == "NAMED"
    assert _id(brain_runs.newest_full(db_session, "paper")) == "FULL"


@pytest.mark.parametrize("request_", [None, {}, QUEUED_FULL, {"symbols": [], "as_of": None}])
def test_newest_full_keeps_full_nights_and_nights_of_unknown_scope(db_session, request_):
    """Scheduled nights store no request: they must stay healthy."""
    _run(db_session, "FULL")
    _run(db_session, "NEXT", as_of=_later(days=1), request=request_)
    assert _id(brain_runs.newest_full(db_session, "paper")) == "NEXT"


SCOPES = {
    "queued full run": (QUEUED_FULL, 50),
    "queued full run, fewer stocks": (QUEUED_FULL, 3),
    "empty list": ({"symbols": [], "as_of": None}, 50),
    "named stocks": (NAMED, 50),
    "no request, as many stocks": (None, 50),
    "no request, fewer stocks": (None, 3),
    "no request, no count": (None, None),
}


@pytest.mark.parametrize("scope", SCOPES)
@pytest.mark.parametrize("minutes", [4, 5, 60, 124, 125, 600])
def test_known_by_uses_the_existing_replaced_rule(db_session, scope, minutes):
    """One rule, not two: the answer is the newest of the runs that `_not_yet_superseded` lets through."""
    request, count = SCOPES[scope]
    _run(db_session, "FULL", status="superseded")
    _run(db_session, "NEW", as_of=_later(hours=2), request=request, count=count)
    at = _later(minutes=minutes)
    standing = db_session.scalars(
        select(BrainRun)
        .where(BrainRun.id.in_(("FULL", "NEW")), BrainRun.finished_at <= at, _not_yet_superseded(at))
        .order_by(BrainRun.started_at)
    ).all()
    expected = standing[-1].id if standing else None
    found = brain_runs.by_day(db_session, DAY, DAY, "paper", known_by=at)
    assert {d: r.id for d, r in found.items()} == ({DAY: expected} if expected else {})
    if expected:
        assert _id(brain_runs.newest_known_by(db_session, "paper", at)) == expected


def test_known_by_never_takes_a_replay_another_kind_or_another_book(db_session):
    _run(db_session, "FULL")
    _run(db_session, "REPLAY", live=False, as_of=_later(hours=1))
    _run(db_session, "WHY", kind="why", as_of=_later(hours=1))
    _run(db_session, "LIVE", book="live", as_of=_later(hours=1))
    _run(db_session, "FAILED", status="failed", as_of=_later(hours=1))
    assert _id(brain_runs.newest_known_by(db_session, "paper", _later(hours=9))) == "FULL"
    assert brain_runs.by_day(db_session, DAY, DAY, "paper", known_by=_later(hours=9))[DAY].id == "FULL"


def test_a_past_time_without_a_time_zone_is_refused(db_session):
    with pytest.raises(ValueError):
        brain_runs.newest_known_by(db_session, "paper", datetime(2039, 3, 10))
    with pytest.raises(ValueError):
        brain_runs.by_day(db_session, DAY, DAY, "paper", known_by=datetime(2039, 3, 10))


# -------------------------------------------------------------------------------------------------- is it current
def test_only_a_finished_live_run_without_a_newer_night_is_current(db_session):
    night = _run(db_session, "FULL")
    assert brain_runs.is_current(db_session, night)
    why = _run(db_session, "WHY", kind="why", as_of=_later(hours=18))
    assert brain_runs.is_current(db_session, why) and brain_runs.is_current(db_session, night)
    for run_id, kw in {
        "RUN": {"status": "running"},
        "BAD": {"status": "failed"},
        "REPLAY": {"live": False},
    }.items():
        assert not brain_runs.is_current(db_session, _run(db_session, run_id, as_of=_later(hours=19), **kw))
    assert brain_runs.is_current(db_session, night)  # none of those takes its place
    _run(db_session, "LIVE", book="live", as_of=_later(hours=20))
    assert brain_runs.is_current(db_session, night)  # nor does the other book
    newer = _run(db_session, "NEXT", as_of=_later(days=1))
    assert brain_runs.is_current(db_session, newer)
    assert not brain_runs.is_current(db_session, night) and not brain_runs.is_current(db_session, why)


# ------------------------------------------------------------------------------------------- what a screen is sent
@pytest.mark.parametrize(
    "request_,scope",
    [
        (QUEUED_FULL, "full"),
        ({"symbols": [], "as_of": None}, "full"),
        (NAMED, "named"),
        (None, "unknown"),  # scheduled and command-line runs store no request
        ({"retry_of": "x"}, "unknown"),
        ({"symbols": "ZZPROBE"}, "unknown"),
    ],
)
def test_ref_names_the_run_and_its_scope(db_session, request_, scope):
    run = _run(
        db_session, "FULL", as_of=D.replace(hour=23, minute=59), started=_later(hours=9), request=request_
    )
    assert brain_runs.ref(run) == {
        "run_id": "FULL", "run_day": "2039-03-10", "as_of": run.as_of, "book": "paper", "kind": "nightly", "scope": scope,
    }  # fmt: skip
