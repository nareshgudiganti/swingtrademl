# ruff: noqa: E501  (long plain-English lines)
"""The capability registry (#335, ADR-003): its entries and the pure resolution order. No database here."""

from __future__ import annotations

import pytest

from swing_trade_ml.core import capabilities as caps
from swing_trade_ml.core import plans
from swing_trade_ml.core.config import settings

PLAN_IDS = {
    "picks.view": "picks",
    "picks.all_models": "all_models",
    "picks.sizing": "sizing",
    "market.regime": "regime",
    "results.track_record": "track_record",
    "results.bot_trades": "bot_performance",
    "results.bot_positions": "bot_portfolio",
    "models.lab": "model_lab",
    "screens.digest": "screen_digest",
    "trademind.view": "trademind",
}
SWITCH_IDS = {
    "account.open_signup": ("ALLOW_SIGNUP", False),
    "app.customer_screens": ("ALLOW_CUSTOMER_SCREENS", False),
    "assistant.ask": ("ALLOW_ASSISTANT", False),
    "models.promotion": ("ALLOW_MODEL_PROMOTION", True),
    "orders.real_holdings": ("ALLOW_REAL_HOLDINGS_ORDERS", True),
}


def test_the_registry_holds_exactly_the_contract_ids():
    assert {c.id for c in caps.REGISTRY} == set(PLAN_IDS) | set(SWITCH_IDS)


@pytest.mark.parametrize(("cap_id", "legacy"), PLAN_IDS.items())
def test_every_old_plan_feature_is_one_plan_capability_with_the_same_defaults(cap_id, legacy):
    cap = caps.get(cap_id)
    assert cap.kind == "plan" and cap.legacy_feature == legacy and not cap.protected
    assert cap.label == plans.FEATURES[legacy]["label"]
    for plan_key in plans.PLAN_KEYS:
        assert cap.plans[plan_key] == bool(plans.DEFAULT_PLANS[plan_key]["features"].get(legacy, False))


def test_every_old_feature_key_is_registered_once():
    assert sorted(c.legacy_feature for c in caps.REGISTRY if c.kind == "plan") == sorted(plans.FEATURES)


@pytest.mark.parametrize(("cap_id", "spec"), SWITCH_IDS.items())
def test_every_release_switch_is_a_switch_capability(cap_id, spec):
    env_var, protected = spec
    cap = caps.get(cap_id)
    assert cap.kind == "switch" and cap.env_var == env_var and cap.protected is protected and cap.default is False
    assert cap.plans is None


def test_no_trading_safeguard_is_an_editable_capability():
    """Risk, sizing, exits, orders, live trading and the freeze are never in Admin. The only order/model switches
    registered are protected (read-only)."""
    words = ("risk", "limit", "stop", "exit", "sizing_rule", "live", "trading_mode", "freeze", "drawdown", "order")
    for cap in caps.REGISTRY:
        if any(w in cap.id for w in words) or (cap.env_var and any(w.upper() in cap.env_var for w in words)):
            assert cap.protected, f"{cap.id} looks like a safeguard but is editable"


# core/plans.py ROUTE_RULES on main aa260c6d, copied literally before the move.
OLD_ROUTE_RULES = {
    ("GET", "/signals/picks"): ("picks", {}),
    ("GET", "/signals/top-picks"): ("sizing", {}),
    ("GET", "/market-data/regime"): ("regime", {}),
    ("GET", "/signals/track-record"): ("track_record", {}),
    ("GET", "/portfolio/trades"): ("bot_performance", {"book": "bot"}),
    ("GET", "/portfolio/positions/detailed"): ("bot_portfolio", {"book": "bot"}),
    ("GET", "/portfolio/summary"): ("bot_portfolio", {"book": "bot"}),
    ("GET", "/signals/buy-list"): ("bot_portfolio", {}),
    ("GET", "/ml/models"): ("model_lab", {}),
    ("GET", "/ml/calibration"): ("model_lab", {}),
    ("GET", "/me/screens/{screen_id}/digest"): ("screen_digest", {}),
    ("GET", "/me/watchlist/digest"): ("screen_digest", {}),
    ("GET", "/portfolio/paper-report"): ("bot_performance", {"book": "bot"}),  # features 6 + 7, main 10 Dec
    ("GET", "/portfolio/paper-report.csv"): ("bot_performance", {"book": "bot"}),
    ("GET", "/ml/stock-intelligence/{security_id}"): ("trademind", {}),  # D16, added on main 10 Dec
    ("GET", "/ml/stock-intelligence/resolve/{symbol}"): ("trademind", {}),  # D24 (owner-approved): the stock page's lookup
    ("GET", "/market-data/candles/{symbol}"): ("trademind", {}),  # D25, owner-approved
    ("GET", "/ml/score-trail/{symbol}"): ("trademind", {}),  # D25, owner-approved
}


def test_the_route_table_equals_the_old_route_rules():
    """The plan gate's exact routes now come from the registry: same routes, same features, same query rules."""
    table = caps.route_table()
    assert {k: (caps.get(v[0]).legacy_feature, v[1]) for k, v in table.items()} == OLD_ROUTE_RULES
    assert plans.ROUTE_RULES == OLD_ROUTE_RULES  # the old name still answers, derived from the registry


@pytest.mark.parametrize(
    "path",
    ["/brain/runs/latest", "/brain/health", "/brain/learning", "/brain/changes", "/brain/why/X", "/brain/track/X", "/brain/runs/42"],
)
def test_the_brain_consumer_reads_need_trademind(path):
    assert caps.brain_route_gate("GET", path) == "trademind.view"


@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", "/brain/runs/42/trace"), ("GET", "/brain/runs/42/alerts"), ("GET", "/brain/modules"), ("POST", "/brain/health")],
)
def test_the_brain_console_stays_owner_only(method, path):
    assert caps.brain_route_gate(method, path) == "owner"


def test_a_non_brain_path_has_no_brain_gate():
    assert caps.brain_route_gate("GET", "/signals/picks") is None


# ---- resolution order (pure) -----------------------------------------------------------------------------------


def _resolve(cap_id, *, deployment=True, override=None, plan_grant=True, unrestricted=False):
    return caps.resolve(
        caps.get(cap_id), deployment=deployment, override=override, plan_grant=plan_grant, unrestricted=unrestricted
    )


def test_allowed_when_every_layer_allows():
    assert _resolve("picks.sizing") == (True, None)


def test_a_deployment_denial_is_final_whatever_comes_after():
    assert _resolve("picks.sizing", deployment=False, unrestricted=True) == (False, "deployment_off")


def test_an_admin_off_override_denies_even_unrestricted_callers():
    assert _resolve("picks.sizing", override="off", unrestricted=True) == (False, "admin_off")


def test_the_plan_layer_narrows_members_but_not_unrestricted_callers():
    assert _resolve("picks.sizing", plan_grant=False) == (False, "not_in_plan")
    assert _resolve("picks.sizing", plan_grant=False, unrestricted=True) == (True, None)


def test_a_switch_has_no_plan_layer():
    assert _resolve("account.open_signup", plan_grant=False) == (True, None)


def test_a_protected_capability_ignores_override_and_plan():
    assert _resolve("models.promotion", override="off", plan_grant=False) == (True, None)
    assert _resolve("models.promotion", deployment=False) == (False, "deployment_off")


@pytest.mark.parametrize("cap_id", list(SWITCH_IDS))
def test_the_deployment_layer_follows_the_environment_setting(monkeypatch, cap_id):
    env_var, _ = SWITCH_IDS[cap_id]
    monkeypatch.setattr(settings, env_var, False)
    assert caps.deployment_allows(caps.get(cap_id)) is False
    monkeypatch.setattr(settings, env_var, True)
    assert caps.deployment_allows(caps.get(cap_id)) is True


def test_plan_capabilities_have_no_environment_layer_and_follow_their_default():
    assert caps.deployment_allows(caps.get("picks.view")) is True


def test_an_unknown_id_fails_loudly():
    with pytest.raises(KeyError):
        caps.get("nope.nothing")


# ---- release switches now read through the registry -------------------------------------------------------------

RELEASE_TO_CAP = {
    "open_signup": "account.open_signup",
    "customer_screens": "app.customer_screens",
    "model_promotion": "models.promotion",
    "real_orders": "orders.real_holdings",
}


def test_every_release_switch_names_its_registry_capability():
    from swing_trade_ml.core import release_switches as rs

    for sw in rs.SWITCHES:
        cap = caps.get(sw.capability)
        assert sw.capability == RELEASE_TO_CAP[sw.key]
        assert (cap.env_var, cap.label) == (sw.env_var, sw.label)


@pytest.mark.parametrize("key", list(RELEASE_TO_CAP))
def test_a_release_switch_reads_the_registry_deployment_layer(monkeypatch, key):
    from swing_trade_ml.core import release_switches as rs

    seen = []
    real = caps.deployment_allows
    monkeypatch.setattr(caps, "deployment_allows", lambda cap: seen.append(cap.id) or real(cap))
    rs.is_enabled(key)
    assert seen == [RELEASE_TO_CAP[key]]
