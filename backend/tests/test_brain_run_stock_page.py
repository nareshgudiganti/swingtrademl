"""V3-D-03 slice 3b: the stock page reads the same night as the idea screens and trading: market mood, sector
rank, the reason for a missing score, and the days of the score line that the score ledger does not have.

Fictional data on days in 2039, newer than anything else in the test database.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.services import (
    brain_runs,
    brain_score_trail,
    no_score_reason,
    public_verdict,
    stock_profile_context,
)

IST = ZoneInfo("Asia/Kolkata")
D = datetime(2039, 3, 10, 15, 50, tzinfo=IST)  # a Thursday
MORNING = D + timedelta(hours=18)  # Friday 09:50
LATER = D + timedelta(hours=21)
STOCK = "TCS"  # in the sector map; the figures are made up


def _run(
    db, run_id, *, kind="nightly", live=True, book="paper", status="done", as_of=D, started=None,
    score=0.6, rank=2,
):  # fmt: skip
    started = started or as_of
    ended = status in ("done", "superseded", "failed")
    db.add(
        BrainRun(
            id=run_id,
            kind=kind,
            live=live,
            status=status,
            book=book,
            as_of=as_of,
            started_at=started,
            finished_at=started + timedelta(minutes=5) if ended else None,
            banner_mode="NORMAL" if run_id == "FULL" else "NO_NEW_TRADES",
            banner_headline=run_id,
            modules={},
            trace=[],
            quality={},
            context={"sectors": [{"sector": "NIFTY IT", "rank": rank, "of_total": 15, "name": "IT"}]},
        )
    )
    db.flush()
    if status in ("done", "superseded"):
        db.add(
            BrainDecision(
                run_id=run_id,
                symbol=STOCK,
                kind="idea",
                word="WATCH",
                confidence=score,
                score_source="model",
                reasons=[],
            )
        )
        db.flush()


OTHERS = {
    "a night of the live book": {"book": "live", "as_of": MORNING},
    "a replay made the next morning": {
        "live": False,
        "as_of": D.replace(hour=23, minute=59),
        "started": MORNING,
    },
    "a why question": {"kind": "why", "as_of": MORNING},
    "a daytime check": {"kind": "intraday", "as_of": MORNING},
    "a failed night": {"status": "failed", "as_of": MORNING},
    "a running night": {"status": "running", "as_of": MORNING},
}


@pytest.mark.parametrize("owner", [True, False])
@pytest.mark.parametrize("other", OTHERS)
def test_mood_and_sector_come_from_the_night(db_session, other, owner):
    _run(db_session, "FULL")
    _run(db_session, "NEW", rank=9, **OTHERS[other])
    got = stock_profile_context.context_for(db_session, STOCK, now=LATER, owner=owner)
    assert (got["market_context"]["run_id"], got["market_context"]["mode"]) == ("FULL", "NORMAL")
    assert (got["sector"]["run_id"], got["sector"]["rank"]) == ("FULL", 2)
    listed = stock_profile_context.sectors_for(db_session, [STOCK], now=LATER, owner=owner)
    assert listed[STOCK]["run_id"] == "FULL" == brain_runs.newest(db_session, "paper").id


def test_a_new_full_night_takes_over(db_session):
    _run(db_session, "FULL", status="superseded")
    _run(db_session, "NEW", as_of=D + timedelta(hours=1))
    got = stock_profile_context.context_for(db_session, STOCK, now=LATER, owner=True)
    assert got["market_context"]["run_id"] == "NEW"


def test_a_past_view_keeps_its_own_book_and_time(db_session):
    _run(db_session, "FULL", status="superseded")
    _run(db_session, "LIVE", book="live", as_of=D + timedelta(minutes=30))
    _run(db_session, "NEW", as_of=D + timedelta(hours=1))
    for book, at, expected in (
        ("paper", D + timedelta(minutes=50), "FULL"),
        ("paper", D + timedelta(hours=2), "NEW"),
        ("live", D + timedelta(hours=2), "LIVE"),
    ):
        got = stock_profile_context.context_for(db_session, STOCK, now=at, owner=True, known_by=at, book=book)
        assert got["market_context"]["run_id"] == expected


@pytest.mark.parametrize("other", OTHERS)
def test_the_missing_score_reason_of_the_night_does_not_depend_on_other_runs(db_session, other, monkeypatch):
    """The words "no active model" may be used for the night until a newer night has finished."""
    monkeypatch.setattr(no_score_reason, "_model_is_active", lambda db: False)
    monkeypatch.setattr(no_score_reason, "bar_facts", lambda db, symbols, as_of: {STOCK: (300, as_of)})
    _run(db_session, "FULL")
    _run(db_session, "NEW", **OTHERS[other])
    night = db_session.get(BrainRun, "FULL")
    assert no_score_reason.for_decision(db_session, STOCK, [], night)["code"] == "no_active_model"


def test_todays_models_are_never_used_to_explain_an_older_night_or_a_failed_run(db_session, monkeypatch):
    monkeypatch.setattr(no_score_reason, "_model_is_active", lambda db: False)
    monkeypatch.setattr(no_score_reason, "bar_facts", lambda db, symbols, as_of: {STOCK: (300, as_of)})
    _run(db_session, "FULL")
    _run(db_session, "NEW", as_of=D + timedelta(days=1))
    _run(db_session, "BROKEN", status="failed", as_of=D + timedelta(days=1, hours=1))
    for run_id in ("FULL", "BROKEN"):
        run = db_session.get(BrainRun, run_id)
        assert no_score_reason.for_decision(db_session, STOCK, [], run)["code"] == "unknown"


@pytest.mark.parametrize("other", OTHERS)
def test_the_score_line_has_only_nights(db_session, other):
    _run(db_session, "FULL")
    _run(db_session, "NEW", score=0.1, **OTHERS[other])
    points = brain_score_trail._decision_points(db_session, STOCK, 5)
    assert {day: p[:2] for day, p in points.items()} == {"2039-03-10": ("FULL", 0.6)}


def test_a_point_sits_on_the_day_the_night_was_made_for(db_session):
    _run(db_session, "FULL", as_of=D.replace(hour=23, minute=58), started=D + timedelta(hours=9))
    assert list(brain_score_trail._decision_points(db_session, STOCK, 5)) == ["2039-03-10"]


# ------------------------------------------------ the label, and a stricter daytime check is not hidden
def _mood(db, *, owner=True, now=LATER, **kw):
    return stock_profile_context.context_for(db, STOCK, now=now, owner=owner, **kw)["market_context"]


def _set_mode(db, run_id, mode, reason=None):
    run = db.get(BrainRun, run_id)
    run.banner_mode, run.banner_headline = mode, reason or run_id
    db.flush()


def test_the_mood_says_when_the_night_was_run(db_session, monkeypatch):
    _run(db_session, "FULL")
    assert _mood(db_session)["run_at"] == "2039-03-10T15:50+05:30"

    def boom(*a):
        raise RuntimeError("feed down")

    monkeypatch.setattr(stock_profile_context.market_context, "market_context", boom)
    assert _mood(db_session)["run_at"] == "2039-03-10T15:50+05:30"  # not lost with the extra inputs


@pytest.mark.parametrize("owner", [True, False])
@pytest.mark.parametrize("kind", ["intraday", "why"])
@pytest.mark.parametrize(
    ("night", "day", "warns"),
    [
        ("NORMAL", "DEFENSIVE", True),
        ("NORMAL", "NO_NEW_TRADES", True),
        ("DEFENSIVE", "NO_NEW_TRADES", True),
        ("DEFENSIVE", "DEFENSIVE", False),
        ("NO_NEW_TRADES", "DEFENSIVE", False),
        ("DEFENSIVE", "NORMAL", False),
        ("NORMAL", None, False),
        (None, "DEFENSIVE", True),
    ],
)
def test_a_newer_stricter_daytime_check_is_shown_beside_the_night(db_session, night, day, warns, kind, owner):
    _run(db_session, "FULL")
    _run(db_session, "NEW", kind=kind, as_of=MORNING)
    _set_mode(db_session, "FULL", night)
    _set_mode(db_session, "NEW", day)
    got = _mood(db_session, owner=owner)
    assert (got["run_id"], got["mode"]) == ("FULL", night)
    expected = {"run_id": "NEW", "run_at": "2039-03-11T09:50+05:30", "mode": day, "reason": "NEW"}
    assert got["stricter_daytime_check"] == (expected if warns else None)


def test_only_the_newest_daytime_check_after_the_night_counts(db_session):
    _run(db_session, "BEFORE", kind="intraday", as_of=D - timedelta(hours=1))
    _run(db_session, "FULL")
    assert _mood(db_session)["stricter_daytime_check"] is None  # made before the night
    _run(db_session, "STRICT", kind="intraday", as_of=MORNING)
    assert _mood(db_session)["stricter_daytime_check"]["run_id"] == "STRICT"
    _run(db_session, "CALM", kind="intraday", as_of=MORNING + timedelta(minutes=15))
    _set_mode(db_session, "CALM", "NORMAL")
    assert _mood(db_session)["stricter_daytime_check"] is None  # it has passed, as the page showed before


@pytest.mark.parametrize(
    "other",
    [{"book": "live"}, {"live": False}, {"status": "failed"}, {"status": "running"}],
    ids=["live book", "replay", "failed", "running"],
)
def test_no_other_run_gives_a_daytime_warning(db_session, other):
    _run(db_session, "FULL")
    _run(db_session, "NEW", kind="intraday", as_of=MORNING, **other)
    assert _mood(db_session)["stricter_daytime_check"] is None


def test_a_past_view_or_an_earlier_read_time_has_no_later_warning(db_session):
    _run(db_session, "FULL")
    _run(db_session, "NEW", kind="intraday", as_of=MORNING)
    assert _mood(db_session, known_by=LATER, book="paper")["stricter_daytime_check"] is None
    assert _mood(db_session, now=D + timedelta(hours=1))["stricter_daytime_check"] is None


def test_the_owners_pause_text_stays_private_in_the_daytime_warning(db_session):
    typed = "Owner paused new buys: my broker is moving my account, ring Sam."
    _run(db_session, "FULL")
    _run(db_session, "NEW", kind="intraday", as_of=MORNING)
    _set_mode(db_session, "NEW", "NO_NEW_TRADES", typed)
    assert _mood(db_session, owner=True)["stricter_daytime_check"]["reason"] == typed
    member = _mood(db_session, owner=False)
    assert member["stricter_daytime_check"]["reason"] == public_verdict.PUBLIC_PAUSE_LINE
    assert "Sam" not in str(member)


def test_a_check_made_while_the_night_was_still_running_counts_as_newer(db_session):
    """A run started by the scheduler is stored when it ends, so its `started_at` is late. What counts is the
    time each run was made for."""
    _run(db_session, "FULL", started=D + timedelta(minutes=5))
    _run(db_session, "NEW", kind="why", as_of=D + timedelta(minutes=2), started=D + timedelta(minutes=3))
    assert _mood(db_session)["stricter_daytime_check"]["run_id"] == "NEW"


@pytest.mark.parametrize(("mode", "warns"), [("DEFENSIVE", True), ("NORMAL", False)])
def test_without_any_night_a_strict_daytime_check_is_still_shown(db_session, mode, warns):
    _run(db_session, "NEW", kind="intraday", as_of=MORNING)
    _set_mode(db_session, "NEW", mode)
    got = _mood(db_session)
    assert (got["status"], got["mode"]) == ("no_run", None)
    assert (got["stricter_daytime_check"] is not None) is warns
