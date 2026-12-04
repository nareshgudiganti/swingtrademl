"""#284 G5: market modes for a run's sessions, each labelled
recorded / derived / unknown. Needs the test database."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from brain_m18_fixtures import run
from swing_trade_ml.brain import market_mode_history as mmh
from swing_trade_ml.simulation import modes

D1 = date(2031, 3, 3)  # far-future Monday: no real stored run


def _day(n: int) -> date:
    return D1 + timedelta(days=n)


def _recorded(db, day: date, mode: str, run_id: str):
    r = run(db, run_id, day)
    r.banner_mode = mode
    db.flush()


@pytest.fixture()
def derive_as(monkeypatch):
    def _set(mapping):
        monkeypatch.setattr(mmh, "derived_mode", lambda db, day: mapping.get(day))

    return _set


def test_recorded_wins_over_derived_and_each_day_is_labelled(db_session, derive_as):
    _recorded(db_session, _day(0), "DEFENSIVE", "f5c-m1")
    derive_as({_day(0): "NORMAL", _day(1): "NORMAL"})
    h = modes.modes_for_sessions(db_session, [_day(0).isoformat(), _day(1).isoformat()])
    assert h.modes == {_day(0).isoformat(): "DEFENSIVE", _day(1).isoformat(): "NORMAL"}
    assert h.sources == {_day(0).isoformat(): "recorded", _day(1).isoformat(): "derived"}


def test_a_day_that_cannot_be_derived_is_unknown_and_absent_from_modes(db_session, derive_as):
    derive_as({})
    s = _day(0).isoformat()
    h = modes.modes_for_sessions(db_session, [s])
    assert s not in h.modes
    assert h.sources == {s: "unknown"}


def test_derive_false_never_derives(db_session, derive_as):
    _recorded(db_session, _day(0), "NORMAL", "f5c-m2")
    derive_as({_day(1): "NORMAL"})
    h = modes.modes_for_sessions(db_session, [_day(0).isoformat(), _day(1).isoformat()], derive=False)
    assert h.sources == {_day(0).isoformat(): "recorded", _day(1).isoformat(): "unknown"}
    assert _day(1).isoformat() not in h.modes
    assert h.limitations() == ()


def test_counts_add_up_and_limits_only_when_something_was_derived(db_session, derive_as):
    _recorded(db_session, _day(0), "NORMAL", "f5c-m3")
    derive_as({_day(1): "DEFENSIVE"})
    sessions = [_day(i).isoformat() for i in range(3)]
    h = modes.modes_for_sessions(db_session, sessions)
    assert h.counts() == {"recorded": 1, "derived": 1, "unknown": 1}
    assert sum(h.counts().values()) == len(sessions)
    assert h.limitations() == mmh.DERIVED_LIMITS
    only = modes.modes_for_sessions(db_session, sessions[:1])
    assert only.limitations() == ()
