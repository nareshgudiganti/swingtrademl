"""Which 5-day-lane selections count as picks: one rule shared by the lane's own report and the weekly report.

It lives in `core` because the lane may not import `services` and nothing outside the lane may import the
lane (tests/test_h05_service.py). Both sides can import this pure helper, so the two reports can't count the
same week differently (#254).
"""

from __future__ import annotations


def is_counted_pick(selected: bool, repeat_blocked: bool) -> bool:
    """A selection counts as a pick unless it repeats a stock already picked within the repeat window."""
    return bool(selected) and not repeat_blocked
