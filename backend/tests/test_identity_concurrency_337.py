"""#337 load test finding: two requests adding the same stock at once hit UniqueViolation
`uq_security_aliases_provider_external` (an HTTP 500 on POST /me/watchlist). The identity writer must be
idempotent under concurrency: one alias row, one security, the same id for both, no error, no orphan.

Uses two real sessions and real commits (the usual one-transaction test session cannot interleave) and removes
every row it made."""

from __future__ import annotations

import threading
import time

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from swing_trade_ml.db.models.identity import Security, SecurityAlias, SecuritySymbol
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.services.identity import PROVIDER_KITE_TOKEN, writer

TOKEN = 9_100_337_001
SYMBOL = "RACE337X"


def _cleanup(engine) -> None:
    with Session(engine) as db:
        ids = set(
            db.scalars(select(SecurityAlias.security_id).where(SecurityAlias.external_id == str(TOKEN)))
        )
        ids |= set(db.scalars(select(SecuritySymbol.security_id).where(SecuritySymbol.symbol == SYMBOL)))
        ids |= set(db.scalars(select(Security.id).where(Security.name == f"{SYMBOL} Ltd")))
        db.execute(delete(Instrument).where(Instrument.instrument_token == TOKEN))
        db.execute(delete(SecurityAlias).where(SecurityAlias.security_id.in_(ids)))
        db.execute(delete(SecuritySymbol).where(SecuritySymbol.security_id.in_(ids)))
        db.execute(delete(Security).where(Security.id.in_(ids)))
        db.commit()


def test_two_sessions_adding_the_same_stock_at_once_make_one_alias_and_no_error(db_engine):
    _cleanup(db_engine)
    try:
        with Session(db_engine) as db:
            db.add(
                Instrument(
                    instrument_token=TOKEN,
                    tradingsymbol=SYMBOL,
                    name=f"{SYMBOL} Ltd",
                    exchange="NSE",
                    instrument_type="EQ",
                    segment="NSE",
                    is_active=True,
                )
            )
            db.commit()

        outcome: dict[str, object] = {}

        def second() -> None:
            try:
                with Session(db_engine) as db_b:
                    inst = db_b.scalar(select(Instrument).where(Instrument.instrument_token == TOKEN))
                    outcome["b"] = writer.ensure_for_instrument(db_b, inst)
                    db_b.commit()
            except Exception as exc:  # noqa: BLE001 - the test reports it
                outcome["error"] = repr(exc)

        with Session(db_engine) as db_a:
            inst_a = db_a.scalar(select(Instrument).where(Instrument.instrument_token == TOKEN))
            first_id = writer.ensure_for_instrument(db_a, inst_a)  # written, not yet committed
            thread = threading.Thread(target=second)
            thread.start()
            time.sleep(1.5)  # the second request is now waiting on the first one's alias row
            assert thread.is_alive(), "the second session should be waiting for the first to commit"
            db_a.commit()
            thread.join(timeout=30)

        assert "error" not in outcome, outcome.get("error")
        assert outcome["b"] == first_id
        with Session(db_engine) as db:
            aliases = db.scalar(
                select(func.count())
                .select_from(SecurityAlias)
                .where(SecurityAlias.provider == PROVIDER_KITE_TOKEN, SecurityAlias.external_id == str(TOKEN))
            )
            securities = db.scalar(
                select(func.count()).select_from(Security).where(Security.name == f"{SYMBOL} Ltd")
            )
            symbols = db.scalar(
                select(func.count()).select_from(SecuritySymbol).where(SecuritySymbol.symbol == SYMBOL)
            )
        assert (aliases, securities, symbols) == (1, 1, 1)  # one alias, no orphan security, one symbol row
    finally:
        _cleanup(db_engine)


# ---- a row that belongs to ANOTHER security is a conflict, never silently skipped (review of #827) ----


def test_a_closed_same_day_symbol_row_of_another_security_raises_and_changes_nothing(db_session):
    from datetime import date

    import pytest

    day = date(2026, 12, 1)
    a = writer.create_security(db_session, name="PRB A")
    writer.set_symbol(db_session, a, "PRBX", day)
    writer.set_symbol(db_session, a, "PRBY", day)  # PRBX closes the same day: its row (PRBX, day) stays
    b = writer.create_security(db_session, name="PRB B")
    writer.set_symbol(db_session, b, "PRBOLD", date(2026, 11, 1))
    # The caller's savepoint, as the watchlist add and the backfill have.
    with pytest.raises(writer.IdentityConflictError), db_session.begin_nested():
        writer.set_symbol(db_session, b, "PRBX", day)
    open_now = db_session.scalars(
        select(SecuritySymbol.symbol).where(
            SecuritySymbol.security_id == b, SecuritySymbol.valid_to.is_(None)
        )
    ).all()
    assert open_now == ["PRBOLD"]  # B did not lose its symbol


def test_two_different_securities_racing_for_the_same_symbol_row_one_wins_and_one_gets_a_conflict(db_engine):
    from datetime import date

    day = date(2026, 12, 2)
    name = "RACE337 SYM"
    outcome: dict[str, object] = {}

    def cleanup() -> None:
        with Session(db_engine) as db:
            ids = set(db.scalars(select(Security.id).where(Security.name == name)))
            db.execute(delete(SecuritySymbol).where(SecuritySymbol.security_id.in_(ids)))
            db.execute(delete(Security).where(Security.id.in_(ids)))
            db.commit()

    cleanup()
    try:
        with Session(db_engine) as setup:
            first = writer.create_security(setup, name=name)
            second = writer.create_security(setup, name=name)
            setup.commit()

        def other() -> None:
            try:
                with Session(db_engine) as db_b:
                    writer.set_symbol(db_b, second, "RACE337S", day)
                    db_b.commit()
                outcome["b"] = "ok"
            except writer.IdentityConflictError:
                outcome["b"] = "conflict"
            except Exception as exc:  # noqa: BLE001 - the test reports it
                outcome["b"] = repr(exc)

        with Session(db_engine) as db_a:
            writer.set_symbol(db_a, first, "RACE337S", day)  # written, not yet committed
            thread = threading.Thread(target=other)
            thread.start()
            time.sleep(1.5)
            assert thread.is_alive(), "the second session should be waiting for the first to commit"
            db_a.commit()
            thread.join(timeout=30)

        assert outcome["b"] == "conflict"
        with Session(db_engine) as db:
            holders = db.scalars(
                select(SecuritySymbol.security_id).where(SecuritySymbol.symbol == "RACE337S")
            ).all()
        assert holders == [first]
    finally:
        with Session(db_engine) as db:
            db.execute(delete(SecuritySymbol).where(SecuritySymbol.symbol == "RACE337S"))
            db.commit()
        cleanup()


def test_the_same_security_racing_for_its_own_symbol_row_is_harmless(db_engine):
    from datetime import date

    day = date(2026, 12, 3)
    name = "RACE337 OWN"
    outcome: dict[str, object] = {}

    def cleanup() -> None:
        with Session(db_engine) as db:
            ids = set(db.scalars(select(Security.id).where(Security.name == name)))
            db.execute(delete(SecuritySymbol).where(SecuritySymbol.security_id.in_(ids)))
            db.execute(delete(Security).where(Security.id.in_(ids)))
            db.commit()

    cleanup()
    try:
        with Session(db_engine) as setup:
            sid = writer.create_security(setup, name=name)
            setup.commit()

        def other() -> None:
            try:
                with Session(db_engine) as db_b:
                    writer.set_symbol(db_b, sid, "RACE337O", day)
                    db_b.commit()
                outcome["b"] = "ok"
            except Exception as exc:  # noqa: BLE001 - the test reports it
                outcome["b"] = repr(exc)

        with Session(db_engine) as db_a:
            writer.set_symbol(db_a, sid, "RACE337O", day)
            thread = threading.Thread(target=other)
            thread.start()
            time.sleep(1.5)
            assert thread.is_alive()
            db_a.commit()
            thread.join(timeout=30)

        assert outcome["b"] == "ok"
        with Session(db_engine) as db:
            rows = db.scalar(
                select(func.count()).select_from(SecuritySymbol).where(SecuritySymbol.symbol == "RACE337O")
            )
        assert rows == 1
    finally:
        with Session(db_engine) as db:
            db.execute(delete(SecuritySymbol).where(SecuritySymbol.symbol == "RACE337O"))
            db.commit()
        cleanup()
