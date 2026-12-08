# ruff: noqa: E501 (long explanatory lines)
"""#390 (d9's gap): the Portfolio and Reports screens read the same stock as the Stock page.

The Stock page asks `GET /ml/stock-intelligence/resolve/{symbol}` (today, IST: `ml.py:676`) then
`GET /ml/stock-intelligence/{security_id}` (`stock_intelligence.detail`). The Portfolio line (`HoldingIntelLine.tsx`,
`fetchHeldIntel`) asks the collection for its own symbols and matches rows by symbol (`:26-27`), the Reports card
(`ResearchOutcomes.tsx:28`) asks the collection for `state=completed`. All three are the owner's read; this runs the
same service calls with fictional data and a fixed clock, and compares what each screen would show for one stock.
"""

from __future__ import annotations

from datetime import date, datetime
from itertools import count

import pytest

from identity_fixtures import daily_candle, instrument, seed_renamed_stock
from swing_trade_ml.core.market_session import IST, next_trading_day
from swing_trade_ml.services import horizon_records as hr
from swing_trade_ml.services import stock_intelligence as si
from swing_trade_ml.services.identity import ledger, resolve, writer
from test_s4_stock_intelligence import _models, _record

HORIZONS = (5, 10, 15)
SESSIONS = (date(2026, 11, 16), date(2026, 11, 17), date(2026, 11, 18))
NOW_LATE = datetime(
    2026, 12, 4, 17, 0, tzinfo=IST
)  # after the close of Fri 4 Dec: the 5-day window of 18 Nov is over
_tok = count(391_900)
_n = count(1)


@pytest.fixture()
def models(db_session):
    return _models(db_session)


def _bars(db, inst, until: date) -> None:
    day = SESSIONS[0]
    while day <= until:
        daily_candle(db, inst, day)
        day = next_trading_day(day)


def _records(db, models, security_id: int, symbol: str, sessions=SESSIONS) -> None:
    for i, d in enumerate(sessions):
        for h in HORIZONS:
            score = 0.5 + 0.01 * i + 0.001 * h
            hr.save_record(
                db,
                _record(symbol, h, d, score),
                security_id=security_id,
                model_id=models[h].id,
                scan_key=f"h{h}:{d}",
            )
            ledger.append_score(
                db,
                security_id=security_id,
                session_date=d,
                source="v1_scan",
                score=score,
                horizon_days=h,
                model_name=f"s4_model_{h}",
                model_version=f"v{h}",
                scan_key=f"h{h}:{d}",
            )
    db.flush()


# --- what each screen reads ------------------------------------------------------------------------------------


def stock_page(db, symbol: str, now: datetime) -> dict | None:
    """ml.py:676-679 (resolve, today IST) then ml.py:682 (detail), as the owner."""
    sid = resolve(db, symbol=symbol.upper(), on_date=now.astimezone(IST).date())
    return None if sid is None else si.detail(db, sid, now=now, include_research=True)


def portfolio_line(db, symbol: str, now: datetime) -> tuple[dict | None, list[str]]:
    """HoldingIntelLine.tsx fetchHeldIntel: the collection for this symbol; the row is matched by the stock's own
    symbol on the last closed session (frontend/src/trademind/HoldingIntelLine.tsx:26-28)."""
    got = si.collection(db, now=now, include_research=True, symbols=[symbol.upper()])
    rows = [s for s in got["stocks"] if (s["identity"]["symbol"] or "").upper() == symbol.upper()]
    return (rows[0] if rows else None), got["unresolved_symbols"]


def reports_rows(db, now: datetime) -> list[dict]:
    """ResearchOutcomes.tsx:28: every stock with a finished record."""
    return si.collection(db, now=now, include_research=True, state="completed", limit=200)["stocks"]


def shown(block: dict) -> dict | None:
    """What a screen can print for one horizon: the latest record's own facts and the Brain's assessment."""
    rec, brain = block.get("latest"), block.get("brain_latest")
    return {
        "record": None
        if rec is None
        else (
            rec["session_date"],
            rec["score"],
            rec["decision"],
            rec["evidence_status"],
            rec["model"],
            rec.get("lifecycle", {}).get("state"),
        ),
        "brain": None if brain is None else (brain["session_date"], brain["word"], brain["score"]),
    }


def same_view(a: dict, b: dict) -> bool:
    return a["identity"]["security_id"] == b["identity"]["security_id"] and all(
        shown(a["horizons"][str(h)]) == shown(b["horizons"][str(h)]) for h in HORIZONS
    )


# --- scenarios -----------------------------------------------------------------------------------------------------


def test_a_plain_stock_reads_the_same_on_stock_page_portfolio_and_reports(db_session, models):
    inst = instrument(db_session, f"FICTV{next(_n)}", token=next(_tok))
    sid = writer.ensure_for_instrument(db_session, inst)
    _bars(db_session, inst, NOW_LATE.date())
    _records(db_session, models, sid, inst.tradingsymbol)

    page = stock_page(db_session, inst.tradingsymbol, NOW_LATE)
    held, unresolved = portfolio_line(db_session, inst.tradingsymbol, NOW_LATE)
    assert held is not None and unresolved == []
    assert page["identity"]["security_id"] == held["identity"]["security_id"] == sid
    assert same_view(page, held)

    # Reports: the 5-day and 10-day records of 18 Nov have finished by 4 Dec (nobody hit a level: time ran out); 15D has not.
    mine = [r for r in reports_rows(db_session, NOW_LATE) if r["identity"]["security_id"] == sid]
    assert len(mine) == 1 and same_view(page, mine[0])
    assert page["horizons"]["5"]["latest"]["lifecycle"]["state"] == "completed"
    assert (
        page["horizons"]["15"]["latest"]["lifecycle"]["state"] != "completed"
    )  # its 15 sessions end on 9 Dec


def test_a_renamed_stock_keeps_one_security_id_in_all_three_views(db_session, models):
    r = seed_renamed_stock(db_session, renamed_on=date(2026, 11, 10))  # settled well before the records
    _bars(db_session, r.instrument, NOW_LATE.date())
    _records(db_session, models, r.security_id, r.new_symbol)

    page = stock_page(db_session, r.new_symbol, NOW_LATE)
    held, unresolved = portfolio_line(db_session, r.new_symbol, NOW_LATE)
    assert held is not None and unresolved == []
    assert page["identity"]["security_id"] == held["identity"]["security_id"] == r.security_id
    assert page["identity"]["symbol"] == r.new_symbol and same_view(page, held)
    mine = [x for x in reports_rows(db_session, NOW_LATE) if x["identity"]["security_id"] == r.security_id]
    assert len(mine) == 1 and mine[0]["identity"]["symbol"] == r.new_symbol and same_view(page, mine[0])


def test_a_holding_still_listed_under_the_old_symbol_is_not_found_by_either_screen(db_session, models):
    """A broker holding row may still say the OLD symbol after a rename. Both the Stock page (resolve today) and the
    Portfolio line (collection on the last closed session) refuse it: they agree, and the Portfolio says 'Not linked
    to the stock record yet' (HoldingIntelLine.tsx:63-67) rather than guessing. Pinned as today's behaviour."""
    r = seed_renamed_stock(db_session, renamed_on=date(2026, 11, 10))
    _bars(db_session, r.instrument, NOW_LATE.date())
    _records(db_session, models, r.security_id, r.new_symbol)

    assert stock_page(db_session, r.old_symbol, NOW_LATE) is None
    held, unresolved = portfolio_line(db_session, r.old_symbol, NOW_LATE)
    assert held is None and unresolved == [r.old_symbol]


def _rename_today(db, models):
    morning = datetime(
        2026, 12, 7, 10, 0, tzinfo=IST
    )  # Monday, before the close: last closed session is Fri 4 Dec
    r = seed_renamed_stock(db, renamed_on=morning.date())
    _bars(db, r.instrument, date(2026, 12, 4))
    _records(db, models, r.security_id, r.old_symbol)
    return r, morning


def test_on_the_day_of_a_rename_the_stock_page_finds_the_stock_by_its_new_symbol(db_session, models):
    r, morning = _rename_today(db_session, models)
    page = stock_page(db_session, r.new_symbol, morning)
    assert page is not None and page["identity"]["security_id"] == r.security_id


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="#390 finding A: on the day a symbol changes, the Portfolio line asks for the new symbol on the LAST CLOSED "
    "session (stock_intelligence.py:428,440), when it did not exist yet, so it says 'Not linked' while the Stock page "
    "(ml.py:676-679, resolves today) finds the stock.",
)
def test_on_the_day_of_a_rename_the_portfolio_line_finds_the_same_stock(db_session, models):
    r, morning = _rename_today(db_session, models)
    held, _ = portfolio_line(db_session, r.new_symbol, morning)
    assert held is not None and held["identity"]["security_id"] == r.security_id


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="#390 finding B: the Stock page resolves the symbol on today's date but names the stock as of the last "
    "closed session (stock_intelligence.py:312 refs_for), so opened as NEW it is headed with the OLD symbol that day.",
)
def test_on_the_day_of_a_rename_the_stock_page_is_headed_with_the_symbol_asked_for(db_session, models):
    r, morning = _rename_today(db_session, models)
    page = stock_page(db_session, r.new_symbol, morning)
    assert page["identity"]["symbol"] == r.new_symbol


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="#390 finding C: the Stock page takes the newest record of ANY age (stock_intelligence.py:318, no lower "
    "bound); the collection behind the Portfolio line and Reports only looks back RECENT_DAYS = 30 (:431), so a "
    "stock whose last record is 40 days old is 'recorded' on one and 'No record yet' on the other.",
)
def test_a_forty_day_old_record_is_read_the_same_on_the_stock_page_and_the_portfolio_line(db_session, models):
    inst = instrument(db_session, f"FICTV{next(_n)}", token=next(_tok))
    sid = writer.ensure_for_instrument(db_session, inst)
    _records(db_session, models, sid, inst.tradingsymbol, sessions=(date(2026, 10, 20),))
    now = datetime(2026, 12, 4, 17, 0, tzinfo=IST)

    page = stock_page(db_session, inst.tradingsymbol, now)
    held, _ = portfolio_line(db_session, inst.tradingsymbol, now)
    assert page["horizons"]["5"]["status"] == held["horizons"]["5"]["status"]
    assert page["horizons"]["5"]["latest"]["session_date"] == date(
        2026, 10, 20
    )  # the Stock page does show it
