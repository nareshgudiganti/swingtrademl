# ruff: noqa: E501 (long lines in test code)
"""INT-02: a holding is matched to its stock intelligence by the permanent security_id, not by symbol.

A stock renamed between the last closed session and today has one symbol in the dated history and another on its
instrument row. Asked by symbol the read cannot find it; asked by security_id it always can, and the screens that
show a stock (Stock page, Discover, Portfolio) read the same row for the same id. Fictional stocks only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

import test_s4_stock_intelligence as s4
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import PositionStatus
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.trading import Position, Strategy
from swing_trade_ml.services import stock_intelligence as si
from swing_trade_ml.services.identity import writer

HEADERS = {"X-API-Key": "test-api-key"}
NOW, D3 = s4.NOW, s4.D3


@pytest.fixture()
def models(db_session):
    return s4._models(db_session)


def _ids(got) -> list[int]:
    return [s["identity"]["security_id"] for s in got["stocks"]]


def test_collection_by_security_ids_returns_exactly_those_stocks(db_session, models):
    _, sid_a = s4._ficto(db_session, models)
    _, sid_b = s4._ficto(db_session, models, horizons=(5,))
    for _ in range(3):
        s4._ficto(db_session, models)  # other stocks with records are never returned
    got = si.collection(db_session, now=NOW, include_research=True, security_ids=[sid_b, sid_a, 99_999_999])
    assert _ids(got) == sorted([sid_a, sid_b])
    assert got["unresolved_security_ids"] == [99_999_999] and got["unresolved_symbols"] == []
    only_b = next(s for s in got["stocks"] if s["identity"]["security_id"] == sid_b)
    assert only_b["horizons"]["10"]["status"] == "no_record"


def test_ids_and_symbols_together_are_a_union_and_the_cost_does_not_grow(db_session, models):
    a, sid_a = s4._ficto(db_session, models)
    _, sid_b = s4._ficto(db_session, models)
    got = si.collection(
        db_session, now=NOW, include_research=True, symbols=[a.tradingsymbol], security_ids=[sid_b, sid_a]
    )
    assert _ids(got) == sorted([sid_a, sid_b])  # a stock named both ways is returned once
    with s4._Counter(db_session) as two:
        si.collection(db_session, now=NOW, include_research=True, security_ids=[sid_a, sid_b])
    more = [s4._ficto(db_session, models)[1] for _ in range(10)]
    with s4._Counter(db_session) as twelve:
        si.collection(db_session, now=NOW, include_research=True, security_ids=[sid_a, sid_b, *more])
    assert twelve.n == two.n
    with pytest.raises(si.IntelligenceError):
        si.collection(db_session, now=NOW, security_ids=list(range(1, si.MAX_PAGE + 2)))


def test_a_stock_renamed_after_the_last_closed_session_is_found_by_id_not_by_its_new_symbol(
    db_session, models
):
    inst, sid = s4._ficto(db_session, models)
    old = inst.tradingsymbol
    new = "RENAMEDFX"
    writer.set_symbol(
        db_session, sid, new, D3 + timedelta(days=1)
    )  # first session under the new symbol: after as_of
    inst.tradingsymbol = (
        new  # a sync already put the new symbol on the instrument row (what a position shows)
    )
    db_session.flush()
    by_symbol = si.collection(db_session, now=NOW, include_research=True, symbols=[new])
    assert by_symbol["stocks"] == [] and by_symbol["unresolved_symbols"] == [new]  # the symbol match loses it
    by_id = si.collection(db_session, now=NOW, include_research=True, security_ids=[sid])
    assert _ids(by_id) == [sid] and by_id["stocks"][0]["identity"]["symbol"] == old


def test_stock_discover_and_portfolio_read_the_same_assessment_for_one_security_id(db_session, models):
    """Stock page = detail(id); Discover = collection(); Portfolio = collection(ids). Same record, same score."""
    inst, sid = s4._ficto(db_session, models)
    s4._brain(db_session, inst, 5)
    detail = si.detail(db_session, sid, now=NOW, include_research=True)
    discover = next(
        s
        for s in si.collection(db_session, now=NOW, include_research=True, limit=200)["stocks"]
        if s["identity"]["security_id"] == sid
    )
    portfolio = si.collection(db_session, now=NOW, include_research=True, security_ids=[sid])["stocks"][0]
    for h in ("5", "10", "15"):
        keys = lambda block: (  # noqa: E731
            block["latest"]["provenance"]["id"],
            block["latest"]["session_date"],
            block["latest"]["score"],
            block["latest"]["decision"],
            block["latest"]["evidence_status"],
            block["latest"]["actionable"],
        )
        assert keys(portfolio["horizons"][h]) == keys(discover["horizons"][h]) == keys(detail["horizons"][h])


def _bot_strategy(db) -> Strategy:
    s = Strategy(
        name="hil-bot",
        strategy_type="ml_swing",
        mode="paper",
        is_active=True,
        execution_mode="auto",
        params={},
    )
    db.add(s)
    db.flush()
    return s


def test_open_positions_carry_the_security_id_of_their_instrument(client, db_session, models):
    inst, sid = s4._ficto(db_session, models)
    inst.tradingsymbol = "RENAMEDPOS"  # the screen's symbol and the stock's dated symbol differ
    inst.security_id = sid  # the stored instrument link (what the identity backfill and sync write)
    strat = _bot_strategy(db_session)
    db_session.add(
        Position(
            strategy_id=strat.id,
            instrument_id=inst.id,
            mode="paper",
            quantity=3,
            entry_price=100.0,
            current_price=101.0,
            entry_at=datetime.now(UTC),
            status=PositionStatus.OPEN,
        )
    )
    db_session.commit()
    rows = client.get("/api/v1/portfolio/positions/detailed", headers=HEADERS).json()
    mine = next(r for r in rows if r["symbol"] == "RENAMEDPOS")
    assert mine["security_id"] == sid


def test_a_brain_run_carries_each_decisions_security_id_on_the_runs_own_day(
    client, db_session, models, monkeypatch
):
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    inst, sid = s4._ficto(db_session, models)
    old = inst.tradingsymbol
    writer.set_symbol(db_session, sid, "RENAMEDRUN", D3 + timedelta(days=1))
    inst.tradingsymbol = "RENAMEDRUN"
    as_of = datetime(D3.year, D3.month, D3.day, 16, 0, tzinfo=s4.IST)
    db_session.add(
        BrainRun(
            id="hil-run",
            kind="nightly",
            as_of=as_of,
            book="paper",
            live=True,
            started_at=as_of,
            status="done",
        )
    )
    db_session.flush()
    db_session.add_all(
        [
            BrainDecision(run_id="hil-run", symbol=old, kind="holding", word="HOLD", qty=3),
            BrainDecision(run_id="hil-run", symbol="NOSUCHFX", kind="idea", word="WATCH", qty=0),
        ]
    )
    db_session.commit()
    body = client.get("/api/v1/brain/runs/hil-run", headers=HEADERS).json()
    by_symbol = {d["symbol"]: d["security_id"] for d in body["decisions"]}
    assert by_symbol == {old: sid, "NOSUCHFX": None}
    assert db_session.scalars(
        select(BrainDecision.id).where(BrainDecision.run_id == "hil-run")
    ).all()  # nothing written
