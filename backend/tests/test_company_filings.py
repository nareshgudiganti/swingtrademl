"""The Company and news tab: parsing NSE filings and the plain-words rules. No database, no network."""

from datetime import date, timedelta

import pytest

from swing_trade_ml.services import company_filings as cf

# Shapes copied from NSE's real answers for KEI on 26 Oct 2026 (trimmed).
ANN = {
    "symbol": "KEI",
    "seq_id": "106825358",
    "an_dt": "22-Oct-2026 19:08:27",
    "desc": "Analysts/Institutional Investor Meet/Con. Call Updates",
    "attchmntText": "KEI Industries Limited has informed the Exchange about Schedule of meet",
    "attchmntFile": "https://nsearchives.nseindia.com/corporate/KEI_22102026190810_INTIMATION.pdf",
}
SH = {
    "symbol": "KEI",
    "date": "30-SEP-2026",
    "submissionDate": "16-OCT-2026",
    "pr_and_prgrp": "35",
    "public_val": "65",
}


def test_announcements_parse_in_ist_newest_first():
    older = {**ANN, "seq_id": "1", "an_dt": "08-Oct-2026 16:18:43"}
    rows = cf.parse_announcements([older, ANN])
    assert [r["seq_id"] for r in rows] == ["106825358", "1"]
    assert rows[0]["announced_at"].utcoffset().total_seconds() == 19800  # +05:30
    assert rows[0]["announced_at"].hour == 19
    assert rows[0]["source"] == "nse"


def test_announcement_without_id_or_time_is_dropped():
    assert cf.parse_announcements([{**ANN, "seq_id": ""}, {**ANN, "an_dt": "not a date"}]) == []


def test_shareholding_parses():
    rows, rejected = cf.parse_shareholding([SH])
    assert rejected == []
    assert rows[0]["as_of"] == date(2026, 9, 30)
    assert rows[0]["filed_on"] == date(2026, 10, 16)
    assert (rows[0]["promoter_pct"], rows[0]["public_pct"]) == (35.0, 65.0)


def test_shareholding_that_does_not_add_to_100_is_rejected_and_reported():
    rows, rejected = cf.parse_shareholding([{**SH, "public_val": "50"}])
    assert rows == []
    assert "not 100%" in rejected[0]


def test_shareholding_with_a_missing_field_is_rejected():
    rows, rejected = cf.parse_shareholding([{**SH, "pr_and_prgrp": ""}])
    assert rows == [] and rejected


def test_a_quarter_filed_twice_keeps_the_later_filing():
    later = {**SH, "submissionDate": "20-OCT-2026", "pr_and_prgrp": "34.9", "public_val": "65.1"}
    rows, _ = cf.parse_shareholding([SH, later])
    assert len(rows) == 1 and rows[0]["promoter_pct"] == 34.9


def test_price_position_wording():
    near_low = "37% below its 1-year high, close to its lowest point of the year"
    assert cf.price_position_text(63, 100, 60) == near_low
    assert cf.price_position_text(80, 100, 60) == "20% below its 1-year high"
    assert cf.price_position_text(99, 100, 60) == "At or very close to its 1-year high"


def test_wording_is_deterministic_and_never_gives_advice():
    facts = ["37% below its 1-year high", "founders and promoters hold 35%"]
    first = cf.headline_text(facts)
    assert first == cf.headline_text(facts)
    assert cf.headline_text([]) is None
    text = " ".join([first, cf.ownership_text(35, 65), cf.price_position_text(63, 100, 60)]).lower()
    for word in ("buy", "sell", "cheap", "expensive", "undervalued", "overvalued"):
        assert word not in text


def test_freshness_states():
    today = date(2026, 10, 26)
    assert cf._state(None, today, 60) == "not_available"
    assert cf._state(date(2026, 10, 22), today, 60) == "ok"
    assert cf._state(date(2026, 6, 1), today, 60) == "out_of_date"


# ------------------------------------------------------------------ database --

from datetime import UTC, datetime, time  # noqa: E402
from zoneinfo import ZoneInfo  # noqa: E402

from swing_trade_ml.db.models.market import Candle, Instrument  # noqa: E402

IST = ZoneInfo("Asia/Kolkata")
TODAY = date(2026, 10, 26)


def _stock(db, symbol="KEI", token=910001):
    inst = Instrument(instrument_token=token, tradingsymbol=symbol, exchange="NSE", is_active=True)
    db.add(inst)
    db.flush()
    return inst


def _bar(db, inst, day, close, high, low):
    db.add(
        Candle(
            instrument_id=inst.id,
            interval="day",
            ts=datetime.combine(day, time(0, 0), tzinfo=IST).astimezone(UTC),
            open=close,
            high=high,
            low=low,
            close=close,
            volume=1000,
        )
    )


def _collected(db, when):
    """Stamp every stored filing as collected at `when` (the database stamps real 'now' otherwise)."""
    from sqlalchemy import update

    from swing_trade_ml.db.models.company import CompanyAnnouncement, CompanyShareholding

    db.execute(update(CompanyAnnouncement).values(created_at=when))
    db.execute(update(CompanyShareholding).values(created_at=when))
    db.flush()


COLLECTED = datetime(2026, 10, 26, 9, 0, tzinfo=IST)


def test_storing_the_same_filings_twice_adds_nothing(db_session):
    first = cf.store(db_session, "KEI", [ANN], [SH])
    again = cf.store(db_session, "KEI", [ANN], [SH])
    assert (first.announcements_added, first.shareholding_added) == (1, 1)
    assert (again.announcements_added, again.shareholding_added) == (0, 0)


def test_view_with_no_data_says_not_available_never_a_guess(db_session):
    view = cf.build_view(db_session, "ZZNODATA", TODAY)
    assert view["headline"] is None
    assert view["results"]["state"] == "not_available"
    for key in ("price_position", "ownership", "announcements"):
        assert view[key]["state"] == "not_available"


def test_view_fills_blocks_with_source_and_date(db_session):
    inst = _stock(db_session)
    _bar(db_session, inst, date(2026, 3, 2), 6000, 6100, 5900)  # year high
    _bar(db_session, inst, date(2026, 10, 23), 3700, 3750, 3650)
    cf.store(db_session, "KEI", [ANN], [SH])
    _collected(db_session, COLLECTED)
    view = cf.build_view(db_session, "KEI", TODAY, now=COLLECTED)
    assert view["price_position"]["state"] == "ok"
    assert view["price_position"]["as_of"] == date(2026, 10, 23)
    assert view["price_position"]["text"].startswith("39% below its 1-year high")
    assert view["ownership"]["as_of"] == date(2026, 9, 30)
    assert view["ownership"]["text"].startswith("Founders and promoters hold 35%")
    assert view["announcements"]["as_of"] == date(2026, 10, 22)
    assert view["announcements"]["items"][0]["category"].startswith("Analysts")
    assert view["headline"].startswith("From the company's own filings")
    assert view["results"]["state"] == "not_available"


def test_old_shareholding_is_flagged_out_of_date_and_left_out_of_the_headline(db_session):
    cf.store(db_session, "KEI", [], [{**SH, "date": "31-MAR-2026", "submissionDate": "20-APR-2026"}])
    _collected(db_session, COLLECTED)
    view = cf.build_view(db_session, "KEI", TODAY, now=COLLECTED)
    assert view["ownership"]["state"] == "out_of_date"
    assert view["headline"] is None


def test_company_route_needs_a_login_and_returns_the_blocks(client, db_session):
    from swing_trade_ml.core.security import create_access_token
    from swing_trade_ml.db.models.session import User

    assert client.get("/api/v1/company/KEI").status_code in (401, 403)
    user = User(username="cotest", hashed_password="x", is_active=True, role="owner", plan="pro")
    db_session.add(user)
    db_session.flush()
    token = create_access_token(user.username, {"uid": user.id, "tv": 0})
    r = client.get("/api/v1/company/KEI", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    body = r.json()
    assert body["symbol"] == "KEI"
    assert body["results"]["state"] == "not_available"
    assert "does not change the brain" in body["note"]


# ----------------------------------------------- as-of cutoff (no later records) --

NOW = datetime(2026, 12, 24, 10, 0, tzinfo=IST)
DAY = date(2026, 12, 6)


def _ann(seq, an_dt):
    return {**ANN, "seq_id": seq, "an_dt": an_dt}


def _collect_one(db, seq, collected):
    from sqlalchemy import update

    from swing_trade_ml.db.models.company import CompanyAnnouncement

    db.execute(
        update(CompanyAnnouncement).where(CompanyAnnouncement.seq_id == seq).values(created_at=collected)
    )
    db.flush()


def test_filing_collected_late_is_not_in_an_earlier_days_view(db_session):
    cf.store(db_session, "KEI", [_ann("1", "05-Dec-2026 10:00:00")], [])
    _collect_one(db_session, "1", datetime(2026, 12, 20, 9, 0, tzinfo=IST))
    past = cf.build_view(db_session, "KEI", DAY, now=NOW)
    assert past["announcements"]["items"] == [] and past["announcements"]["state"] == "not_available"
    assert len(cf.build_view(db_session, "KEI", date(2026, 12, 24), now=NOW)["announcements"]["items"]) == 1


def test_filing_published_after_the_day_is_excluded_but_one_collected_that_day_is_kept(db_session):
    cf.store(db_session, "KEI", [_ann("1", "05-Dec-2026 10:00:00"), _ann("2", "07-Dec-2026 10:00:00")], [])
    _collect_one(db_session, "1", datetime(2026, 12, 5, 11, 0, tzinfo=IST))
    _collect_one(db_session, "2", datetime(2026, 12, 7, 11, 0, tzinfo=IST))
    items = cf.build_view(db_session, "KEI", DAY, now=NOW)["announcements"]["items"]
    assert [i["at"].astimezone(IST).date() for i in items] == [date(2026, 12, 5)]


def test_shareholding_filed_after_the_day_is_excluded(db_session):
    cf.store(
        db_session,
        "KEI",
        [],
        [
            {**SH, "date": "30-SEP-2026", "submissionDate": "16-OCT-2026"},
            {**SH, "date": "31-DEC-2026", "submissionDate": "10-DEC-2026"},
        ],
    )
    _collected(db_session, datetime(2026, 12, 1, tzinfo=IST))
    view = cf.build_view(db_session, "KEI", DAY, now=NOW)
    assert view["ownership"]["as_of"] == date(2026, 9, 30)
    _collected(db_session, datetime(2026, 12, 20, tzinfo=IST))  # collected late: not known on the day
    assert cf.build_view(db_session, "KEI", DAY, now=NOW)["ownership"]["state"] == "not_available"


def test_candle_after_the_day_is_excluded(db_session):
    inst = _stock(db_session)
    _bar(db_session, inst, date(2026, 12, 4), 3700, 3750, 3650)
    _bar(db_session, inst, date(2026, 12, 6), 3800, 3850, 3750)
    _bar(db_session, inst, date(2026, 12, 8), 9000, 9500, 8900)
    p = cf.build_view(db_session, "KEI", DAY, now=NOW)["price_position"]
    assert p["as_of"] == date(2026, 12, 6) and p["high_1y"] == 3850


def test_missing_timestamp_is_not_shown_as_verified_history():
    f = cf.known_on_day
    day = date(2026, 12, 6)
    assert f(datetime(2026, 12, 5, 10, tzinfo=IST), datetime(2026, 12, 5, 11, tzinfo=IST), day, NOW)
    assert not f(None, datetime(2026, 12, 5, 11, tzinfo=IST), day, NOW)
    assert not f(datetime(2026, 12, 5, 10, tzinfo=IST), None, day, NOW)
    # today's view makes no historical claim, so a missing collection time does not hide a current filing
    assert f(datetime(2026, 12, 24, 8, tzinfo=IST), None, date(2026, 12, 24), NOW)
    assert not f(None, None, date(2026, 12, 24), NOW)


def test_todays_view_is_unchanged(db_session):
    cf.store(db_session, "KEI", [ANN], [SH])
    view = cf.build_view(db_session, "KEI", TODAY, now=datetime(2026, 12, 24, tzinfo=IST))
    assert view["announcements"]["state"] == "not_available"  # collected "now" (real clock) is after TODAY
    real = cf.build_view(db_session, "KEI", datetime.now(IST).date())
    assert len(real["announcements"]["items"]) == 1 and real["ownership"]["as_of"] == date(2026, 9, 30)


# --------------------------------------- cutoff boundaries: the last microsecond of the IST day is inside --

LAST = datetime(2026, 12, 6, 23, 59, 59, 999999, tzinfo=IST)  # end of 6 Dec IST
US = timedelta(microseconds=1)


@pytest.mark.parametrize(
    ("published", "collected", "known"),
    [
        (LAST, LAST - US, True),
        (LAST + US, LAST - US, False),  # next IST midnight: published bound
        (LAST - US, LAST, True),
        (LAST - US, LAST + US, False),  # next IST midnight: collected bound
    ],
)
def test_end_of_day_boundary_is_exact(published, collected, known):
    assert cf.known_on_day(published, collected, DAY, NOW) is known


def test_now_before_end_of_day_caps_the_collected_time():
    pub = datetime(2026, 12, 6, 9, 0, tzinfo=IST)
    collected = datetime(2026, 12, 6, 15, 0, tzinfo=IST)
    assert cf.known_on_day(pub, collected, DAY, collected)
    assert not cf.known_on_day(pub, collected, DAY, collected - US)


def test_naive_now_is_refused_clearly():
    naive = datetime(2026, 12, 24, 10, 0)
    pub = datetime(2026, 12, 5, 10, tzinfo=IST)
    for collected in (pub, None):
        with pytest.raises(ValueError, match="timezone-aware"):
            cf.known_on_day(pub, collected, DAY, naive)


def test_view_refuses_a_naive_now(db_session):
    with pytest.raises(ValueError, match="timezone-aware"):
        cf.build_view(db_session, "KEI", DAY, now=datetime(2026, 12, 24, 10, 0))


def _announce(db, seq, published, collected):
    from sqlalchemy import update

    from swing_trade_ml.db.models.company import CompanyAnnouncement

    cf.store(db, "KEI", [_ann(seq, "01-Dec-2026 10:00:00")], [])
    db.execute(
        update(CompanyAnnouncement)
        .where(CompanyAnnouncement.seq_id == seq)
        .values(announced_at=published, created_at=collected)
    )
    db.flush()


def _summaries_at(view):
    return [i["at"] for i in view["announcements"]["items"]]


def test_view_boundaries_are_exact_for_published_and_collected(db_session):
    _announce(db_session, "1", LAST, LAST)
    _announce(db_session, "2", LAST + US, LAST - US)
    _announce(db_session, "3", LAST - US, LAST + US)
    assert _summaries_at(cf.build_view(db_session, "KEI", DAY, now=NOW)) == [LAST]


def test_view_caps_collected_time_at_now_when_now_is_before_the_end_of_the_day(db_session):
    now = datetime(2026, 12, 6, 12, 0, tzinfo=IST)
    early, late = now - timedelta(hours=3), now - timedelta(hours=2)
    _announce(db_session, "1", early, now)
    _announce(db_session, "2", late, now + US)  # collected after `now`, still before the end of the day
    assert _summaries_at(cf.build_view(db_session, "KEI", DAY, now=now)) == [early]


def test_view_lists_the_newest_published_first(db_session):
    times = [datetime(2026, 12, d, 10, 0, tzinfo=IST) for d in (3, 5, 1, 4, 2, 6)]
    for n, at in enumerate(times):
        _announce(db_session, str(n + 1), at, at)
    view = cf.build_view(db_session, "KEI", DAY, now=NOW)
    assert _summaries_at(view) == sorted(times, reverse=True)[: cf.SHOWN_ANNOUNCEMENTS]
    assert view["announcements"]["as_of"] == date(2026, 12, 6)


def test_view_shareholding_collected_bound_is_exact(db_session):
    cf.store(db_session, "KEI", [], [SH])
    _collected(db_session, LAST)
    assert cf.build_view(db_session, "KEI", DAY, now=NOW)["ownership"]["state"] == "ok"
    _collected(db_session, LAST + US)
    assert cf.build_view(db_session, "KEI", DAY, now=NOW)["ownership"]["state"] == "not_available"
