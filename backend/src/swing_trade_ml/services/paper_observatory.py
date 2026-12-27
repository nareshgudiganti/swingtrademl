# ruff: noqa: E501  (long plain-English docstrings)
"""Paper Trading Observatory (#284 G12, spec section 8): read back the stored 100-portfolio paper simulation for the
owner's admin page. READ ONLY: every function only SELECTs; the endpoint runs it inside the Observatory's read-only,
time-limited transaction (`services/brain_observatory/db.py`). `simulation/store.py` stays the only writer.

The `sim_*` tables are read through tables REFLECTED from the database at request time, not through the ORM models.
Two reasons: the page must tolerate columns that older runs (and older databases) do not have (simulation03 adds the
policy/model/provenance columns, `sim_blocks.cause`, `sim_days.market_mode_source` and the `sim_brain_days` table), and
it keeps the pinned rule that only the store imports the simulation models. A column or table the database does not
have reads as "not recorded", never as a made-up value.

Statistics: the three policy GROUPS are the comparison. The 3 start days repeat the same comparison and the 11 balances
are sizing scenarios; nothing here pools portfolios as independent samples. The validation portfolio is in no figure.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from typing import Any

from sqlalchemy import MetaData, Table, func, inspect, select

from swing_trade_ml.services import paper_rule_labels

# The store's pure helpers (no database code at import): the one block-cause rule and the one limitations list.
from swing_trade_ml.simulation.store import REPLAY_LIMITATIONS, block_cause

SIM_TABLES = (
    "sim_runs",
    "sim_portfolios",
    "sim_not_applied",
    "sim_days",
    "sim_fills",
    "sim_exits",
    "sim_blocks",
    "sim_marks",
    "sim_brain_days",
)
GROUPS = (
    ("momentum", "Momentum"),
    ("model_only", "Model only"),
    ("brain_filtered", "Brain-filtered"),
)
CAUSES = ("brain_word", "risk_gate", "account_rule")
CAUSE_LABELS = {
    "brain_word": "The Brain said no",
    "risk_gate": "The risk check said no",
    "account_rule": "The account's own rules (slots, cash, limits, market mode)",
}
MODE_SOURCES = ("recorded", "derived", "unknown")
NOT_RECORDED = "Not recorded for this run"
# Spec section 9: shown when a run did not store its own list (runs stored before simulation03). One copy, in the store.
STANDARD_LIMITATIONS = REPLAY_LIMITATIONS
FINAL_QTY = 0


class NotFoundError(LookupError):
    """The run, portfolio or fill does not exist (or does not belong to the run asked for)."""


class _Schema:
    """The `sim_*` tables as the database has them right now (reflected once per request)."""

    names: tuple[str, ...] = SIM_TABLES

    def __init__(self, db: Any) -> None:
        self.db = db
        conn = db.connection()
        there = set(inspect(conn).get_table_names())  # one statement, not one per table
        present = [name for name in self.names if name in there]
        meta = MetaData()
        if present:
            meta.reflect(bind=conn, only=present, resolve_fks=False)
        self.tables: dict[str, Table] = dict(meta.tables)

    def t(self, name: str) -> Table | None:
        return self.tables.get(name)

    def has(self, table: str, column: str) -> bool:
        t = self.tables.get(table)
        return t is not None and column in t.c

    def rows(self, query: Any) -> list[dict]:
        return [dict(r) for r in self.db.execute(query).mappings()]


def _iso(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def _clean(row: dict) -> dict:
    return {k: _iso(v) for k, v in row.items()}


def _cause_of(row: dict) -> tuple[str, bool]:
    """(cause, recorded?) of one block row. A row stored before causes were recorded is classified from its reason
    text by the store's own rule (`store.block_cause`)."""
    recorded = row.get("cause") or ""
    if recorded in CAUSES:
        return recorded, True
    return block_cause(row.get("reason") or ""), False


# ------------------------------------------------------------------------------------------------------- runs


def _run_meta(s: _Schema, run: dict) -> dict:
    """Everything the run selector shows. Columns the run did not store are None (shown as "not recorded")."""
    get = run.get
    return {
        "id": run["id"],
        "run_key": run["run_key"],
        "rule_version": run["rule_version"],
        "policy_version": get("policy_version") or None,
        "research_only": bool(run["research_only"]),
        "horizon_days": run["horizon_days"],
        "prediction_horizon_days": get("prediction_horizon_days"),
        "holding_period_sessions": get("holding_period_sessions"),
        # The time-stop rule this run used, and the v1 rule it is never compared with (E-d).
        "time_stop": paper_rule_labels.sim_rule(run["rule_version"], get("holding_period_sessions")),
        "v1_time_stop": paper_rule_labels.v1_rule(),
        "model": {
            "id": get("model_id"),
            "name": get("model_name"),
            "version": get("model_version"),
            "role": get("model_role"),
            "train_end": _iso(get("model_train_end")),
        },
        "run_kind": get("run_kind"),
        "first_session": _iso(run["first_session"]),
        "last_session": _iso(run["last_session"]),
        "created_at": _iso(run["created_at"]),
        "details_recorded": s.has("sim_runs", "policy_version"),
    }


def list_runs(db: Any, horizon_days: int | None = None) -> dict:
    """The run selector. `horizon_days` (5, 10 or 15) narrows it to runs of that horizon (#379 acceptance 4)."""
    s = _Schema(db)
    runs_t, port_t = s.t("sim_runs"), s.t("sim_portfolios")
    if runs_t is None or port_t is None:
        return {"runs": [], "note": "The simulation tables are not in this database."}
    counts = {
        r["run_id"]: r
        for r in s.rows(
            select(
                port_t.c.run_id,
                func.count().label("portfolios"),
                func.count().filter(port_t.c.counts_in_comparison.is_(False)).label("validation"),
            ).group_by(port_t.c.run_id)
        )
    }
    out = []
    for run in s.rows(select(runs_t).order_by(runs_t.c.created_at.desc(), runs_t.c.id.desc())):
        meta = _run_meta(s, run)
        if horizon_days is not None and meta["horizon_days"] != horizon_days:
            continue
        c = counts.get(run["id"], {})
        meta["portfolios"] = int(c.get("portfolios", 0))
        meta["validation_portfolios"] = int(c.get("validation", 0))
        out.append(meta)
    return {"runs": out}


def _get_run(s: _Schema, run_id: int) -> dict:
    runs_t = s.t("sim_runs")
    if runs_t is None:
        raise NotFoundError("run")
    found = s.rows(select(runs_t).where(runs_t.c.id == run_id))
    if not found:
        raise NotFoundError("run")
    return found[0]


def _portfolios(s: _Schema, run_id: int) -> list[dict]:
    t = s.t("sim_portfolios")
    return s.rows(select(t).where(t.c.run_id == run_id).order_by(t.c.persona_key))


def max_drawdown(balance: float, equities: list[float]) -> float:
    """Largest fall from a running peak (the starting balance counts as the first peak), as a fraction >= 0."""
    peak, worst = float(balance), 0.0
    for e in equities:
        peak = max(peak, e)
        if peak > 0:
            worst = max(worst, (peak - e) / peak)
    return worst


def completed_trades(fills: list[dict], exits: list[dict]) -> list[dict]:
    """One portfolio's buys paired with their sales, in date order (a buy before a sale on the same day). A trade is
    complete when its shares are all sold; it is a win when everything it sold for beat what the buy cost (charges
    included on both sides, as stored)."""
    events = [(f["session_date"], 0, "fill", f) for f in fills] + [
        (x["session_date"], 1, "exit", x) for x in exits
    ]
    events.sort(key=lambda e: (e[0], e[1]))
    open_: dict[int, dict] = {}
    done = []
    for _, _, kind, row in events:
        sid = row["security_id"]
        if kind == "fill":
            open_[sid] = {
                "security_id": sid,
                "symbol": row["symbol"],
                "bought": row["session_date"],
                "cost": float(row["cost"]),
                "qty": int(row["qty"]),
                "proceeds": 0.0,
            }
            continue
        trade = open_.get(sid)
        if trade is None:
            continue
        trade["proceeds"] += float(row["proceeds"])
        trade["qty"] -= int(row["qty"])
        if trade["qty"] <= FINAL_QTY:
            trade["sold"] = row["session_date"]
            trade["result"] = trade["proceeds"] - trade["cost"]
            done.append(open_.pop(sid))
    return done


def _filter_portfolios(portfolios: list[dict], filters: dict[str, Any]) -> list[dict]:
    """The admin filters of #379 acceptance 4, through the one rule `simulation.cohorts.filter_specs` (policy, setup,
    capital, start offset; the validation portfolio is its own category and is returned only when asked for)."""
    from types import SimpleNamespace

    from swing_trade_ml.simulation.cohorts import filter_specs
    from swing_trade_ml.simulation.identity import Policy

    specs = [
        SimpleNamespace(
            policy=Policy(p["policy"]),
            setup_key=p["setup_key"],
            balance_inr=int(p["balance_inr"]),
            start_offset=int(p["start_offset"]),
            counts_in_comparison=bool(p["counts_in_comparison"]),
            row=p,
        )
        for p in portfolios
    ]
    wanted = Policy(filters["policy"]) if filters.get("policy") else None
    kept = filter_specs(
        specs,
        policy=wanted,
        setup_key=filters.get("setup"),
        balance_inr=filters.get("balance_inr"),
        start_offset=filters.get("start_offset"),
        validation=bool(filters.get("validation")),
    )
    return [k.row for k in kept]


def run_summary(db: Any, run_id: int, filters: dict[str, Any] | None = None) -> dict:
    """The run's details, the three-group comparison over the COMPARED portfolios only, the portfolio list, market-mode
    coverage, the provenance mix and the limitations. Every figure is worked out from stored rows here.

    `filters` (policy, setup, balance_inr, start_offset, validation) narrows the portfolio list, and so every figure
    worked out from it, to the matching portfolios. With no filter the answer is exactly the unfiltered one."""
    s = _Schema(db)
    run = _get_run(s, run_id)
    portfolios = _portfolios(s, run_id)
    total = len(portfolios)
    active = {
        k: v for k, v in (filters or {}).items() if v is not None and v is not False
    }  # 0 is a real value
    if active:
        portfolios = _filter_portfolios(portfolios, active)
    ids = [p["id"] for p in portfolios]
    days_t, fills_t, exits_t, blocks_t = (
        s.t("sim_days"),
        s.t("sim_fills"),
        s.t("sim_exits"),
        s.t("sim_blocks"),
    )

    day_cols = [days_t.c.portfolio_id, days_t.c.session_date, days_t.c.equity]
    if s.has("sim_days", "market_mode_source"):
        day_cols.append(days_t.c.market_mode_source)
    days = (
        s.rows(select(*day_cols).where(days_t.c.portfolio_id.in_(ids)).order_by(days_t.c.session_date))
        if ids
        else []
    )

    def bought_or_sold(t: Table, *names: str) -> list[dict]:
        cols = [t.c[n] for n in ("portfolio_id", "session_date", "security_id", "symbol", "qty", *names)]
        if "provenance" in t.c:
            cols.append(t.c.provenance)
        return s.rows(select(*cols).where(t.c.portfolio_id.in_(ids)).order_by(t.c.id)) if ids else []

    fills = bought_or_sold(fills_t, "cost")
    exits = bought_or_sold(exits_t, "proceeds")
    # Held-back ideas are only counted here, so the database counts them (they are most of a run's rows).
    block_cols = [blocks_t.c.portfolio_id, blocks_t.c.reason] + (
        [blocks_t.c.cause] if s.has("sim_blocks", "cause") else []
    )
    blocks = (
        s.rows(
            select(*block_cols, func.count().label("n"))
            .where(blocks_t.c.portfolio_id.in_(ids))
            .group_by(*block_cols)
        )
        if ids
        else []
    )

    days_by: dict[int, list[dict]] = defaultdict(list)
    for d in days:
        days_by[d["portfolio_id"]].append(d)
    fills_by: dict[int, list[dict]] = defaultdict(list)
    for f in fills:
        fills_by[f["portfolio_id"]].append(f)
    exits_by: dict[int, list[dict]] = defaultdict(list)
    for x in exits:
        exits_by[x["portfolio_id"]].append(x)
    blocks_by: dict[int, list[dict]] = defaultdict(list)
    for b in blocks:
        blocks_by[b["portfolio_id"]].append(b)

    rows = []
    for p in portfolios:
        pdays = days_by.get(p["id"], [])
        equities = [float(d["equity"]) for d in pdays]
        final = equities[-1] if equities else float(p["balance_inr"])
        trades = completed_trades(fills_by.get(p["id"], []), exits_by.get(p["id"], []))
        causes = dict.fromkeys(CAUSES, 0)
        recorded_causes = True
        for b in blocks_by.get(p["id"], []):
            cause, recorded = _cause_of(b)
            causes[cause] += b["n"]
            recorded_causes = recorded_causes and recorded
        rows.append(
            {
                "id": p["id"],
                "persona_key": p["persona_key"],
                "setup_key": p["setup_key"],
                "policy": p["policy"],
                "balance_inr": int(p["balance_inr"]),
                "start_offset": int(p["start_offset"]),
                "counts_in_comparison": bool(p["counts_in_comparison"]),
                "final_equity": final,
                "return": final / float(p["balance_inr"]) - 1,
                "max_drawdown": max_drawdown(p["balance_inr"], equities),
                "fills": len(fills_by.get(p["id"], [])),
                "completed_trades": len(trades),
                "wins": sum(1 for t in trades if t["result"] > 0),
                "blocked": causes,
                "blocked_causes_recorded": recorded_causes,
                "days": len(pdays),
            }
        )

    by_id = {r["id"]: r for r in rows}
    groups = []
    for key, label in GROUPS:
        members = [r for r in rows if r["policy"] == key and r["counts_in_comparison"]]
        n = len(members)
        trades = sum(r["completed_trades"] for r in members)
        wins = sum(r["wins"] for r in members)
        blocked = {c: sum(r["blocked"][c] for r in members) for c in CAUSES}
        groups.append(
            {
                "policy": key,
                "label": label,
                "portfolios": n,
                "zero_trade_portfolios": sum(1 for r in members if r["fills"] == 0),
                "mean_return": (sum(r["return"] for r in members) / n) if n else None,
                "worst_drawdown": max((r["max_drawdown"] for r in members), default=None),
                "mean_drawdown": (sum(r["max_drawdown"] for r in members) / n) if n else None,
                "completed_trades": trades,
                "win_rate": (wins / trades) if trades else None,
                "blocked": {**blocked, "total": sum(blocked.values())},
                "blocked_causes_recorded": all(r["blocked_causes_recorded"] for r in members),
                "equity_curve": _group_curve(members, days_by),
            }
        )

    validation = [
        {"id": r["id"], "persona_key": r["persona_key"], "setup_key": r["setup_key"], "policy": r["policy"]}
        for r in rows
        if not r["counts_in_comparison"]
    ]
    return {
        "run": _run_meta(s, run),
        "filter": {"applied": active, "matched": len(rows), "of": total} if active else None,
        "groups": groups,
        "portfolios": rows,
        "validation_excluded": validation,
        "starts": sorted({r["start_offset"] for r in rows if r["counts_in_comparison"]}),
        "balances": sorted({r["balance_inr"] for r in rows if r["counts_in_comparison"]}),
        "market_mode_coverage": _mode_coverage(
            s, run, [d for d in days if by_id[d["portfolio_id"]]["counts_in_comparison"]]
        ),
        "provenance_mix": _provenance_mix(s, run, fills, exits, ids),
        "limitations": _limitations(run),
    }


def _group_curve(members: list[dict], days_by: dict[int, list[dict]]) -> list[dict]:
    """Per session: the average value of Rs 100 started in each of the group's compared portfolios that had a row that
    day (portfolios with a later start day join when they start). A display line, not a pooled sample."""
    acc: dict[date, list[float]] = defaultdict(list)
    for r in members:
        for d in days_by.get(r["id"], []):
            acc[d["session_date"]].append(float(d["equity"]) / r["balance_inr"] * 100)
    return [
        {"date": day.isoformat(), "value": sum(v) / len(v), "portfolios": len(v)}
        for day, v in sorted(acc.items())
    ]


def _mode_coverage(s: _Schema, run: dict, days: list[dict]) -> dict:
    """Recorded / derived / unknown sessions: the run's own count when it stored one, else counted from the day rows
    (distinct sessions), else not recorded."""
    stored = run.get("mode_source_counts")
    if isinstance(stored, dict) and stored:
        return {"source": "run", "counts": {k: int(stored.get(k, 0)) for k in MODE_SOURCES}}
    if s.has("sim_days", "market_mode_source"):
        per: dict[str, set] = defaultdict(set)
        for d in days:
            src = d.get("market_mode_source") or ""
            if src in MODE_SOURCES:
                per[src].add(d["session_date"])
        if per:
            return {"source": "days", "counts": {k: len(per.get(k, ())) for k in MODE_SOURCES}}
    return {"source": None, "counts": None, "note": NOT_RECORDED}


def _provenance_mix(s: _Schema, run: dict, fills: list[dict], exits: list[dict], ids: list[int]) -> dict:
    stored = run.get("provenance_counts")
    if isinstance(stored, dict) and stored:
        return {"source": "run", "counts": {k: int(v) for k, v in sorted(stored.items())}}
    if s.has("sim_fills", "provenance"):
        counts: dict[str, int] = defaultdict(int)
        rows = list(fills) + list(exits)
        if s.has("sim_blocks", "provenance") and ids:
            bt = s.t("sim_blocks")
            rows += s.rows(
                select(bt.c.provenance, func.count().label("n"))
                .where(bt.c.portfolio_id.in_(ids))
                .group_by(bt.c.provenance)
            )
        for r in rows:
            if r.get("provenance"):
                counts[r["provenance"]] += r.get("n", 1)
        if counts:
            return {"source": "rows", "counts": dict(sorted(counts.items()))}
    return {"source": None, "counts": None, "note": NOT_RECORDED}


def _limitations(run: dict) -> dict:
    stored = run.get("limitations")
    if isinstance(stored, list) and stored:
        return {"source": "run", "items": [str(x) for x in stored]}
    return {"source": "standard", "items": list(STANDARD_LIMITATIONS)}


# -------------------------------------------------------------------------------------------- one portfolio


def _row_trace(row: dict) -> dict:
    return {
        "horizon_record_id": row.get("horizon_record_id"),
        "rule_ref": row.get("rule_ref"),
        "prediction_id": row.get("prediction_id"),
        "provenance": row.get("provenance"),
    }


def portfolio_detail(db: Any, run_id: int, portfolio_id: int) -> dict:
    s = _Schema(db)
    _get_run(s, run_id)
    pt = s.t("sim_portfolios")
    found = s.rows(select(pt).where(pt.c.id == portfolio_id, pt.c.run_id == run_id))
    if not found:
        raise NotFoundError("portfolio")
    p = found[0]

    def of(name: str, *order: str) -> list[dict]:
        t = s.t(name)
        if t is None:
            return []
        return s.rows(select(t).where(t.c.portfolio_id == portfolio_id).order_by(*(t.c[o] for o in order)))

    days = of("sim_days", "session_date")
    marks = of("sim_marks", "session_date", "symbol")
    fills = of("sim_fills", "session_date", "symbol")
    exits = of("sim_exits", "session_date", "symbol")
    blocks = of("sim_blocks", "session_date", "seq")
    brain_days = of("sim_brain_days", "session_date")
    na = s.t("sim_not_applied")
    not_applied = (
        [
            r["rule_text"]
            for r in s.rows(
                select(na.c.rule_text).where(na.c.portfolio_id == portfolio_id).order_by(na.c.rule_text)
            )
        ]
        if na is not None
        else []
    )

    holdings: dict[date, list[dict]] = defaultdict(list)
    for m in marks:
        holdings[m["session_date"]].append(
            {
                "security_id": m["security_id"],
                "symbol": m["symbol"],
                "qty": m["qty"],
                "mark": m["mark"],
                "value": m["value"],
                "half_done": m["half_done"],
                "stale": m["stale"],
            }
        )
    equities = [float(d["equity"]) for d in days]
    return {
        "portfolio": {
            "id": p["id"],
            "persona_key": p["persona_key"],
            "setup_key": p["setup_key"],
            "policy": p["policy"],
            "balance_inr": int(p["balance_inr"]),
            "start_offset": int(p["start_offset"]),
            "counts_in_comparison": bool(p["counts_in_comparison"]),
            "max_drawdown": max_drawdown(p["balance_inr"], equities),
        },
        "days": [
            {
                "date": d["session_date"].isoformat(),
                "cash": d["cash"],
                "equity": d["equity"],
                "halted": d["halted"],
                "market_mode": d.get("market_mode") or None,
                "mode_source": d.get("market_mode_source") or None,
            }
            for d in days
        ],
        "holdings": [{"date": day.isoformat(), "positions": rows} for day, rows in sorted(holdings.items())],
        "fills": [
            {
                "id": f["id"],
                "date": f["session_date"].isoformat(),
                "security_id": f["security_id"],
                "symbol": f["symbol"],
                "qty": f["qty"],
                "price": f["price"],
                "charges": f["charges"],
                "cost": f["cost"],
                **_row_trace(f),
            }
            for f in fills
        ],
        "exits": [
            {
                "id": x["id"],
                "date": x["session_date"].isoformat(),
                "security_id": x["security_id"],
                "symbol": x["symbol"],
                "reason": x["reason"],
                "qty": x["qty"],
                "price": x["price"],
                "proceeds": x["proceeds"],
                "stale": x["stale"],
                **_row_trace(x),
            }
            for x in exits
        ],
        "blocks": [
            {
                "date": b["session_date"].isoformat(),
                "seq": b["seq"],
                "security_id": b["security_id"],
                "symbol": b["symbol"],
                "reason": b["reason"],
                "cause": _cause_of(b)[0],
                "cause_recorded": _cause_of(b)[1],
                **_row_trace(b),
            }
            for b in blocks
        ],
        "brain_days": [
            {
                "date": d["session_date"].isoformat(),
                "banner": d.get("banner"),
                "mode_source": d.get("mode_source") or None,
                "approved": d.get("approved") or [],
                "held_back": d.get("held_back") or [],
                "dropped": d.get("dropped") or {},
            }
            for d in brain_days
        ],
        "brain_days_recorded": s.t("sim_brain_days") is not None,
        "not_applied": not_applied,
    }


# ------------------------------------------------------------------------------------------------ fill trace


def fill_trace(db: Any, run_id: int, fill_id: int) -> dict:
    """One fill traced back: the decision it came from (horizon record, stored prediction or momentum rule), the Brain's
    stored day before it when there is one, the model and policy of the run, and the provenance class."""
    from swing_trade_ml.simulation import source

    s = _Schema(db)
    run = _get_run(s, run_id)
    ft, pt = s.t("sim_fills"), s.t("sim_portfolios")
    found = s.rows(
        select(ft, pt.c.persona_key, pt.c.setup_key, pt.c.counts_in_comparison)
        .join(pt, pt.c.id == ft.c.portfolio_id)
        .where(ft.c.id == fill_id, pt.c.run_id == run_id)
    )
    if not found:
        raise NotFoundError("fill")
    f = found[0]
    record = None
    if f.get("horizon_record_id") is not None:
        rec = source.records_by_id(db, [f["security_id"]]).get(f["horizon_record_id"])
        if rec is not None:
            record = {
                "id": rec.id,
                "decision": rec.decision,
                "session_date": _iso(rec.session_date),
                "horizon_days": rec.horizon_days,
                "research_config_version": rec.research_config_version,
                "security_id": rec.security_id,
            }
    if f.get("prediction_id") is not None:
        decided_by = "stored prediction"
    elif f.get("horizon_record_id") is not None:
        decided_by = "horizon record"
    elif f.get("rule_ref"):
        decided_by = "momentum rule"
    else:
        decided_by = None
    brain_day = None
    bd = s.t("sim_brain_days")
    if bd is not None:
        prior = s.rows(
            select(bd)
            .where(bd.c.portfolio_id == f["portfolio_id"], bd.c.session_date < f["session_date"])
            .order_by(bd.c.session_date.desc())
            .limit(1)
        )
        if prior:
            d = prior[0]
            mine = [a for a in (d.get("approved") or []) if a.get("security_id") == f["security_id"]]
            brain_day = {
                "date": d["session_date"].isoformat(),
                "banner": d.get("banner"),
                "mode_source": d.get("mode_source") or None,
                "approved_entry": mine[0] if mine else None,
            }
    meta = _run_meta(s, run)
    return {
        "fill": {
            "id": f["id"],
            "date": f["session_date"].isoformat(),
            "security_id": f["security_id"],
            "symbol": f["symbol"],
            "qty": f["qty"],
            "price": f["price"],
            "cost": f["cost"],
            "policy": f["policy"],
            "rule_version": f["rule_version"],
        },
        "portfolio": {
            "id": f["portfolio_id"],
            "persona_key": f["persona_key"],
            "setup_key": f["setup_key"],
            "counts_in_comparison": bool(f["counts_in_comparison"]),
        },
        "decided_by": decided_by,
        **_row_trace(f),
        "horizon_record": record,
        "brain_day": brain_day,
        "policy_version": meta["policy_version"] or meta["rule_version"],
        "policy_version_recorded": meta["policy_version"] is not None,
        "model": meta["model"],
        "run_kind": meta["run_kind"],
    }
