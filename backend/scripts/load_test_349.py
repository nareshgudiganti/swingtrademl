"""#349: load test with 100 concurrent synthetic users. LOCAL ONLY. Nothing here touches production.

    cd backend
    # 1. one-time: create the scratch database  swing_trade_ml_dev349_test  on the local Postgres, then
    PYTHONPATH=src python scripts/load_test_349.py seed
    # 2. start the API on a dev port (its own process; writes only to the scratch database)
    PYTHONPATH=src python scripts/load_test_349.py serve --port 8013
    # 3. run the load (another terminal)
    PYTHONPATH=src python scripts/load_test_349.py run --base-url http://127.0.0.1:8013 --server-pid <pid>

SAFETY (each is checked, and the script refuses to run otherwise)
  * The base URL must be http on localhost / 127.0.0.1 / ::1, and never the owner's dev ports (8000, 5173).
  * The database is the scratch `swing_trade_ml_dev349_test`, or LT349_DB=swing_trade_ml_<name>_test (the
    test-database guard also demands a local host, a name ending in _test and no URL options). Credentials
    are blanked; no .env value is used.
  * TRADING_MODE is forced to paper. Before any load, GET /api/v1/status must say trading_mode == "paper"
    and live_trading_enabled == false. There is no order route in the mix.
  * Users, stocks and prices are fictional (lt349-*, LT349*).

TRAFFIC (defaults; flags change them)
  Users:      100 = 1 owner, 79 members (plan "pro"), 20 testers (no private beginner screens).
  Ramp:       users start evenly over 20 s, each then loops until the duration ends.
  Duration:   120 s total per user (including the ramp).
  Think time: 0.5 to 2.0 s between a user's requests (uniform).
  Mix (weights):  Today 25 | Discover 20 | Stock page 25 | Watchlist 15 (read 11, add/remove 4) |
                  Portfolio 10 | Reports 5.
  Writes:     only watchlist add and remove, each user on its own fictional list (paper-safe, no orders).

ISOLATION (V2-M08-T04): every user's watchlist rows carry a buy price only they have. Any /me/ answer that
  carries another user's number is printed as a LEAK and the run exits 1.

TARGETS (what "good" means for 100 users on one dev laptop process; the numbers are recorded, not enforced)
  p95 latency  < 1.0 s      p99 latency < 2.5 s      errors (non-expected status or timeout) < 1 %
  no 5xx at all             server memory steady (no steady climb)

Results go to the screen and to docs/design/349-load-test.md (hand-written from this output).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import re
import subprocess
import sys
import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "src"))
sys.path.insert(0, str(BACKEND / "tests"))

DEFAULT_DB = "swing_trade_ml_dev349_test"


def scratch_db_name(name: str | None) -> str:
    """The scratch database: the default, or LT349_DB for a fresh one after the tables have changed."""
    name = name or DEFAULT_DB
    if not re.fullmatch(r"swing_trade_ml_[a-z0-9]+_test", name):
        raise SystemExit(f"refusing: {name!r} is not a scratch database name (swing_trade_ml_<name>_test)")
    return name


SCRATCH_DB = scratch_db_name(os.environ.get("LT349_DB"))
# 127.0.0.1, not "localhost": on Windows with Docker a new connection through that name sometimes hangs for
# 30 s (seen without the app too), which would be counted as the app being slow.
DB_URL = f"postgresql+psycopg://swingtrade:swingtrade_local_pw@127.0.0.1:5433/{SCRATCH_DB}"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
REFUSED_PORTS = {8000, 5173}  # the owner's everyday dev stack
PREFIX = "lt349"
N_STOCKS = 40
N_OWNER, N_MEMBERS, N_TESTERS = 1, 79, 20
# Each user's seeded watchlist rows carry a buy price no other user has. Seeing someone else's is a leak.
MARKER_BASE = 7_000_000
_MARKER = re.compile(r"(?<![\d.])7\d{6}(?!\d)")


def marker_of(user_id: int) -> int:
    return MARKER_BASE + user_id


def markers_in(text: str) -> set[int]:
    return {int(m) for m in _MARKER.findall(text)}


def pin_environment() -> None:
    """Safe settings and the scratch database, before any app module is imported."""
    os.environ["DATABASE_URL"] = DB_URL
    import _env_safety

    _env_safety.pin_safe_environment(os.environ)
    if os.environ.get("TRADING_MODE") != "paper":
        raise SystemExit("refusing: TRADING_MODE is not paper")


def assert_local_url(base_url: str) -> str:
    u = urlparse(base_url)
    if u.scheme != "http" or (u.hostname or "") not in LOCAL_HOSTS:
        raise SystemExit(f"refusing: {base_url!r} is not an http URL on localhost / 127.0.0.1 / ::1")
    if (u.port or 80) in REFUSED_PORTS:
        raise SystemExit(f"refusing: port {u.port} is the owner's dev stack; use a dev port such as 8013")
    return f"http://{u.hostname if u.hostname != '::1' else '[::1]'}:{u.port or 80}"


# ----------------------------------------------------------------------------------------------- seed


def seed() -> None:
    pin_environment()
    from swing_trade_ml.db import models  # noqa: F401
    from swing_trade_ml.db.base import Base
    from swing_trade_ml.db.models.market import Candle, Instrument
    from swing_trade_ml.db.models.session import User
    from swing_trade_ml.db.models.trading import Signal, Strategy
    from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem
    from swing_trade_ml.db.session import SessionLocal, engine
    from swing_trade_ml.services.identity import writer

    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        if db.query(User).filter(User.username.like(f"{PREFIX}-%")).count():
            print("already seeded")
            return
        rng = random.Random(349)
        today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        insts = []
        for i in range(N_STOCKS):
            inst = Instrument(
                instrument_token=349_000 + i,
                tradingsymbol=f"LT349{i:02d}",
                name=f"Load Test Company {i:02d}",
                exchange="NSE",
                segment="NSE",
                instrument_type="EQ",
                is_watchlisted=True,
                is_active=True,
            )
            db.add(inst)
            insts.append(inst)
        db.flush()
        for inst in insts:
            writer.ensure_for_instrument(db, inst)  # every stock can be looked up from the start
        for inst in insts:
            px = rng.uniform(80, 2500)
            for d in range(260, 0, -1):
                px *= 1 + rng.uniform(-0.02, 0.02)
                ts = today - timedelta(days=d)
                if ts.weekday() >= 5:
                    continue
                db.add(
                    Candle(
                        instrument_id=inst.id,
                        interval="day",
                        ts=ts,
                        open=px,
                        high=px * 1.01,
                        low=px * 0.99,
                        close=px,
                        volume=rng.randint(10_000, 900_000),
                    )
                )
        strat = Strategy(name="lt349-strategy", strategy_type="ml_swing", is_active=True, mode="paper")
        db.add(strat)
        db.flush()
        for inst in insts[:12]:
            db.add(
                Signal(
                    strategy_id=strat.id,
                    instrument_id=inst.id,
                    signal_type="BUY",
                    mode="paper",
                    price=100.0,
                    confidence=round(rng.uniform(0.55, 0.9), 2),
                    reason="Fictional load-test signal.",
                    generated_at=datetime.now(UTC),
                )
            )
        specs = (
            [(f"{PREFIX}-owner", "owner", "pro")]
            + [(f"{PREFIX}-m{i:03d}", "member", "pro") for i in range(N_MEMBERS)]
            + [(f"{PREFIX}-t{i:02d}", "tester", "free") for i in range(N_TESTERS)]
        )
        for name, role, plan in specs:
            user = User(username=name, hashed_password="x", is_active=True, role=role, plan=plan)
            db.add(user)
            db.flush()
            for inst in rng.sample(insts, 5):
                db.add(
                    UserWatchlistItem(
                        user_id=user.id,
                        symbol=inst.tradingsymbol,
                        added_at=datetime.now(UTC),
                        buy_price=marker_of(user.id),
                    )
                )
        db.commit()
        print(f"seeded {len(specs)} users, {len(insts)} stocks, candles, 12 signals")


# ----------------------------------------------------------------------------------------------- serve


def serve(port: int) -> None:
    assert_local_url(f"http://127.0.0.1:{port}")
    pin_environment()
    import uvicorn

    from swing_trade_ml.main import app

    print(f"serving on 127.0.0.1:{port}, pid {os.getpid()}, scratch database, paper mode", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


# ----------------------------------------------------------------------------------------------- run

# group -> (weight, [ (method, path template, expected statuses) ]) . {sym} is one of the user's stocks.
READS = {
    "today": (
        25,
        [
            "/api/v1/brain/runs/latest",
            "/api/v1/signals/top-picks",
            "/api/v1/market/session",
            "/api/v1/market-data/regime",
            "/api/v1/status",
        ],
    ),
    "discover": (
        20,
        [
            "/api/v1/signals/picks",
            "/api/v1/signals/buy-list",
            "/api/v1/market-data/sectors",
            "/api/v1/beginner/insights",
            "/api/v1/beginner/events",
        ],
    ),
    "stock": (
        25,
        [
            "/api/v1/beginner/stock/{sym}",
            "/api/v1/market-data/candles/{sym}",
            "/api/v1/market-data/quote/{sym}",
            "/api/v1/ml/stock-intelligence/resolve/{sym}",
        ],
    ),
    "watchlist": (
        11,
        ["/api/v1/me/watchlist", "/api/v1/me/watchlist/digest", "/api/v1/me/watchlist/tracker"],
    ),
    "portfolio": (
        10,
        [
            "/api/v1/portfolio/summary",
            "/api/v1/portfolio/positions",
            "/api/v1/portfolio/equity-curve",
            "/api/v1/portfolio/trades",
        ],
    ),
    "reports": (
        5,
        ["/api/v1/research/weekly-report", "/api/v1/beginner/evidence", "/api/v1/ml/predictions/accuracy"],
    ),
}
WRITE_WEIGHT = 4  # watchlist add or remove
# 403 is the correct answer for a role that may not see a screen (testers and the private beginner area).
EXPECTED_DENIED = {"tester": ("/api/v1/beginner/",)}


def pct(values: list[float], q: float) -> float:
    if not values:
        return float("nan")
    s = sorted(values)
    return s[min(len(s) - 1, round(q * (len(s) - 1)))]


class Stats:
    def __init__(self) -> None:
        self.lat: dict[str, list[float]] = defaultdict(list)
        self.status: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
        self.errors: list[tuple[str, str]] = []
        self.count = 0
        self.bad = 0
        self.own_seen = 0  # personal answers that carried the caller's own marker
        self.leaks: list[str] = []  # personal answers that carried someone else's

    def check_isolation(self, name: str, own: int, path: str, text: str) -> None:
        seen = markers_in(text)
        self.own_seen += own in seen
        if seen - {own}:
            self.leaks.append(f"{name} {path} showed {sorted(seen - {own})[:3]}")

    def record(self, group: str, path: str, ms: float, status: int, ok: bool, note: str = "") -> None:
        self.lat[group].append(ms)
        self.lat["ALL"].append(ms)
        self.status[group][status] += 1
        self.count += 1
        if not ok:
            self.bad += 1
            if len(self.errors) < 15:
                self.errors.append((f"{status} {path}", note))


async def one_user(
    client,
    name: str,
    role: str,
    token: str,
    stocks: list[str],
    pool: dict[str, list[str]],
    stats: Stats,
    start_at: float,
    stop_at: float,
    own: int,
):
    import httpx

    rng = random.Random(name)
    headers = {"Authorization": f"Bearer {token}"}
    await asyncio.sleep(max(0.0, start_at - time.monotonic()))
    mine: list[str] = []  # stocks this user added during the run
    groups = [g for g in READS if pool.get(g)]  # only what this role can actually open
    weights = [READS[g][0] for g in groups] + [WRITE_WEIGHT]
    while time.monotonic() < stop_at:
        pick = rng.choices([*groups, "write"], weights=weights)[0]
        if pick == "write":
            if mine and rng.random() < 0.5:
                sym = mine.pop()
                method, path, body = "DELETE", f"/api/v1/me/watchlist/{sym}", None
            else:
                sym = rng.choice(stocks)
                method, path, body = "POST", "/api/v1/me/watchlist", {"symbol": sym}
                mine.append(sym)
            group = "watchlist-write"
        else:
            group = pick
            method, body = "GET", None
            path = rng.choice(pool[pick]).format(sym=rng.choice(stocks))
        t0 = time.perf_counter()
        status, note = 0, ""
        try:
            r = await client.request(method, path, json=body, headers=headers)
            status = r.status_code
            if path.startswith("/api/v1/me/"):
                stats.check_isolation(name, own, path, r.text)
        except httpx.HTTPError as exc:
            note = type(exc).__name__
        ms = (time.perf_counter() - t0) * 1000
        denied_ok = status == 403 and any(path.startswith(p) for p in EXPECTED_DENIED.get(role, ()))
        write_ok = group == "watchlist-write" and status in (
            200,
            201,
            404,
            409,
        )  # already there / not there / full
        stats.record(
            group, path.split("?")[0], ms, status, 200 <= status < 300 or denied_ok or write_ok, note
        )
        await asyncio.sleep(rng.uniform(0.5, 2.0))


async def probe_pools(client, rows, tokens: dict[str, str], sym: str):
    """Ask every read once per role. Keep what answers 200; list the rest (plan-gated or no data yet)."""
    first = {}
    for r in rows:
        first.setdefault(r.role, r.username)
    pools: dict[str, dict[str, list[str]]] = {}
    skipped: dict[str, list[str]] = {}
    for role, uname in first.items():
        headers = {"Authorization": f"Bearer {tokens[uname]}"}
        pools[role], skipped[role] = {}, []
        for group, (_, paths) in READS.items():
            for template in paths:
                res = await client.get(template.format(sym=sym), headers=headers)
                if res.status_code == 200:
                    pools[role].setdefault(group, []).append(template)
                else:
                    skipped[role].append(f"{template.split('/api/v1')[-1]}={res.status_code}")
    return pools, skipped


def sample_process(pid: int) -> tuple[float, float] | None:
    """(cumulative CPU seconds, working set MB) of a Windows process, or None."""
    try:
        out = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f'$p=Get-Process -Id {pid}; "$($p.CPU) $($p.WorkingSet64)"',
            ],
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout.split()
        return float(out[0]), float(out[1]) / 1e6
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def db_connections() -> dict[str, int]:
    """Connections of the scratch database by state (best effort, through the local Postgres container)."""
    try:
        text = subprocess.run(
            [
                "docker",
                "exec",
                "stml-postgres",
                "psql",
                "-U",
                "swingtrade",
                "-d",
                SCRATCH_DB,
                "-Atc",
                "select coalesce(state,'none'), count(*) from pg_stat_activity "
                f"where datname='{SCRATCH_DB}' group by 1",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        ).stdout
        return {k: int(v) for k, v in (line.split("|") for line in text.split() if "|" in line)}
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}


async def sampler(pid: int | None, stop_at: float, out: list, conns: list | None = None):
    last = None
    while pid and time.monotonic() < stop_at:
        s = await asyncio.to_thread(sample_process, pid)
        now = time.monotonic()
        if s and last:
            out.append(((s[0] - last[0]) / (now - last[2]) * 100, s[1]))
        if s:
            last = (s[0], s[1], now)
        if conns is not None:
            conns.append(await asyncio.to_thread(db_connections))
        await asyncio.sleep(3)


def docker_stats() -> str:
    try:
        return subprocess.run(
            [
                "docker",
                "stats",
                "--no-stream",
                "--format",
                "{{.Name}} cpu={{.CPUPerc}} mem={{.MemUsage}}",
                "stml-postgres",
            ],
            capture_output=True,
            text=True,
            timeout=20,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "n/a"


def make_client(base: str, users: int):
    """The one HTTP client of this script. trust_env=False: it sends a synthetic bearer token, so a proxy
    from HTTP_PROXY / ALL_PROXY must never sit between it and localhost."""
    import httpx

    # The server hangs up after 5 s of silence: let go first, or a request sent just then is lost (PERF-07).
    limits = httpx.Limits(
        max_connections=users + 10, max_keepalive_connections=users + 10, keepalive_expiry=2.0
    )
    return httpx.AsyncClient(base_url=base, timeout=30.0, limits=limits, trust_env=False)


async def run(base_url: str, users: int, duration: float, ramp: float, server_pid: int | None) -> int:
    base = assert_local_url(base_url)
    pin_environment()
    from sqlalchemy import select

    from swing_trade_ml.core.security import create_access_token
    from swing_trade_ml.db.models.market import Instrument
    from swing_trade_ml.db.models.session import User
    from swing_trade_ml.db.session import SessionLocal

    with SessionLocal() as db:
        rows = db.execute(
            select(User.id, User.username, User.role).where(User.username.like(f"{PREFIX}-%"))
        ).all()
        stocks = [
            s
            for (s,) in db.execute(
                select(Instrument.tradingsymbol).where(Instrument.tradingsymbol.like("LT349%"))
            )
        ]
    if len(rows) < users or not stocks:
        raise SystemExit("not seeded: run `seed` first")
    rows = sorted(rows, key=lambda r: ({"owner": 0, "member": 1, "tester": 2}[r.role], r.username))[:users]
    tokens = {r.username: create_access_token(r.username, {"uid": r.id, "tv": 0}) for r in rows}

    async with make_client(base, users) as client:
        owner = rows[0]
        st = await client.get("/api/v1/status", headers={"Authorization": f"Bearer {tokens[owner.username]}"})
        body = st.json() if st.status_code == 200 else {}
        if body.get("trading_mode") != "paper" or body.get("live_trading_enabled") is not False:
            raise SystemExit(
                f"refusing: the server is not in paper mode ({st.status_code}, {body.get('trading_mode')})"
            )
        print(f"server check ok: paper, live trading off. {users} users, {duration:.0f}s, ramp {ramp:.0f}s")

        pools, skipped = await probe_pools(client, rows, tokens, stocks[0])
        for role, lines in skipped.items():
            print(f"  {role}: not opened (no access or no data yet): {', '.join(lines) or 'none'}")

        stats = Stats()
        t0 = time.monotonic()
        stop_at = t0 + duration
        proc: list = []
        tasks = [
            asyncio.create_task(
                one_user(
                    client,
                    r.username,
                    r.role,
                    tokens[r.username],
                    stocks,
                    pools[r.role],
                    stats,
                    t0 + ramp * i / users,
                    stop_at,
                    marker_of(r.id),
                )
            )
            for i, r in enumerate(rows)
        ]
        conns: list = []
        tasks.append(asyncio.create_task(sampler(server_pid, stop_at, proc, conns)))
        await asyncio.gather(*tasks)
        elapsed = time.monotonic() - t0
    report(stats, elapsed, proc, users, conns)
    return 1 if stats.leaks else 0


def report(stats: Stats, elapsed: float, proc: list, users: int, conns: list | None = None) -> None:
    print(f"\n{stats.count} requests in {elapsed:.0f}s = {stats.count / elapsed:.1f} req/s")
    print(f"{'group':<17}{'n':>7}{'p50 ms':>9}{'p95 ms':>9}{'p99 ms':>9}{'max ms':>9}   statuses")
    for g in [*sorted(k for k in stats.lat if k != "ALL"), "ALL"]:
        v = stats.lat[g]
        codes = ""
        if g != "ALL":
            codes = " ".join(f"{c}:{n}" for c, n in sorted(stats.status[g].items()))
        print(
            f"{g:<17}{len(v):>7}{pct(v, 0.5):>9.0f}{pct(v, 0.95):>9.0f}"
            f"{pct(v, 0.99):>9.0f}{max(v):>9.0f}   {codes}"
        )
    no_response = sum(n for g in stats.status.values() for c, n in g.items() if c == 0)
    server_errors = sum(n for g in stats.status.values() for c, n in g.items() if c >= 500)
    print(
        f"\nerrors (unexpected status or timeout): {stats.bad} = "
        f"{100 * stats.bad / max(1, stats.count):.2f} %"
        f"; of which 5xx: {server_errors}; no-response: {no_response}"
    )
    for what, note in stats.errors:
        print("   e.g.", what, note)
    if proc:
        cpu = [c for c, _ in proc]
        mem = [m for _, m in proc]
        print(
            f"server process: cpu avg {sum(cpu) / len(cpu):.0f} % (max {max(cpu):.0f} %, one core = 100 %), "
            f"memory {mem[0]:.0f} -> {mem[-1]:.0f} MB (max {max(mem):.0f})"
        )
    if conns:
        total = [sum(c.values()) for c in conns]
        stuck = [c.get("idle in transaction", 0) for c in conns]
        print(
            f"database connections (sampled ~3 s): peak {max(total)}, peak idle-in-transaction {max(stuck)}"
        )
    print("postgres container:", docker_stats())
    print(
        f"isolation: {stats.own_seen} personal answers carried the caller's own marker, "
        f"{len(stats.leaks)} carried someone else's"
    )
    for leak in stats.leaks[:10]:
        print("   LEAK", leak)
    p95, p99 = pct(stats.lat["ALL"], 0.95), pct(stats.lat["ALL"], 0.99)
    err = 100 * stats.bad / max(1, stats.count)
    print(
        f"\ntargets: p95<1000ms {'MET' if p95 < 1000 else 'MISSED'} "
        f"| p99<2500ms {'MET' if p99 < 2500 else 'MISSED'} "
        f"| errors<1% {'MET' if err < 1 else 'MISSED'} | 5xx==0 {'MET' if server_errors == 0 else 'MISSED'}"
    )
    _ = json  # (kept for ad-hoc dumps)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("seed")
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=8013)
    r = sub.add_parser("run")
    r.add_argument("--base-url", default="http://127.0.0.1:8013")
    r.add_argument("--users", type=int, default=100)
    r.add_argument("--duration", type=float, default=120.0)
    r.add_argument("--ramp", type=float, default=20.0)
    r.add_argument("--server-pid", type=int, default=None)
    a = ap.parse_args()
    if a.cmd == "seed":
        seed()
    elif a.cmd == "serve":
        serve(a.port)
    else:
        return asyncio.run(run(a.base_url, a.users, a.duration, a.ramp, a.server_pid))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
