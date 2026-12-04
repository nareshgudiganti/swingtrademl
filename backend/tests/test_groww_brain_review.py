"""Groww holdings Brain review (#388 phase 2): the Brain's holdings check on the owner's Groww holdings,
stored apart from every Brain run table, shown on the tracker for the owner only."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from swing_trade_ml.brain.modules.m08_decide.policy import DEFAULT_POLICY
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun, FeatureSnapshot
from swing_trade_ml.db.models.groww import HELD, NOT_HELD, SOURCE_GROWW
from swing_trade_ml.db.models.groww_review import GrowwBrainReview
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.session import User
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem, UserWatchlistSale
from swing_trade_ml.services.groww import brain_review as review
from swing_trade_ml.workers import jobs


@pytest.fixture()
def user(db_session):
    u = User(username="groww-review-owner", hashed_password="x", is_active=True, role="owner", plan="free")
    db_session.add(u)
    db_session.flush()
    return u


def _row(db, user, symbol="ABC", **kw):
    kw.setdefault("buy_price", 100.0)
    kw.setdefault("quantity", 10.0)
    kw.setdefault("held_state", HELD)
    kw.setdefault("source", SOURCE_GROWW)
    kw.setdefault("added_at", datetime(2026, 11, 3, 4, 0, tzinfo=UTC))
    item = UserWatchlistItem(user_id=user.id, symbol=symbol, **kw)
    db.add(item)
    db.flush()
    return item


def test_groww_brain_review_table_round_trips(db_session, user):
    item = _row(db_session, user)
    db_session.add(
        GrowwBrainReview(
            user_id=user.id,
            item_id=item.id,
            symbol="ABC",
            buy_date=date(2026, 11, 3),
            session_date=date(2026, 12, 1),
            word="HOLD",
            reasons=["x"],
        )
    )
    db_session.flush()
    got = db_session.query(GrowwBrainReview).filter_by(item_id=item.id).one()
    assert (got.word, got.reasons) == ("HOLD", ["x"])
    assert (got.session_date, got.buy_date) == (date(2026, 12, 1), date(2026, 11, 3))
    assert got.fell_back == [] and got.market_mode is None
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(
            GrowwBrainReview(
                user_id=user.id,
                item_id=item.id,
                symbol="ABC",
                buy_date=date(2026, 11, 3),
                session_date=date(2026, 12, 1),
            )
        )
        db_session.flush()


# --- the review service (Task 2) -------------------------------------------------------------------------

NOW = datetime(2026, 12, 1, 10, 45, tzinfo=UTC)  # 16:15 IST, after the close
_tokens = iter(range(988_100, 988_999))


def _instrument(db, symbol):
    inst = Instrument(instrument_token=next(_tokens), tradingsymbol=symbol, exchange="NSE", is_active=True)
    db.add(inst)
    db.flush()
    return inst


def _prices(db, inst, last_close, sessions=260, until=date(2026, 12, 1)):
    """`sessions` weekday closes ending on `until`, rising gently to `last_close`, stamped IST midnight."""
    days, d = [], until
    while len(days) < sessions:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    for n, day in enumerate(reversed(days)):
        close = last_close * (0.9 + 0.1 * n / (sessions - 1))
        ts = datetime(day.year, day.month, day.day, tzinfo=IST).astimezone(UTC)
        db.add(
            Candle(
                instrument_id=inst.id,
                interval="day",
                ts=ts,
                open=close,
                high=close * 1.01,
                low=close * 0.99,
                close=close,
                volume=100_000,
            )
        )
    db.flush()


def _brain_counts(db):
    return tuple(
        db.scalar(select(func.count()).select_from(m)) for m in (BrainRun, BrainDecision, FeatureSnapshot)
    )


def test_groww_holdings_builds_the_brain_view(db_session, user):
    item = _row(db_session, user, "GBRA")
    _row(db_session, user, "GBRB", held_state=NOT_HELD)
    _row(db_session, user, "GBRC", removed_at=NOW)
    _row(db_session, user, "GBRD", buy_price=None)
    got = review.groww_holdings(db_session, user.id)
    assert [(i, b, h.symbol) for i, b, h in got] == [(item.id, date(2026, 11, 3), "GBRA")]
    h = got[0][2]
    assert h.stop == pytest.approx(100 * (1 - DEFAULT_POLICY.stop_pct))
    assert h.target == pytest.approx(100 * (1 + DEFAULT_POLICY.target_pct))
    assert (h.qty, h.avg_price, h.opened_on, h.scaled_out) == (10, 100.0, date(2026, 11, 3), False)
    db_session.add(
        UserWatchlistSale(
            user_id=user.id,
            symbol="GBRA",
            bought_on=date(2026, 11, 3),
            entry_price=100.0,
            entry_source="your_price",
            quantity=5,
            sell_price=106.0,
            sold_on=date(2026, 11, 20),
        )
    )
    db_session.flush()
    assert review.groww_holdings(db_session, user.id)[0][2].scaled_out is True


def test_review_stores_one_holding_word_per_row(db_session, user):
    inst = _instrument(db_session, "GBRE")
    _prices(db_session, inst, 102.0)
    item = _row(db_session, user, "GBRE")
    assert review.review_holdings(db_session, user.id, now=NOW) == 1
    row = db_session.query(GrowwBrainReview).filter_by(item_id=item.id).one()
    assert row.word in {"HOLD", "MONITOR", "REDUCE", "EXIT"}
    assert row.reasons and all(isinstance(r, str) and r for r in row.reasons)
    assert (row.session_date, row.buy_date, row.symbol) == (date(2026, 12, 1), date(2026, 11, 3), "GBRE")


def test_a_stop_below_price_gives_exit(db_session, user):
    inst = _instrument(db_session, "GBRF")
    _prices(db_session, inst, 90.0)
    item = _row(db_session, user, "GBRF")
    review.review_holdings(db_session, user.id, now=NOW)
    assert db_session.query(GrowwBrainReview).filter_by(item_id=item.id).one().word == "EXIT"


def test_review_never_touches_brain_tables(db_session, user):
    inst = _instrument(db_session, "GBRG")
    _prices(db_session, inst, 102.0)
    item = _row(db_session, user, "GBRG")
    db_session.commit()
    before = (_brain_counts(db_session), item.quantity, item.buy_price, item.updated_at)
    review.review_holdings(db_session, user.id, now=NOW)
    db_session.expire_all()
    item = db_session.get(UserWatchlistItem, item.id)
    assert (_brain_counts(db_session), item.quantity, item.buy_price, item.updated_at) == before


def test_same_session_rerun_replaces_and_older_days_stay(db_session, user):
    inst = _instrument(db_session, "GBRH")
    _prices(db_session, inst, 102.0)
    item = _row(db_session, user, "GBRH")
    review.review_holdings(db_session, user.id, now=NOW)
    first = db_session.query(GrowwBrainReview).filter_by(item_id=item.id).one().id
    review.review_holdings(db_session, user.id, now=NOW)
    review.review_holdings(db_session, user.id, now=NOW + timedelta(days=1))
    rows = (
        db_session.query(GrowwBrainReview)
        .filter_by(item_id=item.id)
        .order_by(GrowwBrainReview.session_date)
        .all()
    )
    assert [r.session_date for r in rows] == [date(2026, 12, 1), date(2026, 12, 2)]
    assert rows[0].id == first


def test_a_stock_without_prices_gets_no_word(db_session, user):
    _instrument(db_session, "GBRI")
    item = _row(db_session, user, "GBRI")
    review.review_holdings(db_session, user.id, now=NOW)
    row = db_session.query(GrowwBrainReview).filter_by(item_id=item.id).one()
    assert (row.word, row.reasons) == (None, [review.NO_VIEW_REASON])


def test_a_failed_brain_run_stores_nothing(db_session, user, monkeypatch):
    item = _row(db_session, user, "GBRJ")
    db_session.add(
        GrowwBrainReview(
            user_id=user.id,
            item_id=item.id,
            symbol="GBRJ",
            buy_date=date(2026, 11, 3),
            session_date=date(2026, 11, 28),
            word="HOLD",
            reasons=["earlier"],
        )
    )
    db_session.commit()

    def boom(*a, **k):
        raise RuntimeError("module bug")

    monkeypatch.setattr(review, "execute", boom)
    assert review.review_holdings(db_session, user.id, now=NOW) == 0
    rows = db_session.query(GrowwBrainReview).filter_by(item_id=item.id).all()
    assert [(r.session_date, r.reasons) for r in rows] == [(date(2026, 11, 28), ["earlier"])]


def test_nothing_held_writes_nothing(db_session, user, monkeypatch):
    _row(db_session, user, "GBRK", held_state=NOT_HELD)

    calls = []  # recorded, not raised: review_holdings catches run errors
    monkeypatch.setattr(review, "execute", lambda *a, **k: calls.append(1))
    assert review.review_holdings(db_session, user.id, now=NOW) == 0
    assert calls == []
    assert db_session.query(GrowwBrainReview).count() == 0


def test_review_never_calls_kite(db_session, user, monkeypatch):
    """The Brain's risk gate reads the account of the run's book directly; a non-paper book would ask Kite for
    margins. The review must never reach Kite."""
    from swing_trade_ml.brokers.kite import kite_broker

    calls = []

    def no_kite(*a, **k):  # recorded, not raised: portfolio.py catches broker errors
        calls.append("kite")
        raise RuntimeError("the Groww review must never call Kite")

    monkeypatch.setattr(kite_broker, "load_session", no_kite)
    monkeypatch.setattr(kite_broker, "get_margins", no_kite)
    inst = _instrument(db_session, "GBRL")
    _prices(db_session, inst, 102.0)
    _row(db_session, user, "GBRL")
    assert review.review_holdings(db_session, user.id, now=NOW) == 1
    assert calls == []


# --- schedule and tracker (Task 3) -----------------------------------------------------------------------

API = "/api/v1"
OWNER = "gbr-realowner"


@pytest.fixture()
def real_owner(monkeypatch):
    monkeypatch.setattr(settings, "REAL_ACCOUNT_USERS", f"{OWNER}, gbr-second")


def _as(db, username, role="owner"):
    u = User(username=username, hashed_password="x", is_active=True, role=role, plan="free")
    db.add(u)
    db.flush()
    return u, {"Authorization": f"Bearer {create_access_token(u.username, {'uid': u.id, 'tv': 0})}"}


def _use_test_session(monkeypatch, db_session):
    @contextmanager
    def scope():
        yield db_session

    monkeypatch.setattr(jobs, "session_scope", scope)


def _review(
    db, user, item, session, word="MONITOR", reasons=("Trailing NIFTY by 6% over 60 days.",), buy=None
):
    db.add(
        GrowwBrainReview(
            user_id=user.id,
            item_id=item.id,
            symbol=item.symbol,
            buy_date=buy or date(2026, 11, 3),
            session_date=session,
            word=word,
            reasons=list(reasons),
            market_mode="NORMAL",
        )
    )
    db.flush()


def test_job_skips_when_groww_is_not_configured(db_session, monkeypatch, real_owner):
    _use_test_session(monkeypatch, db_session)
    _as(db_session, OWNER)
    seen = []
    monkeypatch.setattr(jobs.groww_client, "is_configured", lambda: False)
    monkeypatch.setattr(jobs.groww_brain_review, "review_holdings", lambda db, user_id: seen.append(user_id))
    jobs.job_groww_brain_review()
    monkeypatch.setattr(jobs.groww_client, "is_configured", lambda: True)
    monkeypatch.setattr(settings, "REAL_ACCOUNT_USERS", "gbr-nobody")
    jobs.job_groww_brain_review()
    assert seen == []


def test_job_reviews_the_owners_holdings(db_session, monkeypatch, real_owner):
    _use_test_session(monkeypatch, db_session)
    owner, _ = _as(db_session, OWNER)
    seen = []
    monkeypatch.setattr(jobs.groww_client, "is_configured", lambda: True)
    monkeypatch.setattr(jobs.groww_brain_review, "review_holdings", lambda db, user_id: seen.append(user_id))
    jobs.job_groww_brain_review()
    assert seen == [owner.id]


def test_job_failure_is_reported_by_kind_only(db_session, monkeypatch, real_owner):
    _use_test_session(monkeypatch, db_session)
    _as(db_session, OWNER)
    monkeypatch.setattr(jobs.groww_client, "is_configured", lambda: True)

    def boom(db, user_id):
        raise ValueError("SECRET-DETAIL")

    monkeypatch.setattr(jobs.groww_brain_review, "review_holdings", boom)
    reported = []
    monkeypatch.setattr(jobs, "_report_error", lambda ctx, exc: reported.append((ctx, str(exc))))
    jobs.job_groww_brain_review()
    assert reported == [("groww_brain_review", "ValueError")]


def test_scheduler_registers_the_review_after_the_brain_run():
    from apscheduler.schedulers.background import BackgroundScheduler

    from swing_trade_ml.workers.scheduler import add_groww_job

    s = BackgroundScheduler()
    add_groww_job(s)
    job = s.get_job("groww_brain_review")
    assert job is not None and job.func is jobs.job_groww_brain_review
    fields = {f.name: str(f) for f in job.trigger.fields}
    assert (fields["hour"], fields["minute"], fields["day_of_week"]) == ("16", "5", "mon-fri")
    assert str(job.trigger.timezone) == "Asia/Kolkata"


def test_tracker_shows_the_latest_review_for_the_owner(client, db_session, real_owner):
    owner, hdr = _as(db_session, OWNER)
    item = _row(db_session, owner, "GBRT")
    _review(db_session, owner, item, date(2026, 11, 28), word="HOLD", reasons=("On track.",))
    _review(db_session, owner, item, date(2026, 12, 1))
    got = client.get(API + "/me/watchlist/tracker", headers=hdr).json()["items"][0]["brain_review"]
    assert got == {
        "word": "MONITOR",
        "reasons": ["Trailing NIFTY by 6% over 60 days."],
        "session_date": "2026-12-01",
        "market_mode": "NORMAL",
    }


def test_brain_review_is_owner_only(client, db_session, real_owner):
    _as(db_session, OWNER)
    second, second_h = _as(db_session, "gbr-second")  # a real-account name, but not the Groww owner
    item = _row(db_session, second, "GBRU")
    _review(db_session, second, item, date(2026, 12, 1))
    _, tester_h = _as(db_session, "gbr-tester", "tester")
    for h in (second_h, tester_h):
        for it in client.get(API + "/me/watchlist/tracker", headers=h).json()["items"]:
            assert "brain_review" not in it


def test_review_for_an_older_buy_is_not_shown(client, db_session, real_owner):
    owner, hdr = _as(db_session, OWNER)
    item = _row(db_session, owner, "GBRV")
    _review(db_session, owner, item, date(2026, 12, 1), buy=date(2026, 10, 1))
    assert client.get(API + "/me/watchlist/tracker", headers=hdr).json()["items"][0]["brain_review"] is None


# --- Codex review R-Q41P2-38169c7e fixes ------------------------------------------------------------------


def test_no_word_when_the_brains_decision_step_did_not_run(db_session, user, monkeypatch):
    """Finding 2: with M08 off (or failed, or too slow) the decide fallback writes a placeholder HOLD."""
    from swing_trade_ml.brain.module import Mode

    inst = _instrument(db_session, "GBRW")
    _prices(db_session, inst, 90.0)  # below the stop: M08 would say EXIT
    item = _row(db_session, user, "GBRW")
    monkeypatch.setattr(review, "load_modes", lambda db: {"M08": Mode.OFF})
    review.review_holdings(db_session, user.id, now=NOW)
    row = db_session.query(GrowwBrainReview).filter_by(item_id=item.id).one()
    assert (row.word, row.reasons) == (None, [review.UNFINISHED_REASON])


def test_nothing_runs_on_an_nse_holiday(db_session, user, monkeypatch):
    """Finding 3: Friday 25 Dec 2026 is an NSE holiday."""
    inst = _instrument(db_session, "GBRX")
    _prices(db_session, inst, 102.0)
    _row(db_session, user, "GBRX")

    calls = []  # recorded, not raised: review_holdings catches run errors
    monkeypatch.setattr(review, "execute", lambda *a, **k: calls.append(1))
    assert review.review_holdings(db_session, user.id, now=datetime(2026, 12, 25, 10, 45, tzinfo=UTC)) == 0
    assert calls == []
    assert db_session.query(GrowwBrainReview).count() == 0


def test_an_older_price_gives_no_word_for_today(db_session, user):
    """Finding 4: today's candle is missing, yesterday closed below the stop: no EXIT stamped as today."""
    inst = _instrument(db_session, "GBRY")
    _prices(db_session, inst, 90.0, until=date(2026, 11, 30))
    item = _row(db_session, user, "GBRY")
    review.review_holdings(db_session, user.id, now=NOW)
    row = db_session.query(GrowwBrainReview).filter_by(item_id=item.id).one()
    assert (row.session_date, row.word, row.reasons) == (date(2026, 12, 1), None, [review.NO_VIEW_REASON])


def test_a_sale_after_the_session_does_not_count_as_half_sold(db_session, user):
    """Finding 5: only sales on or before the reviewed session mark the holding as half sold."""
    _row(db_session, user, "GBRZ")
    db_session.add(
        UserWatchlistSale(
            user_id=user.id,
            symbol="GBRZ",
            bought_on=date(2026, 11, 3),
            entry_price=100.0,
            entry_source="your_price",
            quantity=5,
            sell_price=106.0,
            sold_on=date(2026, 12, 2),
        )
    )
    db_session.flush()
    assert review.groww_holdings(db_session, user.id, session=date(2026, 12, 1))[0][2].scaled_out is False
    assert review.groww_holdings(db_session, user.id, session=date(2026, 12, 2))[0][2].scaled_out is True
