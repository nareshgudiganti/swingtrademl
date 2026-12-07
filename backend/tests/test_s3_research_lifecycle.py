"""S3 (#390): the independent lifecycle of each research observation (`horizon_records` row), derived on read.
Synthetic stock FICTO3; no position, no broker holding, nothing written by the lifecycle code."""

from __future__ import annotations

from datetime import UTC, date, datetime
from itertools import count

import pytest
from sqlalchemy import func, select

from identity_fixtures import instrument
from swing_trade_ml.brain import horizon_outcomes
from swing_trade_ml.brain.horizons.workflow import HorizonRecord
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainHorizonDecision, BrainHorizonOutcome, BrainRun
from swing_trade_ml.db.models.horizon import HorizonRecordRow
from swing_trade_ml.db.models.market import Candle
from swing_trade_ml.db.models.trading import Position
from swing_trade_ml.services import horizon_records as hr
from swing_trade_ml.services import research_lifecycle as rl
from swing_trade_ml.services.identity import writer

D1 = date(2026, 11, 16)
_tok = count(390_700)
_n = count(1)


def _stock(db):
    inst = instrument(db, f"FICTO3{next(_n)}", token=next(_tok))
    return inst, writer.ensure_for_instrument(db, inst)


def _bar(db, inst, day, o=100.0, h=101.0, low=99.0, c=100.5):
    db.add(
        Candle(
            instrument_id=inst.id,
            interval="day",
            ts=datetime(day.year, day.month, day.day, tzinfo=IST).astimezone(UTC),
            open=o,
            high=h,
            low=low,
            close=c,
            volume=1000,
        )
    )
    db.flush()


def _flat(db, inst, start, horizon, skip=()):
    days = rl._sessions(start, horizon + 3)
    for i, d in enumerate(days):
        if i not in skip:
            _bar(db, inst, d)
    return days


def _rec(symbol, horizon, session, *, decision="TRADE", score=0.8, plan=True):
    return HorizonRecord(
        decision_horizon=horizon,
        symbol=symbol,
        input_session=session,
        evaluation_due_session=None,
        decision=decision,
        reason="x",
        model_name=f"m{horizon}",
        model_version="v1",
        score=score,
        input_close=100.0,
        policy_code="p",
        target_pct=0.08 if plan else None,
        stop_pct=0.04 if plan else None,
    )


def _save(db, sid, horizon, session, model_id="auto", **kw):
    return hr.save_record(
        db,
        _rec("X", horizon, session, **kw),
        security_id=sid,
        model_id=horizon if model_id == "auto" else model_id,
    )


def _life(db, sid, as_of, **kw):
    return rl.lifecycles_for(db, sid, as_of, **kw)


@pytest.mark.parametrize("horizon", [5, 10, 15])
def test_each_horizon_walks_created_pending_in_progress_completed(db_session, horizon):
    inst, sid = _stock(db_session)
    days = _flat(db_session, inst, D1, horizon)
    _save(db_session, sid, horizon, D1)
    due = days[horizon]
    (a,) = _life(db_session, sid, D1)
    assert (a.state, a.sessions_elapsed, a.due_session) == ("created", 0, due)
    (b,) = _life(db_session, sid, days[1])
    assert b.state == "in_progress" and b.sessions_elapsed == 1
    (c,) = _life(db_session, sid, days[horizon - 1])
    assert c.state == "in_progress"
    (d,) = _life(db_session, sid, due)
    assert d.state == "completed" and d.exit_reason == "time" and d.exit_session == due
    assert d.label == 0 and d.entry_price == 100.0 and d.entry_session == days[1]
    assert d.research_only is (horizon != 5)  # 10D and 15D stay research-only


def test_second_daily_observation_does_not_touch_the_first(db_session):
    inst, sid = _stock(db_session)
    days = _flat(db_session, inst, D1, 5)
    _save(db_session, sid, 5, D1)
    as_of = days[3]
    before = _life(db_session, sid, as_of)[0]
    _save(db_session, sid, 5, days[1])  # the next day's observation
    after = _life(db_session, sid, as_of)
    assert len(after) == 2
    assert after[0] == before  # same window, same state, same everything
    assert after[1].due_session != before.due_session and after[1].session_date == days[1]


def test_revision_two_has_its_own_state_and_keeps_revision_one(db_session):
    inst, sid = _stock(db_session)
    days = _flat(db_session, inst, D1, 5)
    r1 = _save(db_session, sid, 5, D1, score=0.8)
    r2 = _save(db_session, sid, 5, D1, score=0.5)
    assert (r1.revision, r2.revision) == (1, 2)
    states = _life(db_session, sid, days[2])
    assert [s.revision for s in states] == [1, 2]
    assert {s.state for s in states} == {"in_progress"} and states[0].due_session == states[1].due_session
    assert [s.revision for s in _life(db_session, sid, days[2], view="latest")] == [2]
    assert [s.revision for s in _life(db_session, sid, days[2], view="first")] == [1]


def test_overlapping_windows_of_one_stock_are_independent(db_session):
    inst, sid = _stock(db_session)
    days = _flat(db_session, inst, D1, 15)
    for s in (days[0], days[1], days[2]):
        _save(db_session, sid, 5, s)
    _save(db_session, sid, 15, D1)
    out = _life(db_session, sid, days[6])
    by = {(x.session_date, x.horizon_days): x for x in out}
    assert by[(days[0], 5)].state == "completed"  # due days[5]
    assert by[(days[1], 5)].state == "completed"  # due days[6]
    assert by[(days[2], 5)].state == "in_progress"
    assert by[(D1, 15)].state == "in_progress" and by[(D1, 15)].research_only
    assert len({x.due_session for x in out if x.horizon_days == 5}) == 3


def test_no_position_or_holding_is_needed_and_nothing_is_written(db_session):
    inst, sid = _stock(db_session)
    days = _flat(db_session, inst, D1, 5)
    _save(db_session, sid, 5, D1)
    counts = lambda: (  # noqa: E731
        db_session.scalar(select(func.count()).select_from(Position)),
        db_session.scalar(select(func.count()).select_from(HorizonRecordRow)),
        db_session.scalar(select(func.count()).select_from(BrainHorizonOutcome)),
    )
    before = counts()
    assert before[0] == 0
    assert _life(db_session, sid, days[5])[0].state == "completed"
    assert counts() == before


def test_missing_candle_inside_the_window_is_insufficient(db_session):
    inst, sid = _stock(db_session)
    days = _flat(db_session, inst, D1, 5, skip=(3,))
    _save(db_session, sid, 5, D1)
    assert _life(db_session, sid, days[5])[0].state == "insufficient"
    # the last candle simply not here yet is not a gap: still waiting
    inst2, sid2 = _stock(db_session)
    days2 = rl._sessions(D1, 8)
    for d in days2[:5]:
        _bar(db_session, inst2, d)
    _save(db_session, sid2, 5, D1)
    assert _life(db_session, sid2, days2[5])[0].state == "in_progress"


def test_no_model_no_decision_or_no_plan_is_missing_evidence(db_session):
    inst, sid = _stock(db_session)
    days = _flat(db_session, inst, D1, 5)
    _save(db_session, sid, 5, D1, model_id=None)
    _save(db_session, sid, 5, days[1], decision="NO_DECISION", plan=False)
    _save(db_session, sid, 5, days[2], plan=False, decision="WATCH")
    out = _life(db_session, sid, days[8])
    assert [x.state for x in out] == ["missing_evidence"] * 3


def test_outcome_equals_the_l3_rule_for_a_stop_and_a_target(db_session):
    for name, (h, low, exit_reason) in {
        "stop": (96.0, 94.0, "stop"),
        "target": (110.0, 99.0, "target"),
    }.items():
        inst, sid = _stock(db_session)
        days = rl._sessions(D1, 8)
        _bar(db_session, inst, days[0])
        _bar(db_session, inst, days[1])  # entry open 100
        _bar(
            db_session,
            inst,
            days[2],
            o=97.0 if name == "stop" else 105.0,
            h=h if name == "target" else 101.0,
            low=low if name == "stop" else 99.0,
            c=96.5 if name == "stop" else 109.0,
        )
        for d in days[3:7]:
            _bar(db_session, inst, d)
        _save(db_session, sid, 5, D1)
        got = _life(db_session, sid, days[6])[0]
        # the same stock graded by the Brain's L3 grader (brain_horizon_decisions), same plan numbers
        run_id = f"s3-{name}-{sid}"
        as_of = datetime(D1.year, D1.month, D1.day, 10, 30, tzinfo=UTC)  # 16:00 IST, after the close
        db_session.add(
            BrainRun(
                id=run_id,
                kind="nightly",
                as_of=as_of,
                book="paper",
                live=True,
                started_at=as_of,
                status="done",
            )
        )
        db_session.flush()
        dec = BrainHorizonDecision(
            run_id=run_id,
            symbol=inst.tradingsymbol,
            horizon_days=5,
            prediction_id=f"{run_id}:idea:{inst.tradingsymbol}:5d",
            state="decided",
            state_reason="x",
            word="TRADE",
            score=0.9,
            policy_code="p",
            target_pct=0.08,
            stop_pct=0.04,
        )
        db_session.add(dec)
        db_session.flush()
        assert horizon_outcomes.grade_pending(db_session, days[6]) >= 1
        l3 = db_session.scalar(
            select(BrainHorizonOutcome).where(BrainHorizonOutcome.horizon_decision_id == dec.id)
        )
        assert got.state == "completed" and got.exit_reason == l3.exit_reason == exit_reason
        assert (got.exit_session, got.exit_price, got.label, got.entry_price) == (
            l3.exit_session,
            l3.exit_price,
            l3.label,
            l3.entry_price,
        )
        assert got.gross_return == pytest.approx(l3.gross_return)


def test_unknown_stock_and_empty_history_are_empty(db_session):
    assert _life(db_session, 999_999_999, D1) == []


def test_an_observation_after_as_of_is_not_listed(db_session):
    inst, sid = _stock(db_session)
    days = _flat(db_session, inst, D1, 5)
    _save(db_session, sid, 5, days[3])
    assert _life(db_session, sid, days[2]) == []
