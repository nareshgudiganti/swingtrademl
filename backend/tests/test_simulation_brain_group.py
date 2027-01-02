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
from swing_trade_ml.simulation.predictions import ModelInfo, StoredScore
from swing_trade_ml.simulation.rules import TradingRules

IST = ZoneInfo("Asia/Kolkata")
SESSIONS = ["2026-09-23", "2026-09-24", "2026-09-25"]  # the golden day is the last
VIX = ("INDIA VIX", 993098, 14.0)  # lets M02 build its market context on the golden-day market

NAMED_MODEL = ModelInfo(
    id=7,
    name="swing_classifier",
    version="v2",
    role="prod",
    prediction_horizon_days=5,
    train_end=date(2025, 10, 10),
)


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

    from dataclasses import replace

    import swing_trade_ml.brain.modules  # noqa: F401
    from swing_trade_ml.brain.module import REGISTRY
    from swing_trade_ml.brain.pit_replay import PointInTimeRiskGate

    reg = bg.cached_registry({})
    # account modules: never cached; only their time budget is lifted (`bg._unbudgeted`), their run is their own
    assert reg.get("M06").run is REGISTRY.get("M06").run  # it reads the account
    assert issubclass(reg.get("M07"), PointInTimeRiskGate)  # the point-in-time gate, never cached
    assert reg.get("M07").run is PointInTimeRiskGate.run
    for mid in account_dependent - {"M07"}:
        assert issubclass(reg.get(mid), REGISTRY.get(mid)) and reg.get(mid).run is REGISTRY.get(mid).run, mid
    for mid in bg.SHARED_MODULES:
        assert reg.get(mid) is not REGISTRY.get(mid) and issubclass(reg.get(mid), REGISTRY.get(mid)), mid
        assert reg.get(mid).run is not REGISTRY.get(mid).run, mid  # cached
    for cls in reg.all():
        original = (
            PointInTimeRiskGate if cls.manifest.id == "M07" else REGISTRY.get(cls.manifest.id)
        ).manifest
        assert cls.manifest == replace(
            original, budget_s=bg.UNBUDGETED_S, intraday_budget_s=bg.UNBUDGETED_S
        ), cls.manifest.id
    assert [c.manifest.id for c in reg.all()] == [c.manifest.id for c in REGISTRY.all()]


def test_budgets_are_lifted_only_in_the_simulation_registry():
    """The live registry and `pit_replay`'s own registry keep every module's time budget; nothing global changes."""
    import swing_trade_ml.brain.modules  # noqa: F401
    from swing_trade_ml.brain.module import REGISTRY
    from swing_trade_ml.brain.pit_replay import pit_registry

    live = {c.manifest.id: c.manifest.budget("nightly") for c in REGISTRY.all()}
    bg.cached_registry({})
    assert {c.manifest.id: c.manifest.budget("nightly") for c in REGISTRY.all()} == live
    assert all(b < 1000 for b in live.values())
    pit = pit_registry()
    assert {c.manifest.id: c.manifest.budget("nightly") for c in pit.all()} == live
    assert all(c.manifest.budget("intraday") <= c.manifest.budget("nightly") for c in pit.all())
    sim = bg.cached_registry({})
    assert {c.manifest.budget(k) for c in sim.all() for k in ("nightly", "intraday")} == {bg.UNBUDGETED_S}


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
    # the first day follows no decision: NO_NEW_TRADES, never an unsourced NORMAL
    assert [r.market_mode for r in ledger.records] == ["NO_NEW_TRADES", "NO_NEW_TRADES", "NO_NEW_TRADES"]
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


def _fake_ctx(decisions: dict, verdicts: list):
    """The parts of a finished BrainContext that `_day_from` reads."""
    from types import SimpleNamespace

    from swing_trade_ml.brain import contracts as c

    return SimpleNamespace(
        decisions={
            s: c.Decision(symbol=s, kind="idea", word=c.IdeaWord(w), reasons=(why,))
            for s, (w, why) in decisions.items()
        },
        verdicts={v.symbol: v for v in verdicts},
        trace=[],
        banner=None,
    )


def _stepped(bars, rules=None):
    st = PortfolioStepper(_spec(), SESSIONS, bars, rules or TradingRules.brain_plan())
    st.step((), "", "NORMAL")
    return bg.LedgerAccount(st)


def test_the_ledger_buys_in_the_risk_gates_order():
    """M07 approves A (lower model score) before B; with one buy allowed a day the ledger buys A, not B. The model
    scores stay on the BrainDay trace."""
    from dataclasses import replace

    from swing_trade_ml.brain import contracts as c

    bars = _flat_bars([1, 2])
    rules = replace(TradingRules.brain_plan(), max_new_per_day=1)
    acc = _stepped(bars, rules)
    scores = {1: _score(1, "A", SESSIONS[0], 0.70, 11), 2: _score(2, "B", SESSIONS[0], 0.95, 12)}
    ctx = _fake_ctx(
        {"A": ("TRADE", "gate first"), "B": ("TRADE", "gate second")},
        [c.RiskVerdict("A", True, max_qty=10), c.RiskVerdict("B", True, max_qty=10)],
    )
    day = bg._day_from(SESSIONS[0], ctx, acc, scores, 0.6, lambda s: None)
    assert [x.symbol for x in day.approved] == ["A", "B"]
    assert [x.score for x in day.approved] == [1.0, 0.5]  # pit_replay.record_from's (n - i) / n keys
    assert day.model_scores == {1: 0.70, 2: 0.95} and day.prediction_ids == {1: 11, 2: 12}
    rec = acc.stepper.step(day.picks(), SESSIONS[0], "NORMAL")
    assert [f.symbol for f in rec.fills] == ["A"]
    assert [(b.symbol, b.reason) for b in rec.blocks] == [("B", "over_daily_limit")]


def test_block_reasons_name_their_cause():
    """A risk-gate refusal (including one from LedgerAccount.check) and a Brain word are told apart by prefix."""
    from swing_trade_ml.brain import contracts as c
    from swing_trade_ml.brain.modules.m07_risk.allocator import Candidate as RiskCandidate

    assert (bg.BLOCK_BRAIN_WORD, bg.BLOCK_RISK_GATE) == ("brain_word", "risk_gate")
    bars = _flat_bars([1, 2, 3])
    acc = _stepped(bars)
    acc.stepper.step([Candidate(1, "HELD", 0.9)], SESSIONS[0], "NORMAL")
    acc.security_of.update({"HELD": 1})
    refused = acc.check(RiskCandidate("HELD", 100.0, 0.7, None, 1), acc.stepper.cash)
    assert not refused.allowed and refused.rule == "ALREADY_OPEN"
    scores = {
        2: _score(2, "GATE", SESSIONS[1], 0.9, 22),
        3: _score(3, "WORD", SESSIONS[1], 0.8, 23),
    }
    ctx = _fake_ctx(
        {"GATE": ("WATCH", "risk check said no"), "WORD": ("WAIT", "trend is weak")},
        [c.RiskVerdict("GATE", False, rule=refused.rule, reason=refused.reason)],
    )
    day = bg._day_from(SESSIONS[1], ctx, acc, scores, 0.6, lambda s: None)
    by = {b.symbol: b.block_reason for b in day.blocked}
    assert by["GATE"] == f"risk_gate: ALREADY_OPEN: {refused.reason}"
    assert by["WORD"] == "brain_word: WAIT: trend is weak"
    causes = {h.symbol: (h.cause, h.rule) for h in day.held_back}
    assert causes == {"GATE": ("risk_gate", "ALREADY_OPEN"), "WORD": ("brain_word", None)}


def test_a_session_missing_from_the_universe_is_refused(monkeypatch):
    from swing_trade_ml.simulation.ledger import LedgerInputError

    monkeypatch.setattr(bg, "brain_day", lambda *a, **k: pytest.fail("the Brain must not run"))
    hist = ModeHistory(modes=dict.fromkeys(SESSIONS, "NORMAL"), sources=dict.fromkeys(SESSIONS, "recorded"))
    with pytest.raises(LedgerInputError, match=SESSIONS[1]):
        bg.run_brain_portfolio(
            None,
            _spec(),
            SESSIONS,
            _flat_bars([1]),
            {},
            hist,
            TradingRules.brain_plan(),
            module_modes={},
            buy_level=0.6,
            universe={SESSIONS[0]: ("S1",)},
        )


def test_a_cached_registry_is_bound_to_its_module_modes():
    shadow, on = {"M05": "shadow"}, {"M05": "on"}
    assert bg.modes_fingerprint(shadow) != bg.modes_fingerprint(on)
    assert bg.modes_fingerprint({"M05": "on", "M01": "on"}) == bg.modes_fingerprint(
        {"M01": "on", "M05": "on"}
    )
    reg = bg.cached_registry({}, modes=shadow)
    assert reg.bound_modes == bg.modes_fingerprint(shadow)
    with pytest.raises(ValueError, match="module modes"):
        bg.brain_day(None, SESSIONS[0], None, {}, registry=reg, modes=on)


# A deliberate change to a protected file is listed here with the fingerprint of its exact new contents
# (trial_freeze.fingerprint) and why. Any further edit to that file fails again.
# Add an entry only for a change the owner has approved, and put the link to that approval in the reason.
# Owner approval, 5 Dec 2026: #697 L1 with BRAIN_MULTI_HORIZON off.
_L1 = "#697 L1, https://github.com/nareshgudiganti/swingtrademl/pull/731#issuecomment-7435916996"
_L35 = "L3-L5 (#697), owner approved: https://github.com/nareshgudiganti/swingtrademl/pull/733#issuecomment-7440632399"
_L2 = "L2 (#697), owner approved: https://github.com/nareshgudiganti/swingtrademl/pull/734#issuecomment-7441467202"
_R06T01 = "#948 (R06-T01), owner approved: https://github.com/nareshgudiganti/swingtrademl/pull/972#issuecomment-7688053736"
_T5 = "#697 T5 display-only formatting, owner approved: https://github.com/nareshgudiganti/swingtrademl/pull/735#issuecomment-7452641441"
_M07C = "#758 option C (defensive floor), owner approved: https://github.com/nareshgudiganti/swingtrademl/pull/969#issuecomment-7669473887"
_D4 = (
    "D4 Option B, replay isolation (feature snapshots saved only by live nightly runs), owner approval 21 Dec 2026 "
    "(written, relayed by the Feature Manager); recorded in https://github.com/nareshgudiganti/swingtrademl/pull/1194"
)
_S3 = (
    "V2-M01-T07 S3 (TM-046), dated strategy symbols for replays; live universe unchanged. Owner decision 24 Dec 2026 "
    "approved local implementation; the freeze approval is recorded in https://github.com/nareshgudiganti/swingtrademl/pull/1194"
)
_A10 = (
    "V3-A-10, India VIX gets its own data check, owner approved 1 Jan 2027, freeze entry recorded by the owner "
    "2 Jan 2027: https://github.com/nareshgudiganti/swingtrademl/pull/1292"
)
APPROVED_FROZEN_CHANGES: dict[str, tuple[str, str]] = {
    "brain/constitution.py": ("4ad0610cafe26cd3", _L1),
    "brain/fallbacks.py": ("0c3d1f8787a4c322", _L1),
    "brain/modules/m06_reason/module.py": ("62c2d6bd638355b2", _L1),
    "brain/context.py": ("7e5e7242a4a868dd", _L35),
    "brain/contracts.py": ("789498954f8a6ec4", _L35),
    "brain/runner.py": ("413d3f86733f9716", _L35),
    "brain/service.py": ("904c71e7be1d7524", _D4),
    "brain/universe.py": ("36e3c926f5ebf56b", _S3),
    "brain/modules/m05_memory/cases.py": ("11769ad9bc4be928", _L35),
    "brain/modules/m08_decide/module.py": ("e33abcebe7f4a44d", _L35),
    "brain/modules/m12_stock/profile.py": ("34bf9e3a4e48a3af", _L35),
    "brain/modules/m01_quality/module.py": ("260c9086031c5614", _A10),
    "brain/modules/m01_quality/quality.py": ("f0f95fe5593bed1a", _A10),
    "brain/reader.py": ("335f32e09e328ed5", _L2),
    "brain/modules/m08_decide/engine.py": ("6c3f01fb6a485191", _T5),
    "brain/modules/m07_risk/allocator.py": ("9423acf8f9a34313", _M07C),
    "ml/predict.py": ("21df03580b4affe7", _R06T01),
}


def _unapproved(changed, protected, approved, fingerprint) -> list[str]:
    """Protected files in `changed` whose contents are not the ones pinned in `approved`."""
    return sorted(
        rel
        for rel in set(changed) & set(protected)
        if rel not in approved or approved[rel][0] != fingerprint(rel)
    )


def test_frozen_guard_passes_only_the_pinned_contents():
    protected, approved = ["brain/a.py", "brain/b.py"], {"brain/a.py": ("v1", "why")}
    assert _unapproved(["brain/a.py", "other.py"], protected, approved, lambda _: "v1") == []
    assert _unapproved(["brain/a.py"], protected, approved, lambda _: "v2") == ["brain/a.py"]
    assert _unapproved(["brain/b.py"], protected, approved, lambda _: "v1") == ["brain/b.py"]


def test_no_frozen_file_changed():
    """No file covered by tests/trial_freeze.py (M07, M08, market_mode.py ...), nor pit_replay.py, differs
    from main unless its exact new contents are pinned in APPROVED_FROZEN_CHANGES."""
    from trial_freeze import fingerprint, frozen_paths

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
    changed = [p.removeprefix(prefix) for p in changed if p.startswith(prefix)]
    protected = [*frozen_paths(), "brain/pit_replay.py"]
    assert not _unapproved(changed, protected, APPROVED_FROZEN_CHANGES, fingerprint)


# --- the real Brain on the golden-day market (test database) ----------------------------------------


@pytest.fixture()
def market(db_session):
    """The golden-day market plus INDIA VIX; returns {symbol: security id} (instrument ids stand in)."""
    from swing_trade_ml.db.models.market import Candle, Instrument
    from swing_trade_ml.ml import market_context
    from test_brain_golden_day import GOLDEN_DAY, _build_market

    # The loaders cache per process: an empty series left by an earlier test file in the same run would
    # reach M02 here.
    market_context.clear_cache()

    _build_market(db_session)
    symbol, token, price = VIX
    inst = Instrument(instrument_token=token, tradingsymbol=symbol, exchange="NSE", is_watchlisted=False)
    db_session.add(inst)
    db_session.flush()
    for i in range(320, -1, -1):  # the India VIX check needs 220 trading days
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
    yield {s: i for s, i in rows if s.startswith("GOLD")}
    market_context.clear_cache()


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


def _empty(db, sid_of, balance) -> bg.LedgerAccount:
    """An account that bought nothing; read at the second session's close."""
    st = PortfolioStepper(_spec(balance=balance), SESSIONS, _bars(db, sid_of), TradingRules.brain_plan())
    st.step((), "", "NO_NEW_TRADES")
    st.step((), SESSIONS[0], "NORMAL")
    return bg.LedgerAccount(st)


def test_two_portfolios_with_different_holdings_get_different_risk_gate_verdicts(db_session, market):
    """Criterion 6, second half: on the same day, with the same scores and the same market, M07 answers each
    portfolio from its OWN account. The portfolio that holds GOLDUP is not offered it again (it gets a holding review);
    the empty portfolio is offered all three, and the DEFENSIVE gate's 2-a-day limit refuses the third."""
    from swing_trade_ml.brain import service

    holder, empty = _holding(db_session, market, 1_000_000), _empty(db_session, market, 1_000_000)
    module_modes = service.load_modes(db_session)
    scores = _scores(market)[SESSIONS[1]]
    seen, days = [], []
    for acc in (holder, empty):
        rec: dict = {}
        days.append(
            bg.brain_day(
                db_session,
                SESSIONS[1],
                acc,
                scores,
                registry=_recording_registry(rec),
                modes=module_modes,
                universe=_universe(market),
                release=False,
            )
        )
        seen.append(rec)
    holder_v = {v.symbol: (v.allowed, v.rule) for v in seen[0]["M07"].verdicts}
    empty_v = {v.symbol: (v.allowed, v.rule) for v in seen[1]["M07"].verdicts}
    assert holder_v != empty_v  # one market, two accounts, two risk-gate outcomes
    assert "GOLDUP" not in holder_v and days[0].holding_reviews.get("GOLDUP")
    assert empty_v["GOLDUP"] == (False, "DEFENSIVE_LIMIT") and set(empty_v) == set(market)
    assert days[1].seen["held"] == [] and days[0].seen["held"] == ["GOLDUP"]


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
        registry=bg.cached_registry(cache, modes=module_modes),
        **kw,
    )
    assert cache and {k[1] for k in cache} <= bg.SHARED_MODULES
    assert {k[3] for k in cache} == {bg.modes_fingerprint(module_modes)}
    other = _holding(db_session, market, 2_500_000)
    cached = bg.brain_day(
        db_session, SESSIONS[1], other, scores, registry=bg.cached_registry(cache, modes=module_modes), **kw
    )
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
    module_modes = service.load_modes(db_session)
    day = bg.brain_day(
        db_session,
        SESSIONS[1],
        acc,
        _scores(market)[SESSIONS[1]],
        registry=bg.cached_registry({}, modes=module_modes),
        modes=module_modes,
        universe=universe,
        release=False,
    )
    assert "GOLDDOWN" in day.holding_reviews
    assert day.seen["held"] == ["GOLDDOWN"]
    assert "GOLDDOWN" not in {c.symbol for c in day.approved}


def test_brain_holds_back_what_model_only_buys(db_session, market, monkeypatch):
    """The 4.3 table as a test: every stock scores above the buy level, so all three are in Model-only's list. The
    replayed Brain is DEFENSIVE on this market (too little NIFTY history), so its risk gate approves only the 2
    strongest; the third is held back and the Brain-filtered ledger records the Brain's reason. The governing mode
    (recorded NORMAL) differs from the Brain's banner on both decision days, and that is counted."""
    from brain_fakes import name_the_scoring_model
    from swing_trade_ml.brain import service

    # The stored scores come from a named model version (A4, #664: a score with no known model version is held at WATCH).
    name_the_scoring_model(monkeypatch)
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
        # As the runner does: the named model the scores were read from (#664 holds an unnamed model's TRADE).
        model=NAMED_MODEL,
    )
    day = days[0]
    assert day.banner == "DEFENSIVE" and len(day.approved) == 2
    (held,) = [h for h in day.held_back if h.security_id in model_only]
    assert held.cause == bg.BLOCK_RISK_GATE and held.rule == "DEFENSIVE_LIMIT"
    assert "defensive" in held.reason.lower()
    assert day.prediction_ids[held.security_id] == scores[SESSIONS[0]][held.security_id].prediction_id
    assert {c.security_id for c in ledger.records[1].fills} == {c.security_id for c in day.approved}
    (block,) = [b for b in ledger.records[1].blocks if b.security_id == held.security_id]
    assert block.reason == f"held_back: risk_gate: DEFENSIVE_LIMIT: {held.reason}"
    assert block.record_id is None and block.rule_ref is None
    assert bg.mode_disagreement(days) == {"agree": 0, "disagree": 2, "unknown": 0}


def test_no_customer_tables_written(db_session, market):
    """A whole Brain-filtered run writes no row to any table: every table's row count is unchanged, and the customer
    tables of criterion 10 also keep their checksums (no row changed in place)."""
    from sqlalchemy import func, select

    from swing_trade_ml.brain import service
    from swing_trade_ml.db.base import Base
    from swing_trade_ml.simulation.runner import table_fingerprints

    def counts():
        return {
            t.name: db_session.execute(select(func.count()).select_from(t)).scalar_one()
            for t in Base.metadata.sorted_tables
        }

    before, sums = counts(), table_fingerprints(db_session)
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
    assert table_fingerprints(db_session) == sums


def test_no_module_commits_during_a_brain_day(db_session, market, monkeypatch):
    """A real Brain day never calls commit: a module that committed would escape the rolled-back savepoint. Every
    commit during the run is recorded and refused."""
    from swing_trade_ml.brain import service

    module_modes = service.load_modes(db_session)
    acc = _holding(db_session, market, 1_000_000)
    calls: list = []

    def refuse(*a, **k):
        calls.append(a)
        raise AssertionError("commit during a simulated Brain day")

    monkeypatch.setattr(db_session, "commit", refuse)
    day = bg.brain_day(
        db_session,
        SESSIONS[1],
        acc,
        _scores(market)[SESSIONS[1]],
        registry=bg.cached_registry({}, modes=module_modes),
        modes=module_modes,
        universe=_universe(market),
        release=False,
    )
    assert calls == [] and day.holding_reviews == {"GOLDUP": day.holding_reviews["GOLDUP"]}
    assert not day.dropped, day.dropped


def _make_slow(monkeypatch, module_ids=("M12", "M03"), sleep_s=0.05, budget_s=0.001):
    """Give modules a tiny budget and a run that sleeps past it, on the module classes themselves (restored after
    the test), as a loaded machine would."""
    import time
    from dataclasses import replace

    import swing_trade_ml.brain.modules  # noqa: F401
    from swing_trade_ml.brain.module import REGISTRY

    for mid in module_ids:
        cls = REGISTRY.get(mid)
        real = cls.run

        def slow(self, view, _real=real):
            time.sleep(sleep_s)
            return _real(self, view)

        monkeypatch.setattr(cls, "run", slow)
        monkeypatch.setattr(
            cls, "manifest", replace(cls.manifest, budget_s=budget_s, intraday_budget_s=budget_s)
        )


def test_a_slow_module_still_answers_in_a_simulation_but_not_in_a_live_registry(
    db_session, market, monkeypatch
):
    """M12 (shared) and M03 (account) sleep past their budget. The simulation registry still uses their answer (no
    fallback in BrainDay.dropped); `pit_replay`'s own registry, as live, drops them for being too slow."""
    from swing_trade_ml.brain import service
    from swing_trade_ml.brain.pit_replay import pit_registry

    _make_slow(monkeypatch)
    module_modes = service.load_modes(db_session)
    scores = _scores(market)[SESSIONS[1]]
    kw = {"modes": module_modes, "universe": _universe(market), "release": False}
    sim = bg.brain_day(
        db_session,
        SESSIONS[1],
        _holding(db_session, market, 1_000_000),
        scores,
        registry=bg.cached_registry({}, modes=module_modes),
        **kw,
    )
    assert not any("too slow" in why for why in sim.dropped.values()), sim.dropped
    assert "M12" not in sim.dropped and "M03" not in sim.dropped
    live = bg.brain_day(
        db_session,
        SESSIONS[1],
        _holding(db_session, market, 1_000_000),
        scores,
        registry=pit_registry(),
        **kw,
    )
    assert "too slow" in live.dropped.get("M12", "") and "too slow" in live.dropped.get("M03", ""), (
        live.dropped
    )


def test_the_brain_can_name_the_runs_model():
    """#664 holds a TRADE at WATCH when the score's model version cannot be named. The runner passes a slim
    `ModelInfo` (no feature list, metrics or trained question), which `score_evidence.model_identity` could not
    read, so every Brain-filtered TRADE was held back. The reader's model now names itself; an unnamed stand-in
    still cannot (no version), so C13 keeps holding it."""
    from types import SimpleNamespace

    from swing_trade_ml.brain import score_evidence

    info = NAMED_MODEL
    assert (
        score_evidence.scoring_model_record(SimpleNamespace(live=False, asof_model=info)) is None
    )  # the bug
    named = bg.identified_model(info)
    record = score_evidence.scoring_model_record(SimpleNamespace(live=False, asof_model=named))
    assert record is not None and record["version"] == "v2" and record["model_id"] == 7
    assert named.train_end == date(2025, 10, 10) and named.name == "swing_classifier"
    unnamed = score_evidence.scoring_model_record(
        SimpleNamespace(live=False, asof_model=bg.identified_model(bg.StoredScoresModel()))
    )
    assert not (unnamed or {}).get("version")
