"""#259: every market-data source is judged at ITS OWN publication time.

An expected one-day publication delay is not a failure. The states: ok, expected_lag, stale, incomplete,
unavailable. Dates: Mon 7, Tue 8, Wed 9 Dec 2026 are trading days; Sat 5 Dec is not.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pytest

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.feeds import (
    BlockDeal,
    DailyDelivery,
    InstitutionalFlow,
    TradingRestriction,
    UpcomingEvent,
)
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.services import ops_digest
from swing_trade_ml.services import source_freshness as sf

MON, TUE, WED = date(2026, 12, 7), date(2026, 12, 8), date(2026, 12, 9)
FRI = date(2026, 12, 4)


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=IST)


# ------------------------------------------------------------------------------------ the timing rule alone


@pytest.mark.parametrize(
    ("now", "latest", "state"),
    [
        (at(TUE, 16, 20), TUE, sf.OK),
        (
            at(TUE, 16, 20),
            MON,
            sf.EXPECTED_LAG,
        ),  # today's evening file is not due yet: the prod read of 8 Dec
        (at(TUE, 16, 20), FRI, sf.STALE),
        (at(WED, 10, 10), TUE, sf.OK),
        (at(WED, 10, 10), MON, sf.STALE),  # Tue's file was due by Wed's open
        (at(WED, 8, 0), MON, sf.EXPECTED_LAG),  # before the open, Tue is still within its delay
        (at(date(2026, 12, 5), 11), FRI, sf.OK),  # Saturday: Friday is the newest session
        (at(TUE, 16, 20), None, sf.UNAVAILABLE),
    ],
)
def test_evening_sources_follow_the_price_rule(now, latest, state):
    expected, due = sf.expected_and_due(now)
    assert sf.classify_dated(latest, expected, due) == state


@pytest.mark.parametrize(
    ("now", "latest", "state"),
    [
        (at(WED, 8, 0), TUE, sf.OK),  # before the 08:30 load, yesterday's is the newest expected
        (at(WED, 8, 45), WED, sf.OK),
        (at(WED, 8, 45), TUE, sf.EXPECTED_LAG),  # the load window is open: not overdue yet
        (at(WED, 9, 45), TUE, sf.STALE),  # past the grace: it should have loaded
        (at(WED, 12), MON, sf.STALE),
    ],
)
def test_morning_sources_are_due_from_the_morning_load(now, latest, state):
    expected, due = sf.expected_and_due(now, morning=True)
    assert sf.classify_dated(latest, expected, due) == state


def test_an_expected_lag_is_not_a_failure_but_stale_is():
    assert sf.EXPECTED_LAG not in sf.NEEDS_A_LOOK
    assert {sf.STALE, sf.INCOMPLETE, sf.UNAVAILABLE} == sf.NEEDS_A_LOOK


# ------------------------------------------------------------------------------------------- the sources


def _delivery(db, day: date, rows: int) -> None:
    for i in range(rows):
        db.add(DailyDelivery(symbol=f"S{i}", series="EQ", trade_date=day))
    db.flush()


def _flows(db, day: date, categories=("FII", "DII")) -> None:
    for c in categories:
        db.add(InstitutionalFlow(trade_date=day, category=c, buy_value=1, sell_value=1, net_value=0))
    db.flush()


def _by_key(rows):
    return {r["key"]: r for r in rows}


def test_the_prod_picture_of_8_dec_reads_as_an_expected_lag_not_a_failure(db_session):
    """Evening files for Mon 7 Dec, read at 16:20 on Tue 8 Dec: a day behind prices, and normal."""
    _delivery(db_session, MON, 10)
    db_session.add(
        BlockDeal(
            deal_key="a",
            trade_date=MON,
            symbol="X",
            kind="bulk",
            client_name="c",
            side="BUY",
            quantity=1,
            price=1,
        )
    )
    _flows(db_session, MON)
    rows = _by_key(sf.evaluate(db_session, at(TUE, 16, 20)))
    for key in ("delivery", "bulk_deals", "fii_dii"):
        assert rows[key]["state"] == sf.EXPECTED_LAG, rows[key]
        assert "normal publication delay" in rows[key]["detail"]
        assert rows[key]["latest"] == MON.isoformat() and rows[key]["expected"] == TUE.isoformat()


def test_the_same_files_the_next_morning_are_stale(db_session):
    _delivery(db_session, MON, 10)
    _flows(db_session, MON)
    rows = _by_key(sf.evaluate(db_session, at(WED, 10, 10)))
    assert rows["delivery"]["state"] == sf.STALE and "overdue" in rows["delivery"]["detail"]
    assert rows["fii_dii"]["state"] == sf.STALE
    assert rows["delivery"]["trading_days_behind"] == 1


def test_a_source_with_nothing_stored_is_unavailable(db_session):
    rows = _by_key(sf.evaluate(db_session, at(TUE, 16, 20)))
    assert {
        r["state"] for k, r in rows.items() if k in ("delivery", "bulk_deals", "fii_dii", "restrictions")
    } == {sf.UNAVAILABLE}
    assert rows["results"]["state"] == sf.UNAVAILABLE and rows["corporate_actions"]["state"] == sf.UNAVAILABLE


def test_a_database_error_in_one_source_does_not_hide_the_later_ones(db_session, monkeypatch):
    from sqlalchemy import text

    def broken(db, now):
        db.execute(text("select * from table_that_does_not_exist"))

    monkeypatch.setattr(sf, "_delivery", broken)
    _flows(db_session, TUE)
    rows = _by_key(sf.evaluate(db_session, at(TUE, 16, 20)))
    assert rows["delivery"]["state"] == sf.UNAVAILABLE
    assert rows["fii_dii"]["state"] == sf.OK  # read after the failure, on a healthy transaction


def test_a_delivery_file_far_smaller_than_usual_is_incomplete(db_session):
    for day in (FRI, MON):
        _delivery(db_session, day, 40)
    _delivery(db_session, TUE, 5)
    row = _by_key(sf.evaluate(db_session, at(WED, 10, 10)))["delivery"]
    assert row["state"] == sf.INCOMPLETE and "5 rows" in row["detail"] and "40" in row["detail"]


def test_fii_dii_with_only_one_category_is_incomplete(db_session):
    _flows(db_session, TUE, categories=("FII",))
    row = _by_key(sf.evaluate(db_session, at(WED, 10, 10)))["fii_dii"]
    assert row["state"] == sf.INCOMPLETE and "DII" in row["detail"]


def test_watch_lists_are_due_from_the_morning_load_and_need_both_lists(db_session):
    db_session.add_all(
        [
            TradingRestriction(symbol="A", kind="ASM", stage="1", as_of=TUE),
            TradingRestriction(symbol="B", kind="GSM", stage="1", as_of=TUE),
        ]
    )
    db_session.flush()
    assert _by_key(sf.evaluate(db_session, at(TUE, 16)))["restrictions"]["state"] == sf.OK
    # next morning, inside the load window: still the previous day's lists, and not overdue yet
    assert _by_key(sf.evaluate(db_session, at(WED, 8, 45)))["restrictions"]["state"] == sf.EXPECTED_LAG
    assert _by_key(sf.evaluate(db_session, at(WED, 11)))["restrictions"]["state"] == sf.STALE
    db_session.query(TradingRestriction).filter_by(kind="GSM").delete()
    db_session.flush()
    only_asm = _by_key(sf.evaluate(db_session, at(TUE, 16)))["restrictions"]
    assert only_asm["state"] == sf.INCOMPLETE and "GSM" in only_asm["detail"]


def _event(db, kind: str, event_date: date, created: date) -> None:
    row = UpcomingEvent(symbol=f"E{event_date.day}{kind[:2]}", kind=kind, event_date=event_date, detail="")
    db.add(row)
    db.flush()
    row.created_at = datetime.combine(created, time(9, 0), tzinfo=IST).astimezone(UTC)
    db.flush()


def test_results_and_corporate_action_dates(db_session):
    now = at(WED, 11)
    _event(db_session, "results", WED + timedelta(days=5), WED)
    _event(
        db_session, "corporate_action", WED + timedelta(days=2), FRI
    )  # newest arrival is 3 trading days old
    rows = _by_key(sf.evaluate(db_session, now))
    assert rows["results"]["state"] == sf.OK and rows["results"]["dates_ahead"] == 1
    assert rows["corporate_actions"]["state"] == sf.OK
    later = _by_key(sf.evaluate(db_session, at(WED + timedelta(days=3), 11), runs={}))
    assert later["corporate_actions"]["state"] == sf.STALE  # nothing new for more than 3 trading days


def _morning_run(day: date, status: str = "ok") -> dict:
    return {
        "daily_market_feeds_morning": {
            "job_id": "daily_market_feeds_morning",
            "last_finished_at": at(day, 8, 31).astimezone(UTC).isoformat(),
            "last_status": status,
        }
    }


def test_a_feed_that_ran_with_nothing_new_is_ok_quiet_not_stale(db_session):
    _event(db_session, "corporate_action", WED + timedelta(days=9), FRI)  # newest arrival is 6 trading days old
    now = at(WED + timedelta(days=3), 11)  # Sat 12 Dec: judged as of Fri 11 Dec
    expected, _ = sf.expected_and_due(now, morning=True)
    row = _by_key(sf.evaluate(db_session, now, runs=_morning_run(expected)))["corporate_actions"]
    assert row["state"] == sf.OK_QUIET and "found nothing new" in row["detail"]
    assert sf.OK_QUIET not in sf.NEEDS_A_LOOK
    check = {c["name"]: c for c in sf.checks(db_session, now, runs=_morning_run(expected))}["Feed: corporate actions"]
    assert check["ok"] is True


def test_a_failed_or_missing_feed_run_is_still_stale_and_says_why(db_session):
    _event(db_session, "corporate_action", WED + timedelta(days=9), FRI)
    now = at(WED + timedelta(days=3), 11)
    expected, _ = sf.expected_and_due(now, morning=True)
    failed = _by_key(sf.evaluate(db_session, now, runs=_morning_run(expected, "failed")))["corporate_actions"]
    assert failed["state"] == sf.STALE and "failed" in failed["detail"]
    old = _by_key(sf.evaluate(db_session, now, runs=_morning_run(FRI)))["corporate_actions"]
    assert old["state"] == sf.STALE and "last ran" in old["detail"]
    none = _by_key(sf.evaluate(db_session, now, runs={}))["corporate_actions"]
    assert none["state"] == sf.STALE and "no record" in none["detail"]


def test_a_calendar_with_nothing_ahead_is_incomplete(db_session):
    _event(db_session, "results", MON, MON)  # only a past date
    row = _by_key(sf.evaluate(db_session, at(WED, 11)))["results"]
    assert row["state"] == sf.INCOMPLETE and "none lies ahead" in row["detail"]


def _price(db_session, symbols: int, day: date) -> list[Instrument]:
    out = []
    for i in range(symbols):
        inst = Instrument(
            instrument_token=259_000 + i,
            tradingsymbol=f"FR{i}",
            exchange="NSE",
            is_watchlisted=True,
            is_active=True,
        )
        db_session.add(inst)
        out.append(inst)
    db_session.flush()
    for inst in out:
        db_session.add(
            Candle(
                instrument_id=inst.id,
                interval="day",
                ts=datetime.combine(day, time(0), tzinfo=IST),
                open=1,
                high=1,
                low=1,
                close=1,
                volume=1,
            )
        )
    db_session.flush()
    return out


def test_price_uses_the_apps_price_rule_and_flags_thin_coverage(db_session):
    _price(db_session, 3, TUE)
    price = _by_key(sf.evaluate(db_session, at(TUE, 16, 20)))["price"]
    assert price["state"] == sf.OK
    thin = _by_key(sf.evaluate(db_session, at(WED, 16, 20)))["price"]  # Wed's candles are not in
    assert thin["state"] == sf.EXPECTED_LAG  # Wed's bar is not due until Thu's open


# ---------------------------------------------------------------------------------- daily check and digest


def test_daily_check_rows_say_expected_lag_is_information_and_stale_is_a_failure(db_session):
    _delivery(db_session, MON, 10)
    _flows(db_session, MON)
    lag = {c["name"]: c for c in sf.checks(db_session, at(TUE, 16, 20))}
    assert lag["Feed: delivery"]["ok"] is True and lag["Feed: delivery"]["level"] == "info"
    assert lag["Feed: FII/DII flows"]["ok"] is True
    stale = {c["name"]: c for c in sf.checks(db_session, at(WED, 10, 10))}
    assert stale["Feed: delivery"]["ok"] is False and stale["Feed: delivery"]["level"] == "fail"
    assert "Feed: results dates" in stale and "Feed: exchange watch lists (ASM/GSM)" in stale
    assert "Feed: prices" not in stale and "Feed: daily prices" not in stale  # prices keep their own rows


def test_the_daily_check_carries_the_rows(db_session, tmp_path):
    from swing_trade_ml.services import brain_daily_check as daily

    _delivery(db_session, MON, 10)
    _flows(db_session, MON)
    result = daily.compute(db_session, at(TUE, 16, 20).astimezone(UTC), backup_dir=str(tmp_path))
    names = {c["name"]: c for c in result["checks"]}
    assert names["Feed: delivery"]["level"] == "info" and names["Feed: results dates"]["ok"] is False


def test_the_digest_lists_sources_and_only_complains_about_real_problems(db_session):
    _delivery(db_session, MON, 10)
    _flows(db_session, MON)
    lag_section = ops_digest._freshness_section(db_session, at(TUE, 16, 20))
    assert {s["key"]: s["state"] for s in lag_section["sources"]}["delivery"] == sf.EXPECTED_LAG
    assert not any("elivery" in line for line in sf.attention_lines(lag_section["sources"]))
    stale_section = ops_digest._freshness_section(db_session, at(WED, 10, 10))
    lines = sf.attention_lines(stale_section["sources"])
    assert any(line.startswith("Delivery:") and "overdue" in line for line in lines)


def test_the_owner_endpoint_returns_every_source(client, db_session):
    body = client.get("/api/v1/ops/data-freshness", headers={"X-API-Key": "test-api-key"}).json()
    assert [s["key"] for s in body["sources"]] == [
        "price",
        "delivery",
        "bulk_deals",
        "fii_dii",
        "restrictions",
        "results",
        "corporate_actions",
    ]
    assert set(body["needs_a_look"]) <= {s["key"] for s in body["sources"]}
    assert all(s["state"] in sf.STATES for s in body["sources"])


def test_a_member_cannot_read_it(client):
    assert client.get("/api/v1/ops/data-freshness").status_code in (401, 403)
