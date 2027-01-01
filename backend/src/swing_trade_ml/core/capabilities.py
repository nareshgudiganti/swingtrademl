# ruff: noqa: E501  (long plain-English lines)
"""The capability registry (#335, ADR-003, target architecture §7): one place that says how each feature is
switched on, for whom.

Each capability has a stable id, a module, a code default, an optional environment variable, a `protected` flag
and, for plan capabilities, the default grant per plan and the API routes it opens. The contract for ids, the
resolution order and the API shapes is docs/design/capability-registry-contract.md.

Resolution, for one caller and one capability (`resolve`):
1. code default, 2. environment value (replaces the default when the capability has one): the deployment layer;
3. admin override (`off` only), 4. plan grant (plan capabilities only), 5. role (the owner, and a tester while
plans are off, skip layer 4). From layer 2 on a denial is final; a protected capability ignores layers 3 and 4.

What moved here, with no behaviour change: core/plans.py FEATURES (as plan capabilities; the old keys stay as
`legacy_feature`, which stored plans and PlanAccess.features still use), ROUTE_RULES (now `route_table()`),
brain_route_access (now `brain_route_gate`) and core/release_switches.py (as switch capabilities).

Never here as editable: risk limits, sizing, stops and exits, order placement, paper-mode guards, TRADING_MODE,
ALLOW_LIVE_TRADING, the trial freeze. The two release switches that touch orders or models are registered as
protected (read-only). brokers/kite.py keeps reading ALLOW_REAL_HOLDINGS_ORDERS itself.

Pure: no database and no request. The database layers live in services/capabilities.py.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from swing_trade_ml.core import plans
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.modules import Module

Kind = Literal["plan", "switch"]
Reason = Literal["deployment_off", "admin_off", "not_in_plan"]


@dataclass(frozen=True)
class Route:
    method: str
    path: str  # as FastAPI declares it, without /api/v1
    query: tuple[tuple[str, str], ...] = ()  # required query values

    def label(self) -> str:
        q = "&".join(f"{k}={v}" for k, v in self.query)
        return f"{self.method} {self.path}" + (f"?{q}" if q else "")


@dataclass(frozen=True)
class Capability:
    id: str
    label: str
    description: str
    group: str
    kind: Kind
    module: str | None = None
    default: bool = True
    env_var: str | None = None
    protected: bool = False
    override_supported: bool = True  # False: the guard reads the deployment layer only, so an Admin 'off' does nothing
    plans: dict[str, bool] | None = None  # plan capabilities: default grant per plan
    legacy_feature: str | None = None
    routes: tuple[Route, ...] = ()
    route_notes: tuple[str, ...] = field(default=())  # routes matched by a rule, not listed one by one


def _plan_cap(cap_id: str, legacy: str, module: str | None = None, routes: tuple[Route, ...] = (), notes=()) -> Capability:
    spec = plans.FEATURES[legacy]
    return Capability(
        id=cap_id,
        label=spec["label"],
        description=spec["description"],
        group=spec["group"],
        kind="plan",
        module=module,
        default=True,
        plans={key: bool(plans.DEFAULT_PLANS[key]["features"].get(legacy, False)) for key in plans.PLAN_KEYS},
        legacy_feature=legacy,
        routes=routes,
        route_notes=tuple(notes),
    )


def _get(path: str, **query: str) -> Route:
    return Route("GET", path, tuple(sorted(query.items())))


# Brain consumer reads open to a plan with TradeMind (moved from core/plans.py::brain_route_access).
_BRAIN_EXACT = frozenset({"/brain/runs/latest", "/brain/health", "/brain/learning", "/brain/changes"})
_BRAIN_PREFIXES = ("/brain/why/", "/brain/track/")

REGISTRY: tuple[Capability, ...] = (
    # ---- plan capabilities (core/plans.py FEATURES, same order) -----------------------------------------------
    _plan_cap("picks.view", "picks", routes=(_get("/signals/picks"),)),
    _plan_cap("picks.all_models", "all_models", notes=("a filter inside the picks routes",)),
    _plan_cap("picks.sizing", "sizing", routes=(_get("/signals/top-picks"),)),
    _plan_cap("market.regime", "regime", routes=(_get("/market-data/regime"),)),
    _plan_cap("results.track_record", "track_record", routes=(_get("/signals/track-record"),)),
    _plan_cap(
        "results.bot_trades",
        "bot_performance",
        routes=(
            _get("/portfolio/trades", book="bot"),
            # Features 6 + 7 (main, 10 Dec): the same closed trades by period, and the file of them.
            _get("/portfolio/paper-report", book="bot"),
            _get("/portfolio/paper-report.csv", book="bot"),
        ),
    ),
    _plan_cap(
        "results.bot_positions",
        "bot_portfolio",
        routes=(
            _get("/portfolio/positions/detailed", book="bot"),
            _get("/portfolio/summary", book="bot"),
            _get("/signals/buy-list"),
        ),
    ),
    _plan_cap("models.lab", "model_lab", routes=(_get("/ml/models"), _get("/ml/calibration"))),
    _plan_cap(
        "screens.digest",
        "screen_digest",
        module="discover",
        routes=(_get("/me/screens/{screen_id}/digest"), _get("/me/watchlist/digest")),
    ),
    _plan_cap(
        "trademind.view",
        "trademind",
        module="brain",
        # D16 (main, 10 Dec): the stock profile for plans with TradeMind; the service limits what a member sees.
        # D24: the stock page asks the resolve route first (symbol -> permanent id); read-only.
        # D25 (owner-approved): the same plans also read historical price candles and the model's score trail.
        # /brain/score-trail (the Brain's own scores) stays owner-only.
        routes=(
            _get("/ml/stock-intelligence/{security_id}"),
            _get("/ml/stock-intelligence/resolve/{symbol}"),
            _get("/market-data/candles/{symbol}"),
            _get("/ml/score-trail/{symbol}"),
        ),
        notes=(
            "GET " + ", ".join(sorted(_BRAIN_EXACT)),
            "GET /brain/why/*, GET /brain/track/*",
            "GET /brain/runs/{run_id} (not .../trace or .../alerts)",
        ),
    ),
    # ---- switch capabilities (core/release_switches.py) -------------------------------------------------------
    Capability(
        id="account.open_signup",
        label="Anyone can sign up without an invitation",
        description="Open sign-up at POST /auth/register. Off: invitations only.",
        group="Release",
        kind="switch",
        default=False,
        env_var="ALLOW_SIGNUP",
    ),
    Capability(
        id="app.customer_screens",
        label="Customer screens are visible to non-owner customers",
        description="New customer surfaces answer 'not found' while this is off.",
        group="Release",
        kind="switch",
        default=False,
        env_var="ALLOW_CUSTOMER_SCREENS",
        override_supported=False,
    ),
    Capability(
        id="assistant.ask",
        label="The owner may ask the explainer questions",
        description="Fixed-template answers from stored evidence, no AI provider. Off: 'not found'.",
        group="Release",
        kind="switch",
        module="assistant",
        default=False,
        env_var="ALLOW_ASSISTANT",
        route_notes=("POST /assistant/ask", "POST /assistant/feedback"),
    ),
    Capability(
        id="models.promotion",
        label="A trained model may be promoted to live use",
        description="Activating, rolling back or switching the model that serves. Changed only in the server settings.",
        group="Release",
        kind="switch",
        default=False,
        env_var="ALLOW_MODEL_PROMOTION",
        protected=True,
    ),
    Capability(
        id="orders.real_holdings",
        label="Real-money orders from My Holdings are allowed",
        description="Real orders on the owner's own account. Changed only in the server settings.",
        group="Release",
        kind="switch",
        default=False,
        env_var="ALLOW_REAL_HOLDINGS_ORDERS",
        protected=True,
    ),
)

_BY_ID = {c.id: c for c in REGISTRY}
_BY_LEGACY = {c.legacy_feature: c for c in REGISTRY if c.legacy_feature}
assert len(_BY_ID) == len(REGISTRY), "duplicate capability id"


def get(cap_id: str) -> Capability:
    """The capability with this id. An unknown id raises KeyError (a typo must fail, not quietly allow)."""
    return _BY_ID[cap_id]


def by_legacy_feature(feature: str) -> Capability:
    return _BY_LEGACY[feature]


def plan_capabilities() -> tuple[Capability, ...]:
    return tuple(c for c in REGISTRY if c.kind == "plan")


def route_table() -> dict[tuple[str, str], tuple[str, dict[str, str]]]:
    """(method, path) -> (capability id, required query values): the routes plan callers may reach."""
    table: dict[tuple[str, str], tuple[str, dict[str, str]]] = {}
    for cap in REGISTRY:
        for r in cap.routes:
            table[(r.method, r.path)] = (cap.id, dict(r.query))
    return table


_POSITIONS, _TRADES = "results.bot_positions", "results.bot_trades"
#: The parts that name the bot's stocks. A page of one part closes with that part. A page that mixes both, and
#: every other page that would name such a stock, follows either: see `_KEY_PAGES` and deps.traded_stocks_hidden.
TRADED_STOCKS = frozenset({_POSITIONS, _TRADES})

# For service keys only: pages that show the bot's positions or results but belong to no capability above. They
# are not in `routes` on purpose: a capability's routes also OPEN a page to members whose plan has the feature.
_KEY_PAGES: dict[str, frozenset[str]] = {
    "/portfolio/summary": TRADED_STOCKS,
    "/portfolio/positions": TRADED_STOCKS,
    "/portfolio/health": frozenset({_POSITIONS}),
    "/portfolio/equity-curve": TRADED_STOCKS,
    "/brain/track/{symbol}": frozenset({_POSITIONS}),
    "/beginner/events": frozenset({_POSITIONS}),  # only the list for held stocks, see below
    "/orders": TRADED_STOCKS,
    "/orders/{order_id}": TRADED_STOCKS,
    "/beginner/evidence": TRADED_STOCKS,
    "/beginner/insights": TRADED_STOCKS,
    "/strategies/performance": TRADED_STOCKS,
    # Each row says whether the bot bought or sold on the signal.
    "/signals": TRADED_STOCKS,
    "/signals/latest": TRADED_STOCKS,
    "/signals/track-record": TRADED_STOCKS,
    "/strategies/{strategy_id}/signals": TRADED_STOCKS,
}


def service_key_capabilities(path: str, query: Mapping[str, Sequence[str]]) -> frozenset[str]:
    """The capabilities a service key's GET of `path` shows: switched off, any one of them closes it for the key.

    A page that takes a book counts as the bot's unless every book named is the testing book, because without
    one it answers with the bot's. So leaving the book out never opens what was switched off.
    """
    rule = route_table().get(("GET", path))
    by_book = rule is not None and "book" in rule[1]
    if by_book or path == "/portfolio/health":
        books = query.get("book") or ()
        if books and all(b == "tester" for b in books):
            return frozenset()
    if path == "/beginner/events" and "held" not in (query.get("scope") or ()):
        return frozenset()
    return _KEY_PAGES.get(path, frozenset()) | (frozenset({rule[0]}) if by_book else frozenset())


def legacy_route_rules() -> dict[tuple[str, str], tuple[str, dict[str, str]]]:
    """The old core/plans.py ROUTE_RULES shape (feature key instead of capability id)."""
    return {k: (get(cap_id).legacy_feature, q) for k, (cap_id, q) in route_table().items()}


def brain_route_gate(method: str, path: str) -> Literal["owner", "trademind.view"] | None:
    """How a /brain path is gated for plan callers. None = not a brain path. A plan with TradeMind may call the
    consumer GET routes only: no module list, trace, alerts preview or go-live."""
    if not path.startswith("/brain"):
        return None
    if method != "GET":
        return "owner"
    if path in _BRAIN_EXACT or path.startswith(_BRAIN_PREFIXES):
        return "trademind.view"
    if path.startswith("/brain/runs/"):
        if path.endswith("/trace") or path.endswith("/alerts"):
            return "owner"
        return "trademind.view"
    return "owner"


def deployment_allows(cap: Capability) -> bool:
    """Layers 1-2: the environment value when the capability has one (settings read it), else the code default."""
    if cap.env_var:
        return bool(getattr(settings, cap.env_var))
    return cap.default


def resolve(
    cap: Capability,
    *,
    deployment: bool,
    override: str | None,
    plan_grant: bool,
    unrestricted: bool,
) -> tuple[bool, Reason | None]:
    """(allowed, first denying layer). Each layer after the deployment layer can only narrow."""
    if not deployment:
        return False, "deployment_off"
    if cap.protected:
        return True, None
    if override == "off":
        return False, "admin_off"
    if cap.kind == "plan" and not unrestricted and not plan_grant:
        return False, "not_in_plan"
    return True, None


def plan_may_use_module(module: Module, allowed_capabilities: Iterable[str]) -> bool:
    """True when the caller holds every capability the module needs. No needed capability = owner-only = False.

    A module names capability ids (core/modules.py). This is a second, independent check beside the plan gate in
    api/deps.py: both must agree, so a mistake in one cannot open a module. The owner, the shared key and a
    tester while plans are off are never limited here (the caller decides that; see api/module_capability.py)."""
    if not module.capabilities:
        return False
    have = set(allowed_capabilities)
    return all(capability in have for capability in module.capabilities)
