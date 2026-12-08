"""#357: after each daily ingest, report which stocks are missing the session's candle and why.

The 15:40 ingest writes one report for the target session (services/ingest_report.py has the schema).
During the scan's retry window (#316) the retry job re-downloads only the stocks still missing, under the
scan claim, and rewrites the report. After the window there is exactly one missing-data alert per session,
merged with the scan's own give-up alert when the scan gave up too. Kite is mocked throughout.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import date, datetime, time

import pytest
from kiteconnect import exceptions as kex
from sqlalchemy import text
from structlog.testing import capture_logs

from swing_trade_ml.brokers.kite import KiteAuthError
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.trading import Strategy
from swing_trade_ml.services import ingest_report, ingestion
from swing_trade_ml.workers import jobs, scan_claim

THURSDAY = date(2026, 11, 12)
FRIDAY = date(2026, 11, 13)
SATURDAY = date(2026, 11, 14)
FAKE_TOKEN = "FAKE-ACCESS-TOKEN-zz9q"


def at(hh: int, mm: int, day: date = FRIDAY) -> datetime:
    return datetime.combine(day, time(hh, mm), tzinfo=IST)


def midnight(day: date) -> datetime:
    return datetime.combine(day, time(0, 0), tzinfo=IST)


class _Result:
    strategies_run, instruments_evaluated, signals_generated = 1, 2, 1
    buys = exits = executed = 0
    errors = ()


class World:
    """The ingest and scan jobs' surroundings: DB stocks, a fake Kite, stored records, alerts, the clock."""

    def __init__(self, monkeypatch, db):
        self.db = db
        self.scan_record: dict | None = None
        self.ingest_record: dict | None = None
        self.alerts: list[str] = []
        self.clock = at(15, 40)
        self.errors: dict[str, Exception] = {}
        self.unpublished: set[str] = set()
        self.calls: list[str] = []
        self.by_token: dict[int, str] = {}
        self._next_token = 935_700_000

        @contextmanager
        def scope():
            yield db

        monkeypatch.setattr(jobs, "session_scope", scope)
        monkeypatch.setattr(jobs, "_now_ist", lambda: self.clock)
        # The re-download is off in production until the owner switches it on (it can let a waiting
        # scan run later the same day); these tests exercise it switched on unless they say otherwise.
        monkeypatch.setattr(jobs.settings, "INGEST_RETRY_DOWNLOAD_ENABLED", True)
        monkeypatch.setattr(jobs.heartbeat, "read_last_scan", lambda: self.scan_record)
        monkeypatch.setattr(
            jobs.heartbeat, "write_last_scan", lambda d: setattr(self, "scan_record", dict(d))
        )
        monkeypatch.setattr(jobs.heartbeat, "read_last_ingest", lambda: self.ingest_record)
        monkeypatch.setattr(
            jobs.heartbeat,
            "write_last_ingest",
            lambda d: setattr(self, "ingest_record", json.loads(json.dumps(d))),
        )
        # Every send attempt is in `sends`; only delivered ones are in `alerts`. Queue False in `deliver`
        # to make the next sends fail (an empty queue means delivered).
        self.sends: list[str] = []
        self.deliver: list[bool] = []

        def send(msg, *a, **k):
            ok = self.deliver.pop(0) if self.deliver else True
            self.sends.append(msg)
            if ok:
                self.alerts.append(msg)
            return ok

        monkeypatch.setattr(jobs.notifier, "send_sync", send)
        monkeypatch.setattr(jobs.engine, "run_all_active", lambda db, interval="day": _Result())
        monkeypatch.setattr(jobs.held_read, "score_tester_positions", lambda db: None)
        monkeypatch.setattr(jobs.held_read, "score_tracked_stocks", lambda db: None)
        monkeypatch.setattr(jobs, "_run_held_followups", lambda: None)
        monkeypatch.setattr(ingestion.kite_broker, "get_historical_data", self._kite)
        monkeypatch.setattr(ingestion.kite_broker, "get_instruments", self._no_instrument_dump)
        monkeypatch.setattr(ingestion, "RATE_LIMIT_SLEEP", 0)
        monkeypatch.setattr(ingestion, "backfill_context_indices", lambda db, interval="day", days=None: {})

        self.bench = self._instrument(settings.BENCHMARK_INDEX_SYMBOL, watch=False, kind="INDEX")

    @staticmethod
    def _no_instrument_dump(*a, **k):
        raise AssertionError("the tests never download Kite's instrument dump")

    def _instrument(
        self, symbol: str, *, watch: bool = True, kind: str = "EQ", session: bool = False
    ) -> Instrument:
        self._next_token += 1
        inst = Instrument(
            instrument_token=self._next_token,
            tradingsymbol=symbol,
            exchange="NSE",
            instrument_type=kind,
            is_watchlisted=watch,
            is_active=True,
        )
        self.db.add(inst)
        self.db.flush()
        self.by_token[inst.instrument_token] = symbol
        days = [THURSDAY, FRIDAY] if session else [THURSDAY]
        for day in days:
            self.db.add(
                Candle(
                    instrument_id=inst.id,
                    interval="day",
                    ts=midnight(day),
                    open=100,
                    high=101,
                    low=99,
                    close=100,
                    volume=1000,
                )
            )
        self.db.flush()
        return inst

    def stocks(self, n: int, prefix: str = "S", **kw) -> list[str]:
        symbols = [f"{prefix}{i:02d}" for i in range(n)]
        for s in symbols:
            self._instrument(s, **kw)
        return symbols

    def _kite(self, token, start, end, interval, db=None):
        symbol = self.by_token[token]
        self.calls.append(symbol)
        if symbol in self.errors:
            raise self.errors[symbol]
        if symbol in self.unpublished:
            return []
        return [{"date": midnight(FRIDAY), "open": 100, "high": 102, "low": 99, "close": 101, "volume": 5000}]

    # -- the jobs, at a given time
    def ingest(self, hh: int = 15, mm: int = 40) -> None:
        self.clock = at(hh, mm)
        jobs.job_daily_ingest()

    def scan(self, hh: int = 15, mm: int = 45, trigger: str = "scheduled") -> str:
        self.clock = at(hh, mm)
        return jobs.run_daily_scan(trigger, now=self.clock)

    def tick(self, hh: int, mm: int, day: date = FRIDAY) -> None:
        self.clock = at(hh, mm, day)
        jobs.job_scan_retry()

    def failed(self) -> dict[str, str]:
        return {f["symbol"]: f["reason"] for f in (self.ingest_record or {}).get("failed", [])}


@pytest.fixture()
def world(monkeypatch, db_session):
    return World(monkeypatch, db_session)


# ------------------------------------------------------------------------------------- classify_error --


@pytest.mark.parametrize(
    ("exc", "reason"),
    [
        (KiteAuthError("no Kite session"), "session_expired"),
        (kex.TokenException("Token is invalid or has expired."), "session_expired"),
        (kex.InputException("Incorrect `api_key` or `access_token`."), "session_expired"),
        (kex.NetworkException("Too many requests"), "rate_limited"),
        (kex.GeneralException("HTTP 429 from the API"), "rate_limited"),
        (kex.PermissionException("Insufficient permission for that call."), "no_entitlement"),
        (kex.InputException("Historical data is not enabled for this app"), "no_entitlement"),
        (kex.GeneralException("needs a historical data subscription"), "no_entitlement"),
        (kex.DataException("Unknown content type"), "provider_error"),
        (kex.NetworkException("Gateway timed out"), "provider_error"),
        (kex.GeneralException("boom"), "provider_error"),
        (kex.InputException("invalid from date"), "provider_error"),
        (TimeoutError("read timed out"), "provider_error"),
        (ConnectionError("reset by peer"), "provider_error"),
        (ValueError("something odd"), "unknown"),
    ],
)
def test_each_error_gets_exactly_one_reason(exc, reason):
    assert ingest_report.classify_error(exc) == reason
    assert reason in ingest_report.REASONS


def test_requests_errors_are_provider_errors():
    import requests

    assert ingest_report.classify_error(requests.exceptions.ReadTimeout("slow")) == "provider_error"
    assert ingest_report.classify_error(requests.exceptions.ConnectionError("down")) == "provider_error"


def test_an_error_message_is_never_stored_logged_or_sent(world):
    symbols = world.stocks(3)
    world.errors[symbols[0]] = kex.TokenException(f"Incorrect `api_key` or `access_token` {FAKE_TOKEN}")
    world.errors[symbols[1]] = ValueError(f"weird {FAKE_TOKEN}")

    with capture_logs() as logs:
        world.ingest()
        world.scan()
        world.tick(17, 0)

    assert world.failed() == {symbols[0]: "session_expired", symbols[1]: "unknown"}
    assert FAKE_TOKEN not in json.dumps(world.ingest_record)
    assert FAKE_TOKEN not in repr(logs)
    assert FAKE_TOKEN not in " ".join(world.alerts)
    window = next(e for e in logs if e["event"] == "ingestion.backfill.window_failed")
    assert window["error_kind"] in ("TokenException", "ValueError") and "error" not in window
    assert window["reason"] in ("session_expired", "unknown")


def test_a_whole_symbol_failure_is_logged_by_kind_and_collected(world, monkeypatch, db_session):
    inst = world._instrument("WHOLE")

    def broken(*a, **k):
        raise kex.PermissionException(f"insufficient permission {FAKE_TOKEN}")

    monkeypatch.setattr(ingestion, "backfill_instrument", broken)
    failures: dict[str, str] = {}
    with capture_logs() as logs:
        result = ingestion._backfill_many(db_session, [inst], "day", None, True, failures=failures)
    assert result == {"WHOLE": 0}
    assert failures == {"WHOLE": "no_entitlement"}
    entry = next(e for e in logs if e["event"] == "ingestion.backfill.failed")
    assert entry["error_kind"] == "PermissionException" and entry["reason"] == "no_entitlement"
    assert FAKE_TOKEN not in repr(logs)


def test_existing_callers_get_the_same_return_values(world, db_session):
    symbols = world.stocks(2)
    world.errors[symbols[1]] = kex.NetworkException("Too many requests")
    assert ingestion.backfill_symbols(db_session, symbols) == {symbols[0]: 1, symbols[1]: 0}
    collected: dict[str, str] = {}
    assert ingestion.backfill_watchlist(db_session, failures=collected) == {symbols[0]: 1, symbols[1]: 0}
    assert collected == {symbols[1]: "rate_limited"}


# ----------------------------------------------------------------------------------- the 15:40 report --


def test_three_of_fifty_stocks_fail_and_are_named_with_their_reasons(world):
    fresh = world.stocks(40, prefix="F")
    world.stocks(10, prefix="C", session=True)  # already had the session's candle
    world.errors[fresh[0]] = kex.NetworkException("429 Too Many Requests")
    world.errors[fresh[1]] = kex.PermissionException("Insufficient permission")
    world.errors[fresh[2]] = kex.DataException("bad response")

    world.ingest()

    report = world.ingest_record
    assert report["target_session"] == "2026-11-13"
    assert report["trigger"] == "daily_ingest" and report["attempts"] == 1
    assert report["eligible_count"] == 50
    assert report["fetched"] == 37 and report["current"] == 10
    assert world.failed() == {
        fresh[0]: "rate_limited",
        fresh[1]: "no_entitlement",
        fresh[2]: "provider_error",
    }
    assert report["last_full_success_ts"] is None and report["alert_sent_at"] is None
    assert report["ts"] == at(15, 40).isoformat()
    assert world.alerts == []  # no alert per attempt


def test_a_stock_zerodha_has_not_published_is_not_published(world):
    (late,) = world.stocks(1)
    world.unpublished.add(late)
    world.ingest()
    assert world.failed() == {late: "not_published"}


def test_a_clean_ingest_records_a_full_success(world):
    world.stocks(3)
    world.ingest_record = {"target_session": "2026-11-12", "attempts": 4, "alert_sent_at": "x", "failed": []}
    world.ingest()
    report = world.ingest_record
    assert report["failed"] == [] and report["fetched"] == 3
    assert report["attempts"] == 1 and report["alert_sent_at"] is None  # new session: nothing carried
    assert report["last_full_success_ts"] == at(15, 40).isoformat()


def test_a_failed_ingest_keeps_the_last_full_success_time(world):
    (bad,) = world.stocks(1)
    world.errors[bad] = kex.GeneralException("boom")
    world.ingest_record = {
        "target_session": "2026-11-12",
        "last_full_success_ts": "2026-11-12T15:41:00+05:30",
    }
    world.ingest()
    assert world.ingest_record["last_full_success_ts"] == "2026-11-12T15:41:00+05:30"


def test_strategy_only_symbols_are_eligible_and_inactive_strategies_are_not(world, db_session):
    world.stocks(2)
    world._instrument("MIDCAP1", watch=False)
    world._instrument("DORMANT1", watch=False)
    db_session.add(Strategy(name="t357-mid", strategy_type="ml_swing", is_active=True, symbols=["midcap1"]))
    db_session.add(Strategy(name="t357-off", strategy_type="ml_swing", is_active=False, symbols=["DORMANT1"]))
    db_session.flush()
    world.errors["MIDCAP1"] = kex.TokenException("expired")

    world.ingest()

    assert world.ingest_record["eligible_count"] == 3  # 2 watchlisted + MIDCAP1; the index is never eligible
    assert world.failed() == {"MIDCAP1": "session_expired"}
    assert "DORMANT1" in world.calls  # still downloaded, as before #357


def test_the_ingest_never_raises_when_the_report_cannot_be_built(world, monkeypatch):
    world.stocks(2)

    def broken(*a, **k):
        raise RuntimeError("report broke")

    monkeypatch.setattr(jobs.ingest_report, "build_report", broken)
    world.ingest()
    assert len(world.calls) == 3  # both stocks and the benchmark were still downloaded
    assert world.ingest_record is None


# ------------------------------------------------------------------- re-downloads in the retry window --


def test_session_expired_mid_run_alerts_once_after_the_deadline_with_log_in_to_kite(world):
    symbols = world.stocks(6)
    for s in symbols[3:]:
        world.errors[s] = KiteAuthError("no Kite session")

    world.ingest()
    assert set(world.failed().values()) == {"session_expired"}
    assert world.scan() == "partial"
    for hh, mm in ((15, 50), (16, 30), (16, 55)):
        world.tick(hh, mm)
    assert world.alerts == []
    assert world.ingest_record["attempts"] == 4

    world.tick(17, 0)
    world.tick(17, 5)
    assert len(world.alerts) == 1
    alert = world.alerts[0]
    assert "Log in to Kite" in alert
    assert all(s in alert for s in symbols[3:]) and symbols[0] not in alert
    assert world.ingest_record["alert_sent_at"] == at(17, 0).isoformat()


def test_two_of_three_recover_on_a_retry_and_one_alert_names_only_the_last(world):
    symbols = world.stocks(10)
    bad = symbols[:3]
    for s in bad:
        world.errors[s] = kex.NetworkException("Too many requests")
    world.ingest()
    world.scan()

    del world.errors[bad[0]], world.errors[bad[1]]
    world.calls.clear()
    world.tick(15, 50)
    assert sorted(world.calls) == sorted(bad)  # only the stocks still missing, not all ten
    assert world.failed() == {bad[2]: "rate_limited"}
    assert world.ingest_record["trigger"] == "retry" and world.ingest_record["attempts"] == 2
    assert world.ingest_record["fetched"] == 9

    for hh, mm in ((16, 0), (16, 55)):
        world.tick(hh, mm)
    assert world.alerts == []
    for hh, mm in ((17, 0), (17, 5), (17, 30)):
        world.tick(hh, mm)
    assert len(world.alerts) == 1
    assert bad[2] in world.alerts[0] and bad[0] not in world.alerts[0] and bad[1] not in world.alerts[0]
    assert ingest_report.REASON_TEXT["rate_limited"] in world.alerts[0]


def test_all_three_recover_so_there_is_no_alert(world):
    symbols = world.stocks(10)
    for s in symbols[:3]:
        world.errors[s] = kex.NetworkException("Too many requests")
    world.ingest()
    world.scan()

    world.errors.clear()
    world.tick(15, 50)
    assert world.ingest_record["failed"] == []
    assert world.ingest_record["last_full_success_ts"] == at(15, 50).isoformat()

    world.calls.clear()
    for hh, mm in ((15, 55), (17, 0), (17, 30)):
        world.tick(hh, mm)
    assert world.calls == []  # nothing failed: nothing re-downloaded
    assert world.alerts == []


def test_the_re_download_is_off_by_default():
    """Reporting only until the owner decides: a re-download can let a waiting scan (and its paper
    trades) run later the same day, which changes the trading path."""
    from swing_trade_ml.core.config import Settings

    assert Settings.model_fields["INGEST_RETRY_DOWNLOAD_ENABLED"].default is False


@pytest.mark.parametrize("enabled", [True, False])
def test_the_next_step_promises_a_retry_only_when_retries_download(monkeypatch, enabled):
    monkeypatch.setattr(ingest_report.settings, "INGEST_RETRY_DOWNLOAD_ENABLED", enabled)
    for reason in ingest_report.REASONS:
        text = ingest_report.next_step(reason)
        assert text and "{" not in text
        assert ("retry" in text) is (enabled and reason not in ("no_entitlement", "unknown"))
    assert ingest_report.next_step("session_expired").startswith("Log in to Kite.")


def test_with_the_re_download_off_retries_download_nothing_and_one_alert_names_all_missing(
    world, monkeypatch
):
    monkeypatch.setattr(jobs.settings, "INGEST_RETRY_DOWNLOAD_ENABLED", False)
    symbols = world.stocks(10)
    bad = symbols[:3]
    for s in bad:
        world.errors[s] = kex.NetworkException("Too many requests")
    world.ingest()
    world.scan()

    world.errors.clear()  # Zerodha would answer now, but nothing asks it again today
    world.calls.clear()
    for hh, mm in ((15, 50), (16, 30), (16, 55)):
        world.tick(hh, mm)
    assert world.calls == [] and world.alerts == []
    assert world.ingest_record["trigger"] == "daily_ingest" and world.ingest_record["attempts"] == 1

    for hh, mm in ((17, 0), (17, 5)):
        world.tick(hh, mm)
    assert len(world.alerts) == 1
    assert all(s in world.alerts[0] for s in bad)


@pytest.mark.parametrize("when", [at(15, 40), at(15, 44), at(17, 0), at(17, 30), at(11, 0, SATURDAY)])
def test_re_downloads_happen_only_inside_the_retry_window(world, when):
    symbols = world.stocks(3)
    world.errors[symbols[0]] = kex.GeneralException("boom")
    world.ingest()
    world.calls.clear()

    world.tick(when.hour, when.minute, when.date())
    assert world.calls == []


def test_yesterdays_report_is_not_re_downloaded(world):
    world.stocks(2)
    world.ingest_record = {"target_session": "2026-11-12", "failed": [{"symbol": "S00", "reason": "unknown"}]}
    world.tick(15, 50)
    assert world.calls == []


def test_a_missing_benchmark_candle_is_re_downloaded_and_the_index_cache_cleared(world, monkeypatch):
    symbols = world.stocks(3)
    world.errors[world.bench.tradingsymbol] = kex.NetworkException("down")
    world.errors[symbols[0]] = kex.NetworkException("down")
    world.ingest()
    assert world.scan() == "waiting"

    cleared: list[bool] = []
    from swing_trade_ml.ml import market_context

    monkeypatch.setattr(market_context, "clear_cache", lambda: cleared.append(True))
    world.errors.clear()
    world.calls.clear()
    world.tick(15, 50)
    assert sorted(world.calls) == sorted([world.bench.tradingsymbol, symbols[0]])
    assert cleared == [True]
    assert world.scan_record["status"] == "complete"  # the same retry then scanned with the new prices


def test_a_retry_skips_its_re_download_while_the_scan_claim_is_held(world, db_session):
    symbols = world.stocks(3)
    world.errors[symbols[0]] = kex.GeneralException("boom")
    world.ingest()
    world.scan()
    world.errors.clear()
    world.calls.clear()

    other = db_session.get_bind().engine.connect()
    try:
        assert other.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": scan_claim.LOCK_KEY}).scalar()
        world.tick(15, 50)
        assert world.calls == [] and world.ingest_record["attempts"] == 1
    finally:
        other.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": scan_claim.LOCK_KEY})
        other.close()

    world.tick(15, 55)
    assert world.calls == [symbols[0]] and world.ingest_record["failed"] == []


# ------------------------------------------------------------- one alert per session with the give-up --


def _no_prices_day(world) -> list[str]:
    symbols = world.stocks(4)
    world.errors[world.bench.tradingsymbol] = kex.NetworkException("down")
    for s in symbols[:2]:
        world.errors[s] = kex.TokenException("expired")
    world.ingest()
    assert world.scan() == "waiting"
    return symbols[:2]


def test_the_scan_giving_up_carries_the_missing_stocks_in_its_one_alert(world):
    missing = _no_prices_day(world)
    world.tick(16, 55)
    assert world.alerts == []

    for hh, mm in ((17, 0), (17, 5), (17, 30)):
        world.tick(hh, mm)
    world.scan(18, 0, trigger="recovery")

    assert len(world.alerts) == 1
    alert = world.alerts[0]
    assert "No daily scan for 13 Nov" in alert
    assert all(s in alert for s in missing) and "Log in to Kite" in alert
    assert world.ingest_record["alert_sent_at"] == at(17, 0).isoformat()
    assert world.scan_record["status"] == "gave_up"


def test_an_ingest_alert_asked_for_before_the_scan_gives_up_waits_for_it(world):
    missing = _no_prices_day(world)
    assert jobs.ingest_alert(now=at(17, 0)) == "waiting_for_scan"
    assert world.alerts == []

    world.tick(17, 0)
    world.tick(17, 5)
    assert len(world.alerts) == 1 and all(s in world.alerts[0] for s in missing)


def test_a_give_up_after_the_ingest_alert_does_not_repeat_the_stocks(world):
    missing = _no_prices_day(world)
    world.ingest_record = {**world.ingest_record, "alert_sent_at": at(17, 0).isoformat()}

    assert world.scan(17, 0, trigger="retry") == "gave_up"
    assert len(world.alerts) == 1
    assert "No daily scan for 13 Nov" in world.alerts[0]
    assert not any(s in world.alerts[0] for s in missing)

    world.tick(17, 5)
    assert len(world.alerts) == 1


def test_a_give_up_with_no_report_for_the_session_is_unchanged(world):
    world.ingest_record = None
    world.scan_record = None
    assert world.scan(17, 0, trigger="recovery") == "gave_up"
    assert len(world.alerts) == 1 and world.ingest_record is None


# --------------------------------------------- Codex review: sanitized job errors, report always written --


def test_a_crash_of_the_whole_download_job_is_reported_without_its_message(world, monkeypatch):
    noted: list[str] = []
    monkeypatch.setattr(jobs.job_runs, "note_failure", lambda exc: noted.append(type(exc).__name__))

    @contextmanager
    def broken_scope():
        raise kex.TokenException(f"Incorrect `api_key` or `access_token` {FAKE_TOKEN}")
        yield  # pragma: no cover

    monkeypatch.setattr(jobs, "session_scope", broken_scope)
    with capture_logs() as logs:
        world.ingest()

    assert noted == ["TokenException"]
    assert FAKE_TOKEN not in repr(logs)
    assert len(world.alerts) == 1 and FAKE_TOKEN not in world.alerts[0]
    assert ingest_report.REASON_TEXT["session_expired"].lower() in world.alerts[0].lower()
    assert ingest_report.next_step("session_expired") in world.alerts[0]
    entry = next(e for e in logs if e["event"] == "job.failed")
    assert entry["error_kind"] == "TokenException" and entry["reason"] == "session_expired"
    assert "error" not in entry


def _break(monkeypatch, step: str) -> None:
    def broken(*a, **k):
        raise kex.GeneralException(f"boom {FAKE_TOKEN}")

    if step == "index":
        monkeypatch.setattr(ingestion, "backfill_index", broken)
    elif step == "context":
        monkeypatch.setattr(ingestion, "backfill_context_indices", broken)
    elif step == "cache":
        from swing_trade_ml.ml import market_context

        monkeypatch.setattr(market_context, "clear_cache", broken)
    elif step == "snapshot":
        from swing_trade_ml.services import watchlist_snapshots

        monkeypatch.setattr(watchlist_snapshots, "record_watchlist_snapshot", broken)


@pytest.mark.parametrize("step", ["index", "context", "cache", "snapshot"])
def test_a_later_step_failing_still_writes_the_report_and_reports_it_sanitized(world, monkeypatch, step):
    symbols = world.stocks(3)
    world.errors[symbols[0]] = kex.NetworkException("Too many requests")
    _break(monkeypatch, step)

    with capture_logs() as logs:
        world.ingest()

    report = world.ingest_record
    assert report is not None and report["trigger"] == "daily_ingest"
    assert report["fetched"] == 2 and world.failed() == {symbols[0]: "rate_limited"}
    assert len(world.alerts) == 1 and FAKE_TOKEN not in world.alerts[0]
    assert ingest_report.REASON_TEXT["provider_error"] in world.alerts[0]
    assert FAKE_TOKEN not in repr(logs)


def test_the_groww_holdings_download_still_runs_beside_the_report(world, monkeypatch):
    """Groww holdings get their display-only prices (#388) in the same job, after the scan stocks, and
    skip anything already downloaded. They are not scan stocks, so they never enter the report."""
    symbols = world.stocks(2)
    calls: list[set[str]] = []
    monkeypatch.setattr(jobs, "_ingest_groww_held", lambda db, already: calls.append(set(already)))

    world.ingest()

    assert len(calls) == 1 and set(symbols) <= calls[0]
    assert {s["symbol"] for s in world.ingest_record["stocks"]} == set(symbols)


def test_a_failed_groww_holdings_download_never_stops_the_report_or_alerts(world, monkeypatch, db_session):
    world.stocks(2)
    snapshots: list[bool] = []
    # In production every stock's candles are committed as they arrive, so the Groww step's rollback
    # keeps them. The test's single outer transaction would lose them instead, so the rollback is noted only.
    rollbacks: list[bool] = []
    monkeypatch.setattr(db_session, "rollback", lambda: rollbacks.append(True))

    def broken(db):
        raise kex.GeneralException(f"boom {FAKE_TOKEN}")

    monkeypatch.setattr(jobs, "groww_held_symbols", broken)
    from swing_trade_ml.services import watchlist_snapshots

    monkeypatch.setattr(watchlist_snapshots, "record_watchlist_snapshot", lambda db: snapshots.append(True))
    with capture_logs() as logs:
        world.ingest()

    assert world.ingest_record is not None and world.ingest_record["fetched"] == 2
    assert snapshots == [True] and world.alerts == [] and rollbacks
    assert FAKE_TOKEN not in repr(logs)


def test_a_crashed_stock_download_still_writes_the_report_with_its_reason(world, monkeypatch):
    world.stocks(2)

    def broken(*a, **k):
        raise kex.TokenException(f"expired {FAKE_TOKEN}")

    monkeypatch.setattr(ingestion, "backfill_watchlist", broken)
    with capture_logs() as logs:
        world.ingest()

    assert world.failed() == {"S00": "session_expired", "S01": "session_expired"}
    assert len(world.alerts) == 1 and FAKE_TOKEN not in world.alerts[0] + repr(logs)


# ------------------------------------------------------------------- Codex review: one result per stock --


def _by_symbol(report: dict) -> dict[str, tuple[str, str | None]]:
    return {s["symbol"]: (s["status"], s["reason"]) for s in report["stocks"]}


def test_the_report_keeps_a_result_for_every_eligible_stock(world):
    fresh = world.stocks(3, prefix="F")
    world.stocks(2, prefix="C", session=True)
    world.errors[fresh[0]] = kex.TokenException("expired")
    world.ingest()

    report = world.ingest_record
    assert [s["symbol"] for s in report["stocks"]] == sorted(["F00", "F01", "F02", "C00", "C01"])
    assert _by_symbol(report) == {
        "F00": ("failed", "session_expired"),
        "F01": ("fetched", None),
        "F02": ("fetched", None),
        "C00": ("current", None),
        "C01": ("current", None),
    }
    statuses = [s["status"] for s in report["stocks"]]
    assert statuses.count("fetched") == report["fetched"] == 2
    assert statuses.count("current") == report["current"] == 2
    failed = [
        {"symbol": s["symbol"], "reason": s["reason"]} for s in report["stocks"] if s["status"] == "failed"
    ]
    assert failed == report["failed"]


def test_a_retry_keeps_current_stocks_current_and_marks_a_recovered_stock_fetched(world):
    fresh = world.stocks(3, prefix="F")
    world.stocks(1, prefix="C", session=True)
    world.errors[fresh[0]] = kex.NetworkException("Too many requests")
    world.errors[fresh[1]] = kex.NetworkException("Too many requests")
    world.ingest()
    world.scan()

    del world.errors[fresh[0]]
    world.tick(15, 50)

    report = world.ingest_record
    assert _by_symbol(report) == {
        "F00": ("fetched", None),
        "F01": ("failed", "rate_limited"),
        "F02": ("fetched", None),
        "C00": ("current", None),
    }
    assert (report["fetched"], report["current"], len(report["failed"])) == (2, 1, 1)


# --------------------------------------------- Codex review: alert marked sent only after delivery --


def _session_expired_day(world) -> list[str]:
    symbols = world.stocks(4)
    for s in symbols[2:]:
        world.errors[s] = KiteAuthError("no Kite session")
    world.ingest()
    assert world.scan() == "partial"
    return symbols[2:]


def test_a_failed_alert_send_is_retried_and_delivered_once(world):
    missing = _session_expired_day(world)
    world.deliver = [False]

    world.tick(17, 0)
    assert len(world.sends) == 1 and world.alerts == []
    assert world.ingest_record["alert_sent_at"] is None

    world.tick(17, 5)
    assert len(world.sends) == 2 and len(world.alerts) == 1
    assert all(s in world.alerts[0] for s in missing)
    assert world.ingest_record["alert_sent_at"] == at(17, 5).isoformat()

    for hh, mm in ((17, 10), (17, 30), (17, 55)):
        world.tick(hh, mm)
    assert len(world.sends) == 2 and len(world.alerts) == 1
    assert world.ingest_record["alert_sent_at"] == at(17, 5).isoformat()


def test_a_delivered_alert_is_never_sent_again(world):
    _session_expired_day(world)
    for hh, mm in ((17, 0), (17, 5), (17, 30), (17, 55)):
        world.tick(hh, mm)
    assert len(world.sends) == 1 and len(world.alerts) == 1


def test_a_failed_give_up_send_leaves_the_stock_list_for_a_later_tick(world):
    missing = _no_prices_day(world)
    world.deliver = [False, False]  # the give-up alert, then the same tick's stock-list alert

    world.tick(17, 0)
    assert len(world.sends) == 2 and world.alerts == []
    assert "No daily scan for 13 Nov" in world.sends[0] and all(s in world.sends[0] for s in missing)
    assert world.scan_record["status"] == "gave_up"
    assert world.ingest_record["alert_sent_at"] is None

    world.tick(17, 5)
    assert len(world.sends) == 3 and len(world.alerts) == 1
    assert all(s in world.alerts[0] for s in missing)
    assert "No daily scan" not in world.alerts[0]  # the scan's own alert is not repeated
    assert world.ingest_record["alert_sent_at"] == at(17, 5).isoformat()

    world.tick(17, 10)
    assert len(world.sends) == 3


# -- #755 review (medium): the list is checked again just before it is sent ---------------------------
# A backfill after 15:40 (admin button or CLI) adds candles without rewriting the 15:40 report, so the
# alert must not name a stock that already has its price.


def _backfill(world, symbol: str) -> None:
    inst = world.db.query(Instrument).filter_by(tradingsymbol=symbol, exchange="NSE").one()
    world.db.add(
        Candle(
            instrument_id=inst.id,
            interval="day",
            ts=midnight(FRIDAY),
            open=100,
            high=102,
            low=99,
            close=101,
            volume=5000,
        )
    )
    world.db.flush()


def test_a_stock_backfilled_after_the_report_is_left_out_of_the_alert(world):
    missing = _session_expired_day(world)
    _backfill(world, missing[0])  # the owner logged in and ran a backfill at 16:15

    world.tick(17, 0)
    assert len(world.alerts) == 1
    alert = world.alerts[0]
    assert missing[1] in alert and missing[0] not in alert
    assert "1 stock(s) still have no price" in alert


def test_no_alert_when_every_missing_stock_was_backfilled(world):
    missing = _session_expired_day(world)
    for s in missing:
        _backfill(world, s)

    for hh, mm in ((17, 0), (17, 5), (17, 30)):
        world.tick(hh, mm)
    assert world.sends == []


def test_the_give_up_alert_leaves_out_a_stock_backfilled_after_the_report(world):
    missing = _no_prices_day(world)
    _backfill(world, missing[0])

    world.tick(17, 0)
    assert len(world.alerts) == 1
    alert = world.alerts[0]
    assert "No daily scan for 13 Nov" in alert
    assert missing[1] in alert and missing[0] not in alert


def test_a_recheck_that_finds_nothing_missing_says_so(world):
    for s in _session_expired_day(world):
        _backfill(world, s)
    world.tick(17, 0)  # the scan's outcome is known by now

    assert jobs.ingest_alert(now=at(17, 5)) == "nothing_missing"  # not "already_sent": nothing was sent
