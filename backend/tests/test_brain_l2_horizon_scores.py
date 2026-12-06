"""#697 L2: each horizon's own score, from a model of exactly that horizon, through ml/scoring.score_stock.

Synthetic candles and models. Only with BRAIN_MULTI_HORIZON on; the experiment's own opinions and decisions
never change; a horizon with no matching model is missing, never borrowed.
"""

from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import UTC
from pathlib import Path

import pytest

from brain_fakes import (
    FakeReader,
    allow_all_risk_gate,
    fresh_quality,
    make_module,
    normal_market_judge,
    registry,
    request,
)
from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain import horizon_scores
from swing_trade_ml.brain.module import Step
from swing_trade_ml.brain.modules.m08_decide.module import DecisionEngine
from swing_trade_ml.brain.reader import DatedReader
from swing_trade_ml.brain.runner import execute
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import ModelStatus
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.ml import market_context, scoring
from swing_trade_ml.ml.features import FEATURE_COLUMNS
from test_scoring_parity_616 import _bundle, _context, _ohlcv

SYMBOL = "L2STOCK"
REAL_GET_BUNDLE = scoring._get_bundle
STOCK = _ohlcv(31, n=450)
LAST = STOCK["ts"].iloc[-1].to_pydatetime()


@pytest.fixture()
def world(db_session, monkeypatch, tmp_path):
    market_context.clear_cache()
    scoring.clear_cache()
    inst = Instrument(
        instrument_token=697_000_002, exchange="NSE", tradingsymbol=SYMBOL, name=SYMBOL, is_active=True
    )
    db_session.add(inst)
    db_session.flush()
    db_session.add_all(
        Candle(
            instrument_id=inst.id,
            interval="day",
            ts=r.ts.to_pydatetime(),
            open=r.open,
            high=r.high,
            low=r.low,
            close=r.close,
            volume=int(r.volume),
        )
        for r in STOCK.itertuples()
    )
    db_session.flush()
    bundle, ctx = _bundle(), _context(450)
    monkeypatch.setattr(scoring, "_get_bundle", lambda m: bundle)

    def bound(frame, upto):
        return frame if upto is None else frame[frame["ts"] <= upto].reset_index(drop=True)

    for name, frame in (("load_index_candles", ctx.index), ("load_vix_candles", ctx.vix)):
        monkeypatch.setattr(scoring, name, lambda db, interval, upto=None, f=frame: bound(f, upto))
    monkeypatch.setattr(
        scoring, "load_sector_candles", lambda db, s, interval, upto=None: bound(ctx.sector, upto)
    )
    monkeypatch.setattr(
        scoring, "load_market_breadth", lambda db, interval, upto=None: bound(ctx.breadth, upto)
    )

    def model(name, horizon, **changes):
        path = tmp_path / f"{name}.joblib"
        path.write_bytes(name.encode())
        values = {
            "name": name,
            "version": "v1",
            "algorithm": "logreg",
            "status": ModelStatus.ACTIVE,
            "feature_names": list(FEATURE_COLUMNS),
            "training_symbols": [SYMBOL],
            "artifact_path": str(path),
            "label_kind": "barrier",
            "prediction_horizon_days": horizon,
            "target_return_pct": 0.06,
            "stop_return_pct": 0.035,
            "metrics": {"artifact_sha256": hashlib.sha256(name.encode()).hexdigest()},
        }
        row = MLModel(**{**values, **changes})
        db_session.add(row)
        db_session.flush()
        return row

    return inst, model


def read(db, as_of=LAST, live=True) -> dict[int, c.Opinion]:
    got = DatedReader(db, as_of=as_of, live=live).horizon_scores((SYMBOL, "NOSUCH"))
    return {o.horizon_days: o for o in got}


def test_each_horizon_is_scored_by_its_own_model(db_session, world):
    inst, model = world
    five, ten, fifteen = model("l2five", 5), model("l2ten", 10), model("l2fifteen", 15)
    got = read(db_session)
    assert sorted(got) == [5, 10, 15]
    assert [got[h].model_id for h in (5, 10, 15)] == [five.id, ten.id, fifteen.id]
    expected = scoring.score_stock(db_session, inst, ten, as_of=LAST).probability
    o = got[10]
    assert (o.source, o.symbol, o.probability) == ("model", SYMBOL, expected)
    assert o.threshold == settings.ML_MIN_CONFIDENCE
    assert (o.model_name, o.model_version, o.label_kind) == ("l2ten", "v1", "barrier")
    assert (o.target_pct, o.stop_pct) == (0.06, 0.035)
    c.validate_record(o)


def test_a_horizon_without_a_matching_model_is_missing_never_borrowed(db_session, world):
    _, model = world
    five = model("l2five", 5)
    model("l2trained", 10, status=ModelStatus.TRAINED)  # research: not activated, so not used
    model("l2other", 15, training_symbols=["SOMEOTHER"])  # not this stock's model
    got = read(db_session)
    assert list(got) == [5] and got[5].model_id == five.id


def test_two_active_models_for_one_stock_and_horizon_give_no_score(db_session, world):
    _, model = world
    model("l2a", 5)
    model("l2b", 5)
    assert read(db_session) == {}


def test_only_a_file_matching_its_recorded_hash_is_scored(db_session, world, tmp_path):
    _, model = world
    path = tmp_path / "m.joblib"
    path.write_bytes(b"changed")
    original, changed = (hashlib.sha256(data).hexdigest() for data in (b"original", b"changed"))
    model("l2bad", 5, artifact_path=str(path), metrics={"artifact_sha256": original})
    model("l2gone", 10, artifact_path=str(tmp_path / "gone"), metrics={"artifact_sha256": changed})
    model("l2good", 15, artifact_path=str(path), metrics={"artifact_sha256": changed})
    assert list(read(db_session)) == [15]


def test_a_file_with_no_recorded_hash_or_no_file_is_not_scored(db_session, world, tmp_path):
    _, model = world
    model("l2nohash", 5, metrics={})
    model("l2nofile", 10, artifact_path=str(tmp_path / "gone"), metrics={})
    model("l2nopath", 15, artifact_path=None)
    assert read(db_session) == {}


def test_only_one_model_is_held_in_memory_at_a_time(db_session, world, monkeypatch):
    _, model = world
    for name, horizon in (("l2five", 5), ("l2ten", 10), ("l2fifteen", 15)):
        model(name, horizon)
    held, bundle = [], _bundle()

    def load(path):
        held.append(len(scoring._bundle_cache))  # models already in memory when this one loads
        return bundle

    monkeypatch.setattr(scoring, "_get_bundle", REAL_GET_BUNDLE)
    monkeypatch.setattr(scoring, "load_artifact", load)
    assert sorted(read(db_session)) == [5, 10, 15]
    assert held == [0, 0, 0] and scoring._bundle_cache == {}


def test_nothing_after_as_of_is_read(db_session, world):
    inst, model = world
    five = model("l2five", 5)
    cut = STOCK["ts"].iloc[-30].to_pydatetime()
    seen = scoring.score_stock(db_session, inst, five, as_of=cut)
    assert seen.ts.astimezone(UTC) == cut
    assert read(db_session, as_of=cut)[5].probability == seen.probability


def test_a_replay_gets_no_score_from_todays_models(db_session, world):
    _, model = world
    model("l2five", 5)
    assert read(db_session, live=False) == {}


def test_no_model_status_changes_and_the_bundle_cache_is_released(db_session, world):
    _, model = world
    rows = [model("l2five", 5), model("l2trained", 10, status=ModelStatus.TRAINED)]
    scoring._bundle_cache[(-1, "x")] = {}
    read(db_session)
    assert scoring._bundle_cache == {} and not db_session.dirty
    assert [r.status for r in rows] == [ModelStatus.ACTIVE, ModelStatus.TRAINED]


# --- one run ------------------------------------------------------------------


def _opinion(horizon, score=0.9) -> c.Opinion:
    return c.Opinion(
        source="model",
        symbol="ABC",
        stance=0.8,
        confidence=0.8,
        reasons=("x",),
        probability=score,
        threshold=0.6,
        horizon_days=horizon,
        model_id=90 + horizon,
        model_name=f"m{horizon}",
        model_version="v1",
        label_kind="barrier",
        target_pct=0.06,
        stop_pct=0.035,
    )


class Scored(FakeReader):
    def __init__(self, scores=(), fail=False, **kwargs):
        super().__init__(symbols=("ABC",), probabilities={"ABC": 0.7}, **kwargs)
        self.scores, self.fail, self.asked = scores, fail, []

    def horizon_scores(self, symbols):
        self.asked.append(tuple(symbols))
        if self.fail:
            raise RuntimeError("boom")
        return self.scores


def _run(reader, multi=True):
    reg = registry(fresh_quality(), normal_market_judge(), allow_all_risk_gate(), DecisionEngine)
    return execute(replace(request(universe=("ABC",)), multi_horizon=multi), reader, reg, {})


def test_the_switch_off_never_asks_for_horizon_scores():
    reader = Scored((_opinion(10),))
    ctx = _run(reader, multi=False)
    assert reader.asked == [] and ctx.horizon_opinions == {} and ctx.horizon_decisions == {}


def test_horizon_scores_feed_the_records_and_never_the_experiment():
    off = _run(Scored((_opinion(10),)), multi=False)
    reader = Scored((_opinion(10), _opinion(15, 0.3)))
    on = _run(reader)
    assert reader.asked == [("ABC",)]
    assert (on.opinions, on.decisions, on.verdicts) == (off.opinions, off.decisions, off.verdicts)
    ten = on.horizon_decisions["ABC", 10]
    assert (ten.model_name, ten.score, ten.prediction_horizon_days) == ("m10", 0.9, 10)
    assert on.horizon_decisions["ABC", 15].score == 0.3


def test_a_horizon_reader_score_wins_over_the_fallback_model_of_the_same_horizon():
    ctx = _run(Scored((_opinion(5, 0.4),)))  # FAKE_MODEL, the fallback's, is a 5-session model too
    assert ctx.horizon_decisions["ABC", 5].model_name == "m5"
    assert ctx.opinions[0].model_name == "swing_classifier"


def _states(ctx, symbol="ABC") -> list[str]:
    return [ctx.horizon_decisions[symbol, h].state for h in (5, 10, 15)]


def test_a_failing_horizon_reader_never_breaks_the_run_and_every_horizon_is_missing():
    ctx = _run(Scored(fail=True))
    assert ctx.decisions["ABC"] == _run(Scored(), multi=False).decisions["ABC"]
    assert _states(ctx) == ["missing"] * 3  # not the fallback's 5-session score


@pytest.mark.parametrize("case", ["no_model", "two_models", "bad_file", "untrained_stock", "short", "error"])
def test_a_refused_horizon_is_missing_in_the_whole_run(db_session, world, monkeypatch, case):
    """The experiment's fallback has a 5-session score for the stock; it must not take the refused record."""
    _, model = world
    as_of = LAST
    if case == "two_models":
        model("l2a", 5)
        model("l2b", 5)
    elif case == "bad_file":
        model("l2a", 5, metrics={"artifact_sha256": "0" * 64})
    elif case == "untrained_stock":
        model("l2a", 5, training_symbols=["SOMEOTHER"])
    elif case != "no_model":
        model("l2a", 5)
    if case == "short":
        as_of = STOCK["ts"].iloc[200].to_pydatetime()
    if case == "error":

        def boom(*args, **kwargs):
            raise RuntimeError("boom")

        monkeypatch.setattr(scoring, "score_stock", boom)
    reader = FakeReader(symbols=(SYMBOL,), probabilities={SYMBOL: 0.9})
    reader.db = db_session
    reader.horizon_scores = DatedReader(db_session, as_of=as_of, live=True).horizon_scores
    reg = registry(fresh_quality(), normal_market_judge(), allow_all_risk_gate(), DecisionEngine)
    ctx = execute(replace(request(universe=(SYMBOL,)), multi_horizon=True), reader, reg, {})
    assert ctx.opinions[0].model_name == "swing_classifier"  # the experiment still has its own score
    assert _states(ctx, SYMBOL) == ["missing"] * 3
    five = ctx.horizon_decisions[SYMBOL, 5]
    assert (five.score, five.model_name, five.decision) == (None, None, None)


def test_the_exact_model_score_beats_the_combined_view_in_the_record_only():
    combined = replace(_opinion(15, 0.2), source="combined", model_name="brain_meta")
    m06 = make_module(
        "M99", Step.REASON, writes=("Opinion@1",), run=lambda view: c.Contribution(opinions=(combined,))
    )

    def go(multi, scores):
        reg = registry(fresh_quality(), normal_market_judge(), m06, allow_all_risk_gate(), DecisionEngine)
        req = replace(request(universe=("ABC",)), multi_horizon=multi)
        return execute(req, Scored(scores), reg, {})

    off, on = go(False, ()), go(True, (_opinion(15, 0.9),))
    record = on.horizon_decisions["ABC", 15]
    assert (record.model_name, record.score, record.source) == ("m15", 0.9, "model")
    assert (on.opinions, on.decisions, on.verdicts) == (off.opinions, off.decisions, off.verdicts)
    assert go(True, ()).horizon_decisions["ABC", 15].state == "missing"  # no exact model: not the combined


def test_a_replay_keeps_the_earlier_horizon_behaviour():
    reader = Scored()
    reader.asof_model = object()
    reg = registry(fresh_quality(), normal_market_judge(), allow_all_risk_gate(), DecisionEngine)
    ctx = execute(replace(request(universe=("ABC",), live=False), multi_horizon=True), reader, reg, {})
    assert reader.asked == [] and ctx.horizon_decisions["ABC", 5].model_name == "swing_classifier"


def test_an_invalid_horizon_score_is_dropped_alone():
    ctx = _run(Scored((_opinion(10, float("nan")), _opinion(15))))
    assert ctx.horizon_decisions["ABC", 10].state == "missing"
    assert ctx.horizon_decisions["ABC", 15].score == 0.9


def test_a_reader_without_horizon_scores_is_left_alone():
    ctx = _run(FakeReader(symbols=("ABC",)))
    horizon_scores.attach(ctx)
    assert ctx.horizon_opinions == {}


# --- the running experiment ---------------------------------------------------


def test_the_h05_pins_still_match_and_the_lane_imports():
    import importlib

    from swing_trade_ml.brain.lanes import h05_protocol
    from swing_trade_ml.brain.lanes.h05_features import feature_code_sha256

    assert feature_code_sha256() == h05_protocol.FEATURE_CODE_SHA256
    lanes = Path(h05_protocol.__file__).parent
    names = sorted(p.stem for p in lanes.glob("h05_*.py"))
    assert names
    for name in names:
        importlib.import_module(f"swing_trade_ml.brain.lanes.{name}")
