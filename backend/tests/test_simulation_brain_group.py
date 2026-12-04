# ruff: noqa: E501  (long plain-English docstrings)
"""#284 G2-G3: the Brain-filtered group runs the real M00-M17 Brain on each simulated portfolio's own ledger.

The pure tests use hand-made accounts. The database tests build the golden-day market
(`test_brain_golden_day._build_market`) and run the real Brain through `brain/pit_replay.py`; they keep to 3 sessions,
1-2 portfolios and a handful of stocks so they stay quick.
"""

from __future__ import annotations

import subprocess
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from swing_trade_ml.simulation import brain_group as bg
from swing_trade_ml.simulation.cohorts import PortfolioSpec
from swing_trade_ml.simulation.identity import Policy
from swing_trade_ml.simulation.ledger import Bar, Candidate, PortfolioStepper
from swing_trade_ml.simulation.modes import ModeHistory
from swing_trade_ml.simulation.predictions import StoredScore
from swing_trade_ml.simulation.rules import TradingRules

IST = ZoneInfo("Asia/Kolkata")
SESSIONS = ["2026-09-23", "2026-09-24", "2026-09-25"]  # the golden day is the last
VIX = ("INDIA VIX", 993098, 14.0)  # lets M02 build its market context on the golden-day market


def _spec(key="t-brain-1", balance=1_000_000, policy=Policy.BRAIN_FILTERED) -> PortfolioSpec:
    return PortfolioSpec(
        persona_key=key,
        policy=policy,
        setup_key="setup-19",
        balance_inr=balance,
        start_offset=0,
        counts_in_comparison=True,
    )


def _score(sid: int, symbol: str, session: str, score: float, pid: int) -> StoredScore:
    day = date.fromisoformat(session)
    return StoredScore(
        security_id=sid,
        symbol=symbol,
        session=session,
        score=score,
        prediction_id=pid,
        session_cutoff=datetime.combine(day, time(15, 40), tzinfo=IST),
        provenance="unverified",
    )


def _flat_bars(sids, price=100.0) -> dict[int, dict[str, Bar]]:
    return {sid: {s: Bar(price, price, price, price) for s in SESSIONS} for sid in sids}


# --- pure: no database ------------------------------------------------------------------------------


def test_m06_not_shared():
    account_dependent = {"M03", "M06", "M07", "M08", "M14", "M15"}
    assert not (bg.SHARED_MODULES & account_dependent)
    assert {"M01", "M02", "M04", "M05", "M09", "M10", "M11", "M12", "M13"} >= bg.SHARED_MODULES

    import swing_trade_ml.brain.modules  # noqa: F401
    from swing_trade_ml.brain.module import REGISTRY
    from swing_trade_ml.brain.pit_replay import PointInTimeRiskGate

    reg = bg.cached_registry({})
    assert reg.get("M06") is REGISTRY.get("M06")  # never wrapped: it reads the account
    assert reg.get("M07") is PointInTimeRiskGate  # the point-in-time gate, never cached
    for mid in account_dependent - {"M07"}:
        assert reg.get(mid) is REGISTRY.get(mid), mid
    for mid in bg.SHARED_MODULES:
        assert reg.get(mid) is not REGISTRY.get(mid) and issubclass(reg.get(mid), REGISTRY.get(mid)), mid
        assert reg.get(mid).manifest is REGISTRY.get(mid).manifest
    assert [c.manifest.id for c in reg.all()] == [c.manifest.id for c in REGISTRY.all()]


def test_model_only_candidates_take_the_buy_level_best_first():
    day = {
        1: _score(1, "A", SESSIONS[0], 0.70, 11),
        2: _score(2, "B", SESSIONS[0], 0.90, 12),
        3: _score(3, "C", SESSIONS[0], 0.59, 13),
        4: _score(4, "D", SESSIONS[0], 0.70, 14),
    }
    got = bg.model_only_candidates(day, 0.6)
    assert [(c.security_id, c.score) for c in got] == [(2, 0.9), (1, 0.7), (4, 0.7)]
    assert all(c.record_id is None and c.rule_ref is None and c.block_reason is None for c in got)


def test_the_buy_level_is_the_replay_readers_own():
    """The replay reader (`DatedReader._asof_probability`) uses the plain buy level setting, never the
    accepted (learned-later) one; Model-only and the Brain's reader read the same value."""
    from swing_trade_ml.core.config import settings

    assert bg.replay_buy_level() == float(settings.ML_MIN_CONFIDENCE)


def test_same_picks_same_fills():
    """Identical candidates through a Model-only and a Brain-filtered portfolio give identical fills: one engine."""
    sids = [1, 2, 3]
    bars = _flat_bars(sids)
    picks = [Candidate(sid, f"S{sid}", 0.9 - sid / 100) for sid in sids]
    rules = TradingRules.brain_plan()
    fills = []
    for policy in (Policy.MODEL_ONLY, Policy.BRAIN_FILTERED):
        st = PortfolioStepper(_spec(policy=policy), SESSIONS, bars, rules)
        st.step((), "", "NORMAL")
        rec = st.step(picks, SESSIONS[0], "NORMAL")
        fills.append([(f.security_id, f.qty, f.price, f.cost) for f in rec.fills])
    assert fills[0] == fills[1] and len(fills[0]) == 3


def test_ledger_account_reads_the_stepper():
    bars = _flat_bars([1, 2])
    st = PortfolioStepper(_spec(), SESSIONS, bars, TradingRules.brain_plan())
    acc = bg.LedgerAccount(st)
    assert acc.as_of is None and acc.holdings() == ()
    st.step((), "", "NORMAL")
    st.step([Candidate(1, "S1", 0.9, sector="BANK")], SESSIONS[0], "NORMAL")
    acc.security_of.update({"S1": 1, "S2": 2})
    assert acc.as_of == date.fromisoformat(SESSIONS[1])
    (h,) = acc.holdings()
    (p,) = st.open_positions()
    assert (h.symbol, h.qty, h.avg_price, h.stop, h.target) == ("S1", p.qty, p.fill, p.stop_px, p.target_px)
    n = acc.numbers()
    assert (
        n["value"] == st.equity
        and n["cash"] == st.cash
        and n["drawdown_pct"] == pytest.approx((st.peak - st.equity) / st.peak)
    )
    ra = acc.risk_account()
    assert ra.cash == st.cash and ra.sector_exposure == {"BANK": pytest.approx(p.qty * p.last_close)}

    from swing_trade_ml.brain.modules.m07_risk.allocator import Candidate as RiskCandidate

    held = acc.check(RiskCandidate("S1", 100.0, 0.7, "BANK", 1), st.cash)
    assert not held.allowed and held.rule == "ALREADY_OPEN"
    fresh = acc.check(RiskCandidate("S2", 100.0, 0.7, "IT", 2), st.cash)
    assert fresh.allowed and fresh.qty > 0
    unknown = acc.check(RiskCandidate("NOPE", 100.0, 0.7, None, 3), st.cash)
    assert not unknown.allowed  # a stock with no identity is refused, never guessed


def test_recorded_banner_governs_disagreement_counted(monkeypatch):
    """The mode history governs the Brain group's buys: recorded NO_NEW_TRADES blocks a Brain TRADE, an unknown day
    buys nothing, and every day the replayed Brain's own banner differs is counted."""
    sids = [1, 2]
    bars = _flat_bars(sids)
    scores = {s: {sid: _score(sid, f"S{sid}", s, 0.9, 100 + sid) for sid in sids} for s in SESSIONS}

    def fake_day(db, session, account, day_scores, **kw):
        cand = Candidate(1, "S1", 0.9)
        return bg.BrainDay(session=session, banner="NORMAL", approved=(cand,))

    monkeypatch.setattr(bg, "brain_day", fake_day)
    rules = TradingRules.brain_plan()
    hist = ModeHistory(
        modes={SESSIONS[0]: "NO_NEW_TRADES"},  # SESSIONS[1] unknown: absent
        sources={SESSIONS[0]: "recorded", SESSIONS[1]: "unknown", SESSIONS[2]: "unknown"},
    )
    ledger, days = bg.run_brain_portfolio(
        None, _spec(), SESSIONS, bars, scores, hist, rules, module_modes={}, buy_level=0.6
    )
    assert ledger.fill_count == 0
    blocks = [b.reason for r in ledger.records for b in r.blocks]
    assert blocks == ["no_new_trades", "no_new_trades"]
    assert [r.market_mode for r in ledger.records] == ["NORMAL", "NO_NEW_TRADES", "NO_NEW_TRADES"]
    assert [d.governing_mode for d in days] == ["NO_NEW_TRADES", None]  # no Brain run after the last close
    assert [d.mode_source for d in days] == ["recorded", "unknown"]
    assert bg.mode_disagreement(days) == {"agree": 0, "disagree": 1, "unknown": 1}

    agree = ModeHistory(modes=dict.fromkeys(SESSIONS, "NORMAL"), sources=dict.fromkeys(SESSIONS, "recorded"))
    ledger2, days2 = bg.run_brain_portfolio(
        None, _spec(), SESSIONS, bars, scores, agree, rules, module_modes={}, buy_level=0.6
    )
    assert ledger2.fill_count == 1 and bg.mode_disagreement(days2) == {
        "agree": 2,
        "disagree": 0,
        "unknown": 0,
    }


def test_no_frozen_file_changed():
    """This branch changes no file listed in tests/trial_freeze.json (M07, M08, market_mode.py ...)."""
    from trial_freeze import frozen_paths

    repo = Path(__file__).resolve().parents[2]
    try:
        base = subprocess.run(
            ["git", "merge-base", "HEAD", "origin/main"], cwd=repo, capture_output=True, text=True, check=True
        ).stdout.strip()
        changed = subprocess.run(
            ["git", "diff", "--name-only", base], cwd=repo, capture_output=True, text=True, check=True
        ).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git or origin/main not available")
    prefix = "backend/src/swing_trade_ml/"
    frozen = {prefix + p for p in frozen_paths()}
    assert not (frozen & set(changed)), sorted(frozen & set(changed))
    assert "backend/src/swing_trade_ml/brain/pit_replay.py" not in changed


# --- the real Brain on the golden-day market (test database) ----------------------------------------


@pytest.fixture()
def market(db_session):
    """The golden-day market plus INDIA VIX; returns {symbol: security id} (instrument ids stand in)."""
    from swing_trade_ml.db.models.market import Candle, Instrument
    from test_brain_golden_day import GOLDEN_DAY, _build_market

    _build_market(db_session)
    symbol, token, price = VIX
    inst = Instrument(instrument_token=token, tradingsymbol=symbol, exchange="NSE", is_watchlisted=False)
    db_session.add(inst)
    db_session.flush()
    for i in range(70, -1, -1):
        day = GOLDEN_DAY - timedelta(days=i)
        if day.weekday() >= 5:
            continue
        ts = datetime.combine(day, time(0, 0), tzinfo=IST).astimezone(UTC)
        db_session.add(
            Candle(
                instrument_id=inst.id,
                interval="day",
                ts=ts,
                open=price,
                high=price * 1.005,
                low=price * 0.995,
                close=price,
                volume=100_000,
            )
        )
    db_session.flush()
    rows = db_session.query(Instrument.tradingsymbol, Instrument.id).all()
    return {s: i for s, i in rows if s.startswith("GOLD")}


def _bars(db, sid_of) -> dict[int, dict[str, Bar]]:
    from swing_trade_ml.brain.replay_score import load_bars

    out: dict[int, dict[str, Bar]] = {}
    for symbol, df in load_bars(db, list(sid_of), date.fromisoformat(SESSIONS[-1])).items():
        out[sid_of[symbol]] = {
            r.day.isoformat(): Bar(r.open, r.high, r.low, r.close)
            for r in df.itertuples()
            if r.day.isoformat()
        }
    return out


def _scores(sid_of, value=0.9) -> dict[str, dict[int, StoredScore]]:
    return {
        s: {
            sid: _score(sid, sym, s, value, 1000 * (i + 1) + sid)
            for sid, sym in ((v, k) for k, v in sid_of.items())
        }
        for i, s in enumerate(SESSIONS)
    }


def _holding(db, sid_of, balance, symbol="GOLDUP") -> bg.LedgerAccount:
    """An account that bought `symbol` at the second session's open; read at that session's close."""
    st = PortfolioStepper(_spec(balance=balance), SESSIONS, _bars(db, sid_of), TradingRules.brain_plan())
    st.step((), "", "NORMAL")
    st.step([Candidate(sid_of[symbol], symbol, 0.9)], SESSIONS[0], "NORMAL")
    assert [p.symbol for p in st.open_positions()] == [symbol]
    return bg.LedgerAccount(st)


def _recording_registry(store: dict):
    import swing_trade_ml.brain.modules  # noqa: F401
    from swing_trade_ml.brain.module import REGISTRY, ModuleRegistry
    from swing_trade_ml.brain.pit_replay import pit_registry

    reg = ModuleRegistry()
    for cls in pit_registry(REGISTRY).all():

        def run(self, view, _cls=cls):
            try:
                out = _cls.run(self, view)
            except Exception as exc:
                store[_cls.manifest.id] = repr(exc)  # an error must be the same error for both accounts
                raise
            store[_cls.manifest.id] = out
            return out

        reg.register(type(f"Rec{cls.__name__}", (cls,), {"run": run}))
    return reg


def _universe(sid_of):
    return tuple(sorted(sid_of))


def test_shared_modules_ignore_account_numbers(db_session, market):
    """Two accounts holding the same stock with different cash and quantity: every SHARED module gives an
    identical contribution, while the account modules (M03's portfolio) see the difference."""
    from swing_trade_ml.brain import service

    small, large = _holding(db_session, market, 250_000), _holding(db_session, market, 2_500_000)
    assert small.numbers()["cash"] != large.numbers()["cash"]
    assert small.holdings()[0].qty != large.holdings()[0].qty
    module_modes = service.load_modes(db_session)
    scores = _scores(market)[SESSIONS[1]]
    seen = []
    for acc in (small, large):
        store: dict = {}
        bg.brain_day(
            db_session,
            SESSIONS[1],
            acc,
            scores,
            registry=_recording_registry(store),
            modes=module_modes,
            universe=_universe(market),
            release=False,
        )
        seen.append(store)
    a, b = seen
    for mid in sorted(bg.SHARED_MODULES):
        assert mid in a and mid in b, f"{mid} did not run"
        assert a[mid] == b[mid], f"{mid} reads the account; it must not be SHARED"
    assert a["M03"].portfolio != b["M03"].portfolio  # the test can tell two accounts apart


def test_the_cache_gives_the_same_day_as_no_cache(db_session, market):
    from swing_trade_ml.brain import service
    from swing_trade_ml.brain.pit_replay import pit_registry

    module_modes = service.load_modes(db_session)
    scores = _scores(market)[SESSIONS[1]]
    kw = {"modes": module_modes, "universe": _universe(market), "release": False}
    cache: dict = {}
    first = bg.brain_day(
        db_session,
        SESSIONS[1],
        _holding(db_session, market, 250_000),
        scores,
        registry=bg.cached_registry(cache),
        **kw,
    )
    assert cache and {k[1] for k in cache} <= bg.SHARED_MODULES
    other = _holding(db_session, market, 2_500_000)
    cached = bg.brain_day(db_session, SESSIONS[1], other, scores, registry=bg.cached_registry(cache), **kw)
    plain = bg.brain_day(db_session, SESSIONS[1], other, scores, registry=pit_registry(), **kw)
    assert first.banner == cached.banner
    assert (cached.banner, cached.approved, cached.held_back, cached.holding_reviews) == (
        plain.banner,
        plain.approved,
        plain.held_back,
        plain.holding_reviews,
    )


def test_held_stock_outside_universe_reviewed(db_session, market):
    """A stock the portfolio holds but today's list does not contain still gets a holding review."""
    from swing_trade_ml.brain import service

    acc = _holding(db_session, market, 1_000_000, symbol="GOLDDOWN")
    universe = ("GOLDUP", "GOLDFLAT")
    day = bg.brain_day(
        db_session,
        SESSIONS[1],
        acc,
        _scores(market)[SESSIONS[1]],
        registry=bg.cached_registry({}),
        modes=service.load_modes(db_session),
        universe=universe,
        release=False,
    )
    assert "GOLDDOWN" in day.holding_reviews
    assert day.seen["held"] == ["GOLDDOWN"]
    assert "GOLDDOWN" not in {c.symbol for c in day.approved}


def test_brain_holds_back_what_model_only_buys(db_session, market):
    """The 4.3 table as a test: every stock scores above the buy level, so all three are in Model-only's list. The
    replayed Brain is DEFENSIVE on this market (too little NIFTY history), so its risk gate approves only the 2
    strongest; the third is held back and the Brain-filtered ledger records the Brain's reason. The governing mode
    (recorded NORMAL) differs from the Brain's banner on both decision days, and that is counted."""
    from swing_trade_ml.brain import service

    scores = _scores(market)
    level = bg.replay_buy_level()
    model_only = {c.security_id for c in bg.model_only_candidates(scores[SESSIONS[0]], level)}
    assert model_only == set(market.values())

    hist = ModeHistory(modes=dict.fromkeys(SESSIONS, "NORMAL"), sources=dict.fromkeys(SESSIONS, "recorded"))
    ledger, days = bg.run_brain_portfolio(
        db_session,
        _spec(),
        SESSIONS,
        _bars(db_session, market),
        scores,
        hist,
        TradingRules.brain_plan(),
        module_modes=service.load_modes(db_session),
        universe=dict.fromkeys(SESSIONS, _universe(market)),
        release=False,
    )
    day = days[0]
    assert day.banner == "DEFENSIVE" and len(day.approved) == 2
    (held,) = [h for h in day.held_back if h.security_id in model_only]
    assert held.word != "TRADE" and "defensive" in held.reason.lower()
    assert day.prediction_ids[held.security_id] == scores[SESSIONS[0]][held.security_id].prediction_id
    assert {c.security_id for c in ledger.records[1].fills} == {c.security_id for c in day.approved}
    (block,) = [b for b in ledger.records[1].blocks if b.security_id == held.security_id]
    assert block.reason.startswith("held_back: ") and held.reason in block.reason
    assert block.record_id is None and block.rule_ref is None
    assert bg.mode_disagreement(days) == {"agree": 0, "disagree": 2, "unknown": 0}


def test_no_customer_tables_written(db_session, market):
    """A whole Brain-filtered run writes no row to any table: every table's row count is unchanged."""
    from sqlalchemy import func, select

    from swing_trade_ml.brain import service
    from swing_trade_ml.db.base import Base

    def counts():
        return {
            t.name: db_session.execute(select(func.count()).select_from(t)).scalar_one()
            for t in Base.metadata.sorted_tables
        }

    before = counts()
    hist = ModeHistory(modes=dict.fromkeys(SESSIONS, "NORMAL"), sources=dict.fromkeys(SESSIONS, "recorded"))
    ledger, days = bg.run_brain_portfolio(
        db_session,
        _spec(),
        SESSIONS,
        _bars(db_session, market),
        _scores(market),
        hist,
        TradingRules.brain_plan(),
        module_modes=service.load_modes(db_session),
        universe=dict.fromkeys(SESSIONS, _universe(market)),
        release=False,
    )
    assert len(days) == 2 and len(ledger.records) == 3
    assert counts() == before
