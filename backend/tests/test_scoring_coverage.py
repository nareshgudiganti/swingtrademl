"""#259: scoring coverage evidence. "Checked" is never shown as "scored".

A small world: a large-cap strategy on the watchlist, a mid-cap strategy with its own symbols. The report
counts, per model and tier, how many of the intended stocks have a stored score for the session, how
many only an older one, and how many none.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from itertools import count

import pytest

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.trading import StockScore, Strategy
from swing_trade_ml.services import scoring_coverage as cov

SESSION = date(2026, 12, 8)  # Tuesday
OLDER = date(2026, 12, 7)
EVENING = datetime.combine(SESSION, time(18, 0), tzinfo=IST)
JUST_AFTER_SCAN = datetime.combine(SESSION, time(16, 10), tzinfo=IST)
_tokens = count(259_500)


@pytest.fixture(autouse=True)
def _only_this_world(db_session):
    """Switch off every strategy another test left in the shared test database."""
    db_session.query(Strategy).update({"is_active": False})
    db_session.flush()


def _stock(db, symbol: str, *, watch: bool = False, with_price: bool = True) -> Instrument:
    inst = Instrument(
        instrument_token=next(_tokens),
        tradingsymbol=symbol,
        exchange="NSE",
        is_watchlisted=watch,
        is_active=True,
    )
    db.add(inst)
    db.flush()
    if with_price:
        ts = datetime.combine(SESSION, time(0), tzinfo=IST)
        db.add(Candle(instrument_id=inst.id, interval="day", ts=ts, open=1, high=1, low=1, close=1, volume=1))
        db.flush()
    return inst


def _score(db, inst: Instrument, model: str, day: date) -> None:
    db.add(
        StockScore(
            instrument_id=inst.id,
            as_of=day,
            score=0.6,
            band="strong",
            model_version=f"{model}:v1",
            model_name=model,
        )
    )
    db.flush()


def _strategy(db, name: str, model: str, symbols: list[str]) -> None:
    db.add(
        Strategy(
            name=name,
            strategy_type="ml_swing",
            mode="paper",
            is_active=True,
            symbols=symbols,
            params={"model_name": model},
        )
    )
    db.flush()


@pytest.fixture()
def world(db_session):
    large = [_stock(db_session, f"CV{i}") for i in range(4)]
    mid = [_stock(db_session, f"CM{i}") for i in range(3)]
    _strategy(db_session, "cov_large", "swing_classifier", [i.tradingsymbol for i in large])
    _strategy(db_session, "cov_mid", "swing_classifier_midcap", [i.tradingsymbol for i in mid])
    return {"large": large, "mid": mid}


def _model(report, name):
    return next(m for m in report["models"] if m["model"] == name)


def test_scored_stale_and_missing_are_kept_apart(db_session, world):
    large, mid = world["large"], world["mid"]
    for inst in large[:3]:
        _score(db_session, inst, "swing_classifier", SESSION)
    _score(
        db_session, large[3], "swing_classifier", OLDER
    )  # only an older score: stale, never copied forward
    _score(db_session, mid[0], "swing_classifier_midcap", SESSION)  # the other two mid caps: never scored
    report = cov.build(db_session, EVENING)
    big, small = _model(report, "swing_classifier"), _model(report, "swing_classifier_midcap")
    assert (big["intended"], big["scored"], big["stale"], big["missing"]) == (4, 3, 1, 0)
    assert big["stale_symbols"] == ["CV3"] and big["coverage"] == 0.75
    assert (small["intended"], small["scored"], small["stale"], small["missing"]) == (3, 1, 0, 2)
    assert small["missing_symbols"] == ["CM1", "CM2"]
    assert report["totals"]["intended"] == 7 and report["totals"]["scored"] == 4
    assert report["totals"]["stale"] == 1 and report["totals"]["missing"] == 2
    assert report["session"] == SESSION.isoformat()


def test_checked_is_not_scored(db_session, world):
    """Every stock has its price (checked) and nothing is scored: scored must read 0, not 7."""
    report = cov.build(db_session, EVENING)
    assert report["universe"]["with_price_on_session"] == 7
    assert report["totals"]["scored"] == 0 and report["totals"]["coverage"] == 0.0
    assert "Checked is not scored" in report["note"]


def test_coverage_by_tier_and_the_latest_scoring_time_per_model(db_session, world):
    _score(db_session, world["large"][0], "swing_classifier", SESSION)
    _score(db_session, world["mid"][0], "swing_classifier_midcap", OLDER)
    report = cov.build(db_session, EVENING)
    tiers = {t["tier"]: t for t in report["tiers"]}
    assert set(tiers) == {"large", "midcap"}
    assert (tiers["large"]["scored"], tiers["midcap"]["scored"], tiers["midcap"]["stale"]) == (1, 0, 1)
    big, small = _model(report, "swing_classifier"), _model(report, "swing_classifier_midcap")
    assert big["latest_scored_session"] == SESSION.isoformat() and big["latest_scoring_at"]
    assert small["latest_scored_session"] == OLDER.isoformat()
    never = cov.build(db_session, EVENING)  # a model with no row at all has no timestamp, not a made-up one
    db_session.query(StockScore).delete()
    db_session.flush()
    assert _model(cov.build(db_session, EVENING), "swing_classifier")["latest_scoring_at"] is None
    assert never["session"] == SESSION.isoformat()


def test_a_stock_without_its_price_is_counted_apart(db_session):
    a = _stock(db_session, "NP1")
    _stock(db_session, "NP2", with_price=False)
    _strategy(db_session, "cov_np", "swing_classifier", ["NP1", "NP2"])
    _score(db_session, a, "swing_classifier", SESSION)
    report = cov.build(db_session, EVENING)
    big = _model(report, "swing_classifier")
    assert (big["intended"], big["with_price"], big["scored"], big["missing"]) == (2, 1, 1, 1)


def test_the_brain_nightly_count_is_decided_not_scored(db_session):
    now = datetime.now(UTC)
    db_session.add(
        BrainRun(
            id="cov-nightly",
            kind="nightly",
            status="done",
            live=True,
            book="paper",
            as_of=now,
            started_at=now,
            modules={},
            trace=[],
        )
    )
    db_session.flush()
    for i in range(5):
        db_session.add(
            BrainDecision(
                run_id="cov-nightly",
                symbol=f"B{i}",
                kind="idea",
                word="WAIT",
                reasons=["x"],
                confidence=0.5 if i < 2 else None,
                score_source="model" if i < 2 else None,
            )
        )
    db_session.flush()
    nightly = cov.build(db_session, EVENING)["brain_nightly"]
    assert (
        nightly["ideas_decided"] == 5
        and nightly["with_model_score"] == 2
        and nightly["without_model_score"] == 3
    )


def test_no_strategy_means_nothing_is_expected_and_not_a_failure(db_session):
    row = cov.check(db_session, EVENING)
    assert row["ok"] is True and row["level"] == "info"


def test_the_daily_check_row_names_what_is_below_the_line(db_session, world):
    for inst in world["large"]:
        _score(db_session, inst, "swing_classifier", SESSION)
    ok = cov.check(db_session, EVENING)
    assert ok["name"] == "Scoring coverage" and ok["ok"] is False and ok["level"] == "warn"
    assert "swing_classifier 4 of 4" in ok["detail"] and "swing_classifier_midcap 0 of 3" in ok["detail"]
    assert "3 never scored" in ok["detail"]
    for inst in world["mid"]:
        _score(db_session, inst, "swing_classifier_midcap", SESSION)
    good = cov.check(db_session, EVENING)
    assert good["ok"] is True and good["level"] == "ok"


def test_a_gap_just_after_the_scan_is_information_not_a_fault(db_session, world):
    row = cov.check(db_session, JUST_AFTER_SCAN)
    assert row["ok"] is True and row["level"] == "info" and "may still be running" in row["detail"]


def test_the_daily_check_carries_the_row(db_session, world, tmp_path):
    from swing_trade_ml.services import brain_daily_check as daily

    result = daily.compute(db_session, EVENING.astimezone(UTC), backup_dir=str(tmp_path))
    row = next(c for c in result["checks"] if c["name"] == "Scoring coverage")
    assert row["level"] == "warn" and result["status"] == "check"


def test_the_report_writes_nothing(db_session, world):
    before = db_session.query(StockScore).count()
    cov.build(db_session, EVENING)
    cov.check(db_session, EVENING)
    assert db_session.query(StockScore).count() == before


def test_the_owner_endpoint(client, db_session, world):
    body = client.get("/api/v1/ops/scoring-coverage", headers={"X-API-Key": "test-api-key"}).json()
    assert {"session", "universe", "totals", "models", "tiers", "brain_nightly", "note"} <= set(body)
    assert client.get("/api/v1/ops/scoring-coverage").status_code in (401, 403)
