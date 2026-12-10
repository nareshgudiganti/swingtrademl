# ruff: noqa: E501  (plain-English notes)
"""E-b: a local end-to-end replay of the daily paper observation on ISOLATED SYNTHETIC data.

PURPOSE. Measure what the evening job costs (time, peak memory), whether every day completes, and whether the
software's own invariants hold. It says NOTHING about whether any strategy makes money: every price, score and
instrument here is invented from a fixed random seed, so no performance figure is ever printed or claimed.

SAFETY. Nothing here can touch production or a real database:
  * the database must be local Postgres and named exactly `swing_trade_ml_dev_eb_test` (checked before anything is
    written; the script refuses otherwise), and it is rebuilt from scratch on `--reset`;
  * instruments are fictional (SYN001..., tokens 9,200,001...); no `.env` value is read for the database;
  * PAPER_FORWARD_ENABLED is never touched: this calls `simulation.forward` directly and registers no job;
  * no broker, no order, no network.

    cd backend
    DATABASE_URL=postgresql+psycopg://<user>:<pw>@localhost:5433/swing_trade_ml_dev_eb_test \\
      PYTHONPATH=src python scripts/analysis/forward_replay_synthetic.py --reset --stocks 60 --sessions 10 [--stub-brain]

`--stub-brain` replaces the Brain step by an empty answer (so it times everything EXCEPT the Brain); without it the
real M00-M17 Brain runs on each Brain-filtered portfolio every session, which is what the server would do.
"""

from __future__ import annotations

import argparse
import os
import random
import sys
import time
import tracemalloc
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "backend" / "src"))

REQUIRED_DB = "swing_trade_ml_dev_eb_test"
IST = ZoneInfo("Asia/Kolkata")
TOKEN0 = 9_200_001
RUN_KEY = "synthetic-eb"
SEED = 337


def _guard() -> str:
    url = os.environ.get("DATABASE_URL", "")
    host_ok = "@localhost:" in url or "@127.0.0.1:" in url
    if not url.startswith("postgresql") or not host_ok or url.rsplit("/", 1)[-1].split("?")[0] != REQUIRED_DB:
        sys.exit(f"refused: DATABASE_URL must be local Postgres and the database must be named {REQUIRED_DB}")
    return url


def _rss_mb() -> float:
    """This process's PEAK memory so far, in MB (Windows: peak working set; elsewhere: ru_maxrss). NaN if unreadable."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class Counters(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = Counters()
            counters.cb = ctypes.sizeof(Counters)
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.GetCurrentProcess.restype = wintypes.HANDLE
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
            if not psapi.GetProcessMemoryInfo(
                kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb
            ):
                return float("nan")
            return counters.PeakWorkingSetSize / 1e6
        import resource

        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    except Exception:  # noqa: BLE001
        return float("nan")


def _walk(rng: random.Random, start: float, n: int, drift: float, vol: float) -> list[float]:
    out, price = [], start
    for _ in range(n):
        price *= max(0.5, 1 + rng.gauss(drift, vol))
        out.append(price)
    return out


def seed(db, stocks: int, history: int, sessions: int, start: date):
    """Fictional instruments, candles, a model and its stored scores. Returns (instrument ids, security ids, last session)."""
    from sqlalchemy import select

    from swing_trade_ml.core.config import settings
    from swing_trade_ml.core.market_session import is_trading_day, next_trading_day, previous_trading_day
    from swing_trade_ml.db.models import Candle, Instrument, MLModel, Prediction
    from swing_trade_ml.ml.sector_map import SECTOR_INDEX_MAP
    from swing_trade_ml.services.identity import writer

    rng = random.Random(SEED)
    days: list[date] = []
    d = start
    for _ in range(sessions + 5):  # a few spare sessions after the window
        days.append(d)
        d = next_trading_day(d)
    before: list[date] = []
    d = start
    for _ in range(history):
        d = previous_trading_day(d)
        before.append(d)
    before.reverse()
    calendar = before + days

    def add_series(instrument: Instrument, closes: list[float]) -> None:
        for day, close in zip(calendar, closes, strict=True):
            span = close * rng.uniform(0.004, 0.02)
            db.add(
                Candle(
                    instrument_id=instrument.id,
                    interval="day",
                    ts=datetime.combine(day, datetime.min.time(), tzinfo=IST),
                    open=close * (1 + rng.uniform(-0.004, 0.004)),
                    high=close + span / 2,
                    low=close - span / 2,
                    close=close,
                    volume=int(rng.uniform(2e5, 5e6)),
                )
            )

    def make(symbol: str, token: int, kind: str, name: str | None = None) -> Instrument:
        inst = Instrument(
            instrument_token=token,
            tradingsymbol=symbol,
            name=name or f"{symbol} Ltd",
            exchange="NSE",
            segment="NSE" if kind == "EQ" else "INDICES",
            instrument_type=kind,
            is_watchlisted=kind == "EQ",
            is_active=True,
        )
        db.add(inst)
        db.flush()
        return inst

    n = len(calendar)
    context = [settings.BENCHMARK_INDEX_SYMBOL, "INDIA VIX", *sorted(set(SECTOR_INDEX_MAP.values()))]
    for i, symbol in enumerate(context):
        inst = make(symbol, TOKEN0 + 5_000 + i, "INDEX", name=symbol)
        base = 15.0 if symbol == "INDIA VIX" else 20_000.0
        vol = 0.03 if symbol == "INDIA VIX" else 0.008
        add_series(inst, _walk(rng, base, n, 0.0002 if symbol != "INDIA VIX" else 0.0, vol))

    instruments: list[Instrument] = []
    for i in range(stocks):
        inst = make(f"SYN{i + 1:03d}", TOKEN0 + i, "EQ")
        add_series(inst, _walk(rng, rng.uniform(80, 2500), n, 0.0003, 0.016))
        instruments.append(inst)
    db.flush()

    security_ids = [writer.ensure_for_instrument(db, inst) for inst in instruments]
    for inst, sid in zip(instruments, security_ids, strict=True):
        inst.security_id = sid

    train_end = datetime.combine(before[0], datetime.min.time(), tzinfo=IST)
    model = MLModel(
        name="syn_swing",
        version="v1",
        algorithm="synthetic",
        status="active",  # not ModelStatus.ACTIVE: the scratch model is found by name, never served
        # no model_role: the replay only records it, and the activation guard (#328) allows no "prod" write here
        train_start=train_end - timedelta(days=700),
        train_end=train_end,
        prediction_horizon_days=5,
        target_return_pct=0.02,
        feature_names=[],
        hyperparameters={},
        training_symbols=[],
    )
    db.add(model)
    db.flush()
    for inst in instruments:
        for day in calendar[history - 12 :]:  # the sessions before the start (eligibility) and the window
            if not is_trading_day(day):
                continue
            prob = rng.uniform(0.15, 0.6)
            db.add(
                Prediction(
                    model_id=model.id,
                    instrument_id=inst.id,
                    ts=datetime.combine(day, datetime.min.time().replace(hour=15, minute=45), tzinfo=IST),
                    predicted_class=int(prob > 0.4),
                    probability=prob,
                    price_at_prediction=100.0,
                    features={},
                    label_kind="barrier",
                )
            )
    db.flush()
    # `select` is imported for clarity of intent: nothing else is read here
    _ = select
    return [i.id for i in instruments], security_ids, days[sessions - 1], days[:sessions]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument(
        "--reset", action="store_true", help="drop and rebuild every table of the scratch database"
    )
    ap.add_argument("--stocks", type=int, default=60)
    ap.add_argument("--sessions", type=int, default=10)
    ap.add_argument("--history", type=int, default=320, help="sessions of price history before the first day")
    ap.add_argument("--start", default="2026-06-01")
    ap.add_argument("--stub-brain", action="store_true", help="time everything except the Brain")
    args = ap.parse_args()
    _guard()

    from swing_trade_ml.core.market_session import is_trading_day, next_trading_day
    from swing_trade_ml.db import models  # noqa: F401 - registers the mappers
    from swing_trade_ml.db.base import Base
    from swing_trade_ml.db.session import SessionLocal, engine
    from swing_trade_ml.simulation import brain_group as bg
    from swing_trade_ml.simulation import forward

    if engine.url.database != REQUIRED_DB:
        sys.exit("refused: the engine is not the scratch database")
    if args.reset:
        Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)

    start = date.fromisoformat(args.start)
    while not is_trading_day(start):
        start = next_trading_day(start)

    t0 = time.perf_counter()
    with SessionLocal() as db:
        _instrument_ids, security_ids, _last, sessions = seed(
            db, args.stocks, args.history, args.sessions, start
        )
        db.commit()
    seed_s = time.perf_counter() - t0
    print(
        f"seeded {args.stocks} fictional stocks + context series, {args.history} history sessions, {args.sessions} window sessions in {seed_s:.1f}s"
    )

    if args.stub_brain:
        forward._run_brain = lambda db, session, stepper, scores, symbols, info, context: bg.BrainDay(
            session=session, banner="NORMAL"
        )

    with SessionLocal() as db:
        forward.start(db, run_key=RUN_KEY, model="syn_swing@v1", universe=security_ids, start_session=start)
        db.commit()

    tracemalloc.start()
    print(f"peak memory before the first day: {_rss_mb():.0f} MB (process peak working set)")
    print(f"{'session':<12}{'status':<12}{'seconds':>9}  note")
    day_seconds: list[float] = []
    statuses: list[str] = []
    for session in (s.isoformat() for s in sessions):
        now = datetime.combine(date.fromisoformat(session), datetime.min.time().replace(hour=23), tzinfo=IST)
        began = time.perf_counter()
        with SessionLocal() as db:
            try:
                result = forward.process_day(db, RUN_KEY, session, now=now)
                db.commit()
                status, note = result.status, ", ".join(result.failed_checks) or (result.reason or "")
            except Exception as exc:  # noqa: BLE001 - the replay reports it, it does not hide it
                db.rollback()
                status, note = "ERROR", repr(exc)[:200]
        took = time.perf_counter() - began
        day_seconds.append(took)
        statuses.append(status)
        print(f"{session:<12}{status:<12}{took:>9.1f}  {note}")
    _current, py_peak = tracemalloc.get_traced_memory()

    from sqlalchemy import func, select

    from swing_trade_ml.db.models import SimCheck, SimDecision, SimFill, SimJobDay

    with SessionLocal() as db:
        checks = db.execute(
            select(SimCheck.name, SimCheck.passed, func.count()).group_by(
                SimCheck.name, SimCheck.passed
            )
        ).all()
        failed = sorted({(name) for name, passed, _n in checks if not passed})
        counts = {
            m.__tablename__: db.scalar(select(func.count()).select_from(m))
            for m in (SimJobDay, SimDecision, SimFill, SimCheck)
        }

    print("\n--- COMPLETENESS (did every day finish?) ---")
    print(
        f"days complete: {statuses.count('complete')} of {len(statuses)}; other: {[s for s in statuses if s != 'complete']}"
    )
    print("--- SOFTWARE CORRECTNESS (the program's own checks; a loss is never a failed check) ---")
    print(f"distinct checks that failed on any day: {failed or 'none'}")
    print(f"rows stored: {counts}")
    print("--- COST ---")
    mean = sum(day_seconds) / len(day_seconds)
    print(f"seconds per day: mean {mean:.1f}, max {max(day_seconds):.1f}, total {sum(day_seconds):.1f}")
    print(
        f"process peak working set: {_rss_mb():.0f} MB; Python-allocated peak during the days: {py_peak / 1e6:.0f} MB"
    )
    print("No profit, return or accuracy figure is produced or meant: the data is invented.")
    return 0 if all(s == "complete" for s in statuses) and not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
