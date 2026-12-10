"""INT-01 acceptance: "eligibility set = the Brain's considered set" (#770), read only.

A real brain run (all installed modules, the real reader) and the #770 eligibility step are given the same
fictional world and the same moment. This proves, without wiring the step into the decision path:

* the stocks the brain decides on are exactly the stocks the step looks at (eligible plus refused);
* the brain never makes a stock the step refuses a TRADE;
* every refused stock carries a plain reason code, listed here as the contract.

Fictional EQV* stocks only. The step is not called by the brain (a freeze / owner decision).
"""

from __future__ import annotations

from datetime import date

import pytest

import swing_trade_ml.brain.modules  # noqa: F401  (importing registers every module)
from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.module import REGISTRY
from swing_trade_ml.brain.reader import DatedReader
from swing_trade_ml.brain.runner import execute
from swing_trade_ml.brain.service import load_modes
from swing_trade_ml.db.models.feeds import TradingRestriction, UpcomingEvent
from swing_trade_ml.db.models.market import WatchlistSnapshot
from swing_trade_ml.services import universe_eligibility as ue
from swing_trade_ml.services.universe_eligibility import Reason
from test_universe_eligibility import AS_OF, BEFORE, DAY, _bars, _inst, _scan, _trading_days_ahead

OUTSIDE = {Reason.UNKNOWN_STOCK, Reason.LISTING_INACTIVE}
PLAIN_CODES = {r.value for r in Reason}


def _world(db):
    """Eligible, no price, stale, exchange watch list, results window, scanned-but-gone, scanned-unknown."""
    _bars(db, _inst(db, "EQVOK", watch=True))
    _inst(db, "EQVNOPRICE", watch=True)
    _bars(db, _inst(db, "EQVSTALE", watch=True), last_day=date(2026, 11, 18))
    _bars(db, _inst(db, "EQVASM", watch=True))
    _bars(db, _inst(db, "EQVRESULTS", watch=True))
    _inst(db, "EQVGONE", active=False)
    _scan(db, ["EQVGONE", "EQVNOSUCH"], name="eqv-v1")
    for sym in ("EQVOK", "EQVNOPRICE", "EQVSTALE", "EQVASM", "EQVRESULTS"):
        db.add(WatchlistSnapshot(snapshot_date=DAY, symbol=sym))
    db.add(TradingRestriction(symbol="EQVASM", kind="GSM", stage="", as_of=DAY))
    db.add(
        UpcomingEvent(
            symbol="EQVRESULTS", kind="results", event_date=_trading_days_ahead(2), created_at=BEFORE
        )
    )
    db.flush()


def _brain(db, live):
    reader = DatedReader(db, AS_OF, live)
    request = c.RunRequest(
        run_id=f"eqv-{live}",
        kind="nightly",
        as_of=AS_OF,
        universe=reader.universe(),
        live=live,
    )
    return execute(request, reader, REGISTRY, load_modes(db))


@pytest.mark.parametrize("live", [True, False])
def test_the_brains_considered_set_is_the_step_set_and_it_never_trades_a_refused_stock(db_session, live):
    _world(db_session)
    result = ue.universe_eligibility(db_session, AS_OF, live=live)
    ctx = _brain(db_session, live)

    looked_at = {s.symbol for s in result.stocks if not set(s.reasons) & OUTSIDE}
    considered = {d.symbol for d in ctx.decisions.values() if d.kind == "idea"}
    assert considered == looked_at == set(ctx.request.universe)
    assert {"EQVOK"} <= set(result.eligible)

    traded = {d.symbol for d in ctx.decisions.values() if d.kind == "idea" and d.word.value == "TRADE"}
    assert traded <= set(result.eligible)
    for refused in result.refused:
        decision = ctx.decisions.get(refused.symbol)
        if decision is not None:
            assert decision.word.value != "TRADE", refused.symbol


def test_each_excluded_stock_is_listed_with_its_reason_code(db_session):
    _world(db_session)
    refused = ue.universe_eligibility(db_session, AS_OF, live=False).refused
    got = {s.symbol: tuple(r.value for r in s.reasons) for s in refused}
    assert got == {
        "EQVASM": (Reason.EXCHANGE_WATCH_LIST.value,),
        "EQVGONE": (Reason.LISTING_INACTIVE.value,),
        "EQVNOPRICE": (Reason.NO_PRICE.value,),
        "EQVNOSUCH": (Reason.UNKNOWN_STOCK.value,),
        "EQVRESULTS": (Reason.EVENT_WINDOW.value,),
        "EQVSTALE": (Reason.DATA_NOT_FRESH.value,),
    }
    assert {r for codes in got.values() for r in codes} <= PLAIN_CODES
    assert all(s.details for s in refused)


def test_the_brain_does_not_import_the_step():
    """No wiring into the decision path: the brain package never calls the eligibility step."""
    import pathlib

    import swing_trade_ml.brain as brain_pkg

    root = pathlib.Path(brain_pkg.__file__).parent
    found = [p.name for p in root.rglob("*.py") if "universe_eligibility" in p.read_text(encoding="utf-8")]
    assert found == []
