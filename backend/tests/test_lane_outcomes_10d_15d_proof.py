# ruff: noqa: E501, N812 (long test sentences; S is the service alias)
"""Workstream B2 (#218): synthetic proof that the 10-session and 15-session shadow-lane slots score outcomes
at exactly their own horizon, and that target, stop, half-out and time exit each happen.

Gap this fills (see the B0 list in the PR): the existing lane tests prove 10D target/stop/time and one 15D
half-out-then-time case, but not 15D target, 15D stop, 15D half-out-then-stop/target, the 15D maturity
boundary, the mid-cap 15D slot, or that the 10D rule has NO half-out.

Synthetic candles and a fixture model only, in the rolled-back test transaction. `LANE_SHADOW_ENABLED` is never
switched on: the lane service is called directly. Nothing here touches a production setting or a model role.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from itertools import count
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
from sqlalchemy import func, select

import swing_trade_ml.brain.ten_day  # noqa: F401  (first: replay_scoring has an import cycle that only resolves from here)

from swing_trade_ml.brain.replay_scoring import CostStress, strict_score  # isort: skip
from swing_trade_ml.core.config import settings
from swing_trade_ml.db.models.lane_shadow import LaneOutcome, LanePick
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.shadow_lanes import lane_service as S

IST = ZoneInfo("Asia/Kolkata")
SIGNAL = date(2026, 9, 1)  # a Tuesday
NOW = datetime(2026, 9, 1, 13, 30, tzinfo=UTC)  # 19:00 IST: session closed, next open not yet
_tok = count(915_000_000)

# slot key, horizon, fixture model name (a prefix the slot accepts), universe group
SLOTS = [
    ("10d-large", 10, "td_h10_fixture", "large"),
    ("15d-large", 15, "sl1_S0_fixture", "large"),
    ("15d-midcap", 15, "sl1_S0M_fixture", "mid"),
]
RULE = {10: (0.06, 0.035, None), 15: (0.08, 0.04, 0.05)}
STRESS = CostStress(extra_slip=0.0005)


def sessions(n: int) -> list[date]:
    out, d = [], SIGNAL
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def flat(days, px=100.0):
    return dict.fromkeys(days, (px, px, px, px))


def bars_df(bars: dict) -> pd.DataFrame:
    return pd.DataFrame(
        [{"day": d, "open": o, "high": h, "low": lo, "close": c} for d, (o, h, lo, c) in sorted(bars.items())]
    )


def _instrument(db, symbol: str) -> Instrument:
    inst = Instrument(instrument_token=next(_tok), tradingsymbol=symbol, exchange="NSE", is_active=True)
    db.add(inst)
    db.flush()
    return inst


def _add_candles(db, inst, bars: dict) -> None:
    for d, (o, h, lo, c) in bars.items():
        ts = datetime(d.year, d.month, d.day, tzinfo=IST)
        db.add(
            Candle(instrument_id=inst.id, interval="day", ts=ts, open=o, high=h, low=lo, close=c, volume=1000)
        )
    db.flush()


def _model(db, name: str, horizon: int) -> MLModel:
    m = MLModel(
        name=name,
        version="v1",
        algorithm="lightgbm",
        status="TRAINED",
        prediction_horizon_days=horizon,
        feature_names=["a"],
        training_symbols=["X"],
    )
    db.add(m)
    db.flush()
    return m


def build(db, slot: str, horizon: int, name: str, group: str, scenarios: dict[str, dict]):
    """One fixture model, one signal day, one stock per scenario. `scenarios[symbol]` replaces some window days
    (index 0 = the entry session = holding session 1). Returns the window (the `horizon` sessions after signal)."""
    days = sessions(horizon + 1)
    window = days[1:]
    _add_candles(db, _instrument(db, settings.BENCHMARK_INDEX_SYMBOL), flat(days))
    symbols = list(scenarios)
    for sym in symbols:
        bars = flat(window)
        for index, bar in scenarios[sym].items():
            bars[window[index]] = bar
        _add_candles(db, _instrument(db, sym), bars)
    model = _model(db, name, horizon)
    scores = {s: 0.9 - i / 100 for i, s in enumerate(symbols)}
    S.record_day(
        db,
        model,
        slot,
        {group: symbols},
        SIGNAL,
        NOW,
        scorer=lambda db_, inst, m_, day: scores.get(inst.tradingsymbol),
    )
    return window


def _outcomes(db) -> dict[str, LaneOutcome]:
    rows = db.execute(select(LanePick, LaneOutcome).join(LaneOutcome, LaneOutcome.pick_id == LanePick.id))
    return {p.symbol: o for p, o in rows}


def _expected_net(window, horizon: int, override: dict) -> float:
    target, stop, half = RULE[horizon]
    bars = flat(window)
    for index, bar in override.items():
        bars[window[index]] = bar
    return strict_score(
        bars_df(bars), horizon=horizon, target=target, stop=stop, half_out=half, stress=STRESS
    ).net_return


# a bar that reaches each level of the +/- rule from a flat 100 entry (fills are 0.1% worse, so levels sit a hair higher)
def target_bar(horizon: int):
    return (100.0, 107.0 if horizon == 10 else 109.0, 100.0, 106.0 if horizon == 10 else 108.0)


STOP_BAR = (100.0, 100.0, 95.0, 96.0)
HALF_BAR = (100.0, 105.6, 100.0, 101.0)  # +5.6%: past the 15D half-out (+5%), below both targets (+6% / +8%)


@pytest.mark.parametrize(("slot", "horizon", "name", "group"), SLOTS)
def test_an_outcome_matures_on_exactly_the_horizon_session_and_not_one_session_earlier(
    db_session, slot, horizon, name, group
):
    window = build(db_session, slot, horizon, name, group, {"AAA": {}})
    assert len(window) == horizon
    assert S.evaluate_matured(db_session, window[horizon - 2])["outcomes"] == 0  # one session short
    assert db_session.scalar(select(func.count()).select_from(LaneOutcome)) == 0
    assert S.evaluate_matured(db_session, window[horizon - 1])["outcomes"] == 1  # the horizon-th session
    out = _outcomes(db_session)["AAA"]
    assert out.matured_day == window[horizon - 1]
    assert (out.status, out.sessions_held, out.exit_day) == ("timeout", horizon, window[horizon - 1])
    assert S.evaluate_matured(db_session, window[horizon - 1])["outcomes"] == 0  # one outcome each, ever
    assert settings.LANE_SHADOW_ENABLED is False


@pytest.mark.parametrize(("slot", "horizon", "name", "group"), SLOTS)
def test_target_stop_and_time_exit_each_happen_at_this_slots_own_levels(
    db_session, slot, horizon, name, group
):
    scenarios = {
        "TGT": {3: target_bar(horizon)},
        "STP": {2: STOP_BAR},
        "TIM": {},
    }
    window = build(db_session, slot, horizon, name, group, scenarios)
    assert S.evaluate_matured(db_session, window[-1])["outcomes"] == 3
    got = _outcomes(db_session)
    assert (got["TGT"].status, got["TGT"].exit_day, got["TGT"].sessions_held) == ("target", window[3], 4)
    assert (got["STP"].status, got["STP"].exit_day, got["STP"].sessions_held) == ("stop", window[2], 3)
    assert (got["TIM"].status, got["TIM"].exit_day, got["TIM"].sessions_held) == (
        "timeout",
        window[-1],
        horizon,
    )
    assert got["TGT"].net_return > 0 > got["STP"].net_return
    for sym, override in scenarios.items():
        assert got[sym].net_return == pytest.approx(_expected_net(window, horizon, override))
    # the stop is checked before the target: a session touching both counts as the stop, and is flagged
    assert not got["TGT"].ambiguous and not got["STP"].ambiguous


@pytest.mark.parametrize(("slot", "horizon", "name", "group"), SLOTS)
def test_a_session_touching_target_and_stop_counts_as_the_stop_and_is_flagged(
    db_session, slot, horizon, name, group
):
    window = build(db_session, slot, horizon, name, group, {"BOTH": {1: (100.0, 110.0, 90.0, 100.0)}})
    S.evaluate_matured(db_session, window[-1])
    out = _outcomes(db_session)["BOTH"]
    assert out.status == "stop" and out.ambiguous and out.exit_day == window[1]


@pytest.mark.parametrize(("slot", "name", "group"), [(s, n, g) for s, h, n, g in SLOTS if h == 15])
def test_15d_half_out_is_part_of_the_rule_and_the_10d_rule_has_none(db_session, slot, name, group):
    scenarios = {
        "HALF_STOP": {2: HALF_BAR, 6: STOP_BAR},
        "HALF_TGT": {2: HALF_BAR, 6: target_bar(15)},
        "HALF_TIME": {2: HALF_BAR},
    }
    window = build(db_session, slot, 15, name, group, scenarios)
    S.evaluate_matured(db_session, window[-1])
    got = _outcomes(db_session)
    assert (got["HALF_STOP"].status, got["HALF_STOP"].exit_day) == ("stop", window[6])
    assert (got["HALF_TGT"].status, got["HALF_TGT"].exit_day) == ("target", window[6])
    assert (got["HALF_TIME"].status, got["HALF_TIME"].exit_day) == ("timeout", window[-1])
    for sym, override in scenarios.items():
        assert got[sym].net_return == pytest.approx(_expected_net(window, 15, override))
    # selling half at +5% earlier makes a later stop lose LESS than the same stop with no half-out
    bars = flat(window)
    bars[window[6]] = STOP_BAR
    no_half = strict_score(
        bars_df(bars), horizon=15, target=0.08, stop=0.04, half_out=None, stress=STRESS
    ).net_return
    assert got["HALF_STOP"].net_return > no_half


def test_the_10d_slot_ignores_a_5_percent_spike_because_it_has_no_half_out(db_session):
    # the same +5.6% high that triggers the 15D half-out changes nothing for 10D: a flat close still times out
    window = build(
        db_session, "10d-large", 10, "td_h10_fixture", "large", {"SPIKE": {2: HALF_BAR}, "FLAT": {}}
    )
    S.evaluate_matured(db_session, window[-1])
    got = _outcomes(db_session)
    assert got["SPIKE"].status == "timeout"
    # flat-close exit; the spike only moves the day's high/close, so the 10D result is the exit-day close, not a half sale
    bars = flat(window)
    bars[window[2]] = HALF_BAR
    expected = strict_score(
        bars_df(bars), horizon=10, target=0.06, stop=0.035, half_out=None, stress=STRESS
    ).net_return
    assert got["SPIKE"].net_return == pytest.approx(expected)
    assert got["FLAT"].net_return == pytest.approx(_expected_net(window, 10, {}))
