# ruff: noqa: E501 (long lines in test code)
"""R02-T01 acceptance: a rename that also changes the Kite token, joined by the documented admin step.

The trace tests (`test_r02_t01_identity_trace.py`) prove the writer-level flow and the `score_ledger` refusal.
These add what they leave out, end to end through `admin link-rename`:

1. the usual order (the nightly already made a stray second security for the new token), then the admin step,
   then the nightly again: both tokens and each symbol on its own dates resolve to one id, and the old score
   and the candles of both instrument rows are reachable from it;
2. a conflicting duplicate with `horizon_records` (the second approved refusal rule) is refused with nothing
   written, through the writer and through the admin command (exit 1, "refused, nothing saved").

Fictional symbols and tokens only; a local `_test` database.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from swing_trade_ml.brain.horizons.workflow import HorizonRecord
from swing_trade_ml.db.models.horizon import HorizonRecordRow
from swing_trade_ml.db.models.identity import ScoreLedger, Security, SecurityAlias, SecuritySymbol
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.services import horizon_records as hr
from swing_trade_ml.services.identity import (
    admin,
    consumers,
    get_ref,
    intelligence_reads,
    ledger,
    resolve,
    writer,
)
from test_identity_admin import TEST_URL, _Proxy
from test_r02_t01_identity_trace import OLD_DAY, TODAY, _candle, _inst, _row, _seed_old, _sync


@pytest.fixture()
def cli(db_session, monkeypatch):
    import swing_trade_ml.db.session as session_module

    monkeypatch.setattr(session_module, "SessionLocal", lambda: _Proxy(db_session))
    return lambda *argv: admin.main(list(argv), database_url=TEST_URL, environ={})


def _link_args(old: str, new: str) -> tuple[str, ...]:
    return ("link-rename", "--old", old, "--new", new, "--from", TODAY.isoformat())


def _snapshot(db, *security_ids: int, instrument_ids: tuple[int, ...]):
    db.expire_all()
    sids = list(security_ids)
    return (
        db.scalar(select(func.count()).select_from(Security)),
        db.execute(
            select(SecurityAlias.provider, SecurityAlias.external_id, SecurityAlias.security_id).order_by(
                SecurityAlias.id
            )
        ).all(),
        db.execute(
            select(
                SecuritySymbol.security_id,
                SecuritySymbol.symbol,
                SecuritySymbol.valid_from,
                SecuritySymbol.valid_to,
            ).order_by(SecuritySymbol.id)
        ).all(),
        db.execute(
            select(Instrument.id, Instrument.security_id)
            .where(Instrument.id.in_(instrument_ids))
            .order_by(Instrument.id)
        ).all(),
        db.execute(
            select(ScoreLedger.security_id, func.count())
            .where(ScoreLedger.security_id.in_(sids))
            .group_by(ScoreLedger.security_id)
            .order_by(ScoreLedger.security_id)
        ).all(),
        db.execute(
            select(HorizonRecordRow.security_id, func.count())
            .where(HorizonRecordRow.security_id.in_(sids))
            .group_by(HorizonRecordRow.security_id)
            .order_by(HorizonRecordRow.security_id)
        ).all(),
    )


def test_admin_link_rename_after_the_nightly_made_a_stray_keeps_one_id_with_all_history(
    db_session, monkeypatch, cli, capsys
):
    db = db_session
    sid, old_row = _seed_old(db, monkeypatch, 403_101, "R02ACCOLD")  # OLD: one candle and one score
    _sync(db, monkeypatch, _row(403_199, "R02ACCNEW"))  # the dump: new symbol AND new token
    new_row = _inst(db, "R02ACCNEW")
    stray = writer.ensure_for_instrument(db, new_row)  # the nightly ran before the owner did
    assert stray != sid
    _candle(db, new_row.id, TODAY)  # today's candle landed on the new instruments row

    assert cli(*_link_args("R02ACCOLD", "R02ACCNEW")) == 0  # the documented owner step
    assert "link-rename: " in capsys.readouterr().out
    db.expire_all()
    assert writer.ensure_for_instrument(db, _inst(db, "R02ACCNEW")) == sid  # the next nightly keeps it
    # The 5-day nightly (`horizon_nightly._link`) skips any instrument whose token already resolves, so it never
    # re-links the leftover OLD row. A direct re-link of that row is covered below (#982).

    # Both tokens, and each symbol on its own dates, are one permanent id
    assert resolve(db, token=403_101) == sid
    assert resolve(db, token=403_199) == sid
    assert resolve(db, symbol="R02ACCOLD", on_date=OLD_DAY) == sid
    assert resolve(db, symbol="R02ACCNEW", on_date=TODAY) == sid
    assert resolve(db, symbol="R02ACCOLD", on_date=TODAY) is None
    assert resolve(db, symbol="R02ACCNEW", on_date=OLD_DAY) is None
    assert get_ref(db, sid, on_date=OLD_DAY).symbol == "R02ACCOLD"
    assert get_ref(db, sid, on_date=TODAY).symbol == "R02ACCNEW"
    assert (
        consumers.security_for_symbol(db, "R02ACCOLD", on=OLD_DAY)
        == consumers.security_for_symbol(db, "R02ACCNEW", on=TODAY)
        == sid
    )

    # Existing history is still reachable from that id: the old score, both rows' candles, both symbols
    assert [r.session_date for r in ledger.history(db, sid, horizon_days=5)] == [OLD_DAY]
    inst_ids = intelligence_reads.instrument_ids_for(db, [sid])[sid]
    assert sorted(inst_ids) == sorted([old_row.id, new_row.id])
    assert db.scalar(select(func.count()).select_from(Candle).where(Candle.instrument_id.in_(inst_ids))) == 2
    assert [s for s, *_ in intelligence_reads.symbol_history(db, [sid])[sid]] == ["R02ACCOLD", "R02ACCNEW"]

    # The stray stays as an empty shell: never deleted, so its id is never reused
    assert db.get(Security, stray) is not None
    assert (
        db.scalar(select(func.count()).select_from(SecurityAlias).where(SecurityAlias.security_id == stray))
        == 0
    )
    assert (
        db.scalar(select(func.count()).select_from(SecuritySymbol).where(SecuritySymbol.security_id == stray))
        == 0
    )


def _duplicate_with_horizon_history(db, monkeypatch, token: int, old: str, new: str):
    sid, old_row = _seed_old(db, monkeypatch, token, old)
    _sync(db, monkeypatch, _row(token + 98, new))
    new_row = _inst(db, new)
    other = writer.ensure_for_instrument(db, new_row)
    record = HorizonRecord(
        decision_horizon=5,
        symbol=new,
        input_session=TODAY,
        evaluation_due_session=TODAY + timedelta(days=5),
        decision="WATCH",
        reason="fixture",
        model_name="m5",
        model_version="v1",
        score=0.6,
        input_close=100.0,
    )
    assert hr.save_record(db, record, security_id=other, model_id=1).created
    db.flush()
    return sid, other, old_row, new_row


def test_writer_refuses_a_duplicate_with_horizon_history_and_writes_nothing(db_session, monkeypatch):
    db = db_session
    sid, other, old_row, new_row = _duplicate_with_horizon_history(
        db, monkeypatch, 403_201, "R02ACCOLDH", "R02ACCNEWH"
    )
    before = _snapshot(db, sid, other, instrument_ids=(old_row.id, new_row.id))

    with pytest.raises(writer.IdentityConflictError, match="horizon_records"):
        writer.link_rename(db, sid, new_row, TODAY)

    assert _snapshot(db, sid, other, instrument_ids=(old_row.id, new_row.id)) == before
    assert resolve(db, symbol="R02ACCOLDH", on_date=TODAY) == sid  # OLD was not closed
    assert resolve(db, token=403_201 + 98) == other  # the new token did not move


def test_admin_link_rename_refuses_a_duplicate_with_horizon_history_exits_1_and_saves_nothing(
    db_session, monkeypatch, cli, capsys
):
    db = db_session
    sid, other, old_row, new_row = _duplicate_with_horizon_history(
        db, monkeypatch, 403_301, "R02ACCOLDI", "R02ACCNEWI"
    )
    before = _snapshot(db, sid, other, instrument_ids=(old_row.id, new_row.id))

    assert cli(*_link_args("R02ACCOLDI", "R02ACCNEWI")) == 1
    err = capsys.readouterr().err
    assert err.startswith("refused, nothing saved: ") and "horizon_records" in err

    assert _snapshot(db, sid, other, instrument_ids=(old_row.id, new_row.id)) == before
    assert [r.session_date for r in ledger.history(db, sid, horizon_days=5)] == [
        OLD_DAY
    ]  # old history intact


def _symbol_rows(db, sid: int) -> list[tuple]:
    db.expire_all()
    return db.execute(
        select(SecuritySymbol.symbol, SecuritySymbol.valid_from, SecuritySymbol.valid_to)
        .where(SecuritySymbol.security_id == sid)
        .order_by(SecuritySymbol.valid_from, SecuritySymbol.id)
    ).all()


def _linked(db, monkeypatch, token: int, old: str, new: str, effective_from=TODAY):
    """OLD (token) renamed to NEW with a new token (token + 98), joined by the owner step on `effective_from`."""
    sid, old_row = _seed_old(db, monkeypatch, token, old)
    _sync(db, monkeypatch, _row(token + 98, new))
    new_row = _inst(db, new)
    writer.link_rename(db, sid, new_row, effective_from)
    db.flush()
    return sid, old_row, new_row


def test_after_link_rename_backfill_instruments_keeps_the_new_symbol_as_todays(db_session, monkeypatch):
    """#982: the leftover OLD instruments row stays in v1 (and active), but re-linking it never reopens OLD."""
    db = db_session
    sid, old_row, _ = _linked(db, monkeypatch, 403_401, "R02ACCOLDJ", "R02ACCNEWJ")
    history = _symbol_rows(db, sid)
    assert history == [
        ("R02ACCOLDJ", writer.EARLIEST, TODAY - timedelta(days=1)),
        ("R02ACCNEWJ", TODAY, None),
    ]
    securities = db.scalar(select(func.count()).select_from(Security))

    writer.backfill_instruments(db)  # the documented admin command, run any time after the link
    writer.ensure_for_instrument(db, _inst(db, "R02ACCNEWJ"))  # and the nightly after it
    db.expire_all()

    assert resolve(db, symbol="R02ACCNEWJ", on_date=TODAY) == sid
    assert get_ref(db, sid, on_date=TODAY).symbol == "R02ACCNEWJ"
    assert resolve(db, symbol="R02ACCOLDJ", on_date=TODAY) is None
    # The permanent id and its history are intact: one id, both tokens, the same two symbol rows, the old score
    assert _symbol_rows(db, sid) == history
    assert db.scalar(select(func.count()).select_from(Security)) == securities
    assert resolve(db, token=403_401) == resolve(db, token=403_499) == sid
    assert resolve(db, symbol="R02ACCOLDJ", on_date=OLD_DAY) == sid
    assert [r.session_date for r in ledger.history(db, sid, horizon_days=5)] == [OLD_DAY]
    v1 = db.get(Instrument, old_row.id)  # the v1 row is untouched
    assert (v1.tradingsymbol, v1.instrument_token, v1.is_active) == ("R02ACCOLDJ", 403_401, True)


def test_every_relink_of_the_leftover_old_row_returns_the_same_id_and_writes_nothing(db_session, monkeypatch):
    """Every caller named in #982 (the tracker's `score_history`, the watchlist add, `ledger` writes, the
    backfills) reaches the stale row through `ensure_for_instrument`: repeated, it changes nothing."""
    db = db_session
    sid, old_row, _ = _linked(db, monkeypatch, 403_501, "R02ACCOLDK", "R02ACCNEWK")
    history = _symbol_rows(db, sid)

    for _ in range(3):
        assert writer.ensure_for_instrument(db, db.get(Instrument, old_row.id)) == sid
    assert _symbol_rows(db, sid) == history
    assert consumers.security_for_symbol(db, "R02ACCNEWK", on=TODAY) == sid


def test_a_rename_back_on_the_same_token_still_reopens_the_old_symbol_automatically(db_session, monkeypatch):
    """A -> B -> A when Kite keeps the one token: no other row holds the open symbol, so the nightly follows it."""
    db = db_session
    sid, inst = _seed_old(db, monkeypatch, 403_601, "R02ACCA")
    _sync(db, monkeypatch, _row(403_601, "R02ACCB"))
    writer.set_symbol(db, sid, "R02ACCB", TODAY - timedelta(days=3))  # what the nightly wrote 3 days ago
    _sync(db, monkeypatch, _row(403_601, "R02ACCA"))  # and back, the same token
    back = _inst(db, "R02ACCA")
    assert back.id == inst.id

    assert writer.ensure_for_instrument(db, back) == sid
    assert get_ref(db, sid, on_date=TODAY).symbol == "R02ACCA"
    assert resolve(db, symbol="R02ACCA", on_date=TODAY) == sid
    assert resolve(db, symbol="R02ACCA", on_date=OLD_DAY) == sid
    assert resolve(db, symbol="R02ACCB", on_date=TODAY - timedelta(days=1)) == sid


def test_rename_back_with_a_new_token_goes_through_admin_link_rename(db_session, monkeypatch, cli, capsys):
    """The explicit rename-back path: OLD -> NEW (new token, linked), then back to OLD with a third token.

    The sync moves the third token onto the stored OLD row (same company). The nightly cannot place it (OLD is
    closed, and a new security for it would clash with the stock's own OLD history), so it is left for review
    and nothing is written; the owner then runs
    `link-rename --old NEW --new OLD`, which reopens OLD on that date. Afterwards the leftover NEW row is the
    stale one and its re-link never reopens NEW."""
    db = db_session
    first = TODAY - timedelta(days=3)
    sid, old_row, _ = _linked(db, monkeypatch, 403_701, "R02ACCOLDL", "R02ACCNEWL", effective_from=first)
    _sync(db, monkeypatch, _row(403_797, "R02ACCOLDL"))  # renamed back: a third token, the old symbol
    back = _inst(db, "R02ACCOLDL")
    assert back.id == old_row.id and back.instrument_token == 403_797
    securities = db.scalar(select(func.count()).select_from(Security))
    assert writer.backfill_instruments(db)["skipped"] >= 1  # the nightly/backfill before the owner step
    assert resolve(db, token=403_797) is None
    assert db.scalar(select(func.count()).select_from(Security)) == securities  # no second identity

    assert cli("link-rename", "--old", "R02ACCNEWL", "--new", "R02ACCOLDL", "--from", TODAY.isoformat()) == 0
    capsys.readouterr()
    db.expire_all()
    writer.backfill_instruments(db)  # re-links every row, the leftover NEW one included
    assert writer.ensure_for_instrument(db, _inst(db, "R02ACCOLDL")) == sid  # the next nightly keeps it

    assert _symbol_rows(db, sid) == [
        ("R02ACCOLDL", writer.EARLIEST, first - timedelta(days=1)),
        ("R02ACCNEWL", first, TODAY - timedelta(days=1)),
        ("R02ACCOLDL", TODAY, None),
    ]
    assert resolve(db, token=403_701) == resolve(db, token=403_799) == resolve(db, token=403_797) == sid
    assert resolve(db, symbol="R02ACCNEWL", on_date=TODAY) is None
    assert resolve(db, symbol="R02ACCNEWL", on_date=first) == sid
    assert [r.session_date for r in ledger.history(db, sid, horizon_days=5)] == [OLD_DAY]


def test_rename_back_on_an_older_token_needs_the_owner_step_then_holds(db_session, monkeypatch):
    """Back to OLD on its OLD token: in v1 that looks exactly like the leftover row, so the nightly does not
    reopen OLD by itself (#982); the owner step does, and the leftover NEW row then stays closed."""
    db = db_session
    first = TODAY - timedelta(days=3)
    sid, old_row, _ = _linked(db, monkeypatch, 403_801, "R02ACCOLDM", "R02ACCNEWM", effective_from=first)
    writer.ensure_for_instrument(db, db.get(Instrument, old_row.id))
    assert get_ref(db, sid, on_date=TODAY).symbol == "R02ACCNEWM"  # not reopened by the nightly

    writer.link_rename(db, sid, db.get(Instrument, old_row.id), TODAY)  # the owner says: renamed back today
    db.flush()
    writer.backfill_instruments(db)
    db.expire_all()

    assert get_ref(db, sid, on_date=TODAY).symbol == "R02ACCOLDM"
    assert _symbol_rows(db, sid) == [
        ("R02ACCOLDM", writer.EARLIEST, first - timedelta(days=1)),
        ("R02ACCNEWM", first, TODAY - timedelta(days=1)),
        ("R02ACCOLDM", TODAY, None),
    ]
