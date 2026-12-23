"""Which scheduled jobs the running app EXPECTS to be registered right now (read only).

A research lane job is only added to the scheduler when its switch is on AND its protocol is accepted
(brain/lanes/h05_job.should_register). If a code change alters the protocol hash, the job silently stays
unregistered (h05_daily, 18-23 Dec 2026). Admin > Jobs, the after-deploy smoke test and the daily watch use
this to say so. The decision comes from the app's own settings, never a hard-coded list of "should be on":
a lane that is switched off is not required, so it never alarms.

Never raises: a setting that cannot be read means "not required" (no guess, no false alarm).
"""

from __future__ import annotations

from collections.abc import Callable


def _h05_problem() -> str | None:
    """None = the lane is off (not required). Otherwise the plain-English reason it should be registered
    (the reason is only used when it is NOT registered)."""
    from swing_trade_ml.brain.lanes import h05_protocol as p05

    s = p05.H05Settings()
    if not s.ENABLED:
        return None
    if not p05.accepted(s):
        return (
            "The 5-day evaluation lane is switched on, but its job is not scheduled because the accepted "
            "protocol hash (LANE_H05_ACCEPTED_PROTOCOL_HASH) does not match the deployed protocol. "
            "The lane records nothing until the owner accepts the current hash and the worker restarts."
        )
    if p05.missing_values():
        return (
            "The 5-day evaluation lane is switched on, but its job is not scheduled because some protocol "
            "values are still missing."
        )
    return (
        "The 5-day evaluation lane is switched on and accepted, but its job is not scheduled. "
        "Restart the worker and check its log."
    )


# job id -> function giving the reason text if the job is required now, else None.
# scan_recovery is deliberately absent: it is a one-off start-up job that is removed after it runs.
REQUIRED: dict[str, Callable[[], str | None]] = {"h05_daily": _h05_problem}


def required_jobs() -> dict[str, str]:
    """{job_id: reason if it is missing} for every job that must be registered now."""
    out: dict[str, str] = {}
    for job_id, check in REQUIRED.items():
        try:
            reason = check()
        except Exception:  # noqa: BLE001 - unknown is never an alarm
            continue
        if reason:
            out[job_id] = reason
    return out
