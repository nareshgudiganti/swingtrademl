"""#278 verification (Feature 4, AC-20 and AC-25): one idea from a Brain run to its matured outcome, and
proof that learning cannot change a model or a buy level without the owner accepting a proposal.

Tests only: no production code is changed. Synthetic candles, rolled-back test database. Where the
behaviour is wrong or missing, the test is a strict xfail next to a passing control.

Replays are stored with live = False, and M09 grades only live nightly runs. So the "same idea becomes
a live nightly run" step flips the stored row's `live` flag by UPDATE (a live run cannot be created for a past
day); the decision rows themselves are the ones `run_brain` wrote.
"""

from __future__ import annotations

import ast
from datetime import UTC, date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
from sqlalchemy import func, select

from swing_trade_ml.brain import service
from swing_trade_ml.brain.modules.m09_learn import learn as learn_mod
from swing_trade_ml.brain.modules.m09_learn import scoring, store
from swing_trade_ml.brain.modules.m09_learn.proposals import Draft
from swing_trade_ml.db.models.brain import BrainDecision, BrainModuleSetting, BrainProposal, BrainRun
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.ml import MLModel

IST = ZoneInfo("Asia/Kolkata")
HEADERS = {"X-API-Key": "test-api-key"}
AS_OF = datetime(2026, 9, 25, 12, 0, tzinfo=UTC)  # 17:30 IST, Friday 25 Sep 2026
DECISION_DAY = AS_OF.astimezone(IST).date()
AFTER_DAYS = list(pd.bdate_range(start=DECISION_DAY, periods=16).date)[1:]
UP_1PCT = [100.0 * 1.01**k for k in range(1, 16)]  # +8% target reached on bar 7
BRAIN_PKG = Path(__file__).resolve().parents[1] / "src" / "swing_trade_ml" / "brain"


def _ts(d: date) -> datetime:
    return datetime.combine(d, time(0, 0), tzinfo=IST).astimezone(UTC)


def _stock(db, symbol: str, token: int, closes_after: list[float]) -> Instrument:
    inst = Instrument(
        instrument_token=token, tradingsymbol=symbol, exchange="NSE", is_watchlisted=True, is_active=True
    )
    db.add(inst)
    db.flush()
    rows = [(DECISION_DAY, 100.0), *zip(AFTER_DAYS, closes_after, strict=False)]
    for d, close in rows:
        db.add(
            Candle(
                instrument_id=inst.id,
                interval="day",
                ts=_ts(d),
                open=close,
                high=close * 1.01,
                low=close * 0.99,
                close=close,
                volume=100_000,
            )
        )
    db.flush()
    return inst


@pytest.fixture(autouse=True)
def _brain_on(monkeypatch):
    from swing_trade_ml.core.config import settings

    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)  # conftest does this only for test_brain* modules


@pytest.fixture()
def one_stock(db_session):
    _stock(db_session, "V278ABC", 927801, UP_1PCT)
    db_session.commit()


def _replay(db, symbols=("V278ABC",)) -> str:
    return service.run_brain(db, kind="nightly", as_of=AS_OF, symbols=list(symbols))[1]


def _idea(db, run_id: str) -> BrainDecision:
    return db.execute(
        select(BrainDecision).where(BrainDecision.run_id == run_id, BrainDecision.kind == "idea")
    ).scalar_one()


# --- AC-20: one idea, quality check to matured outcome ---------------------------------------------


def test_replayed_run_records_every_stage_with_a_status_and_the_idea_a_reason(db_session, one_stock):
    run_id = _replay(db_session)
    run = db_session.get(BrainRun, run_id)
    steps = {e["step"] for e in run.trace}
    assert {"PERCEIVE", "STATE", "RECOGNISE", "REMEMBER", "REASON", "RISK", "DECIDE"} <= {
        s.upper() for s in steps
    }
    allowed = {"used", "shadow", "fallback", "skipped", "rejected"}
    assert all(e["status"] in allowed for e in run.trace)
    assert all(e["step"] and e["module_id"] for e in run.trace)
    # The per-stock record holds a reason list only, not one status per check (G-C of #261).
    idea = _idea(db_session, run_id)
    assert idea.reasons and all(isinstance(r, str) for r in idea.reasons)
    assert run.live is False and run.status == "done"
    print("TRACE", [(e["step"], e["module_id"], e["status"]) for e in run.trace])
    print("REASONS", idea.word, idea.reasons)


def test_a_replayed_idea_is_never_graded_but_the_same_row_as_a_live_run_is(db_session, one_stock):
    run_id = _replay(db_session)
    idea = _idea(db_session, run_id)
    assert scoring.score_pending(db_session, AFTER_DAYS[-1]) == 0 and idea.outcome is None  # replay: skipped

    run = db_session.get(BrainRun, run_id)
    run.live = True  # control: stand-in for a live nightly run of that day (see the module docstring)
    db_session.flush()
    assert scoring.score_pending(db_session, AFTER_DAYS[-1]) == 1
    assert idea.outcome == "target" and idea.outcome_days == 7
    assert idea.outcome_return == pytest.approx(0.08)
    assert idea.resolved_on == AFTER_DAYS[6]
    assert idea.max_up is not None and idea.max_down is not None


def test_scoring_twice_changes_nothing_and_a_later_candle_revision_cannot_rewrite_the_outcome(
    db_session, one_stock
):
    run_id = _replay(db_session)
    db_session.get(BrainRun, run_id).live = True
    db_session.flush()
    idea = _idea(db_session, run_id)
    assert scoring.score_pending(db_session, AFTER_DAYS[-1]) == 1
    first = (idea.outcome, idea.outcome_return, idea.outcome_days, idea.resolved_on)
    # The data feed later revises history so the stock crashed on bar 2.
    for cdl in db_session.execute(
        select(Candle)
        .join(Instrument)
        .where(Instrument.tradingsymbol == "V278ABC", Candle.ts == _ts(AFTER_DAYS[1]))
    ).scalars():
        cdl.low, cdl.close = 80.0, 80.0
    db_session.flush()
    assert scoring.score_pending(db_session, AFTER_DAYS[-1]) == 0
    assert (idea.outcome, idea.outcome_return, idea.outcome_days, idea.resolved_on) == first


def test_a_bar_that_is_not_final_yet_leaves_the_idea_open_then_it_matures_once(db_session, one_stock):
    run_id = _replay(db_session)
    db_session.get(BrainRun, run_id).live = True
    db_session.flush()
    idea = _idea(db_session, run_id)
    assert (
        scoring.score_pending(db_session, AFTER_DAYS[3]) == 0 and idea.outcome is None
    )  # 4 bars, no hit yet
    assert scoring.score_pending(db_session, AFTER_DAYS[-1]) == 1 and idea.outcome == "target"


def test_a_second_live_run_of_the_day_supersedes_the_first_and_only_the_newest_is_graded(
    db_session, one_stock
):
    first = _replay(db_session)
    second = _replay(db_session)
    for rid in (first, second):
        db_session.get(BrainRun, rid).live = True
    db_session.flush()
    # `_supersede_earlier` runs inside run_brain only for live runs; replay the same step by hand.
    from swing_trade_ml.brain import contracts as c

    req = c.RunRequest(
        run_id=second, kind="nightly", as_of=AS_OF, universe=("V278ABC",), book="paper", live=True
    )
    service._supersede_earlier(db_session, req)
    assert db_session.get(BrainRun, first).status == "superseded"
    assert scoring.score_pending(db_session, AFTER_DAYS[-1]) == 1
    assert _idea(db_session, first).outcome is None and _idea(db_session, second).outcome == "target"


def test_replays_never_supersede_each_other(db_session, one_stock):
    first, second = _replay(db_session), _replay(db_session)
    assert {db_session.get(BrainRun, r).status for r in (first, second)} == {"done"}


def test_the_grading_ignores_the_ideas_own_horizon_it_always_waits_fifteen_bars(db_session, one_stock):
    """Pinned behaviour, not a defect today: the plan horizon is 15 (owner decision A6), so M09 grades
    +8% / -4% / 15 bars. A 5-day outcome of a Brain idea exists only in the h05 lane, which has no link to
    `brain_decisions`."""
    run_id = _replay(db_session)
    db_session.get(BrainRun, run_id).live = True
    idea = _idea(db_session, run_id)
    idea.horizon_days = 5
    db_session.flush()
    # Only 5 bars available and a flat stock: a 5-day rule would call this a timeout; M09 keeps waiting.
    flat = (
        db_session.execute(
            select(Candle)
            .join(Instrument)
            .where(Instrument.tradingsymbol == "V278ABC", Candle.ts > _ts(DECISION_DAY))
        )
        .scalars()
        .all()
    )
    for cdl in flat:
        cdl.open = cdl.high = cdl.low = cdl.close = 100.0
        cdl.high, cdl.low = 100.5, 99.5
    db_session.flush()
    assert scoring.score_pending(db_session, AFTER_DAYS[4]) == 0 and idea.outcome is None


def test_the_h05_ledger_has_no_column_that_points_at_a_brain_decision():
    from swing_trade_ml.db.models.lanes import H05Signal

    cols = {c.name for c in H05Signal.__table__.columns}
    assert not {"brain_run_id", "brain_decision_id", "decision_id"} & cols
    assert "outcome_ledger" not in {
        n.module.split(".")[-1]
        for n in ast.walk(ast.parse((BRAIN_PKG / "service.py").read_text("utf-8")))
        if isinstance(n, ast.ImportFrom) and n.module
    }


def test_a_failed_run_keeps_no_stage_trace_for_the_steps_that_did_run(db_session, one_stock, monkeypatch):
    """Retries: a run that fails while storing is recorded with its error only; the stages that had run
    are lost, and the retry is a new run id with nothing linking it to the failed one."""

    def boom(*_a, **_k):
        raise RuntimeError("database went away")

    monkeypatch.setattr(service, "_store", boom)
    with pytest.raises(RuntimeError):
        service.run_brain(db_session, kind="nightly", as_of=AS_OF, symbols=["V278ABC"], run_id="v278-failed")
    failed = db_session.get(BrainRun, "v278-failed")
    assert failed.status == "failed" and "database went away" in failed.error
    assert not failed.trace  # control: confirms today's behaviour
    assert (
        db_session.scalars(select(BrainDecision).where(BrainDecision.run_id == "v278-failed")).first() is None
    )


@pytest.mark.xfail(
    strict=True,
    reason="#278/#261: a failed run records no stage trace, so a retry cannot show which stages ran",
)
def test_a_failed_run_should_keep_the_stage_trace(db_session, one_stock, monkeypatch):
    monkeypatch.setattr(service, "_store", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    with pytest.raises(RuntimeError):
        service.run_brain(db_session, kind="nightly", as_of=AS_OF, symbols=["V278ABC"], run_id="v278-failed2")
    assert db_session.get(BrainRun, "v278-failed2").trace


def test_nothing_stops_two_decisions_for_one_stock_in_one_run():
    """No unique key on (run_id, symbol, kind): idempotency rests on the run id being new each time."""
    uniques = [
        tuple(col.name for col in con.columns)
        for con in BrainDecision.__table__.constraints
        if con.__class__.__name__ == "UniqueConstraint"
    ]
    assert ("run_id", "symbol", "kind") not in uniques


@pytest.mark.xfail(strict=True, reason="#261: a stored decision has no prediction id and no model version")
def test_a_stored_decision_should_carry_a_prediction_id_and_model_version():
    cols = {c.name for c in BrainDecision.__table__.columns}
    assert {"prediction_id", "model_version"} <= cols


# --- AC-25: learning cannot change a model or buy level on its own ---------------------------------


def _scored_idea(db, n: int, conf: float, outcome: str, ret: float) -> None:
    rid = f"v278-s{n}"
    db.add(
        BrainRun(
            id=rid, kind="nightly", as_of=AS_OF, book="paper", live=True, started_at=AS_OF, status="done"
        )
    )
    db.flush()
    db.add(
        BrainDecision(
            run_id=rid,
            symbol=f"S{n}",
            kind="idea",
            word="TRADE",
            reasons=["r"],
            confidence=conf,
            score_source="model",
            outcome=outcome,
            outcome_return=ret,
            outcome_days=5,
        )
    )


def _evidence_for_a_raise(db) -> None:
    for i in range(15):
        _scored_idea(db, i, 0.65, "target", 0.08)
    for i in range(15, 20):
        _scored_idea(db, i, 0.65, "stop", -0.04)
    for i in range(20, 30):
        _scored_idea(db, i, 0.6, "stop", -0.04)
    db.flush()


def test_the_weekly_learning_run_proposes_but_changes_no_buy_level_module_mode_or_model(db_session):
    _evidence_for_a_raise(db_session)
    service.set_mode(db_session, "M05", "shadow", by="test")
    db_session.add(MLModel(name="v278-model", version="1", algorithm="x", status="staged"))
    db_session.flush()
    modes_before = {(m.module_id, m.mode) for m in db_session.scalars(select(BrainModuleSetting))}
    models_before = {(m.id, m.status) for m in db_session.scalars(select(MLModel))}
    # `current` falls back to settings.ML_MIN_CONFIDENCE and the proposal must be to move away from it.
    report = learn_mod.run_learning(db_session)
    assert report["new_proposals"], "the evidence should have produced a proposal"
    assert store.accepted_buy_level(db_session) is None
    assert {(m.module_id, m.mode) for m in db_session.scalars(select(BrainModuleSetting))} == modes_before
    assert {(m.id, m.status) for m in db_session.scalars(select(MLModel))} == models_before
    assert all(p.status == "open" for p in store.list_proposals(db_session))
    learn_mod.run_learning(db_session)  # a second weekly run piles up nothing
    assert db_session.scalar(select(func.count()).select_from(BrainProposal)) == len(report["new_proposals"])


def test_only_the_owners_accept_makes_the_proposed_buy_level_count(client, db_session):
    _evidence_for_a_raise(db_session)
    learn_mod.run_learning(db_session)
    p = store.list_proposals(db_session, status="open")[0]
    assert store.accepted_buy_level(db_session) is None
    r = client.post(f"/api/v1/brain/proposals/{p.id}/accept", json={"note": "ok"}, headers=HEADERS)
    assert r.status_code == 200
    assert store.accepted_buy_level(db_session) == p.change["buy_level"]


def test_the_learning_package_cannot_reach_model_activation_or_mode_changes_except_through_accept():
    """Static guard on the learning package: only `store.accept` may call `set_mode`, and nothing there
    imports order placement, model promotion or activation (it may read the active model, as drift does)."""
    banned = (
        "order",
        "kite",
        "broker",
        "promot",
        "activat",
        "model_registry",
        "models.trading",
        "strategies",
    )
    for path in (BRAIN_PKG / "modules" / "m09_learn").glob("*.py"):
        tree = ast.parse(path.read_text("utf-8"))
        for n in ast.walk(tree):
            names = []
            if isinstance(n, ast.ImportFrom):
                names = [n.module or "", *[a.name for a in n.names]]
            elif isinstance(n, ast.Import):
                names = [a.name for a in n.names]
            for name in names:
                assert not any(b in name.lower() for b in banned), (path.name, name)
        calls = [
            n
            for n in ast.walk(tree)
            if isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", "")) == "set_mode"
        ]
        assert len(calls) == (1 if path.name == "store.py" else 0), path.name


def test_learning_only_ever_drafts_buy_level_proposals():
    from swing_trade_ml.brain.modules.m09_learn import proposals

    src = (Path(proposals.__file__)).read_text("utf-8")
    assert 'kind="buy_level"' in src and 'kind="module_mode"' not in src


def test_reject_and_accept_record_who_decided_from_the_credential(client, db_session):
    a = store.create(
        db_session,
        Draft(kind="module_mode", title="t", evidence="e", change={"module": "M05", "mode": "shadow"}),
    )
    b = store.create(db_session, Draft(kind="buy_level", title="t", evidence="e", change={"buy_level": 0.7}))
    db_session.commit()
    ok = client.post(
        f"/api/v1/brain/proposals/{b.id}/accept", json={"by": "somebody-else"}, headers=HEADERS
    ).json()
    assert ok["decided_by"] == "api-key"  # control: accept ignores the body
    r = client.post(
        f"/api/v1/brain/proposals/{a.id}/reject", json={"by": "somebody-else"}, headers=HEADERS
    ).json()
    assert r["decided_by"] == "somebody-else"  # confirmed: reject trusts the body


@pytest.mark.xfail(
    strict=False,
    # fixed by PR #640 (Feature 4 X6): non-strict so merge order does not matter; remove after both merge
    reason="#278: reject and revert-buy-level take the actor name from the request body, not the credential",
)
def test_reject_should_record_the_credential_not_a_name_sent_in_the_body(client, db_session):
    a = store.create(
        db_session,
        Draft(kind="module_mode", title="t", evidence="e", change={"module": "M05", "mode": "shadow"}),
    )
    db_session.commit()
    r = client.post(
        f"/api/v1/brain/proposals/{a.id}/reject", json={"by": "somebody-else"}, headers=HEADERS
    ).json()
    assert r["decided_by"] == "api-key"


@pytest.mark.xfail(
    strict=False,
    # fixed by PR #640 (Feature 4 X6): non-strict so merge order does not matter; remove after both merge
    reason="#278: revert-buy-level takes the actor name from the request body, not the credential",
)
def test_revert_should_record_the_credential_not_a_name_sent_in_the_body(client, db_session):
    r = client.post(
        "/api/v1/brain/proposals/buy-level/revert", json={"by": "somebody-else"}, headers=HEADERS
    ).json()
    assert r["decided_by"] == "api-key"


def test_trial_seal_is_off_in_the_code():
    # The test suite switches the seal ON for every test (conftest), so read the source, not the live flag.
    import re

    from swing_trade_ml.services import trial_seal

    text = Path(trial_seal.__file__).read_text("utf-8")
    assert re.search(r"^SEALED = False$", text, re.M)
