"""Free / Pro plans: the feature catalogue, the limits, and which API routes
each feature opens.

One catalogue drives three things — the backend gate (`api/deps.py`), the
owner's Plans Manager screen, and the frontend nav — so a feature can never
be "hidden in the menu but still served by the API".

The owner (a superuser, or a caller with the shared X-API-Key) is never
limited by a plan. Everything not listed in ROUTE_RULES is owner-only: the
real Zerodha holdings, capital, safety switches, orders, finance, settings
and every write. Those are the owner's personal account, not a product
feature, so the Plans Manager cannot hand them to a plan.

Pro users get TradeMind (brain *outputs*) via the `trademind` feature and
`brain_route_access()` — not the M17 `/brain` console machinery.

Since #335 each feature here is a plan capability in core/capabilities.py (the registry), which also holds the
routes each one opens. This file keeps the catalogue labels, the limits and the default plans.
"""

from __future__ import annotations

from typing import Any, Literal

PLAN_KEYS: tuple[str, ...] = ("free", "pro")
DEFAULT_PLAN = "free"

# The one model Free users see. ml_swing strategies with no model_name in
# their params run this model too (see strategies/ml_swing.py defaults).
BASE_MODEL = "swing_classifier"

CAP_TIERS: tuple[str, ...] = ("large", "midcap", "smallcap")

# key -> label, plain-English description, group. Order is the order the
# Plans Manager shows them in.
FEATURES: dict[str, dict[str, str]] = {
    "picks": {
        "label": "Today's picks",
        "group": "Picks",
        "description": "BUY recommendations with entry, target, stop-loss and confidence.",
    },
    "all_models": {
        "label": "Picks from every model",
        "group": "Picks",
        "description": "Off = only the base Large Cap model's picks. On = every model's picks.",
    },
    "sizing": {
        "label": "Suggested quantity and ₹ amount",
        "group": "Picks",
        "description": "Splits a budget the user types in across today's picks.",
    },
    "regime": {
        "label": "Market mood",
        "group": "Market",
        "description": "Is the overall market rising, falling or choppy today.",
    },
    "track_record": {
        "label": "Past picks and results",
        "group": "Results",
        "description": "Every past pick and whether it hit its target or its stop-loss (Scan Results page).",
    },
    "bot_performance": {
        "label": "Bot's closed trades",
        "group": "Results",
        "description": "The bot's own closed trades and profit or loss (Reports page).",
    },
    "bot_portfolio": {
        "label": "Bot's open positions",
        "group": "Results",
        "description": "What the bot holds right now and its summary (Portfolio page).",
    },
    "model_lab": {
        "label": "Model Lab",
        "group": "Models",
        "description": "How accurate each model's confidence really is (Model Lab page).",
    },
    "screen_digest": {
        "label": "What changed on my saved screens",
        "group": "TradeMind",
        "description": "Which brain ideas came into or dropped out of a saved screen or the watchlist since the last scan.",  # noqa: E501
    },
    "trademind": {
        "label": "TradeMind",
        "group": "TradeMind",
        "description": "Brain-led decisions and explanations in the TradeMind app (not the owner brain console).",
    },
}

# key -> label, description, kind ("int" | "tiers"), and what "no limit" is.
LIMITS: dict[str, dict[str, Any]] = {
    "picks_per_day": {
        "label": "Picks shown per day",
        "description": "Most picks shown at once. 0 = no limit.",
        "kind": "int",
    },
    "allowed_cap_tiers": {
        "label": "Company sizes shown",
        "description": "Which company sizes the picks and results may include.",
        "kind": "tiers",
    },
    "history_days": {
        "label": "Days of history",
        "description": "How far back past picks and trades go. 0 = no limit.",
        "kind": "int",
    },
    "saved_screens": {
        "label": "Saved screens",
        "description": "How many Discover filter sets a person can save. 0 = the most the app allows (10).",
        "kind": "int",
    },
}

DEFAULT_PLANS: dict[str, dict[str, Any]] = {
    "free": {
        "name": "Free",
        "features": {"picks": True, "regime": True, "track_record": True},
        "limits": {
            "picks_per_day": 5,
            "allowed_cap_tiers": ["large"],
            "history_days": 30,
            "saved_screens": 3,
        },
    },
    "pro": {
        "name": "Pro",
        "features": dict.fromkeys(FEATURES, True),
        "limits": {
            "picks_per_day": 0,
            "allowed_cap_tiers": list(CAP_TIERS),
            "history_days": 0,
            "saved_screens": 10,
        },
    },
}

# ROUTE_RULES and brain_route_access moved into the capability registry (core/capabilities.py, #335). The old
# names still answer, derived from it: ROUTE_RULES[(method, path)] -> (feature key, required query values).
def brain_route_access(method: str, path: str) -> Literal["owner", "trademind"] | None:
    """How a /brain path is gated for plan users (old name; see core/capabilities.py::brain_route_gate)."""
    from swing_trade_ml.core.capabilities import brain_route_gate

    gate = brain_route_gate(method, path)
    return "trademind" if gate == "trademind.view" else gate


def __getattr__(name: str) -> Any:
    if name == "ROUTE_RULES":
        from swing_trade_ml.core.capabilities import legacy_route_rules

        return legacy_route_rules()
    raise AttributeError(name)


def clean_plan(features: dict[str, Any] | None, limits: dict[str, Any] | None) -> tuple[dict, dict]:
    """Validate and normalise a plan edit. Unknown keys are refused rather
    than stored, so a typo can't silently do nothing."""
    features = features or {}
    limits = limits or {}
    unknown = (set(features) - set(FEATURES)) | (set(limits) - set(LIMITS))
    if unknown:
        raise ValueError(f"Unknown plan keys: {', '.join(sorted(unknown))}")

    clean_features = {key: bool(features.get(key, False)) for key in FEATURES}
    clean_limits: dict[str, Any] = {}
    for key, spec in LIMITS.items():
        value = limits.get(key)
        if spec["kind"] == "int":
            number = int(value or 0)
            if number < 0:
                raise ValueError(f"{spec['label']} can't be negative")
            clean_limits[key] = number
        else:
            tiers = list(value) if value is not None else list(CAP_TIERS)
            bad = set(tiers) - set(CAP_TIERS)
            if bad:
                raise ValueError(f"Unknown company sizes: {', '.join(sorted(bad))}")
            clean_limits[key] = [t for t in CAP_TIERS if t in tiers]
    return clean_features, clean_limits


def default_plan(key: str) -> dict[str, Any]:
    spec = DEFAULT_PLANS[key]
    features, limits = clean_plan(spec["features"], spec["limits"])
    return {"key": key, "name": spec["name"], "features": features, "limits": limits}
