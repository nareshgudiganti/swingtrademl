# ruff: noqa: E501 (long plain-English test text)
"""#476: personal watchlist rows carry the stock ID, and the Strategies label reads each strategy's real stop.

1. A list row stores `security_id` (through the identity writer, as score history and the ledger do), so a symbol
   change keeps the company on the row and adding the stock's new symbol is not a second entry. Old rows without
   an ID are read through the identity layer (the symbol as it was on the day the row was added) and can be filled
   by an idempotent backfill that never overwrites and never creates a security.
2. `StrategyOut.effective_stop_loss_pct` is the stop each strategy really uses (display only): ml_swing takes the
   settled -4% from settings and ignores the stored column. No stop value or trading behaviour changes.

Fictional symbols (WLID*) and companies only.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import UTC, date, datetime
from itertools import count

import pytest
from sqlalchemy import event, func, select

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.identity import Security
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.session import User
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem
from swing_trade_ml.schemas import StrategyOut
from swing_trade_ml.services import watchlist_identity
from swing_trade_ml.services.identity import writer
from swing_trade_ml.services.identity.consumers import security_for_symbol
from swing_trade_ml.services.identity.writer import IdentityConflictError

URL = "/api/v1/me/watchlist"
_TOKEN = count(9_476_000)


def _as(db, username, role="member"):
    user = User(username=username, hashed_password="x", is_active=True, role=role, plan="free")
    db.add(user)
    db.flush()
    return user, {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id, 'tv': 0})}"}


def _stock(db, symbol, name):
    inst = Instrument(
        instrument_token=next(_TOKEN), tradingsymbol=symbol, name=name, exchange="NSE", instrument_type="EQ"
    )
    db.add(inst)
    db.flush()
    return inst


def _row(db, user, symbol, added=datetime(2026, 11, 20, 6, 0, tzinfo=UTC), security_id=None):
    item = UserWatchlistItem(user_id=user.id, symbol=symbol, added_at=added, security_id=security_id)
    db.add(item)
    db.flush()
    return item


def _securities(db) -> int:
    return db.scalar(select(func.count()).select_from(Security))


# ------------------------------------------------------------------------------- adding a stock


def test_adding_a_stock_stores_its_stock_id(client, db_session):
    _stock(db_session, "WLIDADD", "Add Id Limited")
    user, h = _as(db_session, "wlid-add")
    assert client.post(URL, json={"symbol": "WLIDADD"}, headers=h).status_code == 201
    row = db_session.scalar(select(UserWatchlistItem).where(UserWatchlistItem.user_id == user.id))
    assert row.security_id is not None
    assert row.security_id == security_for_symbol(db_session, "WLIDADD")  # the identity layer's own answer


def test_adding_the_new_symbol_of_a_stock_already_listed_is_refused_with_a_plain_reason(client, db_session):
    inst = _stock(db_session, "WLIDOLD", "Renamed Id Limited")
    _, h = _as(db_session, "wlid-dup")
    assert client.post(URL, json={"symbol": "WLIDOLD"}, headers=h).status_code == 201
    inst.tradingsymbol = "WLIDNEW"
    db_session.flush()
    resp = client.post(URL, json={"symbol": "WLIDNEW"}, headers=h)
    assert resp.status_code == 409
    assert "WLIDOLD" in resp.json()["detail"]  # says where the stock already is
    active = [i for i in client.get(URL, headers=h).json()["items"] if i["removed_at"] is None]
    assert len(active) == 1


def test_a_removed_entry_of_the_same_stock_does_not_block_adding_its_new_symbol(client, db_session):
    inst = _stock(db_session, "WLIDGONE", "Gone Id Limited")
    _, h = _as(db_session, "wlid-gone")
    client.post(URL, json={"symbol": "WLIDGONE"}, headers=h)
    client.delete(f"{URL}/WLIDGONE", headers=h)
    inst.tradingsymbol = "WLIDBACK"
    db_session.flush()
    assert client.post(URL, json={"symbol": "WLIDBACK"}, headers=h).status_code == 201


def test_an_identity_conflict_still_adds_the_stock_without_an_id(client, db_session, monkeypatch):
    """The list is display only: an unresolved identity must not stop someone adding a stock."""
    _stock(db_session, "WLIDCONF", "Conflict Id Limited")
    user, h = _as(db_session, "wlid-conf")

    def conflict(db, instrument):
        raise IdentityConflictError("left for review")

    monkeypatch.setattr(writer, "ensure_for_instrument", conflict)
    assert client.post(URL, json={"symbol": "WLIDCONF"}, headers=h).status_code == 201
    row = db_session.scalar(select(UserWatchlistItem).where(UserWatchlistItem.user_id == user.id))
    assert row.security_id is None


@pytest.mark.parametrize(
    "error", [IdentityConflictError("left for review"), ValueError("not a valid symbol")]
)
def test_an_identity_write_that_fails_halfway_leaves_nothing_behind_and_still_adds(
    client, db_session, monkeypatch, error
):
    """The writer can write and then raise (set_symbol closes the open symbol rows, then finds a conflict).
    The savepoint must undo the half-written rows, and the add must still succeed, without an ID."""
    _stock(db_session, "WLIDHALF", "Half Id Limited")
    user, h = _as(db_session, "wlid-half")
    real_create = writer.create_security

    def write_then_fail(db, instrument):
        real_create(db, name="Half Written Limited")
        db.flush()
        raise error

    monkeypatch.setattr(writer, "ensure_for_instrument", write_then_fail)
    assert client.post(URL, json={"symbol": "WLIDHALF"}, headers=h).status_code == 201
    row = db_session.scalar(select(UserWatchlistItem).where(UserWatchlistItem.user_id == user.id))
    assert row is not None and row.security_id is None
    half = select(func.count()).select_from(Security).where(Security.name == "Half Written Limited")
    assert db_session.scalar(half) == 0


# ------------------------------------------------------------------------------- reading the list


def test_an_old_row_without_an_id_finds_its_company_through_the_rename(client, db_session):
    """A row written before #476 (no ID) under the old symbol: read as the symbol was on the day it was added."""
    inst = _stock(db_session, "WLIDLEG", "Legacy Id Limited")
    security = writer.ensure_for_instrument(db_session, inst)
    inst.tradingsymbol = "WLIDLEG2"
    db_session.flush()
    writer.set_symbol(db_session, security, "WLIDLEG2", date(2026, 12, 2))
    user, h = _as(db_session, "wlid-leg")
    _row(db_session, user, "WLIDLEG")  # added 20 Nov, before the change
    items = client.get(URL, headers=h).json()["items"]
    assert [(i["symbol"], i["name"]) for i in items] == [("WLIDLEG", "Legacy Id Limited")]


def _statements_for_names(db, user, n) -> int:
    for i in range(n):
        inst = _stock(db, f"WLIDQ{user.id}X{i}", f"Query {i} Limited")
        _row(db, user, inst.tradingsymbol, security_id=writer.ensure_for_instrument(db, inst))
    rows = list(db.scalars(select(UserWatchlistItem).where(UserWatchlistItem.user_id == user.id)))
    seen: list[str] = []

    def count_statement(conn, cursor, statement, *args):
        seen.append(statement)

    bind = db.connection()
    event.listen(bind, "before_cursor_execute", count_statement)
    try:
        names = watchlist_identity.names_for(db, rows)
    finally:
        event.remove(bind, "before_cursor_execute", count_statement)
    assert sorted(names.values()) == [f"Query {i} Limited" for i in range(n)]
    return len(seen)


def test_the_list_reads_names_in_a_fixed_number_of_queries(db_session):
    small, _ = _as(db_session, "wlid-few")
    large, _ = _as(db_session, "wlid-many")
    few, many = _statements_for_names(db_session, small, 2), _statements_for_names(db_session, large, 8)
    assert few == many  # the statement count does not grow with the list
    assert many <= 4


# ------------------------------------------------------------------------------- backfill


def test_the_backfill_links_old_rows_through_the_symbol_as_it_was_on_the_day_added(db_session):
    inst = _stock(db_session, "WLIDBF", "Backfill Id Limited")
    security = writer.ensure_for_instrument(db_session, inst)
    inst.tradingsymbol = "WLIDBF2"
    db_session.flush()
    writer.set_symbol(db_session, security, "WLIDBF2", date(2026, 12, 2))
    user, _ = _as(db_session, "wlid-bf")
    row = _row(db_session, user, "WLIDBF")
    counts = watchlist_identity.backfill_watchlist_security_ids(db_session)
    assert row.security_id == security
    assert counts["resolved"] >= 1


def test_the_backfill_never_overwrites_creates_nothing_and_is_idempotent(db_session):
    a = _stock(db_session, "WLIDKEEP", "Keep Id Limited")
    b = _stock(db_session, "WLIDOTHER", "Other Id Limited")
    sid_a, sid_b = writer.ensure_for_instrument(db_session, a), writer.ensure_for_instrument(db_session, b)
    user, _ = _as(db_session, "wlid-keep")
    kept = _row(db_session, user, "WLIDKEEP", security_id=sid_b)  # a value already present is left alone
    unknown = _row(db_session, user, "WLIDNOBODY")  # no such stock: stays empty
    before = _securities(db_session)
    first = watchlist_identity.backfill_watchlist_security_ids(db_session)
    second = watchlist_identity.backfill_watchlist_security_ids(db_session)
    assert kept.security_id == sid_b and sid_a != sid_b
    assert unknown.security_id is None
    assert _securities(db_session) == before  # no security is created
    assert first["unresolved"] >= 1 and second["resolved"] == 0


def test_the_cli_command_runs_the_backfill_and_prints_the_counts(db_session, monkeypatch, capsys):
    from swing_trade_ml import cli
    from swing_trade_ml.db import session as db_session_mod

    @contextmanager
    def scope():
        yield db_session

    monkeypatch.setattr(db_session_mod, "session_scope", scope)
    user, _ = _as(db_session, "wlid-cli")
    _row(db_session, user, "WLIDCLINONE")
    assert cli.cmd_backfill_watchlist_ids(argparse.Namespace()) == 0
    out = capsys.readouterr().out
    assert "resolved" in out and "unresolved" in out
    assert cli.build_parser().parse_args(["backfill-watchlist-ids"]).func is cli.cmd_backfill_watchlist_ids


# ------------------------------------------------------------------------------- strategy stop label


def _strategy_out(strategy_type, stop_loss_pct=None, params=None):
    return StrategyOut(
        id=1,
        name="x",
        description=None,
        strategy_type=strategy_type,
        params=params or {},
        symbols=[],
        is_active=True,
        mode="paper",
        max_positions=None,
        capital_allocation=None,
        stop_loss_pct=stop_loss_pct,
        take_profit_pct=None,
        max_daily_buys=None,
        execution_mode="auto",
        allow_pyramiding=False,
        created_at=datetime(2026, 12, 8, tzinfo=UTC),
    )


def test_ml_swing_shows_the_settled_stop_not_the_stored_column():
    out = _strategy_out("ml_swing", stop_loss_pct=0.09)
    assert out.effective_stop_loss_pct == settings.ML_STOP_RETURN_PCT == 0.04
    assert out.stop_loss_pct == 0.09  # the stored value is still returned as stored


@pytest.mark.parametrize(("stored", "expected"), [(0.03, 0.03), (None, settings.DEFAULT_STOP_LOSS_PCT)])
def test_sma_crossover_shows_its_stored_stop_or_the_default(stored, expected):
    assert _strategy_out("sma_crossover", stop_loss_pct=stored).effective_stop_loss_pct == expected


def test_long_term_value_shows_its_params_stop_over_its_class_default():
    assert _strategy_out("long_term_value").effective_stop_loss_pct == 0.20
    assert _strategy_out("long_term_value", params={"stop_loss_pct": 0.15}).effective_stop_loss_pct == 0.15


def test_a_strategy_that_sets_each_stop_per_decision_shows_none():
    assert _strategy_out("brain", stop_loss_pct=0.09).effective_stop_loss_pct is None


def test_the_strategies_api_returns_the_effective_stop(client, db_session):
    from swing_trade_ml.db.models.trading import Strategy

    _, h = _as(db_session, "wlid-owner", role="owner")
    db_session.add(Strategy(name="wlid-ml", strategy_type="ml_swing", stop_loss_pct=0.09, params={}))
    db_session.flush()
    resp = client.get("/api/v1/strategies", headers=h)
    assert resp.status_code == 200, resp.text
    rows = resp.json()
    mine = [s for s in rows if s["name"] == "wlid-ml"]
    assert mine and mine[0]["effective_stop_loss_pct"] == 0.04
