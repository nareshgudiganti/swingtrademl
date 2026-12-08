"""#772: HoldingsProvider port. Contract tests every provider must pass, plus duplicate-prevention and
two-provider consolidation (no double counting). No database: identity uses its in-memory store."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from swing_trade_ml.services import identity
from swing_trade_ml.services.holdings_port.base import (
    COMPLETE,
    EMPTY,
    PARTIAL,
    HoldingsProvider,
    HoldingsSnapshot,
    ProviderRow,
)
from swing_trade_ml.services.holdings_port.book import HoldingsBook, consolidate
from swing_trade_ml.services.holdings_port.fake import FakeHoldingsProvider
from swing_trade_ml.services.holdings_port.sync import sync_holdings
from swing_trade_ml.services.identity.memory import InMemoryStore

RELIANCE_ISIN = "INE002A01018"
INFY_ISIN = "INE009A01021"
D = Decimal


@pytest.fixture
def ids():
    store = InMemoryStore()
    rel = store.add_security(RELIANCE_ISIN, "Reliance")
    store.add_symbol(rel, "RELIANCE", date(2000, 1, 1))
    inf = store.add_security(INFY_ISIN, "Infosys")
    store.add_symbol(inf, "INFY", date(2000, 1, 1))
    with identity.use_store(store):
        yield {"rel": rel, "inf": inf}


def _rows():
    return [
        ProviderRow(D(10), D("2500"), isin=RELIANCE_ISIN, symbol="RELIANCE"),
        ProviderRow(D(5), D("1500"), isin=INFY_ISIN, symbol="INFY"),
    ]


# Any provider (fake variants now, Groww and Kite adapters later) is added here and must pass the contract.
PROVIDER_FACTORIES = {
    "fake": lambda: FakeHoldingsProvider("fake", "a1", _rows()),
    "fake-other-name": lambda: FakeHoldingsProvider("groww-fake", "a2", _rows()),
}


@pytest.fixture(params=sorted(PROVIDER_FACTORIES))
def provider(request) -> HoldingsProvider:
    return PROVIDER_FACTORIES[request.param]()


# ------------------------------------------------------------------ the contract


def test_contract_has_a_source_name(provider):
    assert isinstance(provider.name, str) and provider.name


def test_contract_snapshot_shape(provider):
    snap = provider.fetch_holdings()
    assert isinstance(snap, HoldingsSnapshot)
    assert snap.source == provider.name
    assert snap.account_id
    assert snap.as_of.tzinfo is not None
    assert all(r.quantity >= 0 for r in snap.rows)


def test_contract_fetch_is_repeatable_and_read_only(provider):
    assert provider.fetch_holdings() == provider.fetch_holdings()
    assert not [m for m in dir(provider) if m.startswith(("place", "buy", "sell", "cancel", "order"))]


def test_contract_sync_is_idempotent(provider, ids):
    book = HoldingsBook()
    first = sync_holdings(None, provider, book)
    snapshot_after_first = book.rows()
    second = sync_holdings(None, provider, book)
    assert (first.added, first.removed) == (2, 0)
    assert (second.added, second.updated, second.removed, second.unchanged) == (0, 0, 0, 2)
    assert book.rows() == snapshot_after_first


def test_contract_rows_are_keyed_by_security_and_carry_source(provider, ids):
    book = HoldingsBook()
    sync_holdings(None, provider, book)
    assert {(h.security_id, h.source) for h in book.rows()} == {
        (ids["rel"], provider.name),
        (ids["inf"], provider.name),
    }


# ------------------------------------------------------------------ behaviour of sync


def test_unknown_stock_is_reported_not_stored(ids):
    p = FakeHoldingsProvider(rows=[*_rows(), ProviderRow(D(1), isin="INE000000000", symbol="NOSUCH")])
    book = HoldingsBook()
    res = sync_holdings(None, p, book)
    assert len(res.unresolved) == 1 and len(book.rows()) == 2


def test_malformed_identifier_is_not_guessed(ids):
    p = FakeHoldingsProvider(rows=[ProviderRow(D(1), isin="bad")])
    res = sync_holdings(None, p, HoldingsBook())
    assert len(res.unresolved) == 1


def test_negative_quantity_is_not_stored(ids):
    p = FakeHoldingsProvider(rows=[ProviderRow(D(-1), isin=RELIANCE_ISIN)])
    book = HoldingsBook()
    assert len(sync_holdings(None, p, book).unresolved) == 1 and not book.rows()


def test_changed_quantity_updates_in_place(ids):
    p = FakeHoldingsProvider(rows=_rows())
    book = HoldingsBook()
    sync_holdings(None, p, book)
    p.rows[0] = ProviderRow(D(12), D("2500"), isin=RELIANCE_ISIN)
    res = sync_holdings(None, p, book)
    assert (res.updated, res.unchanged) == (1, 1)
    assert book.get("fake", ids["rel"]).quantity == D(12)


def test_sold_holding_removed_only_on_complete_snapshot(ids):
    p = FakeHoldingsProvider(rows=_rows())
    book = HoldingsBook()
    sync_holdings(None, p, book)
    p.rows = p.rows[:1]
    p.status = PARTIAL
    assert sync_holdings(None, p, book).removed == 0 and len(book.rows()) == 2
    p.status = COMPLETE
    assert sync_holdings(None, p, book).removed == 1
    assert [h.security_id for h in book.rows()] == [ids["rel"]]


def test_empty_snapshot_and_outage_never_wipe_the_book(ids):
    p = FakeHoldingsProvider(rows=_rows())
    book = HoldingsBook()
    sync_holdings(None, p, book)
    p.rows, p.status = [], EMPTY
    assert sync_holdings(None, p, book).removed == 0
    p.fail = True
    assert sync_holdings(None, p, book).status == "failed"
    assert len(book.rows()) == 2


def test_unresolved_row_blocks_removal(ids):
    p = FakeHoldingsProvider(rows=_rows())
    book = HoldingsBook()
    sync_holdings(None, p, book)
    p.rows = [ProviderRow(D(1), symbol="MYSTERY")]  # complete, but we cannot tell what it is
    assert sync_holdings(None, p, book).removed == 0 and len(book.rows()) == 2


# ------------------------------------------------------------------ duplicate prevention


def test_same_stock_twice_in_one_snapshot_is_one_row(ids):
    p = FakeHoldingsProvider(
        rows=[
            ProviderRow(D(10), D("100"), isin=RELIANCE_ISIN),
            ProviderRow(D(30), D("200"), symbol="RELIANCE"),  # same security, found by symbol
        ]
    )
    book = HoldingsBook()
    sync_holdings(None, p, book)
    (h,) = book.rows()
    assert (h.quantity, h.average_price) == (D(40), D("175"))


def test_resyncing_never_adds_a_second_row(ids):
    p = FakeHoldingsProvider(rows=_rows())
    book = HoldingsBook()
    for _ in range(3):
        sync_holdings(None, p, book)
    assert len(book.rows()) == 2


# ------------------------------------------------------------------ consolidation, two providers


def _two(account_a: str, account_b: str, a_qty=10, b_qty=4):
    a = FakeHoldingsProvider("kite", account_a, [ProviderRow(D(a_qty), D("100"), isin=RELIANCE_ISIN)])
    b = FakeHoldingsProvider("groww", account_b, [ProviderRow(D(b_qty), D("200"), isin=RELIANCE_ISIN)])
    return a, b


def test_two_accounts_add_up_with_weighted_price(ids):
    book = HoldingsBook()
    for p in _two("acct-kite", "acct-groww"):
        sync_holdings(None, p, book)
    (c,) = consolidate(book)
    assert (c.security_id, c.quantity, c.sources) == (ids["rel"], D(14), ("groww", "kite"))
    assert c.average_price == (D(10) * D(100) + D(4) * D(200)) / D(14)


def test_same_account_seen_by_two_providers_is_not_double_counted(ids):
    a, b = _two("one-demat", "one-demat", a_qty=10, b_qty=10)
    b.as_of = datetime(2026, 12, 8, 11, 0, tzinfo=UTC)  # groww read is fresher
    book = HoldingsBook()
    for p in (a, b):
        sync_holdings(None, p, book)
    (c,) = consolidate(book)
    assert c.quantity == D(10) and c.sources == ("groww",)


def test_removing_from_one_source_keeps_the_other(ids):
    a, b = _two("acct-kite", "acct-groww")
    book = HoldingsBook()
    for p in (a, b):
        sync_holdings(None, p, book)
    a.rows = [ProviderRow(D(1), isin=INFY_ISIN)]
    sync_holdings(None, a, book)
    by = {c.security_id: c for c in consolidate(book)}
    assert by[ids["rel"]].quantity == D(4) and by[ids["rel"]].sources == ("groww",)
    assert by[ids["inf"]].sources == ("kite",)


def test_consolidation_is_stable_across_repeated_syncs(ids):
    book = HoldingsBook()
    a, b = _two("acct-kite", "acct-groww")
    for _ in range(3):
        for p in (a, b):
            sync_holdings(None, p, book)
    assert [c.quantity for c in consolidate(book)] == [D(14)]


def test_a_symbol_means_the_stock_it_named_on_the_snapshot_date():
    """A renamed stock: the OLD symbol in an old snapshot is the same security; today it is nobody."""
    store = InMemoryStore()
    sid = store.add_security(RELIANCE_ISIN, "Renamed Co")
    store.add_symbol(sid, "OLDNAME", date(2000, 1, 1), date(2026, 6, 30))
    store.add_symbol(sid, "NEWNAME", date(2026, 7, 1))
    other = store.add_security(INFY_ISIN, "Other Co")
    store.add_symbol(other, "OLDNAME", date(2026, 7, 1))  # a different stock took the old symbol later
    with identity.use_store(store):
        old_day = datetime(2026, 3, 2, 10, 0, tzinfo=UTC)
        book = HoldingsBook()
        sync_holdings(
            None, FakeHoldingsProvider(rows=[ProviderRow(D(1), symbol="OLDNAME")], as_of=old_day), book
        )
        assert [h.security_id for h in book.rows()] == [sid]
        later = HoldingsBook()
        sync_holdings(None, FakeHoldingsProvider(rows=[ProviderRow(D(1), symbol="OLDNAME")]), later)
        assert [h.security_id for h in later.rows()] == [other]
