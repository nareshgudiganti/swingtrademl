"""Late and corrected candles shown to a person (#565, requirements #282 G10 / A2). Read-only, admin-only.

A bar is "late" when it first reached us after the next trading session opened (09:15 IST on the next trading
day), so it could not have been used before that morning's decisions. Scratch test database."""

from __future__ import annotations

from datetime import UTC, datetime

from swing_trade_ml.db.models.market import CandleArrival, CandleCorrection, Instrument
from swing_trade_ml.services.admin_candle_log import build_candle_log
from test_admin_console import enrol, make_user, stepped

URL = "/api/v1/admin/console/candle-log"
NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
# Daily candles are stamped IST midnight = 18:30 UTC the previous day.
DAY_25 = datetime(2026, 11, 24, 18, 30, tzinfo=UTC)  # bar for Wed 25 Nov (24 Nov was a holiday)
DAY_26 = datetime(2026, 11, 25, 18, 30, tzinfo=UTC)  # bar for Thu 26 Nov


def _inst(db, sym, token):
    inst = Instrument(instrument_token=token, tradingsymbol=sym, exchange="NSE", is_active=True)
    db.add(inst)
    db.flush()
    return inst


def _arrive(db, inst, ts, received):
    db.add(CandleArrival(instrument_id=inst.id, interval="day", ts=ts, received_at=received))
    db.flush()


def test_a_bar_received_after_the_next_session_opened_is_late_and_an_on_time_one_is_not(db_session):
    a = _inst(db_session, "LATE565", 985651)
    b = _inst(db_session, "ONTIME565", 985652)
    # 25 Nov bar first seen 26 Nov 10:00 IST (04:30 UTC): after the 09:15 open, late by about 45 minutes
    _arrive(db_session, a, DAY_25, datetime(2026, 11, 26, 4, 30, tzinfo=UTC))
    # 25 Nov bar first seen 25 Nov 19:00 IST: in time
    _arrive(db_session, b, DAY_25, datetime(2026, 11, 25, 13, 30, tzinfo=UTC))
    out = build_candle_log(db_session, now=NOW)
    late = [r for r in out["late"] if r["symbol"] in {"LATE565", "ONTIME565"}]
    assert [(r["symbol"], r["day"]) for r in late] == [("LATE565", "2026-11-25")]
    assert late[0]["due_by"].startswith("2026-11-26T09:15")
    assert late[0]["received_at"].startswith("2026-11-26T10:00")


def test_a_correction_shows_the_old_and_new_close_on_its_india_day(db_session):
    inst = _inst(db_session, "FIX565", 985653)
    db_session.add(
        CandleCorrection(
            instrument_id=inst.id,
            interval="day",
            ts=DAY_26,
            old_open=1,
            old_high=1,
            old_low=1,
            old_close=100.0,
            old_volume=10,
            new_open=1,
            new_high=1,
            new_low=1,
            new_close=102.0,
            new_volume=12,
            corrected_at=datetime(2026, 11, 26, 14, 0, tzinfo=UTC),
        )
    )
    db_session.flush()
    rows = [r for r in build_candle_log(db_session, now=NOW)["corrections"] if r["symbol"] == "FIX565"]
    assert len(rows) == 1
    r = rows[0]
    assert r["day"] == "2026-11-26"  # IST day, not the UTC stamp's 25 Nov
    assert (r["old_close"], r["new_close"], r["close_change_pct"]) == (100.0, 102.0, 0.02)
    assert (r["old_volume"], r["new_volume"]) == (10, 12)


def test_only_the_window_is_listed_and_the_rule_is_stated(db_session):
    inst = _inst(db_session, "OLD565", 985654)
    old = datetime(2026, 9, 1, 18, 30, tzinfo=UTC)
    _arrive(db_session, inst, old, datetime(2026, 9, 10, 4, 30, tzinfo=UTC))
    out = build_candle_log(db_session, now=NOW, days=30)
    assert all(r["symbol"] != "OLD565" for r in out["late"])
    assert out["window_days"] == 30
    assert "09:15" in out["late_rule"]
    assert out["unknown_note"]  # bars stored before arrivals were recorded have no arrival time


def test_route_is_admin_only_and_read_only(client, db_session):
    _u, hdr = make_user(db_session, "plain_member")
    assert client.get(URL, headers=hdr).status_code == 403
    assert client.get(URL, headers={"X-API-Key": "test-api-key"}).status_code == 403
    assert client.get(URL).status_code == 401
    _a, h, _s, body = enrol(client, db_session)
    res = client.get(URL, headers=stepped(h, body["step_up_token"]))
    assert res.status_code == 200
    assert set(res.json()) >= {"late", "corrections", "late_rule", "window_days"}
    assert client.post(URL, headers=stepped(h, body["step_up_token"])).status_code == 405


# ------------------------------------------------------- arrival timing (#316: measure, do not assume)

DAY_19 = datetime(2026, 11, 18, 18, 30, tzinfo=UTC)  # bar for Thu 19 Nov
DAY_20 = datetime(2026, 11, 19, 18, 30, tzinfo=UTC)  # bar for Fri 20 Nov


def test_arrival_timing_groups_each_session_by_when_its_first_bar_reached_us():
    from swing_trade_ml.services.admin_candle_log import arrival_timing

    rows = [
        # 19 Nov: first bar the same evening (15:41 IST), a second one the next morning
        (DAY_19, datetime(2026, 11, 19, 10, 11, tzinfo=UTC)),
        (DAY_19, datetime(2026, 11, 20, 2, 0, tzinfo=UTC)),
        # 20 Nov (Fri): first seen Mon 23 Nov 15:41 IST, after Monday's open
        (DAY_20, datetime(2026, 11, 23, 10, 11, tzinfo=UTC)),
    ]
    out = arrival_timing(rows)
    by_day = {s["day"]: s for s in out["sessions"]}
    assert by_day["2026-11-19"]["first_received"].startswith("2026-11-19T15:41")
    assert (by_day["2026-11-19"]["same_day"], by_day["2026-11-19"]["before_next_open"]) == (1, 1)
    assert by_day["2026-11-19"]["first_bucket"] == "same_day"
    assert by_day["2026-11-20"]["first_bucket"] == "after_next_open"
    assert [s["day"] for s in out["sessions"]] == ["2026-11-20", "2026-11-19"]  # newest first
    assert out["first_bucket_counts"] == {"same_day": 1, "before_next_open": 0, "after_next_open": 1}
    assert "not the provider's publication time" in out["note"]


def test_arrival_timing_is_part_of_the_candle_log(db_session):
    a = _inst(db_session, "TIME316", 985661)
    _arrive(db_session, a, DAY_19, datetime(2026, 11, 19, 10, 11, tzinfo=UTC))
    out = build_candle_log(db_session, now=NOW)
    days = {s["day"]: s for s in out["arrival_timing"]["sessions"]}
    assert days["2026-11-19"]["first_bucket"] == "same_day"


def test_watchlist_coverage_separates_current_awaiting_stale_and_missing(db_session):
    from swing_trade_ml.db.models.market import Candle

    # Tue 1 Dec 2026, 16:00 IST: Tuesday's bar is expected, Monday's is the newest that must be on file.
    now = datetime(2026, 12, 1, 10, 30, tzinfo=UTC)
    bars = {
        "COVCUR": datetime(2026, 11, 30, 18, 30, tzinfo=UTC),  # Tue 1 Dec: current
        "COVWAIT": datetime(2026, 11, 29, 18, 30, tzinfo=UTC),  # Mon 30 Nov: awaiting
        "COVOLD": datetime(2026, 11, 19, 18, 30, tzinfo=UTC),  # Fri 20 Nov: stale
        "COVNONE": None,  # nothing on file: missing
    }
    for i, (sym, ts) in enumerate(bars.items()):
        inst = _inst(db_session, sym, 985670 + i)
        inst.is_watchlisted = True
        if ts:
            db_session.add(
                Candle(
                    instrument_id=inst.id, interval="day", ts=ts, open=10, high=11, low=9, close=10, volume=5
                )
            )
    db_session.flush()
    cov = build_candle_log(db_session, now=now)["coverage"]
    by_sym = {r["symbol"]: r["status"] for r in cov["stocks"]}
    assert {s: by_sym[s] for s in bars} == {
        "COVCUR": "current",
        "COVWAIT": "awaiting",
        "COVOLD": "stale",
        "COVNONE": "missing",
    }
    assert cov["expected_session"] == "2026-12-01"
    assert cov["market_wide_gap"] is None


def test_coverage_keeps_two_listings_of_one_symbol_apart_and_flags_a_broken_bar(db_session):
    from swing_trade_ml.db.models.market import Candle

    now = datetime(2026, 12, 1, 10, 30, tzinfo=UTC)  # Tue 1 Dec, 16:00 IST
    nse = _inst(db_session, "DUP353", 985690)
    bse = Instrument(instrument_token=985691, tradingsymbol="DUP353", exchange="BSE", is_active=True)
    bad = _inst(db_session, "BAD353", 985692)
    db_session.add(bse)
    db_session.flush()
    for inst, ts, high, low in (
        (nse, datetime(2026, 11, 30, 18, 30, tzinfo=UTC), 11, 9),  # current
        (bse, datetime(2026, 11, 19, 18, 30, tzinfo=UTC), 11, 9),  # stale
        (bad, datetime(2026, 11, 30, 18, 30, tzinfo=UTC), 9, 11),  # today's bar, high below low
    ):
        inst.is_watchlisted = True
        db_session.add(
            Candle(
                instrument_id=inst.id, interval="day", ts=ts, open=10, high=high, low=low, close=10, volume=5
            )
        )
    db_session.flush()
    stocks = build_candle_log(db_session, now=now)["coverage"]["stocks"]
    dup = sorted(r["status"] for r in stocks if r["symbol"] == "DUP353")
    assert dup == ["current", "stale"]
    assert [r["status"] for r in stocks if r["symbol"] == "BAD353"] == ["incomplete"]


def test_an_old_day_loaded_today_is_seen_and_history_is_grouped_apart_from_hours_late_bars(db_session):
    """Review fix: the window follows arrival time, and a history load cannot crowd out bars late by hours."""
    new = _inst(db_session, "NEW565", 985655)
    real = _inst(db_session, "REAL565", 985656)
    arrived = datetime(2026, 11, 27, 6, 0, tzinfo=UTC)  # 27 Nov 11:30 IST
    for d in (2, 3, 4, 5, 6, 9):  # October bars, 40+ days before NOW, loaded today
        _arrive(db_session, new, datetime(2026, 10, d - 1, 18, 30, tzinfo=UTC), arrived)
    _arrive(db_session, real, DAY_26, arrived)  # 26 Nov bar, due 27 Nov 09:15: 2.2 hours late
    out = build_candle_log(db_session, now=NOW)
    assert [r["symbol"] for r in out["late"] if r["symbol"].endswith("565")] == ["REAL565"]
    hist = [h for h in out["history_loaded_later"] if h["symbol"] == "NEW565"]
    assert hist == [
        {
            "symbol": "NEW565",
            "bars": 6,
            "first_day": "2026-10-02",
            "last_day": "2026-10-09",
            "received_at": hist[0]["received_at"],
        }
    ]
    assert hist[0]["received_at"].startswith("2026-11-27T11:30")
    assert "7 days" in out["history_rule"]


def test_corrections_report_their_true_total_when_the_list_is_cut(db_session, monkeypatch):
    from swing_trade_ml.services import admin_candle_log

    monkeypatch.setattr(admin_candle_log, "MAX_ROWS", 2)
    inst = _inst(db_session, "MANY565", 985657)
    for k in range(3):
        db_session.add(
            CandleCorrection(
                instrument_id=inst.id,
                interval="day",
                ts=DAY_26,
                old_open=1,
                old_high=1,
                old_low=1,
                old_close=100.0,
                old_volume=10,
                new_open=1,
                new_high=1,
                new_low=1,
                new_close=101.0 + k,
                new_volume=10,
                corrected_at=datetime(2026, 11, 26, 14, k, tzinfo=UTC),
            )
        )
    db_session.flush()
    out = build_candle_log(db_session, now=NOW)
    assert out["corrections_total"] >= 3 and len(out["corrections"]) == 2
    assert len({r["id"] for r in out["corrections"]}) == 2
