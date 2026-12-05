"""A synthetic validated model for tests written before #697 about order, approval, gate and screen MECHANICS.

Nothing in the app is patched: the real classification runs. The test's hand-built brain rows are completed
as they are inserted (only fields the test left empty) so that they record a scoring model, and the validated
list holds a made-up entry matching it. The real list stays empty; these names exist only here.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import event, insert, select

from swing_trade_ml.brain.modules.m08_decide.policy import DEFAULT_POLICY
from swing_trade_ml.core import research_config
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.trading import Signal, Strategy
from swing_trade_ml.services.brain_golive.compare import STAGED_TYPES

ENTRY = research_config.ValidatedModel(
    model_name="synthetic-test-model",
    model_version="v1",
    model_id=990001,
    horizon_days=15,
    label_kind="barrier",
    target_pct=0.08,
    stop_pct=0.04,
    policy_code="h15-policy-v1",
    evidence_path="tests/synthetic_validated.py",
    evidence_sha256="0" * 64,
    approved_on="2026-12-05",
)
IDENTITY = {"model_id": ENTRY.model_id, "model_name": ENTRY.model_name, "model_version": ENTRY.model_version}
SCORE_MODEL = {
    "model_id": ENTRY.model_id,
    "name": ENTRY.model_name,
    "version": ENTRY.model_version,
    "label_kind": ENTRY.label_kind,
    "horizon_days": ENTRY.horizon_days,
    "target_return": ENTRY.target_pct,
    "stop_return": ENTRY.stop_pct,
}


def _manifest() -> dict:
    values = asdict(DEFAULT_POLICY) | {"disabled": []}
    return {"score_model": SCORE_MODEL, "policy": {"version": "test", "values": values}}


def _complete_run(mapper, connection, run) -> None:
    context = dict(run.context or {})
    context["data_manifest"] = _manifest() | (context.get("data_manifest") or {})
    run.context = context


def _complete_decision(mapper, connection, decision) -> None:
    if decision.kind != "idea":
        return
    for name, value in (IDENTITY | {"score_source": "model", "prediction_horizon_days": 15}).items():
        if getattr(decision, name) is None:
            setattr(decision, name, value)
    if decision.horizon_days is None:
        decision.horizon_days = 15


def _link_signal(mapper, connection, signal) -> None:
    """A real Brain signal always names the decision it came from; give a hand-built one that link."""
    if (signal.features or {}).get("brain_decision_id") is not None:
        return
    kind = connection.scalar(select(Strategy.strategy_type).where(Strategy.id == signal.strategy_id))
    if kind not in STAGED_TYPES:
        return
    symbol = connection.scalar(select(Instrument.tradingsymbol).where(Instrument.id == signal.instrument_id))
    found = connection.scalar(
        select(BrainDecision.id)
        .where(BrainDecision.symbol == symbol, BrainDecision.kind == "idea")
        .order_by(BrainDecision.id.desc())
        .limit(1)
    )
    if found is None:  # no decision in the test: a side record that no "today's run" query picks up
        run_id = f"synthetic-{uuid4().hex[:20]}"
        when = datetime(2000, 1, 3, tzinfo=UTC)
        connection.execute(
            insert(BrainRun).values(
                id=run_id, kind="why", as_of=when, book="paper", live=False, started_at=when,
                status="done", context={"data_manifest": _manifest()},
            )
        )
        found = connection.execute(
            insert(BrainDecision)
            .values(
                run_id=run_id, symbol=symbol, kind="idea", word="TRADE", horizon_days=15,
                reasons=["synthetic"], prediction_horizon_days=15, score_source="model", **IDENTITY,
            )
            .returning(BrainDecision.id)
        ).scalar_one()
    signal.features = {**(signal.features or {}), "brain_decision_id": found}


_HOOKS = ((BrainRun, _complete_run), (BrainDecision, _complete_decision), (Signal, _link_signal))


def install(monkeypatch):
    """Switch the synthetic entry on; returns the function that removes the insert hooks."""
    monkeypatch.setattr(research_config, "VALIDATED_MODELS_V1", (ENTRY,))
    for model, hook in _HOOKS:
        event.listen(model, "before_insert", hook)

    def remove() -> None:
        for model, hook in _HOOKS:
            event.remove(model, "before_insert", hook)

    return remove
