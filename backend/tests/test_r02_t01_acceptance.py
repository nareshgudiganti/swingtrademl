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
    # re-links the leftover OLD row. A direct re-link of that row is the gap pinned by the xfail below.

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


@pytest.mark.xfail(
    strict=True,
    reason="R02-T04 follow-up: after link-rename the leftover OLD instruments row stays active, and re-linking it "
    "(admin backfill-instruments, or any ensure_for_instrument on it) reopens OLD as today's symbol",
)
def test_after_link_rename_backfill_instruments_keeps_the_new_symbol_as_todays(db_session, monkeypatch):
    db = db_session
    sid, _ = _seed_old(db, monkeypatch, 403_401, "R02ACCOLDJ")
    _sync(db, monkeypatch, _row(403_499, "R02ACCNEWJ"))
    writer.link_rename(db, sid, _inst(db, "R02ACCNEWJ"), TODAY)

    writer.backfill_instruments(db)  # the documented admin command, run any time after the link
    writer.ensure_for_instrument(db, _inst(db, "R02ACCNEWJ"))  # and the nightly after it
    db.expire_all()

    assert resolve(db, symbol="R02ACCNEWJ", on_date=TODAY) == sid
    assert resolve(db, symbol="R02ACCOLDJ", on_date=TODAY) is None  # today: 1 (OLD reopened), not None
    assert get_ref(db, sid, on_date=TODAY).symbol == "R02ACCNEWJ"
