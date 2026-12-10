"""Sensitive paths: the files that make CI run the FULL test suite (.github/scripts/ci_scope.py).

This used to drive an "owner-gate" check that waited for the owner to tick a box. The owner removed that
check on 2026-12-10: CI decides, and the owner merges (via Codex). The list stays because a change to
migrations, orders, risk limits, trading decisions, auth, billing, model activation, CI or deployment, or a
frozen trial file must always run every test.
"""

from __future__ import annotations

import fnmatch
import json
from pathlib import Path

# (glob, reason). Matched against repo-relative paths, both the new and the old name of a rename.
SENSITIVE: list[tuple[str, str]] = [
    ("backend/alembic/**", "database migration"),
    (".github/**", "CI / deployment workflow"),
    ("infra/**", "deployment"),
    ("docker-compose*", "deployment"),
    ("**/Dockerfile*", "deployment"),
    ("frontend/nginx.conf", "deployment"),
    ("render.yaml", "deployment"),
    (".env.example", "settings / secrets layout"),
    (".gitleaks.toml", "security"),
    ("backend/src/swing_trade_ml/core/config.py", "settings (trading mode, limits)"),
    ("backend/src/swing_trade_ml/core/security.py", "security"),
    ("backend/src/swing_trade_ml/api/deps.py", "authentication"),
    ("backend/src/swing_trade_ml/api/v1/endpoints/auth.py", "authentication"),
    ("backend/src/swing_trade_ml/api/v1/endpoints/account_auth.py", "authentication"),
    ("backend/src/swing_trade_ml/**/*auth*", "authentication"),
    ("backend/src/swing_trade_ml/**/*mfa*", "authentication"),
    ("backend/src/swing_trade_ml/**/billing*", "billing"),
    ("backend/src/swing_trade_ml/**/billing/**", "billing"),
    ("backend/src/swing_trade_ml/brokers/**", "order placement"),
    ("backend/src/swing_trade_ml/services/execution.py", "order placement"),
    ("backend/src/swing_trade_ml/services/real_orders.py", "order placement"),
    ("backend/src/swing_trade_ml/api/v1/endpoints/orders.py", "order placement"),
    ("backend/src/swing_trade_ml/services/limits.py", "risk limits"),
    ("backend/src/swing_trade_ml/services/risk.py", "risk limits"),
    ("backend/src/swing_trade_ml/api/v1/endpoints/risk.py", "risk limits"),
    ("backend/src/swing_trade_ml/brain/modules/m07_risk/**", "risk limits"),
    ("backend/src/swing_trade_ml/brain/modules/m08_decide/**", "trading decisions"),
    ("backend/src/swing_trade_ml/strategies/**", "trading decisions"),
    ("backend/src/swing_trade_ml/services/engine.py", "trading decisions"),
    ("backend/src/swing_trade_ml/services/exit_policy.py", "risk limits (stops and exits)"),
    ("backend/src/swing_trade_ml/services/entry_lock.py", "order placement"),
    ("backend/src/swing_trade_ml/services/deployable.py", "risk limits"),
    ("backend/src/swing_trade_ml/core/capabilities.py", "authorization"),
    ("backend/src/swing_trade_ml/core/plans.py", "authorization"),
    ("backend/tests/_env_safety.py", "CI safety check"),
    ("backend/tests/alembic_baseline.json", "CI safety check"),
    ("backend/scripts/check_migrations.py", "CI safety check"),
    ("backend/scripts/check_alembic_drift.py", "CI safety check"),
    ("backend/scripts/check_money_coverage.py", "CI safety check"),
    ("docs/superpowers/specs/*protocol*", "frozen trial protocol"),
    ("backend/src/swing_trade_ml/ml/registry.py", "model activation"),
    ("backend/src/swing_trade_ml/api/v1/endpoints/ml.py", "model activation"),
    ("backend/src/swing_trade_ml/services/brain_golive/**", "model activation / go-live"),
    ("backend/src/swing_trade_ml/**/*promot*", "model activation"),
    ("backend/tests/trial_freeze.json", "frozen trial files"),
    ("backend/tests/trial_freeze.py", "frozen trial files"),
    ("backend/scripts/approve_trial_change.py", "frozen trial files"),
    ("scripts/approve_trial_change.py", "frozen trial files"),
]

FROZEN_PREFIX = "backend/src/swing_trade_ml/"
def _match(path: str, pattern: str) -> bool:
    # fnmatch's * already crosses "/", so "**" behaves like "*"; also let "**/x" match a top-level x.
    if fnmatch.fnmatchcase(path, pattern):
        return True
    return pattern.startswith("**/") and fnmatch.fnmatchcase(path, pattern[3:])


def sensitive_files(paths: list[str], frozen: set[str]) -> dict[str, str]:
    """Return {path: reason} for every path that needs the owner's approval."""
    found: dict[str, str] = {}
    for path in paths:
        if path in frozen:
            found[path] = "frozen trial file"
            continue
        for pattern, reason in SENSITIVE:
            if _match(path, pattern):
                found[path] = reason
                break
    return found


def frozen_files(freeze_json: Path) -> set[str]:
    try:
        data = json.loads(freeze_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {FROZEN_PREFIX + rel for rel in data.get("files", {})}
