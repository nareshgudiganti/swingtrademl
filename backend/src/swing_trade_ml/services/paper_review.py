"""The one thing the Paper Observatory can write (#284): the owner's review note on a day."""

from __future__ import annotations

from datetime import date
from typing import Any

from swing_trade_ml.services.paper_observatory import NotFoundError
from swing_trade_ml.simulation import forward_store


def save(db: Any, run_key: str, session: date, status: str, comment: str, issue_ref: str) -> dict:
    if not forward_store.save_review(db, run_key, session, status, comment, issue_ref):
        raise NotFoundError("day")
    db.commit()
    return {"status": status, "comment": comment, "issue_ref": issue_ref}
