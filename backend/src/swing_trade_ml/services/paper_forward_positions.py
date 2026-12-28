# ruff: noqa: E501 (long explanatory lines)
"""One position's day-by-day history in the forward paper Journal (E-c). Owner only, read only, display only.

A position here is one holding in one simulated portfolio, from the day it was bought until it was sold out (or
until today while it is still open). For each day it shows, side by side:

* the paper position itself: price mark, shares, value, half-sold, stale price (the stored `sim_marks`);
* the model's score for that stock and day, from the central score ledger (the stock's permanent `security_id`),
  with the model name and version of THAT score, not just the run's;
* the Brain's own score and word for that stock and day (its per-horizon assessment, same ledger/decision reads
  as the stock profile), with its model;
* the evidence behind the day: the evidence status and the model's registry role, from the same read the stock
  profile uses (#818's fields), plus whether the day's inputs were complete (`sim_job_days`).

Nothing is stored or scored here. Each part is read on its own; a part that is not there says so (`None`),
never a guess and never copied from a neighbouring day. A pick the policy or the risk gate held back is NOT a
position: held-back ideas stay in the day's "Held back" table, not here. The Brain's day record (`sim_brain_days`)
only adds whether the Brain approved this stock that day for a Brain portfolio, and the market mode that day.
"""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.services import paper_forward_view as fv
from swing_trade_ml.services.brain_observatory.db import was_cut_off
from swing_trade_ml.services.paper_observatory import NotFoundError, _clean

log = get_logger(__name__)

# The ledger sources that are the model's daily score. The Brain's own rows (`brain`) are a different line.
_MODEL_SOURCES = ("prediction", "v1_scan", "tracker", "catch_up", "backfill")


class _Positions(fv._Forward):
    names = fv.POSITION_TABLES


def _episodes(stored: dict) -> list[dict]:
    """Every holding of every portfolio: a fill opens (or adds to) it, exits take shares off, zero shares closes it."""
    names = {p["id"]: p for p in stored["portfolios"]}
    events: list[tuple[date, int, int, str, str, int, int | None]] = []  # (day, order, portfolio, kind, symbol, qty, security id), fills first
    # A holding is the same one across a rename: rows are grouped by the stock's permanent security id (each
    # row carries the id it was stored with), and by symbol only for a row that has no id.
    sec: dict[tuple, int | None] = {}
    for kind, order, rows in (("buy", 0, stored["fills"]), ("sell", 1, stored["exits"])):
        for r in rows:
            sid = r.get("security_id")
            sec[(r["portfolio_id"], sid if sid is not None else r["symbol"])] = sid
            events.append((r["session_date"], order, r["portfolio_id"], kind, r["symbol"], int(r["qty"]), sid))
    events.sort(key=lambda e: e[:6])
    open_: dict[tuple, dict] = {}
    out: list[dict] = []
    for day, _order, pid, kind, symbol, qty, sid in events:
        key = (pid, sid if sid is not None else symbol)
        if kind == "buy":
            ep = open_.get(key)
            if ep is None:
                ep = open_[key] = {
                    "portfolio": names[pid]["persona_key"],
                    "portfolio_id": pid,
                    "policy": names[pid]["policy"],
                    "security_id": sec[key],
                    "symbol": symbol,
                    "opened_on": day,
                    "closed_on": None,
                    "shares": 0,
                }
                out.append(ep)
            ep["shares"] += qty
            ep["symbol"] = symbol  # the name the stock has now
        else:
            ep = open_.get(key)
            if ep is None:
                continue
            ep["shares"] -= qty
            if ep["shares"] <= 0:
                ep["closed_on"] = day
                del open_[key]
    return out


def positions(db: Any, run_key: str) -> dict:
    """Every position of the run, still-open ones first, then the finished ones, newest first."""
    s = _Positions(db)
    fv._run(s, run_key)
    stored = fv._stored(s, run_key)
    for key in ("fills", "exits"):
        stored[key] = fv._ledger(s, stored["portfolios"], key)
    eps = _episodes(stored)
    eps.sort(key=lambda e: (e["closed_on"] is not None, -(e["closed_on"] or e["opened_on"]).toordinal()))
    return {
        "positions": [
            {
                "portfolio": e["portfolio"],
                "policy": e["policy"],
                "security_id": e["security_id"],
                "symbol": e["symbol"],
                "opened_on": e["opened_on"].isoformat(),
                "closed_on": None if e["closed_on"] is None else e["closed_on"].isoformat(),
                "state": "open" if e["closed_on"] is None else "finished",
            }
            for e in eps
        ]
    }


def _config_model(config: dict) -> dict:
    """The model a forward run was set up with ("name" or "name@version", as runs store it), when the stored run
    did not record it."""
    from swing_trade_ml.simulation.runner import RunnerError, parse_model

    text = str(config.get("model") or "").strip()
    if not text:
        return {}
    try:
        ref = parse_model(text)
    except RunnerError:
        return {}
    return {"name": ref.name, "version": ref.version}


def _item_session(item: dict) -> date:
    return item["session_date"]


def _intel(db: Any, security_id: int, horizon: int | None, first: date, last: date, model_name: str | None) -> dict:
    """Per session: the model's ledger score, the Brain's assessment and the evidence record, from the same read
    the stock profile uses. Returns {} when the profile read is not possible (the screen then says so)."""
    from swing_trade_ml.services import stock_intelligence as si

    try:
        now = datetime.combine(last, time(23, 0), tzinfo=IST)
        found = si.detail(
            db,
            security_id,
            now=now,
            include_research=True,
            horizons=None if horizon is None else [horizon],
            since=first,
            until=last,
            limit=si.MAX_LIST_ITEMS,
            histories_only=True,  # the page shows none of the profile's other blocks
            known_by=now,  # a past view holds only what was written by then (no look-ahead)
        )
    except Exception as exc:  # a display part must never break the journal
        if was_cut_off(exc):  # the scores exist; only the time ran out, so the page asks to try again
            raise
        log.warning("paper_forward_positions.intel_unavailable", error_kind=type(exc).__name__)
        return {}
    if found is None or not found["horizons"]:
        return {}
    block = found["horizons"][str(horizon)] if horizon is not None else next(iter(found["horizons"].values()))
    model: dict[date, dict] = {}
    rank = {src: i for i, src in enumerate(_MODEL_SOURCES)}
    for item in block.get("score_history", []):
        if item.get("ledger_source") not in rank or item.get("status") != "scored" or item["score"] is None:
            continue
        name = item["model"]["name"]
        if model_name and name and name != model_name:
            continue  # another model's line is never this run's model
        kept = model.get(_item_session(item))
        if kept is None or rank[item["ledger_source"]] < rank[kept["ledger_source"]]:
            model[_item_session(item)] = item
    brain = {}
    for item in sorted(block.get("brain_history", []), key=lambda i: i["provenance"]["id"]):
        brain[_item_session(item)] = item  # the newest decision of a session wins
    records = {}
    for item in sorted(block.get("record_history", []), key=lambda i: i["provenance"]["id"]):
        records[_item_session(item)] = item
    return {"model": model, "brain": brain, "records": records}


def _day_line(
    mark: dict | None,
    events: list[str],
    intel: dict,
    day: date,
    decision_score: float | None,
    brain_day: dict | None,
    inputs_complete: bool | None,
    run_model: dict,
) -> dict:
    scored = intel.get("model", {}).get(day)
    record = intel.get("records", {}).get(day)
    brain = intel.get("brain", {}).get(day)
    if scored is not None:
        model_line = {
            "score": scored["score"],
            "source": "score_ledger",
            "name": scored["model"]["name"],
            "version": scored["model"]["version"],
        }
    elif decision_score is not None:
        model_line = {"score": decision_score, "source": "pick_record", "name": None, "version": None}
    else:
        model_line = None
    if model_line is not None and not model_line["name"]:
        model_line["name"], model_line["version"] = run_model.get("name"), run_model.get("version")
        model_line["name_from"] = "run"  # not recorded with the score itself: the run's model, said so
    return {
        "date": day.isoformat(),
        "events": events,
        "mark": None
        if mark is None
        else {k: mark[k] for k in ("qty", "mark", "value", "half_done", "stale")},
        "model": model_line,
        "brain": None
        if brain is None
        else {
            "score": brain["score"],
            "word": brain["word"],
            "state": brain["state"],
            "model": brain["model"],
            "stale": brain["stale"],
        },
        "evidence": None
        if record is None and brain is None
        else {
            "status": (record or brain)["evidence_status"],
            "registry_role": None if record is None else record["model"].get("role"),
            "research_config_sha256": None if record is None else record["provenance"].get("research_config_sha256"),
            "from": "horizon_record" if record is not None else "brain_assessment",
            # D2: the past-test label the same read put on that record, when it quotes measured evidence
            **{k: v for k, v in (record or brain).items() if k in ("research_status", "research_note")},
        },
        "inputs_complete": inputs_complete,
        "brain_day": brain_day,
    }


def position_history(db: Any, run_key: str, portfolio: str, security_id: int, opened_on: date | None = None) -> dict:
    s = _Positions(db)
    run = fv._run(s, run_key)
    stored = fv._stored(s, run_key)
    mine = [p for p in stored["portfolios"] if p["persona_key"] == portfolio]
    for key in ("fills", "exits", "marks"):
        stored[key] = fv._ledger(s, mine, key, security_id=security_id)
    eps = [e for e in _episodes(stored) if e["portfolio"] == portfolio and e["security_id"] == security_id]
    if opened_on is not None:
        eps = [e for e in eps if e["opened_on"] == opened_on]
    if not eps:
        raise NotFoundError("position")
    ep = eps[-1]
    pid = ep["portfolio_id"]
    jobs = {j["session_date"]: j for j in fv._job_days(s, run_key)}
    marks = {m["session_date"]: m for m in stored["marks"] if m["portfolio_id"] == pid and m["security_id"] == security_id}
    last = ep["closed_on"] or max([d for d, j in jobs.items() if j["status"] in fv.DONE] + [ep["opened_on"]])
    days = sorted({d for d in (*marks, ep["opened_on"], *([ep["closed_on"]] if ep["closed_on"] else [])) if ep["opened_on"] <= d <= last})
    events: dict[date, list[str]] = {d: [] for d in days}
    for f in stored["fills"]:
        if f["portfolio_id"] == pid and f["security_id"] == security_id and f["session_date"] in events:
            events[f["session_date"]].append(f"bought {int(f['qty'])}")
    for x in stored["exits"]:
        if x["portfolio_id"] == pid and x["security_id"] == security_id and x["session_date"] in events:
            events[x["session_date"]].append(f"sold {int(x['qty'])} ({x['reason']})")
    decisions = fv._decision_scores(s, run_key, security_id)
    brain_days: dict[date, dict] = {}
    for r in fv._brain_days(s, pid):
        if r["session_date"] in events:
            brain_days[r["session_date"]] = {
                "banner": r["banner"],
                "approved_this_stock": any(a.get("security_id") == security_id for a in (r["approved"] or [])),
            }
    run_model = {
        "name": (stored["run"] or {}).get("model_name") or _config_model(run["config"]).get("name"),
        "version": (stored["run"] or {}).get("model_version") or _config_model(run["config"]).get("version"),
    }
    # The model's own horizon; for a run stored before that was recorded, the rule horizon the run was built for.
    horizon = (stored["run"] or {}).get("prediction_horizon_days") or (stored["run"] or {}).get("horizon_days")
    intel = _intel(db, security_id, horizon, days[0], days[-1], run_model["name"])
    lines = [
        _day_line(
            marks.get(d),
            events[d],
            intel,
            d,
            decisions.get(d),
            brain_days.get(d),
            None if d not in jobs else (jobs[d]["data"] or {}).get("inputs_complete"),
            run_model,
        )
        for d in days
    ]
    return _clean(
        {
            "portfolio": ep["portfolio"],
            "policy": ep["policy"],
            "security_id": security_id,
            "symbol": ep["symbol"],
            "opened_on": ep["opened_on"],
            "closed_on": ep["closed_on"],
            "state": "open" if ep["closed_on"] is None else "finished",
            "horizon_days": horizon,
            "run_model": run_model,
            "profile_read": bool(intel),
            "days": lines,
            "note": "Held-back ideas are not positions: they stay in the day's Held back table.",
            "run_key": run["run_key"],
        }
    )
