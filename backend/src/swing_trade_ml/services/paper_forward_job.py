"""The evening job of the paper forward observation (#284). Off unless PAPER_FORWARD_ENABLED is true."""

from __future__ import annotations

from apscheduler.triggers.cron import CronTrigger
from pydantic_settings import BaseSettings, SettingsConfigDict

from swing_trade_ml.core.config import REPO_ROOT
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.core.market_session import IST

log = get_logger(__name__)

JOB_ID = "paper_forward_daily"
# After the candles, predictions, the Brain's nightly run and the evening feeds.
SCHEDULE = {"day_of_week": "mon-fri", "hour": 23, "minute": 0}
LOCK_ID = 284_001


class PaperForwardSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", REPO_ROOT / "backend" / ".env"),
        env_prefix="PAPER_FORWARD_",
        extra="ignore",
        case_sensitive=False,
    )

    ENABLED: bool = False


def job_paper_forward() -> None:
    """Never raises. One at a time, by an advisory lock on its own connection."""
    try:
        from sqlalchemy import text

        from swing_trade_ml.db.session import SessionLocal, engine
        from swing_trade_ml.simulation import forward

        with engine.connect() as lock:
            if not lock.execute(text("select pg_try_advisory_lock(:id)"), {"id": LOCK_ID}).scalar():
                return
            try:
                with SessionLocal() as db:
                    for result in forward.run_pending(db):
                        log.info(
                            "paper_forward.day",
                            run=result.run_key,
                            session=result.session,
                            status=result.status,
                            failed_checks=list(result.failed_checks),
                        )
            finally:
                lock.execute(text("select pg_advisory_unlock(:id)"), {"id": LOCK_ID})
    except Exception as exc:  # noqa: BLE001
        log.error("paper_forward.failed", error_kind=type(exc).__name__)


def register(target) -> bool:
    if not PaperForwardSettings().ENABLED:
        return False
    target.add_job(
        job_paper_forward,
        CronTrigger(timezone=IST, **SCHEDULE),
        id=JOB_ID,
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    return True
