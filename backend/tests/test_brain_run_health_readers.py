"""V3-D-03 slice 3a: the daily check, the weekly check, the interrupted-night label, the coverage report, the
digest and the "why" check all read the same night: the newest finished live nightly run of the practice book.

Fictional data on days in 2039, newer than anything else in the test database.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from swing_trade_ml.brain import validation
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.services import (
    brain_daily_check,
    brain_runs,
    brain_weekly_health,
    nightly_interrupted,
    ops_digest,
    scoring_coverage,
)

IST = ZoneInfo("Asia/Kolkata")
D = datetime(2039, 3, 10, 15, 50, tzinfo=IST)  # a Thursday
NEXT = D + timedelta(days=1)


def _run(
    db,
    run_id,
    *,
    kind="nightly",
    live=True,
    book="paper",
    as_of=D,
    started=None,
    words=("WATCH",),
    request=None,
):
    started = started or as_of
    db.add(
        BrainRun(
            id=run_id,
            kind=kind,
            live=live,
            status="done",
            book=book,
            as_of=as_of,
            started_at=started,
            finished_at=started + timedelta(minutes=5),
            banner_mode=run_id,
            modules={},
            trace=[],
            quality={},
            context={},
            request=request,
        )
    )
    db.flush()
    for i, word in enumerate(words):
        db.add(BrainDecision(run_id=run_id, symbol=f"ZZ{i}", kind="idea", word=word, reasons=["x"]))
    db.flush()


OTHERS = {
    "a night of the live book": lambda db: _run(db, "NEW", book="live", as_of=NEXT),
    "a replay made the next morning": lambda db: _run(
        db, "NEW", live=False, as_of=D.replace(hour=23, minute=59), started=D + timedelta(hours=18)
    ),
    "a why question the next morning": lambda db: _run(
        db, "NEW", kind="why", as_of=D + timedelta(hours=18), words=("TRADE",)
    ),
    "a daytime holdings check": lambda db: _run(
        db, "NEW", kind="intraday", as_of=D + timedelta(hours=18), words=()
    ),
}

READERS = {
    "daily check": lambda db, tmp: brain_daily_check.compute(db, NEXT, backup_dir=tmp)["run"]["run_id"],
    "weekly banner": lambda db, tmp: (
        brain_weekly_health.check_banner(db)["detail"].removeprefix("Banner is ").rstrip(".")
    ),
    "coverage": lambda db, tmp: scoring_coverage._brain_nightly(db)["run_id"],
    "digest": lambda db, tmp: ops_digest._brain_section(db, NEXT.date())["latest_run"]["id"],
    "why check": lambda db, tmp: validation.stored_why_integrity(db, book="paper")[0].id,
}


@pytest.mark.parametrize("reader", READERS)
@pytest.mark.parametrize("other", OTHERS)
def test_no_other_run_takes_the_place_of_the_night(db_session, tmp_path, other, reader):
    _run(db_session, "FULL")
    OTHERS[other](db_session)
    assert READERS[reader](db_session, str(tmp_path)) == "FULL"


@pytest.mark.parametrize("other", OTHERS)
def test_the_checks_that_name_a_day_name_the_day_of_the_night(db_session, other):
    _run(db_session, "FULL")
    OTHERS[other](db_session)
    assert "10 Mar" in brain_weekly_health.check_modules_ran(db_session)["detail"]
    assert nightly_interrupted.finished_day(db_session) == D.date()


def test_the_score_check_looks_at_the_scores_of_the_night(db_session, monkeypatch):
    from swing_trade_ml.services.identity import intelligence_reads

    asked = []
    monkeypatch.setattr(
        intelligence_reads, "decided_horizons_for_run", lambda db, run_id: asked.append(run_id) or {}
    )
    _run(db_session, "FULL")
    _run(db_session, "NEW", book="live", as_of=NEXT)
    brain_daily_check.check_score_consistency(db_session, NEXT)
    assert asked == ["FULL"]


def test_a_night_that_ends_after_midnight_belongs_to_the_day_it_was_made_for(db_session):
    """Otherwise it would hide that the NEXT day's run was cut off."""
    _run(db_session, "FULL", as_of=D.replace(hour=23, minute=58))
    assert db_session.get(BrainRun, "FULL").finished_at.astimezone(IST).date() == NEXT.date()
    assert nightly_interrupted.finished_day(db_session) == D.date()


@pytest.mark.parametrize(
    "extra",
    [
        {"as_of": D - timedelta(hours=2)},  # an earlier run of the same day
        {"as_of": D - timedelta(hours=20), "book": "live"},  # the other book
    ],
    ids=["same day", "live book"],
)
def test_flips_are_counted_from_the_night_before(db_session, extra):
    _run(db_session, "PREV", as_of=D - timedelta(days=1))
    _run(db_session, "EXTRA", **extra)
    _run(db_session, "FULL")
    flips = brain_daily_check.decision_flips(db_session, db_session.get(BrainRun, "FULL"))
    assert flips["since_run"] == "PREV"


# ------------------------------------------------------------ the digest's other lines
NOT_TODAY = "The brain's latest finished run is not from today."


def test_the_digest_still_lists_every_run_of_the_day(db_session):
    _run(db_session, "FULL")
    _run(db_session, "WHY", kind="why", as_of=NEXT.replace(hour=10))
    _run(db_session, "DAYTIME", kind="intraday", as_of=NEXT.replace(hour=11), words=())
    brain = ops_digest._brain_section(db_session, NEXT.date())
    assert [r["kind"] for r in brain["runs_today"]] == ["why", "intraday"]
    assert brain["latest_run"]["is_today"] is False


@pytest.mark.parametrize("daytime_run", [True, False])
def test_the_not_from_today_warning_comes_exactly_when_it_did_before(db_session, daytime_run):
    """Before 15:50 last night's ideas are the right ones to show. A finished run today, of any kind, proves
    that the brain works, so showing last night's ideas must not start a warning every morning."""
    _run(db_session, "FULL")
    if daytime_run:
        _run(db_session, "DAYTIME", kind="intraday", as_of=NEXT.replace(hour=11), words=())
    digest = ops_digest.build_digest(db_session, NEXT.replace(hour=12))
    assert (NOT_TODAY in digest["needs_attention"]) is (not daytime_run)


def test_the_digest_still_shows_a_newer_daytime_market_state_and_holdings(db_session):
    """The ideas are the night's; a later daytime check keeps its own entry, so its warning is not lost."""
    _run(db_session, "FULL")
    assert ops_digest._brain_section(db_session, NEXT.date())["newer_daytime_run"] is None
    _run(db_session, "EARLIER", kind="intraday", as_of=D - timedelta(hours=2), words=())
    assert ops_digest._brain_section(db_session, NEXT.date())["newer_daytime_run"] is None
    _run(db_session, "DAYTIME", kind="intraday", as_of=NEXT.replace(hour=11), words=())
    db_session.add(BrainDecision(run_id="DAYTIME", symbol="ZZ0", kind="holding", word="EXIT", reasons=["x"]))
    db_session.flush()
    _run(db_session, "LIVEBOOK", kind="intraday", book="live", as_of=NEXT.replace(hour=12), words=())
    brain = ops_digest._brain_section(db_session, NEXT.date())
    assert brain["latest_run"]["id"] == "FULL"
    assert brain["newer_daytime_run"] == {
        "id": "DAYTIME",
        "kind": "intraday",
        "as_of": "2039-03-11T11:50+05:30",
        "market_banner": {"mode": "DAYTIME", "headline": None},
        "holdings_by_word": {"EXIT": 1},
    }


def test_without_any_night_an_old_daytime_run_still_warns(db_session):
    _run(db_session, "DAYTIME", kind="intraday", as_of=D, words=())
    digest = ops_digest.build_digest(db_session, NEXT.replace(hour=12))
    assert digest["brain"]["latest_run"] is None
    assert digest["brain"]["newer_daytime_run"]["id"] == "DAYTIME"
    assert NOT_TODAY in digest["needs_attention"]


@pytest.mark.parametrize("reader", ["daily check", "weekly banner", "coverage", "digest"])
def test_the_reports_follow_the_account_kind_the_app_runs_with(db_session, tmp_path, monkeypatch, reader):
    """Only the setting is changed inside this test; nothing is traded."""
    _run(db_session, "FULL")
    _run(db_session, "OTHERBOOK", book="live", as_of=NEXT)
    monkeypatch.setattr(ops_digest.settings, "TRADING_MODE", "live")
    assert READERS[reader](db_session, tmp_path) == "OTHERBOOK"


def test_the_cut_off_label_of_the_checks_uses_the_night_of_its_own_book(db_session, monkeypatch):
    """A finished night of the other book does not hide that this book's night was cut off."""
    from swing_trade_ml.brain import service

    _run(db_session, "FULL")
    _run(db_session, "OTHERBOOK", book="live", as_of=NEXT)
    asked = []
    monkeypatch.setattr(
        nightly_interrupted,
        "current",
        lambda expected, *, finished_day=None, now=None: asked.append(finished_day),
    )
    brain_weekly_health._health_checks(service, db_session, NEXT.date(), NEXT)
    assert asked == [D.date()]


def test_the_why_check_still_works_the_morning_after_a_replay(db_session):
    """It used to pick the replay and compare nothing."""
    _run(db_session, "FULL")
    _run(db_session, "WHY", kind="why", as_of=D + timedelta(minutes=30), words=("TRADE",))
    OTHERS["a replay made the next morning"](db_session)
    run, found = validation.stored_why_integrity(db_session, book="paper")
    assert run.id == brain_runs.newest(db_session, "paper").id == "FULL"
    assert [r.symbol for r in found] == ["ZZ0"]


# --- Codex audit, 31 Dec 2026 (X3, X4, P7) ---
ONE_STOCK = {"symbols": ["ZZPROBE"], "as_of": None}
NO_RUN_HERE = "The brain has no finished run in the paper account."


def test_a_night_of_one_stock_does_not_hide_a_missing_full_night(db_session, monkeypatch):
    """X3: the full night was cut off, then a nightly run for one stock finished."""
    from swing_trade_ml.brain import service

    _run(db_session, "FULL")
    _run(db_session, "ONE", as_of=NEXT, request=ONE_STOCK)
    asked = []
    monkeypatch.setattr(
        nightly_interrupted,
        "current",
        lambda expected, *, finished_day=None, now=None: asked.append(finished_day),
    )
    night = brain_weekly_health._health_checks(service, db_session, NEXT.date(), NEXT)[0]
    assert night["ok"] is False
    assert "expected" in night["detail"]
    assert asked == [D.date()]
    assert nightly_interrupted.finished_day(db_session) == D.date()  # Admin > Jobs and the digest


def test_a_full_night_stays_healthy_when_a_night_of_one_stock_follows(db_session):
    from swing_trade_ml.brain import service

    _run(db_session, "FULL")
    _run(db_session, "ONE", as_of=D + timedelta(hours=2), request=ONE_STOCK)
    assert brain_weekly_health._health_checks(service, db_session, D.date(), D)[0]["ok"] is True
    assert nightly_interrupted.finished_day(db_session) == D.date()


@pytest.mark.parametrize("kind", ["nightly", "intraday"])
def test_a_run_of_the_other_book_today_does_not_hide_the_warning(db_session, kind):
    """P7: the paper book last ran yesterday; only the live book ran today."""
    _run(db_session, "FULL")
    _run(db_session, "OTHERBOOK", kind=kind, book="live", as_of=NEXT.replace(hour=11))
    digest = ops_digest.build_digest(db_session, NEXT.replace(hour=12))
    assert digest["brain"]["finished_run_today"] is False
    assert [r["kind"] for r in digest["brain"]["runs_today"]] == [kind]  # still listed
    assert NOT_TODAY in digest["needs_attention"]


@pytest.mark.parametrize("day", [D, NEXT.replace(hour=11)])
def test_runs_of_only_the_other_book_give_their_own_warning(db_session, day):
    """X4: the paper book has no finished run at all, whenever the other book ran."""
    _run(db_session, "OTHERBOOK", book="live", as_of=day)
    attention = ops_digest.build_digest(db_session, NEXT.replace(hour=12))["needs_attention"]
    assert NO_RUN_HERE in attention
    assert NOT_TODAY not in attention


def test_a_replay_or_a_failed_run_of_the_other_book_starts_no_warning(db_session):
    _run(db_session, "REPLAY", book="live", live=False, as_of=D)
    attention = ops_digest.build_digest(db_session, NEXT.replace(hour=12))["needs_attention"]
    assert NO_RUN_HERE not in attention


def test_no_book_warning_when_this_book_has_run_or_the_market_is_closed(db_session):
    _run(db_session, "OTHERBOOK", book="live", as_of=D)
    saturday = (D + timedelta(days=2)).replace(hour=12)
    assert NO_RUN_HERE not in ops_digest.build_digest(db_session, saturday)["needs_attention"]
    _run(db_session, "DAYTIME", kind="intraday", as_of=NEXT.replace(hour=11), words=())
    assert NO_RUN_HERE not in ops_digest.build_digest(db_session, NEXT.replace(hour=12))["needs_attention"]
