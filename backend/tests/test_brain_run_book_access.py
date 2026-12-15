"""Book-level access on every Brain run read, and the privacy of holdings across roles (owner, 16 Dec 2026).

Every route that takes a run id (or picks a run itself) answers only a reader allowed to see that run's book:
the paper book for everyone the route admits, any other book only for an owner allowed to see the real
account (api/v1/endpoints/brain.py::can_read_book, the /brain/track rule). Non-owners never get the house
book's holding decisions, quantities or money figures from the stock brief, nor a holding line about a stock
they may not see from the screen digest or saved ideas. Missing or invalid holding data hides; it never
reveals. Synthetic data only.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from brain_m18_fixtures import DAY, at
from brain_m18_fixtures import decision as make_decision
from brain_m18_fixtures import run as make_run
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.trading import Position, Strategy
from swing_trade_ml.services import beginner_views, holding_privacy, public_verdict, screen_digest
from test_tenant_isolation import make_user

API = "/api/v1"
SHARED, PRIVATE, REAL, IDEA = "RBSHARED", "RBPRIV", "RBREAL", "RBIDEA"
TAIL = "(60-day correlation 0.88) — buying both is close to doubling one position."
ROLES = ("owner", "owner_no_real", "tester", "pro", "free", "api_key", "anon")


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


def _hold(db, strategy, inst, mode, opened, *, closed=None, status=None):
    p = Position(
        strategy_id=strategy.id if strategy else None,
        instrument_id=inst.id,
        mode=mode,
        status=status or ("CLOSED" if closed else "OPEN"),
        quantity=5,
        initial_quantity=5,
        entry_price=100.0,
        entry_at=opened,
        exit_at=closed,
        exit_price=101.0 if closed else None,
        stop_loss=96.0,
        take_profit=108.0,
    )
    db.add(p)
    db.flush()
    return p


def _inst(db, symbol, n):
    i = Instrument(
        instrument_token=9_872_000 + n,
        tradingsymbol=symbol,
        exchange="NSE",
        is_watchlisted=True,
        is_active=True,
    )
    db.add(i)
    db.flush()
    return i


@pytest.fixture()
def world(db_session, monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_CUSTOMER_SCREENS", True, raising=False)
    insts = {s: _inst(db_session, s, n) for n, s in enumerate((SHARED, PRIVATE, REAL, IDEA))}
    brain = _strategy(db_session, "rb-brain", "brain", "paper", False)
    tester = _strategy(db_session, "tester_paper", "tester_paper", "paper", True)
    real = _strategy(db_session, "real_trading", "ml_swing", "live", True)
    opened = at(DAY - timedelta(days=3))
    _hold(db_session, brain, insts[SHARED], "paper", opened)
    _hold(db_session, tester, insts[PRIVATE], "paper", opened)
    _hold(db_session, real, insts[REAL], "live", opened)
    paper = make_run(db_session, "rb-paper", DAY)
    make_decision(db_session, paper.id, IDEA, "WATCH", reasons=("Strong trend.", m14(SHARED)))
    live = make_run(db_session, "rb-live", DAY, book="live", hh=15, mm=55)  # the newest run
    live_d = make_decision(db_session, live.id, IDEA, "WATCH", reasons=("Strong trend.", m14(REAL)))
    make_decision(db_session, live.id, REAL, "HOLD", kind="holding")

    headers = {"api_key": {"X-API-Key": "test-api-key"}, "anon": {}}
    for role, (name, kind, plan) in {
        "owner": ("rb-owner", "owner", "pro"),
        "owner_no_real": ("rb-owner2", "owner", "pro"),
        "tester": ("rb-tester", "tester", "free"),
        "pro": ("rb-pro", "member", "pro"),
        "free": ("rb-free", "member", "free"),
    }.items():
        _, headers[role] = make_user(db_session, name, role=kind, plan=plan)
    monkeypatch.setattr(settings, "REAL_ACCOUNT_USERS", "rb-owner")
    db_session.commit()
    return {"h": headers, "live_decision": live_d.id}


LIVE_RUN_READS = (
    "/brain/runs/rb-live",
    "/brain/runs/rb-live/market",
    "/brain/runs/rb-live/similar-cases",
    "/brain/runs/rb-live/trace",
    "/brain/runs/rb-live/alerts",
    "/brain/changes?run_id=rb-live",
    "/brain/runs/latest",  # the newest run is the live book's
    f"/brain/why/{IDEA}?book=live&on={DAY.isoformat()}",
)


@pytest.mark.parametrize("path", LIVE_RUN_READS)
@pytest.mark.parametrize("role", ROLES)
def test_a_live_book_run_is_read_only_by_the_real_account_owner(client, world, monkeypatch, path, role):
    from swing_trade_ml.strategies import brain as brain_strategy

    monkeypatch.setattr(brain_strategy, "today_ist", lambda: DAY + timedelta(days=5))
    r = client.get(API + path, headers=world["h"][role])
    if role == "owner":
        assert r.status_code == 200, (path, r.status_code, r.text[:200])
    elif role == "anon":
        assert r.status_code == 401, (path, r.status_code)
    else:
        assert r.status_code == 403, (path, role, r.status_code, r.text[:200])


@pytest.mark.parametrize(
    ("role", "expected"),
    [("owner", 200), ("owner_no_real", 200), ("api_key", 200), ("pro", 200), ("free", 403), ("anon", 401)],
)
def test_a_paper_run_keeps_its_existing_access(client, world, role, expected):
    assert client.get(f"{API}/brain/runs/rb-paper", headers=world["h"][role]).status_code == expected


@pytest.mark.parametrize("role", ["owner_no_real", "api_key"])
def test_the_run_list_leaves_out_a_book_the_reader_may_not_see(client, world, role):
    r = client.get(f"{API}/brain/runs", headers=world["h"][role])
    assert r.status_code == 200, r.text
    ids = [x["run_id"] for x in r.json()]
    assert "rb-paper" in ids and "rb-live" not in ids


def test_the_real_account_owner_still_sees_every_run(client, world):
    ids = [x["run_id"] for x in client.get(f"{API}/brain/runs", headers=world["h"]["owner"]).json()]
    assert {"rb-paper", "rb-live"} <= set(ids)


def test_an_owner_without_real_account_access_cannot_overrule_a_live_book_decision(client, world, db_session):
    r = client.post(
        f"{API}/brain/decisions/{world['live_decision']}/overrule",
        json={"word": "AVOID", "reason": "test"},
        headers=world["h"]["owner_no_real"],
    )
    assert r.status_code == 403
    db_session.expire_all()
    assert db_session.get(BrainDecision, world["live_decision"]).overruled_word is None


def test_no_role_reads_a_real_holding_from_a_paper_answer(client, world):
    for role in ("owner_no_real", "tester", "pro", "api_key"):
        r = client.get(f"{API}/brain/runs/rb-paper", headers=world["h"][role])
        if r.status_code == 200:
            assert REAL not in r.text and PRIVATE not in r.text


# ---- the stock brief (/beginner/stock) ---


@pytest.fixture()
def today_brief(db_session):
    """The newest paper nightly (after the world's runs): an idea for RBIDEA and the house book's
    holding of RBSHARED. Returns the day the brief is asked on."""
    now = at(DAY + timedelta(days=1), 15, 50)
    run = BrainRun(
        id="rb-today",
        kind="nightly",
        as_of=now,
        book="paper",
        live=True,
        started_at=now,
        finished_at=now,
        status="done",
        modules={},
        trace=[],
    )
    db_session.add(run)
    db_session.flush()
    idea = make_decision(db_session, run.id, IDEA, "TRADE", qty=40, reasons=("Strong trend.", m14(PRIVATE)))
    idea.entry_low, idea.entry_high = 99.0, 101.0
    make_decision(db_session, run.id, SHARED, "HOLD", kind="holding", qty=25)
    db_session.flush()
    return now.astimezone(IST).date()


def test_a_non_owner_brief_never_shows_the_house_books_holding_decision(db_session, world, today_brief):
    owner = beginner_views.stock_brief(db_session, SHARED, today_brief, owner=True)
    assert owner["q2_brain"]["decision"]["kind"] == "holding"  # the owner's view is unchanged
    other = beginner_views.stock_brief(db_session, SHARED, today_brief, owner=False)
    assert "decision" not in other["q2_brain"] and other["q2_brain"]["available"] is False


def test_a_non_owner_brief_has_no_quantity_money_or_private_holding(db_session, world, today_brief):
    owner = beginner_views.stock_brief(db_session, IDEA, today_brief, owner=True)
    other = beginner_views.stock_brief(db_session, IDEA, today_brief, owner=False)
    assert other["q2_brain"]["decision"]["qty"] in (0, None)
    assert other["q4_money"]["available"] is False
    assert PRIVATE not in str(other) and "already hold" not in str(other)
    if owner["q2_brain"]["decision"]["qty"] is not None:
        assert owner["q2_brain"]["decision"]["qty"] == 40  # the owner still reads the stored size


@pytest.mark.parametrize(
    ("role", "owner_view"),
    [
        ("owner", True),
        ("api_key", True),
        ("owner_no_real", True),
        ("tester", False),
        ("pro", None),
        ("free", None),
    ],
)
def test_the_stock_brief_route_gives_the_owner_view_only_to_owners(
    client, world, monkeypatch, role, owner_view
):
    """The route passes the caller's owner flag; None = the plan refuses the route before the brief."""
    seen = []

    def brief(db, symbol, today, *, owner=True):
        seen.append(owner)
        return {"symbol": symbol}

    monkeypatch.setattr(beginner_views, "stock_brief", brief)
    r = client.get(f"{API}/beginner/stock/{SHARED}", headers=world["h"][role])
    if owner_view is None:
        assert r.status_code == 403 and seen == []
    else:
        assert r.status_code == 200 and seen == [owner_view]
    assert client.get(f"{API}/beginner/stock/{SHARED}").status_code == 401


def test_the_observatory_run_views_refuse_a_book_the_owner_login_may_not_see(db_session, world):
    from fastapi import HTTPException

    from swing_trade_ml.api.deps import Principal
    from swing_trade_ml.api.v1.endpoints import brain_observatory as obs

    key = Principal(user=None, via_api_key=True)  # the shared key: paper only
    d = db_session.query(BrainDecision).filter_by(run_id="rb-live").first()
    for call in (
        lambda: obs.run_detail("rb-live", db_session, key),
        lambda: obs.stocks("rb-live", db_session, key, None, 200, None),
        lambda: obs.stock_detail("rb-live", d.id, db_session, key),
    ):
        with pytest.raises(HTTPException) as e:
            call()
        assert e.value.status_code == 403
    assert obs.run_detail("rb-paper", db_session, key)["run"]  # the paper book stays open to it


# ---- screen digest and saved ideas ---


def test_the_screen_digest_keeps_only_a_shared_holding_line_for_a_member(db_session, world):
    run = db_session.get(BrainRun, "rb-paper")
    d = make_decision(db_session, run.id, "RBDIG", "WATCH", reasons=(m14(PRIVATE),))
    side = screen_digest._side(db_session, run, d, None, owner=False)
    assert PRIVATE not in str(side) and "already hold" not in str(side)
    shared = make_decision(db_session, run.id, "RBDIG2", "WATCH", reasons=(m14(SHARED),))
    side = screen_digest._side(db_session, run, shared, None, owner=False)
    assert "already hold" not in str(side)
    owner = screen_digest._side(db_session, run, d, None, owner=True)
    assert PRIVATE in str(owner)  # the owner's digest is unchanged


def test_saved_ideas_never_carry_a_private_holding_line(db_session, world):
    from swing_trade_ml.services import saved_idea_outcomes

    run = db_session.get(BrainRun, "rb-paper")
    d = make_decision(
        db_session, run.id, "RBSAVE", "TRADE", reasons=("Strong trend.", m14(PRIVATE), m14(SHARED))
    )
    out = saved_idea_outcomes._decision_evidence(db_session, d, run, False)
    assert PRIVATE not in str(out) and "already hold" not in str(out)
    assert (
        any("TradeMind's practice portfolio holds" in r for r in out["reasons"]) or len(out["reasons"]) <= 2
    )


# ---- missing or invalid holding data hides ---


def test_missing_or_invalid_holding_data_never_reveals(db_session, world):
    run = db_session.get(BrainRun, "rb-paper")
    brain = db_session.query(Strategy).filter_by(name="rb-brain").one()
    # A closed row with no sell time, a row with no strategy: neither counts as a shared holding.
    _hold(
        db_session,
        brain,
        _inst(db_session, "RBNOEXIT", 50),
        "paper",
        at(DAY - timedelta(days=9)),
        status="CLOSED",
    )
    _hold(db_session, None, _inst(db_session, "RBNOSTRAT", 51), "paper", at(DAY - timedelta(days=9)))
    db_session.info.pop("holding_privacy.shared", None)
    shared = holding_privacy.shared_holdings(db_session, run)
    assert SHARED in shared and not {"RBNOEXIT", "RBNOSTRAT", PRIVATE, REAL} & shared
    # No run, no database: nothing is shared.
    assert holding_privacy.shared_holdings(db_session, None) == frozenset()
    assert holding_privacy.shared_holdings(None, run) == frozenset()
    # A name that matches no holding (a later rename, a typo) is left out; odd entries do not break it.
    lines = public_verdict.scrub_reasons(
        ["Strong trend.", m14("RENAMEDAWAY"), None, 3, "Moves closely with , which you already hold"],
        shared,
    )
    assert "already hold" not in " ".join(x for x in lines if isinstance(x, str))
    assert not any(isinstance(x, str) and "RENAMEDAWAY" in x for x in lines)
    # An unknown book is private.
    from swing_trade_ml.api.deps import Principal
    from swing_trade_ml.api.v1.endpoints.brain import can_read_book

    assert can_read_book(Principal(user=None, via_api_key=True), "paper")
    assert not can_read_book(Principal(user=None, via_api_key=True), "live")
    assert not can_read_book(Principal(user=None, via_api_key=True), "something-else")
    assert not can_read_book(Principal(user=None, via_api_key=True), None)
