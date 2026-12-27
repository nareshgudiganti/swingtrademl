# ruff: noqa: E501 (long explanatory lines and SQL)
"""V2-M05-T04: how the two Observatories slow down as stored data grows. LOCAL ONLY, synthetic data only.

Design, tiers and budgets: docs/ai/v2-tracker/audits/V2-M05-T03.md (owner approved, 26 Dec 2026).

    cd backend
    PYTHONPATH=src python scripts/obs_scale_test.py seed  --tiers B0,P1 --dry-run   # planned rows only
    PYTHONPATH=src python scripts/obs_scale_test.py seed  --tiers B0,P1            # rebuilds the scratch database
    PYTHONPATH=src python scripts/obs_scale_test.py serve --port 8041              # its own process; prints its pid
    PYTHONPATH=src python scripts/obs_scale_test.py run   --base-url http://127.0.0.1:8041 --phase sweep --out sweep.json
    PYTHONPATH=src python scripts/obs_scale_test.py run   ... --phase load --sessions 3 --duration 300 --server-pid <pid>
    PYTHONPATH=src python scripts/obs_scale_test.py plans --out plans.json         # slowest query of each request
    PYTHONPATH=src python scripts/obs_scale_test.py report sweep.json [...]

SAFETY (each is checked, and the script refuses to run otherwise)
  * Only databases named swing_trade_ml_obs_scale[_x]_test on 127.0.0.1. `seed` DROPS and rebuilds that database, and
    only when it carries this script's own marker comment (or does not exist yet).
  * http on localhost only, never the owner's dev ports (8000, 5173); /status must say paper, live trading off.
  * TRADING_MODE is forced to paper, credentials are blanked, the scheduler and the forward job stay off.
  * Every stock, price, person and decision is made up. The only real name is "NIFTY 50", because the code looks the
    benchmark up by that name; its prices are made up too. Nothing is copied from another database.
  * GET requests only: the one write of the Observatories (the review note) is never called.
  * The volume cap is 15 GB, and there is no 1,000-portfolio tier (both owner decisions).

Paper portfolios come from the real simulator (simulation/ledger.py) on made-up prices. They are bulk-loaded for speed;
every seed also stores a small run through simulation/store.py and refuses to finish unless both read back the same.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import io
import json
import os
import random
import re
import subprocess
import sys
import time
from collections import defaultdict
from collections.abc import Iterable, MutableMapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np

BACKEND = Path(__file__).resolve().parents[1]
for _p in ("src", "tests", "scripts"):
    sys.path.insert(0, str(BACKEND / _p))

import load_test_349 as lt  # noqa: E402 - the #349 guards, client and sampling, reused

assert_local_url = lt.assert_local_url
pct = lt.pct

DEFAULT_DB = "swing_trade_ml_obs_scale_test"
MARKER = "obs-scale scratch: synthetic, rebuilt by scripts/obs_scale_test.py"
OWNER_MAX_GB = 15.0
LAST_SESSION = date(2026, 12, 24)  # fixed, so the same seed always gives the same rows
OWNER = "sct-owner"
FORWARD_RUN = "sct-forward"
PAPER_STOCKS = 49  # measured: the dry-run copies declare 49 stocks
SIM_SESSIONS = 250
FORWARD_SESSIONS = 60
POOL_LIMIT = 30  # DB_POOL_SIZE 10 + DB_MAX_OVERFLOW 20
WARM_UP_S = 120
CLIENT_TIMEOUT_S = 240.0
MIN_REQUESTS = 3


@dataclass(frozen=True)
class Tier:
    name: str
    sessions: int = 0
    stocks: int = 0
    holdings: int = 0
    copies: int = 0  # paper: how many 100-portfolio cohorts per run
    policy_sets: int = 0  # paper: how many runs per horizon


# Stocks per nightly run were assumed (50/200/500) in the design; the local copy measured 300, so every B tier starts there.
TIERS = {
    t.name: t
    for t in (
        Tier("B0", sessions=250, stocks=300, holdings=5),
        Tier("B1", sessions=750, stocks=500, holdings=10),
        Tier("B2", sessions=1250, stocks=750, holdings=20),
        Tier("P1", copies=1, policy_sets=1),
        Tier("P2", copies=3, policy_sets=2),
    )
}
INTRADAY_A_DAY = 24


# ------------------------------------------------------------------------------------------------ guards


def scratch_name(name: str | None) -> str:
    name = name or DEFAULT_DB
    if not re.fullmatch(r"swing_trade_ml_obs_scale(_[a-z0-9]+)?_test", name):
        raise SystemExit(f"refusing: {name!r} is not an Observatory scale-test scratch database")
    return name


def db_url(name: str) -> str:
    return f"{lt.DB_URL.rsplit('/', 1)[0]}/{scratch_name(name)}"


def pin(env: MutableMapping[str, str], name: str) -> None:
    """Safe settings and the scratch database, before any app module is imported."""
    import _env_safety

    env["DATABASE_URL"] = db_url(name)
    _env_safety.pin_safe_environment(env)
    env["PAPER_FORWARD_ENABLED"] = "false"
    env["BRAIN_ENABLED"] = "true"  # only opens the read-only Brain routes; the scheduler is off
    if env.get("TRADING_MODE") != "paper":
        raise SystemExit("refusing: TRADING_MODE is not paper")


def assert_paper(status: int, body: dict) -> None:
    if status != 200 or body.get("trading_mode") != "paper" or body.get("live_trading_enabled") is not False:
        raise SystemExit(f"refusing: the server is not plainly in paper mode (HTTP {status})")


def parse_tiers(text: str) -> list[Tier]:
    names = [t.strip() for t in text.split(",") if t.strip()]
    if not names or any(n not in TIERS for n in names) or len({n[0] for n in names}) != len(names):
        raise SystemExit(f"refusing tiers {text!r}: name one of B0, B1, B2 and/or one of P1, P2")
    return [TIERS[n] for n in names]


# ------------------------------------------------------------------------------------------------ volume


def planned_rows(tiers: Iterable[Tier]) -> dict[str, int]:
    out: dict[str, int] = defaultdict(int)
    for t in tiers:
        if t.sessions:
            out["brain_runs"] += t.sessions * (1 + INTRADAY_A_DAY)
            out["brain_decisions"] += t.sessions * (t.stocks + t.holdings * (1 + INTRADAY_A_DAY))
            out["feature_snapshots"] += t.sessions * t.stocks
            out["brain_track"] += t.sessions * t.holdings
            out["candles"] += t.stocks * min(t.sessions + 60, 400)
        if t.copies:
            portfolio_days = 3 * t.policy_sets * SIM_SESSIONS * (99 * t.copies + 1) + FORWARD_SESSIONS * 100
            out["sim_days"] += portfolio_days
            out["sim_brain_days"] += portfolio_days // 3
            # rates measured in the local dry-run copy, per portfolio-day
            for table, rate in (("fills", 0.4), ("exits", 0.4), ("blocks", 2.0), ("marks", 3.5)):
                out[f"sim_{table}"] += int(portfolio_days * rate)
    return dict(out)


# bytes per row with indexes: rounded up from the local copy (decisions 480, snapshots 1,900 and so on)
ROW_BYTES = defaultdict(
    lambda: 350,
    brain_runs=9000,
    brain_decisions=1600,
    feature_snapshots=1900,
    sim_brain_days=2500,
)


def check_volume(tiers: Iterable[Tier], max_gb: float) -> float:
    if max_gb > OWNER_MAX_GB:
        raise SystemExit(f"refusing: the owner approved at most {OWNER_MAX_GB:.0f} GB")
    gb = sum(n * ROW_BYTES[t] for t, n in planned_rows(tiers).items()) / 1e9
    if gb > max_gb:
        raise SystemExit(f"refusing: about {gb:.1f} GB planned, the cap is {max_gb:.1f} GB")
    return gb


# ------------------------------------------------------------------------------------------------ generator


def symbols(n: int) -> list[str]:
    return [f"SCT{i + 1:04d}" for i in range(n)]


def price_walk(stocks: int, sessions: int, seed: int) -> np.ndarray:
    """[stock, session, (open, high, low, close)]: a made-up random walk, always a possible bar."""
    rng = np.random.default_rng(seed)
    steps = rng.normal(0.0004, 0.018, (stocks, sessions))
    close = rng.uniform(80, 2500, (stocks, 1)) * np.exp(np.cumsum(steps, axis=1))
    opened = np.concatenate([close[:, :1], close[:, :-1]], axis=1) * (1 + rng.normal(0, 0.004, close.shape))
    high = np.maximum(opened, close) * (1 + np.abs(rng.normal(0, 0.006, close.shape)))
    low = np.minimum(opened, close) * (1 - np.abs(rng.normal(0, 0.006, close.shape)))
    return np.round(np.stack([opened, high, low, close], axis=-1), 2)


def trading_days(n: int) -> list[date]:
    from swing_trade_ml.core.market_session import is_trading_day

    out, d = [], LAST_SESSION
    while len(out) < n:
        if is_trading_day(d):
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


class Loader:
    """COPY into the scratch database, keeping row counts and one content hash of everything sent."""

    def __init__(self, conn) -> None:
        self.conn, self.rows, self.sha = conn, defaultdict(int), hashlib.sha256()

    def copy(self, table: str, columns: str, rows: Iterable[tuple]) -> None:
        with self.conn.cursor() as cur, cur.copy(f"COPY {table} ({columns}) FROM STDIN") as cp:
            buf = io.StringIO()
            for row in rows:
                buf.write("\t".join(map(_field, row)) + "\n")
                self.rows[table] += 1
                if buf.tell() > 1_000_000:
                    self._send(cp, buf)
                    buf = io.StringIO()
            self._send(cp, buf)

    def _send(self, cp, buf: io.StringIO) -> None:
        data = buf.getvalue().encode()
        self.sha.update(data)
        cp.write(data)


def _field(v) -> str:
    if v is None:
        return r"\N"
    if isinstance(v, bool):
        return "t" if v else "f"
    if isinstance(v, (dict, list)):
        v = json.dumps(v, separators=(",", ":"))
    if isinstance(v, str):
        return v.replace("\\", "\\\\").replace("\t", " ").replace("\n", "\\n")
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return repr(v.item() if isinstance(v, np.generic) else v)


def _at(day: date, hour: int, minute: int) -> datetime:
    from swing_trade_ml.core.market_session import IST

    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST)


MODULES = [f"M{i:02d}" for i in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 14, 15, 16, 18)]
CHECK_NAMES = ("data", "market", "score", "sector", "setups", "similar_cases", "news_events", "risk")
MODEL = ("sct-model", "1.0.0")


def _run_json(rng: random.Random, universe: int) -> tuple[dict, list, dict, dict]:
    """modules, trace, quality and context of one run; padded to the measured 7 KB."""
    modules = {m: rng.choice(("on", "on", "on", "shadow")) for m in MODULES}
    trace = [
        {"ms": rng.randint(0, 9000), "step": "state", "reason": "" if mode == "on" else "recorded, not used",
         "status": "used" if mode == "on" else "shadow", "version": "1.0.0", "module_id": m}
        for m, mode in modules.items()
    ]  # fmt: skip
    quality = {
        "stale": [],
        "overall": {"fresh": True, "score": 0.99, "issues": ["A made-up feed has no data yet."]},
    }
    context = {
        "sectors": [
            {"sector": f"Made-up sector {i}", "rank": i, "state": rng.choice(("leading", "lagging", "improving")),
             "ret_21": round(rng.gauss(0, 0.05), 4), "ret_63": round(rng.gauss(0, 0.09), 4),
             "reason": "Compared with the index over one and three months."}
            for i in range(1, 16)
        ],
        "situations": {"market": {"label": "made-up calm", "since": "2026-01-01"}},
        "portfolio": {"equity": round(rng.uniform(9e5, 1.1e6), 2), "open": rng.randint(0, 20)},
        "data_manifest": {
            "universe_count": universe,
            "score_model": {"name": MODEL[0], "version": MODEL[1], "model_id": 1, "label_kind": "made_up"},
            "policy": {"version": "made-up", "values": {"target_pct": 0.08, "stop_pct": 0.04, "horizon_days": 15}},
            "sources": [
                {"name": f"made_up_feed_{i}", "rows": rng.randint(10, 9999), "sha256": f"{rng.getrandbits(256):064x}"}
                for i in range(25)
            ],
        },
        "check_counts": {c: {"PASS": rng.randint(0, universe), "BLOCK": rng.randint(0, 50)} for c in CHECK_NAMES},
    }  # fmt: skip
    return modules, trace, quality, context


def _decision_texts(rng: random.Random) -> list[tuple[str, str]]:
    """A pool of (reasons, checks) JSON texts: real sizes, made-up words."""
    pool = []
    for _ in range(400):
        reasons = [
            f"Model score {rng.randint(10, 95)}% is below the buy level 60%.",
            f"Sector: made-up {rng.randint(1, 15)}, ranked {rng.randint(1, 15)} of 15, stronger than the index over 1 and 3 months.",
        ][: rng.randint(1, 2)]
        checks = [
            {"check": c, "required": True, "state": rng.choice(("PASS", "PASS", "BLOCK", "UNAVAILABLE")),
             "module": "M08", "mode": "on", "reason_code": "MADE_UP", "reason": "A made-up check result.",
             "inputs_as_of": "2026-01-01T15:40:00+05:30", "value": round(rng.random(), 4)}
            for c in CHECK_NAMES
        ]  # fmt: skip
        pool.append((json.dumps(reasons), json.dumps(checks)))
    return pool


DECISION_COLS = (
    "run_id,symbol,kind,word,entry_low,entry_high,target,stop,qty,horizon_days,confidence,reasons,outcome,"
    "outcome_return,outcome_days,max_up,max_down,resolved_on,score_source,checks,primary_reason_code,prediction_id,"
    "model_id,model_name,model_version,prediction_horizon_days,input_cutoff,evidence_version"
)
RUN_COLS = "id,kind,as_of,book,live,started_at,ms,status,error,finished_at,banner_mode,banner_headline,modules,trace,quality,context"


def seed_brain(load: Loader, tier: Tier, days: list[date], walk: np.ndarray, seed: int) -> None:
    """walk: closes come from [stock, last sessions...], aligned to the end of `days`."""
    nrng, rng = np.random.default_rng(seed), random.Random(seed)
    names, texts = symbols(tier.stocks), _decision_texts(rng)
    templates = [_run_json(rng, tier.stocks) for _ in range(60)]
    closes = walk[: tier.stocks, :, 3]
    offset = walk.shape[1] - len(days)

    def close_of(i: int, k: int) -> float:
        return float(closes[i, max(0, k + offset)])

    held = [[(k // 10 * 7 + j * 11) % tier.stocks for j in range(tier.holdings)] for k in range(len(days))]

    def runs():
        for d in days:
            tag = d.strftime("%Y%m%d")
            for kind, n in [("nightly", 0)] + [("intraday", i) for i in range(INTRADAY_A_DAY)]:
                at = _at(d, 15, 50) if kind == "nightly" else _at(d, 9, 30) + timedelta(minutes=15 * n)
                status = (
                    "done"
                    if kind == "nightly" or rng.random() > 0.03
                    else rng.choice(("failed", "superseded"))
                )
                m, t, q, c = rng.choice(templates)
                yield (f"sct-{kind[0]}-{tag}-{n:02d}", kind, at, "paper", True, at, rng.randint(9000, 60000), status,
                       "Made-up failure." if status == "failed" else None, at + timedelta(seconds=40), "NORMAL",
                       "Made-up headline.", m, t, q, c)  # fmt: skip

    def decisions():
        for k, d in enumerate(days):
            run_id, cutoff = f"sct-n-{d:%Y%m%d}-00", _at(d, 15, 40)
            words = nrng.choice(
                ("TRADE", "WATCH", "WAIT", "AVOID"), tier.stocks, p=(0.01, 0.068, 0.92, 0.002)
            )  # as measured, plus a few TRADE
            score, grade = nrng.random(tier.stocks), nrng.random(tier.stocks)
            graded = k + 15 < len(days)
            for i, name in enumerate(names):
                px = close_of(i, k)
                reasons, checks = texts[int(score[i] * 9973) % len(texts)]
                out = (None,) * 6
                if graded:
                    kind = "target" if grade[i] < 0.2 else "stop" if grade[i] < 0.6 else "timeout"
                    held_days = 1 + int(grade[i] * 14)
                    ret = {"target": 0.08, "stop": -0.04}.get(kind, round((grade[i] - 0.8) / 5, 4))
                    out = (kind, ret, held_days, 0.05, -0.03, days[k + held_days])
                yield (run_id, name, "idea", str(words[i]), px * 0.995, px * 1.005, px * 1.08, px * 0.96, 0, 15,
                       round(score[i], 4), reasons, *out, "model", checks, "MADE_UP", f"{run_id}:idea:{name}",
                       1, *MODEL, 5, cutoff, 1)  # fmt: skip
            holding_runs = [run_id] + [f"sct-i-{d:%Y%m%d}-{n:02d}" for n in range(INTRADAY_A_DAY)]
            for rid in holding_runs:
                for i in held[k]:
                    reasons, checks = texts[(i + k) % len(texts)]
                    yield (rid, names[i], "holding", rng.choice(("HOLD", "HOLD", "MONITOR", "REDUCE", "EXIT")), None, None,
                           close_of(i, k) * 1.08, close_of(i, k) * 0.96, 10, 15, None, reasons, *(None,) * 6, None, checks,
                           "MADE_UP", f"{rid}:holding:{names[i]}", None, None, None, None, cutoff, 1)  # fmt: skip

    def snapshots():
        keys = [f"feature_{j:02d}" for j in range(40)]
        pool = [
            json.dumps(dict(zip(keys, np.round(nrng.normal(size=40), 6).tolist(), strict=True)))
            for _ in range(500)
        ]
        for k, d in enumerate(days):
            for i, name in enumerate(names):
                px = close_of(i, k)
                yield (
                    name,
                    d,
                    "made-up-1",
                    f"sct-n-{d:%Y%m%d}-00",
                    px,
                    px * 0.02,
                    5e7,
                    pool[(i * 31 + k) % 500],
                )

    load.copy("brain_runs", RUN_COLS, runs())
    load.copy("brain_decisions", DECISION_COLS, decisions())
    load.copy(
        "feature_snapshots",
        "symbol,bar_date,feature_set_version,run_id,close,atr_14,adv_inr_20,features",
        snapshots(),
    )
    load.copy(
        "brain_track",
        "book,symbol,opened_on,day,day_n,ret,status,reason,stop,band",
        (("paper", names[i], days[k // 10 * 10], d, k % 10 + 1, 0.01, "on_track", "Made-up.", close_of(i, k) * 0.96, [])
         for k, d in enumerate(days) for i in sorted(set(held[k]))),
    )  # fmt: skip
    load.copy(
        "brain_daily_checks", "day,status,checks,run",
        ((d, "ok", [{"name": c, "ok": True, "detail": "made-up"} for c in CHECK_NAMES], {"id": f"sct-n-{d:%Y%m%d}-00"}) for d in days),
    )  # fmt: skip


# ------------------------------------------------------------------------------------------------ paper


def _specs(copies: int):
    """The real 100-portfolio cohort, repeated. Only the first keeps its validation portfolio (one per run)."""
    from swing_trade_ml.simulation.cohorts import build_matrix

    base = build_matrix()
    out = list(base)
    for c in range(1, copies):
        out += [replace(s, persona_key=f"{s.persona_key}-c{c}") for s in base if s.counts_in_comparison]
    return out


def _picks(sessions, stocks: list[tuple[int, str]], seed: int, provenance: str):
    """Made-up picks per policy and the Brain's day record: about 48 of 49 ideas held back, as measured."""
    from swing_trade_ml.simulation.brain_group import BrainDay, HeldBack
    from swing_trade_ml.simulation.identity import Policy
    from swing_trade_ml.simulation.ledger import Candidate

    rng = random.Random(seed)
    out = {p: {} for p in Policy}
    brain_days = []
    for k, s in enumerate(sessions):
        ranked = [(sid, sym, round(rng.random(), 6)) for sid, sym in rng.sample(stocks, len(stocks))]
        ranked.sort(key=lambda r: -r[2])
        pid = {sid: k * 1000 + sid for sid, _, _ in ranked}
        sector = {sid: f"made-up-{sid % 12}" for sid, _, _ in ranked}
        few = rng.sample(ranked[:15], 3)
        out[Policy.MOMENTUM][s] = [
            Candidate(i, n, x, sector[i], rule_ref="sct-momentum:v1") for i, n, x in few
        ]
        cited = {"provenance": provenance}
        out[Policy.MODEL_ONLY][s] = [
            Candidate(i, n, x, sector[i], prediction_id=pid[i], **cited) for i, n, x in ranked[:3]
        ]
        approved = tuple(
            Candidate(i, n, x, sector[i], prediction_id=pid[i], **cited)
            for i, n, x in ranked[: rng.choice((0, 1, 2))]
        )
        blocked = tuple(
            Candidate(
                i,
                n,
                x,
                sector[i],
                block_reason="brain_word: WATCH: made-up reason",
                prediction_id=pid[i],
                **cited,
            )
            for i, n, x in ranked[len(approved) : len(approved) + 2]
        )
        out[Policy.BRAIN_FILTERED][s] = [*approved, *blocked]
        held = tuple(
            HeldBack(security_id=i, symbol=n, word="WAIT", cause="brain_word", rule=None,
                     reason=f"Model score {x:.0%} is below the buy level 60%. A made-up reason of the usual length.", score=x)
            for i, n, x in ranked[len(approved) :]
        )  # fmt: skip
        brain_days.append(
            BrainDay(session=s, banner="NORMAL", approved=approved, held_back=held, blocked=blocked,
                     prediction_ids=pid, model_scores={i: x for i, _, x in ranked}, mode_source="recorded")
        )  # fmt: skip
    return out, brain_days


def _simulate(rules, sessions, bars, stocks, copies: int, seed: int, forward: bool):
    from swing_trade_ml.simulation import store
    from swing_trade_ml.simulation.ledger import run_cohort
    from swing_trade_ml.simulation.predictions import ModelInfo

    provenance = "forward_paper" if forward else "original_stored"
    picks, brain_days = _picks(sessions, stocks, seed, provenance)
    modes = dict.fromkeys(sessions, "NORMAL")
    base = run_cohort(_specs(1), sessions, bars, picks, rules, market_modes=modes)
    ledgers = {}
    for spec in _specs(copies):  # a copy has the same picks and prices, so the same trades: simulate it once
        led = base[spec.persona_key.rsplit("-c", 1)[0]]
        ledgers[spec.persona_key] = replace(led, spec=spec)
    meta = store.RunMeta(
        policy_version=rules.version,
        holding_period_sessions=rules.horizon_sessions,
        run_kind="forward" if forward else "historical",
        model=ModelInfo(1, *MODEL, "primary", 5, date(2026, 1, 1)),
        limitations=("Made-up data for a scale test.",),
        mode_sources=dict.fromkeys(sessions, "recorded"),
        provenance_counts={provenance: len(sessions) * len(stocks)},
    )
    return ledgers, brain_days, meta, picks


def bulk_store(load: Loader, run_key: str, ledgers, rules, meta, brain_days) -> int:
    """The rows simulation/store.py would write, by COPY. `verify_bulk` proves the two agree."""
    from swing_trade_ml.simulation import store
    from swing_trade_ml.simulation.identity import Policy

    sessions = sorted({r.session for led in ledgers.values() for r in led.records})
    identity, (limits, mode_counts, prov_counts) = meta.identity(), meta.summaries()
    load.copy(
        "sim_runs",
        "run_key,rule_version,research_config_version,research_only,horizon_days,first_session,last_session,"
        + ",".join(store._META_COLUMNS) + ",limitations,mode_source_counts,provenance_counts",
        [(run_key, rules.version, store.config_version_of(rules.version), rules.research_only, int(rules.horizon_label[:-1]),
          sessions[0], sessions[-1], *identity, limits, mode_counts, prov_counts)],
    )  # fmt: skip
    cur = load.conn.cursor()
    run_id = cur.execute("select id from sim_runs where run_key = %s", (run_key,)).fetchone()[0]
    load.copy(
        "sim_portfolios",
        "run_id,persona_key,setup_key,policy,balance_inr,start_offset,counts_in_comparison,rule_version,research_only",
        ((run_id, k, v.spec.setup_key, v.spec.policy.value, v.spec.balance_inr, v.spec.start_offset,
          v.spec.counts_in_comparison, v.rule_version, v.research_only) for k, v in ledgers.items()),
    )  # fmt: skip
    ids = dict(
        cur.execute("select persona_key, id from sim_portfolios where run_id = %s", (run_id,)).fetchall()
    )
    brain_rows = {d.session: tuple(json.dumps(x) if isinstance(x, (list, dict)) else x for x in store.brain_day_row(d))
                  for d in brain_days}  # fmt: skip
    rows: dict[str, list] = defaultdict(list)
    for key, led in ledgers.items():
        pid, policy = ids[key], led.spec.policy.value
        sources = store.day_mode_sources(led, meta.mode_sources)
        rows["sim_not_applied"] += [(pid, t) for t in sorted(set(led.not_applied))]
        for r in led.records:
            s, rv = r.session, r.rule_version
            rows["sim_days"].append(
                (
                    pid,
                    s,
                    store._clean_cash(r.cash, key),
                    r.equity,
                    r.halted,
                    r.market_mode,
                    rv,
                    r.research_only,
                    sources[s],
                )
            )
            for f in r.fills:
                rows["sim_fills"].append(
                    (
                        pid,
                        s,
                        f.security_id,
                        f.symbol,
                        f.rule_ref,
                        policy,
                        rv,
                        f.qty,
                        f.price,
                        f.charges,
                        f.cost,
                        f.prediction_id,
                        f.provenance,
                    )
                )
            for x in r.exits:
                rows["sim_exits"].append(
                    (
                        pid,
                        s,
                        x.security_id,
                        x.symbol,
                        x.rule_ref,
                        policy,
                        rv,
                        x.reason,
                        x.qty,
                        x.price,
                        x.proceeds,
                        x.stale,
                        x.prediction_id,
                        x.provenance,
                    )
                )
            for n, b in enumerate(r.blocks):
                rows["sim_blocks"].append(
                    (
                        pid,
                        s,
                        n,
                        b.security_id,
                        b.symbol,
                        b.rule_ref,
                        policy,
                        rv,
                        b.reason,
                        b.prediction_id,
                        b.provenance,
                        store.block_cause(b.reason),
                    )
                )
            for m in r.positions:
                rows["sim_marks"].append(
                    (pid, s, m.security_id, m.symbol, m.qty, m.mark, m.value, m.half_done, m.stale)
                )
            if led.spec.policy is Policy.BRAIN_FILTERED:
                rows["sim_brain_days"].append((pid, s, *brain_rows[s]))
    columns = {
        "sim_not_applied": "portfolio_id,rule_text",
        "sim_days": "portfolio_id,session_date,cash,equity,halted,market_mode,rule_version,research_only,market_mode_source",
        "sim_fills": "portfolio_id,session_date,security_id,symbol,rule_ref,policy,rule_version,qty,price,charges,cost,prediction_id,provenance",
        "sim_exits": "portfolio_id,session_date,security_id,symbol,rule_ref,policy,rule_version,reason,qty,price,proceeds,stale,prediction_id,provenance",
        "sim_blocks": "portfolio_id,session_date,seq,security_id,symbol,rule_ref,policy,rule_version,reason,prediction_id,provenance,cause",
        "sim_marks": "portfolio_id,session_date,security_id,symbol,qty,mark,value,half_done,stale",
        "sim_brain_days": "portfolio_id,session_date,banner,mode_source,approved,held_back,dropped",
    }
    for table, cols in columns.items():
        load.copy(table, cols, rows[table])
    return run_id


def _without_ids(value):
    if isinstance(value, dict):
        return {k: _without_ids(v) for k, v in value.items() if k not in ("id", "run_key", "created_at")}
    return [_without_ids(v) for v in value] if isinstance(value, list) else value


def verify_bulk(load: Loader, sessions, bars, stocks) -> None:
    """The same small run through the real store and through COPY must read back the same, page by page."""
    from swing_trade_ml.db.session import SessionLocal
    from swing_trade_ml.services import paper_observatory as po
    from swing_trade_ml.simulation import store
    from swing_trade_ml.simulation.identity import Policy
    from swing_trade_ml.simulation.rules import TradingRules

    rules = TradingRules.plan_5d()
    ledgers, brain_days, meta, _ = _simulate(rules, sessions[-40:], bars, stocks, 1, 99, False)
    kept = {
        k: v
        for k, v in ledgers.items()
        if v.spec.balance_inr in (10_000, 1_000_000) and v.spec.start_offset == 0
    }
    bulk_id = bulk_store(load, "sct-check-bulk", kept, rules, meta, brain_days)
    load.conn.commit()
    with SessionLocal() as db:
        mine = {k: brain_days for k, v in kept.items() if v.spec.policy is Policy.BRAIN_FILTERED}
        stored = store.persist_run(db, "sct-check-store", kept, rules, meta=meta, brain_days=mine)
        db.commit()
        pages = []
        for run_id in (stored.run_id, bulk_id):
            summary = po.run_summary(db, run_id)
            details = [po.portfolio_detail(db, run_id, p["id"]) for p in summary["portfolios"]]
            pages.append(_without_ids([summary, *details]))
    if not any(p["fills"] for p in pages[0][0]["portfolios"]):
        raise SystemExit("the check run made no trades, so it proves nothing")
    if pages[0] != pages[1]:
        raise SystemExit("the bulk loader and simulation/store.py disagree: the seed is not usable")
    print(f"  bulk loader check: {len(kept)} portfolios read back the same as through simulation/store.py")


def seed_paper(load: Loader, tier: Tier, days: list[date], walk: np.ndarray, stocks, seed: int) -> None:
    from swing_trade_ml.simulation.ledger import Bar
    from swing_trade_ml.simulation.rules import TradingRules

    sessions = [d.isoformat() for d in days[-SIM_SESSIONS:]]
    tail = walk[: len(stocks), -SIM_SESSIONS:]
    bars = {
        sid: {
            s: Bar(*map(float, tail[i, k])) for k, s in enumerate(sessions) if (i * 37 + k) % 211
        }  # a few missing bars
        for i, (sid, _) in enumerate(stocks)
    }
    verify_bulk(load, sessions, bars, stocks)
    for p in range(tier.policy_sets):
        for h in (5, 10, 15):
            rules = TradingRules.for_horizon(h)
            ledgers, brain_days, meta, _ = _simulate(
                rules, sessions, bars, stocks, tier.copies, seed + p * 100 + h, False
            )
            bulk_store(load, f"sct-{h}d-set{p + 1}", ledgers, rules, meta, brain_days)
            load.conn.commit()
            print(
                f"  paper run {h}D set {p + 1}: {len(ledgers)} portfolios, {len(sessions)} sessions",
                flush=True,
            )

    fwd, rules = sessions[-FORWARD_SESSIONS:], TradingRules.brain_plan()
    ledgers, brain_days, meta, picks = _simulate(rules, fwd, bars, stocks, 1, seed + 999, True)
    bulk_store(load, FORWARD_RUN, ledgers, rules, meta, brain_days)
    from dataclasses import asdict

    config = {
        "model": "@".join(MODEL), "universe": [s for s, _ in stocks], "declared": {str(s): n for s, n in stocks},
        "not_eligible": {}, "start_session": fwd[0], "planned_sessions": FORWARD_SESSIONS, "rules": asdict(rules),
    }  # fmt: skip
    load.copy("sim_forward_runs", "run_key,config,active", [(FORWARD_RUN, config, False)])
    load.copy("sim_inputs", "run_key,session_date,security_id,open,high,low,close",
              ((FORWARD_RUN, s, sid, b.open, b.high, b.low, b.close) for sid in bars for s, b in bars[sid].items() if s in set(fwd)))  # fmt: skip
    scopes = {"momentum": ["momentum"], "model_only": ["model_only"],
              "brain_filtered": [k for k, v in ledgers.items() if v.spec.policy.value == "brain_filtered"]}  # fmt: skip
    load.copy("sim_decisions", "run_key,session_date,scope,security_id,symbol,score,sector,block_reason,rule_ref,prediction_id,provenance",
              ((FORWARD_RUN, s, scope, c.security_id, c.symbol, c.score, c.sector, c.block_reason, c.rule_ref, c.prediction_id, c.provenance)
               for policy, by_day in picks.items() for scope in scopes[policy.value] for s, cs in by_day.items() for c in cs))  # fmt: skip
    load.copy("sim_job_days", "run_key,session_date,status,market_mode,mode_source,runtime_s,data",
              ((FORWARD_RUN, s, "complete", "NORMAL", "recorded", 12.5, {"stocks": 49, "scores": 49, "missing_scores": [], "inputs_complete": True}) for s in fwd))  # fmt: skip
    checks = (
        "prices_present",
        "model_scores_present",
        "brain_ran",
        "no_split_suspected",
        "cash",
        "equity",
        "ownership",
        "prices_fresh",
    )
    load.copy("sim_checks", "run_key,session_date,name,component,expected,actual,passed",
              ((FORWARD_RUN, s, c, "made-up", "as expected", "as expected", True) for s in fwd for c in checks))  # fmt: skip
    load.copy(
        "sim_reviews",
        "run_key,session_date,status,comment",
        ((FORWARD_RUN, s, "reviewed", "Made-up note.") for s in fwd[::2]),
    )
    load.conn.commit()


# ------------------------------------------------------------------------------------------------ seed


def _recreate(name: str) -> None:
    import psycopg

    admin = db_url(name).replace("postgresql+psycopg", "postgresql").rsplit("/", 1)[0] + "/postgres"
    with psycopg.connect(admin, autocommit=True) as conn:
        row = conn.execute(
            "select shobj_description(oid, 'pg_database') from pg_database where datname = %s", (name,)
        ).fetchone()
        if row is not None and row[0] != MARKER:
            raise SystemExit(f"refusing: {name} exists but was not made by this script")
        if row is not None:
            conn.execute(f'DROP DATABASE "{name}"')
        conn.execute(f'CREATE DATABASE "{name}"')
        conn.execute(f"COMMENT ON DATABASE \"{name}\" IS '{MARKER}'")
    done = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, capture_output=True, text=True,
                          env={**os.environ, "PYTHONPATH": str(BACKEND / "src")})  # fmt: skip
    if done.returncode:
        raise SystemExit(f"the migrations failed:\n{done.stderr[-1500:]}")


def _size_gb(conn) -> float:
    return conn.execute("select pg_database_size(current_database())").fetchone()[0] / 1e9


def seed(name: str, tiers: list[Tier], max_gb: float, seed_no: int, dry_run: bool) -> None:
    gb = check_volume(tiers, max_gb)
    print(
        f"tiers {'+'.join(t.name for t in tiers)}, seed {seed_no}: about {gb:.1f} GB planned (cap {max_gb:.0f} GB)"
    )
    for table, n in planned_rows(tiers).items():
        print(f"  {table:<20}{n:>12,}")
    if dry_run:
        return
    pin(os.environ, name)
    import psycopg

    t0 = time.monotonic()
    _recreate(name)
    print(f"  migrated in {time.monotonic() - t0:.0f} s", flush=True)
    from swing_trade_ml.db.models.market import Instrument
    from swing_trade_ml.db.models.session import User
    from swing_trade_ml.db.session import SessionLocal
    from swing_trade_ml.services.identity import writer

    brain = next((t for t in tiers if t.sessions), None)
    paper = next((t for t in tiers if t.copies), None)
    n_days = max(brain.sessions if brain else 0, SIM_SESSIONS)
    days = trading_days(n_days)
    n_stocks = max(brain.stocks if brain else 0, PAPER_STOCKS)
    bar_days = days[-min(400, n_days) :]
    walk = price_walk(n_stocks, len(bar_days), seed_no)
    index = price_walk(1, len(bar_days), seed_no + 1)

    with SessionLocal() as db:
        db.add(
            User(
                username=OWNER,
                email="sct-owner@example.com",
                hashed_password="x",
                is_active=True,
                role="owner",
                plan="pro",
            )
        )
        insts = [Instrument(instrument_token=990_000 + i, tradingsymbol=s, name=f"Made-up Company {i + 1}", exchange="NSE", segment="NSE",
                            instrument_type="EQ", is_watchlisted=True, is_active=True) for i, s in enumerate(symbols(n_stocks))]  # fmt: skip
        nifty = Instrument(instrument_token=989_999, tradingsymbol="NIFTY 50", name="Made-up index prices", exchange="NSE", segment="INDICES",
                           instrument_type="EQ", is_active=True)  # fmt: skip
        db.add_all([*insts, nifty])
        db.flush()
        for inst in insts:
            inst.security_id = writer.ensure_for_instrument(db, inst)
        db.flush()
        stocks = [(int(i.security_id), i.tradingsymbol) for i in insts]
        inst_ids = [i.id for i in insts]
        nifty_id = nifty.id
        db.commit()

    with psycopg.connect(db_url(name).replace("postgresql+psycopg", "postgresql")) as conn:
        load = Loader(conn)

        def candles():
            for ids, w in ((inst_ids, walk), ([nifty_id], index)):
                for i, inst_id in enumerate(ids):
                    split = len(bar_days) // 2 if i % 97 == 5 else None  # a few made-up 1:2 splits
                    for k, d in enumerate(bar_days):
                        if inst_id != nifty_id and (i * 37 + k) % 211 == 0:
                            continue  # a few missing bars
                        f = 0.5 if split is not None and k >= split else 1.0
                        yield (
                            inst_id,
                            "day",
                            _at(d, 0, 0),
                            *(round(float(x) * f, 2) for x in w[i, k]),
                            100_000,
                        )

        load.copy("candles", "instrument_id,interval,ts,open,high,low,close,volume", candles())
        if brain:
            seed_brain(load, brain, days[-brain.sessions :], walk, seed_no)
            conn.commit()
            print(
                f"  brain data loaded at {time.monotonic() - t0:.0f} s, {_size_gb(conn):.2f} GB", flush=True
            )
        if paper:
            conn.commit()
            seed_paper(load, paper, days, walk, stocks[:PAPER_STOCKS], seed_no)
            print(
                f"  paper data loaded at {time.monotonic() - t0:.0f} s, {_size_gb(conn):.2f} GB", flush=True
            )
        off = conn.execute(
            "select count(*) from sim_days d where abs(d.equity - d.cash - coalesce((select sum(value) from sim_marks m "
            "where m.portfolio_id = d.portfolio_id and m.session_date = d.session_date), 0)) > 0.01"
        ).fetchone()[0]
        if off:
            raise SystemExit(f"{off} portfolio-days do not add up (cash + positions is not equity)")
        conn.commit()
        conn.autocommit = True
        conn.execute("ANALYZE")
        size = _size_gb(conn)
        if size > max_gb:
            raise SystemExit(f"over the cap: {size:.1f} GB. Stop and report.")
        print(f"\nrows loaded; every portfolio-day adds up\n{'table':<20}{'rows':>12}{'MB':>9}")
        for table, n in sorted(load.rows.items()):
            mb = conn.execute("select pg_total_relation_size(%s::regclass)/1e6", (table,)).fetchone()[0]
            print(f"{table:<20}{n:>12,}{float(mb):>9.0f}")
        print(
            f"total {size:.2f} GB in {time.monotonic() - t0:.0f} s; content hash {load.sha.hexdigest()[:16]}"
        )


# ------------------------------------------------------------------------------------------------ requests


@dataclass(frozen=True)
class Case:
    name: str
    cls: str  # light | heavy | other (not classed in the design: reported against the heavy budget)
    path: str


def cases(name: str) -> list[Case]:
    """The GET requests the two pages make, with real ids of the seeded data."""
    import psycopg

    b, p = "/api/v1/brain/observatory", "/api/v1/paper/observatory"
    out: list[Case] = []
    end = LAST_SESSION

    def span(n: int) -> str:
        return f"from={end - timedelta(days=n - 1)}&to={end}"

    with psycopg.connect(db_url(name).replace("postgresql+psycopg", "postgresql")) as conn:

        def one(sql: str, *args):
            return conn.execute(sql, args).fetchone()

        run = one("select id from brain_runs where kind='nightly' order by as_of desc offset 20 limit 1")
        if run:
            rid = run[0]
            ids = [
                r[0]
                for r in conn.execute("select id from brain_decisions where run_id=%s order by id", (rid,))
            ]
            day = one("select (as_of at time zone 'Asia/Kolkata')::date from brain_runs where id=%s", rid)[0]
            sec = one("select security_id from instruments where tradingsymbol='SCT0001'")[0]
            out += [
                *(Case(f"brain days {n}", "light", f"{b}/days?{span(n)}") for n in (7, 30, 92)),
                Case("brain runs of a day", "light", f"{b}/runs?date={day}"),
                Case("brain run", "light", f"{b}/runs/{rid}"),
                Case("brain stocks, first page", "light", f"{b}/runs/{rid}/stocks?limit=100"),
                Case(
                    "brain stocks, middle page",
                    "light",
                    f"{b}/runs/{rid}/stocks?limit=100&after_id={ids[len(ids) // 2]}",
                ),
                Case(
                    "brain stocks, last page", "light", f"{b}/runs/{rid}/stocks?limit=100&after_id={ids[-50]}"
                ),
                Case("brain stocks, 500", "light", f"{b}/runs/{rid}/stocks?limit=500"),
                Case("brain one stock", "light", f"{b}/runs/{rid}/stocks/{ids[3]}"),
                Case("brain learning 92", "other", f"{b}/learning?{span(92)}"),
                Case("brain score bands 92", "other", f"{b}/score-bands?{span(92)}"),
                Case("brain forward gate", "other", f"{b}/forward-gate"),
                Case("brain effectiveness", "other", f"{b}/effectiveness"),
                Case(
                    "brain evidence report", "other", f"{b}/evidence-report?security_id={sec}&session={day}"
                ),
                Case("brain timeline", "other", f"{b}/timeline?security_id={sec}"),
                *(
                    Case(f"brain outcomes {n}", "heavy", f"{b}/outcomes?{span(n)}&category=practice")
                    for n in (7, 30, 92)
                ),
                Case("brain evidence pack", "heavy", f"{b}/evidence-pack?month=2026-11"),
            ]
        sim = one("select id from sim_runs where run_key='sct-15d-set1'")
        if sim:
            r = f"{p}/runs/{sim[0]}"
            port = dict(conn.execute("select policy, min(id) from sim_portfolios where run_id=%s and balance_inr=1000000 and counts_in_comparison group by 1", sim).fetchall())  # fmt: skip
            fill = one(
                "select f.id from sim_fills f where f.portfolio_id=%s order by f.id desc limit 1",
                port["model_only"],
            )[0]
            f = f"{p}/forward/{FORWARD_RUN}"
            pos = one("select p.persona_key, x.security_id, x.session_date from sim_fills x join sim_portfolios p on p.id=x.portfolio_id "
                      "join sim_runs r on r.id=p.run_id where r.run_key=%s order by x.id limit 1", FORWARD_RUN)  # fmt: skip
            out += [
                Case("paper runs", "light", f"{p}/runs"),
                Case("paper run, all portfolios", "heavy", r),
                Case("paper run, one policy", "light", f"{r}?policy=momentum"),
                Case("paper portfolio, momentum", "light", f"{r}/portfolios/{port['momentum']}"),
                Case("paper portfolio, brain", "light", f"{r}/portfolios/{port['brain_filtered']}"),
                Case("paper one buy", "light", f"{r}/fills/{fill}"),
                Case("forward runs", "light", f"{p}/forward"),
                Case("forward today", "light", f"{f}/today"),
                Case("forward days", "light", f"{f}/days"),
                Case("forward one day", "light", f"{f}/days/{LAST_SESSION}"),
                Case("forward positions", "light", f"{f}/positions"),
                Case("forward one position", "light", f"{f}/positions/{pos[0]}/{pos[1]}?opened_on={pos[2]}"),
                Case("forward checks", "light", f"{f}/checks"),
            ]
    if not out:
        raise SystemExit("not seeded: run `seed` first")
    return out


# ------------------------------------------------------------------------------------------------ judging

BUDGET_MS = {
    ("light", "B0"): (1000, 2500), ("light", "P1"): (1000, 2500), ("light", "B1"): (2000, None), ("light", "P2"): (2000, None),
    ("heavy", "B0"): (5000, None), ("heavy", "P1"): (5000, None), ("heavy", "B1"): (10000, None), ("heavy", "P2"): (10000, None),
}  # fmt: skip


def hidden_failure(text: str) -> bool:
    """A database error that reaches the page as a 200 answer (outcomes.py, pack.py)."""
    return bool(re.search(r"could not be computed|statement timeout|QueryCanceled", text))


def judge(cls: str, tier: str, repeats: list[dict]) -> tuple[str, str]:
    """met | missed | no budget. Light: over in 2 of 3 repeats. Heavy: over once. Any error or timeout misses."""
    if any(r["bad"] or r["hidden"] for r in repeats):
        return "missed", "errors or timeouts"
    budget = BUDGET_MS.get(("heavy" if cls == "other" else cls, tier))
    if budget is None:
        return "no budget", ""
    over = sum(r["p95"] > budget[0] or (budget[1] is not None and r["p99"] > budget[1]) for r in repeats)
    allowed = 1 if cls == "light" and len(repeats) >= 3 else 0
    return ("missed" if over > allowed else "met"), f"{over} of {len(repeats)} repeats over"


def slope_mb_per_min(samples: list[tuple[float, float]], warm_up: float = WARM_UP_S) -> float:
    kept = [(t, m) for t, m in samples if t >= warm_up]
    if len(kept) < 5:
        return float("nan")
    t, m = np.array(kept).T
    return float(np.polyfit(t / 60, m, 1)[0])


# ------------------------------------------------------------------------------------------------ run


def _token(name: str) -> dict:
    pin(os.environ, name)
    from sqlalchemy import select

    from swing_trade_ml.core.security import create_access_token
    from swing_trade_ml.db.models.session import User
    from swing_trade_ml.db.session import SessionLocal

    with SessionLocal() as db:
        uid = db.scalar(select(User.id).where(User.username == OWNER))
    if uid is None:
        raise SystemExit("not seeded: run `seed` first")
    return {"Authorization": f"Bearer {create_access_token(OWNER, {'uid': uid, 'tv': 0})}"}


class Watch:
    """Every second: connections to the scratch database (and for how long they sat at the pool limit). Every 5 s: memory."""

    def __init__(self, name: str, pid: int | None) -> None:
        self.name, self.pid = name, pid
        self.memory: list[tuple[float, float]] = []
        self.peak = self.at_limit = self.longest_at_limit = 0

    async def __call__(self, stop: asyncio.Event) -> None:
        import psycopg

        url = db_url(self.name).replace("postgresql+psycopg", "postgresql")
        t0 = time.monotonic()
        sql = (
            "select count(*) from pg_stat_activity where datname=current_database() and pid<>pg_backend_pid()"
        )
        with psycopg.connect(url, autocommit=True, application_name="obs-scale-watch") as conn:
            tick = 0
            while not stop.is_set():
                n = (await asyncio.to_thread(lambda: conn.execute(sql).fetchone()))[0]
                self.peak = max(self.peak, n)
                self.at_limit = self.at_limit + 1 if n >= POOL_LIMIT else 0
                self.longest_at_limit = max(self.longest_at_limit, self.at_limit)
                if self.pid and tick % 5 == 0:
                    s = await asyncio.to_thread(lt.sample_process, self.pid)
                    if s:
                        self.memory.append((time.monotonic() - t0, s[1]))
                tick += 1
                await asyncio.sleep(1)

    def summary(self) -> dict:
        mem = [m for _, m in self.memory]
        slope = slope_mb_per_min(self.memory)
        return {
            "connections_peak": self.peak,
            "seconds_at_pool_limit": self.longest_at_limit,
            "memory_mb_first": mem[0] if mem else None,
            "memory_mb_peak": max(mem, default=None),
            "memory_mb_last": mem[-1] if mem else None,
            "memory_slope_mb_min": None if slope != slope else round(slope, 2),
        }


async def _ask(client, headers: dict, case: Case, got: dict) -> None:
    import httpx

    t0 = time.perf_counter()
    status, size, hidden = 0, 0, False
    try:
        r = await client.get(case.path, headers=headers)
        status, size = r.status_code, len(r.content)
        hidden = status == 200 and hidden_failure(r.text)
    except httpx.HTTPError as exc:
        got["notes"].add(type(exc).__name__)
    got["ms"].append((time.perf_counter() - t0) * 1000)
    got["bytes"] = max(got["bytes"], size)
    got["bad"] += status != 200
    got["hidden"] += hidden
    got["server_errors"] += status >= 500


PROBES = (
    Case("health", "probe", "/api/v1/health"),
    Case("settings of the trading rules", "probe", "/api/v1/config/trading-rules"),
)


async def _probe(client, headers: dict, stop: asyncio.Event, got: dict[str, dict]) -> None:
    """Every 2 s: do the health check and one ordinary page still answer while the slow pages run?"""
    while not stop.is_set():
        for c in PROBES:
            await _ask(client, headers, c, got[c.name])
        await asyncio.sleep(2)


def _blank() -> dict:
    return {"ms": [], "bytes": 0, "bad": 0, "hidden": 0, "server_errors": 0, "notes": set()}


def _figures(g: dict) -> dict:
    v = g["ms"]
    return {"n": len(v), **{f"p{q}": round(pct(v, q / 100), 1) for q in (50, 95, 99)}, "max": round(max(v), 1),
            **{k: g[k] for k in ("bytes", "bad", "hidden", "server_errors")}, "notes": sorted(g["notes"])}  # fmt: skip


async def run(a, name: str) -> int:
    base = assert_local_url(a.base_url)
    headers = _token(name)
    todo = [c for c in cases(name) if not a.only or a.only in c.name]
    if not todo:
        raise SystemExit(f"no request matches {a.only!r}")
    watch, stop = Watch(name, a.server_pid), asyncio.Event()
    out: dict = {
        "tiers": a.tiers,
        "phase": a.phase,
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "cases": {},
    }
    async with lt.make_client(base, a.sessions) as client:
        client.timeout = CLIENT_TIMEOUT_S  # wait for the answer: an abandoned request keeps the server busy and spoils the next
        st = await client.get("/api/v1/status", headers=headers)
        assert_paper(st.status_code, st.json() if st.status_code == 200 else {})
        watcher = asyncio.create_task(watch(stop))
        probed = {c.name: _blank() for c in PROBES}
        prober = asyncio.create_task(_probe(client, headers, stop, probed)) if a.phase == "load" else None
        try:
            if a.phase == "sweep":
                for c in todo:
                    warm, got = _blank(), _blank()
                    t0 = time.monotonic()
                    while len(warm["ms"]) < a.warm_up and (
                        time.monotonic() - t0 < a.case_seconds / 5 or not warm["ms"]
                    ):
                        await _ask(client, headers, c, warm)
                    t0 = time.monotonic()
                    while len(got["ms"]) < a.requests:
                        if time.monotonic() - t0 > a.case_seconds and len(got["ms"]) >= MIN_REQUESTS:
                            break  # a very slow request: fewer samples, and the report shows how many
                        await _ask(client, headers, c, got)
                    out["cases"][c.name] = {"cls": c.cls, **_figures(got)}
                    f = out["cases"][c.name]
                    print(f"{c.name:<28}{c.cls:<7}p50 {f['p50']:>8.0f}  p95 {f['p95']:>8.0f}  p99 {f['p99']:>8.0f} ms  "
                          f"{f['bytes'] / 1024:>8.0f} KB  bad {f['bad']} hidden {f['hidden']}", flush=True)  # fmt: skip
            else:
                got_by: dict[str, dict] = {c.name: _blank() for c in todo}
                end = time.monotonic() + a.duration

                async def owner(n: int) -> None:
                    rng = random.Random(n)
                    while time.monotonic() < end:
                        c = rng.choice(todo)
                        await _ask(client, headers, c, got_by[c.name])
                        await asyncio.sleep(rng.uniform(1, 3))

                await asyncio.gather(*(owner(n) for n in range(a.sessions)))
                out["sessions"], out["duration_s"] = a.sessions, a.duration
                out["cases"] = {
                    c.name: {"cls": c.cls, **_figures(got_by[c.name])} for c in todo if got_by[c.name]["ms"]
                }
        finally:
            stop.set()
            await watcher
            if prober:
                await prober
    out["server"] = watch.summary()
    out["code"] = subprocess.run(
        ["git", "log", "-1", "--format=%h"], capture_output=True, text=True, cwd=BACKEND
    ).stdout.strip()
    if prober:
        out["probe"] = {k: _figures(g) for k, g in probed.items()}
        for k, f in out["probe"].items():
            print(f"while loaded, {k}: {f}")
    n = sum(c["n"] for c in out["cases"].values())
    bad = sum(c["bad"] for c in out["cases"].values())
    hidden = sum(c["hidden"] for c in out["cases"].values())
    print(f"{n} requests, {bad} failed, {hidden} hid a database error; {out['server']}")
    if a.out:
        Path(a.out).write_text(json.dumps(out, indent=1), encoding="utf-8")
    return 0


# ------------------------------------------------------------------------------------------------ plans


def _nodes(plan: dict):
    yield plan
    for child in plan.get("Plans", []):
        yield from _nodes(child)


def plans(name: str, out_path: str | None) -> None:
    """Each request once, in this process: how many statements it sends, and the plan of its slowest one."""
    headers = _token(name)
    from fastapi.testclient import TestClient
    from sqlalchemy import event

    from swing_trade_ml.db.session import engine
    from swing_trade_ml.main import app

    seen: list[tuple[float, str, object]] = []
    failed: list[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _start(conn, cursor, statement, parameters, context, many):
        context._obs_t0 = time.perf_counter()

    @event.listens_for(engine, "after_cursor_execute")
    def _end(conn, cursor, statement, parameters, context, many):
        seen.append(((time.perf_counter() - context._obs_t0) * 1000, statement, parameters))

    @event.listens_for(engine, "handle_error")
    def _failed(ctx):
        t = getattr(ctx.execution_context, "_obs_t0", None)
        if t is not None:
            seen.append(((time.perf_counter() - t) * 1000, ctx.statement, ctx.parameters))
            failed.append(str(ctx.original_exception).splitlines()[0][:120])

    client, result = TestClient(app), {}  # not entered as a context: no start-up jobs
    for c in cases(name):
        client.get(c.path, headers=headers)
        seen.clear()
        failed.clear()
        t0 = time.perf_counter()
        status = client.get(c.path, headers=headers).status_code
        total = (time.perf_counter() - t0) * 1000
        asked = [s for s in seen if s[1].lstrip().upper().startswith(("SELECT", "WITH"))]
        row = {
            "status": status,
            "total_ms": round(total),
            "statements": len(seen),
            "sql_ms": round(sum(s[0] for s in seen)),
            "failed": list(failed),
        }
        if asked:
            ms, sql, params = max(asked, key=lambda s: s[0])
            raw = engine.raw_connection()
            try:
                cur = raw.cursor()
                cur.execute("SET TRANSACTION READ ONLY")
                cur.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params)
                plan = cur.fetchone()[0][0]
            finally:
                raw.rollback()
                raw.close()
            scans = [n for n in _nodes(plan["Plan"]) if "Relation Name" in n]
            row["slowest"] = {
                "ms": round(ms, 1),
                "explain_ms": round(plan["Execution Time"], 1),
                "sql": re.sub(r"\s+", " ", sql)[:300],
                "scans": [{"node": n["Node Type"], "table": n["Relation Name"], "index": n.get("Index Name"),
                           "rows": n["Actual Rows"] * n["Actual Loops"], "removed": n.get("Rows Removed by Filter", 0)} for n in scans[:6]],
            }  # fmt: skip
        result[c.name] = row
        s = row.get("slowest", {})
        where = "; ".join(
            f"{x['node']} {x['table']} rows={x['rows']:.0f} removed={x['removed']}"
            for x in s.get("scans", [])[:2]
        )
        print(
            f"{c.name:<28}{status} total {row['total_ms']:>6} ms, sql {row['sql_ms']:>6} ms in {row['statements']:>4}, {len(failed)} failed; {where}",
            flush=True,
        )
    if out_path:
        Path(out_path).write_text(json.dumps(result, indent=1), encoding="utf-8")


# ------------------------------------------------------------------------------------------------ report


def report(paths: list[str]) -> None:
    """Markdown from result files: the sweeps judged per tier, then every load run."""
    files = [json.loads(Path(p).read_text(encoding="utf-8")) for p in paths]
    sweeps: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for f in files:
        if f["phase"] == "sweep":
            for case, c in f["cases"].items():
                kind = "B" if case.startswith("brain") else "P"
                tier = next((t for t in f["tiers"].split(",") if t.startswith(kind)), "?")
                sweeps[(case, tier)].append(c)
    print(
        "| Request | Tier | Budget group | p50 ms | p95 ms (spread) | p99 ms | KB | Requests | Result |\n|---|---|---|---|---|---|---|---|---|"
    )
    for (case, tier), rs in sorted(sweeps.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        mid = {k: float(np.median([r[k] for r in rs])) for k in ("p50", "p95", "p99")}
        low, high = min(r["p95"] for r in rs), max(r["p95"] for r in rs)
        verdict, why = judge(rs[0]["cls"], tier, rs)
        print(f"| {case} | {tier} | {rs[0]['cls']} | {mid['p50']:.0f} | {mid['p95']:.0f} ({low:.0f}-{high:.0f}) | {mid['p99']:.0f} "
              f"| {rs[0]['bytes'] / 1024:.0f} | {'+'.join(str(r['n']) for r in rs)} | {verdict}{f' ({why})' if verdict == 'missed' else ''} |")  # fmt: skip
    for f in files:
        if f["phase"] != "sweep":
            cs = f["cases"].values()
            print(f"\nload {f['tiers']}, {f['sessions']} sessions, {f['duration_s']:.0f} s: {sum(c['n'] for c in cs)} requests, "
                  f"{sum(c['bad'] for c in cs)} failed, {sum(c['hidden'] for c in cs)} hid a database error; {f['server']}")  # fmt: skip
            for k, v in f.get("probe", {}).items():
                print(
                    f"  meanwhile {k}: {v['n']} asked, p50 {v['p50']:.0f}, p95 {v['p95']:.0f}, max {v['max']:.0f} ms, {v['bad']} failed"
                )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", default=None, help=f"scratch database (default {DEFAULT_DB})")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("seed")
    s.add_argument("--tiers", required=True)
    s.add_argument("--max-gb", type=float, default=OWNER_MAX_GB)
    s.add_argument("--seed", type=int, default=20261226)
    s.add_argument("--dry-run", action="store_true")
    v = sub.add_parser("serve")
    v.add_argument("--port", type=int, default=8041)
    r = sub.add_parser("run")
    r.add_argument("--base-url", default="http://127.0.0.1:8041")
    r.add_argument(
        "--tiers", required=True, help="what the database was seeded with (a label for the report)"
    )
    r.add_argument("--phase", choices=("sweep", "load"), default="sweep")
    r.add_argument("--requests", type=int, default=50)
    r.add_argument("--warm-up", type=int, default=20)
    r.add_argument(
        "--case-seconds",
        type=float,
        default=45.0,
        help="sweep: time limit per request type (at least 3 asked)",
    )
    r.add_argument("--sessions", type=int, default=1)
    r.add_argument("--duration", type=float, default=300.0)
    r.add_argument("--only", default=None, help="only requests whose name contains this")
    r.add_argument("--server-pid", type=int, default=None)
    r.add_argument("--out", default=None)
    e = sub.add_parser("plans")
    e.add_argument("--out", default=None)
    m = sub.add_parser("report")
    m.add_argument("files", nargs="+")
    a = ap.parse_args()
    name = scratch_name(a.db)
    if a.cmd == "seed":
        seed(name, parse_tiers(a.tiers), a.max_gb, a.seed, a.dry_run)
    elif a.cmd == "serve":
        assert_local_url(f"http://127.0.0.1:{a.port}")
        pin(os.environ, name)
        import uvicorn

        from swing_trade_ml.main import app

        print(f"serving on 127.0.0.1:{a.port}, pid {os.getpid()}, {name}, paper mode", flush=True)
        uvicorn.run(app, host="127.0.0.1", port=a.port, log_level="warning")
    elif a.cmd == "run":
        parse_tiers(a.tiers)
        return asyncio.run(run(a, name))
    elif a.cmd == "plans":
        plans(name, a.out)
    else:
        report(a.files)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
