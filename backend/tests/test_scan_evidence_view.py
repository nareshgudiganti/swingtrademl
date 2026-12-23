# ruff: noqa: E501 (long lines in test code)
"""V2-M01-T03 S1: the read-only scan evidence view (what is stored about one day's 15:45 scan).

Rules pinned here: it reads only (SELECT statements, no row written); every piece that is not stored says
"Not recorded"; nothing past is rebuilt as if it were stored (the one rebuilt piece, the price bars as known at
15:45, is labelled as rebuilt); the route is owner only.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pytest
from sqlalchemy import event, func, select

from brain_m18_fixtures import instrument as m18_instrument
from brain_m18_fixtures import signal as m18_signal
from brain_m18_fixtures import v1_strategy
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.identity import ScoreLedger
from swing_trade_ml.db.models.market import Candle, CandleArrival, CandleCorrection
from swing_trade_ml.db.models.ml import MLModel, Prediction, PredictionRevision
from swing_trade_ml.db.models.trading import Signal
from swing_trade_ml.services import scan_evidence
from swing_trade_ml.services.identity import ledger, writer
from test_tenant_isolation import API, make_user

DAY = date(2026, 12, 15)  # a Tuesday
NOW = datetime(2026, 12, 22, 10, 0, tzinfo=IST)
OWNER = {"X-API-Key": "test-api-key"}
_tokens = iter(range(973_000, 973_900))


def _stock(db, symbol: str):
    inst = m18_instrument(db, symbol, next(_tokens))
    return inst, writer.ensure_for_instrument(db, inst)


def _ts(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=IST).astimezone(UTC)


def _bar(db, inst, day: date, close: float = 100.0, *, arrived: datetime | None = None) -> None:
    db.add(
        Candle(
            instrument_id=inst.id,
            interval="day",
            ts=_ts(day),
            open=close,
            high=close + 1,
            low=close - 1,
            close=close,
            volume=1000,
        )
    )
    if arrived is not None:
        db.add(CandleArrival(instrument_id=inst.id, interval="day", ts=_ts(day), received_at=arrived))
    db.flush()


def _score(db, sec_id, score, *, status="scored", note=None, recipe=None, version="v1", day=DAY):
    return ledger.append_score(
        db,
        security_id=sec_id,
        session_date=day,
        source="v1_scan",
        score=score,
        status=status,
        horizon_days=15,
        model_name="swing_classifier",
        model_version=version,
        scan_key=f"v1:{day}",
        note=note,
        recipe=recipe,
    )


RECIPE = {
    "recipe_id": "abc123",
    "model": {
        "name": "swing_classifier",
        "version": "v1",
        "horizon_days": 15,
        "artifact_sha16": "deadbeefdeadbeef",
    },
    "feature_code_sha": {"ml/features.py": "f" * 64},
}


def _build(db, day=DAY):
    return scan_evidence.build(db, day, NOW)


# ----------------------------------------------------------------------------- a day with stored pieces


def test_scores_come_from_the_ledger_with_the_model_and_recipe(db_session):
    _, sa = _stock(db_session, "EVA")
    _score(db_session, sa, 0.71, recipe=RECIPE)
    out = _build(db_session)["scores"]
    assert out["recorded"] is True and out["total"] == 1
    row = out["rows"][0]
    assert row["symbol"] == "EVA" and row["score"] == 0.71 and row["status"] == "scored"
    assert row["model"] == "swing_classifier:v1" and row["horizon_days"] == 15 and row["revision"] == 1
    recipes = _build(db_session)["recipes"]
    assert recipes["recorded"] is True and recipes["items"][0]["artifact_sha16"] == "deadbeefdeadbeef"
    assert recipes["rows_without_recipe"] == 0


def test_a_changed_score_shows_the_latest_and_the_first(db_session):
    _, sec = _stock(db_session, "EVB")
    _score(db_session, sec, 0.90, recipe=RECIPE)
    _score(db_session, sec, 0.80, recipe=RECIPE)
    row = _build(db_session)["scores"]["rows"][0]
    assert row["score"] == 0.80 and row["revision"] == 2 and row["first_score"] == 0.90


def test_a_gap_is_shown_as_a_gap_with_its_note_never_as_a_score(db_session):
    _, sec = _stock(db_session, "EVC")
    _score(db_session, sec, None, status="missing", note="no score was produced for this stock in this scan")
    out = _build(db_session)["scores"]
    row = out["rows"][0]
    assert row["score"] is None and row["status"] == "missing" and "no score" in row["note"]
    assert out["counts"]["missing"] == 1


def test_rows_with_no_recipe_are_counted_and_say_recipe_not_recorded(db_session):
    _, sec = _stock(db_session, "EVD")
    _score(db_session, sec, 0.6)
    rec = _build(db_session)["recipes"]
    assert rec["rows_without_recipe"] == 1 and "Not recorded" in rec["message"]


def test_decisions_are_the_stored_signals_of_that_session(db_session):
    inst, _ = _stock(db_session, "EVE")
    strat = v1_strategy(db_session, "ev-strat")
    sig = m18_signal(db_session, strat, inst, DAY)
    sig.signal_key = f"{strat.id}:{inst.id}:paper:BUY:15:{DAY.isoformat()}"
    other = m18_signal(db_session, strat, inst, DAY + timedelta(days=1))
    other.signal_key = f"{strat.id}:{inst.id}:paper:BUY:15:{(DAY + timedelta(days=1)).isoformat()}"
    db_session.flush()
    out = _build(db_session)["decisions"]
    assert out["recorded"] is True and out["total"] == 1 and out["counts"] == {"BUY": 1}
    assert out["rows"][0]["symbol"] == "EVE" and out["rows"][0]["strategy"] == "ev-strat"


def test_predictions_and_their_revisions_are_counted_for_the_bar(db_session):
    inst, _ = _stock(db_session, "EVF")
    model = MLModel(
        name="swing_classifier",
        version="v1",
        algorithm="x",
        status="active",
        artifact_path="/x",
        feature_names=["f"],
        metrics={},
        prediction_horizon_days=15,
    )
    db_session.add(model)
    db_session.flush()
    db_session.add(
        Prediction(
            model_id=model.id,
            instrument_id=inst.id,
            ts=_ts(DAY),
            predicted_class=1,
            probability=0.7,
            price_at_prediction=100.0,
            features={},
        )
    )
    for rev in (1, 2):
        db_session.add(
            PredictionRevision(
                model_id=model.id,
                instrument_id=inst.id,
                ts=_ts(DAY),
                revision=rev,
                predicted_class=1,
                probability=0.6 + rev / 10,
                price_at_prediction=100.0,
                horizon_days=15,
            )
        )
    db_session.flush()
    out = _build(db_session)["predictions"]
    assert out["recorded"] is True and out["count"] == 1 and out["revisions"] == 2


# ----------------------------------------------------------------------------- not recorded, never invented


def test_a_day_with_nothing_stored_says_not_recorded_everywhere(db_session):
    out = _build(db_session, date(2026, 12, 17))
    for part in ("scores", "decisions", "predictions", "recipes", "scan_record", "inputs_rebuilt"):
        assert out[part]["recorded"] is False, part
        assert "Not recorded" in out[part]["message"], part
    assert any("feature values" in x.lower() for x in out["not_recorded"])
    assert any("stock list" in x.lower() for x in out["not_recorded"])
    assert any("settings" in x.lower() for x in out["not_recorded"])


def test_the_scan_record_is_shown_only_for_the_session_the_file_holds(db_session, monkeypatch):
    from swing_trade_ml.workers import heartbeat

    monkeypatch.setattr(
        heartbeat,
        "read_last_scan",
        lambda: {
            "target_session": DAY.isoformat(),
            "status": "complete",
            "trigger": "scheduled",
            "attempts": 1,
            "instruments_evaluated": 30,
            "skipped_stale": ["x: old"],
            "skipped_stale_count": 1,
            "errors": 0,
            "signals_generated": 12,
            "ts": "2026-12-15T15:46:00+05:30",
        },
    )
    here = _build(db_session, DAY)["scan_record"]
    assert here["recorded"] is True and here["status"] == "complete" and here["produced_by"] == "scheduled"
    assert "replaces" in here["message"]
    other = _build(db_session, DAY - timedelta(days=1))["scan_record"]
    assert other["recorded"] is False and "Not recorded" in other["message"]


# ----------------------------------------------------------------------------- the rebuilt inputs, labelled


def test_bars_as_known_at_1545_are_rebuilt_and_labelled_and_a_later_correction_shows(db_session):
    inst, sec = _stock(db_session, "EVG")
    at_1545 = datetime.combine(DAY, time(15, 45), tzinfo=IST)
    _bar(db_session, inst, DAY, close=105.0, arrived=at_1545 - timedelta(minutes=5))
    db_session.add(
        CandleCorrection(
            instrument_id=inst.id,
            interval="day",
            ts=_ts(DAY),
            old_open=100,
            old_high=101,
            old_low=99,
            old_close=100.0,
            old_volume=1000,
            new_open=105,
            new_high=106,
            new_low=104,
            new_close=105.0,
            new_volume=1000,
            corrected_at=at_1545 + timedelta(hours=2),
        )
    )
    _score(db_session, sec, 0.7, recipe=RECIPE)
    db_session.flush()
    part = _build(db_session)["inputs_rebuilt"]
    assert part["recorded"] is True and "rebuilt" in part["message"].lower()
    row = part["rows"][0]
    assert row["symbol"] == "EVG" and row["state"] == "known"
    assert row["close_as_known"] == 100.0 and row["close_now"] == 105.0 and row["changed_since"] is True


def test_a_bar_that_arrived_after_1545_is_not_yet_arrived_not_guessed(db_session):
    inst, sec = _stock(db_session, "EVH")
    at_1545 = datetime.combine(DAY, time(15, 45), tzinfo=IST)
    _bar(db_session, inst, DAY, arrived=at_1545 + timedelta(minutes=30))
    _score(db_session, sec, 0.7, recipe=RECIPE)
    row = _build(db_session)["inputs_rebuilt"]["rows"][0]
    assert row["state"] == "not_yet_arrived" and row["close_as_known"] is None


# ----------------------------------------------------------------------------- read only, and the route


def test_the_view_only_selects_and_writes_nothing(db_session):
    inst, sec = _stock(db_session, "EVI")
    _bar(db_session, inst, DAY)
    _score(db_session, sec, 0.7, recipe=RECIPE)
    before = db_session.scalar(select(func.count()).select_from(ScoreLedger))
    statements: list[str] = []
    engine = db_session.get_bind()

    def grab(conn, cursor, statement, *a):
        statements.append(statement.lstrip().split(None, 1)[0].upper())

    event.listen(engine, "before_cursor_execute", grab)
    try:
        _build(db_session)
    finally:
        event.remove(engine, "before_cursor_execute", grab)
    assert statements and set(statements) == {"SELECT"}
    assert db_session.scalar(select(func.count()).select_from(ScoreLedger)) == before
    assert db_session.scalar(select(func.count()).select_from(Signal)) is not None


def test_the_route_is_owner_only_and_validates_the_day(client, db_session):
    _, member = make_user(db_session, "ev-member")
    url = f"{API}/ops/scan-evidence"
    assert client.get(url, params={"day": DAY.isoformat()}, headers=member).status_code == 403
    ok = client.get(url, params={"day": DAY.isoformat()}, headers=OWNER)
    assert ok.status_code == 200 and ok.json()["session"] == DAY.isoformat()
    future = (datetime.now(IST).date() + timedelta(days=3)).isoformat()
    assert client.get(url, params={"day": future}, headers=OWNER).status_code == 400
    assert client.get(url, params={"day": "not-a-date"}, headers=OWNER).status_code == 422
    assert client.get(url, headers=OWNER).status_code == 422


@pytest.mark.parametrize("method", ["post", "put", "delete", "patch"])
def test_the_route_accepts_get_only(client, method):
    r = getattr(client, method)(f"{API}/ops/scan-evidence", headers=OWNER)
    assert r.status_code == 405


def test_an_ops_service_key_cannot_read_it(client, db_session):
    from swing_trade_ml.services import service_keys

    key = service_keys.create_key(db_session, name="ev-ops", scope="read_ops", created_by="o")[1]
    r = client.get(f"{API}/ops/scan-evidence", params={"day": DAY.isoformat()}, headers={"X-API-Key": key})
    assert r.status_code == 403


# ----------------------------------------------------------------------------- identity and the trial seal


def test_a_renamed_stock_keeps_one_id_and_shows_the_symbol_it_had_on_that_day(db_session):
    from identity_fixtures import seed_renamed_stock

    stock = seed_renamed_stock(db_session, renamed_on=date(2026, 12, 16))
    _bar(db_session, stock.instrument, DAY)
    _score(db_session, stock.security_id, 0.7, recipe=RECIPE)
    before = _build(db_session, DAY)["scores"]["rows"][0]
    assert (
        before["symbol"] == stock.old_symbol and before["security_id"] == stock.security_id
    )  # DAY is before the rename
    _score(db_session, stock.security_id, 0.65, day=date(2026, 12, 16), recipe=RECIPE)
    _score(db_session, stock.security_id, 0.66, day=date(2026, 12, 17), recipe=RECIPE)
    after = _build(db_session, date(2026, 12, 17))["scores"]["rows"][0]
    assert after["symbol"] == stock.new_symbol and after["security_id"] == stock.security_id
    # the bar is found through the identity read API, so the renamed stock's price history is still matched
    assert _build(db_session, DAY)["inputs_rebuilt"]["rows"][0]["state"] != "price_history_not_found"


def test_the_view_never_carries_an_outcome_or_a_result_even_on_a_sealed_day(db_session, monkeypatch):
    """Trial seal (evidence plan amendment 1): no outcome, return, hit rate or best/worst move may be shown for the
    brain's live ideas. The view reads signals but never their outcome fields; this pins that, with the seal ON."""
    import json

    from swing_trade_ml.services import trial_seal

    monkeypatch.setattr(trial_seal, "SEALED", True)
    inst, _ = _stock(db_session, "EVSEAL")
    strat = v1_strategy(db_session, "ev-seal-strat")
    sig = m18_signal(db_session, strat, inst, DAY, outcome="TARGET_HIT", outcome_pct=0.0777)
    sig.signal_key = f"{strat.id}:{inst.id}:paper:BUY:15:{DAY.isoformat()}"
    db_session.flush()
    out = _build(db_session)
    body = json.dumps(out, default=str)
    for leak in ("0.0777", "7.77", "TARGET_HIT"):
        assert leak not in body, leak
    keys = {k for row in out["decisions"]["rows"] for k in row}
    assert not {
        k for k in keys if "outcome" in k or "return" in k or k in {"hit", "net", "max_up", "max_down"}
    }
