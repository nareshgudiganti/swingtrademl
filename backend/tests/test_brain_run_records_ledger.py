"""#389: each live nightly Brain run records its decisions in the stock score ledger.

The ledger writer (`identity.ledger.append_from_brain_run`) already existed but had only a manual admin
caller, so a stock's daily history carried model scores and no Brain words. A failure to record never fails
the run, and replays (a past as_of) and why-runs never write.
"""

from __future__ import annotations

from datetime import UTC, datetime

AS_OF_PAST = datetime(2026, 9, 1, 12, tzinfo=UTC)


def test_only_live_nightly_runs_record_in_ledger(db_session, monkeypatch):
    from swing_trade_ml.brain import service
    from swing_trade_ml.services.identity import ledger

    calls: list[str] = []
    monkeypatch.setattr(ledger, "append_from_brain_run", lambda db, run_id: calls.append(run_id) or 0)
    run_ids = []
    for kind, as_of in (("nightly", None), ("why", None), ("nightly", AS_OF_PAST)):
        _, run_id = service.run_brain(db_session, kind=kind, as_of=as_of, symbols=["ZZZ"])
        run_ids.append(run_id)
    assert calls == [run_ids[0]]


def test_ledger_failure_does_not_fail_the_run(db_session, monkeypatch):
    from swing_trade_ml.brain import service
    from swing_trade_ml.db.models.brain import BrainRun
    from swing_trade_ml.services.identity import ledger

    def boom(db, run_id):
        raise RuntimeError("ledger down")

    monkeypatch.setattr(ledger, "append_from_brain_run", boom)
    ctx, run_id = service.run_brain(db_session, kind="nightly", symbols=["ZZZ"])
    assert ctx is not None
    run = db_session.get(BrainRun, run_id)
    assert run is not None and run.status != "failed"
