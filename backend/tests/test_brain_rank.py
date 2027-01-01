"""V3-D-03 slice 4a: one ranking of a run's ideas, and every idea an API sends carries it."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from brain_m18_fixtures import DAY, decision, run
from swing_trade_ml.api.v1.endpoints import brain as brain_api
from swing_trade_ml.api.v1.endpoints import brain_observatory
from swing_trade_ml.core.config import settings
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.services import (
    beginner_views,
    brain_changes,
    brain_rank,
    idea_report,
    screen_digest,
    shadow_test,
    what_would_change,
)

NOW = datetime(2026, 12, 11, 6, 0, tzinfo=UTC)


def _idea(symbol, score, source="model", kind="idea"):
    return SimpleNamespace(
        id=symbol, symbol=symbol, kind=kind, confidence=score, score_source=source, reasons=[]
    )


def _places(ideas):
    return {k: (r.place, r.out_of, r.shared) for k, r in brain_rank.ranks(ideas).items()}


# ---------- the function
def test_equal_scores_share_a_place_and_the_next_place_is_skipped():
    ideas = [_idea("A", 0.8), _idea("B", 0.7), _idea("C", 0.7), _idea("F", 0.6)]
    assert _places(ideas) == {"A": (1, 4, False), "B": (2, 4, True), "C": (2, 4, True), "F": (4, 4, False)}


def test_equal_scores_at_the_first_and_the_last_place():
    ideas = [_idea("A", 0.8), _idea("B", 0.8), _idea("C", 0.5), _idea("D", 0.5)]
    assert _places(ideas) == {"A": (1, 4, True), "B": (1, 4, True), "C": (3, 4, True), "D": (3, 4, True)}


def test_two_kinds_of_score_are_ranked_apart():
    found = brain_rank.ranks([_idea("A", 0.6), _idea("B", 0.5), _idea("D", 0.9, "combined")])
    assert found["A"].as_dict() == {"place": 1, "out_of": 2, "shared": False, "score_source": "model"}
    assert found["B"].place == 2
    assert found["D"].as_dict() == {"place": 1, "out_of": 1, "shared": False, "score_source": "combined"}


@pytest.mark.parametrize(
    "row", [_idea("X", 0.99, None), _idea("X", 0.99, ""), _idea("X", None), _idea("X", 0.99, kind="holding")]
)
def test_no_source_no_score_and_holdings_get_no_rank_and_do_not_count(row):
    assert _places([row, _idea("A", 0.5)]) == {"A": (1, 1, False)}


def test_a_score_of_zero_is_ranked_and_an_empty_run_is_empty():
    assert _places([_idea("A", 0.5), _idea("Z", 0.0)]) == {"A": (1, 2, False), "Z": (2, 2, False)}
    assert brain_rank.ranks([]) == {}


def test_the_order_of_the_list_never_matters():
    ideas = [_idea(f"S{n}", (n % 7) / 10, "model" if n % 3 else "combined") for n in range(40)]
    before = _places(ideas)
    random.Random(4).shuffle(ideas)
    assert _places(ideas) == before


# ---------- the old readers give its places
def test_the_other_server_rankings_give_the_same_place():
    ideas = [
        _idea("A", 0.8),
        _idea("B", 0.7),
        _idea("C", 0.7),
        _idea("D", 0.75, "combined"),
        _idea("E", 0.9, None),
    ]
    shared = brain_rank.ranks(ideas)
    model = what_would_change.model_ranks(ideas)
    assert {k: (r.position, r.scored) for k, r in model.items()} == {"A": (1, 3), "B": (2, 3), "C": (2, 3)}
    now = brain_changes.ranks_by_symbol(ideas)
    assert now == shared  # the ids are the symbols here


# ---------- what an API sends
def _night(db, run_id="rank-night", kind="nightly"):
    r = run(db, run_id, DAY)
    r.kind = kind
    for symbol, score, source in (
        ("RKA", 0.8, "model"), ("RKB", 0.7, "model"), ("RKC", 0.7, "model"),
        ("RKD", 0.75, "combined"), ("RKE", 0.9, None), ("RKG", None, None),
    ):  # fmt: skip
        d = decision(db, run_id, symbol, "WATCH", confidence=score)
        d.score_source = source
    held = decision(db, run_id, "RKH", "HOLD", confidence=0.99)
    held.kind, held.score_source = "holding", "model"
    db.flush()
    return r


SERVED = {
    "RKA": {"place": 1, "out_of": 3, "shared": False, "score_source": "model"},
    "RKB": {"place": 2, "out_of": 3, "shared": True, "score_source": "model"},
    "RKC": {"place": 2, "out_of": 3, "shared": True, "score_source": "model"},
    "RKD": {"place": 1, "out_of": 1, "shared": False, "score_source": "combined"},
    "RKE": None, "RKG": None, "RKH": None,
}  # fmt: skip


def test_a_run_answer_gives_every_decision_its_rank_and_a_member_none(db_session):
    r = _night(db_session)
    owner = brain_api._run_out(db_session, r, owner=True, now=NOW)["decisions"]
    assert {d["symbol"]: d["rank"] for d in owner} == SERVED
    member = brain_api._run_out(db_session, r, owner=False, now=NOW)["decisions"]
    assert member and all("rank" in d and d["rank"] is None for d in member)


def test_the_old_rank_fields_stay_and_equal_scores_now_agree(db_session):
    got = {d["symbol"]: d for d in brain_api._run_out(db_session, _night(db_session), now=NOW)["decisions"]}
    assert got["RKC"]["model_rank"] == {"rank": 2, "of": 3, "above_buy_level": 3}
    assert got["RKC"]["rank_shared"] == 2
    assert got["RKD"]["model_rank"] is None and got["RKD"]["rank_shared"] is None


def test_a_single_decision_is_ranked_in_its_whole_run(db_session, monkeypatch):
    from swing_trade_ml.strategies import brain as brain_strategy

    r = _night(db_session)
    rows = {d.symbol: d for d in brain_api.service.decisions_for(db_session, r.id)}
    monkeypatch.setattr(brain_strategy, "todays_decisions", lambda *_a: (r, rows))
    monkeypatch.setattr(brain_api, "_why_symbol_on", lambda _db, symbol, _day: (symbol, None))
    owner = brain_api._why_stored(db_session, "RKC", DAY, "paper", True)
    assert owner["decision"]["rank"] == SERVED["RKC"]
    assert brain_api._why_stored(db_session, "RKC", DAY, "paper", False)["decision"]["rank"] is None


def test_a_why_run_of_one_stock_is_never_number_one_of_one(db_session):
    r = _night(db_session, "rank-why", kind="why")
    assert all(d["rank"] is None for d in brain_api._run_out(db_session, r, now=NOW)["decisions"])


def test_the_stock_brief_gives_the_same_rank_as_the_run(db_session, monkeypatch):
    r = _night(db_session)
    db_session.add(Instrument(instrument_token=939393, tradingsymbol="RKC", exchange="NSE", is_active=True))
    db_session.flush()
    monkeypatch.setattr(beginner_views, "_latest_nightly", lambda _db: r)
    monkeypatch.setattr(beginner_views, "_run_is_current", lambda _r, _d: True)
    brief = beginner_views.stock_brief(db_session, "RKC", DAY, owner=True)
    assert brief["q2_brain"]["decision"]["rank"] == SERVED["RKC"]
    member = beginner_views.stock_brief(db_session, "RKC", DAY, owner=False)
    assert member["q2_brain"]["decision"]["rank"] is None


def test_shadow_test_follows_only_ideas_with_a_real_rank(db_session):
    r = _night(db_session)
    day = r.as_of.astimezone(shadow_test.IST).date()
    followed = {
        i.symbol: i.rank for i in shadow_test._load_ideas(db_session) if i.day == day and i.symbol in SERVED
    }
    assert followed == {"RKA": 1, "RKB": 2, "RKC": 2, "RKD": 1}


# ---------- added after the review of slice 4a
def test_an_overrule_answer_keeps_the_rank_of_the_whole_run(client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    r = _night(db_session)
    d = next(x for x in brain_api.service.decisions_for(db_session, r.id) if x.symbol == "RKC")
    got = client.post(
        f"/api/v1/brain/decisions/{d.id}/overrule",
        json={"word": "AVOID", "reason": "test"},
        headers={"X-API-Key": "test-api-key"},
    )
    assert got.status_code == 200, got.text
    assert got.json()["overruled_word"] == "AVOID" and got.json()["rank"] == SERVED["RKC"]


def test_todays_fresh_why_answer_has_no_rank(db_session, monkeypatch):
    r = _night(db_session, "rank-why2", kind="why")
    monkeypatch.setattr(brain_api, "_why_symbol", lambda _db, symbol: symbol)
    monkeypatch.setattr(brain_api, "_recent_why_run", lambda *_a: r.id)
    principal = SimpleNamespace(is_owner=True, via_api_key=True, can_see_real_account=False)
    got = brain_api.why("RKA", db_session, principal, book="paper", on=None)["decision"]
    assert got["symbol"] == "RKA" and got["confidence"] == 0.8 and got["rank"] is None


def test_the_observatory_gives_the_same_rank_on_every_page_and_for_one_stock(db_session):
    r = _night(db_session)
    who = SimpleNamespace(is_owner=True, via_api_key=True, can_see_real_account=False)
    first = brain_observatory.stocks(r.id, db_session, who, after_id=None, limit=3, symbol=None)
    rest = brain_observatory.stocks(
        r.id, db_session, who, after_id=first["next_cursor"]["after_id"], limit=200, symbol=None
    )
    assert {d["symbol"]: d["rank"] for d in first["items"] + rest["items"]} == SERVED
    one = brain_observatory.stocks(r.id, db_session, who, after_id=None, limit=200, symbol="RKC")["items"]
    assert [d["rank"] for d in one] == [SERVED["RKC"]]


def test_the_idea_report_gives_the_rank_of_the_entry_day(db_session):
    r = _night(db_session)
    obs, sessions = idea_report.load_observations(db_session, DAY, DAY, "paper")
    rows = {x["symbol"]: x for x in idea_report.build_rows(obs, sessions)}
    assert r.as_of.astimezone(shadow_test.IST).date() == DAY
    assert {s: rows[s]["entry_rank"] for s in rows} == {s: v for s, v in SERVED.items() if s != "RKH"}


def test_what_changed_shares_a_place_and_gives_no_place_without_a_real_score(db_session):
    _night(db_session)
    before = run(db_session, "rank-before", DAY - timedelta(days=3))
    decision(db_session, before.id, "RKA", "WATCH", confidence=0.5).score_source = "model"
    db_session.flush()
    out = brain_changes.changes(db_session, run_id="rank-night")
    now = {x["symbol"]: x["now"] for x in out["ideas"] if x["now"]}
    assert {s: (v["rank"], v["rank_of"], v["score_kind"]) for s, v in now.items()} == {
        "RKA": (1, 3, "model"), "RKB": (2, 3, "model"), "RKC": (2, 3, "model"),
        "RKD": (1, 1, "combined"), "RKE": (None, None, None), "RKG": (None, None, None),
    }  # fmt: skip


def test_the_digest_shares_a_place_and_gives_no_place_without_a_real_score(db_session, monkeypatch):
    _night(db_session)
    run(db_session, "rank-before", DAY - timedelta(days=3))
    monkeypatch.setattr(screen_digest, "_fresh_symbols", lambda _db, _run, symbols: symbols)
    out = screen_digest.digest(db_session, {"horizon": "15d", "word": "ALL"}, user_id=0, owner=True)
    got = {x["symbol"]: (x["rank"], x["rank_of"]) for x in out["came_in"]}
    assert got == {
        "RKA": (1, 3), "RKB": (2, 3), "RKC": (2, 3), "RKD": (1, 1), "RKE": (None, None), "RKG": (None, None),
    }  # fmt: skip


def test_the_what_would_change_line_says_when_the_place_is_shared():
    below = "Model score 50 is below the buy level 60 (a ranking, not a chance)."
    ideas = [_idea("A", 0.8), _idea("B", 0.5), _idea("C", 0.5), _idea("D", 0.4)]
    for i in ideas[1:]:
        i.reasons, i.word, i.downgrade_reason = [below], "WAIT", None
    ranks = what_would_change.model_ranks(ideas)

    def line(i):
        return what_would_change.what_would_change(i, rank=ranks[i.id])[0]["text"]

    assert "Today it shares 2nd place among the 4 stocks the model scored; only the top 1" in line(ideas[1])
    assert line(ideas[1]) == line(ideas[2])
    assert "Today it ranks 4th of 4 stocks the model scored" in line(ideas[3])


def test_the_shadow_test_page_says_which_ideas_are_left_out(db_session):
    how = " ".join(shadow_test.build_view(db_session, NOW)["how"])
    assert "An idea without a real model score is left out." in how
    assert "Two kinds of score in one night are ranked separately." in how
