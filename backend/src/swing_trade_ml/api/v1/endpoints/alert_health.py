"""Owner-only, read-only view of urgent Telegram alerts that did not get through (#516).

Reads the failure record kept by notifications/failure_log.py (#358) and returns only the entries the owner
should see: gave up or refused for good, from the last day. Each row carries a fixed set of fields: words,
numbers and times. The free-text reason, the message, the token and the chat id never leave the server.

Nothing here writes. The banner's "acknowledge" is kept in the owner's browser; an entry leaves this list on
its own when it ages out or when a retry gets the message through (failure_log clears it then).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from swing_trade_ml.api.deps import require_owner
from swing_trade_ml.notifications import failure_log

admin = APIRouter(prefix="/admin/alert-health", tags=["admin"], dependencies=[Depends(require_owner)])

#: The only fields a row may carry. Anything else in the record stays on the server.
FIELDS = ("id", "state", "event", "status", "attempts", "first_failed_at", "last_attempt_at")


def _row(entry: dict[str, Any]) -> dict[str, Any]:
    return {k: entry.get(k) for k in FIELDS}


@admin.get("")
def alert_health() -> dict[str, list[dict[str, Any]]]:
    return {"needs_attention": [_row(e) for e in failure_log.needing_attention()]}
