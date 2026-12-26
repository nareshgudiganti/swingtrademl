"""V2-M05-T04: the Observatory scale test must refuse anything that is not its own local scratch database
and a local paper-mode server, and must judge its own numbers by the approved budgets."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
_spec = importlib.util.spec_from_file_location("obs_scale_test", SCRIPTS / "obs_scale_test.py")
tool = importlib.util.module_from_spec(_spec)
sys.modules["obs_scale_test"] = tool
_spec.loader.exec_module(tool)


@pytest.mark.parametrize(
    "name",
    [
        "swing_trade_ml",
        "swing_trade_ml_test",
        "swing_trade_ml_dev349_test",
        "swing_trade_ml_obs_scale",
        "swing_trade_ml_obs_scale_test?host=x",
        'swing_trade_ml_obs_scale_test"; drop database x; --',
        "postgres",
    ],
)
def test_only_its_own_scratch_database_is_accepted(name):
    with pytest.raises(SystemExit):
        tool.scratch_name(name)


def test_the_default_and_a_named_scratch_database_are_accepted():
    assert tool.scratch_name(None) == "swing_trade_ml_obs_scale_test"
    assert tool.scratch_name("swing_trade_ml_obs_scale_b1_test") == "swing_trade_ml_obs_scale_b1_test"
    url = tool.db_url("swing_trade_ml_obs_scale_test")
    assert "@127.0.0.1:" in url and url.endswith("/swing_trade_ml_obs_scale_test")


@pytest.mark.parametrize(
    "url",
    ["https://swingtrademl.com", "http://203.0.113.5:8041", "http://127.0.0.1:8000", "http://localhost:5173"],
)
def test_non_local_or_owner_dev_urls_are_refused(url):
    with pytest.raises(SystemExit):
        tool.assert_local_url(url)


@pytest.mark.parametrize(
    ("code", "body"),
    [
        (200, {"trading_mode": "live", "live_trading_enabled": False}),
        (200, {"trading_mode": "paper", "live_trading_enabled": True}),
        (200, {"trading_mode": "paper"}),
        (200, {}),
        (500, {"trading_mode": "paper", "live_trading_enabled": False}),
    ],
)
def test_a_server_that_is_not_plainly_in_paper_mode_is_refused(code, body):
    with pytest.raises(SystemExit):
        tool.assert_paper(code, body)


def test_a_paper_server_is_accepted():
    tool.assert_paper(200, {"trading_mode": "paper", "live_trading_enabled": False})


def test_the_environment_is_forced_to_paper_and_the_scratch_database(monkeypatch):
    env = {"TRADING_MODE": "live", "ALLOW_LIVE_TRADING": "true", "KITE_API_KEY": "x", "DATABASE_URL": "y"}
    tool.pin(env, "swing_trade_ml_obs_scale_test")
    assert env["TRADING_MODE"] == "paper" and env["ALLOW_LIVE_TRADING"] == "false"
    assert env["KITE_API_KEY"] == "" and env["ENABLE_SCHEDULER"] == "false"
    assert env["DATABASE_URL"] == tool.db_url("swing_trade_ml_obs_scale_test")
    assert env["PAPER_FORWARD_ENABLED"] == "false"


def test_an_unknown_tier_the_skipped_tier_and_two_of_a_kind_are_refused():
    for bad in ("P3", "B9", "", "B0,B1", "P1,P2"):  # P3 was not approved by the owner
        with pytest.raises(SystemExit):
            tool.parse_tiers(bad)
    assert [t.name for t in tool.parse_tiers("B0,P1")] == ["B0", "P1"]


def test_a_volume_over_the_cap_is_refused_before_anything_is_written():
    tiers = tool.parse_tiers("B2")
    with pytest.raises(SystemExit):
        tool.check_volume(tiers, max_gb=0.1)
    tool.check_volume(tiers, max_gb=15)
    with pytest.raises(SystemExit):
        tool.check_volume(tiers, max_gb=16)  # the owner approved 15 GB


def test_the_generator_is_repeatable_and_fictional():
    a, b = tool.price_walk(5, 60, seed=7), tool.price_walk(5, 60, seed=7)
    assert (a == b).all() and not (a == tool.price_walk(5, 60, seed=8)).all()
    assert all(s.startswith("SCT") for s in tool.symbols(20))
    o, h, lo, c = a[..., 0], a[..., 1], a[..., 2], a[..., 3]
    assert (h >= o).all() and (h >= c).all() and (lo <= o).all() and (lo <= c).all() and (lo > 0).all()


def test_a_timeout_hidden_inside_a_200_answer_is_counted():
    """outcomes.py turns a database error into a 200 answer that says it could not be computed."""
    assert tool.hidden_failure("The figures could not be computed: OperationalError: statement timeout")
    assert tool.hidden_failure('{"why": "The baselines could not be computed: X"}')
    assert not tool.hidden_failure('{"available": true}')


def _sweep(p95, p99=0.0, bad=0, hidden=0):
    return {"p95": p95, "p99": p99 or p95, "bad": bad, "hidden": hidden, "n": 50}


def test_budgets_follow_the_approved_design():
    judge = tool.judge
    assert judge("light", "B0", [_sweep(900), _sweep(900), _sweep(1100)])[0] == "met"  # 1 of 3 may be over
    assert judge("light", "B0", [_sweep(900), _sweep(1100), _sweep(1100)])[0] == "missed"
    assert judge("light", "P1", [_sweep(900, 2600)] * 3)[0] == "missed"  # p99
    assert judge("light", "B1", [_sweep(1900, 9000)] * 3)[0] == "met"  # only p95 at this tier
    assert judge("heavy", "P1", [_sweep(100), _sweep(100), _sweep(5100)])[0] == "missed"
    assert judge("heavy", "P2", [_sweep(9000)] * 3)[0] == "met"
    assert judge("heavy", "B0", [_sweep(100, hidden=1)] * 3)[0] == "missed"
    assert judge("light", "B2", [_sweep(100)] * 3)[0] == "no budget"


def test_memory_climb_is_measured_after_the_warm_up():
    flat = [(t, 300.0) for t in range(0, 900, 5)]
    climbing = [(t, 300.0 + t / 60 * 8) for t in range(0, 900, 5)]
    warming = [(t, 300.0 + min(t, 100)) for t in range(0, 900, 5)]
    assert tool.slope_mb_per_min(flat) == pytest.approx(0)
    assert tool.slope_mb_per_min(climbing) == pytest.approx(8)
    assert tool.slope_mb_per_min(warming) == pytest.approx(0, abs=0.01)
