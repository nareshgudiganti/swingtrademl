# ruff: noqa: E501 (long plain-English test text)
"""#464 Part B helper: split- and bonus-adjusted daily candles, computed on read. Unwired: nothing calls it yet.

Stored candles are raw. When a recorded split or bonus left a matching price step in them (the Part A detector says
"unadjusted"), every bar before the ex-date is divided by the factor and its volume multiplied by it, so the
history reads as if the action had always been in place. Anything the detector cannot confirm is left as stored.
Point-in-time: no candle, ex-date or stored event after ``as_of`` is used. Fictional symbols and prices only.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from fractions import Fraction

import pytest

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.corporate_actions import CorporateAction
from swing_trade_ml.db.models.feeds import UpcomingEvent
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.services import adjusted_prices as ap
from swing_trade_ml.services.split_adjustment import SplitRatio

AS_OF = date(2026, 12, 1)  # a Tuesday
TWO_FOR_ONE = SplitRatio("split", Fraction(2), "2-for-1 split")


def _days(end: date, n: int) -> list[date]:
    out, day = [], end
    while len(out) < n:
        if day.weekday() < 5:
            out.append(day)
        day -= timedelta(days=1)
    return sorted(out)


def _bars(
    end: date, n: int, step_at: int | None = None, factor: float = 2.0, price: float = 100.0
) -> list[ap.Bar]:
    """n weekday bars ending at `end`; from index step_at on, prices are divided by `factor` (a raw step)."""
    out = []
    for i, day in enumerate(_days(end, n)):
        p = price / factor if step_at is not None and i >= step_at else price
        out.append(ap.Bar(day=day, open=p, high=p * 1.01, low=p * 0.99, close=p, volume=1000.0))
    return out


# ------------------------------------------------------------------------------- the pure adjustment


def test_an_unadjusted_split_divides_every_earlier_price_and_multiplies_its_volume():
    bars = _bars(AS_OF, 30, step_at=20)
    ex = bars[20].day
    out = ap.adjust_bars(bars, [(ex, TWO_FOR_ONE)], AS_OF)
    before, after = out.bars[:20], out.bars[20:]
    assert all(b.close == pytest.approx(50.0) and b.open == pytest.approx(50.0) for b in before)
    assert all(b.high == pytest.approx(50.5) and b.low == pytest.approx(49.5) for b in before)
    assert all(b.volume == pytest.approx(2000.0) for b in before)
    assert after == tuple(bars[20:])  # on and after the ex-date: as stored
    assert [f.ex_date for f in out.applied] == [ex] and out.skipped == ()


def test_history_that_is_already_adjusted_is_left_as_stored():
    bars = _bars(AS_OF, 30)  # no step on the ex-date
    out = ap.adjust_bars(bars, [(bars[20].day, TWO_FOR_ONE)], AS_OF)
    assert out.bars == tuple(bars)
    assert out.applied == () and [f.status for f in out.skipped] == ["adjusted"]


def test_a_step_that_does_not_match_the_recorded_ratio_is_left_as_stored():
    bars = _bars(AS_OF, 30, step_at=20, factor=1.6)  # a 37.5% drop against a 2-for-1 ratio
    out = ap.adjust_bars(bars, [(bars[20].day, TWO_FOR_ONE)], AS_OF)
    assert out.bars == tuple(bars)
    assert [f.status for f in out.skipped] == ["unclear"]


def test_a_big_step_with_no_recorded_ratio_is_not_guessed():
    bars = _bars(AS_OF, 30, step_at=20)
    unknown = SplitRatio("split", None, "split (ratio not recorded)")
    out = ap.adjust_bars(bars, [(bars[20].day, unknown)], AS_OF)
    assert out.bars == tuple(bars)
    assert out.applied == () and len(out.skipped) == 1


def test_a_bonus_is_adjusted_by_one_plus_new_over_held():
    bars = _bars(AS_OF, 30, step_at=20, factor=1.5)
    bonus = SplitRatio("bonus", Fraction(3, 2), "1:2 bonus")
    out = ap.adjust_bars(bars, [(bars[20].day, bonus)], AS_OF)
    assert out.bars[0].close == pytest.approx(100.0 / 1.5)
    assert out.bars[0].volume == pytest.approx(1500.0)


def test_two_actions_compound_for_bars_before_both():
    days = _days(AS_OF, 30)
    bars = [
        ap.Bar(day=d, open=p, high=p, low=p, close=p, volume=1000.0)
        for d, p in zip(days, [400.0] * 10 + [200.0] * 10 + [100.0] * 10, strict=True)
    ]
    out = ap.adjust_bars(bars, [(days[10], TWO_FOR_ONE), (days[20], TWO_FOR_ONE)], AS_OF)
    assert [b.close for b in out.bars] == pytest.approx([100.0] * 30)
    assert out.bars[0].volume == pytest.approx(4000.0) and out.bars[15].volume == pytest.approx(2000.0)


def test_nothing_after_the_as_of_date_is_used_or_returned():
    bars = _bars(AS_OF + timedelta(days=14), 40, step_at=35)  # the step lies after AS_OF
    ex = bars[35].day
    assert ex > AS_OF
    out = ap.adjust_bars(bars, [(ex, TWO_FOR_ONE)], AS_OF)
    assert max(b.day for b in out.bars) <= AS_OF
    assert out.applied == () and out.skipped == ()  # a future ex-date is not known yet
    assert out.bars == tuple(b for b in bars if b.day <= AS_OF)


def test_the_input_bars_are_not_changed():
    bars = _bars(AS_OF, 30, step_at=20)
    copy = list(bars)
    ap.adjust_bars(bars, [(bars[20].day, TWO_FOR_ONE)], AS_OF)
    assert bars == copy


# ------------------------------------------------------------------------------- reading from the database

STORED = datetime(2026, 11, 2, 6, 0, tzinfo=UTC)  # well before AS_OF


def _ts(day: date) -> datetime:
    """Daily candle stamp: IST midnight of the trading day, stored in UTC (18:30 the previous day)."""
    return datetime(day.year, day.month, day.day, tzinfo=IST).astimezone(UTC)


def _stock(
    db, symbol: str, token: int, bars: list[ap.Bar], exchange: str = "NSE", active: bool = True
) -> Instrument:
    inst = Instrument(
        instrument_token=token,
        tradingsymbol=symbol,
        exchange=exchange,
        instrument_type="EQ",
        is_active=active,
    )
    db.add(inst)
    db.flush()
    for b in bars:
        db.add(
            Candle(
                instrument_id=inst.id,
                interval="day",
                ts=_ts(b.day),
                open=b.open,
                high=b.high,
                low=b.low,
                close=b.close,
                volume=b.volume,
            )
        )
    db.flush()
    return inst


def _action(
    db, inst: Instrument, kind: str, ex: date, num: int | None, den: int | None, created: datetime = STORED
) -> None:
    row = CorporateAction(
        instrument_id=inst.id,
        symbol=inst.tradingsymbol,
        kind=kind,
        ex_date=ex,
        ratio_numerator=num,
        ratio_denominator=den,
        status="VERIFIED",
    )
    row.created_at = created
    db.add(row)
    db.flush()


def _event(db, symbol: str, day: date, detail: str, created: datetime = STORED) -> None:
    ev = UpcomingEvent(symbol=symbol, kind="corporate_action", event_date=day, detail=detail)
    ev.created_at = created
    db.add(ev)
    db.flush()


def test_a_recorded_split_adjusts_the_stored_history_on_read(db_session):
    bars = _bars(AS_OF, 30, step_at=20)
    inst = _stock(db_session, "ZZADJA", 990_001, bars)
    _action(db_session, inst, "split", bars[20].day, 10, 5)  # face value 10 -> 5: factor 2
    out = ap.load_adjusted_bars(db_session, "ZZADJA", AS_OF)
    assert [b.day for b in out.bars] == [b.day for b in bars]  # India days, not the UTC stamp's day
    assert out.bars[0].close == pytest.approx(50.0) and out.bars[-1].close == pytest.approx(50.0)
    assert len(out.applied) == 1


def test_an_action_stored_after_the_as_of_date_is_not_known_yet(db_session):
    """No look-ahead: the ex-date is in the past, but the row was entered after AS_OF."""
    bars = _bars(AS_OF, 30, step_at=20)
    inst = _stock(db_session, "ZZADJB", 990_002, bars)
    later = datetime(2026, 12, 2, 4, 0, tzinfo=UTC)  # 09:30 IST on the day after AS_OF
    _action(db_session, inst, "split", bars[20].day, 10, 5, created=later)
    _event(db_session, "ZZADJB", bars[20].day, "Face value split from Rs 10 to Rs 5", created=later)
    out = ap.load_adjusted_bars(db_session, "ZZADJB", AS_OF)
    assert out.bars == tuple(bars) and out.applied == ()


RUN_TIME = datetime(2026, 12, 1, 10, 35, tzinfo=UTC)  # 16:05 IST on AS_OF, like the nightly Brain run
EVENING = datetime(2026, 12, 1, 17, 0, tzinfo=UTC)  # 22:30 IST on AS_OF, after that run


def test_with_a_run_time_a_record_entered_later_that_evening_is_not_known(db_session):
    """The Brain reader's as_of is the run instant: a replay of a 16:05 run must not see a 22:30 entry (review #756 #1)."""
    bars = _bars(AS_OF, 30, step_at=20)
    inst = _stock(db_session, "ZZADJC", 990_003, bars)
    _action(db_session, inst, "split", bars[20].day, 10, 5, created=EVENING)
    out = ap.load_adjusted_bars(db_session, "ZZADJC", AS_OF, known_at=RUN_TIME)
    assert out.bars == tuple(bars) and out.applied == ()


def test_with_a_run_time_a_record_entered_up_to_that_instant_is_known(db_session):
    """Same rule as DatedReader.event_rows: created_at <= as_of (the instant itself counts)."""
    bars = _bars(AS_OF, 30, step_at=20)
    inst = _stock(db_session, "ZZADJH", 990_008, bars)
    _action(db_session, inst, "split", bars[20].day, 10, 5, created=RUN_TIME)
    assert len(ap.load_adjusted_bars(db_session, "ZZADJH", AS_OF, known_at=RUN_TIME).applied) == 1


def test_without_a_run_time_date_only_callers_count_the_whole_as_of_day_in_india_time(db_session):
    bars = _bars(AS_OF, 30, step_at=20)
    inst = _stock(db_session, "ZZADJI", 990_009, bars)
    _action(db_session, inst, "split", bars[20].day, 10, 5, created=EVENING)
    assert len(ap.load_adjusted_bars(db_session, "ZZADJI", AS_OF).applied) == 1


def test_the_nse_listing_is_read_not_a_same_symbol_bse_row(db_session):
    """Instruments are unique per (exchange, symbol): read the row Part A reads (review #756 #2)."""
    _stock(db_session, "ZZADJJ", 990_010, _bars(AS_OF, 30, price=999.0), exchange="BSE")  # lower id
    bars = _bars(AS_OF, 30, step_at=20)
    inst = _stock(db_session, "ZZADJJ", 990_012, bars)
    _action(db_session, inst, "split", bars[20].day, 10, 5)
    out = ap.load_adjusted_bars(db_session, "ZZADJJ", AS_OF)
    assert out.bars[0].close == pytest.approx(50.0) and len(out.applied) == 1


def test_an_inactive_listing_is_not_read(db_session):
    _stock(db_session, "ZZADJM", 990_011, _bars(AS_OF, 30), active=False)
    assert ap.load_adjusted_bars(db_session, "ZZADJM", AS_OF) == ap.AdjustedHistory((), (), ())


def test_a_split_and_a_bonus_on_the_same_day_are_both_counted(db_session):
    """Both rows are legal (unique per kind and day); the stored step is their product (review #756 #4)."""
    bars = _bars(AS_OF, 30, step_at=20, factor=3.0)  # 2-for-1 split and a 1:2 bonus: 2 x 1.5 = 3
    inst = _stock(db_session, "ZZADJK", 990_013, bars)
    _action(db_session, inst, "split", bars[20].day, 10, 5)
    _action(db_session, inst, "bonus", bars[20].day, 1, 2)
    out = ap.load_adjusted_bars(db_session, "ZZADJK", AS_OF)
    assert out.bars[0].close == pytest.approx(100.0 / 3) and out.bars[0].volume == pytest.approx(3000.0)
    assert len(out.applied) == 1 and out.applied[0].ratio.factor == Fraction(3)


def test_a_same_day_pair_with_one_ratio_unrecorded_is_left_as_stored(db_session):
    bars = _bars(AS_OF, 30, step_at=20, factor=3.0)
    inst = _stock(db_session, "ZZADJL", 990_014, bars)
    _action(db_session, inst, "split", bars[20].day, 10, 5)
    _action(db_session, inst, "bonus", bars[20].day, None, None)
    out = ap.load_adjusted_bars(db_session, "ZZADJL", AS_OF)
    assert out.bars == tuple(bars) and out.applied == ()


def test_an_event_text_ratio_is_used_when_no_action_row_exists(db_session):
    bars = _bars(AS_OF, 30, step_at=20)
    _stock(db_session, "ZZADJD", 990_004, bars)
    _event(db_session, "ZZADJD", bars[20].day, "Face value split from Rs 10 to Rs 5")
    out = ap.load_adjusted_bars(db_session, "ZZADJD", AS_OF)
    assert out.bars[0].close == pytest.approx(50.0)


def test_dividends_never_adjust_prices(db_session):
    bars = _bars(AS_OF, 30, step_at=20)  # even with a 50% drop on the dividend day
    inst = _stock(db_session, "ZZADJE", 990_005, bars)
    _action(db_session, inst, "dividend", bars[20].day, None, None)
    _event(db_session, "ZZADJE", bars[20].day, "Dividend - Rs 50 per share")
    out = ap.load_adjusted_bars(db_session, "ZZADJE", AS_OF)
    assert out.bars == tuple(bars) and out.applied == () and out.skipped == ()


def test_candles_after_the_as_of_date_are_not_read(db_session):
    bars = _bars(AS_OF + timedelta(days=7), 30)
    _stock(db_session, "ZZADJF", 990_006, bars)
    out = ap.load_adjusted_bars(db_session, "ZZADJF", AS_OF)
    assert out.bars and max(b.day for b in out.bars) <= AS_OF


def test_reading_writes_nothing(db_session):
    bars = _bars(AS_OF, 30, step_at=20)
    inst = _stock(db_session, "ZZADJG", 990_007, bars)
    _action(db_session, inst, "split", bars[20].day, 10, 5)
    ap.load_adjusted_bars(db_session, "ZZADJG", AS_OF)
    assert not db_session.new and not db_session.dirty and not db_session.deleted
    stored = db_session.query(Candle).filter(Candle.instrument_id == inst.id).order_by(Candle.ts).first()
    assert stored.close == pytest.approx(100.0)
