"""V2-M01-T02 slice N1 (owner-approved 21 Dec 2026): "what did the system hold for one bar at time T" and a
lineage check of one bar's history. Read-only. Fixture = the six-bar fixture of the T02 audit, section 4.

Known-at rule under test: a value first known after the asked time stays hidden, backfilled or not.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import event

from swing_trade_ml.db.models.market import Candle, CandleArrival, CandleCorrection, Instrument
from swing_trade_ml.services import candle_asof as ca

IST = ZoneInfo("Asia/Kolkata")
BASE = date(2026, 12, 1)  # D1; D0 is the day before


def day(n: int) -> date:
    return BASE + timedelta(days=n - 1)


def ist(n: int, hh: int = 0, mm: int = 0) -> datetime:
    """Day Dn at hh:mm IST."""
    d = day(n)
    return datetime(d.year, d.month, d.day, hh, mm, tzinfo=IST)


def bar_ts(n: int) -> datetime:
    """Daily bars are stamped IST midnight (18:30 UTC the previous day)."""
    return ist(n).astimezone(UTC)


BASE_BAR = {"open": 10.0, "high": 11.0, "low": 9.0, "close": 10.0, "volume": 100}


def _vals(**kw):
    return {**BASE_BAR, **kw}


_token = [981000]


def _instrument(db) -> Instrument:
    _token[0] += 1
    inst = Instrument(
        instrument_token=_token[0], tradingsymbol=f"ASOF{_token[0]}", exchange="NSE", is_active=True
    )
    db.add(inst)
    db.flush()
    return inst


def _candle(db, inst, n, **kw):
    db.add(Candle(instrument_id=inst.id, interval="day", ts=bar_ts(n), **_vals(**kw)))


def _arrival(db, inst, n, received_at):
    db.add(CandleArrival(instrument_id=inst.id, interval="day", ts=bar_ts(n), received_at=received_at))


def _correction(db, inst, n, at, old: dict, new: dict):
    old, new = _vals(**old), _vals(**new)
    db.add(
        CandleCorrection(
            instrument_id=inst.id,
            interval="day",
            ts=bar_ts(n),
            corrected_at=at,
            **{f"old_{k}": v for k, v in old.items()},
            **{f"new_{k}": v for k, v in new.items()},
        )
    )


@pytest.fixture()
def six(db_session):
    """The audit's six bars (D0 to D5) on one instrument. Returns (db, instrument)."""
    db = db_session
    inst = _instrument(db)
    # D1: normal. Arrives D1 18:00.
    _candle(db, inst, 1)
    _arrival(db, inst, 1, ist(1, 18))
    # D2: one correction at D3 09:00, close 100 -> 101. Arrives D2 18:00.
    _candle(db, inst, 2, close=101.0)
    _arrival(db, inst, 2, ist(2, 18))
    _correction(db, inst, 2, ist(3, 9), {"close": 100.0}, {"close": 101.0})
    # D3: arrives late, D4 10:00.
    _candle(db, inst, 3)
    _arrival(db, inst, 3, ist(4, 10))
    # D4: two corrections: volume at D5 09:00, close at D6 09:00. Arrives D4 18:00.
    _candle(db, inst, 4, close=10.5, volume=150)
    _arrival(db, inst, 4, ist(4, 18))
    _correction(db, inst, 4, ist(5, 9), {}, {"volume": 100 + 50})
    _correction(db, inst, 4, ist(6, 9), {"volume": 150}, {"volume": 150, "close": 10.5})
    # D0: legacy bar, no arrival row, no corrections.
    _candle(db, inst, 0)
    # D5 is a Saturday: the fixture keys bars by ts, not by trading day.
    # No arrival row, one correction at D6 09:00 (close 20 -> 21).
    _candle(db, inst, 5, close=21.0)
    _correction(db, inst, 5, ist(6, 9), {"close": 20.0}, {"close": 21.0})
    db.flush()
    return db, inst


def asof(six, n, at, **kw):
    db, inst = six
    return ca.bar_as_known(db, inst.id, "day", bar_ts(n), at, **kw)


# --- 1. normal bar -------------------------------------------------------------------------------
def test_a_normal_bar_is_not_there_before_it_arrives_and_known_after(six):
    before = asof(six, 1, ist(1, 17))
    assert before.state == "not_yet_arrived" and before.values is None and before.versions_seen == 0
    after = asof(six, 1, ist(1, 19))
    assert after.state == "known" and after.values.close == 10.0 and after.versions_seen == 0


def test_bar_known_at_is_the_arrival_time_or_none(six):
    db, inst = six
    assert ca.bar_known_at(db, inst.id, "day", bar_ts(1)) == ist(1, 18)
    assert ca.bar_known_at(db, inst.id, "day", bar_ts(0)) is None  # unknown, never "always known"


# --- 2. one correction ----------------------------------------------------------------------------
def test_one_correction_shows_the_old_close_before_it_and_the_new_close_after(six):
    old = asof(six, 2, ist(3, 8))
    assert old.state == "known" and old.values.close == 100.0 and old.versions_seen == 0
    new = asof(six, 2, ist(3, 10))
    assert new.values.close == 101.0 and new.versions_seen == 1


# --- 3. late arrival ------------------------------------------------------------------------------
def test_a_late_bar_is_not_known_on_its_own_evening(six):
    assert asof(six, 3, ist(3, 23)).state == "not_yet_arrived"
    assert asof(six, 3, ist(4, 11)).state == "known"


# --- 4. chain of two corrections --------------------------------------------------------------------
def test_a_chain_of_two_corrections_is_read_back_one_step_at_a_time(six):
    first = asof(six, 4, ist(5, 8))
    assert (first.values.volume, first.values.close, first.versions_seen) == (100, 10.0, 0)
    middle = asof(six, 4, ist(5, 10))
    assert (middle.values.volume, middle.values.close, middle.versions_seen) == (150, 10.0, 1)
    current = asof(six, 4, ist(6, 10))
    assert (current.values.volume, current.values.close, current.versions_seen) == (150, 10.5, 2)


# --- 5. legacy bar, no arrival row ------------------------------------------------------------------
def test_a_legacy_bar_is_arrival_unknown_and_never_known_since_forever(six):
    for at in (ist(0, 1), ist(3, 12), ist(6, 12), datetime(2030, 1, 1, tzinfo=UTC)):
        got = asof(six, 0, at)
        assert got.state == "arrival_unknown" and got.values is None
    stored = asof(six, 0, ist(6, 12), as_stored=True)  # only on request
    assert stored.state == "arrival_unknown" and stored.values.close == 10.0


def test_a_bar_with_unknown_arrival_still_gets_its_pre_correction_values_from_the_log(six):
    before = asof(six, 5, ist(6, 8))
    assert before.state == "arrival_unknown" and before.values.close == 20.0 and before.versions_seen == 0
    after = asof(six, 5, ist(6, 10))
    assert after.state == "arrival_unknown" and after.values.close == 21.0 and after.versions_seen == 1


# --- 6. known-at rule: nothing after `at` is ever applied ---------------------------------------------
def test_nothing_first_known_after_the_asked_time_leaks_in(six):
    # the late arrival (D3, known D4 10:00) and every correction are hidden at an early instant
    assert asof(six, 3, ist(4, 9, 59)).values is None
    assert asof(six, 2, ist(3, 8, 59)).values.close == 100.0  # one minute before the correction
    assert asof(six, 4, ist(5, 8, 59)).versions_seen == 0
    assert asof(six, 4, ist(6, 8, 59)).values.close == 10.0  # close fix at D6 09:00 not applied
    # the stored (current) row is never shown for a time before its last correction
    assert asof(six, 5, ist(6, 8, 59)).values.close != 21.0
    # at the exact instant a version became known, it is known (at or before)
    assert asof(six, 2, ist(3, 9)).values.close == 101.0
    assert asof(six, 1, ist(1, 18)).state == "known"


def test_a_naive_time_is_refused(six):
    with pytest.raises(ValueError):
        asof(six, 1, datetime(2026, 12, 2, 12, 0))


# --- 7. IST ---------------------------------------------------------------------------------------
def test_a_daily_bar_is_found_by_its_ist_midnight_key_and_not_by_a_utc_date(six):
    db, inst = six
    assert bar_ts(1).hour == 18 and bar_ts(1).minute == 30 and bar_ts(1).date() == day(1) - timedelta(days=1)
    assert ca.daily_bar_ts(day(1)) == bar_ts(1)
    assert ca.bar_as_known(db, inst.id, "day", ca.daily_bar_ts(day(1)), ist(1, 19)).state == "known"
    wrong = datetime(day(1).year, day(1).month, day(1).day, tzinfo=UTC)  # the UTC-date mistake
    miss = ca.bar_as_known(db, inst.id, "day", wrong, ist(1, 19))
    assert miss.state != "known" and miss.values is None


# --- 8. lineage -------------------------------------------------------------------------------------
def kinds(breaks, severity=None):
    return sorted(b.kind for b in breaks if severity is None or b.severity == severity)


def check(six, n):
    db, inst = six
    return ca.lineage_check(db, inst.id, "day", bar_ts(n))


def test_a_clean_history_has_no_break(six):
    for n in (1, 2, 3, 4, 5, 0):
        assert kinds(check(six, n), "break") == [], n


def test_the_first_value_not_retained_is_reported_but_is_not_a_break(six):
    got = check(six, 2)
    assert kinds(got) == ["first_value_not_retained"] and got[0].severity == "info"
    assert check(six, 1) == []  # no corrections, nothing to say


def test_a_hand_edited_stored_row_is_a_tail_break(six):
    db, inst = six
    db.get(Candle, (inst.id, "day", bar_ts(2))).close = 999.0
    db.flush()
    assert "tail" in kinds(check(six, 2), "break")


def test_a_broken_chain_is_reported(six):
    db, inst = six
    # a second correction whose old close does not equal the first one's new close (out-of-band write)
    _correction(db, inst, 2, ist(3, 12), {"close": 55.0}, {"close": 101.0})
    db.flush()
    assert "chain" in kinds(check(six, 2), "break")


def test_a_correction_before_the_arrival_is_an_order_break(six):
    db, inst = six
    _correction(db, inst, 1, ist(1, 12), {}, {})  # D1 arrived at 18:00; corrected "before" at 12:00
    db.flush()
    assert "order" in kinds(check(six, 1), "break")


def test_a_correction_with_no_stored_bar_is_an_orphan(six):
    db, inst = six
    _correction(db, inst, 6, ist(6, 9), {}, {"close": 12.0})  # D6 has no candle row
    db.flush()
    assert "orphan" in kinds(check(six, 6), "break")


def test_many_bars_arriving_at_one_instant_are_flagged_as_a_re_fetch(db_session):
    db = db_session
    inst = _instrument(db)
    instant = ist(9, 3)
    for n in range(1, ca.REFETCH_MIN_BARS + 1):
        _candle(db, inst, n)
        _arrival(db, inst, n, instant)
    db.flush()
    got = ca.lineage_check(db, inst.id, "day", bar_ts(1))
    assert (
        "refetch_instant" in kinds(got)
        and next(b for b in got if b.kind == "refetch_instant").severity == "info"
    )
    # a bar with its own arrival instant is not flagged
    _candle(db, inst, 20)
    _arrival(db, inst, 20, ist(20, 18))
    db.flush()
    assert ca.lineage_check(db, inst.id, "day", bar_ts(20)) == []


# --- 9. read-only -----------------------------------------------------------------------------------
def test_the_module_issues_no_write_and_repeats_itself(six):
    db, inst = six
    seen: list[str] = []

    def spy(conn, cursor, statement, parameters, context, executemany):
        seen.append(statement)

    conn = db.get_bind()
    event.listen(conn, "before_cursor_execute", spy)
    try:
        first = [ca.bar_as_known(db, inst.id, "day", bar_ts(n), ist(5, 10)) for n in range(0, 6)]
        lin = [ca.lineage_check(db, inst.id, "day", bar_ts(n)) for n in range(0, 6)]
        known = ca.bar_known_at(db, inst.id, "day", bar_ts(1))
        second = [ca.bar_as_known(db, inst.id, "day", bar_ts(n), ist(5, 10)) for n in range(0, 6)]
        lin2 = [ca.lineage_check(db, inst.id, "day", bar_ts(n)) for n in range(0, 6)]
    finally:
        event.remove(conn, "before_cursor_execute", spy)
    assert seen, "the spy saw no statements, so the test proves nothing"
    assert not [s for s in seen if s.lstrip().split(None, 1)[0].upper() in {"INSERT", "UPDATE", "DELETE"}]
    assert first == second and lin == lin2 and known == ist(1, 18)


# --- 10. import isolation ----------------------------------------------------------------------------
def test_nothing_else_in_the_app_imports_candle_asof():
    src = Path(ca.__file__).resolve().parents[1]  # .../swing_trade_ml
    me = Path(ca.__file__).resolve()
    users = [
        str(p.relative_to(src))
        for p in src.rglob("*.py")
        if p.resolve() != me and "candle_asof" in p.read_text(encoding="utf-8", errors="ignore")
    ]
    # The other read-only audit tools allowed to use it, by FULL path (a same-named file elsewhere is not
    # excused): services/universe_coverage.py (V2-M01-T07 S1) and services/scan_evidence.py (V2-M01-T03 S1,
    # the owner-only scan evidence view: SELECT only, labels what it rebuilds, never writes or scores).
    # services/stock_profile_provenance.py (V2-M01-T06): the profile's research context, same kind of reader.
    allowed = {
        "services/universe_coverage.py",
        "services/scan_evidence.py",
        "services/snapshot_evidence.py",  # V2-M01-T04 R0: owner-only snapshot evidence view, SELECT only
        "services/stock_profile_provenance.py",
    }
    users = [u for u in users if Path(u).as_posix() not in allowed]
    assert users == [], f"candle_asof must stay a read-only audit tool; used by {users}"


def test_a_tail_broken_bar_shows_the_last_correction_not_the_hand_edited_stored_row(six):
    """The stored row may have been changed out of band after `at`; only logged versions are evidence."""
    db, inst = six
    db.get(Candle, (inst.id, "day", bar_ts(2))).close = 999.0
    db.flush()
    got = asof(six, 2, ist(3, 10))
    assert got.state == "known" and got.values.close == 101.0 and got.versions_seen == 1
    # same for a bar whose arrival is unknown
    db.get(Candle, (inst.id, "day", bar_ts(5))).close = 999.0
    db.flush()
    got5 = asof(six, 5, ist(6, 10))
    assert got5.state == "arrival_unknown" and got5.values.close == 21.0
    # with no logged correction at all the stored row is the only evidence (a known bar)
    assert asof(six, 1, ist(1, 19)).values.close == 10.0
