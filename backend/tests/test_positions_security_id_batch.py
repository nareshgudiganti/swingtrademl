"""The detailed-positions read looks up every held stock's permanent id in a FIXED number of statements.

`security_for_instruments` is the bulk twin of `security_for_instrument` (several statements per instrument).
It must give exactly the same answer for every kind of instrument: linked, resolved by token and symbol,
disagreeing, renamed, unknown. Fictional stocks only."""

from __future__ import annotations

from datetime import date
from itertools import count

import pytest

from identity_fixtures import instrument, seed_renamed_stock
from swing_trade_ml.services.identity import PROVIDER_KITE_TOKEN, consumers, writer
from test_s4_stock_intelligence import _Counter

_tok = count(398_000)
_n = count(1)
LONG_AGO = date(2000, 1, 1)


def _linked(db):
    """Stored link and identifiers agree (the usual holding)."""
    inst = instrument(db, f"BATCHA{next(_n)}", token=next(_tok))
    inst.security_id = writer.ensure_for_instrument(db, inst)
    db.flush()
    return inst


def _unlinked_but_resolvable(db):
    """No stored link; the token alias and the dated symbol both name one security."""
    n = next(_n)
    sid = writer.create_security(db, name=f"Batch B{n} Ltd")
    inst = instrument(db, f"BATCHB{n}", token=next(_tok))
    writer.set_symbol(db, sid, inst.tradingsymbol, LONG_AGO)
    writer.add_alias(db, sid, PROVIDER_KITE_TOKEN, str(inst.instrument_token))
    return inst


def _stored_link_disagrees(db):
    """The stored link names one stock, the token names another: left for review (None)."""
    inst = _linked(db)
    other = writer.create_security(db, name=f"Batch C{next(_n)} Ltd")
    inst.security_id = other
    db.flush()
    return inst


def _unknown(db):
    return instrument(db, f"BATCHD{next(_n)}", token=next(_tok))  # nothing known about it


def _token_only(db):
    """A token alias but no symbol history: the current instrument row settles the symbol."""
    n = next(_n)
    sid = writer.create_security(db, name=f"Batch E{n} Ltd")
    inst = instrument(db, f"BATCHE{n}", token=next(_tok))
    writer.add_alias(db, sid, PROVIDER_KITE_TOKEN, str(inst.instrument_token))
    return inst


def _symbol_names_another_stock(db):
    """Token says one stock, the dated symbol says another: they disagree, so nothing is guessed."""
    n = next(_n)
    by_token = writer.create_security(db, name=f"Batch F{n} Ltd")
    by_symbol = writer.create_security(db, name=f"Batch G{n} Ltd")
    inst = instrument(db, f"BATCHF{n}", token=next(_tok))
    writer.add_alias(db, by_token, PROVIDER_KITE_TOKEN, str(inst.instrument_token))
    writer.set_symbol(db, by_symbol, inst.tradingsymbol, LONG_AGO)
    return inst


def _symbol_held_later_by_another_stock(db):
    """The symbol's history has a row for ANOTHER security that only starts in the future. Today's row is still
    the stock's own, so the date filter must keep the future row out (and the fallback must not be used)."""
    n = next(_n)
    mine = writer.create_security(db, name=f"Batch H{n} Ltd")
    later = writer.create_security(db, name=f"Batch I{n} Ltd")
    inst = instrument(db, f"BATCHH{n}", token=next(_tok))
    writer.add_alias(db, mine, PROVIDER_KITE_TOKEN, str(inst.instrument_token))
    writer.set_symbol(db, mine, inst.tradingsymbol, LONG_AGO)
    db.flush()
    from swing_trade_ml.db.models.identity import SecuritySymbol

    db.add(
        SecuritySymbol(
            security_id=later, exchange="NSE", symbol=inst.tradingsymbol, valid_from=date(2999, 1, 1)
        )
    )
    db.flush()
    return inst


def _symbol_history_not_covering_today(db):
    """The symbol HAS history, but only a past stretch that ended: nobody holds it today and the instruments
    row is not used as a guess (resolve: history that does not cover the date means another stock held it)."""
    n = next(_n)
    sid = writer.create_security(db, name=f"Batch J{n} Ltd")
    inst = instrument(db, f"BATCHJ{n}", token=next(_tok))
    writer.set_symbol(db, sid, inst.tradingsymbol, LONG_AGO)
    writer.set_symbol(db, sid, f"BATCHJ{n}NEW", date(2001, 1, 1))  # the old symbol's row ends in 2000
    return inst


def _renamed(db):
    r = seed_renamed_stock(db, renamed_on=date(2026, 11, 10))
    r.instrument.security_id = r.security_id
    db.flush()
    return r.instrument


KINDS = [
    _linked,
    _unlinked_but_resolvable,
    _stored_link_disagrees,
    _unknown,
    _token_only,
    _symbol_names_another_stock,
    _symbol_held_later_by_another_stock,
    _symbol_history_not_covering_today,
    _renamed,
]


@pytest.mark.parametrize("make", KINDS, ids=lambda f: f.__name__.strip("_"))
def test_the_bulk_answer_equals_the_per_instrument_answer(db_session, make):
    inst = make(db_session)
    assert consumers.security_for_instruments(db_session, [inst.id]) == {
        inst.id: consumers.security_for_instrument(db_session, inst.id)
    }


def test_every_kind_together_and_an_unknown_id(db_session):
    insts = [make(db_session) for make in KINDS]
    ids = [i.id for i in insts] + [987_654_321]
    bulk = consumers.security_for_instruments(db_session, ids)
    assert bulk == {i: consumers.security_for_instrument(db_session, i) for i in ids}
    assert bulk[987_654_321] is None
    assert bulk[insts[2].id] is None  # the disagreeing stored link
    assert bulk[insts[0].id] is not None and bulk[insts[1].id] is not None


def test_an_empty_list_asks_nothing(db_session):
    with _Counter(db_session) as c:
        assert consumers.security_for_instruments(db_session, []) == {}
    assert c.n == 0


def test_the_number_of_statements_does_not_grow_with_the_holdings(db_session):
    two = [_linked(db_session), _unlinked_but_resolvable(db_session)]
    with _Counter(db_session) as few:
        consumers.security_for_instruments(db_session, [i.id for i in two])
    more = two + [make(db_session) for make in KINDS for _ in range(2)][:10]
    assert len(more) == 12
    with _Counter(db_session) as many:
        consumers.security_for_instruments(db_session, [i.id for i in more])
    assert few.n == many.n
    # The per-instrument form, for contrast, costs at least one statement per instrument.
    with _Counter(db_session) as old:
        for i in more:
            consumers.security_for_instrument(db_session, i.id)
    assert old.n > 12 > many.n


def test_a_future_dated_row_of_another_stock_does_not_change_the_answer(db_session):
    inst = _symbol_held_later_by_another_stock(db_session)
    answer = consumers.security_for_instruments(db_session, [inst.id])[inst.id]
    assert answer is not None and answer == consumers.security_for_instrument(db_session, inst.id)
    # ...and the same answer when that future row is not there at all
    from swing_trade_ml.db.models.identity import SecuritySymbol

    db_session.query(SecuritySymbol).filter(SecuritySymbol.valid_from == date(2999, 1, 1)).delete()
    db_session.flush()
    assert consumers.security_for_instruments(db_session, [inst.id])[inst.id] == answer
