"""Post-release contract item 1: rank and held-back counts served on the run endpoints (display only, read only)."""

from __future__ import annotations

from datetime import UTC, datetime

from brain_m18_fixtures import DAY, at, decision, run
from swing_trade_ml.api.v1.endpoints.brain import _run_out
from swing_trade_ml.db.models.brain import BrainDecision
from swing_trade_ml.services import run_summary as rs

RISK = "Good idea, but the risk check said no: "
NOW = datetime(
    2026, 12, 11, 6, 0, tzinfo=UTC
)  # Friday 11:30 IST, market open: the last closed session is Thursday 10 Dec


def _model(db, run_id, symbol, score, word="WAIT", **kw):
    d = decision(db, run_id, symbol, word, confidence=score, **kw)
    d.score_source = "model"
    db.flush()
    return d


def _by_symbol(out):
    return {d["symbol"]: d for d in out["decisions"]}


def test_ties_share_a_place_and_the_rank_is_served(db_session):
    r = run(db_session, "c1-ties", DAY)
    for sym, score in (("TIEA", 0.7), ("TIEB", 0.7), ("TIEC", 0.5)):
        _model(db_session, r.id, sym, score)
    got = _by_symbol(_run_out(db_session, r, now=NOW))
    assert (
        got["TIEA"]["rank_shared"] == 1
        and got["TIEB"]["rank_shared"] == 1
        and got["TIEC"]["rank_shared"] == 3
    )
    assert (
        got["TIEC"]["model_rank"]["of"] == 3 and got["TIEC"]["model_rank"]["rank"] == 3
    )  # the unique order stays


def test_a_non_model_score_has_a_null_rank_not_zero(db_session):
    r = run(db_session, "c1-nonmodel", DAY)
    decision(db_session, r.id, "NOMODEL", "WAIT", confidence=0.6)  # no score_source: not a raw model score
    decision(db_session, r.id, "NOSCORE", "WAIT", confidence=None)
    got = _by_symbol(_run_out(db_session, r, now=NOW))
    for sym in ("NOMODEL", "NOSCORE"):
        assert got[sym]["model_rank"] is None and got[sym]["rank_shared"] is None


def test_idea_counts_use_the_final_word_and_leave_out_research_experiments():
    def idea(word, *, over=None, actionable=True):
        return {
            "kind": "idea",
            "word": word,
            "overruled_word": over,
            "recommendation": {"actionable": actionable},
        }

    out = [
        idea("TRADE"),
        idea("TRADE", actionable=False),  # a research experiment: not a buy
        idea("TRADE", over="AVOID"),  # the owner's overrule wins
        idea("WATCH"),
        idea("WAIT"),
        {"kind": "holding", "word": "HOLD", "recommendation": {}},
    ]
    assert rs.idea_counts(out) == {"TRADE": 1, "WATCH": 1, "WAIT": 1, "AVOID": 1}
    assert rs.idea_counts([]) == {"TRADE": 0, "WATCH": 0, "WAIT": 0, "AVOID": 0}


def test_held_back_counts_limit_blocked_ideas_and_not_an_overrule():
    def held(reason, over=None):
        return {
            "kind": "idea",
            "downgraded_from": "TRADE",
            "overruled_word": over,
            "downgrade_reason": RISK + reason,
            "why_not": [{"kind": "risk_no_room"}],
        }

    out = [
        held("not enough free cash."),
        held("not enough free cash."),
        held("too many open positions."),
        held("not enough free cash.", over="AVOID"),  # an overrule is a judgement, never a limit
        {"kind": "idea", "downgraded_from": "TRADE", "why_not": [{"kind": "below_buy_level"}]},
    ]
    got = rs.held_back(out)
    assert got == {"total": 3, "top_reason": {"text": "not enough free cash", "count": 2}}
    assert rs.held_back([]) == {"total": 0, "top_reason": None}
    assert (
        rs.without_score_percent("the model scores this stock 72% here")
        == "the model scores this stock 72 here"
    )


def test_a_run_endpoint_serves_the_new_fields_for_owner_and_member(db_session):
    r = run(db_session, "c1-api", DAY)
    d = _model(db_session, r.id, "HELDBK", 0.8, word="WATCH")
    d.downgraded_from = "TRADE"
    d.downgrade_reason = RISK + "not enough free cash."
    d.reasons = [RISK + "not enough free cash."]
    db_session.flush()
    owner = _run_out(db_session, r, owner=True, now=NOW)
    member = _run_out(db_session, r, owner=False, now=NOW)
    for out in (owner, member):
        assert set(out["idea_counts"]) == {"TRADE", "WATCH", "WAIT", "AVOID"}
        assert out["idea_counts"]["WATCH"] == 1
        assert isinstance(out["run_age_sessions"], int)
    # V3-E-06: the rank comes from the Brain's score, which is the owner's only
    assert _by_symbol(owner)["HELDBK"]["model_rank"] == {"rank": 1, "of": 1, "above_buy_level": 1}
    assert _by_symbol(member)["HELDBK"]["model_rank"] is None
    assert owner["held_back"] == {"total": 1, "top_reason": {"text": "not enough free cash", "count": 1}}
    # the account's own limits are the owner's: a member gets null (unknown), never a 0 and never the reason text
    assert member["held_back"] is None


def test_run_age_counts_completed_sessions_and_never_goes_below_zero():
    thursday = at(DAY.replace(year=2026, month=12, day=10), 15, 50)
    assert rs.run_age_sessions(thursday, NOW) == 0  # the last closed session is Thursday itself
    assert rs.run_age_sessions(at(DAY.replace(year=2026, month=12, day=7), 15, 50), NOW) == 3  # Mon -> Thu
    assert rs.run_age_sessions(None, NOW) is None


def test_reading_a_run_changes_nothing_stored(db_session):
    r = run(db_session, "c1-ro", DAY)
    _model(db_session, r.id, "READONLY", 0.7)
    before = [
        (d.word, d.confidence, list(d.reasons))
        for d in db_session.query(BrainDecision).filter_by(run_id=r.id)
    ]
    _run_out(db_session, r, now=NOW)
    db_session.expire_all()
    after = [
        (d.word, d.confidence, list(d.reasons))
        for d in db_session.query(BrainDecision).filter_by(run_id=r.id)
    ]
    assert after == before
