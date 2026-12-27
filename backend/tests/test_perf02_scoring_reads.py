# ruff: noqa: E501, F811  (long plain-English test text; pytest fixtures imported by name)
"""PERF-02 (TM-069): scoring an idea and loading the Brain's sessions read only what they need, and every figure stays
exactly the same.

`_reference` below is `strict_score` as it stood before PERF-02 (main e0e58812), copied word for word. The 10-day and
15-day shadow lanes and the research reports call `strict_score`, so equal means equal to the last bit, not close."""

from __future__ import annotations

import random
from datetime import date, timedelta

import pandas as pd
import pytest
from sqlalchemy import event, select

from observatory_fixtures import realistic_cohort  # noqa: F401 - fixture
from swing_trade_ml.brain import replay_scoring as rs
from swing_trade_ml.brain.replay_scoring import NORMAL, CostStress, StrictOutcome, strict_score
from swing_trade_ml.brain.walk_forward import outcomes_for
from swing_trade_ml.db.models.brain import BrainRun
from swing_trade_ml.services.costs import apply_slippage, compute_charges
from swing_trade_ml.strategies.brain import RISK_SAID_NO
from test_recommendation_surfaces import VALIDATED_15D, make_decision, make_run, model_15d

START = date(2026, 6, 1)


def _reference(
    bars, *, horizon=rs.HORIZON_BARS, target=rs.TARGET, stop=rs.STOP, half_out=rs.HALF_OUT, stress=NORMAL
):
    if bars.empty:
        return StrictOutcome("open", None, None, False, False, None)
    fill = apply_slippage(float(bars.iloc[0]["open"]), "BUY") * (1 + stress.extra_slip)
    qty = rs.POSITION_INR / fill
    brokerage, taxes = compute_charges(fill * qty, "BUY")
    cash_in = fill * qty + (brokerage + taxes) * stress.charges_x
    stop_px, target_px = fill * (1 - stop), fill * (1 + target)
    half = None if half_out is None else fill * (1 + half_out)

    held, cash_out, half_done, gap = qty, 0.0, False, False
    n = min(len(bars), horizon)
    for i in range(n):
        row = bars.iloc[i]
        o, h, lo, day = float(row["open"]), float(row["high"]), float(row["low"]), row["day"]
        if lo <= stop_px:
            gap = gap or o <= stop_px
            cash_out += rs._sell(o if o <= stop_px else stop_px, held, stress)
            return rs._done("stop", cash_in, cash_out, i + 1, half_done, gap, day)
        if half is not None and not half_done and h >= half:
            cash_out += rs._sell(o if o >= half else half, qty / 2, stress)
            held, half_done = qty / 2, True
        if h >= target_px:
            gap = gap or o >= target_px
            cash_out += rs._sell(o if o >= target_px else target_px, held, stress)
            return rs._done("target", cash_in, cash_out, i + 1, half_done, gap, day)
    if n < horizon:
        return StrictOutcome("open", None, None, half_done, gap, None)
    last = bars.iloc[horizon - 1]
    cash_out += rs._sell(float(last["close"]), held, stress)
    return rs._done("timeout", cash_in, cash_out, horizon, half_done, gap, last["day"])


def _walk(rng: random.Random, n: int, wild: float) -> pd.DataFrame:
    """`n` daily bars of a random walk; `wild` sets the size of the daily moves and of the opening gaps."""
    rows, close = [], rng.uniform(20, 4000)
    for i in range(n):
        o = close * (1 + rng.gauss(0, wild / 2))
        close = o * (1 + rng.gauss(0, wild))
        rows.append(
            {
                "day": START + timedelta(days=i),
                "open": o,
                "high": max(o, close) * (1 + abs(rng.gauss(0, wild / 2))),
                "low": min(o, close) * (1 - abs(rng.gauss(0, wild / 2))),
                "close": close,
            }
        )
    return pd.DataFrame(rows, columns=["day", "open", "high", "low", "close"])


SETTINGS = [
    {},
    {"horizon": 10},
    {"horizon": 5, "target": 0.02},
    {"half_out": None},
    {"stress": CostStress(2.0, 0.002)},
    {"horizon": 15, "target": 0.08, "stop": 0.04, "stress": CostStress(0.0, 0.0)},
]


def test_every_outcome_equals_the_old_scoring_exactly():
    rng = random.Random(7)
    seen: dict[tuple, int] = {}
    for _ in range(600):
        bars = _walk(rng, rng.randint(1, 22), rng.choice([0.002, 0.01, 0.03, 0.08]))
        for kw in SETTINGS:
            want = _reference(bars, **kw)
            assert strict_score(bars, **kw) == want
            seen[(want.status, want.half_out, want.gap)] = (
                seen.get((want.status, want.half_out, want.gap), 0) + 1
            )
    # The sample is only a proof if it really reached every way a trade can end.
    for case in [("stop", False, False), ("stop", True, False), ("stop", False, True), ("target", True, False),
                 ("target", True, True), ("target", False, False), ("timeout", False, False), ("timeout", True, False), ("open", False, False)]:  # fmt: skip
        assert seen.get(case, 0) >= 5, (case, seen)


def test_slices_whole_numbers_and_missing_prices_score_as_before():
    rng = random.Random(11)
    bars = _walk(rng, 60, 0.02)
    whole = bars.assign(**{c: bars[c].round().astype(int) for c in ("open", "high", "low", "close")})
    holes = bars.copy()
    holes.loc[[23, 24, 30], ["high", "low"]] = float("nan")
    stamps = bars.assign(day=pd.to_datetime(bars["day"]))
    for df in (bars, whole, holes, stamps):
        for k in range(0, 60, 3):
            got, want = strict_score(df.iloc[k : k + 15]), _reference(df.iloc[k : k + 15])
            assert got == want and type(got.exit_day) is type(want.exit_day)


def test_a_bad_price_after_the_exit_is_never_looked_at():
    """The old rule stopped at the exit bar. Reading ahead would make a hole in a later bar an error."""
    rows = [(100, 101, 99, 100), (100, 100, 90, 91), (None, None, None, None)]
    bars = pd.DataFrame(
        [
            {"day": START + timedelta(days=i), "open": o, "high": h, "low": lo, "close": c}
            for i, (o, h, lo, c) in enumerate(rows)
        ],
        dtype=object,
    )
    assert strict_score(bars) == _reference(bars)
    assert strict_score(bars).status == "stop"


def test_scoring_does_not_build_a_table_row_for_every_bar(monkeypatch):
    bars = _walk(random.Random(3), 15, 0.0001)  # quiet: all 15 bars are walked
    indexer, reads = type(bars.iloc), []
    real = indexer.__getitem__
    monkeypatch.setattr(indexer, "__getitem__", lambda self, key: reads.append(key) or real(self, key))
    assert strict_score(bars).status == "timeout"
    assert len(reads) <= 1


def test_the_whole_pool_scores_as_before():
    rng = random.Random(5)
    bars = {f"S{i}": _walk(rng, 40, 0.02) for i in range(12)}
    days = [START + timedelta(days=i) for i in range(0, 45)]
    got = outcomes_for(bars, days, 15, 0.08, 0.04)
    want = {}
    for s, df in bars.items():
        for i in range(39):  # the last bar has no next day to buy on
            want[(s, START + timedelta(days=i))] = _reference(df.iloc[i + 1 : i + 16])
    assert got == want


# --- the Brain's sessions -------------------------------------------------------------------------------------


def _store_a_run(db):
    """One nightly run with an idea of each kind the two rules tell apart, plus a holding that is not an idea."""
    good = model_15d()
    run = make_run(db, START, record=good)
    risk = f"wanted to buy, {RISK_SAID_NO}: sector is full"
    rows = [
        make_decision(db, run, "PERF02A", record=good, pred=15, evidence_text="long text", checks=[{"a": 1}]),
        make_decision(db, run, "PERF02B", word="WATCH", downgraded_from="TRADE", downgrade_reason=risk),
        make_decision(db, run, "PERF02C", record=good, pred=15, overruled_word="AVOID", overrule_reason="no"),
        make_decision(db, run, "PERF02D", word="WAIT", pred=None),
        make_decision(db, run, "PERF02H", word="HOLD", kind="holding", pred=None),
    ]
    rows[3].score_source = None
    db.flush()
    db.expire_all()
    return run, rows


@pytest.fixture()
def decision_reads(db_session):
    """The SELECT statements sent for brain_decisions."""
    sent: list[str] = []

    def note(conn, cur, statement, *_):
        if "FROM brain_decisions" in statement:
            sent.append(statement)

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", note)
    yield sent
    event.remove(engine, "before_cursor_execute", note)


def _columns(statement: str) -> set[str]:
    return {
        c.split(".")[-1].split(" AS ")[0].strip()
        for c in statement.split("FROM")[0].removeprefix("SELECT").split(",")
    }


def test_the_sessions_read_leaves_the_long_text_and_evidence_in_the_database(db_session, decision_reads):
    from swing_trade_ml.services.brain_observatory import queries

    _store_a_run(db_session)
    got = queries.nightly_sessions(db_session, START, START, live=True, book="paper")
    assert [len(s.ideas) for s in got] == [4] and len(decision_reads) == 1
    assert not {"reasons", "checks", "evidence_text", "secondary_reason_codes"} & _columns(decision_reads[0])


def test_the_sessions_read_has_every_field_the_two_rules_look_at(db_session, decision_reads):
    """A field left out would silently read as "not recorded". If a rule starts to use a new field, this fails."""
    from swing_trade_ml.services import recommendation_status as status
    from swing_trade_ml.services.brain_observatory import queries
    from swing_trade_ml.strategies.brain import blocked_by_risk

    used: set[str] = set()

    class Watched:
        def __init__(self, row):
            self._row = row

        def __getattr__(self, name):
            used.add(name)
            return getattr(self._row, name)

    run, rows = _store_a_run(db_session)
    for d in rows:
        blocked_by_risk(Watched(d))
        for entries in ([], [VALIDATED_15D]):
            model, policy = status.run_records(run)
            status.classify(Watched(d), model_record=model, run_policy=policy, validated=entries)
    assert {"downgrade_reason", "prediction_horizon_days", "overruled_word"} <= used
    queries.nightly_sessions(db_session, START, START, live=True, book="paper")
    assert used <= _columns(decision_reads[-1])


def test_the_same_kind_of_idea_is_classified_once_not_once_per_stock(db_session, monkeypatch):
    from swing_trade_ml.services import recommendation_status as status
    from swing_trade_ml.services.brain_observatory import queries

    run, _ = _store_a_run(db_session)
    for i in range(30):
        make_decision(db_session, run, f"PERF02X{i:02d}", record=model_15d(), pred=15)
    calls, real = [], status.classify
    monkeypatch.setattr(status, "classify", lambda d, **kw: calls.append(1) or real(d, **kw))
    got = queries.nightly_sessions(db_session, START, START, live=True, book="paper")
    assert len(got[0].ideas) == 34 and len(calls) <= 4


def test_every_field_that_decides_the_status_separates_two_kinds_of_idea(db_session):
    """Two ideas share one classification only when all of these are equal, so the list must be complete. The word
    decides only whether a recommendation can be acted on, never the status itself."""
    from swing_trade_ml.services import recommendation_status as status
    from swing_trade_ml.services.brain_observatory import queries

    used: set[str] = set()

    class Watched:
        def __init__(self, row):
            self._row = row

        def __getattr__(self, name):
            used.add(name)
            return getattr(self._row, name)

    run, rows = _store_a_run(db_session)
    model, policy = status.run_records(run)
    for d in rows:
        for entries in ([], [VALIDATED_15D]):
            before = status.classify(d, model_record=model, run_policy=policy, validated=entries).status
            status.classify(Watched(d), model_record=model, run_policy=policy, validated=entries)
            for word in ("TRADE", "WATCH", "AVOID"):
                d.word = word
                assert (
                    status.classify(d, model_record=model, run_policy=policy, validated=entries).status
                    == before
                )
    assert used - {"word", "overruled_word"} == set(queries.STATUS_FIELDS)


def test_one_nights_classification_is_never_used_for_another_night(db_session, monkeypatch):
    """The same idea on two nights: only the first run recorded the validated model and its plan. The second night's
    idea must stay research, or the gate would count a recommendation nobody validated."""
    from swing_trade_ml.brain.trial_journal import load_sessions
    from swing_trade_ml.core import research_config
    from swing_trade_ml.services.brain_observatory import queries

    good, nights = model_15d(), [START, START + timedelta(days=1)]
    for day in nights:
        make_decision(db_session, make_run(db_session, day, record=good), "PERF02N", record=good, pred=15)
    second = db_session.scalars(select(BrainRun).order_by(BrainRun.as_of.desc()).limit(1)).one()
    second.context = {}
    db_session.flush()
    monkeypatch.setattr(research_config, "validated_models", lambda: (VALIDATED_15D,))
    mine = queries.nightly_sessions(db_session, *nights, live=True, book="paper")
    assert [[i.eligible for i in s.ideas] for s in mine] == [[True], [False]]
    assert mine == load_sessions(db_session, *nights, live=True, trading_days_only=False)


def test_the_packs_three_followed_sets_share_one_scoring_of_the_pool(
    db_session, realistic_cohort, monkeypatch
):
    from swing_trade_ml.services.brain_observatory import baselines, pack

    calls, real = [], baselines.outcomes_for
    for module in (baselines, pack):
        monkeypatch.setattr(
            module, "outcomes_for", lambda *a, **kw: calls.append(1) or real(*a, **kw), raising=False
        )
    shared = pack._practice_baselines(db_session, realistic_cohort.start, realistic_cohort.today)
    assert len(shared["trade_level"]) == 3 and shared["sessions"] > 40
    assert len(calls) == 1

    alone = baselines.trade_level
    monkeypatch.setattr(baselines, "trade_level", lambda *a, **kw: alone(*a, **{**kw, "outcomes": None}))
    assert pack._practice_baselines(db_session, realistic_cohort.start, realistic_cohort.today) == shared
    assert len(calls) > 3  # the second time every set really did score the pool for itself


def test_the_sessions_say_the_same_as_the_trial_journal(db_session, monkeypatch):
    from swing_trade_ml.brain.trial_journal import load_sessions
    from swing_trade_ml.core import research_config
    from swing_trade_ml.services.brain_observatory import queries

    _store_a_run(db_session)
    for entries in ((), (VALIDATED_15D,)):
        monkeypatch.setattr(research_config, "validated_models", lambda e=entries: e)
        mine = queries.nightly_sessions(db_session, START, START, live=True, book="paper")
        theirs = load_sessions(db_session, START, START, live=True, trading_days_only=False)
        assert [(s.day, s.banner, sorted(s.ideas, key=repr)) for s in mine] == [
            (s.day, s.banner, sorted(s.ideas, key=repr)) for s in theirs
        ]
        assert [i.symbol for s in mine for i in s.ideas if i.eligible] == (
            ["PERF02A", "PERF02C"] if entries else []
        )
        assert [i.symbol for s in mine for i in s.ideas if i.blocked] == ["PERF02B"]
