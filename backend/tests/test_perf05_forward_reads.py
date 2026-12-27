# ruff: noqa: E501, F811  (long plain-English test text; pytest fixtures imported by name)
"""PERF-05 (TM-069): each forward paper-trading page reads only the rows it shows, and shows the same figures.

The pages used to load the whole run (every daily mark, fill, exit and block of every portfolio) for one day or one
position. These tests pin what is read, and check the figures against the stored rows read directly with SQL."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import event, text

from swing_trade_ml.services import paper_forward_positions as fp
from swing_trade_ml.services import paper_forward_view as fv
from swing_trade_ml.services import stock_intelligence as si
from test_ec_position_history import fwd  # noqa: F401 - fixture
from test_p0_end_to_end import world  # noqa: F401 - fixture
from test_simulation_store import RUN, sim  # noqa: F401 - fixture


@pytest.fixture()
def run(fwd):
    """The stored forward run of the position tests, with its start day recorded so the Today page answers too."""
    db = fwd["db"]
    db.execute(
        text("update sim_forward_runs set config = (config::jsonb || jsonb_build_object('start_session', cast(:d as text)))::json where run_key = :r"),
        {"d": fwd["sessions"][0].isoformat(), "r": RUN},
    )
    db.expire_all()
    return fwd


@pytest.fixture()
def reads(monkeypatch):
    """How many rows each page took from each simulation table."""
    seen: dict[str, int] = {}
    real = fv._Forward.rows

    def rows(self, query):
        got = real(self, query)
        for t in query.get_final_froms():
            seen[t.name] = seen.get(t.name, 0) + len(got)
        return got

    monkeypatch.setattr(fv._Forward, "rows", rows)
    return seen


def _sql(db, q: str, **p):
    return db.execute(text(q), p).mappings().all()


def _count(db, table: str) -> int:
    return db.execute(text(f"select count(*) from {table}")).scalar_one()


def test_today_reads_only_the_marks_of_the_latest_day(run, reads):
    db = run["db"]
    got = fv.today(db, RUN)
    last = date.fromisoformat(got["figures_as_of"])
    on_the_day = _sql(db, "select count(*) n from sim_marks where session_date = :d", d=last)[0]["n"]
    assert reads.get("sim_marks", 0) == on_the_day < _count(db, "sim_marks")
    assert "sim_blocks" not in reads  # Today shows no held-back ideas


def test_todays_figures_match_the_stored_rows(run):
    db = run["db"]
    got = fv.today(db, RUN)
    assert got["portfolios"]
    for p in got["portfolios"]:
        days = _sql(db, "select equity, cash from sim_days where portfolio_id = :p order by session_date desc limit 2", p=p["id"])
        held = _sql(db, "select count(*) n from sim_marks where portfolio_id = :p and session_date = :d", p=p["id"], d=date.fromisoformat(got["figures_as_of"]))
        assert (p["equity"], p["cash"], p["open_trades"]) == (days[0]["equity"], days[0]["cash"], held[0]["n"])
        assert p["day_return"] == days[0]["equity"] / days[1]["equity"] - 1
        assert p["total_return"] == days[0]["equity"] / p["balance_inr"] - 1


def test_a_portfolio_whose_records_stop_early_keeps_the_open_trades_of_its_own_last_day(run):
    db, sessions = run["db"], run["sessions"]
    pid, last = _sql(db, "select portfolio_id, session_date from sim_marks where session_date < :d order by session_date desc, id limit 1", d=sessions[-1])[0].values()
    db.execute(text("delete from sim_days where portfolio_id = :p and session_date > :d"), {"p": pid, "d": last})
    want = _sql(db, "select count(*) n from sim_marks where portfolio_id = :p and session_date = :d", p=pid, d=last)[0]["n"]
    got = next(p for p in fv.today(db, RUN)["portfolios"] if p["id"] == pid)
    assert want > 0 and got["open_trades"] == want


def test_a_split_on_an_older_day_still_names_who_held_the_stock(run):
    db = run["db"]
    row = _sql(db, "select m.session_date, m.symbol from sim_marks m where m.session_date < :d order by m.id limit 1", d=run["sessions"][-1])[0]
    db.execute(
        text("insert into sim_checks (run_key, session_date, name, component, expected, actual, passed) values (:r, :d, 'no_split_suspected', 'data', 'none', :s, false)"),
        {"r": RUN, "d": row["session_date"], "s": row["symbol"]},
    )
    want = {
        r["persona_key"]
        for t in ("sim_marks", "sim_exits")
        for r in _sql(db, f"select p.persona_key from {t} x join sim_portfolios p on p.id = x.portfolio_id where x.session_date = :d and x.symbol = :s", d=row["session_date"], s=row["symbol"])
    }
    got = fv.today(db, RUN)
    assert want and got["split_warnings"] == [{"date": row["session_date"].isoformat(), "stocks": row["symbol"], "portfolios": sorted(want)}]
    assert {p["persona_key"] for p in got["portfolios"] if p["split_affected"]} == want


def test_one_day_reads_that_days_marks_and_blocks_and_nothing_later(run, reads):
    db, day = run["db"], run["sessions"][len(run["sessions"]) // 2]
    got = fv.journal_day(db, RUN, day)
    for table, op in (("sim_marks", "="), ("sim_blocks", "="), ("sim_fills", "<="), ("sim_exits", "<="), ("sim_days", "<=")):
        n = _sql(db, f"select count(*) n from {table} where session_date {op} :d", d=day)[0]["n"]
        assert reads.get(table, 0) == n, table
    for key, table in (("opened", "sim_fills"), ("closed", "sim_exits"), ("held_back", "sim_blocks")):
        assert len(got[key]) == _sql(db, f"select count(*) n from {table} where session_date = :d", d=day)[0]["n"], key


def test_the_positions_list_reads_no_marks_days_or_blocks(run, reads):
    assert fp.positions(run["db"], RUN)["positions"]
    assert not {"sim_marks", "sim_days", "sim_blocks"} & set(reads)


def test_one_position_reads_only_its_own_stock_in_its_own_portfolio(run, reads):
    db = run["db"]
    p = fp.positions(db, RUN)["positions"][0]
    reads.clear()
    got = fp.position_history(db, RUN, p["portfolio"], p["security_id"], date.fromisoformat(p["opened_on"]))
    for table in ("sim_marks", "sim_fills", "sim_exits"):
        n = _sql(db, f"select count(*) n from {table} x join sim_portfolios p on p.id = x.portfolio_id where p.persona_key = :k and x.security_id = :s", k=p["portfolio"], s=p["security_id"])[0]["n"]
        assert reads.get(table, 0) == n, table
    assert "sim_blocks" not in reads and "sim_days" not in reads
    assert got["days"][0]["date"] == p["opened_on"]


def test_one_position_sends_at_most_50_statements(run):
    db = run["db"]
    p = fp.positions(db, RUN)["positions"][0]
    sent: list[str] = []
    engine = db.get_bind()
    engine = getattr(engine, "engine", engine)

    def count(conn, cursor, statement, parameters, context, many):
        sent.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        assert fp.position_history(db, RUN, p["portfolio"], p["security_id"])["profile_read"] is True
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert 0 < len(sent) <= 50, len(sent)


def test_the_short_profile_read_gives_the_same_histories_as_the_full_one(run):
    from datetime import datetime, time

    db, sessions = run["db"], run["sessions"]
    p = fp.positions(db, RUN)["positions"][0]
    now = datetime.combine(sessions[-1], time(23, 0), tzinfo=fv.IST)
    ask = {"now": now, "include_research": True, "since": sessions[0], "until": sessions[-1], "known_by": now}
    full = si.detail(db, p["security_id"], **ask)
    short = si.detail(db, p["security_id"], **ask, histories_only=True)
    assert short == {"horizons": full["horizons"]}
    assert si.detail(db, -1, **ask, histories_only=True) is None


def test_one_day_shows_a_portfolio_that_stopped_early_on_its_own_last_day(run):
    db, sessions = run["db"], run["sessions"]
    pid, last = _sql(db, "select portfolio_id, session_date from sim_marks where session_date < :d order by session_date desc, id limit 1", d=sessions[-1])[0].values()
    db.execute(text("delete from sim_days where portfolio_id = :p and session_date > :d"), {"p": pid, "d": last})
    want = _sql(db, "select count(*) n from sim_marks where portfolio_id = :p and session_date = :d", p=pid, d=last)[0]["n"]
    got = {p["id"]: p for p in fv.journal_day(db, RUN, sessions[-1])["portfolios"]}
    assert want > 0 and got[pid]["open_trades"] == want
    for i, p in got.items():
        days = _sql(db, "select equity, cash from sim_days where portfolio_id = :p and session_date <= :d order by session_date desc limit 2", p=i, d=sessions[-1])
        assert (p["equity"], p["cash"]) == (days[0]["equity"], days[0]["cash"])
        assert p["day_return"] == days[0]["equity"] / days[1]["equity"] - 1
        assert p["total_return"] == days[0]["equity"] / p["balance_inr"] - 1


def test_ledger_rows_come_back_in_the_order_they_were_stored(run):
    db = run["db"]
    # Rewriting the first row moves it to the end of the table, where a read without an order would return it last.
    first = _sql(db, "select min(id) i from sim_exits")[0]["i"]
    db.execute(text("update sim_exits set proceeds = proceeds where id = :i"), {"i": first})
    s = fv._Forward(db)
    ids = [r["id"] for r in fv._ledger(s, fv._stored(s, RUN)["portfolios"], "exits")]
    assert len(ids) > 1 and ids == sorted(ids)
