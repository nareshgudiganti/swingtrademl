# ruff: noqa: E501 (long plain-English test text)
"""How my saved ideas turned out (GET /me/watchlist/outcomes): each saved stock's recorded outcome, found by its
permanent stock id, with the advice that was out when it was saved. Only the caller's own list. Fictional data."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from itertools import count

import pytest
from sqlalchemy import func, select

from identity_fixtures import seed_renamed_stock
from swing_trade_ml.core.market_session import IST, is_trading_day
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.session import User
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem
from swing_trade_ml.services import saved_idea_outcomes as svc
from swing_trade_ml.services import watchlist_tracker as wt

URL = "/api/v1/me/watchlist/outcomes"
SAVED = date(2026, 10, 1)  # Thursday; long enough ago that 15 sessions have closed
_tokens = count(309_000)


def _as(db, username):
    user = User(username=username, hashed_password="x", is_active=True, role="member", plan="free")
    db.add(user)
    db.flush()
    return user, {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id, 'tv': 0})}"}


def _sessions(start: date, n: int) -> list[date]:
    out, d = [], start
    while len(out) < n:
        if is_trading_day(d):
            out.append(d)
        d += timedelta(days=1)
    return out


def _stock(db, symbol: str, prices: list[float], *, start: date = SAVED, skip=()) -> Instrument:
    inst = Instrument(
        instrument_token=next(_tokens),
        tradingsymbol=symbol,
        name=f"{symbol} Ltd",
        exchange="NSE",
        instrument_type="EQ",
        is_active=True,
    )
    db.add(inst)
    db.flush()
    _candles(db, inst, prices, start=start, skip=skip)
    return inst


def _candles(db, inst, prices, *, start=SAVED, skip=()):
    for i, (day, price) in enumerate(zip(_sessions(start, len(prices)), prices, strict=True)):
        if i in skip:
            continue
        db.add(
            Candle(
                instrument_id=inst.id,
                interval="day",
                ts=datetime.combine(day, time(0), tzinfo=IST).astimezone(UTC),
                open=price,
                high=price,
                low=price,
                close=price,
                volume=1000,
            )
        )
    db.flush()


def _save(db, user, symbol, *, added=SAVED, removed=None, buy_price=None, security_id=None):
    row = UserWatchlistItem(
        user_id=user.id,
        symbol=symbol,
        added_at=datetime.combine(added, time(11, 0), tzinfo=IST),
        removed_at=None if removed is None else datetime.combine(removed, time(11, 0), tzinfo=IST),
        buy_price=buy_price,
        security_id=security_id,
    )
    db.add(row)
    db.flush()
    return row


def _idea(db, symbol: str, published: datetime) -> BrainDecision:
    run = BrainRun(
        id=f"so-{symbol}",
        kind="nightly",
        status="done",
        live=True,
        book="paper",
        as_of=published,
        started_at=published,
        finished_at=published,
        modules={},
        trace=[],
    )
    db.add(run)
    db.flush()
    d = BrainDecision(
        run_id=run.id,
        symbol=symbol,
        kind="idea",
        word="TRADE",
        reasons=["Strong trend."],
        confidence=0.71,
        entry_low=99.0,
        entry_high=101.0,
        target=112.0,
        stop=95.0,
        horizon_days=15,
    )
    db.add(d)
    db.flush()
    return d


def _mine(client, headers):
    r = client.get(URL, headers=headers)
    assert r.status_code == 200, r.text
    return {i["symbol"]: i for i in r.json()["items"]}


def test_each_outcome_is_the_recorded_one(client, db_session):
    user, h = _as(db_session, "so-a")
    rise = [100, 101, 103, 105, 108.5] + [109] * 14
    fall = [100, 99, 95.5] + [96] * 16
    flat = [100 + (i % 3) for i in range(20)]
    for sym, prices in (("SOHIT", rise), ("SOSTOP", fall), ("SOFLAT", flat)):
        _save(db_session, user, sym)
        _stock(db_session, sym, prices)
    got = _mine(client, h)
    assert (
        got["SOHIT"]["outcome"] == wt.TARGET_HIT
        and got["SOHIT"]["label"] == "Target hit"
        and got["SOHIT"]["day_number"] == 5
    )
    assert got["SOSTOP"]["outcome"] == wt.STOP_HIT and got["SOSTOP"]["return_pct"] == pytest.approx(-4.5)
    assert got["SOFLAT"]["outcome"] == wt.TIME_EXPIRED and got["SOFLAT"]["day_number"] == 15
    body = client.get(URL, headers=h).json()
    assert body["counts"][wt.TARGET_HIT] == 1 and body["counts"][wt.STOP_HIT] == 1
    assert (
        body["grading_rule"]["stop_pct"] == -4
        and body["grading_rule"]["target_pct"] == 8
        and body["grading_rule"]["horizon_days"] == 15
    )


def test_a_missing_price_day_is_incomplete_never_a_guess(client, db_session):
    user, h = _as(db_session, "so-b")
    _save(db_session, user, "SOGAP")
    _stock(db_session, "SOGAP", [100 + (i % 3) for i in range(20)], skip=(5,))
    got = _mine(client, h)["SOGAP"]
    assert got["outcome"] == wt.INCOMPLETE and got["label"] == "Incomplete data" and got["missing_days"] == 1


def test_an_idea_saved_recently_is_not_finished_yet(db_session):
    user, _ = _as(db_session, "so-c")
    _save(db_session, user, "SOPEND", added=SAVED)
    _stock(db_session, "SOPEND", [100, 101, 102, 101])
    now = datetime.combine(_sessions(SAVED, 4)[-1], time(18, 0), tzinfo=IST)
    item = svc.build(db_session, user.id, now)["items"][0]
    assert (
        item["outcome"] == wt.PENDING and item["label"] == "Not finished yet" and item["resolved_on"] is None
    )


def test_removed_ideas_are_still_graded(client, db_session):
    user, h = _as(db_session, "so-d")
    _save(db_session, user, "SORM", removed=SAVED + timedelta(days=3))
    _stock(db_session, "SORM", [100, 101, 108.2] + [108] * 17)
    got = _mine(client, h)["SORM"]
    assert got["outcome"] == wt.TARGET_HIT and got["removed_on"] == (SAVED + timedelta(days=3)).isoformat()


def test_the_evidence_at_save_keeps_the_original_plan_not_todays(db_session):
    user, _ = _as(db_session, "so-e")
    _save(db_session, user, "SOEVID")
    _stock(db_session, "SOEVID", [100] * 20)
    decision = _idea(
        db_session, "SOEVID", datetime.combine(SAVED - timedelta(days=1), time(16, 0), tzinfo=IST)
    )
    after = _idea_after = BrainRun(
        id="so-after",
        kind="nightly",
        status="done",
        live=True,
        book="paper",
        as_of=datetime.now(UTC),
        started_at=datetime.now(UTC),
        finished_at=datetime.now(UTC),
        modules={},
        trace=[],
    )
    db_session.add(after)
    db_session.flush()
    db_session.add(
        BrainDecision(
            run_id=after.id,
            symbol="SOEVID",
            kind="idea",
            word="TRADE",
            reasons=["Later."],
            confidence=0.9,
            target=500.0,
            stop=1.0,
            horizon_days=3,
        )
    )
    db_session.flush()
    ev = svc.build(db_session, user.id)["items"][0]["evidence_at_save"]
    assert ev["found"] is True and ev["brain"]["decision_id"] == decision.id
    assert (
        ev["brain"]["plan"]["target"] == 112.0
        and ev["brain"]["plan"]["stop"] == 95.0
        and ev["brain"]["plan"]["horizon_days"] == 15
    )
    assert (
        ev["brain"]["score"] is None  # V3-E-06: the Brain's score is the owner's only
        and ev["brain"]["word"] == "TRADE"
        and ev["brain"]["reasons"] == ["Strong trend."]
    )
    assert after is not None and _idea_after is after  # the later idea (target 500) is not the evidence


def test_only_the_owners_own_list_shows_the_brain_score(db_session):
    user, _ = _as(db_session, "so-e6")
    decision = _idea(
        db_session, "SOOWN", datetime.combine(SAVED - timedelta(days=1), time(16, 0), tzinfo=IST)
    )
    _save(db_session, user, "SOOWN")
    _stock(db_session, "SOOWN", [100] * 20)
    for owner, score in ((True, decision.confidence), (False, None)):
        ev = svc.build(db_session, user.id, owner=owner)["items"][0]["evidence_at_save"]
        assert ev["brain"]["decision_id"] == decision.id and ev["brain"]["score"] == score


def test_no_advice_at_save_says_so_instead_of_inventing_evidence(db_session):
    user, _ = _as(db_session, "so-f")
    _save(db_session, user, "SONONE")
    _stock(db_session, "SONONE", [100] * 20)
    ev = svc.build(db_session, user.id)["items"][0]["evidence_at_save"]
    assert ev["found"] is False and ev["brain"] is None and ev["signal"] is None and ev["reason"]


def test_a_renamed_stock_is_graded_through_its_stock_id_with_its_history(client, db_session):
    stock = seed_renamed_stock(db_session, renamed_on=date(2026, 10, 12))
    user, h = _as(db_session, "so-g")
    _save(db_session, user, stock.old_symbol, security_id=stock.security_id)
    _candles(
        db_session, stock.instrument, [100, 101, 103, 105, 108.5] + [109] * 14
    )  # candles sit under the NEW symbol
    got = _mine(client, h)[stock.old_symbol]
    assert got["outcome"] == wt.TARGET_HIT and got["security_id"] == stock.security_id


def test_only_the_callers_own_list_is_read(client, db_session):
    mine, mine_h = _as(db_session, "so-h1")
    _other, other_h = _as(db_session, "so-h2")
    _save(db_session, mine, "SOPRIV")
    _stock(db_session, "SOPRIV", [100] * 20)
    assert "SOPRIV" in _mine(client, mine_h)
    assert _mine(client, other_h) == {}
    assert client.get(URL).status_code in (401, 403)


def test_it_writes_nothing(client, db_session):
    user, h = _as(db_session, "so-i")
    _save(db_session, user, "SORO")
    _stock(db_session, "SORO", [100] * 20)
    before = (
        db_session.scalar(select(func.count()).select_from(UserWatchlistItem)),
        db_session.scalar(select(func.count()).select_from(Candle)),
    )
    client.get(URL, headers=h)
    after = (
        db_session.scalar(select(func.count()).select_from(UserWatchlistItem)),
        db_session.scalar(select(func.count()).select_from(Candle)),
    )
    assert before == after


def test_no_cause_is_claimed_anywhere_in_the_answer(client, db_session):
    user, h = _as(db_session, "so-j")
    _save(db_session, user, "SOWORDS")
    _stock(db_session, "SOWORDS", [100, 95.5] + [96] * 18)
    text = client.get(URL, headers=h).text.lower()
    for word in ("because", "caused", "due to", "thanks to"):
        assert word not in text


def test_an_account_figure_in_a_reason_never_reaches_the_response(db_session):
    from swing_trade_ml.services.what_would_change import RISK_PREFIX

    user, _ = _as(db_session, "so-priv")
    _save(db_session, user, "SOPRIV")
    _stock(db_session, "SOPRIV", [100] * 20)
    d = _idea(db_session, "SOPRIV", datetime.combine(SAVED - timedelta(days=1), time(16, 0), tzinfo=IST))
    d.reasons = [
        "Strong trend.",
        RISK_PREFIX + "your Banks sector already holds Rs 1,23,456 of the 25% limit.",
    ]
    db_session.flush()
    brain = svc.build(db_session, user.id)["items"][0]["evidence_at_save"]["brain"]
    assert "1,23,456" not in str(brain) and "Rs" not in str(brain["reasons"])
    assert brain["reasons"][0] == "Strong trend."


def _twenty_saved_ideas(db, user):
    """Twenty saved stocks: linked inside the window, older than it, published after the save, and none at all."""
    from swing_trade_ml.services.groww import recommendation

    rows = []
    for i in range(20):
        sym = f"SOB{i:02d}"
        row = _save(db, user, sym)
        rows.append(row)
        kind = i % 4
        if kind == 0:  # linked: published the day before the save
            _idea(db, sym, datetime.combine(SAVED - timedelta(days=1), time(16, 0), tzinfo=IST))
        elif kind == 1:  # older than the 5-day window
            _idea(db, sym, datetime.combine(SAVED - timedelta(days=30), time(16, 0), tzinfo=IST))
        elif kind == 2:  # published only after the save
            _idea(db, sym, datetime.combine(SAVED + timedelta(days=2), time(16, 0), tzinfo=IST))
        # kind 3: nothing at all
    return rows, recommendation


def test_the_batched_search_gives_exactly_the_per_row_search_answers(db_session):
    user, _ = _as(db_session, "so-batch")
    rows, recommendation = _twenty_saved_ideas(db_session, user)
    batched = {k: v for k, v in recommendation.find_many(db_session, [(r.id, r.symbol, r.added_at, bool(r.buy_date_known)) for r in rows]).items()}
    for r in rows:
        assert batched[r.id] == recommendation.find(db_session, r.symbol, r.added_at, bool(r.buy_date_known))
    assert {b.reason for b in batched.values()} == {
        None,
        recommendation.R_EXPIRED,
        recommendation.R_AFTER,
        recommendation.R_NONE,
    }


def test_evidence_for_twenty_ideas_takes_a_few_reads_not_one_per_idea(db_session):
    from sqlalchemy import event

    user, _ = _as(db_session, "so-count")
    rows, _ = _twenty_saved_ideas(db_session, user)
    seen: list[str] = []
    engine = db_session.get_bind()

    def count(conn, cursor, statement, *rest):
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        got = svc.evidence_for_rows(db_session, rows)
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert len(seen) <= 6, seen  # two searches, decisions, runs, (signals): never one per idea
    linked = [got[r.id] for i, r in enumerate(rows) if i % 4 == 0]
    assert all(e["found"] and e["brain"]["word"] == "TRADE" for e in linked)
    assert all(not e["found"] and e["reason"] for i, r in enumerate(rows) if i % 4 != 0 for e in [got[r.id]])
