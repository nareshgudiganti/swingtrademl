# ruff: noqa: E501 (long lines in test code)
"""S2 (#390): persistent daily intelligence. Extends the permanent FICTO test of S1
(test_s1_identity_contract.py): three daily scans x three horizons through the REAL writers (prediction store,
5-day record job, 10/15-day research jobs, scan record), then the read-only links that tie a Brain assessment, the
scan record, the ledger and the horizon records to one stock + session + horizon.

Synthetic fixtures only. Docs: docs/architecture/STOCK-DAILY-INTELLIGENCE.md.
"""

from __future__ import annotations

import importlib
from datetime import UTC, date, datetime
from itertools import count

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from identity_fixtures import seed_renamed_stock
from swing_trade_ml.brain import score_evidence
from swing_trade_ml.brain.horizons.policy import DEFAULT_POLICIES
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import PositionStatus, TradingMode
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainDecision, BrainHorizonDecision, BrainRun
from swing_trade_ml.db.models.horizon import HorizonRecordRow
from swing_trade_ml.db.models.identity import ScoreLedger
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.ml import MLModel, Prediction, PredictionRevision
from swing_trade_ml.db.models.position_policy import PositionPolicy
from swing_trade_ml.db.models.scan import HorizonRankRow, ScanRunRow
from swing_trade_ml.db.models.trading import Position, Signal, Strategy
from swing_trade_ml.ml import predict
from swing_trade_ml.ml.prediction_store import StoreOutcome, store_prediction
from swing_trade_ml.services import horizon_nightly as hn
from swing_trade_ml.services import horizon_research_nightly as hrn
from swing_trade_ml.services import scan_rank_writer as srw
from swing_trade_ml.services.identity import consumers, daily, ledger, resolve, writer

sched_mod = importlib.import_module("swing_trade_ml.workers.scheduler")

D1, D2, D3 = date(2026, 11, 16), date(2026, 11, 17), date(2026, 11, 18)  # Mon, Tue, Wed
SESSIONS, HORIZONS = (D1, D2, D3), (5, 10, 15)
_tok = count(390_700)


def _ist(day: date) -> datetime:
    return datetime(
        day.year, day.month, day.day, tzinfo=IST
    )  # daily candles/predictions are stamped IST midnight


@pytest.fixture(autouse=True)
def _only_my_stocks_are_followed(db_session):
    db_session.execute(text("UPDATE instruments SET is_watchlisted = false"))
    db_session.flush()


def _stock(db, symbol, *, candles=SESSIONS, followed=True):
    inst = Instrument(
        instrument_token=next(_tok),
        tradingsymbol=symbol,
        exchange="NSE",
        name=f"{symbol} Ltd",
        instrument_type="EQ",
        is_active=True,
        is_watchlisted=followed,
    )
    db.add(inst)
    db.flush()
    sid = writer.ensure_for_instrument(db, inst)
    for day in candles:
        db.add(Candle(instrument_id=inst.id, interval="day", ts=_ist(day), open=1, high=1, low=1, close=1))
    db.flush()
    return inst, sid


def _model(db, horizon, tag, status="ACTIVE"):
    policy = DEFAULT_POLICIES[horizon]
    research = (
        horizon != 5
    )  # 10 and 15 are research horizons: their model must ask exactly the policy's question
    m = MLModel(
        name=f"s2_{tag}_{horizon}",
        version="v1",
        algorithm="lightgbm",
        status=status,
        prediction_horizon_days=horizon,
        label_kind="barrier" if research else "endpoint",
        target_return_pct=policy.target_pct if research else None,
        stop_return_pct=policy.stop_pct if research else None,
        model_role="final",
        feature_names=["a"],
        training_symbols=["X"],
        artifact_path=f"/nonexistent/{tag}{horizon}.joblib",
    )
    db.add(m)
    db.flush()
    return m


def _predict(db, model, inst, day, p):
    res = predict.PredictionResult(
        instrument_id=inst.id,
        symbol=inst.tradingsymbol,
        probability=p,
        predicted_class=int(p >= 0.5),
        price=100.0,
        ts=_ist(day),
        features={"f": p},
    )
    return store_prediction(db, model, res)


def _n(db, model, *where):
    return db.scalar(select(func.count()).select_from(model).where(*where))


def _run_jobs(db, session):
    """The three record writers exactly as the nightly jobs call them (5-day job, then 10 and 15)."""
    hn.record_day(db, session, finalize=True)
    for h in (10, 15):
        hrn.record_day(db, h, session)
    db.flush()


# --------------------------------------------------------------------- FICTO: daily scans, retries, revisions


def test_ficto_daily_scans_three_horizons_retry_revision_and_history_kept(db_session, monkeypatch):
    # the research jobs' own switches are on here, so their ledger step runs (it is off by default: see below)
    monkeypatch.setenv("HORIZON10_NIGHTLY_ENABLED", "true")
    monkeypatch.setenv("HORIZON15_NIGHTLY_ENABLED", "true")
    db = db_session
    inst, sid = _stock(db, "FICTO2")
    models = {h: _model(db, h, "ficto") for h in HORIZONS}
    for s in SESSIONS:
        for h in HORIZONS:
            assert _predict(db, models[h], inst, s, 0.8) == StoreOutcome.INSERTED
        _run_jobs(db, s)

    def counts():
        return (
            _n(db, Prediction, Prediction.instrument_id == inst.id),
            _n(db, PredictionRevision, PredictionRevision.instrument_id == inst.id),
            _n(db, HorizonRecordRow, HorizonRecordRow.security_id == sid),
            _n(db, ScoreLedger, ScoreLedger.security_id == sid),
        )

    first = counts()
    assert first[0] == first[1] == first[2] == 9  # 3 sessions x 3 horizons at every table
    assert (
        first[3] == 6
    )  # the ledger takes the 10 and 15-day research jobs (the 5-day job writes records only)
    rows = list(db.scalars(select(HorizonRecordRow).where(HorizonRecordRow.security_id == sid)))
    assert {(r.session_date, r.horizon_days) for r in rows} == {(s, h) for s in SESSIONS for h in HORIZONS}
    originals = {r.id: (r.score, r.revision) for r in rows}

    # exact retry: every writer adds nothing anywhere
    for s in SESSIONS:
        for h in HORIZONS:
            assert _predict(db, models[h], inst, s, 0.8) == StoreOutcome.UNCHANGED
        _run_jobs(db, s)
    assert counts() == first

    # a revised value is the NEXT revision at every layer, and the first revision is never touched
    for s in SESSIONS:
        for h in HORIZONS:
            assert _predict(db, models[h], inst, s, 0.6) == StoreOutcome.REFRESHED
        _run_jobs(db, s)
    db.expire_all()
    assert counts() == (9, 18, 18, 12)
    assert {
        r.revision
        for r in db.scalars(select(PredictionRevision).where(PredictionRevision.instrument_id == inst.id))
    } == {1, 2}
    assert _n(db, HorizonRecordRow, HorizonRecordRow.security_id == sid, HorizonRecordRow.revision == 2) == 9
    for rid, (score, rev) in originals.items():  # history is never overwritten
        row = db.get(HorizonRecordRow, rid)
        assert (row.score, row.revision) == (score, rev) == (row.score, 1)
    assert {r.revision for r in ledger.history(db, sid, view="first")} == {1}
    assert {r.revision for r in ledger.history(db, sid)} == {2}
    # one stock on every table
    assert {r.security_id for r in rows} == {sid}
    assert resolve(db, token=str(inst.instrument_token)) == sid


# --------------------------------------------------------------------- explicit states: missing / stale


def test_a_horizon_without_a_model_stays_an_explicit_missing_state_never_a_score(db_session):
    db = db_session
    inst, sid = _stock(db, "FICTOM")
    m5, m15 = _model(db, 5, "m"), _model(db, 15, "m")
    for s in SESSIONS:
        _predict(db, m5, inst, s, 0.7)
        _predict(db, m15, inst, s, 0.7)
        _run_jobs(db, s)
    for s in SESSIONS:
        cov = {h: daily.daily_coverage(db, s, h)[inst.id] for h in HORIZONS}
        assert [cov[h].state for h in HORIZONS] == ["scored", "missing", "scored"]
        assert cov[10].record_id is None and cov[10].security_id == sid
    # the gap is also a row where a writer records one, and a reader never reads it as 0
    ledger.append_missing(
        db,
        security_id=sid,
        session_date=D3,
        source="v1_scan",
        reason="no 10-day model",
        horizon_days=10,
        scan_key=daily.scan_key(10, D3),
    )
    state = ledger.session_state(db, [sid], D3, horizon_days=10)[sid]
    assert (state.status, state.score) == ("missing", None)
    assert (
        _n(db, HorizonRecordRow, HorizonRecordRow.security_id == sid, HorizonRecordRow.horizon_days == 10)
        == 0
    )
    # and the evidence layer says "missing" for that horizon, in its own words
    ev = score_evidence.horizon_evidence(10, None)
    assert ev["status"] == "missing" and ev["evidence"] is None


def test_a_stale_bar_is_a_stale_state_and_a_followed_stock_without_identity_is_unresolved(db_session):
    db = db_session
    fresh, _ = _stock(db, "FICTOF")
    stale, stale_sid = _stock(db, "FICTOS", candles=(D1,))  # newest bar is two sessions old
    m5 = _model(db, 5, "st")
    _predict(db, m5, fresh, D3, 0.9)
    _run_jobs(db, D3)
    ghost = Instrument(
        instrument_token=next(_tok),
        tradingsymbol="FICTOG",
        exchange="NSE",
        instrument_type="EQ",
        is_active=True,
        is_watchlisted=True,
    )
    db.add(ghost)
    db.flush()
    cov = daily.daily_coverage(db, D3, 5)
    assert cov[fresh.id].state == "scored"
    assert cov[stale.id].state == "stale" and cov[stale.id].security_id == stale_sid
    assert cov[ghost.id].state == "unresolved" and cov[ghost.id].security_id is None
    # the no-data record the 5-day job wrote for the stale stock is explicit, with no score
    (gap,) = db.scalars(select(HorizonRecordRow).where(HorizonRecordRow.security_id == stale_sid)).all()
    assert gap.decision == "NO_DECISION" and gap.score is None and "stale" in gap.reason


def test_an_unvalidated_model_and_horizons_without_evidence_are_named_not_scored():
    def ident(h):
        p = DEFAULT_POLICIES[h]
        return {
            "model_id": 1,
            "name": "x",
            "version": "v1",
            "horizon_days": h,
            "label_kind": "barrier",
            "target_return": p.target_pct,
            "stop_return": p.stop_pct,
            "artifact_sha256": None,
        }

    # the shipped 15-day file cannot be tied to this model: "unvalidated", and it carries no usable evidence
    rec = score_evidence.horizon_evidence(15, ident(15))
    assert rec["status"] == "unvalidated" and rec["evidence"] is None and rec["horizon_days"] == 15
    # 5 and 10 have no evidence file on record: "missing", never borrowed from the 15-day file
    for h in (5, 10):
        rec = score_evidence.horizon_evidence(h, ident(h))
        assert (rec["status"], rec["evidence"], rec["horizon_days"]) == ("missing", None, h)
    # a 15-day model's identity offered for the 10-day question is "missing" too
    assert score_evidence.horizon_evidence(10, ident(15))["status"] == "missing"


# --------------------------------------------------------------------- one horizon never under another


def test_evidence_and_rows_of_one_horizon_never_appear_under_another(db_session):
    db = db_session
    inst, sid = _stock(db, "FICTOH")
    m5 = _model(db, 5, "h")
    _predict(db, m5, inst, D3, 0.9)
    _run_jobs(db, D3)
    assert [
        r.horizon_days
        for r in db.scalars(select(HorizonRecordRow).where(HorizonRecordRow.security_id == sid))
    ] == [5]
    assert daily.daily_coverage(db, D3, 5)[inst.id].state == "scored"
    for other in (10, 15):
        assert daily.daily_coverage(db, D3, other)[inst.id].state == "missing"
        assert score_evidence.horizon_evidence(other, {"horizon_days": 5})["status"] == "missing"
    # a Brain 10-day assessment of the same stock and session does not pick up the 5-day record
    run = _brain_run(db, "s2-r-h", D3)
    dec = _horizon_decision(db, run, inst.tradingsymbol, 10, state="missing", word=None, score=None)
    link = daily.link_horizon_decision(db, dec.id)
    assert link.horizon_records == [] and link.ledger_rows == [] and link.brain_score is None


# --------------------------------------------------------------------- Brain assessment -> stock + session + horizon


def _brain_run(db, run_id, session, hour=16):
    as_of = datetime(
        session.year, session.month, session.day, hour, tzinfo=UTC
    )  # 21:30 IST: after that day's close
    run = BrainRun(
        id=run_id, kind="nightly", as_of=as_of, book="paper", live=True, started_at=as_of, status="done"
    )
    db.add(run)
    db.flush()
    return run


def _horizon_decision(db, run, symbol, horizon, *, state="decided", word="WATCH", score=0.7):
    dec = BrainHorizonDecision(
        run_id=run.id,
        symbol=symbol,
        horizon_days=horizon,
        prediction_id=f"{run.id}:idea:{symbol}:{horizon}d",
        state=state,
        state_reason="x",
        word=word,
        score=score,
    )
    db.add(dec)
    db.flush()
    return dec


def test_brain_assessment_maps_to_its_stock_session_scan_and_same_horizon_rows(db_session):
    db = db_session
    inst, sid = _stock(db, "FICTOB")
    models = {h: _model(db, h, "b") for h in HORIZONS}
    for s in SESSIONS:
        for h in HORIZONS:
            _predict(db, models[h], inst, s, 0.5 + h / 100)
        _run_jobs(db, s)
    srw.write_final_pass(db, D3)
    run = _brain_run(db, "s2-r-b", D3)
    decs = {h: _horizon_decision(db, run, inst.tradingsymbol, h, score=0.5 + h / 100) for h in HORIZONS}
    for h, dec in decs.items():
        link = daily.link_horizon_decision(db, dec.id)
        assert (link.security_id, link.session_date, link.horizon_days) == (sid, D3, h)
        assert link.scan_key == f"h{h}:{D3}" and link.run_id == "s2-r-b"
        run_row = daily.scan_run_for(db, link.scan_key, h)
        assert link.scan_run_id == run_row.id and run_row.session_date == D3 and run_row.horizon_days == h
        assert [r.horizon_days for r in link.horizon_records] == [h]
        assert {r.session_date for r in link.horizon_records} == {D3}
        assert all(
            r.horizon_days == h and r.session_date == D3 and r.security_id == sid for r in link.ledger_rows
        )
        assert link.brain_score == pytest.approx(0.5 + h / 100)
    assert daily.link_horizon_decision(db, 999_999_999) is None


def test_brain_run_before_the_open_rests_on_the_session_before(db_session):
    db = db_session
    inst, _sid = _stock(db, "FICTOD")
    # a run at 08:30 IST on D3 is before that day's close: its decisions rest on D2, not D3
    run = _brain_run(db, "s2-r-d", D3, hour=3)
    dec = _horizon_decision(db, run, inst.tradingsymbol, 5)
    assert daily.link_horizon_decision(db, dec.id).session_date == D2


def test_a_decision_word_without_a_score_never_gets_a_brain_score_from_another_row(db_session):
    db = db_session
    inst, sid = _stock(db, "FICTOW")
    ledger.append_score(
        db,
        security_id=sid,
        session_date=D3,
        source="v1_scan",
        score=0.9,
        horizon_days=5,
        model_name="m5",
        model_version="v1",
    )
    run = _brain_run(db, "s2-r-w", D3)
    dec = _horizon_decision(db, run, inst.tradingsymbol, 5, state="decided", word="WAIT", score=None)
    link = daily.link_horizon_decision(db, dec.id)
    assert (
        link.word == "WAIT" and link.brain_score is None
    )  # the ledger's 0.9 is the v1 scan's, never the Brain's
    assert [r.source for r in link.ledger_rows] == ["v1_scan"]


def test_brain_assessment_follows_a_rename_and_an_unknown_symbol_maps_to_nothing(db_session):
    db = db_session
    r = seed_renamed_stock(db)
    run = _brain_run(db, "s2-r-n", r.renamed_on)
    dec = _horizon_decision(db, run, r.new_symbol, 5)
    link = daily.link_horizon_decision(db, dec.id)
    assert link.security_id == r.security_id
    ghost = _horizon_decision(db, run, "NOBODYSYM", 10)
    gl = daily.link_horizon_decision(db, ghost.id)
    assert (gl.security_id, gl.scan_key, gl.scan_run_id, gl.ledger_rows, gl.horizon_records) == (
        None,
        None,
        None,
        [],
        [],
    )


# --------------------------------------------------------------------- switches off: writers unchanged


def test_every_daily_switch_is_off_by_default_and_registers_nothing(monkeypatch):
    for name in (
        "HORIZON_NIGHTLY_ENABLED",
        "HORIZON10_NIGHTLY_ENABLED",
        "HORIZON15_NIGHTLY_ENABLED",
        "SCAN_RANK_WRITER_ENABLED",
        "BRAIN_MULTI_HORIZON",
    ):
        monkeypatch.delenv(name, raising=False)

    class Fake:
        def __init__(self):
            self.jobs = []

        def add_job(self, *a, **k):
            self.jobs.append((a, k))

    fake = Fake()
    assert hn.enabled() is False and hn.register(fake) is False
    assert [hrn.enabled(h) for h in (10, 15)] == [False, False]
    assert [hrn.register(fake, h) for h in (10, 15)] == [False, False]
    assert srw.enabled() is False and srw.register(fake) is False
    assert fake.jobs == []
    assert type(settings).model_fields["BRAIN_MULTI_HORIZON"].default is False


def test_with_the_switches_off_the_record_writers_still_write_records_and_no_ledger_rows(
    db_session, monkeypatch
):
    for name in ("HORIZON10_NIGHTLY_ENABLED", "HORIZON15_NIGHTLY_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    db = db_session
    inst, sid = _stock(db, "FICTOZ")
    models = {h: _model(db, h, "z") for h in HORIZONS}
    for h in HORIZONS:
        _predict(db, models[h], inst, D3, 0.7)
    _run_jobs(db, D3)
    assert _n(db, HorizonRecordRow, HorizonRecordRow.security_id == sid) == 3
    assert (
        _n(db, ScoreLedger, ScoreLedger.security_id == sid) == 0
    )  # the ledger step belongs to the research switch
    assert _n(db, ScanRunRow, ScanRunRow.session_date == D3) == 0 and _n(db, BrainHorizonDecision) == 0


def test_the_read_links_write_nothing(db_session):
    db = db_session
    inst, _sid = _stock(db, "FICTOR")
    run = _brain_run(db, "s2-r-r", D3)
    dec = _horizon_decision(db, run, inst.tradingsymbol, 5)
    tables = (HorizonRecordRow, ScoreLedger, ScanRunRow, HorizonRankRow, BrainHorizonDecision)
    before = [_n(db, t) for t in tables]
    daily.link_horizon_decision(db, dec.id)
    daily.daily_coverage(db, D3, 5)
    assert [_n(db, t) for t in tables] == before


# --------------------------------------------------------------------- S1 gap: scan_runs identity


def test_scan_runs_one_row_per_key_horizon_pass_and_a_rerun_writes_nothing(db_session):
    db = db_session
    inst, _sid = _stock(db, "FICTOQ")
    models = {h: _model(db, h, "q") for h in HORIZONS}
    for h in HORIZONS:
        _predict(db, models[h], inst, D3, 0.7)
    _run_jobs(db, D3)
    first = srw.write_final_pass(db, D3)
    assert [s.written for s in first] == [True, True, True]
    keys = {
        (r.scan_key, r.horizon_days, r.pass_no)
        for r in db.scalars(select(ScanRunRow).where(ScanRunRow.session_date == D3))
    }
    assert keys == {(f"h{h}:{D3}", h, srw.FINAL_PASS_NO) for h in HORIZONS}
    before = (_n(db, ScanRunRow), _n(db, HorizonRankRow))
    again = srw.write_final_pass(db, D3)
    assert [s.written for s in again] == [False, False, False] and [s.scan_run_id for s in again] == [
        s.scan_run_id for s in first
    ]
    assert (_n(db, ScanRunRow), _n(db, HorizonRankRow)) == before
    # the identity is also enforced by the database: the same key + horizon + pass cannot be inserted twice
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(
            ScanRunRow(
                scan_key=f"h5:{D3}",
                session_date=D3,
                horizon_days=5,
                pass_no=srw.FINAL_PASS_NO,
                universe_count=1,
                scored_count=1,
            )
        )
        db.flush()
    # every rank row points at the scan run of its own session and horizon
    for rank in db.scalars(select(HorizonRankRow)):
        run = db.get(ScanRunRow, rank.scan_run_id)
        assert (run.session_date, run.horizon_days) == (rank.session_date, rank.horizon_days)


# --------------------------------------------------------------------- S1 gaps: signal_key and position provenance


def _strategy(db, tag):
    s = Strategy(name=f"s2-{tag}", strategy_type="ml_swing", params={}, is_active=True)
    db.add(s)
    db.flush()
    return s


def _signal(db, strategy, inst, session=D3):
    key = f"{strategy.id}:{inst.id}:paper:BUY:5:{session}"
    sig = Signal(
        strategy_id=strategy.id,
        instrument_id=inst.id,
        signal_type="BUY",
        mode="paper",
        price=10.0,
        generated_at=datetime(2026, 11, 18, 10, tzinfo=UTC),
        signal_key=key,
    )
    db.add(sig)
    db.flush()
    return sig


def test_signal_key_resolves_to_the_stock_of_its_instrument(db_session):
    db = db_session
    inst_a, sid_a = _stock(db, "FICTOSA")
    inst_b, sid_b = _stock(db, "FICTOSB")
    strat = _strategy(db, "sk")
    sig_a, sig_b = _signal(db, strat, inst_a), _signal(db, strat, inst_b)
    assert consumers.security_for_signal_key(db, sig_a.signal_key) == sid_a
    assert consumers.security_for_signal_key(db, sig_b.signal_key) == sid_b
    assert consumers.security_for_signal(db, sig_a.id) == sid_a
    assert consumers.security_for_signal_key(db, "no:such:key") is None
    assert consumers.security_for_signal(db, 999_999_999) is None
    # a key that names one instrument on a row of another is not trusted
    sig_b.signal_key = f"{strat.id}:{inst_a.id}:paper:BUY:5:{D2}"
    db.flush()
    assert consumers.security_for_signal_key(db, sig_b.signal_key) is None


def _position_with_policy(db, inst, tag, *, signal_id=None, brain_decision_id=None):
    strat = _strategy(db, tag)
    pos = Position(
        strategy_id=strat.id,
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
    db.add(
        PositionPolicy(
            position_id=pos.id,
            strategy_type="ml_swing",
            exit_owner="bot",
            signal_id=signal_id,
            brain_run_id="s2-pp",
            brain_decision_id=brain_decision_id,
            scale_out_fraction=0.5,
            time_stop_days=30,
        )
    )
    db.flush()
    return pos, strat


def _brain_decision(db, run, symbol):
    d = BrainDecision(run_id=run.id, symbol=symbol, kind="idea", word="TRADE", horizon_days=15)
    db.add(d)
    db.flush()
    return d


def test_position_provenance_agrees_disagrees_or_is_unknown_never_silently_accepted(db_session):
    db = db_session
    inst_a, _ = _stock(db, "FICTOPA")
    inst_b, _ = _stock(db, "FICTOPB")
    run = _brain_run(db, "s2-pp", D3)
    strat = _strategy(db, "pp0")
    sig_a, sig_b = _signal(db, strat, inst_a), _signal(db, strat, inst_b)
    dec_a, dec_b = (
        _brain_decision(db, run, inst_a.tradingsymbol),
        _brain_decision(db, run, inst_b.tradingsymbol),
    )

    pos, _ = _position_with_policy(db, inst_a, "ok", signal_id=sig_a.id, brain_decision_id=dec_a.id)
    ok = daily.check_position_provenance(db, pos.id)
    assert (ok.signal, ok.brain_decision, ok.result) == ("agree", "agree", "agree")

    pos, _ = _position_with_policy(db, inst_a, "badsig", signal_id=sig_b.id, brain_decision_id=dec_a.id)
    bad = daily.check_position_provenance(db, pos.id)
    assert (bad.signal, bad.brain_decision, bad.result) == ("disagree", "agree", "disagree")

    pos, _ = _position_with_policy(db, inst_a, "baddec", signal_id=sig_a.id, brain_decision_id=dec_b.id)
    assert daily.check_position_provenance(db, pos.id).result == "disagree"

    pos, _ = _position_with_policy(db, inst_a, "gone", signal_id=999_999_999, brain_decision_id=None)
    gone = daily.check_position_provenance(db, pos.id)
    assert (gone.signal, gone.brain_decision, gone.result) == (
        "unknown",
        "not_recorded",
        "unknown",
    )  # a dangling id is not agreement

    pos, _ = _position_with_policy(db, inst_a, "none")
    assert (
        daily.check_position_provenance(db, pos.id).result == "unknown"
    )  # nothing recorded: nothing confirmed
    assert daily.check_position_provenance(db, 999_999_999) is None
