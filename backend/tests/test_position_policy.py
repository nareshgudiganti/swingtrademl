"""#697 L5: a position remembers which policy and which score opened it. Record only.

Synthetic data. Exits, stops, targets, sizes and capital are unchanged: nothing reads the record.
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, select, text

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import ExitReason, SignalType
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.position_policy import PositionPolicy
from swing_trade_ml.db.models.trading import Position, Signal, Strategy
from swing_trade_ml.services import execution, position_policy, risk
from swing_trade_ml.services.exit_policy import exit_policy_for_strategy

BACKEND = Path(__file__).resolve().parents[1]
SRC = BACKEND / "src" / "swing_trade_ml"
TABLE = PositionPolicy.__table__
_TOKEN = iter(range(870_000_000, 870_100_000))


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(execution.notifier, "send_sync", lambda *a, **kw: True)


def _inst(db, symbol="L5SYN"):
    inst = Instrument(instrument_token=next(_TOKEN), tradingsymbol=symbol, exchange="NSE")
    db.add(inst)
    db.flush()
    return inst


def _strat(db, name, strategy_type="ml_swing", **kw):
    s = Strategy(name=name, strategy_type=strategy_type, mode="paper", **kw)
    db.add(s)
    db.flush()
    return s


def _signal(db, strategy, inst, horizon=None, features=None, stop=96.0, target=108.0):
    s = Signal(
        strategy_id=strategy.id,
        instrument_id=inst.id,
        signal_type=SignalType.BUY,
        mode="paper",
        price=100.0,
        stop_loss=stop,
        take_profit=target,
        horizon_days=horizon,
        features=features,
        generated_at=datetime.now(UTC),
    )
    db.add(s)
    db.flush()
    return s


def _open(db, strategy, inst, signal=None, stop=96.0, target=108.0, qty=10):
    return execution._finalize_open_position(
        db, strategy, inst, "paper", qty, 100.0, 1.0, 1.0, stop, target, datetime.now(UTC), signal=signal
    )


def _record(db, position) -> PositionPolicy | None:
    return db.get(PositionPolicy, position.id)


def _brain_decision(db, symbol, horizon, run_id="l5run", policy=None, **kw):
    target, stop, half = policy or (0.08, 0.04, 0.05)
    manifest = {
        "score_model": {"name": "m", "version": "1", "model_id": 7},
        "policy": {"values": {"target_pct": target, "stop_pct": stop, "first_target_pct": half}},
    }
    db.add(
        BrainRun(
            id=run_id,
            kind="nightly",
            book="paper",
            as_of=datetime.now(UTC),
            status="done",
            context={"data_manifest": manifest},
        )
    )
    db.flush()
    d = BrainDecision(
        run_id=run_id, symbol=symbol, kind="idea", word="TRADE", horizon_days=horizon, reasons=["x"], **kw
    )
    db.add(d)
    db.flush()
    return d


def test_a_model_signal_records_the_score_identity_and_the_exit_rules_in_force(db_session):
    inst = _inst(db_session)
    strat = _strat(db_session, "l5_ml")
    signal = _signal(
        db_session, strat, inst, horizon=5, features={"model": "swing_classifier:v9", "probability": 0.9}
    )
    pos = _open(db_session, strat, inst, signal)
    r = _record(db_session, pos)
    assert (r.strategy_type, r.signal_id, r.exit_owner) == ("ml_swing", signal.id, "bot")
    assert (r.model_name, r.model_version, r.score_horizon_days) == ("swing_classifier", "v9", 5)
    # A model strategy has no plan horizon or policy code; nothing is assumed.
    assert (r.plan_horizon_days, r.plan_policy_code, r.brain_decision_id, r.evidence_class) == (None,) * 4
    rules = exit_policy_for_strategy(strat)
    assert (r.stop_price, r.target_price) == (96.0, 108.0)
    assert (r.scale_out_at_pct, r.scale_out_fraction, r.time_stop_days) == (
        rules.scale_out_at_pct,
        rules.scale_out_fraction,
        rules.time_stop_days,
    )


@pytest.mark.parametrize(
    ("horizon", "policy", "code"),
    [
        (5, (0.02, 0.04, None), "h5-policy-v1"),
        (10, (0.06, 0.035, None), "h10-policy-v1"),
        (15, (0.08, 0.04, 0.05), "h15-policy-v1"),
        (10, (0.08, 0.04, 0.05), None),  # numbers that are no approved policy for that horizon
    ],
)
def test_each_horizon_plan_keeps_its_own_identity(db_session, horizon, policy, code):
    inst = _inst(db_session, f"L5H{horizon}")
    strat = _strat(db_session, f"l5_brain_{horizon}", "brain", execution_mode="advisory")
    d = _brain_decision(
        db_session, inst.tradingsymbol, horizon, f"l5-{horizon}", policy, prediction_horizon_days=5
    )
    signal = _signal(db_session, strat, inst, horizon, {"brain_decision_id": d.id, "brain_run_id": d.run_id})
    r = _record(db_session, _open(db_session, strat, inst, signal))
    assert (r.plan_horizon_days, r.score_horizon_days, r.plan_policy_code) == (horizon, 5, code)
    assert (r.brain_run_id, r.brain_decision_id) == (d.run_id, d.id)
    assert (r.model_name, r.model_version, r.model_id) == ("m", "1", 7)
    assert r.evidence_class == "research_experiment"
    assert r.exit_owner == "bot"  # a staged strategy's approved buys are protected by v1's exits


def test_a_brain_reference_for_another_stock_is_not_trusted(db_session):
    inst = _inst(db_session, "L5MINE")
    strat = _strat(db_session, "l5_other", "brain", execution_mode="advisory")
    d = _brain_decision(db_session, "L5THEIRS", 15, prediction_horizon_days=5)
    signal = _signal(db_session, strat, inst, 15, {"brain_decision_id": d.id})
    r = _record(db_session, _open(db_session, strat, inst, signal))
    assert (r.brain_decision_id, r.plan_horizon_days, r.score_horizon_days, r.model_name) == (None,) * 4


def test_a_signal_without_a_model_has_no_score_horizon(db_session):
    inst = _inst(db_session)
    strat = _strat(db_session, "l5_sma", "sma_crossover")
    r = _record(db_session, _open(db_session, strat, inst, _signal(db_session, strat, inst, 15, {"adx": 30})))
    assert (r.score_horizon_days, r.model_name, r.plan_horizon_days) == (None, None, None)


def test_a_hand_recorded_holding_has_no_invented_identity(db_session):
    inst = _inst(db_session)
    strat = _strat(db_session, "l5_manual", execution_mode="advisory")
    pos = execution.manual_open_position(db_session, strat, inst, 3, 100.0)
    r = _record(db_session, pos)
    assert r.exit_owner == "owner"
    assert (r.signal_id, r.model_name, r.score_horizon_days, r.plan_horizon_days) == (None,) * 4


def test_adding_to_a_position_never_rewrites_or_invents_its_identity(db_session):
    inst = _inst(db_session)
    strat = _strat(db_session, "l5_add")
    first = _open(db_session, strat, inst, _signal(db_session, strat, inst, 5, {"model": "a:v1"}))
    again = _open(db_session, strat, inst, _signal(db_session, strat, inst, 10, {"model": "b:v1"}))
    assert again.id == first.id and _record(db_session, first).score_horizon_days == 5

    # A position opened before L5 stays unrecorded: a later add did not open it.
    other = _inst(db_session, "L5OLD")
    old = Position(
        strategy_id=strat.id,
        instrument_id=other.id,
        mode="paper",
        status="OPEN",
        quantity=1,
        entry_price=100.0,
        entry_at=datetime.now(UTC),
    )
    db_session.add(old)
    db_session.flush()
    _open(db_session, strat, other, _signal(db_session, strat, other, 15))
    assert _record(db_session, old) is None


def test_a_failed_identity_write_never_loses_the_position(db_session, monkeypatch):
    def broken(**kwargs):
        raise RuntimeError("no table")

    monkeypatch.setattr(position_policy, "PositionPolicy", broken)
    inst = _inst(db_session)
    pos = _open(db_session, _strat(db_session, "l5_broken"), inst)
    assert db_session.get(Position, pos.id).quantity == 10
    assert db_session.execute(select(PositionPolicy)).first() is None


def test_a_database_error_in_the_identity_write_is_contained(db_session):
    inst = _inst(db_session)
    strat = _strat(db_session, "l5_dberr")
    signal = _signal(db_session, strat, inst, 5, {"model": "x" * 300 + ":v1"})
    pos = _open(db_session, strat, inst, signal)
    db_session.expire_all()
    assert db_session.get(Position, pos.id).quantity == 10


def test_policies_on_one_stock_do_not_leak_into_each_other(db_session):
    """Synthetic isolation: one stock, three strategies, three records, three separate positions."""
    inst = _inst(db_session)
    opened = {}
    for horizon in (5, 10, 15):
        strat = _strat(db_session, f"l5_iso_{horizon}", params={"time_stop_days": horizon * 2})
        signal = _signal(
            db_session,
            strat,
            inst,
            horizon,
            {"model": f"synthetic_{horizon}d:v1"},
            stop=100 - horizon / 5,
            target=100 + horizon,
        )
        opened[horizon] = _open(db_session, strat, inst, signal, 100 - horizon / 5, 100 + horizon)
    assert len({p.id for p in opened.values()}) == 3
    for horizon, pos in opened.items():
        r = _record(db_session, pos)
        assert (r.score_horizon_days, r.time_stop_days) == (horizon, horizon * 2)
        assert (r.stop_price, r.target_price) == (pos.stop_loss, pos.take_profit)


def test_exits_follow_the_position_and_strategy_never_the_record(db_session):
    """Rewriting the record changes no exit answer: the 30-day default and the position's own levels rule."""
    inst = _inst(db_session)
    strat = _strat(db_session, "l5_exits")
    pos = _open(db_session, strat, inst, _signal(db_session, strat, inst, 5))
    r = _record(db_session, pos)
    r.plan_horizon_days, r.time_stop_days, r.stop_price, r.target_price = 5, 1, 99.9, 100.1
    db_session.flush()
    policy = exit_policy_for_strategy(strat)
    now = pos.entry_at + timedelta(days=29)
    assert execution.exit_reason_for(pos, 100.5, policy, now) is None
    assert execution.exit_reason_for(pos, 96.0, policy, now) == ExitReason.STOP_LOSS_HIT
    assert execution.exit_reason_for(pos, 108.0, policy, now) == ExitReason.TARGET_HIT
    later = pos.entry_at + timedelta(days=30)
    assert execution.exit_reason_for(pos, 100.5, policy, later) == ExitReason.TIME_STOP


def test_only_the_entry_path_knows_the_record_exists():
    """Exit, sizing, limit and capital code must not read it. Reading it is a trading change."""
    users = {
        p.relative_to(SRC).as_posix()
        for p in SRC.rglob("*.py")
        if "PositionPolicy" in p.read_text("utf-8") or "position_policy" in p.read_text("utf-8")
    }
    assert users == {
        "db/models/__init__.py",
        "db/models/position_policy.py",
        "api/v1/endpoints/brain.py",  # #697 T3: shows a holding's own plan length (display only)
        "api/v1/endpoints/portfolio.py",  # C4: reads scale_out_at_pct via the service, display only; no exit use
        "services/identity/daily.py",  # #390 S2: read-only provenance check (agree/disagree); no exit, sizing or limit use
        "services/execution.py",
        "services/position_policy.py",
    }
    source = (SRC / "services" / "execution.py").read_text("utf-8")
    assert source.count("position_policy.") == 1


def test_capital_is_shared_and_duplicate_check_is_per_strategy(db_session):
    """The documented boundary, as it is today: one account per mode; each strategy owns its positions."""
    inst = _inst(db_session)
    five, fifteen = _strat(db_session, "l5_cap_5"), _strat(db_session, "l5_cap_15")
    _open(db_session, five, inst)
    assert risk.has_open_position(db_session, "paper", inst.id, strategy_id=five.id)
    assert not risk.has_open_position(db_session, "paper", inst.id, strategy_id=fifteen.id)
    _open(db_session, fifteen, inst)
    assert risk.open_position_count(db_session, "paper") == 2
    assert settings.TRADING_MODE == "paper"


def test_migration_adds_one_table_and_downgrades_cleanly(db_engine):
    path = next((BACKEND / "alembic" / "versions").glob("*_position_policies.py"))
    spec = importlib.util.spec_from_file_location("pospolicy_mig", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert (mig.revision, mig.down_revision) == ("pospolicy01", "brainhzout01")
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    assert len(ScriptDirectory.from_config(config).get_heads()) == 1

    with db_engine.connect() as connection:
        transaction = connection.begin()
        try:
            connection.execute(text('CREATE SCHEMA "mig_pospolicy_test"'))
            connection.execute(text('SET LOCAL search_path TO "mig_pospolicy_test"'))
            connection.execute(text("CREATE TABLE positions (id bigint primary key)"))
            connection.execute(text("INSERT INTO positions VALUES (1)"))
            tables = lambda: set(inspect(connection).get_table_names(schema="mig_pospolicy_test"))  # noqa: E731
            with Operations.context(MigrationContext.configure(connection)):
                mig.upgrade()
            created = inspect(connection).get_columns(mig.TABLE, schema="mig_pospolicy_test")
            assert {c["name"]: c["nullable"] for c in created} == {c.name: c.nullable for c in TABLE.columns}
            with Operations.context(MigrationContext.configure(connection)):
                mig.downgrade()
            assert tables() == {"positions"}
            assert connection.execute(text("SELECT id FROM positions")).scalar_one() == 1
        finally:
            transaction.rollback()


def test_a_long_term_signal_never_records_its_setting_as_the_forecast_horizon(db_session):
    inst = _inst(db_session)
    strat = _strat(db_session, "l5_longterm", strategy_type="long_term_value")
    signal = _signal(db_session, strat, inst, horizon=90, features={"model": "long_term_value:v2"})
    r = _record(db_session, _open(db_session, strat, inst, signal))
    assert (r.model_name, r.model_version, r.score_horizon_days) == ("long_term_value", "v2", None)


# --- #697 T3: a holding's own horizon, for display only -------------------------------------------------


def test_a_holdings_own_plan_length_is_shown_from_its_record(db_session):
    inst = _inst(db_session, "T3SYN")
    brain = _strat(db_session, "t3_brain", strategy_type="brain")
    decision = _brain_decision(db_session, "T3SYN", 10, run_id="t3run", policy=(0.06, 0.035, 0.04))
    signal = _signal(db_session, brain, inst, features={"brain_decision_id": decision.id})
    _open(db_session, brain, inst, signal=signal)
    assert position_policy.plan_horizon(db_session, "paper", "T3SYN") == {"days": 10, "recorded": True}


def test_no_record_or_no_plan_is_not_recorded_never_fifteen(db_session):
    inst = _inst(db_session, "T3NONE")
    other = _strat(db_session, "t3_ml")
    assert position_policy.plan_horizon(db_session, "paper", "T3NONE") == {"days": None, "recorded": False}
    _open(db_session, other, inst)  # an old-style position: a record, but no plan horizon
    assert position_policy.plan_horizon(db_session, "paper", "T3NONE") == {"days": None, "recorded": False}


def test_two_brain_positions_with_different_plans_are_not_guessed(db_session):
    inst = _inst(db_session, "T3TWO")
    for name, horizon, run_id in (("t3_a", 5, "t3ra"), ("t3_b", 15, "t3rb")):
        strat = _strat(db_session, name, strategy_type="brain")
        policy = (0.02, 0.04, None) if horizon == 5 else None
        decision = _brain_decision(db_session, "T3TWO", horizon, run_id=run_id, policy=policy)
        signal = _signal(db_session, strat, inst, features={"brain_decision_id": decision.id})
        _open(db_session, strat, inst, signal=signal)
    assert position_policy.plan_horizon(db_session, "paper", "T3TWO") == {"days": None, "recorded": False}


def test_the_track_route_carries_the_plan_length(client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    inst = _inst(db_session, "T3API")
    brain = _strat(db_session, "t3_api", strategy_type="brain")
    decision = _brain_decision(db_session, "T3API", 5, run_id="t3api", policy=(0.02, 0.04, None))
    signal = _signal(db_session, brain, inst, features={"brain_decision_id": decision.id})
    _open(db_session, brain, inst, signal=signal)
    db_session.commit()
    body = client.get("/api/v1/brain/track/t3api", headers={"X-API-Key": "test-api-key"}).json()
    assert body["plan_horizon"] == {"days": 5, "recorded": True}
    body = client.get("/api/v1/brain/track/nothing", headers={"X-API-Key": "test-api-key"}).json()
    assert body["plan_horizon"] == {"days": None, "recorded": False}
