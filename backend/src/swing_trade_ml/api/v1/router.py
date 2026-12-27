"""Aggregates every v1 endpoint module into one router."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from swing_trade_ml.api.deps import require_auth
from swing_trade_ml.api.module_capability import require_module_capability
from swing_trade_ml.api.v1.endpoints import (
    account_auth,
    account_deletion,
    admin_console,
    admin_modules,
    alert_health,
    assistant,
    auth,
    backtest,
    beginner,
    billing,
    brain,
    brain_changes,
    brain_golive,
    brain_idea_report,
    brain_observatory,
    brain_shadow,
    capabilities,
    company,
    compare,
    experiments,
    finance,
    groww,
    groww_history,
    h05,
    instruments,
    invites,
    jobs,
    lane_picks,
    lanes,
    market_data,
    ml,
    model_registry,
    mutual_funds,
    my_screens,
    my_watchlist,
    notifications,
    ops,
    orders,
    paper_observatory,
    plans,
    portfolio,
    real_report,
    risk,
    safety,
    server_watch,
    service_keys,
    signals,
    similar_cases,
    strategies,
    system,
    weekly_report,
)
from swing_trade_ml.core.modules import require_module

api_router = APIRouter()

# Unauthenticated by design:
#  - system: health/readiness probes are called by the orchestrator, which
#    cannot carry credentials.
#  - auth: /auth/login has no credential yet by definition, and
#    /auth/kite/callback is loaded by Zerodha's redirect in a browser, which
#    cannot send custom headers.
api_router.include_router(system.router)
api_router.include_router(auth.router)
api_router.include_router(account_auth.router)
api_router.include_router(account_auth.admin)
# Asking for an invite is public (rate-limited); /admin/invites/* checks for the signed-in owner itself.
api_router.include_router(invites.router)
api_router.include_router(invites.admin)
# /me/plan must answer every signed-in user whatever their plan (it is how
# the app learns what to show), and /admin/* checks for the owner itself.
api_router.include_router(plans.router)
api_router.include_router(plans.admin)
api_router.include_router(capabilities.router)
api_router.include_router(capabilities.admin)
api_router.include_router(service_keys.admin)
api_router.include_router(admin_modules.admin)
api_router.include_router(alert_health.admin)
# Pro billing: 404 unless BILLING_ENABLED; each route checks its own caller (see endpoints/billing.py).
api_router.include_router(billing.router)
api_router.include_router(billing.admin)
# Account deletion: request/confirm/status/export 404 unless ACCOUNT_DELETION_ENABLED; cancel always works.
api_router.include_router(account_deletion.router)
# Admin console: owner-role person + two-step code; anyone else gets 404 (endpoints/admin_console.py).
api_router.include_router(admin_console.mfa_router)
api_router.include_router(admin_console.console)

# Everything that can read positions or move money requires either a real
# dashboard login (JWT) or the shared X-API-Key (for scripts/automation),
# and — for anyone but the owner — a plan that includes that route.
protected = [Depends(require_auth)]


def switchable(module_id: str) -> list:
    """`protected`, then only the module's on/off guard. No plan check is added (these routes keep the access
    rules they had), so nothing changes for anyone while the module is on."""
    return [*protected, Depends(require_module(module_id))]


api_router.include_router(instruments.router, dependencies=protected)
api_router.include_router(market_data.router, dependencies=protected)
api_router.include_router(company.router, dependencies=switchable("discover"))
api_router.include_router(compare.router, dependencies=switchable("discover"))
api_router.include_router(strategies.router, dependencies=protected)
api_router.include_router(signals.router, dependencies=protected)
api_router.include_router(orders.router, dependencies=protected)
api_router.include_router(portfolio.router, dependencies=protected)
api_router.include_router(real_report.router, dependencies=switchable("reports"))
api_router.include_router(ml.router, dependencies=protected)
api_router.include_router(notifications.router, dependencies=protected)
api_router.include_router(backtest.router, dependencies=protected)


def optional(module_id: str, *, first: tuple = ()) -> list:
    """`protected`, then the module registry's guard (core/modules.py): sign-in is checked first, then, only
    while the module is switched off, its routes answer "switched off". Switched on (the default) nothing
    changes. `first` runs before sign-in: a release switch whose routes must not exist while it is off."""
    return [
        *first,
        *protected,
        Depends(require_module(module_id)),
        Depends(require_module_capability(module_id)),
    ]


# The owner's explainer (TM-062): "not found" while its switch is off (the default), then sign-in, then owner.
api_router.include_router(
    assistant.router,
    dependencies=optional("assistant", first=(Depends(assistant.require_assistant_switch),)),
)
api_router.include_router(finance.router, dependencies=optional("finance"))
api_router.include_router(mutual_funds.router, dependencies=optional("mutual_funds"))
api_router.include_router(safety.router, dependencies=protected)
api_router.include_router(risk.router, dependencies=protected)
api_router.include_router(brain.router, dependencies=optional("brain"))
api_router.include_router(brain_changes.router, dependencies=optional("brain"))
api_router.include_router(similar_cases.router, dependencies=optional("brain"))
api_router.include_router(brain_golive.router, dependencies=optional("brain"))
api_router.include_router(brain_idea_report.router, dependencies=optional("brain"))
api_router.include_router(brain_observatory.router, dependencies=optional("brain"))
# Paper Trading Observatory (#284): the stored paper simulation, owner only, read only.
api_router.include_router(paper_observatory.router, dependencies=switchable("reports"))
api_router.include_router(brain_shadow.router, dependencies=optional("brain"))
api_router.include_router(experiments.router, dependencies=protected)
api_router.include_router(h05.router, dependencies=optional("research_lanes"))
api_router.include_router(weekly_report.router, dependencies=switchable("reports"))
api_router.include_router(model_registry.router, dependencies=protected)
api_router.include_router(lane_picks.router, dependencies=optional("research_lanes"))
api_router.include_router(lanes.router, dependencies=optional("research_lanes"))
api_router.include_router(jobs.router, dependencies=protected)
# Read-only daily digest: owner or a read_ops / read_all service key only (endpoints/ops.py).
api_router.include_router(ops.router, dependencies=protected)
api_router.include_router(server_watch.router, dependencies=protected)
api_router.include_router(beginner.router, dependencies=switchable("today"))
# Each person's own watchlist: require_auth opens these few routes to every signed-in person
# (deps.SELF_SERVICE_ROUTES); the handlers only touch the caller's own rows.
api_router.include_router(my_watchlist.router, dependencies=switchable("watchlist"))
# Groww holdings sync: owner only (each route also requires require_real_account), display only.
api_router.include_router(groww.router, dependencies=switchable("watchlist"))
api_router.include_router(groww_history.router, dependencies=switchable("watchlist"))
# Saved screens (part of Discover): self-service CRUD (SELF_SERVICE_ROUTES) and two Pro digests
# (core/plans.py ROUTE_RULES).
api_router.include_router(my_screens.router, dependencies=switchable("discover"))
