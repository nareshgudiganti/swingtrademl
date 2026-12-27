"""Daily forward observation, read back for the owner's page (#284): Today, Journal and Checks.

READ ONLY: every function only SELECTs, through reflected tables, inside the Observatory's read-only
transaction. Every figure comes from stored rows, except the NIFTY 50 benchmark, which reads the stored daily
candles. A database without the forward tables reads as "no observation", never as made-up figures.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import MetaData, inspect, select

from swing_trade_ml.core.market_session import is_trading_day, last_closed_trading_day
from swing_trade_ml.services import paper_rule_labels
from swing_trade_ml.services.paper_observatory import (
    GROUPS,
    NotFoundError,
    _clean,
    _Schema,
    completed_trades,
)

IST = ZoneInfo("Asia/Kolkata")
BENCHMARK_SYMBOL = "NIFTY 50"
BENCHMARK_COST = 0.001  # an assumed one-time cost of buying the index, shown beside the figure without it
DONE = ("complete", "late")
DECISION_FIELDS = ("scope", "symbol", "score", "block_reason", "rule_ref", "prediction_id", "provenance")
TABLES = (
    "sim_forward_runs",
    "sim_job_days",
    "sim_checks",
    "sim_reviews",
    "sim_decisions",
    "sim_runs",
    "sim_portfolios",
    "sim_days",
    "sim_fills",
    "sim_exits",
    "sim_blocks",
    "sim_marks",
    "sim_not_applied",
    "instruments",
    "candles",
)


# The forward Journal's position history (paper_forward_positions) also reads the Brain's day records.
POSITION_TABLES = (*TABLES, "sim_brain_days")


# The columns the pages use from the big run tables (PERF-05). A column an older table lacks is left out.
COLUMNS = {
    "days": ("id", "portfolio_id", "session_date", "cash", "equity"),
    "fills": ("id", "portfolio_id", "session_date", "security_id", "symbol", "qty", "price", "cost"),
    "exits": (
        "id",
        "portfolio_id",
        "session_date",
        "security_id",
        "symbol",
        "reason",
        "qty",
        "price",
        "proceeds",
    ),
    "blocks": ("id", "portfolio_id", "session_date", "symbol", "reason"),
    "marks": (
        "id",
        "portfolio_id",
        "session_date",
        "security_id",
        "symbol",
        "qty",
        "mark",
        "value",
        "half_done",
        "stale",
    ),
}


class _Forward(_Schema):
    names: tuple[str, ...] = TABLES

    def __init__(self, db: Any) -> None:
        self.db = db
        conn = db.connection()
        there = set(inspect(conn).get_table_names())  # one statement, not one per table
        present = [name for name in self.names if name in there]
        meta = MetaData()
        if present:
            meta.reflect(bind=conn, only=present, resolve_fks=False)
        self.tables = dict(meta.tables)

    def of(self, name: str, *where: Any) -> list[dict]:
        t = self.t(name)
        return [] if t is None else self.rows(select(t).where(*where))


def _decision_scores(s: _Forward, run_key: str, security_id: int) -> dict[date, float]:
    """Session -> the stored pick score for one stock in one run (first row of a session wins). Read only."""
    out: dict[date, float] = {}
    dt = s.t("sim_decisions")
    if dt is not None:
        for d in s.of("sim_decisions", dt.c.run_key == run_key, dt.c.security_id == security_id):
            out.setdefault(d["session_date"], d["score"])
    return out


def _brain_days(s: _Forward, portfolio_id: int) -> list[dict]:
    """The Brain's day records for one simulated portfolio, or [] when the table is absent. Read only."""
    bt = s.t("sim_brain_days")
    return [] if bt is None else s.of("sim_brain_days", bt.c.portfolio_id == portfolio_id)


def list_forward_runs(db: Any) -> dict:
    s = _Forward(db)
    if s.t("sim_forward_runs") is None:
        return {"runs": [], "note": "The daily observation tables are not in this database."}
    rows = sorted(s.of("sim_forward_runs"), key=lambda r: r["created_at"], reverse=True)
    return {
        "runs": [
            {
                "run_key": r["run_key"],
                "active": r["active"],
                "model": r["config"].get("model"),
                "start_session": r["config"].get("start_session"),
                "planned_sessions": r["config"].get("planned_sessions"),
            }
            for r in rows
        ]
    }


def _run(s: _Forward, run_key: str) -> dict:
    t = s.t("sim_forward_runs")
    found = [] if t is None else s.of("sim_forward_runs", t.c.run_key == run_key)
    if not found:
        raise NotFoundError("observation")
    return found[0]


def _job_days(s: _Forward, run_key: str) -> list[dict]:
    t = s.t("sim_job_days")
    return sorted(s.of("sim_job_days", t.c.run_key == run_key), key=lambda r: r["session_date"])


def _reviews(s: _Forward, run_key: str) -> dict[date, dict]:
    t = s.t("sim_reviews")
    return {r["session_date"]: r for r in s.of("sim_reviews", t.c.run_key == run_key)}


def _checks(s: _Forward, run_key: str) -> list[dict]:
    t = s.t("sim_checks")
    return sorted(s.of("sim_checks", t.c.run_key == run_key), key=lambda r: (r["session_date"], r["id"]))


def _stored(s: _Forward, run_key: str) -> dict:
    """The run and its portfolios, as the store wrote them. Empty until the first day is processed. The ledger
    rows are read apart (`_ledger`), so a page takes only the ones it shows."""
    empty = {"run_id": None, "run": {}, "portfolios": []}
    runs = s.t("sim_runs")
    found = [] if runs is None else s.of("sim_runs", runs.c.run_key == run_key)
    if not found:
        return empty
    run_id = found[0]["id"]
    pt = s.t("sim_portfolios")
    portfolios = sorted(s.of("sim_portfolios", pt.c.run_id == run_id), key=lambda p: p["persona_key"])
    return {"run_id": run_id, "run": found[0], "portfolios": portfolios}


def _ledger(
    s: _Forward,
    portfolios: list[dict],
    key: str,
    *,
    upto: date | None = None,
    on: set[date] | None = None,
    security_id: int | None = None,
) -> list[dict]:
    """These portfolios' rows of one ledger table ("days", "fills", "exits", "blocks" or "marks"), in stored
    order: up to a day, on given days, or of one stock."""
    t = s.t(f"sim_{key}")
    if t is None or not portfolios or (on is not None and not on):
        return []
    where = [t.c.portfolio_id.in_([p["id"] for p in portfolios])]
    if upto is not None:
        where.append(t.c.session_date <= upto)
    if on is not None:
        where.append(t.c.session_date.in_(sorted(on)))
    if security_id is not None:
        where.append(t.c.security_id == security_id)
    columns = [t.c[c] for c in COLUMNS[key] if c in t.c]
    return s.rows(select(*columns).where(*where).order_by(t.c.id))


def _last_days(days: list[dict], upto: date) -> set[date]:
    """Each portfolio's own last recorded day up to `upto`: the days whose marks are its open trades."""
    last: dict[int, date] = {}
    for d in days:
        if d["session_date"] <= upto:
            last[d["portfolio_id"]] = max(last.get(d["portfolio_id"], d["session_date"]), d["session_date"])
    return set(last.values())


def _by_portfolio(rows: list[dict]) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = defaultdict(list)
    for r in rows:
        out[r["portfolio_id"]].append(r)
    return out


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _portfolio_rows(stored: dict, upto: date) -> list[dict]:
    days, fills, exits, marks = (_by_portfolio(stored[k]) for k in ("days", "fills", "exits", "marks"))
    out = []
    for p in stored["portfolios"]:
        pid, balance = p["id"], float(p["balance_inr"])
        history = [d for d in days.get(pid, []) if d["session_date"] <= upto]
        history.sort(key=lambda d: d["session_date"])
        if not history:
            continue
        equity = float(history[-1]["equity"])
        held = [m for m in marks.get(pid, []) if m["session_date"] == history[-1]["session_date"]]
        before = float(history[-2]["equity"]) if len(history) > 1 else balance
        out.append(
            {
                "id": pid,
                "persona_key": p["persona_key"],
                "policy": p["policy"],
                "balance_inr": int(balance),
                "counts_in_comparison": bool(p["counts_in_comparison"]),
                "cash": float(history[-1]["cash"]),
                "equity": equity,
                "day_return": equity / before - 1,
                "total_return": equity / balance - 1,
                "open_trades": len(held),
                "completed_trades": len(
                    completed_trades(
                        [f for f in fills.get(pid, []) if f["session_date"] <= upto],
                        [x for x in exits.get(pid, []) if x["session_date"] <= upto],
                    )
                ),
            }
        )
    return out


def _benchmark(s: _Forward, start: date, sessions: list[date]) -> dict:
    """NIFTY 50 bought at the start day's open and held, from stored candles. A missing price is said."""
    out = {"symbol": BENCHMARK_SYMBOL, "available": False, "assumed_cost": BENCHMARK_COST}
    instruments, candles = s.t("instruments"), s.t("candles")
    if instruments is None or candles is None or not sessions:
        return {**out, "note": "No index prices are stored."}
    ids = [r["id"] for r in s.of("instruments", instruments.c.tradingsymbol == BENCHMARK_SYMBOL)]
    if not ids:
        return {**out, "note": "No index prices are stored."}
    rows = s.of(
        "candles",
        candles.c.instrument_id.in_(ids),
        candles.c.interval == "day",
        candles.c.ts >= start - timedelta(days=2),
        candles.c.ts < sessions[-1] + timedelta(days=2),
    )
    by_day = {r["ts"].astimezone(IST).date(): r for r in rows}
    if start not in by_day or sessions[-1] not in by_day:
        missing = start if start not in by_day else sessions[-1]
        return {**out, "note": f"No index price is stored for {missing.isoformat()}."}
    entry = float(by_day[start]["open"])
    last = float(by_day[sessions[-1]]["close"])
    previous = by_day.get(sessions[-2]) if len(sessions) > 1 else None
    base = float(previous["close"]) if previous else (entry if len(sessions) == 1 else None)
    return {
        **out,
        "available": True,
        "day_return": None if base is None else last / base - 1,
        "total_return": last / entry - 1,
        "total_return_after_cost": last / entry * (1 - BENCHMARK_COST) - 1,
    }


def _evidence(done: list[dict]) -> dict:
    """What kind of evidence the finished days are. Provenance (on its own date, or rebuilt later) and
    completeness (every price and enough model scores) are counted apart; a rebuilt day is never genuine."""
    genuine = [j for j in done if j["status"] == "complete"]
    complete = sum(1 for j in genuine if (j["data"] or {}).get("inputs_complete") is True)
    return {
        "genuine_complete": complete,
        "genuine_incomplete": len(genuine) - complete,
        "reconstructed": sum(1 for j in done if j["status"] == "late"),
    }


def _pending_days(start: date, jobs: list[dict]) -> list[str]:
    """Sessions that have closed but are not finished yet, oldest first."""
    finished = {j["session_date"] for j in jobs if j["status"] in DONE}
    last = last_closed_trading_day(datetime.now(IST))
    out, day = [], start
    while day <= last:
        if is_trading_day(day) and day not in finished:
            out.append(day.isoformat())
        day += timedelta(days=1)
    return out


def _split_warnings(checks: list[dict], stored: dict) -> tuple[list[dict], set[int]]:
    """Every suspected split or bonus so far, and who held such a stock that day. It stays: the
    portfolio's figures include the price jump."""
    names = {p["id"]: p["persona_key"] for p in stored["portfolios"]}
    warnings, affected = [], set()
    for c in checks:
        if c["name"] != "no_split_suspected" or c["passed"]:
            continue
        symbols = set(c["actual"].split(", "))
        hit = {
            row["portfolio_id"]
            for key in ("marks", "exits")
            for row in stored[key]
            if row["session_date"] == c["session_date"] and row["symbol"] in symbols
        }
        affected |= hit
        warnings.append(
            {
                "date": c["session_date"].isoformat(),
                "stocks": c["actual"],
                "portfolios": sorted(names[i] for i in hit),
            }
        )
    return warnings, affected


def _coverage(config: dict, done: list[dict]) -> dict:
    """Declared, eligible and scored stocks, kept apart. The eligible list is fixed at the start; a stock
    without a score stays in it and shows as a data-quality gap (nothing is dropped on the way)."""
    eligible = len(config.get("universe") or [])
    declared_map = config.get("declared") or {}
    declared = len(declared_map) or eligible
    excluded = config.get("not_eligible") or {}
    latest = (done[-1]["data"] or {}) if done else {}
    scored = latest.get("scores")
    return {
        "declared": declared,
        "eligible": eligible,
        "scored_latest": scored,
        "eligible_coverage": None if scored is None or not eligible else scored / eligible,
        "overall_coverage": None if scored is None or not declared else scored / declared,
        "missing_eligible_scores": latest.get("missing_scores") or [],
        "not_eligible": [
            {"symbol": declared_map.get(sid, sid), "reason": reason}
            for sid, reason in sorted(excluded.items())
        ],
    }


def _not_started(run_key: str, run: dict) -> dict:
    """The run exists but has no start session recorded, so there is nothing to observe yet: the same keys
    as a started run, empty, with `state` and a plain-English note."""
    config = run.get("config") or {}
    return {
        "state": "not_started",
        "note": "This observation has not started: its start day is not recorded yet.",
        "run_key": run_key,
        "run_id": None,
        "active": run.get("active"),
        "model": config.get("model"),
        "start_session": None,
        "stocks": len(config.get("universe") or []),
        "observation_day": 0,
        "planned_sessions": int(config.get("planned_sessions") or 0),
        "provisional": True,
        "evaluation_complete": False,
        "late_days": 0,
        "last_job": None,
        "figures_as_of": None,
        "market_mode": None,
        "mode_source": None,
        "availability": None,
        "groups": [],
        "portfolios": [],
        "benchmark": {"symbol": "", "available": False, "note": "The observation has not started."},
        "failed_checks": [],
        "split_warnings": [],
        "unreviewed_days": [],
        "pending_days": [],
        "evidence": {"genuine_complete": 0, "genuine_incomplete": 0, "reconstructed": 0},
    }


def today(db: Any, run_key: str) -> dict:
    s = _Forward(db)
    run = _run(s, run_key)
    config = run["config"]
    if not config.get("start_session"):
        return _not_started(run_key, run)  # an incomplete run record: say so, never a server error
    jobs = _job_days(s, run_key)
    done = [j for j in jobs if j["status"] in DONE]
    checks = _checks(s, run_key)
    reviews = _reviews(s, run_key)
    stored = _stored(s, run_key)
    latest_done = done[-1] if done else None
    for key in ("days", "fills", "exits"):
        stored[key] = _ledger(s, stored["portfolios"], key)
    # Marks: only the open trades of the latest day, and who held a stock on a day with a suspected split.
    mark_days = {c["session_date"] for c in checks if c["name"] == "no_split_suspected" and not c["passed"]}
    if latest_done:
        mark_days |= _last_days(stored["days"], latest_done["session_date"])
    stored["marks"] = _ledger(s, stored["portfolios"], "marks", on=mark_days)
    rows = _portfolio_rows(stored, latest_done["session_date"]) if latest_done else []

    planned = int(config.get("planned_sessions") or 0)
    split_warnings, affected = _split_warnings(checks, stored)
    for r in rows:
        r["split_affected"] = r["id"] in affected

    groups = []
    for key, label in GROUPS:
        members = [r for r in rows if r["policy"] == key and r["counts_in_comparison"]]
        groups.append(
            {
                "policy": key,
                "label": label,
                "portfolios": len(members),
                "day_return": _mean([r["day_return"] for r in members]),
                "total_return": _mean([r["total_return"] for r in members]),
                "open_trades": sum(r["open_trades"] for r in members),
                "completed_trades": sum(r["completed_trades"] for r in members),
                "split_affected": any(r["split_affected"] for r in members),
            }
        )

    availability = None
    if latest_done:
        mine = {c["name"]: c for c in checks if c["session_date"] == latest_done["session_date"]}
        availability = {
            part: {"ok": mine[name]["passed"], "detail": mine[name]["actual"]}
            for part, name in (
                ("data", "prices_present"),
                ("model", "model_scores_present"),
                ("brain", "brain_ran"),
            )
            if name in mine
        }

    na = s.t("sim_not_applied")
    portfolio_ids = [p["id"] for p in stored["portfolios"]] if stored["run_id"] else []
    not_applied = (
        [r["rule_text"] for r in s.of("sim_not_applied", na.c.portfolio_id.in_(portfolio_ids))]
        if na is not None and portfolio_ids
        else []
    )
    rules = paper_rule_labels.rules_block(
        run_version=stored["run"].get("rule_version") or (config.get("rules") or {}).get("version"),
        holding_sessions=stored["run"].get("holding_period_sessions") or (config.get("rules") or {}).get(
            "horizon_sessions"
        ),
        portfolio_versions=[p.get("rule_version") for p in stored.get("portfolios", [])],
        not_applied=not_applied,
    )

    last = jobs[-1] if jobs else None
    return {
        "run_key": run_key,
        "run_id": stored["run_id"],
        "active": run["active"],
        "model": config.get("model"),
        "prediction_horizon_days": stored["run"].get("prediction_horizon_days"),
        "holding_sessions": stored["run"].get("holding_period_sessions"),
        "start_session": config.get("start_session"),
        "stocks": len(config.get("universe") or []),
        "coverage": _coverage(config, done),
        "observation_day": len(done),
        "latest_closed_session": last_closed_trading_day(datetime.now(IST)).isoformat(),
        "pending_days": _pending_days(date.fromisoformat(config["start_session"]), jobs),
        "evidence": _evidence(done),
        "plan": config.get("rules"),
        # Which time-stop rule these results used, and which production rules the simulation leaves out (E-d).
        "rules": rules,
        "planned_sessions": planned,
        "provisional": len(done) < planned,
        "evaluation_complete": len(done) >= planned,
        "late_days": sum(1 for j in done if j["status"] == "late"),
        "last_job": None
        if last is None
        else _clean({k: last[k] for k in ("session_date", "status", "reason", "runtime_s", "updated_at")}),
        "figures_as_of": latest_done["session_date"].isoformat() if latest_done else None,
        "market_mode": latest_done["market_mode"] if latest_done else None,
        "mode_source": latest_done["mode_source"] if latest_done else None,
        "availability": availability,
        "groups": groups,
        "portfolios": rows,
        "benchmark": _benchmark(
            s, date.fromisoformat(config["start_session"]), [j["session_date"] for j in done]
        ),
        "failed_checks": [
            _clean({k: c[k] for k in ("session_date", "name", "component", "expected", "actual")})
            for c in checks
            if latest_done and c["session_date"] == latest_done["session_date"] and not c["passed"]
        ],
        "split_warnings": split_warnings,
        "unreviewed_days": [
            j["session_date"].isoformat()
            for j in jobs
            if reviews.get(j["session_date"], {}).get("status", "not_reviewed") == "not_reviewed"
        ],
    }


def _review_of(row: dict | None) -> dict:
    row = row or {}
    return {
        "status": row.get("status", "not_reviewed"),
        "comment": row.get("comment", ""),
        "issue_ref": row.get("issue_ref", ""),
    }


def journal(db: Any, run_key: str) -> dict:
    """Every day of the observation with its job status, failed checks and review status, newest first."""
    s = _Forward(db)
    _run(s, run_key)
    reviews = _reviews(s, run_key)
    failed: dict[date, int] = defaultdict(int)
    for c in _checks(s, run_key):
        failed[c["session_date"]] += 0 if c["passed"] else 1
    return {
        "days": [
            {
                "date": j["session_date"].isoformat(),
                "status": j["status"],
                "failed_checks": failed.get(j["session_date"], 0),
                "inputs_complete": (j["data"] or {}).get("inputs_complete"),
                "review_status": _review_of(reviews.get(j["session_date"]))["status"],
            }
            for j in reversed(_job_days(s, run_key))
        ]
    }


def journal_day(db: Any, run_key: str, session: date) -> dict:
    s = _Forward(db)
    _run(s, run_key)
    job = next((j for j in _job_days(s, run_key) if j["session_date"] == session), None)
    if job is None:
        raise NotFoundError("day")
    stored = _stored(s, run_key)
    for key in ("days", "fills", "exits"):
        stored[key] = _ledger(s, stored["portfolios"], key, upto=session)
    stored["blocks"] = _ledger(s, stored["portfolios"], "blocks", on={session})
    stored["marks"] = _ledger(s, stored["portfolios"], "marks", on=_last_days(stored["days"], session))
    names = {p["id"]: p for p in stored["portfolios"]}

    def of_day(key: str, columns: tuple[str, ...]) -> list[dict]:
        rows = [r for r in stored[key] if r["session_date"] == session]
        rows.sort(key=lambda r: (names[r["portfolio_id"]]["persona_key"], r.get("symbol", ""), r["id"]))
        return [
            {
                "portfolio": names[r["portfolio_id"]]["persona_key"],
                "policy": names[r["portfolio_id"]]["policy"],
                **{c: r.get(c) for c in columns},
            }
            for r in rows
        ]

    dt = s.t("sim_decisions")
    decisions = s.of("sim_decisions", dt.c.run_key == run_key, dt.c.session_date == session)
    decisions.sort(key=lambda d: (d["scope"], d["id"]))
    return {
        "date": session.isoformat(),
        "status": job["status"],
        "reason": job["reason"],
        "market_mode": job["market_mode"],
        "mode_source": job["mode_source"],
        "data": job["data"],
        "decisions": [{k: d[k] for k in DECISION_FIELDS} for d in decisions],
        "opened": of_day("fills", ("symbol", "qty", "price", "cost")),
        "closed": of_day("exits", ("symbol", "reason", "qty", "price", "proceeds")),
        "held_back": of_day("blocks", ("symbol", "reason")),
        "portfolios": _portfolio_rows(stored, session) if job["status"] in DONE else [],
        "checks": [
            {k: c[k] for k in ("name", "component", "expected", "actual", "passed")}
            for c in _checks(s, run_key)
            if c["session_date"] == session
        ],
        "review": _review_of(_reviews(s, run_key).get(session)),
    }


def checks(db: Any, run_key: str) -> dict:
    s = _Forward(db)
    _run(s, run_key)
    return {
        "checks": [
            _clean({k: c[k] for k in ("session_date", "name", "component", "expected", "actual", "passed")})
            for c in reversed(_checks(s, run_key))
        ]
    }
