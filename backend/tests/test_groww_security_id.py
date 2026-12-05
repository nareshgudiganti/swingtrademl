# ruff: noqa: E501 (long lines in test code)
"""Groww on the security master (#715 G1). All data is fictional.

One holding, its fills and its tracker row resolve to the SAME security_id; unknown or conflicting stocks stay
NULL (still shown, still counted); the backfill is idempotent and changes nothing else.
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import inspect, select, text

from identity_fixtures import instrument, seed_renamed_stock
from swing_trade_ml.db import models  # noqa: F401 - registers the mappers
from swing_trade_ml.db.base import Base
from swing_trade_ml.db.models.groww import (
    MATCH_CONFIRMED,
    SYNC_COMPLETE,
    GrowwFill,
    GrowwHolding,
    GrowwSync,
    StockAlias,
)
from swing_trade_ml.db.models.identity import SecurityAlias
from swing_trade_ml.db.models.session import User
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem
from swing_trade_ml.services.groww import apply as gapply
from swing_trade_ml.services.groww import fills as gfills
from swing_trade_ml.services.groww import security as gsec
from swing_trade_ml.services.groww import sync as gsync
from swing_trade_ml.services.identity import PROVIDER_GROWW, writer

ISIN_A, ISIN_B, ISIN_UNKNOWN = "INE000F01011", "INE000F01029", "INE000F01037"
SYNC_START = datetime(2026, 11, 20, 20, 0, tzinfo=UTC)
VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"


@pytest.fixture()
def user(db_session):
    u = User(username="g1-owner", hashed_password="x", is_active=True, role="owner", plan="free")
    db_session.add(u)
    db_session.flush()
    return u


def _stock(db, symbol, isin=None):
    """An instrument with its security (token alias + symbol history), optionally with an ISIN."""
    inst = instrument(db, symbol)
    sid = writer.ensure_for_instrument(db, inst)
    if isin:
        writer.attach_isin(db, sid, isin)
    return inst, sid


def _sync(db):
    s = GrowwSync(
        started_at=SYNC_START,
        finished_at=SYNC_START.replace(minute=1),
        trigger="manual",
        status=SYNC_COMPLETE,
        holdings_count=1,
    )
    db.add(s)
    db.flush()
    return s


def _raw_fill(isin, trade_id, symbol="X-EQ", side="BUY"):
    return {
        "groww_trade_id": trade_id,
        "groww_order_id": "o" + trade_id,
        "isin": isin,
        "trading_symbol": symbol,
        "transaction_type": side,
        "product": "CNC",
        "quantity": 3,
        "price": 100.0,
        "trade_date_time": "2026-11-20T10:00:00",
        "trade_status": "EXECUTED",
    }


def test_holding_fill_and_tracker_row_share_one_security(db_session, user):
    _inst, sid = _stock(db_session, "G1ALPHA", ISIN_A)
    sync = _sync(db_session)
    gsync._store_rows(
        db_session,
        sync,
        [{"isin": ISIN_A, "trading_symbol": "G1ALPHA-EQ", "quantity": 4, "average_price": 50.0}],
    )
    gfills.store_fills(db_session, sync.id, [_raw_fill(ISIN_A, "t1", "G1ALPHA-EQ")])
    holding = db_session.scalar(select(GrowwHolding).where(GrowwHolding.sync_id == sync.id))
    fill = db_session.scalar(select(GrowwFill).where(GrowwFill.groww_trade_id == "t1"))
    assert holding.match_state == MATCH_CONFIRMED  # exact symbol match is auto-confirmed
    gapply.apply_sync(db_session, sync, user_id=user.id)
    item = db_session.scalar(select(UserWatchlistItem).where(UserWatchlistItem.symbol == "G1ALPHA"))
    assert holding.security_id == fill.security_id == item.security_id == sid


def test_symbol_rename_keeps_the_same_security_and_old_symbol_resolves_for_its_dates(db_session):
    renamed = seed_renamed_stock(db_session)
    writer.attach_isin(db_session, renamed.security_id, ISIN_B)
    # By ISIN, whatever the symbol is now; the tracker's symbol (old or new) resolves too.
    assert gsec.security_for_groww(db_session, isin=ISIN_B) == renamed.security_id
    assert gsec.security_for_groww(db_session, isin=None, symbol=renamed.new_symbol) == renamed.security_id
    assert (
        gsec.security_for_groww(
            db_session, isin=ISIN_B, symbol=renamed.old_symbol, on_date=renamed.last_old_day
        )
        == renamed.security_id
    )
    # The old symbol does not name this stock after the rename: it is not guessed.
    assert (
        gsec.security_for_groww(db_session, isin=None, symbol=renamed.old_symbol, on_date=renamed.renamed_on)
        is None
    )


def test_unknown_isin_stays_unresolved_still_syncs_and_shows(db_session, user):
    sync = _sync(db_session)
    before = db_session.scalar(text("select count(*) from securities"))
    gsync._store_rows(
        db_session,
        sync,
        [{"isin": ISIN_UNKNOWN, "trading_symbol": "NOSUCHFX-EQ", "quantity": 7, "average_price": 10.0}],
    )
    gfills.store_fills(db_session, sync.id, [_raw_fill(ISIN_UNKNOWN, "t2", "NOSUCHFX-EQ")])
    holding = db_session.scalar(select(GrowwHolding).where(GrowwHolding.sync_id == sync.id))
    fill = db_session.scalar(select(GrowwFill).where(GrowwFill.groww_trade_id == "t2"))
    assert (
        holding.security_id is None
        and holding.quantity == 7
        and fill.security_id is None
        and fill.quantity == 3
    )
    assert gsec.explain(db_session, isin=ISIN_UNKNOWN)[1] == gsec.REASON_NOT_RECOGNISED
    assert db_session.scalar(text("select count(*) from securities")) == before  # nothing created
    assert gsec.security_for_groww(db_session, isin="NOT-AN-ISIN") is None  # malformed: never guessed


def test_two_identifiers_for_different_securities_is_a_conflict_not_a_pick(db_session):
    inst_a, sid_a = _stock(db_session, "G1CONFA", ISIN_A)
    inst_b, sid_b = _stock(db_session, "G1CONFB")
    assert sid_a != sid_b
    assert gsec.explain(db_session, isin=ISIN_A, instrument_id=inst_b.id) == (None, gsec.REASON_CONFLICT)
    assert gsec.explain(db_session, isin=ISIN_A, symbol="G1CONFB") == (None, gsec.REASON_CONFLICT)
    assert gsec.explain(db_session, isin=ISIN_A, instrument_id=inst_a.id) == (sid_a, None)


def test_owner_confirmation_records_groww_alias_and_fills_empty_ids_only(db_session, user):
    inst, sid = _stock(db_session, "G1CONFIRM")  # security has no ISIN yet
    sync = _sync(db_session)
    db_session.add(
        GrowwHolding(
            sync_id=sync.id,
            isin=ISIN_B,
            trading_symbol="ODDNAME",
            quantity=2,
            average_price=9.0,
            match_state="needs_matching",
        )
    )
    gfills.store_fills(db_session, sync.id, [_raw_fill(ISIN_B, "t3", "ODDNAME")])
    db_session.flush()
    gapply.confirm_match(db_session, user_id=user.id, isin=ISIN_B, instrument_id=inst.id)
    alias = db_session.scalar(
        select(SecurityAlias).where(
            SecurityAlias.provider == PROVIDER_GROWW, SecurityAlias.external_id == ISIN_B
        )
    )
    assert alias is not None and alias.security_id == sid
    assert db_session.scalar(select(GrowwHolding.security_id).where(GrowwHolding.isin == ISIN_B)) == sid
    assert db_session.scalar(select(GrowwFill.security_id).where(GrowwFill.groww_trade_id == "t3")) == sid
    assert (
        db_session.scalar(select(StockAlias.instrument_id).where(StockAlias.external_id == ISIN_B)) == inst.id
    )  # history table untouched


def _seed_old_rows(db, user):
    """Pre-migration style rows: security_id empty everywhere."""
    _inst_a, sid_a = _stock(db, "G1BACKA", ISIN_A)
    inst_b, _sid_b = _stock(db, "G1BACKB")
    inst_c, _ = _stock(db, "G1BACKC")
    sync = _sync(db)
    holdings = [
        GrowwHolding(
            sync_id=sync.id,
            isin=ISIN_A,
            trading_symbol="G1BACKA",
            quantity=1,
            average_price=1.5,
            match_state=MATCH_CONFIRMED,
        ),
        GrowwHolding(
            sync_id=sync.id,
            isin=ISIN_UNKNOWN,
            trading_symbol="ZZ",
            quantity=2,
            average_price=2.5,
            match_state="needs_matching",
        ),
        GrowwHolding(
            sync_id=sync.id,
            isin=ISIN_B,
            trading_symbol="G1BACKB",
            quantity=3,
            average_price=3.5,
            instrument_id=inst_b.id,
            match_state=MATCH_CONFIRMED,
        ),
    ]
    db.add_all(holdings)
    # ISIN_A belongs to G1BACKA but this holding says it is the instrument G1BACKC: conflict.
    holdings.append(
        GrowwHolding(
            sync_id=sync.id,
            isin=ISIN_A,
            trading_symbol="G1BACKC",
            quantity=4,
            average_price=4.5,
            instrument_id=inst_c.id,
            match_state=MATCH_CONFIRMED,
        )
    )
    db.add(holdings[-1])
    for i, isin in enumerate((ISIN_A, ISIN_UNKNOWN)):
        db.add(
            GrowwFill(
                groww_trade_id=f"old{i}",
                groww_order_id="o",
                isin=isin,
                trading_symbol="S",
                side="BUY",
                product="CNC",
                quantity=1 + i,
                price=10.0,
                traded_at=SYNC_START,
                trade_date=date(2026, 11, 21),
            )
        )
    db.add(
        UserWatchlistItem(
            user_id=user.id,
            symbol="G1BACKA",
            source="groww",
            groww_isin=ISIN_A,
            quantity=1,
            buy_price=1.5,
            added_at=SYNC_START,
        )
    )
    db.add(
        UserWatchlistItem(
            user_id=user.id, symbol="G1BACKB", source="manual", quantity=1, buy_price=1.5, added_at=SYNC_START
        )
    )  # not Groww: left alone
    db.flush()
    return sid_a


def _snapshot(db):
    return (
        db.execute(
            text(
                "select id, isin, quantity, average_price, instrument_id, match_state from groww_holdings order by id"
            )
        ).all(),
        db.execute(
            text(
                "select id, groww_trade_id, isin, quantity, price, trade_date, sale_id, item_id from groww_fills order by id"
            )
        ).all(),
        db.execute(
            text(
                "select id, symbol, quantity, buy_price, added_at, held_state from user_watchlist_items order by id"
            )
        ).all(),
    )


def test_backfill_resolves_what_it_can_is_idempotent_and_changes_nothing_else(db_session, user):
    sid_a = _seed_old_rows(db_session, user)
    before = _snapshot(db_session)
    first = gsec.backfill_security_ids(db_session)
    after_first = _snapshot(db_session)
    second = gsec.backfill_security_ids(db_session)
    assert before == after_first == _snapshot(db_session)  # nothing but security_id moved, and not on a rerun
    assert (first["holdings_resolved"], first["holdings_unresolved"], first["holdings_conflict"]) == (2, 2, 1)
    assert (first["fills_resolved"], first["fills_unresolved"]) == (1, 1)
    assert (first["items_resolved"], first["items_unresolved"]) == (1, 0)
    assert (
        second["holdings_resolved"] == 0 and second["fills_resolved"] == 0 and second["items_resolved"] == 0
    )
    ids = db_session.execute(
        text("select isin, instrument_id is null as noinst, security_id from groww_holdings order by id")
    ).all()
    assert ids[0][2] == sid_a and ids[1][2] is None and ids[3][2] is None  # unknown and conflicting stay NULL
    assert (
        db_session.scalar(select(UserWatchlistItem.security_id).where(UserWatchlistItem.symbol == "G1BACKA"))
        == sid_a
    )
    assert (
        db_session.scalar(select(UserWatchlistItem.security_id).where(UserWatchlistItem.symbol == "G1BACKB"))
        is None
    )


def test_backfill_never_overwrites_a_value(db_session, user):
    sid_a = _seed_old_rows(db_session, user)
    other = writer.create_security(db_session, name="Other Fixture Ltd")
    db_session.execute(
        text("update user_watchlist_items set security_id = :s where symbol = 'G1BACKA'"), {"s": other}
    )
    gsec.backfill_security_ids(db_session)
    assert (
        db_session.scalar(select(UserWatchlistItem.security_id).where(UserWatchlistItem.symbol == "G1BACKA"))
        == other
    )
    assert other != sid_a


def test_tracker_api_helper_flags_unresolved_groww_rows_only(db_session):
    from swing_trade_ml.api.v1.endpoints import my_watchlist as endpoint

    _inst, sid = _stock(db_session, "G1APIA", ISIN_A)
    resolved = UserWatchlistItem(
        user_id=1,
        symbol="G1APIA",
        source="groww",
        groww_isin=ISIN_A,
        security_id=sid,
        quantity=5,
        added_at=SYNC_START,
    )
    lost = UserWatchlistItem(
        user_id=1, symbol="G1APIB", source="groww", groww_isin=ISIN_UNKNOWN, quantity=6, added_at=SYNC_START
    )
    manual = UserWatchlistItem(user_id=1, symbol="G1APIC", quantity=1, added_at=SYNC_START)
    assert endpoint._identity_state(db_session, resolved) == (False, None)
    assert endpoint._identity_state(db_session, lost) == (True, "not_recognised")
    assert endpoint._identity_state(db_session, manual) == (False, None)


# --- the migration ------------------------------------------------------------------------------------------


def _migration():
    path = next(VERSIONS.glob("*_groww_security_id.py"))
    spec = importlib.util.spec_from_file_location("groww_security_id_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def schema(db_engine):
    connection = db_engine.connect()
    transaction = connection.begin()
    name = "mig_groww_secid_test"
    connection.execute(text(f'DROP SCHEMA IF EXISTS "{name}" CASCADE'))
    connection.execute(text(f'CREATE SCHEMA "{name}"'))
    connection.execute(text(f'SET LOCAL search_path TO "{name}"'))
    Base.metadata.create_all(connection)
    try:
        yield connection, name
    finally:
        transaction.rollback()
        connection.close()


def _run(connection, fn):
    with Operations.context(MigrationContext.configure(connection)):
        fn()


def _cols(connection, name, table):
    return {c["name"]: c for c in inspect(connection).get_columns(table, schema=name)}


def test_migration_downgrade_then_upgrade_is_additive_and_keeps_every_row(schema):
    connection, name = schema
    migration = _migration()
    assert (migration.revision, migration.down_revision) == ("growwsecid01", "simulation03")
    _run(connection, migration.downgrade)
    for table in migration.TABLES:
        assert "security_id" not in _cols(connection, name, table)
    connection.execute(
        text(
            "insert into securities (id, isin, name, status) values (9001, :i, 'Fiction Mig Ltd', 'active')"
        ),
        {"i": ISIN_A},
    )
    connection.execute(
        text(
            "insert into groww_syncs (id, started_at, trigger, status) values (9001, now(), 'manual', 'complete')"
        )
    )
    connection.execute(
        text(
            "insert into groww_holdings (sync_id, isin, quantity, average_price, match_state) values (9001, :a, 2, 5.0, 'needs_matching'), (9001, :u, 3, 6.0, 'needs_matching')"
        ),
        {"a": ISIN_A, "u": ISIN_UNKNOWN},
    )
    connection.execute(
        text(
            "insert into groww_fills (groww_trade_id, groww_order_id, isin, side, quantity, price, traded_at, trade_date) values ('m1', 'o', :a, 'BUY', 1, 9.0, now(), current_date)"
        ),
        {"a": ISIN_A},
    )
    _run(connection, migration.upgrade)
    for table in migration.TABLES:
        col = _cols(connection, name, table)["security_id"]
        assert col["nullable"] is True
    # DDL only (#715 review): the upgrade keeps every row and value and links nothing; the first sync does.
    got = connection.execute(text("select isin, security_id, quantity from groww_holdings order by id")).all()
    assert got == [(ISIN_A, None, 2.0), (ISIN_UNKNOWN, None, 3.0)]
    assert connection.execute(text("select security_id, quantity, price from groww_fills")).all() == [
        (None, 1.0, 9.0)
    ]


def test_migration_upgrade_on_empty_tables_is_clean(schema):
    connection, _name = schema
    migration = _migration()
    _run(connection, migration.downgrade)
    _run(connection, migration.upgrade)
    assert connection.execute(text("select count(*) from groww_holdings")).scalar() == 0


# --- review fixes (#715) ------------------------------------------------------------------------------------


def test_backfill_never_links_through_an_unconfirmed_suggestion(db_session, user):
    """A suggested match (one exact NSE symbol, not confirmed) must not give a security: wrong beats NULL."""
    inst, _sid = _stock(db_session, "G1SUGG")
    sync = _sync(db_session)
    row = GrowwHolding(
        sync_id=sync.id,
        isin=ISIN_UNKNOWN,
        trading_symbol="G1SUGG",
        quantity=5,
        average_price=7.0,
        instrument_id=inst.id,
        match_state="suggested",
    )
    db_session.add(row)
    db_session.flush()
    gsec.backfill_security_ids(db_session)
    db_session.refresh(row)
    assert row.security_id is None


def test_every_sync_runs_the_backfill_and_a_backfill_failure_never_fails_the_sync(
    db_session, user, monkeypatch
):
    sid_a = _seed_old_rows(db_session, user)
    monkeypatch.setattr(db_session, "commit", db_session.flush)
    gsync._backfill_security_safely(db_session)
    linked = db_session.scalar(
        select(GrowwHolding.security_id).where(
            GrowwHolding.isin == ISIN_A, GrowwHolding.trading_symbol == "G1BACKA"
        )
    )
    assert linked == sid_a

    def boom(db, **kw):
        raise RuntimeError("identity store down")

    monkeypatch.setattr(gsec, "backfill_security_ids", boom)
    monkeypatch.setattr(db_session, "rollback", lambda: None)
    gsync._backfill_security_safely(db_session)  # logged, not raised
