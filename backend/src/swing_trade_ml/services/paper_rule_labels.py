"""Which time-stop rule a paper result was made under, and which production rules the simulation
leaves out (E-d).

Display only, read only. The forward observation and the simulation run on the Brain's plan
(`brain-plan:v1`: out after 15 sessions), while the app's own v1 paper trades leave after 30 CALENDAR
days. The two are different rules and a result under one is never comparable with a result under the
other, so every screen says which rule a result used, and warns when one run holds results from more
than one rule version.

Nothing here changes a rule: the numbers are read from the simulation's rule table and from the v1
exit policy.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from swing_trade_ml.services.exit_policy import DEFAULT_TIME_STOP_DAYS
from swing_trade_ml.simulation.rules import ALWAYS_NOT_APPLIED, DEFINITIONS

NOT_COMPARABLE = (
    "Results made under different time-stop rules are never added together or compared as like with like. "
    "A simulated result uses the rule named here; the app's own v1 paper trades use the v1 rule."
)


def sim_rule(rule_version: str | None, holding_sessions: int | None = None) -> dict[str, Any]:
    """The time stop of one simulation rule version, in sessions. `holding_sessions` (what the run stored)
    wins over the rule table; when neither is known the label says so rather than guessing."""
    sessions = holding_sessions
    if sessions is None and rule_version in DEFINITIONS:
        sessions = DEFINITIONS[rule_version][3]
    version = rule_version or "not recorded"
    text = f"{sessions} sessions ({version})" if sessions else f"time stop not recorded ({version})"
    return {"rule_version": rule_version, "kind": "sessions", "value": sessions, "text": text}


def v1_rule() -> dict[str, Any]:
    """The app's own paper trades: a calendar-day time stop (services/exit_policy.py), not a session count."""
    return {
        "rule_version": "v1",
        "kind": "calendar_days",
        "value": DEFAULT_TIME_STOP_DAYS,
        "text": f"{DEFAULT_TIME_STOP_DAYS} calendar days (v1)",
    }


def rules_block(
    *,
    run_version: str | None,
    holding_sessions: int | None,
    portfolio_versions: Iterable[str | None],
    not_applied: Iterable[str],
) -> dict[str, Any]:
    """Everything the page needs about the rules of one run."""
    versions = sorted({v for v in [run_version, *portfolio_versions] if v})
    stored = sorted({t for t in not_applied if t})
    return {
        "this_run": sim_rule(run_version, holding_sessions),
        "v1": v1_rule(),
        "versions": versions,
        "mixed": len(versions) > 1,
        "note": NOT_COMPARABLE,
        # What the simulation leaves out of the app's entry rules: the run's own stored list when there is
        # one, else the three rules the ledger never models (so the page never claims all were applied).
        "not_applied": stored or list(ALWAYS_NOT_APPLIED),
        "not_applied_recorded": bool(stored),
    }


__all__ = ["NOT_COMPARABLE", "rules_block", "sim_rule", "v1_rule"]
