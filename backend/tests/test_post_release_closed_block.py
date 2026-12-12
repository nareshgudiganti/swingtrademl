# ruff: noqa: E501  (long plain-English test text)
"""Post-release item 3: ONE closed-trades block (count, wins, losses, win rate, net, averages, best, worst).

Served on /portfolio/summary and on /portfolio/paper-report totals, from one function, so the screens stop
working it out four times. Win = the stored flag (net after charges above zero); zero is not a win; no trades is
"no data" (null), never 0%. The legacy `win_rate` field is left exactly as it was. Fictional data only.
"""

from __future__ import annotations

from datetime import date

import pytest

from swing_trade_ml.services import report_metrics as rm
from test_paper_reporting import HEADERS, URL, _no_trial_cutoff, _stock, _strategy, _trade  # noqa: F401


def test_empty_is_no_data_never_zero_percent():
    b = rm.closed_block([])
    assert b["count"] == 0 and b["win_rate_pct"] is None
    assert b["avg_win"] is None and b["avg_loss"] is None and b["best"] is None and b["worst"] is None


def test_a_zero_profit_trade_is_not_a_win_and_a_single_trade_has_no_worst():
    one = rm.closed_block([("AAA", 1, 0.0, False)])
    assert (one["count"], one["wins"], one["losses"], one["win_rate_pct"]) == (1, 0, 1, 0.0)
    assert one["avg_win"] is None and one["avg_loss"] == 0.0  # no wins: no average win, not 0
    assert one["best"] == {"symbol": "AAA", "security_id": 1, "net": 0.0} and one["worst"] is None


def test_a_mix_gives_the_counts_rate_averages_best_and_worst():
    b = rm.closed_block([("A", 1, 100.0, True), ("B", 2, -40.0, False), ("C", 3, 20.0, True), ("D", None, -10.0, False)])
    assert (b["count"], b["wins"], b["losses"]) == (4, 2, 2)
    assert b["win_rate_pct"] == 50.0 and b["net"] == 70.0
    assert b["avg_win"] == 60.0 and b["avg_loss"] == -25.0
    assert b["best"]["symbol"] == "A" and b["worst"] == {"symbol": "B", "security_id": 2, "net": -40.0}


def test_summary_and_the_paper_report_say_the_same_thing(client, db_session):
    s = _strategy(db_session, "pr-closed")
    a, sid_a = _stock(db_session, "PRCA")
    b, _ = _stock(db_session, "PRCB")
    _trade(db_session, s, a, date(2026, 1, 5), gross=100.0, charges=10.0)  # win, net 90
    _trade(db_session, s, b, date(2026, 1, 6), gross=-50.0, charges=5.0)  # loss, net -55
    _trade(db_session, s, a, date(2026, 1, 7), gross=5.0, charges=5.0)  # net 0: not a win
    db_session.commit()

    summary = client.get("/api/v1/portfolio/summary?book=bot&all_time=true", headers=HEADERS).json()
    closed = summary["closed"]
    assert (closed["count"], closed["wins"], closed["losses"]) == (3, 1, 2)
    assert closed["win_rate_pct"] == pytest.approx(100 / 3)
    assert closed["best"]["symbol"] == "PRCA" and closed["best"]["security_id"] == sid_a
    assert closed["worst"]["symbol"] == "PRCB"
    # the legacy fields are untouched
    assert summary["winning_trades"] == 1 and summary["win_rate"] == pytest.approx(1 / 3)

    report = client.get(URL, headers=HEADERS).json()["totals"]["closed"]
    for key in ("count", "wins", "losses", "win_rate_pct", "avg_win", "avg_loss", "net"):
        assert report[key] == pytest.approx(closed[key]), key
    assert report["best"]["symbol"] == closed["best"]["symbol"]


def test_the_paper_report_closed_net_is_the_exact_paise_total(client, db_session):
    s = _strategy(db_session, "pr-paise")
    a, _ = _stock(db_session, "PRCC")
    for i, (g, c) in enumerate([(10.005, 1.115), (0.1, 0.2), (-3.335, 0.115)]):
        _trade(db_session, s, a, date(2026, 2, 2 + i), gross=g, charges=c)
    db_session.commit()
    totals = client.get(URL, headers=HEADERS).json()["totals"]
    assert totals["closed"]["net"] == float(totals["net_inr"])


def test_no_trades_is_no_data_on_both_surfaces(client, db_session):
    summary = client.get("/api/v1/portfolio/summary?book=bot&all_time=true", headers=HEADERS).json()
    assert summary["closed"]["count"] == 0 and summary["closed"]["win_rate_pct"] is None
    assert summary["win_rate"] == 0.0  # the legacy field keeps its old (misleading) zero; the new one is null
    report = client.get(URL, headers=HEADERS).json()["totals"]["closed"]
    assert report["count"] == 0 and report["win_rate_pct"] is None


def test_the_books_stay_apart(client, db_session):
    """A trade in the bot's strategy is in the bot book; a tester trade is only in the tester book's block."""
    s = _strategy(db_session, "pr-books")
    a, _ = _stock(db_session, "PRCD")
    _trade(db_session, s, a, date(2026, 3, 2))
    db_session.commit()
    bot = client.get("/api/v1/portfolio/summary?book=bot&all_time=true", headers=HEADERS).json()["closed"]
    tester = client.get("/api/v1/portfolio/summary?book=tester", headers=HEADERS).json()
    assert bot["count"] == 1
    assert "closed" in tester and tester["closed"]["count"] == 0
