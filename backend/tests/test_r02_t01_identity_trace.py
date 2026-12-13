# ruff: noqa: E501 (long lines in test code)
"""R02-T01 audit trace: one fictional stock through a rename, lookup, history and the views (evidence only).

Flow A, the path #389/#390/#476 built: the exchange renames OLD -> NEW and Kite keeps the token. The real instrument
sync renames the row by token, the nightly link (`ensure_for_instrument`) closes the old symbol, and every view
adapter answers the same `security_id`.

Flow B, the gap: the same rename, but the dump carries a NEW token for the NEW symbol. Nothing links the two, so a
second instrument row and a second permanent identity appear, and the history splits. The strict xfail is the
desired behaviour; it flips to a failure (XPASS) once a fix lands, so the marker must then be removed.

R02-T04 (#960) closed the gap with an explicit owner step, `writer.link_rename` (admin `link-rename`): the desired
test now runs it before the nightly, and its xfail marker is gone. The refusal case is covered below.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.identity import Security, SecurityAlias, SecuritySymbol
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.services import ingestion
from swing_trade_ml.services.identity import consumers, get_ref, intelligence_reads, ledger, resolve, writer

TODAY = datetime.now(IST).date()  # `ensure_for_instrument` starts a seen rename on today's IST date
OLD_DAY = TODAY - timedelta(days=7)  # a session under the old symbol
NAME = "R02 Trace Fixture Ltd"


def _row(token: int, symbol: str) -> dict:
    return {
        "instrument_token": token,
        "exchange_token": token // 256,
        "tradingsymbol": symbol,
        "name": NAME,
        "exchange": "NSE",
        "segment": "NSE",
        "instrument_type": "EQ",
        "lot_size": 1,
        "tick_size": 0.05,
    }


def _sync(db, monkeypatch, *rows: dict) -> None:
    monkeypatch.setattr(ingestion, "kite_broker", SimpleNamespace(get_instruments=lambda exchange: list(rows)))
    with db.begin_nested():
        ingestion.sync_instruments(db)
    db.expire_all()


def _candle(db, instrument_id: int, day: date) -> None:
    db.add(
        Candle(
            instrument_id=instrument_id,
            interval="day",
            ts=datetime(day.year, day.month, day.day, tzinfo=IST).astimezone(UTC),
            open=100.0,
            high=101.0,
            low=99.0,
            close=100.5,
            volume=1000,
        )
    )
    db.flush()


def _inst(db, symbol: str) -> Instrument | None:
    return db.scalar(select(Instrument).where(Instrument.exchange == "NSE", Instrument.tradingsymbol == symbol))


def _seed_old(db, monkeypatch, token: int, old: str) -> tuple[int, Instrument]:
    """Before the rename: the stock is listed as OLD, linked by the nightly, with one candle and one score."""
    _sync(db, monkeypatch, _row(token, old))
    inst = _inst(db, old)
    sid = writer.ensure_for_instrument(db, inst)
    _candle(db, inst.id, OLD_DAY)
    ledger.append_score(db, security_id=sid, session_date=OLD_DAY, source="v1_scan", score=0.7, horizon_days=5)
    return sid, inst


def test_flow_a_rename_same_token_keeps_one_identity_in_every_view(db_session, monkeypatch):
    db = db_session
    sid, inst = _seed_old(db, monkeypatch, 402_101, "R02OLDA")

    _sync(db, monkeypatch, _row(402_101, "R02NEWA"))  # rename: same token
    renamed = _inst(db, "R02NEWA")
    assert renamed is not None and renamed.id == inst.id and _inst(db, "R02OLDA") is None
    assert writer.ensure_for_instrument(db, renamed) == sid  # the nightly link closes OLD, opens NEW today
    _candle(db, renamed.id, TODAY)
    ledger.append_score(db, security_id=sid, session_date=TODAY, source="v1_scan", score=0.8, horizon_days=5)

    # Lookup
    assert resolve(db, symbol="R02OLDA", on_date=OLD_DAY) == sid
    assert resolve(db, symbol="R02NEWA", on_date=TODAY) == sid
    assert resolve(db, symbol="R02OLDA", on_date=TODAY) is None  # the old symbol is not today's
    assert resolve(db, token=402_101) == sid
    assert get_ref(db, sid, on_date=OLD_DAY).symbol == "R02OLDA"
    assert get_ref(db, sid, on_date=TODAY).symbol == "R02NEWA"

    # History: one instrument row holds both candles, one security holds both scores
    assert db.scalar(select(func.count()).select_from(Candle).where(Candle.instrument_id == inst.id)) == 2
    assert [r.session_date for r in ledger.history(db, sid, horizon_days=5)] == [OLD_DAY, TODAY]
    assert [s for s, *_ in intelligence_reads.symbol_history(db, [sid])[sid]] == ["R02OLDA", "R02NEWA"]

    # Views: Discover/Portfolio/candles (instrument id), watchlist/Groww/fills (symbol on the row's day), Brain/Reports
    assert consumers.security_for_instrument(db, inst.id) == sid
    assert consumers.security_for_instruments(db, [inst.id]) == {inst.id: sid}
    assert consumers.security_for_symbol(db, "R02OLDA", on=OLD_DAY) == sid  # a row written before the rename
    assert consumers.security_for_symbol(db, "R02NEWA", on=TODAY) == sid
    assert intelligence_reads.instrument_ids_for(db, [sid]) == {sid: [inst.id]}


def test_flow_b_rename_with_new_token_today_splits_identity_and_history(db_session, monkeypatch):
    """What happens NOW (the gap, recorded so the evidence is exact)."""
    db = db_session
    sid, inst = _seed_old(db, monkeypatch, 402_201, "R02OLDB")

    _sync(db, monkeypatch, _row(402_299, "R02NEWB"))  # rename AND a new token in the same dump
    old_row, new_row = _inst(db, "R02OLDB"), _inst(db, "R02NEWB")
    assert old_row is not None and old_row.id == inst.id and old_row.is_active  # old row stays, still "active"
    assert new_row is not None and new_row.id != inst.id  # a second instrument row for the same company

    new_sid = writer.ensure_for_instrument(db, new_row)  # what the nightly does with every instrument
    assert new_sid != sid  # a SECOND permanent identity for the same company
    assert db.get(Security, new_sid).successor_of_id is None  # and nothing links it to the first

    _candle(db, new_row.id, TODAY)
    assert resolve(db, symbol="R02OLDB", on_date=OLD_DAY) == sid
    assert resolve(db, symbol="R02NEWB", on_date=TODAY) == new_sid
    assert consumers.security_for_symbol(db, "R02OLDB", on=OLD_DAY) != consumers.security_for_symbol(
        db, "R02NEWB", on=TODAY
    )  # a watchlist row saved before the rename and one saved after name two different stocks
    assert [r.session_date for r in ledger.history(db, new_sid, horizon_days=5)] == []  # old scores not on the new id
    assert intelligence_reads.instrument_ids_for(db, [new_sid]) == {new_sid: [new_row.id]}  # the new id's chart has none of the old candles


def test_flow_b_desired_rename_with_new_token_keeps_one_identity(db_session, monkeypatch):
    """R02-T04 (#960): the owner links the rename with `link_rename`; the nightly then keeps one identity."""
    db = db_session
    sid, old_row = _seed_old(db, monkeypatch, 402_301, "R02OLDC")
    _sync(db, monkeypatch, _row(402_399, "R02NEWC"))
    writer.link_rename(db, sid, _inst(db, "R02NEWC"), TODAY)
    assert writer.ensure_for_instrument(db, _inst(db, "R02NEWC")) == sid

    # Lookup: OLD on an old day, NEW today, the old token and the new token are one security
    new_row = _inst(db, "R02NEWC")
    assert resolve(db, symbol="R02OLDC", on_date=OLD_DAY) == sid
    assert resolve(db, symbol="R02NEWC", on_date=TODAY) == sid
    assert resolve(db, token=402_301) == sid
    assert resolve(db, token=402_399) == sid
    # History: the old score and both instrument rows are reachable from that id
    assert [r.session_date for r in ledger.history(db, sid, horizon_days=5)] == [OLD_DAY]
    assert sorted(intelligence_reads.instrument_ids_for(db, [sid])[sid]) == sorted([old_row.id, new_row.id])
    assert consumers.security_for_symbol(db, "R02OLDC", on=OLD_DAY) == consumers.security_for_symbol(
        db, "R02NEWC", on=TODAY
    )


def test_link_rename_moves_the_token_from_an_unscored_second_security_the_nightly_made(db_session, monkeypatch):
    """The usual order: the nightly already made a second security for the new token before the owner links."""
    db = db_session
    sid, old_row = _seed_old(db, monkeypatch, 402_401, "R02OLDD")
    _sync(db, monkeypatch, _row(402_499, "R02NEWD"))
    new_row = _inst(db, "R02NEWD")
    stray = writer.ensure_for_instrument(db, new_row)
    assert stray != sid

    writer.link_rename(db, sid, new_row, TODAY)
    writer.link_rename(db, sid, new_row, TODAY)  # idempotent

    assert resolve(db, token=402_499) == sid
    assert resolve(db, symbol="R02NEWD", on_date=TODAY) == sid
    assert resolve(db, symbol="R02NEWD", on_date=OLD_DAY) is None  # NEW never meant the stray id, or anyone, back then
    assert db.get(Security, stray) is not None  # a security is never deleted; its id is not reused
    assert writer.ensure_for_instrument(db, new_row) == sid
    assert sorted(intelligence_reads.instrument_ids_for(db, [sid])[sid]) == sorted([old_row.id, new_row.id])


def test_link_rename_refuses_when_the_new_token_already_holds_scored_history_and_writes_nothing(db_session, monkeypatch):
    db = db_session
    sid, old_row = _seed_old(db, monkeypatch, 402_501, "R02OLDE")
    _sync(db, monkeypatch, _row(402_599, "R02NEWE"))
    new_row = _inst(db, "R02NEWE")
    other = writer.ensure_for_instrument(db, new_row)
    ledger.append_score(db, security_id=other, session_date=TODAY, source="v1_scan", score=0.6, horizon_days=5)
    db.flush()

    def snapshot():
        db.expire_all()
        return (
            db.execute(select(SecurityAlias.provider, SecurityAlias.external_id, SecurityAlias.security_id).order_by(SecurityAlias.id)).all(),
            db.execute(select(SecuritySymbol.security_id, SecuritySymbol.symbol, SecuritySymbol.valid_from, SecuritySymbol.valid_to).order_by(SecuritySymbol.id)).all(),
            db.execute(select(Instrument.id, Instrument.security_id).where(Instrument.id.in_([old_row.id, new_row.id])).order_by(Instrument.id)).all(),
        )

    before = snapshot()
    with pytest.raises(writer.IdentityConflictError, match="history"):
        writer.link_rename(db, sid, new_row, TODAY)
    assert snapshot() == before  # nothing written: not the alias, not the symbol close, not the instrument links
    assert resolve(db, symbol="R02OLDE", on_date=TODAY) == sid  # OLD is still the open symbol
    assert resolve(db, token=402_599) == other
