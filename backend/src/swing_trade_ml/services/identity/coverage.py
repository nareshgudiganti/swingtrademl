"""Does the score ledger already hold everything the old one-row-a-day score table holds? (#715, C2)

A READ-ONLY answer, counts only, to "is a ledger backfill needed before a screen stops falling back to the
old table?". Each old row (`stock_scores`: one stock, one day, one model) is matched to the ledger by the
stock's permanent `security_id` and the session day. Only a row the score lines would actually USE covers it:
a scored row (not a gap) from a trail source (the same `score_history._TRAIL_SOURCES` the lines read) written
by the SAME model. Nothing is written, copied or guessed:

* `covered`      - the ledger has such a usable row for that stock, day and model;
* `not_covered`  - no usable ledger row: removing the fallback would lose that day. (`backfill-scores` copies
  every old row it does not already hold, so it is a superset of this count);
* `unlinked`     - the instrument has no `security_id` yet (`backfill-instruments` links it first).
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from swing_trade_ml.db.models.identity import ScoreLedger
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.trading import StockScore
from swing_trade_ml.services.identity.ledger import LEDGER_SCORED
from swing_trade_ml.services.score_history import _TRAIL_SOURCES


def stock_scores_in_ledger(db: Session, *, since: date | None = None) -> dict[str, int | str | None]:
    """Counts of old score rows by whether the ledger covers them, plus the first day of each history."""
    base = select(StockScore.id, StockScore.as_of, StockScore.model_name, Instrument.security_id).join(
        Instrument, Instrument.id == StockScore.instrument_id
    )
    if since is not None:
        base = base.where(StockScore.as_of >= since)
    sub = base.subquery()
    covered_exists = (
        select(ScoreLedger.id)
        .where(
            and_(
                ScoreLedger.security_id == sub.c.security_id,
                ScoreLedger.session_date == sub.c.as_of,
                ScoreLedger.source.in_(_TRAIL_SOURCES),
                ScoreLedger.status == LEDGER_SCORED,
                ScoreLedger.score.is_not(None),
                ScoreLedger.model_name == sub.c.model_name,
            )
        )
        .exists()
    )
    total, unlinked, covered = db.execute(
        select(
            func.count(),
            func.count().filter(sub.c.security_id.is_(None)),
            func.count().filter(and_(sub.c.security_id.is_not(None), covered_exists)),
        ).select_from(sub)
    ).one()
    first_legacy = db.scalar(select(func.min(sub.c.as_of)))
    first_ledger = db.scalar(select(func.min(ScoreLedger.session_date)))
    return {
        "old_rows": total,
        "covered": covered,
        "not_covered": total - covered - unlinked,
        "unlinked": unlinked,
        "first_old_day": None if first_legacy is None else first_legacy.isoformat(),
        "first_ledger_day": None if first_ledger is None else first_ledger.isoformat(),
        "backfill_needed": "yes" if total - covered > 0 else "no",
    }
