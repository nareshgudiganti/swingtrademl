# ruff: noqa: E501 (long lines in test code)
"""#390 / INT-03 item 4: the stock profile lists the corporate actions known by the read time and flags a split the
stored price history is not yet adjusted for. Read only, point in time. Fictional symbols and prices."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.corporate_actions import CorporateAction
from swing_trade_ml.db.models.feeds import UpcomingEvent
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.services import stock_intelligence as si
from swing_trade_ml.services import stock_profile_corp_actions as pca
from swing_trade_ml.services.identity import writer

NOW = datetime(2026, 11, 18, 17, 0, tzinfo=IST)
AS_OF = date(2026, 11, 18)
STORED = datetime(2026, 10, 1, 6, 0, tzinfo=UTC)
_tok = iter(range(392_000, 392_100))


def _days(end: date, n: int) -> list[date]:
    out, day = [], end
    while len(out) < n:
        if day.weekday() < 5:
            out.append(day)
        day -= timedelta(days=1)
    return sorted(out)


def _stock(db, symbol, *, step_at=None, n=30):
    inst = Instrument(
        instrument_token=next(_tok),
        tradingsymbol=symbol,
        exchange="NSE",
        instrument_type="EQ",
        is_active=True,
    )
    db.add(inst)
    db.flush()
    days = _days(AS_OF, n)
    for i, d in enumerate(days):
        p = 50.0 if step_at is not None and i >= step_at else 100.0
        ts = datetime(d.year, d.month, d.day, tzinfo=IST).astimezone(UTC)
        db.add(
            Candle(instrument_id=inst.id, interval="day", ts=ts, open=p, high=p, low=p, close=p, volume=1000)
        )
    db.flush()
    return inst, days


def _action(db, inst, kind, ex, num=None, den=None, created=STORED, status="VERIFIED"):
    row = CorporateAction(
        instrument_id=inst.id,
        symbol=inst.tradingsymbol,
        kind=kind,
        ex_date=ex,
        ratio_numerator=num,
        ratio_denominator=den,
        status=status,
    )
    row.created_at = created
    db.add(row)
    db.flush()


def _event(db, symbol, day, detail, created=STORED):
    ev = UpcomingEvent(symbol=symbol, kind="corporate_action", event_date=day, detail=detail)
    ev.created_at = created
    db.add(ev)
    db.flush()


def test_an_open_split_is_listed_and_flagged_in_plain_words(db_session):
    inst, days = _stock(db_session, "ZZCA1", step_at=20)
    _action(db_session, inst, "split", days[20], 10, 5)
    got = pca.block_for(db_session, "ZZCA1", now=NOW, as_of=AS_OF)
    assert got["status"] == "listed"
    (item,) = got["items"]
    assert (item["kind"], item["ex_date"], item["when"], item["verified"]) == (
        "split",
        days[20].isoformat(),
        "recent",
        True,
    )
    assert got["price_history_status"] == "not_adjusted"
    (flag,) = got["price_history_flags"]
    assert flag["text"] == f"Price history not yet adjusted for a split on {days[20].isoformat()}."
    assert flag["sessions_left_in_window"] > 0


def test_a_split_the_prices_already_reflect_is_listed_without_a_flag(db_session):
    inst, days = _stock(db_session, "ZZCA2")  # no price step: history already adjusted
    _action(db_session, inst, "split", days[20], 10, 5)
    got = pca.block_for(db_session, "ZZCA2", now=NOW, as_of=AS_OF)
    assert len(got["items"]) == 1 and got["price_history_flags"] == []
    assert got["price_history_status"] == "no_open_split"


def test_upcoming_actions_and_a_dividend_are_listed_with_their_source(db_session):
    inst, _ = _stock(db_session, "ZZCA3")
    _action(db_session, inst, "dividend", AS_OF + timedelta(days=10), status="UNVERIFIED")
    _event(db_session, "ZZCA3", AS_OF + timedelta(days=5), "Bonus 1:2")
    got = pca.block_for(db_session, "ZZCA3", now=NOW, as_of=AS_OF)
    by_kind = {i["kind"]: i for i in got["items"]}
    assert by_kind["dividend"]["when"] == "upcoming" and by_kind["dividend"]["verified"] is False
    assert by_kind["bonus"]["source"] == "upcoming_events" and by_kind["bonus"]["when"] == "upcoming"
    assert got["price_history_flags"] == []


def test_a_row_stored_after_the_read_time_is_not_known_yet(db_session):
    inst, days = _stock(db_session, "ZZCA4", step_at=20)
    _action(db_session, inst, "split", days[20], 10, 5, created=NOW + timedelta(hours=1))
    got = pca.block_for(db_session, "ZZCA4", now=NOW, as_of=AS_OF)
    assert got["status"] == "none_known" and got["items"] == [] and got["price_history_flags"] == []


def test_nothing_known_and_no_symbol_are_explicit(db_session):
    _stock(db_session, "ZZCA5")
    assert pca.block_for(db_session, "ZZCA5", now=NOW, as_of=AS_OF)["status"] == "none_known"
    none = pca.block_for(db_session, None, now=NOW, as_of=AS_OF)
    assert none["status"] == "no_symbol" and none["price_history_status"] == "unknown"


def test_an_action_of_another_stock_is_not_shown(db_session):
    _, days = _stock(db_session, "ZZCA6")
    other, _ = _stock(db_session, "ZZCA7")
    _action(db_session, other, "split", days[20], 10, 5)
    assert pca.block_for(db_session, "ZZCA6", now=NOW, as_of=AS_OF)["items"] == []


def test_the_profile_detail_carries_the_block_and_reading_writes_nothing(db_session):
    inst, days = _stock(db_session, "ZZCA8", step_at=20)
    _action(db_session, inst, "split", days[20], 10, 5)
    sid = writer.ensure_for_instrument(db_session, inst)
    before = db_session.query(CorporateAction).count()
    got = si.detail(db_session, sid, now=NOW, include_research=False)
    assert got["corporate_actions"]["price_history_status"] == "not_adjusted"
    assert db_session.query(CorporateAction).count() == before
