"""V3-D-03 slice 3b: the stock page reads the same night as the idea screens and trading: market mood, sector
rank, the reason for a missing score, and the days of the score line that the score ledger does not have.

Fictional data on days in 2039, newer than anything else in the test database.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.services import brain_runs, brain_score_trail, no_score_reason, stock_profile_context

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
