"""Owner-only, read-only view of urgent Telegram alerts that did not get through (#516), plus the time of the
last message that did and the day's failure history for Admin (#517).

Reads the failure record kept by notifications/failure_log.py (#358) and returns only the entries the owner
should see: gave up or refused for good, from the last day. Each row carries a fixed set of fields: words,
numbers and times. The free-text reason, the message, the token and the chat id never leave the server.

Failed emails (V2-M06-T05 N2) are given as a count only: `auth.email_failed` rows of the audit log from the
last day. No address, kind or message is read out.

Nothing here writes. The banner's "acknowledge" is kept in the owner's browser; an entry leaves this list on
its own when it ages out or when a retry gets the message through (failure_log clears it then).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from swing_trade_ml.api.deps import require_owner
from swing_trade_ml.db.models.audit import AuditLog
from swing_trade_ml.db.session import get_db
from swing_trade_ml.notifications import failure_log

EMAIL_FAILED = "auth.email_failed"

admin = APIRouter(prefix="/admin/alert-health", tags=["admin"], dependencies=[Depends(require_owner)])

#: The only fields a row may carry. Anything else in the record stays on the server.
FIELDS = ("id", "state", "event", "status", "attempts", "first_failed_at", "last_attempt_at")
_INT_FIELDS = {"status", "attempts"}


class AlertHealthRow(BaseModel):
    """One failed urgent alert, as the banner and the Admin card show it (frontend `AlertHealthRow`).

    Every field but `retry_lost` may be null: a missing value, or one of the wrong type in a damaged record
    file, reads as null (`_row`), so the answer never fails and the banner still shows the failure."""

    id: str | None
    state: str | None
    event: str | None
    status: int | None
    attempts: int | None
    first_failed_at: str | None
    last_attempt_at: str | None
    retry_lost: bool


class AlertHealthOut(BaseModel):
    """The whole answer (frontend `AlertHealth`), typed so the API schema and its snapshot show each field."""

    needs_attention: list[AlertHealthRow]
    recent: list[AlertHealthRow]
    last_success_at: str | None
    #: Emails that could not be sent in the last 24 hours (V2-M06-T05 N2). A count only.
    email_failed_24h: int


def _typed(key: str, value: Any) -> Any:
    """The value if it has the type the answer promises, else None. A damaged record must not fail the
    response validation: a 500 would hide the urgent banner."""
    if key in _INT_FIELDS:
        return value if isinstance(value, int) and not isinstance(value, bool) else None
    return value if isinstance(value, str) else None


def _row(entry: dict[str, Any]) -> dict[str, Any]:
    # retry_lost (#518): a retry that a worker restart cut short, reported as gave up by needing_attention().
    return {
        **{k: _typed(k, entry.get(k)) for k in FIELDS},
        "retry_lost": bool(entry.get("retry_lost", False)),
    }


@admin.get("", response_model=AlertHealthOut)
def alert_health(db: Annotated[Session, Depends(get_db)]) -> dict[str, Any]:
    attention = [_row(e) for e in failure_log.needing_attention()]
    # The history shows each entry once, with the same verdict as the banner (a lost retry reads as gave up).
    verdict = {r["id"]: r for r in attention}
    history = [verdict.get(e.get("id"), _row(e)) for e in failure_log.recent()]
    history.sort(key=lambda r: r["last_attempt_at"] or "", reverse=True)
    last = failure_log.last_success()
    return {
        "needs_attention": attention,
        "recent": history,
        "last_success_at": last.isoformat() if last else None,
        "email_failed_24h": _emails_failed(db),
    }


def _emails_failed(db: Session) -> int:
    since = datetime.now(UTC) - failure_log.KEEP_FOR
    query = select(func.count()).select_from(AuditLog)
    return db.scalar(query.where(AuditLog.action == EMAIL_FAILED, AuditLog.ts >= since)) or 0
