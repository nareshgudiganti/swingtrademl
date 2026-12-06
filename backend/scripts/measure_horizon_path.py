"""#697: time and memory of the switched-on multi-horizon path, on SYNTHETIC stocks, candles and models.

Stages (the same functions production would call with BRAIN_MULTI_HORIZON on):

  L2 scores      brain/horizon_scores.score through DatedReader.horizon_scores, one model at a time
  L4 rebuild     brain/horizon_memory.rebuild_from_reader (the nightly rebuild of per-horizon cases)
  L4 attach      brain/horizon_memory.attach (recall + stock profile for every stock; L2's attach is
                 switched off for this stage so it is not counted twice)
  L3 grading     brain/horizon_outcomes.grade_pending over synthetic per-horizon records

Reported per stage: wall time, peak Python memory (tracemalloc), process RSS before / after / peak (sampled
every 20 ms), and, for L2, per model: file size, RSS before load, after load, after release (clear_cache +
gc.collect) and the share of the load that came back.

CAVEATS, printed with the numbers: models, candles and records are synthetic. Model size is a stand-in
(a random forest padded to --model-mb); a real LightGBM / gradient boosting file loads and scores
differently. The universe is as large as you ask for, not production's. tracemalloc sees Python and numpy
allocations, not all native ones; RSS is the number to trust. RSS freed by Python is often not returned to
the operating system, so "released" can read low on a healthy process. One machine, one run: no statistics.

Safety: refuses to run unless DATABASE_URL is set, local, and names a database ending in "_test" (no .env
is read, no URL is printed). It creates the tables it needs if missing, writes only rows it names ZSYN*
(and its own model files in a temporary folder) and deletes them at the end (--keep to inspect).

Usage (from backend/, with Docker Postgres up):

    DATABASE_URL=postgresql+psycopg://USER:PASS@localhost:5433/swing_trade_ml_horizon_test \\
        python scripts/measure_horizon_path.py --stocks 200 --days 600 --models-per-horizon 4 --model-mb 5

Options: --stocks N (universe), --days N (trading sessions of candles), --models-per-horizon N (the stocks are
split between them), --model-mb X (file size each), --runs N (synthetic nightly runs graded in L3),
--no-tracemalloc (time and RSS only; faster), --json PATH, --keep.
"""

from __future__ import annotations

import argparse
import gc
import io
import json
import os
import sys
import tempfile
import threading
import time
import tracemalloc
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

# The guard imports nothing from the app, so it runs before any setting is read.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from swing_trade_ml.core.db_guard import assert_local_test_database, assert_no_connection_overrides

PREFIX = "ZSYN"
INDEX_NAMES = ("NIFTY 50", "INDIA VIX")
HORIZONS = (5, 10, 15)


def refuse_unless_test_database() -> str:
    """Exit with a message (never the URL) unless DATABASE_URL is a local database named *_test."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("Refusing to run: set DATABASE_URL to a local database whose name ends in _test.")
    try:
        assert_no_connection_overrides(os.environ)
        assert_local_test_database(url)
    except RuntimeError as refusal:
        raise SystemExit(str(refusal)) from None
    # Paper mode and no outside calls, whatever the shell says.
    os.environ.update(
        TRADING_MODE="paper",
        ALLOW_LIVE_TRADING="false",
        ENABLE_SCHEDULER="false",
        TELEGRAM_ENABLED="false",
        DB_AUTO_MIGRATE="false",
    )
    return url


# --- memory ---------------------------------------------------------------------------------------------


_WIN: dict = {}


def _windows_counters():
    """ctypes structures and function signatures, built once (the sampler thread calls this too)."""
    if not _WIN:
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

        kernel = ctypes.WinDLL("kernel32")
        psapi = ctypes.WinDLL("psapi")
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        _WIN.update(Counters=Counters, kernel=kernel, psapi=psapi)
    return _WIN


def rss_mb() -> float:
    """Resident set size of this process in MB (no third-party package needed)."""
    if sys.platform == "win32":
        import ctypes

        win = _windows_counters()
        counters = win["Counters"]()
        counters.cb = ctypes.sizeof(counters)
        win["psapi"].GetProcessMemoryInfo(
            win["kernel"].GetCurrentProcess(), ctypes.byref(counters), counters.cb
        )
        return counters.WorkingSetSize / 1048576
    with open("/proc/self/statm") as fh:  # Linux: resident pages
        return int(fh.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1048576


class Sampler:
    """Peak RSS while a stage runs, sampled from a thread."""

    def __init__(self, every: float = 0.02) -> None:
        self.every, self.peak, self._stop = every, 0.0, threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.peak = max(self.peak, rss_mb())
            time.sleep(self.every)

    def __enter__(self) -> Sampler:
        self.peak = rss_mb()
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join()
        self.peak = max(self.peak, rss_mb())


def measure(name: str, fn, *, trace: bool) -> dict:
    """Run fn once: wall seconds, RSS before/after/peak, and (optionally) tracemalloc peak."""
    gc.collect()
    before = rss_mb()
    if trace:
        tracemalloc.start()
    started = time.perf_counter()
    with Sampler() as sampler:
        detail = fn()
    wall = time.perf_counter() - started
    traced_peak = None
    if trace:
        traced_peak = tracemalloc.get_traced_memory()[1] / 1048576
        tracemalloc.stop()
    after = rss_mb()
    row = {
        "stage": name,
        "wall_s": round(wall, 2),
        "rss_before_mb": round(before, 1),
        "rss_after_mb": round(after, 1),
        "rss_peak_mb": round(sampler.peak, 1),
        "rss_peak_over_before_mb": round(sampler.peak - before, 1),
        "tracemalloc_peak_mb": None if traced_peak is None else round(traced_peak, 1),
        "detail": detail,
    }
    print(
        f"  {name}: {row['wall_s']} s, RSS {row['rss_before_mb']} -> peak {row['rss_peak_mb']} -> "
        f"{row['rss_after_mb']} MB, tracemalloc peak {row['tracemalloc_peak_mb']} MB, {detail}"
    )
    return row


# --- synthetic world ------------------------------------------------------------------------------------


def sessions(count: int, today: date) -> list[date]:
    from swing_trade_ml.core.market_session import is_trading_day, last_closed_trading_day

    day = last_closed_trading_day(
        datetime.combine(today, datetime.min.time(), tzinfo=UTC) + timedelta(hours=20)
    )
    out: list[date] = []
    while len(out) < count:
        if is_trading_day(day):
            out.append(day)
        day -= timedelta(days=1)
    return out[::-1]


def make_candles(db, count: int, days: list[date]) -> dict[str, int]:
    import numpy as np
    from sqlalchemy import insert

    from swing_trade_ml.core.market_session import IST
    from swing_trade_ml.db.models.market import Candle, Instrument

    rng = np.random.default_rng(697)
    names = [*INDEX_NAMES, *(f"{PREFIX}{i:04d}" for i in range(count))]
    ids: dict[str, int] = {}
    stamps = [datetime.combine(d, datetime.min.time(), tzinfo=IST).astimezone(UTC) for d in days]
    for i, name in enumerate(names):
        inst = Instrument(
            instrument_token=697_500_000 + i,
            tradingsymbol=name,
            name=name,
            exchange="NSE",
            is_active=True,
            is_watchlisted=name.startswith(PREFIX),
        )
        db.add(inst)
        db.flush()
        ids[name] = inst.id
        n = len(days)
        close = (15000 if name == "NIFTY 50" else 15 if name == "INDIA VIX" else 100) * np.exp(
            np.cumsum(rng.normal(0.0004, 0.014 if name != "INDIA VIX" else 0.03, n))
        )
        open_ = close * (1 + rng.normal(0, 0.004, n))
        high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, 0.006, n)))
        low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, 0.006, n)))
        volume = rng.integers(50_000, 900_000, n)
        rows = [
            {
                "instrument_id": inst.id,
                "interval": "day",
                "ts": stamps[k],
                "open": float(open_[k]),
                "high": float(high[k]),
                "low": float(low[k]),
                "close": float(close[k]),
                "volume": int(volume[k]),
            }
            for k in range(n)
        ]
        db.execute(insert(Candle), rows)
    db.commit()
    return ids


def make_models(db, stocks: list[str], per_horizon: int, model_mb: float, folder: Path) -> list[dict]:
    """One ACTIVE model per (horizon, group of stocks), each a joblib file near model_mb."""
    import hashlib

    import joblib
    import numpy as np
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.preprocessing import StandardScaler

    from swing_trade_ml.core.enums import ModelStatus
    from swing_trade_ml.db.models.ml import MLModel
    from swing_trade_ml.ml.features import FEATURE_COLUMNS

    rng = np.random.default_rng(5)
    x = rng.normal(size=(4000, len(FEATURE_COLUMNS)))
    y = rng.integers(0, 2, 4000)
    scaler = StandardScaler().fit(x)

    def size_of(trees: int) -> int:
        est = RandomForestClassifier(n_estimators=trees, random_state=1, n_jobs=1).fit(scaler.transform(x), y)
        buffer = io.BytesIO()
        joblib.dump(est, buffer)
        return buffer.tell()

    per_tree = size_of(5) / 5
    trees = max(1, round(model_mb * 1048576 / per_tree))
    estimator = RandomForestClassifier(n_estimators=trees, random_state=1, n_jobs=1).fit(
        scaler.transform(x), y
    )
    groups = [stocks[i::per_horizon] for i in range(per_horizon)]
    made: list[dict] = []
    for horizon in HORIZONS:
        for g, group in enumerate(groups):
            name = f"{PREFIX.lower()}_h{horizon}_g{g}"
            path = folder / f"{name}_v1.joblib"
            joblib.dump(
                {
                    "feature_names": list(FEATURE_COLUMNS),
                    "scaler": scaler,
                    "estimator": estimator,
                    "model_name": name,
                    "model_version": "v1",
                },
                path,
            )
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            db.add(
                MLModel(
                    name=name,
                    version="v1",
                    algorithm="random_forest",
                    status=ModelStatus.ACTIVE,
                    feature_names=list(FEATURE_COLUMNS),
                    training_symbols=group,
                    artifact_path=str(path),
                    label_kind="barrier",
                    prediction_horizon_days=horizon,
                    target_return_pct=0.06,
                    stop_return_pct=0.035,
                    metrics={"artifact_sha256": digest},
                )
            )
            made.append(
                {
                    "name": name,
                    "horizon": horizon,
                    "stocks": len(group),
                    "file_mb": round(path.stat().st_size / 1048576, 2),
                }
            )
    db.commit()
    return made


def make_records(db, stocks: list[str], days: list[date], runs: int) -> int:
    """Synthetic nightly runs on old sessions (so every horizon has finished), with one decided record per
    stock and horizon."""
    from swing_trade_ml.core.market_session import IST
    from swing_trade_ml.db.models.brain import BrainHorizonDecision, BrainRun

    old = days[-(runs + 20) : -20]
    total = 0
    for k, day in enumerate(old):
        run_id = f"{PREFIX}-run-{k:03d}"
        db.add(
            BrainRun(
                id=run_id,
                kind="nightly",
                book="paper",
                live=True,
                status="done",
                as_of=datetime.combine(day, datetime.min.time(), tzinfo=IST).replace(hour=19),
            )
        )
        db.flush()
        rows = [
            BrainHorizonDecision(
                run_id=run_id,
                symbol=s,
                horizon_days=h,
                prediction_id=f"{run_id}:idea:{s}:{h}d",
                state="decided",
                state_reason="synthetic",
                word="TRADE",
                score=0.7,
                policy_code=f"h{h}-policy-v1",
                target_pct={5: 0.02, 10: 0.06, 15: 0.08}[h],
                stop_pct={5: 0.04, 10: 0.035, 15: 0.04}[h],
                score_source="model",
                model_name="synthetic",
                model_version="v1",
                prediction_horizon_days=h,
            )
            for s in stocks
            for h in HORIZONS
        ]
        db.add_all(rows)
        total += len(rows)
    db.commit()
    return total


def cleanup(db) -> None:
    from sqlalchemy import delete, select

    from swing_trade_ml.db.models.brain import (
        BrainHorizonDecision,
        BrainHorizonExperience,
        BrainHorizonOutcome,
        BrainRun,
    )
    from swing_trade_ml.db.models.market import Candle, Instrument
    from swing_trade_ml.db.models.ml import MLModel

    runs = select(BrainRun.id).where(BrainRun.id.like(f"{PREFIX}-run-%"))
    db.execute(
        delete(BrainHorizonOutcome).where(
            BrainHorizonOutcome.horizon_decision_id.in_(
                select(BrainHorizonDecision.id).where(BrainHorizonDecision.run_id.in_(runs))
            )
        )
    )
    db.execute(delete(BrainHorizonDecision).where(BrainHorizonDecision.run_id.in_(runs)))
    db.execute(delete(BrainRun).where(BrainRun.id.like(f"{PREFIX}-run-%")))
    db.execute(delete(BrainHorizonExperience).where(BrainHorizonExperience.symbol.like(f"{PREFIX}%")))
    ids = select(Instrument.id).where(Instrument.instrument_token.between(697_500_000, 697_599_999))
    db.execute(delete(Candle).where(Candle.instrument_id.in_(ids)))
    db.execute(delete(Instrument).where(Instrument.instrument_token.between(697_500_000, 697_599_999)))
    db.execute(delete(MLModel).where(MLModel.name.like(f"{PREFIX.lower()}_h%")))
    db.commit()


# --- the stages -----------------------------------------------------------------------------------------


def run(args) -> dict:
    refuse_unless_test_database()
    from sqlalchemy import func, select

    from swing_trade_ml.brain import contracts as c
    from swing_trade_ml.brain import horizon_memory, horizon_outcomes, horizon_scores
    from swing_trade_ml.brain.context import BrainContext
    from swing_trade_ml.brain.reader import DatedReader
    from swing_trade_ml.core.config import settings
    from swing_trade_ml.core.market_session import last_closed_trading_day
    from swing_trade_ml.db import models  # noqa: F401 - registers the tables
    from swing_trade_ml.db.base import Base
    from swing_trade_ml.db.models.brain import BrainHorizonExperience, BrainHorizonOutcome
    from swing_trade_ml.db.session import SessionLocal, engine
    from swing_trade_ml.ml import market_context, scoring

    # Belt and braces: the engine the app built must also be a *_test database.
    assert_local_test_database(engine.url.render_as_string(hide_password=False))
    assert settings.TRADING_MODE == "paper"
    Base.metadata.create_all(bind=engine)
    trace = not args.no_tracemalloc
    report: dict = {"args": vars(args), "stages": [], "models": [], "python": sys.version.split()[0]}
    folder = Path(tempfile.mkdtemp(prefix="horizon_models_"))
    db = SessionLocal()
    try:
        cleanup(db)
        days = sessions(args.days + args.runs + 25, datetime.now(UTC).date())[-(args.days) :]
        started = time.perf_counter()
        make_candles(db, args.stocks, days)
        stocks = [f"{PREFIX}{i:04d}" for i in range(args.stocks)]
        report["models"] = make_models(db, stocks, args.models_per_horizon, args.model_mb, folder)
        records = make_records(db, stocks, days, args.runs)
        report["setup_s"] = round(time.perf_counter() - started, 1)
        report["candles"] = args.stocks * len(days)
        report["records"] = records
        print(
            f"setup {report['setup_s']} s: {args.stocks} stocks x {len(days)} sessions = "
            f"{report['candles']} candles, "
            f"{len(report['models'])} model files of ~{report['models'][0]['file_mb']} MB, {records} records"
        )
        as_of = datetime.now(UTC)

        # L2 per-model hooks: wrap, never edit, the scoring module.
        events: list[dict] = []
        real_get, real_clear = scoring._get_bundle, scoring.clear_cache
        loaded: dict[int, dict] = {}

        def get_bundle(model):
            first = (model.id, model.artifact_path or "") not in scoring._bundle_cache
            before = rss_mb()
            bundle = real_get(model)
            if first:
                loaded[model.id] = {
                    "model": model.name,
                    "file_mb": round(Path(model.artifact_path).stat().st_size / 1048576, 2),
                    "rss_before_load_mb": round(before, 1),
                    "rss_after_load_mb": round(rss_mb(), 1),
                }
            return bundle

        def clear_cache():
            used = rss_mb()  # the model, its stocks' candles and features are all still alive here
            real_clear()
            gc.collect()
            now = rss_mb()
            for entry in loaded.values():
                if "rss_after_release_mb" not in entry:
                    entry["rss_before_release_mb"] = round(used, 1)
                    entry["rss_after_release_mb"] = round(now, 1)
                    events.append(entry)

        scoring._get_bundle, scoring.clear_cache = get_bundle, clear_cache
        results = {}

        def l2():
            market_context.clear_cache()
            reader = DatedReader(db, as_of=as_of, live=True)
            out = reader.horizon_scores(tuple(stocks))
            results["scores"] = len(out)
            return f"{len(out)} scores for {len(stocks)} stocks x 3 horizons"

        print("stages:")
        report["stages"].append(measure("L2 scores", l2, trace=trace))
        scoring._get_bundle, scoring.clear_cache = real_get, real_clear
        for e in events:
            grown = e["rss_before_release_mb"] - e["rss_before_load_mb"]  # growth while this model was live
            back = e["rss_before_release_mb"] - e["rss_after_release_mb"]
            e["grown_mb"], e["released_mb"] = round(grown, 1), round(back, 1)
            e["released_share"] = None if grown <= 0 else round(back / grown, 2)
        report["per_model_release"] = events

        def l4_rebuild():
            market_context.clear_cache()
            reader = DatedReader(db, as_of=as_of, live=True)
            count = horizon_memory.rebuild_from_reader(db, reader)
            db.commit()
            return f"{count} cases written"

        report["stages"].append(measure("L4 rebuild", l4_rebuild, trace=trace))

        def l4_attach():
            reader = DatedReader(db, as_of=as_of, live=True)
            request = c.RunRequest(
                run_id=f"{PREFIX}-attach",
                kind="nightly",
                as_of=as_of,
                universe=tuple(stocks),
                live=True,
                multi_horizon=True,
            )
            ctx = BrainContext(request=request, reader=reader, holdings=())
            ctx.trace.append(c.TraceEvent(step="remember", module_id="M05", status="used"))
            ctx.trace.append(c.TraceEvent(step="understand", module_id="M12", status="used"))
            real_scores = horizon_scores.attach
            horizon_scores.attach = lambda _ctx: None  # L2 is its own stage above
            try:
                horizon_memory.attach(ctx)
            finally:
                horizon_scores.attach = real_scores
            return f"{len(ctx.horizon_recalls)} recalls, {len(ctx.horizon_profiles)} profiles"

        report["stages"].append(measure("L4 attach", l4_attach, trace=trace))

        def l3():
            written = horizon_outcomes.grade_pending(db, last_closed_trading_day(as_of))
            db.commit()
            return f"{written} of {records} records graded"

        report["stages"].append(measure("L3 grading", l3, trace=trace))
        report["rows_after"] = {
            "experience": db.execute(select(func.count()).select_from(BrainHorizonExperience)).scalar_one(),
            "outcomes": db.execute(select(func.count()).select_from(BrainHorizonOutcome)).scalar_one(),
        }
    finally:
        shutil_rmtree(folder)
        if not args.keep:
            try:
                db.rollback()
                cleanup(db)
            finally:
                db.close()
        else:
            db.close()
    return report


def shutil_rmtree(path: Path) -> None:
    import shutil

    shutil.rmtree(path, ignore_errors=True)


CAVEAT = (
    "SYNTHETIC: random-walk candles, random-forest model files padded to the requested size, "
    "invented records. "
    "Real model types, real feature values and the real universe will differ. One run on one machine."
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--stocks", type=int, default=200)
    parser.add_argument("--days", type=int, default=600)
    parser.add_argument("--models-per-horizon", type=int, default=4)
    parser.add_argument("--model-mb", type=float, default=5.0)
    parser.add_argument("--runs", type=int, default=20)
    parser.add_argument("--no-tracemalloc", action="store_true")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args(argv)
    refuse_unless_test_database()  # first thing, before any app import
    report = run(args)
    print("\nper-model memory release (RSS, MB):")
    for e in report["per_model_release"]:
        print(
            f"  {e['model']}: file {e['file_mb']} MB, RSS {e['rss_before_load_mb']} -> "
            f"loaded {e['rss_after_load_mb']} -> "
            f"before release {e['rss_before_release_mb']} -> after release {e['rss_after_release_mb']}; "
            f"grew {e['grown_mb']}, released {e['released_mb']} (share {e['released_share']})"
        )
    print(f"\n{CAVEAT}")
    if args.json:
        args.json.write_text(json.dumps({**report, "caveat": CAVEAT}, indent=1, default=str), "utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
