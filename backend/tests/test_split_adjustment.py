# ruff: noqa: E501 (long plain-English test text)
"""#464 Part A: a read-only detector for split and bonus price steps that the stored candles were never adjusted for.

After a split the stored daily prices are raw: on the ex-date the price drops by the split ratio although nothing
happened to the company. When the drop matches the recorded ratio, the history is NOT adjusted and every model input
whose window still holds the step is distorted. This only finds and reports that; it changes no candle, score or
decision. Factor convention (as in services/corporate_action_accounting.py): shares are multiplied by the factor and
every price is divided by it, so an unadjusted step has previous close / ex-date close ~= factor.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from fractions import Fraction

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.corporate_actions import CorporateAction
from swing_trade_ml.db.models.feeds import UpcomingEvent
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.services import split_adjustment as sa
from test_admin_console import enrol, make_user, stepped

URL = "/api/v1/admin/console/split-steps"

# ------------------------------------------------------------------------------- reading the ratio


def test_a_face_value_split_text_gives_old_over_new_as_the_factor():
    r = sa.parse_event_ratio("Stock Split From Rs.10/- To Rs.2/-")
    assert (r.kind, r.factor, r.label) == ("split", Fraction(5), "5-for-1 split")
    long_form = sa.parse_event_ratio(
        "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share"
    )
    assert long_form.factor == Fraction(5)


def test_a_bonus_text_gives_one_plus_new_over_held():
    r = sa.parse_event_ratio("Bonus 1:1")
    assert (r.kind, r.factor, r.label) == ("bonus", Fraction(2), "1:1 bonus")
    assert sa.parse_event_ratio("Bonus issue 1:2").factor == Fraction(3, 2)


def test_dividends_and_results_are_not_price_resetting_actions():
    assert sa.parse_event_ratio("Dividend - Rs 5 per share") is None
    assert sa.parse_event_ratio("Results") is None
    assert sa.parse_event_ratio("") is None


def test_a_split_without_a_ratio_in_its_text_is_kept_with_an_unknown_factor():
    r = sa.parse_event_ratio("Split")
    assert (r.kind, r.factor) == ("split", None)
    assert "ratio not recorded" in r.label


def test_a_recorded_action_row_reuses_the_accounting_ratio_rules():
    assert sa.ratio_from_action("split", 10, 2).factor == Fraction(5)
    assert sa.ratio_from_action("bonus", 1, 2).factor == Fraction(3, 2)
    assert sa.ratio_from_action("bonus", 1, 2).label == "1:2 bonus"
    assert sa.ratio_from_action("dividend", 5, 1) is None
    assert sa.ratio_from_action("split", None, None).factor is None  # still a split, ratio unknown


# ------------------------------------------------------------------------------- classifying the step


def test_a_drop_that_matches_the_ratio_means_the_prices_are_not_adjusted():
    assert sa.classify_step(100.0, 50.0, Fraction(2)) == sa.UNADJUSTED
    assert (
        sa.classify_step(100.0, 52.0, Fraction(2)) == sa.UNADJUSTED
    )  # an ordinary day's move on top is fine
    assert sa.classify_step(100.0, 20.5, Fraction(5)) == sa.UNADJUSTED


def test_no_step_on_the_ex_date_means_the_history_was_adjusted():
    assert sa.classify_step(100.0, 98.0, Fraction(2)) == sa.ADJUSTED


def test_a_move_that_is_neither_is_unclear_and_not_reported_as_unadjusted():
    assert sa.classify_step(100.0, 70.0, Fraction(2)) == sa.UNCLEAR


def test_a_ratio_too_small_to_tell_apart_from_a_normal_day_is_unclear():
    assert sa.classify_step(100.0, 91.0, Fraction(11, 10)) == sa.UNCLEAR  # a 1:10 bonus is a 9% step


def test_a_reverse_split_step_up_is_caught_too():
    assert sa.classify_step(10.0, 100.0, Fraction(1, 10)) == sa.UNADJUSTED


def test_with_an_unknown_ratio_a_big_step_is_treated_as_unadjusted_and_a_quiet_day_as_adjusted():
    assert sa.classify_step(100.0, 50.0, None) == sa.UNADJUSTED  # caution: likely raw prices
    assert sa.classify_step(100.0, 99.0, None) == sa.ADJUSTED


# ------------------------------------------------------------------------------- one event against its candles


def _bars(end: date, n: int, step_at: int | None = None, factor: float = 2.0) -> list[tuple[date, float]]:
    """n weekday bars ending on `end`; from index `step_at` prices are divided by `factor` (an unadjusted split)."""
    days: list[date] = []
    d = end
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    days.reverse()
    return [
        (day, (100.0 + 0.1 * (i % 3)) / (factor if step_at is not None and i >= step_at else 1.0))
        for i, day in enumerate(days)
    ]


AS_OF = date(2026, 12, 1)  # a Tuesday
# Rows the tests store are dated before AS_OF. Leaving created_at to the real clock made every DB test here fail
# from 2 Dec 2026 on: the rows looked stored after AS_OF and the look-ahead guard rightly skipped them.
STORED = datetime(2026, 11, 30, 6, 0, tzinfo=UTC)


def test_an_unadjusted_step_inside_the_window_is_reported_in_plain_english_with_sessions_left():
    bars = _bars(AS_OF, 300, step_at=260)  # the ex-date bar is 40 sessions back, counting itself
    ex = bars[260][0]
    f = sa.assess_event("RELIANCE", ex, sa.parse_event_ratio("Bonus 1:1"), bars, AS_OF)
    assert f.status == sa.UNADJUSTED
    assert f.sessions_since == 40 and f.sessions_left == 252 - 40 and f.in_window
    assert f.message == (
        f"RELIANCE: 1:1 bonus on {ex.day} {ex.strftime('%b %Y')}; stored prices are not adjusted, "
        "so its scores may be distorted for about 212 more sessions."
    )


def test_a_step_older_than_the_window_is_no_longer_in_it():
    bars = _bars(AS_OF, 300, step_at=10)
    f = sa.assess_event("OLD", bars[10][0], sa.ratio_from_action("split", 2, 1), bars, AS_OF)
    assert f.status == sa.UNADJUSTED and not f.in_window and f.sessions_left == 0


def test_candles_and_events_after_the_as_of_date_are_never_used():
    bars = _bars(AS_OF + timedelta(days=14), 300, step_at=295)  # the step is after AS_OF
    later_ex = bars[295][0]
    assert later_ex > AS_OF
    assert sa.assess_event("FUT", later_ex, sa.ratio_from_action("split", 2, 1), bars, AS_OF) is None
    # an ex-date before AS_OF whose bar would only exist after it: no ex-date bar on file, nothing claimed
    f = sa.assess_event(
        "FUT", AS_OF, sa.ratio_from_action("split", 2, 1), [b for b in bars if b[0] < AS_OF], AS_OF
    )
    assert f.status == sa.NO_PRICES


def test_when_the_ex_date_has_no_bar_the_next_stored_session_is_used():
    bars = _bars(AS_OF, 60, step_at=50)
    ex = bars[50][0]
    missing_ex_bar = [
        b for b in bars if b[0] != ex
    ]  # e.g. the bar was never stored; the next session shows the step
    f = sa.assess_event("GAP", ex, sa.ratio_from_action("split", 2, 1), missing_ex_bar, AS_OF)
    assert f.status == sa.UNADJUSTED and f.sessions_since == 9


# ------------------------------------------------------------------------------- the database wrapper


def _ts(day: date) -> datetime:
    """Daily candle stamp: IST midnight of the trading day, stored in UTC (18:30 the previous day)."""
    return datetime(day.year, day.month, day.day, tzinfo=IST).astimezone(UTC)


def _stock(db, symbol: str, token: int, bars: list[tuple[date, float]]) -> Instrument:
    inst = Instrument(
        instrument_token=token, tradingsymbol=symbol, exchange="NSE", instrument_type="EQ", is_active=True
    )
    db.add(inst)
    db.flush()
    for day, close in bars:
        db.add(
            Candle(
                instrument_id=inst.id,
                interval="day",
                ts=_ts(day),
                open=close,
                high=close,
                low=close,
                close=close,
                volume=1000,
            )
        )
    db.flush()
    return inst


def _event(db, symbol: str, day: date, detail: str, created: datetime | None = None) -> None:
    ev = UpcomingEvent(symbol=symbol, kind="corporate_action", event_date=day, detail=detail)
    ev.created_at = created if created is not None else STORED
    db.add(ev)
    db.flush()


def _mine(report: dict, prefix: str) -> list[dict]:
    return [r for r in report["stocks"] if r["symbol"].startswith(prefix)]


def test_the_report_lists_an_unadjusted_split_and_skips_adjusted_ones_and_dividends(db_session):
    raw = _bars(AS_OF, 120, step_at=100)
    _stock(db_session, "S464RAW", 946401, raw)
    _event(db_session, "S464RAW", raw[100][0], "Stock Split From Rs.10/- To Rs.5/-")
    adj = _bars(AS_OF, 120)
    _stock(db_session, "S464ADJ", 946402, adj)
    _event(db_session, "S464ADJ", adj[100][0], "Stock Split From Rs.10/- To Rs.5/-")
    div = _bars(AS_OF, 120, step_at=100)  # a 50% drop on a DIVIDEND day is not excused or explained here
    _stock(db_session, "S464DIV", 946403, div)
    _event(db_session, "S464DIV", div[100][0], "Dividend - Rs 5 per share")
    out = sa.build_split_report(db_session, as_of=AS_OF)
    mine = _mine(out, "S464")
    assert [r["symbol"] for r in mine] == ["S464RAW"]
    row = mine[0]
    assert row["ex_date"] == raw[100][0].isoformat() and row["action"] == "2-for-1 split"
    assert row["sessions_since"] == 20 and row["sessions_left"] == 232
    assert "not adjusted" in row["message"]
    assert out["as_of"] == AS_OF.isoformat() and out["lookback_sessions"] == 252
    assert out["checked"] >= 2 and out["adjusted"] >= 1
    assert "No scores, trades or prices are changed" in out["note"]


def test_a_recorded_corporate_action_ratio_wins_over_the_event_text_and_is_listed_once(db_session):
    bars = _bars(AS_OF, 80, step_at=70, factor=3.0)
    inst = _stock(db_session, "S464CA", 946404, bars)
    ex = bars[70][0]
    _event(db_session, "S464CA", ex, "Bonus")  # no ratio in the text
    db_session.add(
        CorporateAction(
            instrument_id=inst.id,
            symbol="S464CA",
            kind="bonus",
            ex_date=ex,
            ratio_numerator=2,
            ratio_denominator=1,
            status="VERIFIED",
            created_at=STORED,
        )
    )
    db_session.flush()
    mine = _mine(sa.build_split_report(db_session, as_of=AS_OF), "S464CA")
    assert len(mine) == 1 and mine[0]["action"] == "2:1 bonus" and mine[0]["source"] == "corporate_actions"


def test_an_event_stored_after_the_as_of_date_is_not_known_yet(db_session):
    bars = _bars(AS_OF, 80, step_at=70)
    _stock(db_session, "S464LATE", 946405, bars)
    _event(db_session, "S464LATE", bars[70][0], "Bonus 1:1", created=datetime(2026, 12, 5, 6, 0, tzinfo=UTC))
    assert _mine(sa.build_split_report(db_session, as_of=AS_OF), "S464LATE") == []
    later = sa.build_split_report(db_session, as_of=date(2026, 12, 7))
    assert [r["symbol"] for r in _mine(later, "S464LATE")] == ["S464LATE"]


def test_the_candle_day_is_the_india_day_not_the_utc_stamp(db_session):
    """A bar stamped 18:30 UTC on 23 Nov is the 24 Nov session. Reading the UTC date would put the step one day early
    and compare the ex-date close with itself."""
    bars = _bars(AS_OF, 30, step_at=20)
    _stock(db_session, "S464IST", 946406, bars)
    _event(db_session, "S464IST", bars[20][0], "Bonus 1:1")
    mine = _mine(sa.build_split_report(db_session, as_of=AS_OF), "S464IST")
    assert len(mine) == 1 and mine[0]["sessions_since"] == 10


# ------------------------------------------------------------------------------- the admin route


def test_route_is_admin_only_and_read_only(client, db_session):
    _u, hdr = make_user(db_session, "plain_member_464")
    assert client.get(URL, headers=hdr).status_code == 403
    assert client.get(URL).status_code == 401
    _a, h, _s, body = enrol(client, db_session, name="boss464")
    res = client.get(URL, headers=stepped(h, body["step_up_token"]))
    assert res.status_code == 200, res.text
    assert set(res.json()) >= {"as_of", "lookback_sessions", "stocks", "checked", "note"}
    assert client.post(URL, headers=stepped(h, body["step_up_token"])).status_code == 405
