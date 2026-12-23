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
    """The lane's own settings are read in workers/scheduler.py (the one place allowed to touch the lane),
    so this module imports nothing of the lane: lane isolation is kept."""
    from swing_trade_ml.workers.scheduler import h05_job_problem

    return h05_job_problem()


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
