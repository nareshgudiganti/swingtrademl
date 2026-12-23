"""#697 L1: with BRAIN_MULTI_HORIZON off (the default) the existing experiment is stored exactly as before.

`brain_l1_parity.json` was written by this file on the code BEFORE L1 (commit cfca8ff2): every stored run and
decision field (words, levels, sizes, reasons, evidence, banner, trace) for fixed synthetic runs through the
real decision engine, the fallbacks and the constitution. Regenerate only for an intended behaviour change:
`L1_PARITY_WRITE=1 pytest tests/test_brain_l1_parity.py`, then read the diff.
"""

from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from brain_fakes import (
    FAKE_MODEL,
    FakeReader,
    allow_all_risk_gate,
    fresh_quality,
    normal_market_judge,
    registry,
    request,
)
from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain import service
from swing_trade_ml.brain.modules.m08_decide.module import DecisionEngine
from swing_trade_ml.brain.runner import execute
from swing_trade_ml.core.config import settings
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun

GOLDEN = Path(__file__).with_name("brain_l1_parity.json")
SYMBOLS = ("ABC", "XYZ", "LOW")
SCORES = {"ABC": 0.91, "XYZ": 0.70, "LOW": 0.20}
SKIP = {"id", "started_at", "finished_at", "requested_at", "ms", "created_at"}
UNKNOWN_HORIZON = SimpleNamespace(**{**vars(FAKE_MODEL), "prediction_horizon_days": None})
HELD = c.Holding(symbol="HELD", qty=5, avg_price=90.0, stop=86.0, target=97.0)

SCENARIOS = {
    "engine": {"m08": True},
    "engine_unknown_horizon": {"m08": True, "model": UNKNOWN_HORIZON},
    "engine_halted_with_holding": {"m08": True, "halted": True, "holdings": (HELD,)},
    "fallback_decide": {"m08": False},
}


MANIFEST_V2_KEYS = (
    "manifest_version",
    "price_basis",
    "price_source",
    "bars",
    "feeds_latest_created_at",
    "corrections_since_previous_live_run",
    "corrections_known_by_as_of",
    "universe_symbols",  # V2-M01-T07 S2
)


def _row(obj) -> dict:
    return {k.name: getattr(obj, k.name) for k in obj.__table__.columns if k.name not in SKIP}


def stored(db, name: str, multi_horizon: bool | None = None) -> dict:
    """Run one scenario, store it the way the service does, and read every stored field back."""
    spec = SCENARIOS[name]
    reader = FakeReader(
        symbols=SYMBOLS,
        probabilities=SCORES,
        model=spec.get("model", FAKE_MODEL),
        halted=spec.get("halted", False),
        holdings=spec.get("holdings", ()),
    )
    modules = [fresh_quality(), normal_market_judge(), allow_all_risk_gate()]
    if spec["m08"]:
        modules.append(DecisionEngine)
    reg = registry(*modules)
    req = replace(request(universe=(*SYMBOLS, *(h.symbol for h in reader.holdings("paper")))), run_id=name)
    if multi_horizon is not None:
        req = replace(req, multi_horizon=multi_horizon)
    ctx = execute(req, reader, reg, {})
    service._store(db, ctx, reg, {}, 0)
    db.commit()
    run = _row(db.get(BrainRun, name))
    run["trace"] = [{k: v for k, v in e.items() if k != "ms"} for e in run["trace"]]
    run["context"]["data_manifest"].pop("connectors", None)
    # Manifest v2 keys (V2-M01-T02 N2) are newer than the L1 baseline: leave them out so the golden file and
    # its pinned sha256 stay unchanged. Everything else in the manifest is still compared.
    for key in MANIFEST_V2_KEYS:
        run["context"]["data_manifest"].pop(key, None)
    decisions = db.execute(
        select(BrainDecision).where(BrainDecision.run_id == name).order_by(BrainDecision.symbol)
    ).scalars()
    out = {"run": run, "decisions": [_row(d) for d in decisions]}
    return json.loads(json.dumps(out, default=str, sort_keys=True))


@pytest.fixture(autouse=True)
def _fixed_settings(monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_DECISION_EVIDENCE", True)
    monkeypatch.setattr(settings, "BRAIN_SECTOR_GATE_TOP_N", 0)
    monkeypatch.setattr(settings, "BRAIN_PLAYBOOK_GATE", False)


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_stored_rows_are_identical_to_before_l1(db_session, name):
    actual = stored(db_session, name)
    if os.environ.get("L1_PARITY_WRITE"):
        data = json.loads(GOLDEN.read_text("utf-8")) if GOLDEN.exists() else {}
        data[name] = actual
        GOLDEN.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", "utf-8", newline="\n")
    assert actual == json.loads(GOLDEN.read_text("utf-8"))[name]


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_the_experiments_rows_are_the_same_with_the_switch_on(db_session, name):
    assert stored(db_session, name, multi_horizon=True) == json.loads(GOLDEN.read_text("utf-8"))[name]
