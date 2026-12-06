# ruff: noqa: E501 (long lines in test code)
"""S1 (#390): one identity contract. Every record type reaches the same permanent `security_id` through the key it
already has (instrument id, symbol on a date, position id, run id + symbol). Docs: STOCK-IDENTITY-CONTRACT.md.

Also the permanent regression for the fictional stock FICTO: 3 daily scans x 3 horizons, a re-score is
revision 2, an exact retry adds nothing. (Brain assessment link and missing/stale states are S2.)
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from itertools import count

import pytest
from sqlalchemy import func, select

from identity_fixtures import instrument, seed_renamed_stock
from swing_trade_ml.brain.horizons.workflow import HorizonRecord
from swing_trade_ml.core.enums import PositionStatus, TradingMode
from swing_trade_ml.db.models.brain import BrainHorizonDecision, BrainHorizonOutcome, BrainRun
from swing_trade_ml.db.models.horizon import HorizonRecordRow
from swing_trade_ml.db.models.identity import ScoreLedger, Security
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.ml import MLModel, Prediction, PredictionRevision
from swing_trade_ml.db.models.position_policy import PositionPolicy
from swing_trade_ml.db.models.trading import Position, Strategy
from swing_trade_ml.ml import predict
from swing_trade_ml.ml.prediction_store import StoreOutcome, store_prediction
from swing_trade_ml.services import horizon_records as hr
from swing_trade_ml.services import identity
from swing_trade_ml.services.identity import PROVIDER_KITE_TOKEN, consumers, ledger, resolve, writer
from swing_trade_ml.services.identity.memory import InMemoryStore

D1, D2, D3 = date(2026, 11, 16), date(2026, 11, 17), date(2026, 11, 18)
_tok = count(390_500)


def _stock(db, symbol: str) -> tuple[Instrument, int]:
    inst = instrument(db, symbol, token=next(_tok))
    return inst, writer.ensure_for_instrument(db, inst)


def _count(db, model) -> int:
    return db.scalar(select(func.count()).select_from(model))


# ------------------------------------------------------------------ instrument, symbol, alias


def test_instrument_resolves_to_its_security(db_session):
    inst, sid = _stock(db_session, "S1INST")
    assert consumers.security_for_instrument(db_session, inst.id) == sid
    assert (
        inst.security_id is None
    )  # the stored link is filled only by the admin backfill; the token answers meanwhile
    inst.security_id = sid  # as the backfill does
    db_session.flush()
    assert consumers.security_for_instrument(db_session, inst.id) == sid
    assert consumers.security_for_instrument(db_session, 999_999_999) is None


def test_instrument_whose_stored_link_and_token_disagree_is_none(db_session):
    inst, sid = _stock(db_session, "S1DISAG")
    other = writer.create_security(db_session, name="Other Co")
    inst.security_id = other  # a bad stored link: it contradicts the token and the symbol
    db_session.flush()
    assert consumers.security_for_instrument(db_session, inst.id) is None
    assert sid != other


def test_instrument_without_a_stored_link_still_resolves_by_token(db_session):
    inst, sid = _stock(db_session, "S1NOLINK")
    inst.security_id = None
    db_session.flush()
    assert consumers.security_for_instrument(db_session, inst.id) == sid


def test_symbol_change_old_symbol_for_old_dates_new_for_new_same_id(db_session):
    r = seed_renamed_stock(db_session)
    old_day, new_day = r.last_old_day, r.renamed_on
    assert consumers.security_for_symbol(db_session, r.old_symbol, on=old_day) == r.security_id
    assert consumers.security_for_symbol(db_session, r.new_symbol, on=new_day) == r.security_id
    # the wrong symbol for the date is not guessed
    assert consumers.security_for_symbol(db_session, r.old_symbol, on=new_day) is None
    assert consumers.security_for_symbol(db_session, r.new_symbol, on=old_day) is None
    # a datetime is read as its IST day
    stamp = datetime(old_day.year, old_day.month, old_day.day, 10, tzinfo=UTC)
    assert consumers.security_for_symbol(db_session, r.old_symbol, on=stamp) == r.security_id


def test_date_outside_the_symbols_history_is_none(db_session):
    sid = writer.create_security(db_session, name="Dated Co")
    writer.set_symbol(db_session, sid, "S1DATED", date(2026, 6, 1))
    assert resolve(db_session, symbol="S1DATED", on_date=date(2026, 7, 1)) == sid
    assert resolve(db_session, symbol="S1DATED", on_date=date(2026, 5, 31)) is None


def test_reissued_token_and_old_token_agree(db_session):
    inst, sid = _stock(db_session, "S1REISS")
    old_token = inst.instrument_token
    inst.instrument_token = next(_tok)  # the broker re-issues the token; the sync updates the row
    db_session.flush()
    assert writer.ensure_for_instrument(db_session, inst) == sid
    assert resolve(db_session, token=old_token) == sid
    assert resolve(db_session, token=inst.instrument_token) == sid
    assert consumers.security_for_instrument(db_session, inst.id) == sid


def test_two_identifiers_naming_different_stocks_is_none(db_session):
    a_inst, a = _stock(db_session, "S1AMBA")
    b_inst, b = _stock(db_session, "S1AMBB")
    assert a != b
    assert resolve(db_session, symbol="S1AMBA", token=b_inst.instrument_token) is None
    assert resolve(db_session, symbol="S1AMBA", token=a_inst.instrument_token) == a


def test_unresolved_symbol_is_none_and_nothing_is_written(db_session):
    before = (
        _count(db_session, Security),
        _count(db_session, ScoreLedger),
        _count(db_session, HorizonRecordRow),
    )
    assert resolve(db_session, symbol="NOSUCHSTOCK1") is None
    assert consumers.security_for_symbol(db_session, "NOSUCHSTOCK1", on=D1) is None
    assert consumers.security_for_symbol(db_session, "bad symbol!", on=D1) is None
    with pytest.raises(hr.UnknownSecurityError):
        hr.save_for_symbol(db_session, _record("NOSUCHSTOCK1", 5, D1))
    after = (
        _count(db_session, Security),
        _count(db_session, ScoreLedger),
        _count(db_session, HorizonRecordRow),
    )
    assert after == before


def test_resolution_without_a_database_uses_the_in_memory_store():
    store = InMemoryStore()
    sid = store.add_security(name="Mem Co")
    store.add_symbol(sid, "OLDMEM", date(2000, 1, 1), date(2026, 1, 31))
    store.add_symbol(sid, "NEWMEM", date(2026, 2, 1))
    store.add_alias(sid, PROVIDER_KITE_TOKEN, "111")
    store.add_alias(sid, PROVIDER_KITE_TOKEN, "222")
    other = store.add_security(name="Other Mem Co")
    store.add_symbol(other, "OTHERMEM", date(2000, 1, 1))
    with identity.use_store(store):
        assert resolve(None, symbol="OLDMEM", on_date=date(2025, 1, 1)) == sid
        assert resolve(None, symbol="NEWMEM", on_date=date(2026, 3, 1)) == sid
        assert resolve(None, symbol="OLDMEM", on_date=date(2026, 3, 1)) is None
        assert resolve(None, token=111) == resolve(None, token=222) == sid
        assert resolve(None, symbol="OTHERMEM", token=111) is None
    assert resolve(None, symbol="OLDMEM") is None  # outside the block the fake is gone


# ------------------------------------------------------------------ duplicate prevention at each key


def _record(
    symbol: str, horizon: int, session: date, score: float = 0.8, version: str = "v1"
) -> HorizonRecord:
    return HorizonRecord(
        decision_horizon=horizon,
        symbol=symbol,
        input_session=session,
        evaluation_due_session=session + timedelta(days=horizon),
        decision="WATCH",
        reason="x",
        model_name=f"m{horizon}",
        model_version=version,
        score=score,
        input_close=100.0,
    )


def test_score_ledger_same_value_is_a_no_op_and_a_new_value_is_revision_two(db_session):
    _, sid = _stock(db_session, "S1LEDG")
    args = {
        "security_id": sid,
        "session_date": D1,
        "source": "v1_scan",
        "horizon_days": 5,
        "model_name": "m5",
        "model_version": "v1",
    }
    first = ledger.append_score(db_session, score=0.7, **args)
    again = ledger.append_score(db_session, score=0.7, **args)
    assert (first.revision, first.created) == (1, True)
    assert (again.row_id, again.revision, again.created) == (first.row_id, 1, False)
    revised = ledger.append_score(db_session, score=0.6, **args)
    assert revised.revision == 2 and revised.created and revised.row_id != first.row_id
    rows = ledger.history(db_session, sid, view="all")
    assert [r.revision for r in rows] == [1, 2] and rows[1].supersedes_id == rows[0].id


def test_horizon_record_retry_is_a_no_op_and_a_changed_result_is_revision_two(db_session):
    _, sid = _stock(db_session, "S1HREC")
    first = hr.save_record(db_session, _record("S1HREC", 5, D1), security_id=sid, model_id=1)
    retry = hr.save_record(db_session, _record("S1HREC", 5, D1), security_id=sid, model_id=1)
    assert (first.created, retry.created, retry.row_id) == (True, False, first.row_id)
    changed = hr.save_record(db_session, _record("S1HREC", 5, D1, score=0.5), security_id=sid, model_id=1)
    assert (changed.created, changed.revision) == (True, 2)


def _prediction_world(db, tag):
    inst, sid = _stock(db, tag)
    model = MLModel(
        name="swing_classifier",
        version=tag,
        algorithm="stub",
        status="ACTIVE",
        artifact_path=f"/nonexistent/{tag}.joblib",
        prediction_horizon_days=5,
        activated_at=datetime.now(UTC),
    )
    db.add(model)
    db.flush()
    return inst, sid, model


def _result(inst, probability, ts=datetime(2026, 12, 1, 18, 30, tzinfo=UTC)):
    return predict.PredictionResult(
        instrument_id=inst.id,
        symbol=inst.tradingsymbol,
        probability=probability,
        predicted_class=int(probability >= 0.5),
        price=100.0,
        ts=ts,
        features={"f": probability},
    )


def test_prediction_exact_retry_adds_nothing_and_a_revised_value_is_revision_two(db_session):
    inst, sid, model = _prediction_world(db_session, "S1PRED")
    assert store_prediction(db_session, model, _result(inst, 0.8)) == StoreOutcome.INSERTED
    assert store_prediction(db_session, model, _result(inst, 0.8)) == StoreOutcome.UNCHANGED
    assert store_prediction(db_session, model, _result(inst, 0.6)) == StoreOutcome.REFRESHED
    db_session.flush()
    revs = list(
        db_session.scalars(
            select(PredictionRevision)
            .where(PredictionRevision.instrument_id == inst.id)
            .order_by(PredictionRevision.revision)
        )
    )
    assert [r.revision for r in revs] == [1, 2] and revs[1].supersedes_id == revs[0].id
    assert _count(db_session, Prediction) >= 1
    # the prediction's own key (model, instrument, ts) reaches the permanent stock through the instrument
    assert consumers.security_for_instrument(db_session, revs[0].instrument_id) == sid


def test_the_three_horizons_never_share_a_key(db_session):
    _, sid = _stock(db_session, "S1HORIZ")
    for h in (5, 10, 15):
        assert hr.save_record(db_session, _record("S1HORIZ", h, D1), security_id=sid, model_id=1).created
        assert (
            ledger.append_score(
                db_session,
                security_id=sid,
                session_date=D1,
                source="v1_scan",
                score=0.7,
                horizon_days=h,
                model_name="m",
                model_version="v1",
            ).revision
            == 1
        )
    rows = list(db_session.scalars(select(HorizonRecordRow).where(HorizonRecordRow.security_id == sid)))
    assert sorted((r.horizon_days, r.revision) for r in rows) == [(5, 1), (10, 1), (15, 1)]
    assert len({(r.session_date, r.horizon_days, r.model_id, r.model_version, r.revision) for r in rows}) == 3
    assert [r.horizon_days for r in ledger.history(db_session, sid, horizon_days=10)] == [10]


# ------------------------------------------------------------------ positions and brain history


def _position(db, inst, tag):
    strategy = Strategy(name=f"s1-{tag}", strategy_type="ml_swing", params={}, is_active=True)
    db.add(strategy)
    db.flush()
    pos = Position(
        strategy_id=strategy.id,
        instrument_id=inst.id,
        mode=TradingMode.PAPER,
        status=PositionStatus.OPEN,
        quantity=1,
        entry_price=10.0,
        current_price=10.0,
        entry_at=datetime(2026, 11, 18, 10, tzinfo=UTC),
    )
    db.add(pos)
    db.flush()
    return pos


def test_position_and_its_policy_resolve_to_the_decisions_security(db_session):
    inst, sid = _stock(db_session, "S1POS")
    pos = _position(db_session, inst, "pos")
    db_session.add(
        PositionPolicy(
            position_id=pos.id,
            strategy_type="ml_swing",
            exit_owner="bot",
            signal_id=None,
            brain_run_id="s1run",
            brain_decision_id=None,
            scale_out_fraction=0.5,
            time_stop_days=30,
        )
    )
    db_session.flush()
    assert consumers.security_for_position(db_session, pos.id) == sid
    policy = db_session.get(PositionPolicy, pos.id)  # shares the position's id: no stock column of its own
    assert consumers.security_for_position(db_session, policy.position_id) == sid
    assert consumers.security_for_position(db_session, 999_999_999) is None


def _brain(db, run_id, symbol, as_of):
    db.add(
        BrainRun(
            id=run_id, kind="nightly", as_of=as_of, book="paper", live=True, started_at=as_of, status="done"
        )
    )
    db.flush()
    dec = BrainHorizonDecision(
        run_id=run_id,
        symbol=symbol,
        horizon_days=5,
        prediction_id=f"{run_id}:idea:{symbol}:5d",
        state="decided",
        state_reason="x",
        word="TRADE",
        score=0.9,
    )
    db.add(dec)
    db.flush()
    out = BrainHorizonOutcome(
        horizon_decision_id=dec.id, rule_version="t", status="unmeasurable", input_session=D1
    )
    db.add(out)
    db.flush()
    return dec, out


def test_brain_decision_and_outcome_resolve_to_the_same_security_through_a_rename(db_session):
    r = seed_renamed_stock(db_session)
    old_run = datetime(r.last_old_day.year, r.last_old_day.month, r.last_old_day.day, 16, tzinfo=UTC)
    new_run = datetime(r.renamed_on.year, r.renamed_on.month, r.renamed_on.day, 16, tzinfo=UTC)
    d_old, o_old = _brain(db_session, "s1-run-old", r.old_symbol, old_run)
    d_new, o_new = _brain(db_session, "s1-run-new", r.new_symbol, new_run)
    for d, o in ((d_old, o_old), (d_new, o_new)):
        assert consumers.security_for_horizon_decision(db_session, d.id) == r.security_id
        assert consumers.security_for_horizon_outcome(db_session, o.id) == r.security_id
    assert consumers.security_for_brain_symbol(db_session, "s1-run-old", r.old_symbol) == r.security_id
    assert consumers.security_for_brain_symbol(db_session, "no-run", r.old_symbol) is None
    assert consumers.security_for_horizon_decision(db_session, 999_999_999) is None
    assert consumers.security_for_horizon_outcome(db_session, 999_999_999) is None


def test_brain_symbol_nobody_recognises_is_none(db_session):
    dec, out = _brain(db_session, "s1-run-ghost", "GHOSTSYM9", datetime(2026, 11, 18, 16, tzinfo=UTC))
    assert consumers.security_for_horizon_decision(db_session, dec.id) is None
    assert consumers.security_for_horizon_outcome(db_session, out.id) is None


# ------------------------------------------------------------------ FICTO: the permanent regression


def test_ficto_three_scans_three_horizons_revision_and_retry(db_session):
    _inst, sid = _stock(db_session, "FICTO")
    sessions, horizons = (D1, D2, D3), (5, 10, 15)

    def score_all(score):
        results = []
        for s in sessions:
            for h in horizons:
                res = hr.save_for_symbol(
                    db_session, _record("FICTO", h, s, score=score), model_id=h, scan_key=f"h{h}:{s}"
                )
                lg = ledger.append_score(
                    db_session,
                    security_id=sid,
                    session_date=s,
                    source="v1_scan",
                    score=score,
                    horizon_days=h,
                    model_name=f"m{h}",
                    model_version="v1",
                    scan_key=f"h{h}:{s}",
                )
                results.append((res, lg))
        return results

    first = score_all(0.8)
    assert all(r.created and r.revision == 1 and lg.created for r, lg in first) and len(first) == 9
    assert _count(db_session, HorizonRecordRow) == 9 and _count(db_session, ScoreLedger) == 9
    # exact retry: nothing new anywhere
    before = (_count(db_session, HorizonRecordRow), _count(db_session, ScoreLedger))
    retry = score_all(0.8)
    assert not any(r.created or lg.created for r, lg in retry)
    assert (_count(db_session, HorizonRecordRow), _count(db_session, ScoreLedger)) == before
    # a re-score with a different value is revision 2 on every key, and the 9 keys stay separate
    again = score_all(0.5)
    assert all(r.created and r.revision == 2 and lg.revision == 2 for r, lg in again)
    rows = list(db_session.scalars(select(HorizonRecordRow).where(HorizonRecordRow.security_id == sid)))
    assert len(rows) == 18
    assert {(r.session_date, r.horizon_days) for r in rows} == {(s, h) for s in sessions for h in horizons}
    latest = ledger.history(db_session, sid)  # latest revision of each key, oldest session first
    assert len(latest) == 9 and {r.revision for r in latest} == {2}
    assert {r.revision for r in ledger.history(db_session, sid, view="first")} == {1}
    # every row, on every table, is the same permanent stock
    assert (
        {r.security_id for r in rows}
        == {sid}
        == {r.security_id for r in ledger.history(db_session, sid, view="all")}
    )
