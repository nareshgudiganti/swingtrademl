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


def portfolio_line_by_id(db, security_id: int, now: datetime) -> dict | None:
    """HoldingIntelLine.tsx after #798: a holding that knows its id is asked for and matched by that id only."""
    got = si.collection(db, now=now, include_research=True, security_ids=[security_id])
    rows = [s for s in got["stocks"] if s["identity"]["security_id"] == security_id]
    return rows[0] if rows else None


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


def test_on_the_day_of_a_rename_the_portfolio_line_finds_the_same_stock(db_session, models):
    """#390 finding A, closed by INT-02 (#798): a holding that knows its security_id asks by id, so the new symbol not
    yet existing on the last closed session no longer matters."""
    r, morning = _rename_today(db_session, models)
    held = portfolio_line_by_id(db_session, r.security_id, morning)
    page = stock_page(db_session, r.new_symbol, morning)
    assert held is not None and held["identity"]["security_id"] == r.security_id and same_view(page, held)


def test_on_the_day_of_a_rename_the_stock_page_is_headed_with_the_symbol_asked_for(db_session, models):
    r, morning = _rename_today(db_session, models)
    page = stock_page(db_session, r.new_symbol, morning)
    assert page["identity"]["symbol"] == r.new_symbol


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


def test_a_forty_day_old_record_shows_the_same_on_every_way_of_asking(db_session, models):
    """Finding C: the page (detail), the line asked by symbol and the line asked by id all show the old record."""
    inst = instrument(db_session, f"FICTW{next(_n)}", token=next(_tok))
    sid = writer.ensure_for_instrument(db_session, inst)
    _records(db_session, models, sid, inst.tradingsymbol, sessions=(date(2026, 10, 20),))
    now = datetime(2026, 12, 4, 17, 0, tzinfo=IST)
    page = stock_page(db_session, inst.tradingsymbol, now)
    by_symbol, _ = portfolio_line(db_session, inst.tradingsymbol, now)
    by_id = portfolio_line_by_id(db_session, sid, now)
    assert same_view(page, by_symbol) and same_view(page, by_id)
    assert by_id["horizons"]["5"]["latest"]["session_date"] == date(2026, 10, 20)


def test_asking_for_old_records_costs_the_same_number_of_statements_however_many_stocks(db_session, models):
    """The any-age rule stays bounded: ONE latest-per-horizon statement for the whole list, not one per stock."""
    from test_s4_stock_intelligence import _Counter

    def stale_stock():
        inst = instrument(db_session, f"FICTX{next(_n)}", token=next(_tok))
        sid = writer.ensure_for_instrument(db_session, inst)
        _records(db_session, models, sid, inst.tradingsymbol, sessions=(date(2026, 10, 20),))
        return inst, sid

    now = datetime(2026, 12, 4, 17, 0, tzinfo=IST)
    (a, sid_a), (b, sid_b) = stale_stock(), stale_stock()
    with _Counter(db_session) as two_symbols:
        si.collection(db_session, now=now, include_research=True, symbols=[a.tradingsymbol, b.tradingsymbol])
    with _Counter(db_session) as two_ids:
        si.collection(db_session, now=now, include_research=True, security_ids=[sid_a, sid_b])
    more = [stale_stock() for _ in range(10)]
    more_symbols = [m[0].tradingsymbol for m in more]
    more_ids = [m[1] for m in more]
    with _Counter(db_session) as twelve_symbols:
        si.collection(
            db_session,
            now=now,
            include_research=True,
            symbols=[a.tradingsymbol, b.tradingsymbol, *more_symbols],
        )
    with _Counter(db_session) as twelve_ids:
        si.collection(db_session, now=now, include_research=True, security_ids=[sid_a, sid_b, *more_ids])
    assert twelve_symbols.n == two_symbols.n and twelve_ids.n == two_ids.n
    # a listing with no named stocks still only lists stocks that have a record in the 30-day window
    listed = si.collection(db_session, now=now, include_research=True, limit=200)
    assert sid_a not in [s["identity"]["security_id"] for s in listed["stocks"]]


def test_a_stock_delisted_yesterday_is_still_named_on_the_stock_page_by_its_last_session_symbol(
    db_session, models
):
    """No symbol is valid today (it ended yesterday, nothing replaced it), but the stock was named on the last closed
    session, so the page keeps that name instead of losing the stock."""
    morning = datetime(2026, 12, 7, 10, 0, tzinfo=IST)  # Monday; last closed session is Fri 4 Dec
    inst = instrument(db_session, f"FICTD{next(_n)}", token=next(_tok))
    sid = writer.ensure_for_instrument(db_session, inst)
    writer.mark_delisted(db_session, sid, date(2026, 12, 6))  # valid_to = yesterday (Sunday)
    _bars(db_session, inst, date(2026, 12, 4))
    _records(db_session, models, sid, inst.tradingsymbol)

    assert resolve(db_session, symbol=inst.tradingsymbol, on_date=morning.date()) is None  # no symbol today
    page = si.detail(db_session, sid, now=morning, include_research=True)
    assert page is not None and page["identity"]["symbol"] == inst.tradingsymbol
    assert page["identity"]["security_id"] == sid


# --- Discover and Reports on top of the above (the remaining #390 "across all views" check) ---------------------


def discover_rows(db, now: datetime) -> list[dict]:
    """The Discover / Daily Scan intelligence panel (StockIntelPanel `fetchIntelCollection`): the collection with no
    symbols named, newest first, as the owner."""
    return si.collection(db, now=now, include_research=True, limit=200)["stocks"]


def _mine(rows: list[dict], security_id: int) -> list[dict]:
    return [r for r in rows if r["identity"]["security_id"] == security_id]


def test_discover_lists_a_plain_stock_once_and_reads_like_the_stock_page(db_session, models):
    inst = instrument(db_session, f"FICTD{next(_n)}", token=next(_tok))
    sid = writer.ensure_for_instrument(db_session, inst)
    _bars(db_session, inst, NOW_LATE.date())
    _records(db_session, models, sid, inst.tradingsymbol)
    page = stock_page(db_session, inst.tradingsymbol, NOW_LATE)
    mine = _mine(discover_rows(db_session, NOW_LATE), sid)
    assert len(mine) == 1 and same_view(page, mine[0])


def test_every_screen_shows_one_security_id_and_the_same_record_for_a_renamed_stock(db_session, models):
    r = seed_renamed_stock(db_session, renamed_on=date(2026, 11, 10))
    _bars(db_session, r.instrument, NOW_LATE.date())
    _records(db_session, models, r.security_id, r.new_symbol)
    page = stock_page(db_session, r.new_symbol, NOW_LATE)
    views = {
        "stock": page,
        "portfolio (by symbol)": portfolio_line(db_session, r.new_symbol, NOW_LATE)[0],
        "portfolio (by id)": portfolio_line_by_id(db_session, r.security_id, NOW_LATE),
    }
    for name, rows in (
        ("discover", discover_rows(db_session, NOW_LATE)),
        ("reports", reports_rows(db_session, NOW_LATE)),
    ):
        found = _mine(rows, r.security_id)
        assert len(found) == 1, name
        views[name] = found[0]
    assert {v["identity"]["security_id"] for v in views.values()} == {r.security_id}
    for name, view in views.items():
        assert same_view(page, view), name
        assert view["identity"]["symbol"] == r.new_symbol, name


def test_on_the_day_of_a_rename_discover_and_reports_keep_one_security_id_and_the_same_record(
    db_session, models
):
    r, morning = _rename_today(db_session, models)
    page = stock_page(db_session, r.new_symbol, morning)
    for name, rows in (
        ("discover", discover_rows(db_session, morning)),
        ("reports", reports_rows(db_session, morning)),
    ):
        found = _mine(rows, r.security_id)
        assert len(found) == 1, name
        assert same_view(page, found[0]), name


def _identities_on_rename_day(db, models):
    r, morning = _rename_today(db, models)
    return r, {
        "stock": stock_page(db, r.new_symbol, morning)["identity"],
        "discover": _mine(discover_rows(db, morning), r.security_id)[0]["identity"],
        "reports": _mine(reports_rows(db, morning), r.security_id)[0]["identity"],
        "portfolio (by id)": portfolio_line_by_id(db, r.security_id, morning)["identity"],
    }


def test_on_the_day_of_a_rename_every_screen_names_the_stock_the_same_way(db_session, models):
    """#390 difference D, closed by `current_symbol` (#815): every screen shows today's symbol (the new one) for the
    stock, which is the one a link to the stock page must use."""
    r, identities = _identities_on_rename_day(db_session, models)
    names = {screen: i["current_symbol"] for screen, i in identities.items()}
    assert set(names.values()) == {r.new_symbol}, names


def test_on_the_day_of_a_rename_the_read_s_own_symbol_is_still_the_last_sessions(db_session, models):
    """What `symbol` means has not changed: the symbol as of the read's own date. The lists read as of the last closed
    session (the OLD symbol); the Stock page is headed with the symbol asked for (the NEW one, #802). Screens must show
    `current_symbol`, never this one, when they name or link the stock."""
    r, identities = _identities_on_rename_day(db_session, models)
    assert identities["stock"]["symbol"] == r.new_symbol
    assert {identities[k]["symbol"] for k in ("discover", "reports", "portfolio (by id)")} == {r.old_symbol}
