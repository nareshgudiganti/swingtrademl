"""Was the scheduled nightly brain run cut off? (V2-M08-T07 G1, owner-approved 22 Dec 2026.) Read only.

A scheduled nightly run is stored in one commit, so a kill leaves no brain run row. The follow-up state in the
day's scan record (`.last_scan.json`, workers/jobs.py `run_followup`) is the only trace: it is set to
"running" before the job body and to "done" in a `finally`, so a state still at "running" means the process
died inside the job. Nothing here retries or writes: it only lets the 16:20 daily check, the ops digest
and Admin > Jobs call the gap by its name. Whether to re-run automatically is a separate owner decision.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from swing_trade_ml.workers import heartbeat

JOB = "brain_nightly"
# The scan is over (so the follow-up was due); a scan that is still running or not started owes nothing yet.
_SCAN_OVER = ("partial", "complete", "gave_up", "interrupted")


def reason(
    record: dict[str, Any] | None,
    expected: date,
    *,
    finished_day: date | None = None,
    allow_missing: bool = True,
    live_running: bool = False,
) -> str | None:
    """ "running" (state stuck at running), "missing" (scan over, follow-up never recorded), or None.

    `finished_day` is the IST date of the newest finished live nightly run: when it is at or after
    `expected`, the run finished and nothing is interrupted. `allow_missing` is off where the caller cannot
    know whether a finished run exists. `live_running` is on when the job is genuinely running right now."""
    if live_running or not record or record.get("target_session") != expected.isoformat():
        return None
    if finished_day is not None and finished_day >= expected:
        return None
    state = (record.get("followups") or {}).get(JOB)
    if state == "running":
        return "running"
    if state is None and allow_missing and record.get("status") in _SCAN_OVER:
        return "missing"
    return None


def text(why: str, expected: date) -> str:
    day = f"{expected:%a %d %b}"
    cause = (
        "it was cut off before it finished"
        if why == "running"
        else "it did not start, or was cut off before it finished"
    )
    return f"The nightly brain run for {day} was interrupted: {cause}, and it was not re-run."


def current(
    expected: date,
    *,
    finished_day: date | None = None,
    allow_missing: bool = True,
    live_running: bool = False,
) -> str | None:
    """`reason` on the live scan record. A record that cannot be read is "no label", never a guess."""
    try:
        record = heartbeat.read_last_scan()
    except Exception:  # noqa: BLE001 - observability must not break the check it decorates
        return None
    return reason(
        record, expected, finished_day=finished_day, allow_missing=allow_missing, live_running=live_running
    )
