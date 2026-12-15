"""Brain explanations never reveal a holding the caller may not see (owner decision, 15 Dec 2026).

The portfolio module (M14, frozen) writes "Moves closely with X, which you already hold ..." from every
open position in the run's book, whoever owns it. For a non-owner, the API keeps that line only when X was a
shared practice holding at the run's time, relabelled as TradeMind's practice holding. A line naming an
owner-private holding (real Zerodha shares, the manual testing book) is left out, and so is the "adds variety"
line, which compares against every holding. The owner reads the stored lines unchanged. A non-paper book is
for an owner allowed to see the real account only (the /brain/track rule). Synthetic data only.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from brain_m18_fixtures import DAY, at
from brain_m18_fixtures import decision as make_decision
from brain_m18_fixtures import run as make_run
from swing_trade_ml.brain import service
from swing_trade_ml.core.config import settings
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.trading import Position, Strategy
from swing_trade_ml.services import holding_privacy, public_verdict
from swing_trade_ml.strategies import brain as brain_strategy
from test_tenant_isolation import make_user

SHARED, PRIVATE, REAL = "PBSHARED", "PBPRIV", "PBREAL"
IDEA_SHARED, IDEA_PRIVATE, IDEA_VARIETY, IDEA_REAL = "PBIDEAS", "PBIDEAP", "PBIDEAV", "PBIDEAR"
TAIL = "(60-day correlation 0.91) — buying both is close to doubling one position."
VARIETY = "Adds variety: over the last 60 days it moved differently from everything you hold."


def m14(partner: str) -> str:
    return f"Moves closely with {partner}, which you already hold {TAIL}"


def _strategy(db, name, typ, mode, private):
    s = Strategy(
        name=name,
        strategy_type=typ,
        execution_mode="advisory",
        mode=mode,
        is_active=True,
        symbols=[],
        params={},
        owner_private=private,
    )
    db.add(s)
    db.flush()
    return s


def _hold(db, strategy, inst, mode, opened, closed=None):
    db.add(
        Position(
            strategy_id=strategy.id,
            instrument_id=inst.id,
            mode=mode,
            status="CLOSED" if closed else "OPEN",
            quantity=5,
            initial_quantity=5,
            entry_price=100.0,
            entry_at=opened,
            exit_at=closed,
            exit_price=101.0 if closed else None,
            stop_loss=96.0,
            take_profit=108.0,
        )
    )


@pytest.fixture()
def world(db_session, monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_CUSTOMER_SCREENS", True, raising=False)
    monkeypatch.setattr(brain_strategy, "today_ist", lambda: DAY + timedelta(days=5))
    insts = {}
    for n, sym in enumerate((SHARED, PRIVATE, REAL, IDEA_SHARED, IDEA_PRIVATE, IDEA_VARIETY, IDEA_REAL)):
        insts[sym] = Instrument(
            instrument_token=9_871_000 + n,
            tradingsymbol=sym,
            exchange="NSE",
            is_watchlisted=True,
            is_active=True,
        )
        db_session.add(insts[sym])
    db_session.flush()
    brain = _strategy(db_session, "pb-brain", "brain", "paper", False)  # member-facing, as in shadow.py
    tester = _strategy(db_session, "tester_paper", "tester_paper", "paper", True)  # the owner's testing book
    real = _strategy(db_session, "real_trading", "ml_swing", "live", True)  # the owner's real Zerodha shares
    opened = at(DAY - timedelta(days=3))
    _hold(db_session, brain, insts[SHARED], "paper", opened)
    _hold(db_session, tester, insts[PRIVATE], "paper", opened)
    _hold(db_session, real, insts[REAL], "live", opened)

    paper = make_run(db_session, "pb-paper", DAY)
    make_decision(db_session, paper.id, IDEA_SHARED, "WATCH", reasons=("Strong trend.", m14(SHARED)))
    make_decision(db_session, paper.id, IDEA_PRIVATE, "WATCH", reasons=("Strong trend.", m14(PRIVATE)))
    make_decision(db_session, paper.id, IDEA_VARIETY, "WATCH", reasons=("Strong trend.", VARIETY))
    live = make_run(db_session, "pb-live", DAY, book="live", hh=15, mm=52)
    make_decision(db_session, live.id, IDEA_REAL, "WATCH", reasons=("Strong trend.", m14(REAL)))

    _, owner_h = make_user(db_session, "pb-owner", role="owner", plan="pro")
    monkeypatch.setattr(settings, "REAL_ACCOUNT_USERS", "pb-owner")
    _, pro_h = make_user(db_session, "pb-pro", plan="pro")
    _, free_h = make_user(db_session, "pb-free", plan="free")
    db_session.commit()
    return {"owner": owner_h, "pro": pro_h, "free": free_h, "anon": {}}


def _why(client, headers, symbol, **params):
    return client.get(f"/api/v1/brain/why/{symbol}", params=params, headers=headers)


def _reasons(body) -> list[str]:
    return list(((body or {}).get("decision") or {}).get("reasons") or [])


def _no_holding_detail(reasons, *names):
    text = " ".join(reasons)
    assert "already hold" not in text and "everything you hold" not in text, reasons
    for name in names:
        assert name not in text, reasons


# ---- the book guard (the /brain/track rule) ---------------------------------------------------------------


@pytest.mark.parametrize("on", [None, DAY.isoformat()])
def test_only_a_real_account_owner_may_ask_about_the_live_book(client, world, monkeypatch, on):
    monkeypatch.setattr(service, "run_brain", lambda db, **k: (None, "pb-live"))
    params = {"book": "live", **({"on": on} if on else {})}
    assert _why(client, world["pro"], IDEA_REAL, **params).status_code == 403
    assert _why(client, world["free"], IDEA_REAL, **params).status_code == 403
    assert _why(client, world["anon"], IDEA_REAL, **params).status_code == 401
    owner = _why(client, world["owner"], IDEA_REAL, **params)
    assert owner.status_code == 200, owner.text
    assert m14(REAL) in _reasons(owner.json())  # the authorised owner reads the stored line unchanged


def test_an_owner_login_without_real_account_access_is_refused_the_live_book(client, world, monkeypatch):
    monkeypatch.setattr(settings, "REAL_ACCOUNT_USERS", "someone-else")
    assert _why(client, world["owner"], IDEA_REAL, book="live", on=DAY.isoformat()).status_code == 403


# ---- stored (historical) answers ---------------------------------------------------------------------------


def test_a_member_reads_a_shared_practice_holding_under_its_own_label(client, world):
    r = _why(client, world["pro"], IDEA_SHARED, on=DAY.isoformat())
    assert r.status_code == 200, r.text
    reasons = _reasons(r.json())
    assert f"Moves closely with {SHARED}, which TradeMind's practice portfolio holds {TAIL}" in reasons
    _no_holding_detail(reasons)


def test_a_member_never_sees_an_owner_private_paper_holding(client, world):
    reasons = _reasons(_why(client, world["pro"], IDEA_PRIVATE, on=DAY.isoformat()).json())
    assert reasons == ["Strong trend."]
    _no_holding_detail(reasons, PRIVATE)


def test_a_member_never_sees_the_variety_line(client, world):
    reasons = _reasons(_why(client, world["pro"], IDEA_VARIETY, on=DAY.isoformat()).json())
    assert reasons == ["Strong trend."]


def test_a_live_book_run_never_names_a_real_holding_to_a_member(client, world):
    # A member may not read a live-book run at all (book-level access on every run read, 16 Dec).
    r = client.get("/api/v1/brain/runs/pb-live", headers=world["pro"])
    assert r.status_code == 403, r.text
    # Even where a non-owner's reasons are built for such a run, the real holding is never named.
    _no_holding_detail(public_verdict.scrub_reasons(["Strong trend.", m14(REAL)], frozenset()), REAL)


def test_free_and_signed_out_callers_get_no_answer(client, world):
    assert _why(client, world["free"], IDEA_SHARED, on=DAY.isoformat()).status_code == 403
    assert _why(client, world["anon"], IDEA_SHARED, on=DAY.isoformat()).status_code == 401


def test_the_owner_reads_every_stored_line_unchanged(client, world):
    for symbol, line in ((IDEA_SHARED, m14(SHARED)), (IDEA_PRIVATE, m14(PRIVATE)), (IDEA_VARIETY, VARIETY)):
        body = _why(client, world["owner"], symbol, on=DAY.isoformat()).json()
        assert _reasons(body) == ["Strong trend.", line]


# ---- current answers (a fresh run; the stored run stands in for it) ---------------------------------------


def test_the_current_answer_follows_the_same_rule(client, world, monkeypatch):
    monkeypatch.setattr(service, "run_brain", lambda db, **k: (None, "pb-paper"))
    shared = _reasons(_why(client, world["pro"], IDEA_SHARED).json())
    assert any("TradeMind's practice portfolio holds" in r for r in shared)
    _no_holding_detail(shared)
    _no_holding_detail(_reasons(_why(client, world["pro"], IDEA_PRIVATE).json()), PRIVATE)
    assert m14(PRIVATE) in _reasons(_why(client, world["owner"], IDEA_PRIVATE).json())


def test_the_run_list_follows_the_same_rule(client, world):
    body = client.get("/api/v1/brain/runs/pb-paper", headers=world["pro"]).json()
    by = {d["symbol"]: d["reasons"] for d in body["decisions"]}
    assert any("TradeMind's practice portfolio holds" in r for r in by[IDEA_SHARED])
    for sym in (IDEA_SHARED, IDEA_PRIVATE, IDEA_VARIETY):
        _no_holding_detail(by[sym], PRIVATE)


# ---- point in time -----------------------------------------------------------------------------------------


def test_a_shared_holding_counts_only_while_it_was_held(db_session, world):
    from swing_trade_ml.db.models.brain import BrainRun

    paper = db_session.get(BrainRun, "pb-paper")
    assert SHARED in holding_privacy.shared_holdings(db_session, paper)
    assert PRIVATE not in holding_privacy.shared_holdings(db_session, paper)
    before = make_run(db_session, "pb-before", DAY - timedelta(days=10))
    assert SHARED not in holding_privacy.shared_holdings(db_session, before)  # opened after that run
    brain = db_session.query(Strategy).filter_by(name="pb-brain").one()
    late = Instrument(instrument_token=9_871_099, tradingsymbol="PBGONE", exchange="NSE", is_active=True)
    db_session.add(late)
    db_session.flush()
    _hold(db_session, brain, late, "paper", at(DAY - timedelta(days=9)), closed=at(DAY - timedelta(days=4)))
    db_session.flush()
    db_session.info.pop("holding_privacy.shared", None)  # remembered per session: ask afresh
    assert SHARED in holding_privacy.shared_holdings(db_session, paper)
    assert "PBGONE" not in holding_privacy.shared_holdings(db_session, paper)  # sold before the run


def test_without_context_every_holding_line_is_left_out():
    """A caller that cannot say which holdings were shared gets the safe answer."""
    out = public_verdict.scrub_reasons(["Strong trend.", m14(SHARED), VARIETY])
    assert out == ["Strong trend."]


def test_what_changed_follows_the_same_book_rule(client, world):
    def changes(who, **params):
        return client.get("/api/v1/brain/changes", params=params, headers=world[who]).status_code

    assert changes("pro", book="live") == 403
    assert changes("anon", book="live") == 401
    assert changes("owner", book="live") == 200
    assert changes("pro") == 200
