# ruff: noqa: E501 (long lines in test code)
"""C8 (CENTRALIZATION audit): GET /brain/why/{symbol} finds the stock through the identity resolver, not by a bare
`instruments.tradingsymbol` match. run_brain is stubbed: this tests WHICH stock is asked for, not the brain.
Fictional stocks only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from identity_fixtures import instrument, seed_renamed_stock
from swing_trade_ml.api.v1.endpoints import brain as brain_endpoint
from swing_trade_ml.brain import service
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainRun
from swing_trade_ml.services.identity import writer

HEADERS = {"X-API-Key": "test-api-key"}


@pytest.fixture()
def asked(monkeypatch, db_session):
    """Record the symbols the brain was asked about; store a finished run so the endpoint can read it back."""
    seen: list[list[str]] = []

    def fake_run_brain(db, *, kind, symbols, book):
        seen.append(list(symbols))
        when = datetime(2026, 12, 4, 16, 0, tzinfo=IST)
        run = BrainRun(
            id=f"c8-{len(seen)}",
            kind=kind,
            as_of=when,
            book=book,
            live=True,
            started_at=when,
            status="done",
            trace=[],
        )
        db.add(run)
        db.flush()
        return None, run.id

    monkeypatch.setattr(service, "run_brain", fake_run_brain)
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    return seen


def _why(client, symbol):
    r = client.get(f"/api/v1/brain/why/{symbol}", headers=HEADERS)
    assert r.status_code == 200, r.text
    return r.json()


def test_an_unknown_symbol_is_answered_at_once_without_running_the_brain(client, db_session, asked):
    body = _why(client, "NOSUCHFXC8")
    assert body["run_id"] is None and body["decision"] is None and asked == []


def test_a_known_stock_runs_the_brain_for_its_instrument_symbol(client, db_session, asked):
    r = seed_renamed_stock(db_session, renamed_on=datetime(2026, 11, 10).date())
    db_session.commit()
    _why(client, r.new_symbol.lower())  # case never matters
    assert asked == [[r.instrument.tradingsymbol]]


def test_the_identity_resolver_decides_what_is_a_stock(client, db_session, asked):
    """A symbol that is an `instruments` row but is NOT the stock's symbol today is not found by the bare match any
    more when the resolver knows the stock: the old symbol of a renamed stock is refused, the new one is served."""
    r = seed_renamed_stock(db_session, renamed_on=(datetime.now(IST) - timedelta(days=30)).date())
    db_session.commit()
    assert _why(client, r.old_symbol)["run_id"] is None and asked == []
    _why(client, r.new_symbol)
    assert asked == [[r.new_symbol]]


def test_a_stock_renamed_tomorrow_is_asked_for_by_the_symbol_its_instrument_carries(
    client, db_session, asked
):
    """The history still says OLD today, but a sync already put NEW on the instrument row: the brain universe knows
    the instrument symbol, so that is what it is asked about. Before, OLD found no instrument and said 'not a stock'."""
    r = seed_renamed_stock(db_session, renamed_on=(datetime.now(IST) + timedelta(days=1)).date())
    db_session.commit()
    body = _why(client, r.old_symbol)
    assert asked == [[r.instrument.tradingsymbol]] and body["run_id"] is not None


def test_a_stock_the_identity_layer_does_not_know_keeps_the_old_lookup(client, db_session, asked):
    """No security record for this instrument yet: behaviour is exactly as before (found by its instrument row)."""
    inst = instrument(db_session, "C8UNLINKED")
    db_session.commit()
    _why(client, "c8unlinked")
    assert asked == [[inst.tradingsymbol]]


def test_a_malformed_symbol_is_not_a_stock(client, db_session, asked):
    assert _why(client, "BAD%20SYMBOL!")["run_id"] is None and asked == []
    _ = (UTC, writer, brain_endpoint)


def _link(db, inst, security_id):
    inst.security_id = security_id
    db.flush()


def test_a_security_with_two_linked_instruments_is_asked_for_by_the_brain_exchange_one(
    client, db_session, asked
):
    """Codex Major: the instrument is chosen by exchange and activity, never by list order. Both insertion orders."""
    for n, bse_first in enumerate((True, False)):
        sym = f"TWOEXFX{n}"
        sid = writer.create_security(db_session, name=f"Two Exchange {n} Ltd")
        writer.set_symbol(db_session, sid, sym, datetime(2020, 1, 1).date())
        made = {}
        for exchange in ("BSE", "NSE") if bse_first else ("NSE", "BSE"):
            row = instrument(db_session, sym if exchange == "NSE" else sym + "B")
            row.exchange = exchange
            row.security_id = sid
            made[exchange] = row
            db_session.flush()
        assert (made["BSE"].id < made["NSE"].id) is bse_first
        db_session.commit()
        _why(client, sym)
        assert asked[-1] == [sym]
        assert len(asked) == n + 1


def test_a_stock_with_only_an_out_of_universe_instrument_takes_the_cautious_path(client, db_session, asked):
    r = seed_renamed_stock(db_session, renamed_on=(datetime.now(IST) - timedelta(days=30)).date())
    r.instrument.exchange = "BSE"
    _link(db_session, r.instrument, r.security_id)
    db_session.commit()
    body = _why(client, r.new_symbol)
    assert body["run_id"] is None and body["decision"] is None and asked == []


def test_an_inactive_only_instrument_takes_the_cautious_path(client, db_session, asked):
    r = seed_renamed_stock(db_session, renamed_on=(datetime.now(IST) - timedelta(days=30)).date())
    r.instrument.is_active = False
    _link(db_session, r.instrument, r.security_id)
    db_session.commit()
    assert _why(client, r.new_symbol)["run_id"] is None and asked == []


def test_two_qualifying_instruments_pick_the_one_carrying_todays_symbol_then_lowest_id(
    client, db_session, asked
):
    r = seed_renamed_stock(db_session, renamed_on=(datetime.now(IST) - timedelta(days=30)).date())
    stale = instrument(db_session, r.old_symbol)  # an older NSE row of the same stock, lower-priority symbol
    _link(db_session, r.instrument, r.security_id)
    _link(db_session, stale, r.security_id)
    db_session.commit()
    _why(client, r.new_symbol)
    assert asked[-1] == [r.new_symbol]
