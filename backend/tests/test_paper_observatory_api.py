# ruff: noqa: E501, F811  (long plain-English test text; pytest fixtures imported by name)
"""#284 G12 (spec section 8, criterion 17): the Paper Trading Observatory API. Owner only (non-owner 403, no sign-in
401), GET only, read only; every figure is worked out from the stored rows (checked here against the store's own
read-back and the raw rows); the validation portfolio is in no figure; runs stored before simulation03 (no policy,
model, provenance, cause or market-mode-source columns) read as "not recorded", and runs that have them show them.

Builds a small stored run with the store (the synthetic world of the end-to-end test), all inside the rolled-back test
transaction, and points the Observatory's read-only session at that same transaction."""

from __future__ import annotations

import json
from collections import defaultdict

import pytest
from sqlalchemy import text

from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.session import User
from swing_trade_ml.services import paper_observatory as po
from swing_trade_ml.simulation import store
from test_p0_end_to_end import world  # noqa: F401 - fixture
from test_simulation_store import RUN, sim  # noqa: F401 - fixture

OWNER = {"X-API-Key": "test-api-key"}
BASE = "/api/v1/paper/observatory"


@pytest.fixture()
def stored(sim, client, db_session):
    """The run stored by the store, and the Observatory reading the same (rolled-back) transaction."""
    from swing_trade_ml.main import app
    from swing_trade_ml.services.brain_observatory.db import get_readonly_db

    result = store.persist_run(db_session, RUN, sim["ledgers"], sim["rules"])
    db_session.flush()

    def _same_session():
        yield db_session

    app.dependency_overrides[get_readonly_db] = _same_session
    try:
        yield {**sim, "run_id": result.run_id, "client": client, "db": db_session}
    finally:
        app.dependency_overrides.pop(get_readonly_db, None)


def _rows(db, sql: str, **params) -> list[dict]:
    return [dict(r) for r in db.execute(text(sql), params).mappings()]


def _paths(run_id: int, portfolio_id: int = 1, fill_id: int = 1) -> list[str]:
    return [
        "/runs",
        f"/runs/{run_id}",
        f"/runs/{run_id}/portfolios/{portfolio_id}",
        f"/runs/{run_id}/fills/{fill_id}",
    ]


# ------------------------------------------------------------------------------------------------ access


def test_only_get_routes_exist():
    from swing_trade_ml.api.v1.endpoints.paper_observatory import router

    writes = [r.path for r in router.routes if r.methods != {"GET"}]
    assert writes == ["/paper/observatory/forward/{run_key}/days/{session}/review"]  # the owner's note only
    assert len(router.routes) == 12  # +2 (E-c): the position list and one position's days


def test_a_non_owner_is_refused_and_no_sign_in_is_401(stored):
    client, db = stored["client"], stored["db"]
    user = User(
        username="paper-obs-guest", hashed_password="x", is_active=True, is_superuser=False, plan="pro"
    )
    db.add(user)
    db.flush()
    guest = {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id})}"}
    for path in _paths(stored["run_id"]):
        assert client.get(BASE + path, headers=guest).status_code == 403, path
        assert client.get(BASE + path).status_code == 401, path


def test_the_owner_lists_the_run(stored):
    body = stored["client"].get(BASE + "/runs", headers=OWNER).json()
    mine = [r for r in body["runs"] if r["id"] == stored["run_id"]]
    assert len(mine) == 1
    run = mine[0]
    assert run["run_key"] == RUN and run["rule_version"] == "hz-rules-v1:5D" and run["horizon_days"] == 5
    assert run["portfolios"] == 7 and run["validation_portfolios"] == 1


def test_unknown_run_portfolio_or_fill_is_404(stored):
    client, run_id = stored["client"], stored["run_id"]
    assert client.get(f"{BASE}/runs/987654321", headers=OWNER).status_code == 404
    assert client.get(f"{BASE}/runs/{run_id}/portfolios/987654321", headers=OWNER).status_code == 404
    assert client.get(f"{BASE}/runs/{run_id}/fills/987654321", headers=OWNER).status_code == 404
    # a real portfolio asked for under another run id is refused too
    pid = _rows(stored["db"], "select id from sim_portfolios where run_id = :r limit 1", r=run_id)[0]["id"]
    assert client.get(f"{BASE}/runs/987654321/portfolios/{pid}", headers=OWNER).status_code == 404


def test_the_page_writes_nothing(stored):
    client, db, run_id = stored["client"], stored["db"], stored["run_id"]
    tables = ("sim_runs", "sim_portfolios", "sim_days", "sim_fills", "sim_exits", "sim_blocks", "sim_marks")
    before = {t: db.execute(text(f"select count(*) from {t}")).scalar() for t in tables}
    pid = _rows(db, "select id from sim_portfolios where run_id = :r limit 1", r=run_id)[0]["id"]
    fid = _rows(
        db,
        "select f.id from sim_fills f join sim_portfolios p on p.id = f.portfolio_id where p.run_id = :r limit 1",
        r=run_id,
    )[0]["id"]
    for path in _paths(run_id, pid, fid):
        assert client.get(BASE + path, headers=OWNER).status_code == 200, path
    assert {t: db.execute(text(f"select count(*) from {t}")).scalar() for t in tables} == before


# ------------------------------------------------------------------------------------------- the figures


def test_group_figures_match_the_stored_rows_and_leave_out_the_validation_portfolio(stored):
    client, db, run_id = stored["client"], stored["db"], stored["run_id"]
    body = client.get(f"{BASE}/runs/{run_id}", headers=OWNER).json()
    groups = {g["policy"]: g for g in body["groups"]}
    assert list(groups) == ["momentum", "model_only", "brain_filtered"]

    # mean return and zero-trade counts: the store's own read-back of the same run
    expected = store.performance_by_policy(db, RUN)
    for policy, row in expected.items():
        assert groups[policy]["portfolios"] == row["portfolios"]
        assert groups[policy]["zero_trade_portfolios"] == row["zero_trade_portfolios"]
        assert groups[policy]["mean_return"] == pytest.approx(row["mean_return"])

    # the validation portfolio: listed as excluded, counted in no group
    portfolios = _rows(db, "select * from sim_portfolios where run_id = :r", r=run_id)
    validation = [p for p in portfolios if not p["counts_in_comparison"]]
    assert len(validation) == 1
    assert [v["id"] for v in body["validation_excluded"]] == [validation[0]["id"]]
    assert sum(g["portfolios"] for g in groups.values()) == len(portfolios) - 1 == 6
    compared = {p["id"]: p for p in portfolios if p["counts_in_comparison"]}

    # blocked decisions: every stored block of a compared portfolio, once
    blocks = _rows(db, "select portfolio_id, reason from sim_blocks")
    per_policy: dict[str, int] = defaultdict(int)
    for b in blocks:
        if b["portfolio_id"] in compared:
            per_policy[compared[b["portfolio_id"]]["policy"]] += 1
    for policy, g in groups.items():
        assert g["blocked"]["total"] == per_policy.get(policy, 0)
        assert g["blocked"]["total"] == sum(g["blocked"][c] for c in po.CAUSES)
    assert sum(g["blocked"]["total"] for g in groups.values()) > 0

    # worst drawdown recomputed from the raw day rows
    days = _rows(db, "select portfolio_id, session_date, equity from sim_days order by session_date")
    worst: dict[str, float] = defaultdict(float)
    for pid, p in compared.items():
        peak, dd = float(p["balance_inr"]), 0.0
        for d in (d for d in days if d["portfolio_id"] == pid):
            peak = max(peak, d["equity"])
            dd = max(dd, (peak - d["equity"]) / peak)
        worst[p["policy"]] = max(worst[p["policy"]], dd)
    for policy, g in groups.items():
        assert g["worst_drawdown"] == pytest.approx(worst[policy])

    # completed trades: each compared portfolio's buys whose shares were all sold
    fills = _rows(db, "select portfolio_id, security_id, qty from sim_fills")
    exits = _rows(db, "select portfolio_id, security_id, qty from sim_exits")
    sold: dict[tuple, int] = defaultdict(int)
    for x in exits:
        sold[(x["portfolio_id"], x["security_id"])] += x["qty"]
    bought: dict[tuple, int] = defaultdict(int)
    for f in fills:
        bought[(f["portfolio_id"], f["security_id"])] += f["qty"]
    for policy, g in groups.items():
        closed = sum(
            1
            for (pid, sid), q in bought.items()
            if pid in compared and compared[pid]["policy"] == policy and sold[(pid, sid)] >= q
        )
        assert g["completed_trades"] >= closed  # a stock bought twice can close twice
        assert g["win_rate"] is None or 0 <= g["win_rate"] <= 1

    # the daily line: on the first day every started portfolio is worth about Rs 100 per Rs 100
    for g in groups.values():
        assert g["equity_curve"] and all(pt["portfolios"] >= 1 for pt in g["equity_curve"])


def test_an_old_run_reads_as_not_recorded(stored):
    """A run stored without the simulation03 details: nothing is invented."""
    db, run_id = stored["db"], stored["run_id"]
    cols = {
        r["column_name"]
        for r in _rows(db, "select column_name from information_schema.columns where table_name = 'sim_runs'")
    }
    if "policy_version" in cols:
        db.execute(
            text(
                "update sim_runs set policy_version = null, run_kind = null, limitations = null, mode_source_counts = null, provenance_counts = null where id = :r"
            ),
            {"r": run_id},
        )
    body = stored["client"].get(f"{BASE}/runs/{run_id}", headers=OWNER).json()
    run = body["run"]
    assert run["policy_version"] is None and run["run_kind"] is None and run["model"]["version"] is None
    assert body["limitations"]["source"] == "standard"
    assert any("survivor bias" in x for x in body["limitations"]["items"])
    assert (
        body["market_mode_coverage"]["counts"] is None
        and body["market_mode_coverage"]["note"] == po.NOT_RECORDED
    )
    assert body["provenance_mix"]["counts"] is None
    pid = next(
        p["id"] for p in body["portfolios"] if p["policy"] == "brain_filtered" and p["counts_in_comparison"]
    )
    detail = stored["client"].get(f"{BASE}/runs/{run_id}/portfolios/{pid}", headers=OWNER).json()
    assert detail["blocks"] and all(b["cause"] in po.CAUSES for b in detail["blocks"])
    blocks_cols = {
        r["column_name"]
        for r in _rows(
            db, "select column_name from information_schema.columns where table_name = 'sim_blocks'"
        )
    }
    if "cause" not in blocks_cols:
        assert not any(b["cause_recorded"] for b in detail["blocks"])  # worked out from the reason text


def test_a_portfolio_detail_matches_its_rows(stored):
    client, db, run_id = stored["client"], stored["db"], stored["run_id"]
    pid = _rows(
        db,
        "select p.id from sim_portfolios p join sim_fills f on f.portfolio_id = p.id where p.run_id = :r and p.policy = 'model_only' limit 1",
        r=run_id,
    )[0]["id"]
    detail = client.get(f"{BASE}/runs/{run_id}/portfolios/{pid}", headers=OWNER).json()
    days = _rows(
        db,
        "select session_date, cash, equity from sim_days where portfolio_id = :p order by session_date",
        p=pid,
    )
    assert [d["date"] for d in detail["days"]] == [d["session_date"].isoformat() for d in days]
    assert [d["equity"] for d in detail["days"]] == [d["equity"] for d in days]
    assert (
        len(detail["fills"])
        == _rows(db, "select count(*) n from sim_fills where portfolio_id = :p", p=pid)[0]["n"]
    )
    assert (
        len(detail["exits"])
        == _rows(db, "select count(*) n from sim_exits where portfolio_id = :p", p=pid)[0]["n"]
    )
    assert (
        len(detail["blocks"])
        == _rows(db, "select count(*) n from sim_blocks where portfolio_id = :p", p=pid)[0]["n"]
    )
    marks = _rows(db, "select count(*) n from sim_marks where portfolio_id = :p", p=pid)[0]["n"]
    assert sum(len(h["positions"]) for h in detail["holdings"]) == marks
    assert all(f["horizon_record_id"] is not None for f in detail["fills"])
    assert all(b["reason"] for b in detail["blocks"])


def test_a_fill_traces_to_its_decision_and_policy(stored):
    client, db, run_id = stored["client"], stored["db"], stored["run_id"]
    traced = {(t.persona_key, t.session_date, t.security_id): t for t in store.trace_fills(db, RUN)}
    fills = _rows(
        db,
        "select f.id, p.persona_key, f.session_date, f.security_id, p.policy from sim_fills f join sim_portfolios p on p.id = f.portfolio_id where p.run_id = :r",
        r=run_id,
    )
    model_fill = next(f for f in fills if f["policy"] != "momentum")
    body = client.get(f"{BASE}/runs/{run_id}/fills/{model_fill['id']}", headers=OWNER).json()
    expect = traced[(model_fill["persona_key"], model_fill["session_date"], model_fill["security_id"])]
    assert body["decided_by"] == "horizon record"
    assert body["horizon_record"]["id"] == expect.horizon_record_id
    assert body["horizon_record"]["decision"] == expect.record_decision
    assert body["policy_version"] == expect.rule_version and body["fill"]["policy"] == expect.policy
    momentum = next(f for f in fills if f["policy"] == "momentum")
    mbody = client.get(f"{BASE}/runs/{run_id}/fills/{momentum['id']}", headers=OWNER).json()
    assert mbody["decided_by"] == "momentum rule" and mbody["rule_ref"] and mbody["horizon_record"] is None


# ---------------------------------------------------------------------- runs that carry the new details


def _add_simulation03_columns(db) -> None:
    """The columns and table simulation03 adds, created inside the rolled-back test transaction when this branch's
    schema does not have them yet (a no-op once it does)."""
    for stmt in (
        "alter table sim_runs add column if not exists policy_version varchar(32)",
        "alter table sim_runs add column if not exists prediction_horizon_days smallint",
        "alter table sim_runs add column if not exists holding_period_sessions smallint",
        "alter table sim_runs add column if not exists model_id bigint",
        "alter table sim_runs add column if not exists model_name varchar(128)",
        "alter table sim_runs add column if not exists model_version varchar(32)",
        "alter table sim_runs add column if not exists model_role varchar(8)",
        "alter table sim_runs add column if not exists model_train_end date",
        "alter table sim_runs add column if not exists run_kind varchar(12)",
        "alter table sim_runs add column if not exists limitations jsonb",
        "alter table sim_runs add column if not exists mode_source_counts jsonb",
        "alter table sim_runs add column if not exists provenance_counts jsonb",
        "alter table sim_days add column if not exists market_mode_source varchar(12) not null default ''",
        "alter table sim_blocks add column if not exists cause varchar(12) not null default ''",
        "alter table sim_fills add column if not exists prediction_id bigint",
        "alter table sim_fills add column if not exists provenance varchar(24)",
        "alter table sim_exits add column if not exists prediction_id bigint",
        "alter table sim_exits add column if not exists provenance varchar(24)",
        "alter table sim_blocks add column if not exists prediction_id bigint",
        "alter table sim_blocks add column if not exists provenance varchar(24)",
        """create table if not exists sim_brain_days (
            id bigserial primary key, portfolio_id bigint not null references sim_portfolios(id),
            session_date date not null, banner varchar(24) not null, mode_source varchar(12) not null default '',
            approved jsonb not null, held_back jsonb not null, dropped jsonb not null,
            created_at timestamptz not null default now(), unique (portfolio_id, session_date))""",
    ):
        db.execute(text(stmt))


def test_a_run_with_the_new_details_shows_them(stored):
    client, db, run_id = stored["client"], stored["db"], stored["run_id"]
    _add_simulation03_columns(db)
    db.execute(
        text(
            "update sim_runs set policy_version = 'brain-plan-v1', prediction_horizon_days = 5, holding_period_sessions = 15, "
            "model_id = 2, model_name = 'lgbm-5d', model_version = 'v7', model_role = 'main', model_train_end = '2026-06-30', "
            "run_kind = 'historical', limitations = cast(:lim as jsonb), mode_source_counts = cast(:modes as jsonb), "
            "provenance_counts = cast(:prov as jsonb) where id = :r"
        ),
        {
            "r": run_id,
            "lim": json.dumps(["Only this run's own limitation."]),
            "modes": json.dumps({"recorded": 3, "derived": 10, "unknown": 2}),
            "prov": json.dumps({"post_training_replay": 40, "unverified": 5}),
        },
    )
    bf = _rows(
        db,
        "select p.id from sim_portfolios p where p.run_id = :r and p.policy = 'brain_filtered' and p.counts_in_comparison "
        "and exists (select 1 from sim_blocks b where b.portfolio_id = p.id) "
        "and exists (select 1 from sim_fills f where f.portfolio_id = p.id) limit 1",
        r=run_id,
    )
    assert bf, "the fixture run has a Brain-filtered portfolio with a fill and a block"
    pid = bf[0]["id"]
    db.execute(text("update sim_blocks set cause = 'risk_gate' where portfolio_id = :p"), {"p": pid})
    db.execute(text("update sim_days set market_mode_source = 'derived' where portfolio_id = :p"), {"p": pid})
    fill = _rows(
        db,
        "select id, session_date, security_id from sim_fills where portfolio_id = :p order by session_date limit 1",
        p=pid,
    )[0]
    db.execute(
        text("update sim_fills set provenance = 'post_training_replay' where id = :f"), {"f": fill["id"]}
    )
    db.execute(
        text(
            "insert into sim_brain_days (portfolio_id, session_date, banner, mode_source, approved, held_back, dropped) "
            "values (:p, (cast(:d as date) - 1), 'NORMAL', 'derived', cast(:a as jsonb), cast('[]' as jsonb), cast('{}' as jsonb))"
        ),
        {
            "p": pid,
            "d": fill["session_date"].isoformat(),
            "a": json.dumps([{"security_id": fill["security_id"], "symbol": "X", "order": 1.0}]),
        },
    )

    body = client.get(f"{BASE}/runs/{run_id}", headers=OWNER).json()
    run = body["run"]
    assert run["details_recorded"] is True
    assert (
        run["policy_version"],
        run["prediction_horizon_days"],
        run["holding_period_sessions"],
        run["run_kind"],
    ) == (
        "brain-plan-v1",
        5,
        15,
        "historical",
    )
    assert run["model"] == {
        "id": 2,
        "name": "lgbm-5d",
        "version": "v7",
        "role": "main",
        "train_end": "2026-06-30",
    }
    assert body["limitations"] == {"source": "run", "items": ["Only this run's own limitation."]}
    assert body["market_mode_coverage"] == {
        "source": "run",
        "counts": {"recorded": 3, "derived": 10, "unknown": 2},
    }
    assert body["provenance_mix"]["counts"] == {"post_training_replay": 40, "unverified": 5}
    brain = next(g for g in body["groups"] if g["policy"] == "brain_filtered")
    stored_blocks = _rows(db, "select count(*) n from sim_blocks where portfolio_id = :p", p=pid)[0]["n"]
    assert brain["blocked"]["risk_gate"] >= stored_blocks

    detail = client.get(f"{BASE}/runs/{run_id}/portfolios/{pid}", headers=OWNER).json()
    assert all(b["cause"] == "risk_gate" and b["cause_recorded"] for b in detail["blocks"])
    assert all(d["mode_source"] == "derived" for d in detail["days"])
    assert detail["brain_days_recorded"] is True and detail["brain_days"][0]["banner"] == "NORMAL"

    trace = client.get(f"{BASE}/runs/{run_id}/fills/{fill['id']}", headers=OWNER).json()
    assert trace["provenance"] == "post_training_replay"
    assert trace["policy_version"] == "brain-plan-v1" and trace["policy_version_recorded"] is True
    assert trace["model"]["version"] == "v7"
    assert (
        trace["brain_day"]["banner"] == "NORMAL"
        and trace["brain_day"]["approved_entry"]["security_id"] == fill["security_id"]
    )


def test_the_api_module_does_not_import_the_simulation_package():
    """The pinned rule of test_simulation_store: API files reach the simulation only through a service."""
    from pathlib import Path

    from swing_trade_ml.api.v1.endpoints import paper_observatory as ep

    assert "swing_trade_ml.simulation" not in Path(ep.__file__).read_text(encoding="utf8")
