# ruff: noqa: E501 (one line per place reads best)
"""V3-D-03 slice 1: which Brain run each reader takes today, and how each one ranks ideas.

This file records behaviour; it does not say the behaviour is right. Where readers disagree, the disagreement is
written down in DIFFERENT, so a later slice that aligns a reader has to change that line, and the change is visible
in its review. PLACES lists every place that picks a run or ranks ideas, with what will happen to it.

Fictional data on a day in 2039, newer than anything else in the test database.
"""

from __future__ import annotations

import importlib
from collections import Counter
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from swing_trade_ml.brain import horizon_outcomes, market_mode_history, service, trial_journal, validation
from swing_trade_ml.brain.modules.m09_learn import scoring
from swing_trade_ml.db.models.brain import BrainDecision, BrainHorizonDecision, BrainRun
from swing_trade_ml.services import (
    beginner_views,
    brain_changes,
    brain_daily_check,
    brain_score_trail,
    brain_weekly_health,
    idea_report,
    no_score_reason,
    position_evidence,
    risk,
    run_summary,
    shadow_test,
    stock_profile_context,
    what_would_change,
)
from swing_trade_ml.services.brain_golive import approvals
from swing_trade_ml.services.brain_observatory import queries, score_bands, spot_check
from swing_trade_ml.strategies import brain as brain_strategy

IST = ZoneInfo("Asia/Kolkata")
D = datetime(2039, 3, 10, 15, 50, tzinfo=IST)  # a Thursday
DAY = D.date()
STOCK, OTHER = "ZZPROBE", "ZZOTHER"

# ------------------------------------------------------------------------------------------- the list of places
TRADING = "trading: keeps its own copy, compared by a test"
MOVE_SAME = "moves in slice 2, no figure may change"
MOVED = "moved in slice 3a: takes the shared answer"
MOVE_DIFF = "moves in slice 3b or 4a, after the owner has seen the changed figures"

#: "module:function" -> what happens to it. Anything else is the reason why the place keeps its own rule.
PLACES: dict[str, str] = {
    "strategies.brain:todays_run": TRADING,
    "services.risk:brain_banner": TRADING,
    "services.brain_golive.approvals:_latest_decision": TRADING,
    "services.beginner_views:latest_nightly": MOVE_SAME,
    "services.brain_changes:latest_live_nightly": MOVE_SAME,
    "services.brain_changes:previous_live_nightly": MOVE_SAME,
    "services.idea_report:load_observations": MOVE_SAME,
    "services.brain_daily_check:decision_flips": MOVED,
    "services.brain_daily_check:check_score_consistency": MOVED,
    "services.brain_daily_check:compute": MOVED,
    "services.brain_weekly_health:check_banner": MOVED,
    "services.brain_weekly_health:check_modules_ran": MOVED,
    "services.nightly_interrupted:finished_day": MOVED,
    "services.scoring_coverage:_brain_nightly": MOVED,
    "services.ops_digest:_brain_section": MOVED,
    "brain.validation:latest_nightly": "for check_why_integrity only, which also checks a replayed day",
    "services.stock_profile_context:_latest_run": MOVE_DIFF,
    "services.no_score_reason:_is_latest_live_run": MOVE_DIFF,
    "services.brain_score_trail:_decision_points": MOVE_DIFF,
    "services.brain_changes:_ranks": MOVE_DIFF,
    "services.what_would_change:model_ranks": MOVE_DIFF,
    "services.run_summary:rank_fields": MOVE_DIFF,
    "services.shadow_test:rank_ideas": MOVE_DIFF,
    "brain.service:latest_run": "frozen file; its readers move away from it",
    "brain.service:health": "frozen file; reports the newest run of any kind on purpose",
    "brain.service:list_runs": "lists every run",
    "brain.service:_link_retry": "creates runs: looks for the failed run it replaces",
    "brain.service:_supersede_earlier": "creates runs: marks the replaced ones",
    "brain.service:_todays_overrules": "creates runs: the owner's overrules on replaced runs still count",
    "brain.queue:request_run": "the job queue itself",
    "brain.queue:process_next": "the job queue itself",
    "brain.alerts.service:_previous": "the run before this one, replaced runs included",
    "brain.data_manifest:_corrections_since_previous_run": "the run before this one, replaced runs included",
    "services.brain_golive.pause_rules:_nightly_statuses": "must see failed runs",
    "services.run_health:database_evidence": "must see failed runs",
    "api.v1.endpoints.brain:_recent_why_run": "looks for 'why' runs",
    "brain.validation:stored_why_integrity": MOVED,
    "services.position_evidence:_entry_decision": "the night before a purchase, limited by the entry time",
    "services.brain_observatory.queries:runs_between": "shows every run",
    "services.brain_observatory.queries:runs_on": "shows every run",
    "services.brain_observatory.queries:nightly_runs_on": "shows every nightly run",
    "services.brain_observatory.queries:stored_grade_rows": "evidence by day; reads replays on request",
    "services.brain_observatory.queries:nightly_sessions": "evidence by day; reads replays on request",
    "services.brain_observatory.score_bands:_live_rows": "evidence by day",
    "services.brain_observatory.spot_check:pick": "evidence by day",
    "services.brain_golive.idea_watch:recent_counts": "counts days, not runs",
    "services.shadow_test:_load_ideas": "evidence by day",
    "brain.trial_journal:load_sessions": "evidence by day; reads replays on request",
    "brain.scoreboard:collect_s2": "evidence by day; reads replays on request",
    "brain.market_mode_history:mode_history": "evidence by day; skips runs without a market mode",
    "brain.horizon_outcomes:_records": "grades every standing run",
    "brain.modules.m09_learn.scoring:score_pending": "frozen file; grades every standing run",
    "services.identity.intelligence_reads:brain_assessments": "belongs to V3-E-05",
    "services.groww.recommendation:_latest_idea": "belongs to V3-E-05",
    "services.groww.recommendation:find_many": "belongs to V3-E-05",
    "brain.trial_journal:picks_for": "a pick list needs a strict order: score, then name",
    "brain.scoreboard:rank_days": "a pick list needs a strict order: score, then name",
    "services.scan_rank_writer:competition_ranks": "ranks the daily scan, not Brain ideas",
}


@pytest.mark.parametrize("place", sorted(PLACES))
def test_every_listed_place_still_exists(place):
    module, name = place.split(":")
    assert callable(getattr(importlib.import_module(f"swing_trade_ml.{module}"), name))
    assert PLACES[place].strip()


# ------------------------------------------------------------------------------------------------ which run counts
def _run(
    db, run_id, *, kind="nightly", live=True, status="done", book="paper", as_of=D, started=None,
    symbols=None, score=0.6, stocks=(STOCK, OTHER), mode=None,
):  # fmt: skip
    started = started or as_of
    ended = status in ("done", "superseded", "failed")
    db.add(
        BrainRun(
            id=run_id, kind=kind, live=live, status=status, book=book, as_of=as_of, started_at=started,
            finished_at=started + timedelta(minutes=5) if ended else None, banner_mode=mode or run_id,
            modules={}, trace=[], quality={}, context={}, request={"symbols": symbols, "as_of": None},
        )
    )  # fmt: skip
    db.flush()
    if status in ("done", "superseded"):
        for symbol in stocks:
            db.add(BrainDecision(run_id=run_id, symbol=symbol, kind="idea", word="WATCH", confidence=score, score_source="model", reasons=[]))  # fmt: skip
        db.flush()


def _id(run):
    return None if run is None else run.id


def _answers(db) -> dict:
    now = D + timedelta(days=3)
    decision = approvals._latest_decision(db, SimpleNamespace(decision_day=DAY, symbol=STOCK), "paper")
    runs = db.query(BrainRun).filter(BrainRun.as_of >= D - timedelta(days=9)).all()
    bought = SimpleNamespace(entry_at=D + timedelta(hours=20), mode="paper")
    trail = brain_score_trail._decision_points(db, STOCK, 5)
    return {
        "trading: todays_run": _id(brain_strategy.todays_run(db, DAY, "paper")),
        "trading: brain_banner": risk.brain_banner(db, "paper"),
        "trading: approvals": decision.run_id if decision else None,
        "beginner_views": _id(beginner_views.latest_nightly(db)),
        "brain_changes": _id(brain_changes.latest_live_nightly(db, "paper")),
        "service.latest_run nightly": _id(service.latest_run(db, "nightly")),
        "service.latest_run any kind": _id(service.latest_run(db)),
        "validation": _id(validation.stored_why_integrity(db, book="paper")[0]),
        "weekly banner": brain_weekly_health.check_banner(db)["detail"].removeprefix("Banner is ").rstrip("."),
        "no_score_reason": ",".join(r.id for r in runs if no_score_reason._is_latest_live_run(db, r)) or None,
        "profile owner": _id(stock_profile_context._latest_run(db, now, owner=True)),
        "profile member": _id(stock_profile_context._latest_run(db, now, owner=False)),
        "score trail": {day: point[0] for day, point in trail.items()},
        "position_evidence": position_evidence._entry_decision(db, bought, STOCK, None).get("score"),
    }  # fmt: skip


def _later(**kw):
    return D + timedelta(**kw)


def _rerun(db):
    db.get(BrainRun, "FULL").status = "superseded"
    _run(db, "NEW", as_of=_later(hours=2))


SITUATIONS = {
    "one night": lambda db: None,
    "a second full night replaces the first": _rerun,
    "a replay of the day, made the next morning": lambda db: _run(db, "NEW", live=False, as_of=D.replace(hour=23, minute=59), started=_later(hours=18)),
    "a night of the live book": lambda db: _run(db, "NEW", book="live", as_of=_later(hours=1)),
    "the newest run is queued": lambda db: _run(db, "NEW", status="queued", as_of=_later(hours=1)),
    "the newest run is running": lambda db: _run(db, "NEW", status="running", as_of=_later(hours=1)),
    "the newest run failed": lambda db: _run(db, "NEW", status="failed", as_of=_later(hours=1)),
    "a why question the next morning": lambda db: _run(db, "NEW", kind="why", as_of=_later(hours=18), symbols=[STOCK], stocks=(STOCK,), score=0.1),
    "a daytime holdings check the next day": lambda db: _run(db, "NEW", kind="intraday", as_of=_later(hours=18), stocks=()),
    "a night for one named stock": lambda db: _run(db, "NEW", as_of=_later(hours=1), symbols=[STOCK], stocks=(STOCK,), score=0.1),
}  # fmt: skip

EVERY_READER_BUT_TRAIL = {
    "trading: todays_run", "trading: brain_banner", "trading: approvals", "beginner_views", "brain_changes",
    "service.latest_run nightly", "service.latest_run any kind", "validation", "weekly banner",
    "no_score_reason", "profile owner", "profile member",
}  # fmt: skip

#: situation -> the readers that take the NEW run. Every other reader takes FULL.
DIFFERENT: dict[str, set[str]] = {
    "one night": set(),
    "a second full night replaces the first": EVERY_READER_BUT_TRAIL,
    "a replay of the day, made the next morning": set(),
    "a night of the live book": {
        "service.latest_run nightly", "service.latest_run any kind", "no_score_reason", "profile owner",
    },
    "the newest run is queued": {"no_score_reason"},
    "the newest run is running": {"no_score_reason"},
    "the newest run failed": {"no_score_reason"},
    "a why question the next morning": {"service.latest_run any kind", "no_score_reason", "profile owner", "profile member"},
    "a daytime holdings check the next day": {"service.latest_run any kind", "no_score_reason", "profile owner", "profile member"},
    "a night for one named stock": EVERY_READER_BUT_TRAIL,
}  # fmt: skip

TRAIL = {
    "a second full night replaces the first": {"2039-03-10": "NEW"},
    "a night of the live book": {"2039-03-10": "NEW"},
    "a why question the next morning": {"2039-03-11": "NEW", "2039-03-10": "FULL"},
    "a night for one named stock": {"2039-03-10": "NEW"},
}


@pytest.mark.parametrize("situation", SITUATIONS)
def test_which_run_each_reader_takes(db_session, situation):
    _run(db_session, "FULL")
    SITUATIONS[situation](db_session)
    expected = {r: "NEW" if r in DIFFERENT[situation] else "FULL" for r in EVERY_READER_BUT_TRAIL}
    expected["score trail"] = TRAIL.get(situation, {"2039-03-10": "FULL"})
    expected["position_evidence"] = 0.1 if situation == "a night for one named stock" else 0.6
    assert _answers(db_session) == expected


def test_a_run_that_crosses_midnight_belongs_to_the_day_it_was_made_for(db_session):
    """Only the score trail uses the day the run was started or stored; the others use `as_of`."""
    _run(db_session, "FULL", as_of=D.replace(hour=23, minute=58), started=_later(hours=8, minutes=15))
    assert brain_strategy.todays_run(db_session, DAY, "paper").id == "FULL"
    assert brain_strategy.todays_run(db_session, DAY + timedelta(days=1), "paper") is None
    assert idea_report.load_observations(db_session, DAY, DAY, "paper")[1] == [DAY]
    assert list(brain_score_trail._decision_points(db_session, STOCK, 5)) == ["2039-03-11"]


def test_the_night_to_compare_with(db_session):
    """An earlier run of the same day is never the night before."""
    _run(db_session, "PREV", as_of=D - timedelta(days=1))
    _run(db_session, "SAMEDAY", as_of=D - timedelta(hours=2))
    _run(db_session, "FULL")
    run = db_session.get(BrainRun, "FULL")
    assert brain_changes.previous_live_nightly(db_session, run).id == "PREV"
    assert brain_daily_check.decision_flips(db_session, run)["since_run"] == "PREV"


def test_the_night_to_compare_with_in_the_other_book(db_session):
    _run(db_session, "PREV", as_of=D - timedelta(days=1, hours=1))
    _run(db_session, "PREVLIVE", book="live", as_of=D - timedelta(days=1))
    _run(db_session, "FULL")
    run = db_session.get(BrainRun, "FULL")
    assert brain_changes.previous_live_nightly(db_session, run).id == "PREV"
    assert brain_daily_check.decision_flips(db_session, run)["since_run"] == "PREV"


def test_day_by_day_evidence_when_a_full_and_a_named_night_both_stand(db_session):
    """A run for named stocks does not replace the full night. Readers that keep one run per day then lose the
    full night; readers that take every standing run count the named stock twice."""
    _run(db_session, "FULL", mode="NORMAL")
    _run(
        db_session,
        "NEW",
        as_of=_later(hours=1),
        symbols=[STOCK],
        stocks=(STOCK,),
        score=0.1,
        mode="DEFENSIVE",
    )
    for run_id in ("FULL", "NEW"):
        db_session.add(BrainHorizonDecision(run_id=run_id, symbol=STOCK, horizon_days=5, prediction_id=f"{run_id}:5", state="decided", state_reason="x", word="WATCH", score=0.7, policy_code="p", target_pct=0.02, stop_pct=0.04))  # fmt: skip
    db_session.flush()

    # one run per day: the named one
    obs, days = idea_report.load_observations(db_session, DAY, DAY, "paper")
    assert ([o.symbol for o in obs], days) == ([STOCK], [DAY])
    for sessions in (
        trial_journal.load_sessions(db_session, DAY, DAY, trading_days_only=False),
        queries.nightly_sessions(db_session, DAY, DAY, live=True, book="paper"),
    ):
        assert [[i.symbol for i in s.ideas] for s in sessions] == [[STOCK]]
    assert market_mode_history.mode_history(db_session)[DAY] == "DEFENSIVE"

    # every standing run: the named stock twice
    both = Counter({STOCK: 2, OTHER: 1})
    followed = [i for i in shadow_test._load_ideas(db_session) if i.day == DAY]
    assert Counter(i.symbol for i in followed) == both
    assert sorted(i.rank for i in followed if i.symbol == STOCK) == [
        1,
        1,
    ]  # first of one, and shared first of two
    assert Counter(d.symbol for d, _ in spot_check.pick(db_session, DAY, DAY, n=10)) == both
    assert len(score_bands._live_rows(db_session, DAY, DAY, "paper")) == 3
    assert Counter(d.symbol for d, as_of in scoring.pending_ideas(db_session) if as_of >= D) == both
    assert [r.run_id for r, _ in horizon_outcomes._records(db_session, BrainRun.as_of >= D)] == [
        "FULL",
        "NEW",
    ]


def test_a_replaced_night_is_left_out_of_day_by_day_evidence(db_session):
    _run(db_session, "FULL")
    _rerun(db_session)
    assert Counter(i.symbol for i in shadow_test._load_ideas(db_session) if i.day == DAY) == Counter(
        {STOCK: 1, OTHER: 1}
    )
    assert len(score_bands._live_rows(db_session, DAY, DAY, "paper")) == 2


# ----------------------------------------------------------------------------------------------- how ideas are ranked
def _idea(symbol, score, source="model", kind="idea"):
    return SimpleNamespace(
        id=symbol, symbol=symbol, kind=kind, confidence=score, score_source=source, reasons=[]
    )


MIXED = [
    _idea("A", 0.80), _idea("B", 0.70), _idea("C", 0.70), _idea("F", 0.60),
    _idea("D", 0.75, "combined"), _idea("E", 0.90, None), _idea("G", None, None),
]  # fmt: skip


def test_how_each_server_ranking_places_the_same_ideas():
    """Equal scores (B, C), another kind of score (D), a number with no recorded source (E), no score (G)."""
    model = what_would_change.model_ranks(MIXED)
    assert {k: (r.position, r.scored) for k, r in model.items()} == {
        "A": (1, 4),
        "B": (2, 4),
        "C": (3, 4),
        "F": (4, 4),
    }
    shared = run_summary.rank_fields(MIXED, model)
    assert {k: r["rank_shared"] for k, r in shared.items()} == {"A": 1, "B": 2, "C": 2, "F": 4}
    assert brain_changes._ranks(MIXED) == {
        "A": (1, 4, "model"), "B": (2, 4, "model"), "C": (2, 4, "model"), "F": (4, 4, "model"),
        "D": (1, 1, "combined"), "E": (1, 1, None),
    }  # fmt: skip
    followed = shadow_test.rank_ideas([(i.id, i.confidence) for i in MIXED if i.confidence is not None])
    assert followed == {"E": 1, "A": 2, "D": 3, "B": 4, "C": 4, "F": 6}


def test_no_server_ranking_depends_on_the_order_of_the_list():
    back = MIXED[::-1]
    assert what_would_change.model_ranks(back) == what_would_change.model_ranks(MIXED)
    assert brain_changes._ranks(back) == brain_changes._ranks(MIXED)
    pairs = [(i.id, i.confidence) for i in MIXED if i.confidence is not None]
    assert shadow_test.rank_ideas(pairs[::-1]) == shadow_test.rank_ideas(pairs)


def test_a_score_of_zero_is_ranked_and_a_holding_is_not():
    rows = [_idea("A", 0.5), _idea("Z", 0.0), _idea("H", 0.9, kind="holding")]
    assert {k: r.position for k, r in what_would_change.model_ranks(rows).items()} == {"A": 1, "Z": 2}
