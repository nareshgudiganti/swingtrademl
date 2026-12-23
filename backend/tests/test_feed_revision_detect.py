"""V2-M01-T09 S3: detect-only. A different value from NSE for a stored row is counted and reported.

The stored value is NOT changed (first write still wins; keeping revisions would need a migration, a separate
owner decision). Only the difference is noticed: a log line and a fixed sentence on the job's last-run note.
"""

from __future__ import annotations

import json
from datetime import date

from sqlalchemy import select

from swing_trade_ml.db.models.feeds import DailyDelivery, InstitutionalFlow, TradingRestriction, UpcomingEvent
from swing_trade_ml.services import market_feeds

TODAY = date(2026, 9, 21)
SPLIT = lambda ratio: json.dumps(  # noqa: E731
    [{"symbol": "REVX", "subject": f"Stock Split From Rs.10/- To Rs.{ratio}/-", "exDate": "25-Sep-2026"}]
).encode()


def _feed(monkeypatch, payload_by_marker: dict[str, bytes], default: bytes | None = b"[]"):
    def fetch(url: str):
        for marker, body in payload_by_marker.items():
            if marker in url:
                return body
        return default

    monkeypatch.setattr(market_feeds, "fetch", fetch)


def test_a_changed_corporate_action_ratio_is_counted_and_the_stored_text_is_kept(db_session, monkeypatch):
    _feed(monkeypatch, {"corporates-corporateActions": SPLIT(5)})
    first: dict[str, int] = {}
    market_feeds.load_upcoming_events(db_session, TODAY, revisions=first)
    assert first.get("upcoming_events", 0) == 0
    _feed(monkeypatch, {"corporates-corporateActions": SPLIT(2)})  # NSE now says a different ratio
    again: dict[str, int] = {}
    market_feeds.load_upcoming_events(db_session, TODAY, revisions=again)
    assert again["upcoming_events"] == 1
    stored = db_session.scalars(select(UpcomingEvent).where(UpcomingEvent.symbol == "REVX")).all()
    assert len(stored) == 1 and "Rs.5/-" in stored[0].detail  # first write still wins


def test_an_identical_reload_and_a_new_row_are_not_revisions(db_session, monkeypatch):
    _feed(monkeypatch, {"corporates-corporateActions": SPLIT(5)})
    market_feeds.load_upcoming_events(db_session, TODAY)
    seen: dict[str, int] = {}
    market_feeds.load_upcoming_events(db_session, TODAY, revisions=seen)  # same again
    assert seen.get("upcoming_events", 0) == 0
    other = json.dumps([{"symbol": "NEWX", "subject": "Bonus 1:1", "exDate": "26-Sep-2026"}]).encode()
    _feed(monkeypatch, {"corporates-corporateActions": other})
    fresh: dict[str, int] = {}
    market_feeds.load_upcoming_events(db_session, TODAY, revisions=fresh)
    assert fresh.get("upcoming_events", 0) == 0  # a brand-new row is not a revision


def _flows(net: str) -> bytes:
    return json.dumps(
        [
            {
                "buyValue": "100.0",
                "category": "FII/FPI",
                "date": "18-Sep-2026",
                "netValue": net,
                "sellValue": "50.0",
            }
        ]
    ).encode()


def test_a_changed_flow_value_is_counted_and_not_applied(db_session, monkeypatch):
    _feed(monkeypatch, {"fiidii": _flows("50.0")})
    market_feeds.load_fii_dii(db_session)
    _feed(monkeypatch, {"fiidii": _flows("55.5")})
    seen: dict[str, int] = {}
    market_feeds.load_fii_dii(db_session, revisions=seen)
    assert seen["institutional_flows"] == 1
    (row,) = db_session.scalars(select(InstitutionalFlow)).all()
    assert row.net_value == 50.0


def test_a_changed_surveillance_stage_is_counted(db_session, monkeypatch):
    def asm(stage):
        body = {"longterm": {"data": [{"symbol": "ASMX", "asmSurvIndicator": stage}]}}
        return json.dumps(body).encode()

    _feed(monkeypatch, {"reportASM": asm("Stage I")}, default=None)
    market_feeds.load_restrictions(db_session, TODAY)
    _feed(monkeypatch, {"reportASM": asm("Stage II")}, default=None)
    seen: dict[str, int] = {}
    market_feeds.load_restrictions(db_session, TODAY, revisions=seen)
    assert seen["restrictions"] == 1
    (row,) = db_session.scalars(select(TradingRestriction).where(TradingRestriction.symbol == "ASMX")).all()
    assert row.stage == "Stage I"


BHAV = (
    b"SYMBOL, SERIES, DATE1, PREV_CLOSE, OPEN_PRICE, HIGH_PRICE, LOW_PRICE, LAST_PRICE, CLOSE_PRICE,"
    b" AVG_PRICE, TTL_TRD_QNTY, TURNOVER_LACS, NO_OF_TRADES, DELIV_QTY, DELIV_PER\n"
    b"REVD, EQ, 18-Sep-2026, 100, 100, 101, 99, 100, %s, 100, 1000, 1.0, 10, 500, 50.0\n"
)


def test_a_changed_close_in_a_reloaded_bhavcopy_is_counted_and_not_applied(db_session, monkeypatch):
    monkeypatch.setattr(market_feeds, "fetch", lambda url: BHAV % b"100.0")
    market_feeds.load_bhavcopy(db_session, date(2026, 9, 18))
    monkeypatch.setattr(market_feeds, "fetch", lambda url: BHAV % b"97.5")
    seen: dict[str, int] = {}
    market_feeds.load_bhavcopy(db_session, date(2026, 9, 18), revisions=seen)
    assert seen["delivery"] == 1
    (row,) = db_session.scalars(select(DailyDelivery).where(DailyDelivery.symbol == "REVD")).all()
    assert row.close_price == 100.0


def test_the_daily_run_reports_revisions_and_a_failure_to_detect_never_breaks_a_feed(db_session, monkeypatch):
    _feed(monkeypatch, {"fiidii": _flows("50.0")}, default=None)
    market_feeds.run_daily_feeds(db_session, today=TODAY)
    _feed(monkeypatch, {"fiidii": _flows("60.0")}, default=None)
    run = market_feeds.run_daily_feeds(db_session, today=TODAY)
    assert run.revised.get("institutional_flows") == 1 and not run.errors

    monkeypatch.setattr(
        market_feeds, "_stored_rows", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    )
    _feed(monkeypatch, {"fiidii": _flows("70.0")}, default=None)
    broken = market_feeds.run_daily_feeds(db_session, today=TODAY)
    assert not broken.errors and broken.revised.get("institutional_flows", 0) == 0


def test_the_job_leaves_a_fixed_sentence_and_the_counts_in_the_log(db_session, monkeypatch):
    from swing_trade_ml.workers import job_runs, jobs

    notes: list[str] = []
    monkeypatch.setattr(job_runs, "note_detail", lambda text: notes.append(text))
    monkeypatch.setattr(
        market_feeds, "run_daily_feeds", lambda db: market_feeds.FeedRun(revised={"upcoming_events": 2})
    )
    monkeypatch.setattr(market_feeds, "backfill_history_step", lambda db: {})
    jobs.job_daily_market_feeds(final=False)
    assert (
        notes
        and "different value" in notes[0]
        and "2" in notes[0]
        and "first stored value was kept" in notes[0]
    )
    assert "REVX" not in notes[0]
