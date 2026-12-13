# ruff: noqa: E501, F811  (long plain-English test text; pytest fixtures imported by name)
"""Features 6 + 7: closed paper trades by period (day, month, quarter, Indian financial year, custom dates), filtered
by date, stock (security_id) and horizon, with a CSV that adds up to the screen to the paisa.

Fictional stocks (RPT*) and amounts only. The money is checked in whole paise: a total is the exact sum of its rows,
on the screen and in the file. Isolation is the same as `/portfolio/trades` (book, plan visibility)."""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from brain_m18_fixtures import instrument, v1_strategy
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import ModelStatus, TransactionType
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.db.models.trading import Trade
from swing_trade_ml.services import costs
from swing_trade_ml.services import paper_reporting as pr
from swing_trade_ml.services.identity import writer
from test_plans import _user, plans_on  # noqa: F401 - fixture

IST = ZoneInfo("Asia/Kolkata")
HEADERS = {"X-API-Key": "test-api-key"}  # the owner
URL = "/api/v1/portfolio/paper-report"
CSV_URL = "/api/v1/portfolio/paper-report.csv"
_tokens = iter(range(979_001, 979_999))


@pytest.fixture(autouse=True)
def _no_trial_cutoff(monkeypatch):
    """Most tests here use old fictional dates; the trial-start cutoff has its own tests below."""
    monkeypatch.setattr(settings, "PAPER_TRIAL_START_DATE", None)


def _strategy(db, name, *, model_name="swing_classifier", type_="ml_swing", private=False):
    s = v1_strategy(db, name=name, strategy_type=type_)
    s.params = {"model_name": model_name} if model_name else {}
    s.owner_private = private
    db.flush()
    return s


def _model(db, name, horizon):
    db.add(
        MLModel(
            name=name, version=f"v-{horizon}", algorithm="lightgbm", status=ModelStatus.ACTIVE,
            artifact_path="/nowhere/m.joblib", prediction_horizon_days=horizon,
        )
    )  # fmt: skip
    db.flush()


def _stock(db, symbol):
    inst = instrument(db, symbol, next(_tokens))
    return inst, writer.ensure_for_instrument(db, inst)


def _trade(db, strategy, inst, exit_day: date, *, gross=100.0, charges=10.0, net=None, mode="paper", at=time(15, 30), win=None):
    exit_at = datetime.combine(exit_day, at, tzinfo=IST)
    net = gross - charges if net is None else net
    t = Trade(
        strategy_id=strategy.id, instrument_id=inst.id, mode=mode, symbol=inst.tradingsymbol, quantity=10,
        entry_price=100.0, exit_price=100.0 + gross / 10, entry_at=exit_at - timedelta(days=5), exit_at=exit_at,
        holding_days=5, gross_pnl=gross, charges=charges, net_pnl=net, return_pct=gross / 1000,
        exit_reason="TARGET", is_win=(net > 0) if win is None else win,
    )  # fmt: skip
    db.add(t)
    db.flush()
    return t


def _scoped(db, **kw):
    from sqlalchemy import select

    from swing_trade_ml.db.models.trading import Strategy

    return pr.load_rows(
        db, select(Trade, Strategy).outerjoin(Strategy, Strategy.id == Trade.strategy_id).where(Trade.mode == "paper"), **kw
    )


# ----------------------------------------------------------------------------------------- periods


@pytest.mark.parametrize(
    "day,fy_key,quarter",
    [
        (date(2026, 3, 31), "2025", "2025-Q4"),  # last day of FY 2025-26
        (date(2026, 4, 1), "2026", "2026-Q1"),  # first day of FY 2026-27
        (date(2025, 6, 30), "2025", "2025-Q1"),
        (date(2025, 7, 1), "2025", "2025-Q2"),
        (date(2025, 12, 31), "2025", "2025-Q3"),
        (date(2026, 1, 1), "2025", "2025-Q4"),
    ],
)
def test_indian_financial_year_and_its_quarters(day, fy_key, quarter):
    assert pr.period_of("fy", day)[0] == fy_key
    assert pr.period_of("quarter", day)[0] == quarter


def test_period_bounds_and_labels_are_stated_in_plain_words():
    _key, label, first, last = pr.period_of("fy", date(2025, 11, 5))
    assert (label, first, last) == ("FY 2025-26", date(2025, 4, 1), date(2026, 3, 31))
    assert pr.period_of("quarter", date(2026, 2, 10))[1:] == ("Q4 FY 2025-26", date(2026, 1, 1), date(2026, 3, 31))
    assert pr.period_of("quarter", date(2025, 11, 5))[2:] == (date(2025, 10, 1), date(2025, 12, 31))
    assert pr.period_of("month", date(2024, 2, 10))[2:] == (date(2024, 2, 1), date(2024, 2, 29))  # leap year
    assert pr.period_of("day", date(2025, 11, 5))[2:] == (date(2025, 11, 5), date(2025, 11, 5))
    assert "1 April to 31 March" in pr.FY_NOTE


def test_unknown_period_is_refused():
    with pytest.raises(pr.ReportError):
        pr.period_of("week", date(2025, 1, 1))
    with pytest.raises(pr.ReportError):
        pr.summarise([], "week")


# ----------------------------------------------------------------------------------------- money in paise


def test_paise_rounding_is_half_up_and_formatting_is_plain():
    assert pr.to_paise(10.005) == 1001 and pr.to_paise(-10.005) == -1001 and pr.to_paise(None) == 0
    assert pr.to_paise(0.1 + 0.2) == 30
    assert pr.inr(-5) == "-0.05" and pr.inr(123456) == "1234.56" and pr.inr(0) == "0.00"


def test_totals_are_the_exact_sum_of_the_rows_screen_and_file_alike(db_session):
    s = _strategy(db_session, "rpt-bot")
    inst, _ = _stock(db_session, "RPTA")
    odd = [(10.005, 1.115), (0.1, 0.2), (-3.335, 0.115), (1234.565, 21.995), (-0.005, 0.005)]  # awkward float paise
    for i, (g, c) in enumerate(odd):
        _trade(db_session, s, inst, date(2026, 1, 5) + timedelta(days=i * 20), gross=g, charges=c)
    rows = _scoped(db_session)
    summary = pr.summarise(rows, "month")
    assert sum(p["gross_paise"] for p in summary["periods"]) == summary["totals"]["gross_paise"] == sum(r.gross_p for r in rows)
    assert sum(p["charges_paise"] for p in summary["periods"]) == summary["totals"]["charges_paise"]
    assert summary["totals"]["net_paise"] == summary["totals"]["gross_paise"] - summary["totals"]["charges_paise"]
    parsed = list(csv.reader(io.StringIO(pr.to_csv(rows).lstrip(pr.BOM))))
    body, total = parsed[1:-1], parsed[-1]
    assert [parsed[0][8], parsed[0][9], parsed[0][10]] == ["gross_inr", "charges_inr", "net_inr"]
    assert total[0] == "TOTAL"
    # file rows add up to the file's total, and to the screen's total, to the paisa
    for col, key in ((8, "gross_inr"), (9, "charges_inr"), (10, "net_inr")):
        assert sum(pr.to_paise(float(r[col])) for r in body) == pr.to_paise(float(total[col])) == pr.to_paise(float(summary["totals"][key]))


def test_csv_has_a_bom_and_one_row_per_trade_newest_first(db_session):
    s = _strategy(db_session, "rpt-bot2")
    inst, sid = _stock(db_session, "RPTB")
    for d in (date(2026, 1, 5), date(2026, 2, 9)):
        _trade(db_session, s, inst, d)
    text = pr.to_csv(_scoped(db_session))
    assert text.startswith(pr.BOM)
    rows = list(csv.reader(io.StringIO(text.lstrip(pr.BOM))))
    assert [r[0] for r in rows[1:-1]] == ["2026-02-09", "2026-01-05"] and rows[1][2] == str(sid)
    assert rows[1][-1] == pr.NOT_RECORDED  # a trade stores no rule version: never guessed
    assert pr.NOT_RECORDED in pr.DEFINITIONS["rule_version"]


def test_a_stored_net_that_disagrees_by_a_paisa_is_counted_not_hidden(db_session):
    s = _strategy(db_session, "rpt-bot3")
    inst, _ = _stock(db_session, "RPTC")
    _trade(db_session, s, inst, date(2026, 1, 5), gross=100.0, charges=10.0, net=89.0)
    _trade(db_session, s, inst, date(2026, 1, 6), gross=100.0, charges=10.0)
    totals = pr.summarise(_scoped(db_session), "month")["totals"]
    assert totals["net_differs_from_stored"] == 1 and totals["net_paise"] == 18000  # net is always gross - charges


def test_charges_are_the_apps_own_cost_rules(db_session):
    """The definition says charges come from compute_charges: a trade closed with those charges reads back the same."""
    s = _strategy(db_session, "rpt-bot4")
    inst, _ = _stock(db_session, "RPTD")
    buy_b, buy_t = costs.compute_charges(1000.0, TransactionType.BUY)
    sell_b, sell_t = costs.compute_charges(1100.0, TransactionType.SELL)
    total = buy_b + buy_t + sell_b + sell_t
    _trade(db_session, s, inst, date(2026, 1, 5), gross=100.0, charges=total)
    row = _scoped(db_session)[0]
    assert row.charges_p == pr.to_paise(total) and row.net_p == row.gross_p - row.charges_p


# ----------------------------------------------------------------------------------------- filters


def test_date_range_includes_both_end_days_in_india_time(db_session):
    s = _strategy(db_session, "rpt-f1")
    inst, _ = _stock(db_session, "RPTE")
    _trade(db_session, s, inst, date(2026, 1, 9), at=time(23, 59))  # just before the day ends in India
    _trade(db_session, s, inst, date(2026, 1, 10), at=time(0, 0))
    _trade(db_session, s, inst, date(2026, 1, 12), at=time(9, 15))
    _trade(db_session, s, inst, date(2026, 1, 13), at=time(0, 0))
    got = _scoped(db_session, since=date(2026, 1, 10), until=date(2026, 1, 12))
    assert sorted(r.exit_day for r in got) == [date(2026, 1, 10), date(2026, 1, 12)]
    with pytest.raises(pr.ReportError):
        _scoped(db_session, since=date(2026, 2, 1), until=date(2026, 1, 1))


def test_stock_filter_uses_the_permanent_id_and_survives_a_rename(db_session):
    s = _strategy(db_session, "rpt-f2")
    a, sid_a = _stock(db_session, "RPTF")
    b, sid_b = _stock(db_session, "RPTG")
    _trade(db_session, s, a, date(2026, 1, 5))
    _trade(db_session, s, b, date(2026, 1, 6))
    a.tradingsymbol = "RPTFNEW"  # the stock is renamed after its trade; the trade row keeps the old text
    db_session.flush()
    assert [r.security_id for r in _scoped(db_session, security_ids=[sid_a])] == [sid_a]
    assert {r.security_id for r in _scoped(db_session)} == {sid_a, sid_b}


def test_horizon_filter_comes_from_the_strategys_model_and_never_guesses(db_session):
    _model(db_session, "rpt_h5", 5)
    _model(db_session, "rpt_h15", 15)
    s5 = _strategy(db_session, "rpt-h5", model_name="rpt_h5")
    s15 = _strategy(db_session, "rpt-h15", model_name="rpt_h15")
    none = _strategy(db_session, "rpt-none", model_name=None)
    inst, _ = _stock(db_session, "RPTH")
    for st, d in ((s5, 5), (s15, 6), (none, 7)):
        _trade(db_session, st, inst, date(2026, 1, d))
    assert [r.strategy for r in _scoped(db_session, horizons=[5])] == ["rpt-h5"]
    assert [r.strategy for r in _scoped(db_session, horizons=[5, 15])] == ["rpt-h15", "rpt-h5"]
    assert {r.horizon_days for r in _scoped(db_session)} == {5, 15, None}  # no horizon filter: all, unknown stays unknown


def test_period_groups_cross_the_financial_year_boundary_correctly(db_session):
    s = _strategy(db_session, "rpt-p1")
    inst, _ = _stock(db_session, "RPTI")
    for d in (date(2026, 3, 30), date(2026, 3, 31), date(2026, 4, 1), date(2026, 4, 2)):
        _trade(db_session, s, inst, d, gross=100.0, charges=0.0)
    fy = pr.summarise(_scoped(db_session), "fy")["periods"]
    assert [(p["label"], p["trades"]) for p in fy] == [("FY 2026-27", 2), ("FY 2025-26", 2)]
    q = pr.summarise(_scoped(db_session), "quarter")["periods"]
    assert [p["label"] for p in q] == ["Q1 FY 2026-27", "Q4 FY 2025-26"]


# ----------------------------------------------------------------------------------------- the routes


def test_owner_screen_and_file_agree_exactly_and_the_year_filter_matches_its_dates(client, db_session):
    s = _strategy(db_session, "rpt-bot-api")
    inst, sid = _stock(db_session, "RPTJ")
    _trade(db_session, s, inst, date(2026, 3, 31), gross=250.555, charges=12.335)
    _trade(db_session, s, inst, date(2026, 4, 1), gross=-80.1, charges=9.9)
    db_session.commit()
    by_year = client.get(URL, params={"period": "fy", "fy": 2025, "book": "bot"}, headers=HEADERS).json()
    by_dates = client.get(URL, params={"period": "fy", "since": "2025-04-01", "until": "2026-03-31", "book": "bot"}, headers=HEADERS).json()
    assert by_year["totals"] == by_dates["totals"] and by_year["totals"]["trades"] == 1
    assert by_year["periods"][0]["label"] == "FY 2025-26" and "1 April to 31 March" in by_year["financial_year_note"]
    everything = client.get(URL, params={"book": "bot", "security_id": sid}, headers=HEADERS).json()
    resp = client.get(CSV_URL, params={"book": "bot", "security_id": sid}, headers=HEADERS)
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/csv")
    assert resp.content.startswith(b"\xef\xbb\xbf")
    lines = list(csv.reader(io.StringIO(resp.text.lstrip("\ufeff"))))
    total = lines[-1]
    assert (total[8], total[9], total[10]) == (everything["totals"]["gross_inr"], everything["totals"]["charges_inr"], everything["totals"]["net_inr"])
    assert len(lines) - 2 == everything["rows_total"] == 2


def test_bad_filters_are_refused_in_plain_words(client, db_session):
    assert client.get(URL, params={"fy": 2025, "since": "2025-04-01"}, headers=HEADERS).status_code == 422
    assert client.get(URL, params={"since": "2026-02-01", "until": "2026-01-01"}, headers=HEADERS).status_code == 422
    assert client.get(URL, params={"period": "week"}, headers=HEADERS).status_code == 422
    assert client.get(URL).status_code in (401, 403)  # sign-in needed


def test_rows_are_capped_on_screen_but_the_totals_and_file_cover_every_row(client, db_session):
    s = _strategy(db_session, "rpt-cap")
    inst, _ = _stock(db_session, "RPTK")
    for i in range(7):
        _trade(db_session, s, inst, date(2026, 1, 1) + timedelta(days=i), gross=10.0, charges=1.0)
    db_session.commit()
    body = client.get(URL, params={"book": "bot", "row_limit": 3}, headers=HEADERS).json()
    assert len(body["rows"]) == 3 and body["rows_total"] == 7 and body["rows_truncated"] is True
    assert body["totals"]["trades"] == 7 and body["totals"]["net_inr"] == "63.00"
    assert len(client.get(CSV_URL, params={"book": "bot"}, headers=HEADERS).text.strip().splitlines()) == 9  # head + 7 + total


def test_a_plan_member_sees_only_their_own_visible_book(client, db_session, plans_on):
    base = _strategy(db_session, "rpt-member-bot")
    real = _strategy(db_session, "real_trading", type_="ml_swing", private=True)
    tester = _strategy(db_session, "tester_paper", type_="tester_paper", private=True)
    inst, _ = _stock(db_session, "RPTL")
    _trade(db_session, base, inst, date(2026, 1, 5), gross=100.0, charges=10.0)
    for private in (real, tester):
        _trade(db_session, private, inst, date(2026, 1, 6), gross=999.0, charges=1.0)
    db_session.commit()
    member = _user(db_session, "rpt-pro", plan="pro")
    body = client.get(URL, params={"book": "bot"}, headers=member).json()
    assert [r["strategy"] for r in body["rows"]] == ["rpt-member-bot"] and body["totals"]["net_inr"] == "90.00"
    file = client.get(CSV_URL, params={"book": "bot"}, headers=member).text
    assert "999" not in file and "real_trading" not in file and "tester_paper" not in file
    for blocked in ("real", "tester", "all"):
        assert client.get(URL, params={"book": blocked}, headers=member).status_code == 403, blocked
        assert client.get(CSV_URL, params={"book": blocked}, headers=member).status_code == 403, blocked


def test_a_tester_can_only_export_the_tester_book(client, db_session):
    base = _strategy(db_session, "rpt-t-bot")
    tester_strategy = _strategy(db_session, "tester_paper", type_="tester_paper", private=True)
    inst, _ = _stock(db_session, "RPTM")
    _trade(db_session, base, inst, date(2026, 1, 5), gross=500.0, charges=0.0)
    _trade(db_session, tester_strategy, inst, date(2026, 1, 6), gross=7.0, charges=0.0)
    db_session.commit()
    user = _user(db_session, "rpt-tester", role="tester")
    mine = client.get(URL, params={"book": "tester"}, headers=user)
    assert mine.status_code == 200 and [r["strategy"] for r in mine.json()["rows"]] == ["tester_paper"]
    for blocked in ("bot", "real", "all"):
        assert client.get(URL, params={"book": blocked}, headers=user).status_code == 403
        assert client.get(CSV_URL, params={"book": blocked}, headers=user).status_code == 403


def test_the_report_changes_nothing(client, db_session):
    s = _strategy(db_session, "rpt-ro")
    inst, _ = _stock(db_session, "RPTN")
    t = _trade(db_session, s, inst, date(2026, 1, 5))
    db_session.commit()
    before = (t.gross_pnl, t.charges, t.net_pnl, db_session.query(Trade).count())
    client.get(URL, params={"book": "bot"}, headers=HEADERS)
    client.get(CSV_URL, params={"book": "bot"}, headers=HEADERS)
    db_session.expire_all()
    assert (t.gross_pnl, t.charges, t.net_pnl, db_session.query(Trade).count()) == before



class _CountingRow:
    """A stand-in row that counts how often its exit day is read."""

    reads = 0
    gross_p, charges_p, net_p, is_win, net_differs_from_stored = 100, 10, 90, True, False
    symbol, security_id = "CNT", None  # read by the closed-trades block

    def __init__(self, day):
        self._day = day

    @property
    def exit_day(self):
        _CountingRow.reads += 1
        return self._day


def test_custom_dates_read_each_row_once_not_once_per_row_per_row():
    _CountingRow.reads = 0
    rows = [_CountingRow(date(2026, 1, 1) + timedelta(days=i)) for i in range(50)]
    out = pr.summarise(rows, "custom", dates_chosen=True)
    assert _CountingRow.reads <= 2 * len(rows)  # was ~3 reads per row, each over all rows
    assert out["periods"][0]["first_day"] == "2026-01-01" and out["periods"][0]["last_day"] == "2026-02-19"


def test_custom_without_dates_is_labelled_all_dates_not_chosen_dates():
    rows = [_CountingRow(date(2026, 1, 1)), _CountingRow(date(2026, 1, 9))]
    assert pr.summarise(rows, "custom")["periods"][0]["label"] == "All dates"
    assert pr.summarise(rows, "custom", dates_chosen=True)["periods"][0]["label"] == "Chosen dates"


def test_report_total_equals_history_total_when_there_are_pre_trial_trades(client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "PAPER_TRIAL_START_DATE", date(2026, 9, 28))
    s = _strategy(db_session, "rpt-trial")
    inst, _ = _stock(db_session, "RPTT")
    _trade(db_session, s, inst, date(2026, 9, 1), gross=500.0)  # before the trial: excluded everywhere
    _trade(db_session, s, inst, date(2026, 10, 2), gross=100.0)
    _trade(db_session, s, inst, date(2026, 11, 2), gross=-40.0)
    db_session.commit()
    hist = client.get("/api/v1/portfolio/trades", params={"book": "bot"}, headers=HEADERS).json()
    rep = client.get(URL, params={"book": "bot"}, headers=HEADERS).json()
    assert len(hist) == rep["totals"]["trades"] == rep["rows_total"] == 2
    assert round(sum(t["net_pnl"] for t in hist), 2) == float(rep["totals"]["net_inr"])
    custom = client.get(URL, params={"book": "bot", "since": "2026-01-01"}, headers=HEADERS).json()
    assert custom["totals"]["trades"] == 2  # a custom date cannot reach before the trial start
    csv_lines = list(csv.reader(io.StringIO(client.get(CSV_URL, params={"book": "bot"}, headers=HEADERS).text.lstrip("﻿"))))
    assert len(csv_lines) - 2 == 2


def test_csv_total_label_is_singular_for_one_trade_and_plural_otherwise(db_session):
    s = _strategy(db_session, "rpt-sing")
    inst, _ = _stock(db_session, "RPTS")
    _trade(db_session, s, inst, date(2026, 10, 5))
    label = lambda: list(csv.reader(io.StringIO(pr.to_csv(_scoped(db_session)).lstrip("﻿"))))[-1][1]  # noqa: E731
    assert label() == "1 trade"
    _trade(db_session, s, inst, date(2026, 10, 6))
    assert label() == "2 trades"


# ----------------------------------------------------------------------------------------- calendar quarter


@pytest.mark.parametrize(
    "text,first,last",
    [
        ("2026-Q1", date(2026, 1, 1), date(2026, 3, 31)),
        ("2026-Q2", date(2026, 4, 1), date(2026, 6, 30)),
        ("2026-Q3", date(2026, 7, 1), date(2026, 9, 30)),
        ("2026-Q4", date(2026, 10, 1), date(2026, 12, 31)),
        ("2024-Q1", date(2024, 1, 1), date(2024, 3, 31)),
    ],
)
def test_calendar_quarter_bounds(text, first, last):
    assert pr.calendar_quarter_bounds(text) == (first, last)


@pytest.mark.parametrize("bad", ["2026-Q5", "2026-Q0", "26-Q1", "2026Q1", "Q1", "", "2026-q1"])
def test_a_badly_written_calendar_quarter_is_refused(bad):
    with pytest.raises(pr.ReportError):
        pr.calendar_quarter_bounds(bad)


def test_calendar_quarters_differ_from_financial_year_quarters(db_session):
    """1 Feb 2026 is Q1 of calendar 2026 but Q4 of FY 2025-26; 1 Apr 2026 is Q2 of calendar 2026, Q1 of FY 2026-27."""
    s = _strategy(db_session, "rpt-cq1")
    inst, _ = _stock(db_session, "RPTCQ")
    for d in (date(2026, 2, 1), date(2026, 3, 31), date(2026, 4, 1), date(2026, 12, 31), date(2027, 1, 1)):
        _trade(db_session, s, inst, d, gross=100.0, charges=0.0)
    cal = pr.summarise(_scoped(db_session), "cquarter")["periods"]
    assert [(p["key"], p["label"], p["trades"]) for p in cal] == [
        ("2027-Q1", "Q1 2027 (Jan-Mar)", 1),
        ("2026-Q4", "Q4 2026 (Oct-Dec)", 1),
        ("2026-Q2", "Q2 2026 (Apr-Jun)", 1),
        ("2026-Q1", "Q1 2026 (Jan-Mar)", 2),
    ]
    fy_q = pr.summarise(_scoped(db_session), "quarter")["periods"]
    assert [p["label"] for p in fy_q] == ["Q4 FY 2026-27", "Q3 FY 2026-27", "Q1 FY 2026-27", "Q4 FY 2025-26"]
    assert cal[0]["first_day"] == "2027-01-01" and cal[0]["last_day"] == "2027-03-31"


def test_the_calendar_quarter_filter_matches_its_dates_and_the_file_adds_up_to_the_screen(client, db_session):
    s = _strategy(db_session, "rpt-cq-api")
    inst, sid = _stock(db_session, "RPTCQA")
    _trade(db_session, s, inst, date(2025, 12, 31), gross=11.11, charges=1.01)
    _trade(db_session, s, inst, date(2026, 1, 1), gross=250.555, charges=12.335)
    _trade(db_session, s, inst, date(2026, 3, 31), gross=-80.1, charges=9.9)
    _trade(db_session, s, inst, date(2026, 4, 1), gross=7.77, charges=0.77)
    db_session.commit()
    by_quarter = client.get(URL, params={"period": "cquarter", "calendar_quarter": "2026-Q1", "book": "bot"}, headers=HEADERS).json()
    by_dates = client.get(URL, params={"period": "cquarter", "since": "2026-01-01", "until": "2026-03-31", "book": "bot"}, headers=HEADERS).json()
    assert by_quarter["totals"] == by_dates["totals"] and by_quarter["totals"]["trades"] == 2
    assert [p["key"] for p in by_quarter["periods"]] == ["2026-Q1"]
    resp = client.get(CSV_URL, params={"calendar_quarter": "2026-Q1", "book": "bot", "security_id": sid}, headers=HEADERS)
    lines = list(csv.reader(io.StringIO(resp.text.lstrip("﻿"))))
    total = lines[-1]
    assert (total[8], total[9], total[10]) == (by_quarter["totals"]["gross_inr"], by_quarter["totals"]["charges_inr"], by_quarter["totals"]["net_inr"])
    assert len(lines) - 2 == by_quarter["rows_total"] == 2


def test_csv_total_equals_screen_total_for_every_period_kind_and_a_custom_range(client, db_session):
    """Whatever the grouping, the screen total and the file's TOTAL row come from the same rows."""
    s = _strategy(db_session, "rpt-every")
    inst, _ = _stock(db_session, "RPTEV")
    for i, d in enumerate((date(2025, 5, 5), date(2025, 11, 20), date(2026, 2, 10), date(2026, 5, 3))):
        _trade(db_session, s, inst, d, gross=100.0 + i * 33.337, charges=3.333 * (i + 1))
    db_session.commit()
    for params in (
        {"calendar_quarter": "2026-Q1"},
        {"fy": 2025},
        {"since": "2025-06-01", "until": "2026-03-01"},
        {},
    ):
        csv_resp = client.get(CSV_URL, params={"book": "bot", **params}, headers=HEADERS)
        total = list(csv.reader(io.StringIO(csv_resp.text.lstrip("﻿"))))[-1]
        for period in pr.PERIODS:
            screen = client.get(URL, params={"period": period, "book": "bot", **params}, headers=HEADERS).json()
            assert (total[8], total[9], total[10]) == (screen["totals"]["gross_inr"], screen["totals"]["charges_inr"], screen["totals"]["net_inr"]), (period, params)
            assert sum(p["trades"] for p in screen["periods"]) == screen["totals"]["trades"]


def test_calendar_quarter_cannot_be_mixed_with_dates_or_a_year_or_be_misspelt(client, db_session):
    assert client.get(URL, params={"calendar_quarter": "2026-Q1", "since": "2026-01-01"}, headers=HEADERS).status_code == 422
    assert client.get(URL, params={"calendar_quarter": "2026-Q1", "fy": 2025}, headers=HEADERS).status_code == 422
    assert client.get(URL, params={"calendar_quarter": "2026-Q9"}, headers=HEADERS).status_code == 422
    assert client.get(CSV_URL, params={"calendar_quarter": "nope"}, headers=HEADERS).status_code == 422
    assert client.get(URL, params={"period": "cquarter"}, headers=HEADERS).status_code == 200


def test_csv_text_cells_that_look_like_formulas_are_quoted_and_numbers_are_untouched():
    from datetime import datetime

    row = pr.PaperRow(
        trade_id=1, exit_day=date(2026, 1, 5), exit_at=datetime(2026, 1, 5, 10, 0), symbol="=RPTINJ", security_id=None,
        strategy="=rpt-evil", horizon_days=5, shares=1, buy_price=100.0, sell_price=87.5, gross_p=-1250,
        charges_p=50, net_p=-1300, return_pct=-0.125, exit_reason="@sneaky", is_win=False, net_differs_from_stored=False,
    )  # fmt: skip
    parsed = list(csv.reader(io.StringIO(pr.to_csv([row]).lstrip(pr.BOM))))
    body, total = parsed[1], parsed[-1]
    assert body[1] == "'=RPTINJ" and body[3] == "'=rpt-evil" and body[12] == "'@sneaky"  # shown as text, never run
    assert body[8:11] == ["-12.50", "0.50", "-13.00"]  # amounts unchanged: a negative number stays a number
    assert body[11] == "-0.1250" and body[5] == "1"
    for lead in ("+x", "-x", "@x", "\tx", "\rx"):
        assert pr._text_cell(lead) == "'" + lead
    assert pr._text_cell("TCS") == "TCS" and pr._text_cell(None) == ""
    assert total[0] == "TOTAL" and total[8:11] == ["-12.50", "0.50", "-13.00"]  # paise-exact totals unchanged
