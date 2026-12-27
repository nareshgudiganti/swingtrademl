# ruff: noqa: E501, F811  (long plain-English test text; pytest fixtures imported by name)
"""PERF-06 (TM-069): the paper run page counts held-back ideas in the database instead of loading every one, reads only
the columns it uses, and shows the same figures. Checked against the stored rows read directly with SQL."""

from __future__ import annotations

from collections import Counter

import pytest
from sqlalchemy import event, text

from swing_trade_ml.services import paper_observatory as po
from test_p0_end_to_end import world  # noqa: F401 - fixture
from test_paper_observatory_api import stored  # noqa: F401 - fixture
from test_simulation_store import sim  # noqa: F401 - fixture


@pytest.fixture()
def reads(monkeypatch):
    """The rows the page took from each simulation table."""
    seen: dict[str, list[dict]] = {}
    real = po._Schema.rows

    def rows(self, query):
        got = real(self, query)
        for t in query.get_final_froms():
            seen.setdefault(t.name, []).extend(got)
        return got

    monkeypatch.setattr(po._Schema, "rows", rows)
    return seen


def _sql(db, q: str, **p):
    return [dict(r) for r in db.execute(text(q), p).mappings()]


def _many_blocks(db):
    """Every stored block nine more times on later days, some without a recorded cause (as old runs have)."""
    db.execute(
        text(
            "insert into sim_blocks (portfolio_id, session_date, seq, security_id, symbol, horizon_record_id, rule_ref, policy, rule_version, reason, prediction_id, provenance, cause) "
            "select portfolio_id, session_date + 400 * g, seq, security_id, symbol, horizon_record_id, rule_ref, policy, rule_version, reason, prediction_id, provenance, case when g = 3 then '' else cause end "
            "from sim_blocks, generate_series(1, 9) g"
        )
    )


def test_held_back_ideas_are_counted_not_loaded(stored, reads):
    db = stored["db"]
    _many_blocks(db)
    total = _sql(db, "select count(*) n from sim_blocks")[0]["n"]
    kinds = _sql(
        db, "select count(*) n from (select distinct portfolio_id, reason, cause from sim_blocks) x"
    )[0]["n"]
    got = po.run_summary(db, stored["run_id"])
    assert sum(sum(p["blocked"].values()) for p in got["portfolios"]) == total
    counted = [r for r in reads["sim_blocks"] if "reason" in r]  # the rest is the provenance count
    assert len(counted) == kinds and len(reads["sim_blocks"]) < total / 10


def test_the_held_back_counts_match_every_stored_row(stored):
    db = stored["db"]
    _many_blocks(db)
    want, recorded = {}, {}
    for b in _sql(db, "select portfolio_id, reason, cause from sim_blocks"):
        cause, known = po._cause_of(b)
        want.setdefault(b["portfolio_id"], Counter())[cause] += 1
        recorded[b["portfolio_id"]] = recorded.get(b["portfolio_id"], True) and known
    got = po.run_summary(db, stored["run_id"])["portfolios"]
    assert want and not all(recorded.values())
    for p in got:
        assert p["blocked"] == {c: want.get(p["id"], Counter())[c] for c in po.CAUSES}
        assert p["blocked_causes_recorded"] == recorded.get(p["id"], True)


def test_the_provenance_mix_without_a_stored_count_matches_every_stored_row(stored, reads):
    db = stored["db"]
    _many_blocks(db)
    db.execute(text("update sim_runs set provenance_counts = null where id = :r"), {"r": stored["run_id"]})
    for t, kind in (
        ("sim_fills", "original_stored"),
        ("sim_exits", "original_stored"),
        ("sim_blocks", "unverified"),
    ):
        db.execute(
            text(f"update {t} set provenance = :k where id % 3 > 0"), {"k": kind}
        )  # the others stay unrecorded
    want = Counter()
    for t in ("sim_fills", "sim_exits", "sim_blocks"):
        want.update(r["provenance"] for r in _sql(db, f"select provenance from {t}") if r["provenance"])
    got = po.run_summary(db, stored["run_id"])["provenance_mix"]
    assert len(want) == 2 and got == {"source": "rows", "counts": dict(sorted(want.items()))}
    assert len(reads["sim_blocks"]) < _sql(db, "select count(*) n from sim_blocks")[0]["n"]


def test_buys_and_sales_are_read_without_the_columns_the_page_never_uses(stored, reads):
    po.run_summary(stored["db"], stored["run_id"])
    for table in ("sim_fills", "sim_exits"):
        assert reads[table] and not {"charges", "price", "rule_ref", "prediction_id", "created_at"} & set(
            reads[table][0]
        ), table


def test_a_database_without_the_newer_columns_still_answers(stored):
    """Runs and databases from before simulation03: no cause and no provenance columns, so both are worked out or
    said to be not recorded, never made up."""
    db = stored["db"]
    full = po.run_summary(db, stored["run_id"])
    for t in ("sim_fills", "sim_exits", "sim_blocks"):
        db.execute(text(f"alter table {t} drop column provenance cascade"))
    db.execute(text("alter table sim_blocks drop column cause cascade"))
    db.execute(text("update sim_runs set provenance_counts = null where id = :r"), {"r": stored["run_id"]})
    old = po.run_summary(db, stored["run_id"])
    assert old["provenance_mix"] == {"source": None, "counts": None, "note": po.NOT_RECORDED}
    assert [p["blocked"] for p in old["portfolios"]] == [p["blocked"] for p in full["portfolios"]]
    assert not all(p["blocked_causes_recorded"] for p in old["portfolios"])
    same = ("final_equity", "return", "max_drawdown", "fills", "completed_trades", "wins", "days")
    assert [[p[k] for k in same] for p in old["portfolios"]] == [
        [p[k] for k in same] for p in full["portfolios"]
    ]


def test_the_table_layout_is_read_with_few_statements(stored):
    db, sent = stored["db"], []

    def note(conn, cur, statement, *_):
        sent.append(statement)

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", note)
    try:
        schema = po._Schema(db)
    finally:
        event.remove(engine, "before_cursor_execute", note)
    assert set(schema.tables) == set(po.SIM_TABLES)  # and no table outside the simulation
    assert len([s for s in sent if "pg_catalog" in s]) <= 20, len(sent)
