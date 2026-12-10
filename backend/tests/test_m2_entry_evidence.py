"""M2: a Portfolio position carries the brain's decision as STORED at entry and today's ledger score.

A Reports row carries the model and WHY lines saved with its first decision. Fictional stocks only.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from itertools import count
from zoneinfo import ZoneInfo

import pytest

from identity_fixtures import instrument, seed_renamed_stock
from swing_trade_ml.core.enums import PositionStatus
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.trading import Position, Strategy
from swing_trade_ml.services import idea_report, trial_seal
from swing_trade_ml.services.identity import ledger, writer

IST = ZoneInfo("Asia/Kolkata")
HEADERS = {"X-API-Key": "test-api-key"}
_run_n = count(1)
_strat_n = count(1)


@pytest.fixture(autouse=True)
def _unsealed(monkeypatch):
    monkeypatch.setattr(trial_seal, "SEALED", False)


def _run(db, day: date, *, hour=21):
    run = BrainRun(
        id=f"m2-run-{next(_run_n)}",
        kind="nightly",
        book="paper",
        live=True,
        status="done",
        as_of=datetime(day.year, day.month, day.day, hour, 0, tzinfo=IST),
        banner_mode="NORMAL",
    )
    db.add(run)
    db.flush()
    return run


def _decision(db, run, symbol, *, word="TRADE", score=0.81, model_version="swing_v7", reasons=None):
    db.add(
        BrainDecision(
            run_id=run.id,
            symbol=symbol,
            kind="idea",
            word=word,
            confidence=score,
            score_source="model",
            reasons=reasons if reasons is not None else ["Looks good."],
            model_version=model_version,
            horizon_days=15,
        )
    )
    db.flush()


def _position(db, inst, *, strategy_type="brain", entry_at):
    strat = Strategy(
        name=f"m2_{strategy_type}_{next(_strat_n)}",
        strategy_type=strategy_type,
        mode="paper",
        is_active=True,
        params={},
        execution_mode="advisory",
    )
    db.add(strat)
    db.flush()
    pos = Position(
        strategy_id=strat.id,
        instrument_id=inst.id,
        mode="paper",
        quantity=10,
        entry_price=100.0,
        current_price=101.0,
        stop_loss=96.0,
        entry_at=entry_at,
        status=PositionStatus.OPEN,
        entry_confidence=0.9,
        last_confidence=0.9,
    )
    db.add(pos)
    db.commit()
    return pos


def _row(client, symbol):
    resp = client.get("/api/v1/portfolio/positions/detailed?book=all", headers=HEADERS)
    assert resp.status_code == 200
    return next(r for r in resp.json() if r["symbol"] == symbol)


def _entry_at(day: date):
    return datetime(day.year, day.month, day.day, 9, 30, tzinfo=IST).astimezone(UTC)


def test_the_entry_decision_is_the_stored_one_and_survives_a_later_rescore(client, db_session):
    inst = instrument(db_session, "M2KEEP")
    _position(db_session, inst, entry_at=_entry_at(date(2026, 11, 3)))
    _decision(db_session, _run(db_session, date(2026, 11, 2)), "M2KEEP", word="TRADE", score=0.81)
    first = _row(client, "M2KEEP")["entry_decision"]
    assert first["recorded"] is True and first["word"] == "TRADE" and first["score"] == 0.81
    assert first["model_version"] == "swing_v7" and first["session"] == "2026-11-02"
    # Later nights re-score the same stock differently, and a re-run of the entry night lands too.
    _decision(
        db_session,
        _run(db_session, date(2026, 11, 4)),
        "M2KEEP",
        word="AVOID",
        score=0.20,
        model_version="v9",
    )
    _decision(
        db_session,
        _run(db_session, date(2026, 11, 10)),
        "M2KEEP",
        word="WAIT",
        score=0.10,
        model_version="v9",
    )
    db_session.commit()
    assert _row(client, "M2KEEP")["entry_decision"] == first


def test_a_non_trade_entry_word_carries_why_not_from_the_stored_lines(client, db_session):
    inst = instrument(db_session, "M2WHY")
    _position(db_session, inst, entry_at=_entry_at(date(2026, 11, 3)))
    _decision(
        db_session,
        _run(db_session, date(2026, 11, 2)),
        "M2WHY",
        word="WATCH",
        reasons=["The risk check said no: nothing to spend."],
    )
    ed = _row(client, "M2WHY")["entry_decision"]
    assert ed["word"] == "WATCH" and [i["kind"] for i in ed["why_not"]] == ["risk_no_room"]


def test_not_recorded_when_no_decision_a_non_brain_position_or_a_stale_run(client, db_session):
    for symbol, kwargs in (
        ("M2NONE", {}),  # brain position, no stored decision at all
        ("M2V1", {"strategy_type": "ml_swing"}),  # not opened by the brain
        ("M2OLD", {}),  # only a decision from long before the entry
    ):
        _position(
            db_session, instrument(db_session, symbol), entry_at=_entry_at(date(2026, 11, 20)), **kwargs
        )
    _decision(db_session, _run(db_session, date(2026, 11, 19)), "M2V1")
    _decision(db_session, _run(db_session, date(2026, 11, 2)), "M2OLD")
    db_session.commit()
    for symbol in ("M2NONE", "M2V1", "M2OLD"):
        ed = _row(client, symbol)["entry_decision"]
        assert ed["recorded"] is False and ed["word"] is None and ed["score"] is None and ed["why_not"] == []


def test_a_decision_that_was_not_a_score_is_a_none_score_never_zero(client, db_session):
    inst = instrument(db_session, "M2NOSC")
    _position(db_session, inst, entry_at=_entry_at(date(2026, 11, 3)))
    run = _run(db_session, date(2026, 11, 2))
    _decision(db_session, run, "M2NOSC")
    db_session.query(BrainDecision).filter_by(run_id=run.id).update({"score_source": None})
    db_session.commit()
    ed = _row(client, "M2NOSC")["entry_decision"]
    assert ed["recorded"] is True and ed["score"] is None


def test_a_renamed_stock_keeps_its_entry_decision_and_one_security_id(client, db_session):
    r = seed_renamed_stock(db_session, renamed_on=date(2026, 11, 10))
    r.instrument.security_id = r.security_id
    db_session.flush()
    # entered under the old symbol; the instrument row now carries the new one
    _position(db_session, r.instrument, entry_at=_entry_at(date(2026, 11, 9)))
    _decision(db_session, _run(db_session, date(2026, 11, 6)), r.old_symbol, word="TRADE", score=0.7)
    _decision(db_session, _run(db_session, date(2026, 11, 11)), r.new_symbol, word="AVOID", score=0.3)
    db_session.commit()
    row = _row(client, r.new_symbol)
    assert row["entry_decision"]["recorded"] is True and row["entry_decision"]["word"] == "TRADE"
    rep = idea_report.build(db_session, date(2026, 11, 1), date(2026, 11, 20), "paper")
    ids = {x["symbol"]: x["security_id"] for x in rep["rows"]}
    assert set(ids) == {r.old_symbol, r.new_symbol}
    assert set(ids.values()) == {r.security_id} == {row["security_id"]}


def test_report_rows_carry_the_model_and_why_as_saved_then(db_session):
    inst = instrument(db_session, "M2REP")
    run = _run(db_session, date(2026, 11, 2))
    _decision(db_session, run, "M2REP", word="WATCH", model_version="swing_v7", reasons=["a", "b"])
    _decision(
        db_session,
        _run(db_session, date(2026, 11, 3)),
        "M2REP",
        word="WATCH",
        model_version="v9",
        reasons=["c"],
    )
    plain = _run(db_session, date(2026, 11, 4))
    _decision(db_session, plain, "M2NOREC", word="WAIT", model_version=None, reasons=[])
    rep = idea_report.build(db_session, date(2026, 11, 1), date(2026, 11, 10), "paper")
    by = {x["symbol"]: x for x in rep["rows"]}
    assert by["M2REP"]["entry_model_version"] == "swing_v7" and by["M2REP"]["entry_why"] == ["a", "b"]
    assert by["M2NOREC"]["entry_model_version"] is None and by["M2NOREC"]["entry_why"] is None
    assert by["M2REP"]["security_id"] is None or isinstance(by["M2REP"]["security_id"], int)
    assert inst.tradingsymbol == "M2REP"


def _link(db, inst):
    inst.security_id = writer.ensure_for_instrument(db, inst)
    db.flush()
    return inst.security_id


def test_score_now_and_change_come_from_the_ledger_for_a_brain_position(client, db_session):
    inst = instrument(db_session, "M2SCORE")
    sid = _link(db_session, inst)
    _position(db_session, inst, entry_at=_entry_at(date(2026, 11, 3)))
    today = datetime.now(IST).date()
    for back, score in ((3, 0.60), (2, 0.70), (1, 0.64)):
        ledger.append_score(
            db_session,
            security_id=sid,
            session_date=today - timedelta(days=back),
            source="brain",
            score=score,
        )
    # a daily-check row and a gap must not leak into the brain position's answer
    ledger.append_score(db_session, security_id=sid, session_date=today, source="v1_scan", score=0.99)
    ledger.append_score(
        db_session, security_id=sid, session_date=today, source="brain", score=None, status="missing"
    )
    db_session.commit()
    row = _row(client, "M2SCORE")
    assert row["score_now"] == 0.64 and row["score_change"] == -6
    assert row["score_now_session"] == (today - timedelta(days=1)).isoformat()
    assert row["score_prev_session"] == (today - timedelta(days=2)).isoformat()


def test_no_ledger_score_is_none_never_zero(client, db_session):
    inst = instrument(db_session, "M2NOLED")
    _link(db_session, inst)
    _position(db_session, inst, strategy_type="ml_swing", entry_at=_entry_at(date(2026, 11, 3)))
    row = _row(client, "M2NOLED")
    assert row["score_now"] is None and row["score_change"] is None and row["score_now_session"] is None


def test_a_daily_check_position_reads_the_daily_family(client, db_session):
    inst = instrument(db_session, "M2DAILY")
    sid = _link(db_session, inst)
    _position(db_session, inst, strategy_type="ml_swing", entry_at=_entry_at(date(2026, 11, 3)))
    today = datetime.now(IST).date()
    ledger.append_score(
        db_session, security_id=sid, session_date=today - timedelta(days=1), source="v1_scan", score=0.50
    )
    ledger.append_score(db_session, security_id=sid, session_date=today, source="tracker", score=0.55)
    ledger.append_score(db_session, security_id=sid, session_date=today, source="brain", score=0.99)
    db_session.commit()
    row = _row(client, "M2DAILY")
    assert row["score_now"] == 0.55 and row["score_change"] == 5
