# ruff: noqa: E501 (long lines in test code)
"""#697 task 6: before/after parity of stored runs, with BRAIN_MULTI_HORIZON off and on.

The baseline is `brain_l1_parity.json`: written once, by code from BEFORE L1 (merge-base cfca8ff2 on main, file added in
f6d5620b and never changed since). Every stored run and decision field (words, levels, sizes, reasons, evidence, banner,
trace) of four fixed synthetic runs through the real engine, fallbacks and constitution. This file adds:

* the baseline file is pinned by hash, so it cannot be regenerated quietly to match new code;
* switch OFF: today's stored rows equal the baseline and the horizon table gets no row;
* switch ON with every horizon deciding: the experiment's own stored rows (words, levels, sizes, evidence) still equal
  the same baseline, and the only difference is rows in the horizon table.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from sqlalchemy import func, select

from brain_fakes import FakeReader
from swing_trade_ml.brain import contracts as c
from swing_trade_ml.core import research_config
from swing_trade_ml.db.models.brain import BrainHorizonDecision
from test_brain_l1_horizons import entry
from test_brain_l1_parity import GOLDEN, SCENARIOS, SCORES, _fixed_settings, stored  # noqa: F401

# sha256 of brain_l1_parity.json as committed in f6d5620b (the pre-L1 baseline). A deliberate regeneration for an
# intended behaviour change must change this line in the same, reviewed commit.
GOLDEN_SHA256 = "c42f64657f08b4c56f43907fcbe59981552ff5fbce35e64fc91cfcdcac390a1d"
CRLF, LF = bytes([13, 10]), bytes([10])
HORIZONS = (5, 10, 15)
RULES = {5: (0.02, 0.04), 10: (0.06, 0.035), 15: (0.08, 0.04)}


def _opinions(symbols):
    out = []
    for symbol in symbols:
        for h in HORIZONS:
            target, stop = RULES[h]
            out.append(
                c.Opinion(
                    source="model",
                    symbol=symbol,
                    stance=0.8,
                    confidence=0.8,
                    reasons=(f"{h}-session score.",),
                    probability=0.90 + h / 1000,
                    threshold=0.6,
                    horizon_days=h,
                    model_id=h,
                    model_name=f"m{h}",
                    model_version="v1",
                    label_kind="barrier",
                    target_pct=target,
                    stop_pct=stop,
                )
            )
    return tuple(out)


@pytest.fixture()
def horizon_answers(monkeypatch):
    """Every horizon has a validated model and an answer (test-only list; the real one is empty)."""
    monkeypatch.setattr(research_config, "VALIDATED_MODELS_V1", tuple(entry(h) for h in HORIZONS))
    monkeypatch.setattr(research_config, "is_research_only", lambda h, version=None: False)
    monkeypatch.setattr(FakeReader, "horizon_scores", lambda self, symbols: _opinions(symbols), raising=False)


def _horizon_rows(db) -> int:
    return db.scalar(select(func.count()).select_from(BrainHorizonDecision))


def test_the_baseline_file_is_the_one_written_before_l1():
    body = Path(GOLDEN).read_bytes().replace(CRLF, LF)  # a Windows checkout may use CRLF
    assert hashlib.sha256(body).hexdigest() == GOLDEN_SHA256
    assert sorted(json.loads(Path(GOLDEN).read_text("utf-8"))) == sorted(SCENARIOS)


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_off_stored_rows_equal_the_baseline_and_no_horizon_row_is_written(db_session, horizon_answers, name):
    actual = stored(db_session, name, multi_horizon=False)
    assert actual == json.loads(Path(GOLDEN).read_text("utf-8"))[name]
    assert _horizon_rows(db_session) == 0


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_on_the_experiments_rows_equal_the_baseline_and_only_the_horizon_table_differs(
    db_session, horizon_answers, name
):
    actual = stored(db_session, name, multi_horizon=True)
    assert actual == json.loads(Path(GOLDEN).read_text("utf-8"))[name]
    ideas = {d["symbol"] for d in actual["decisions"] if d["symbol"] in SCORES}
    if not SCENARIOS[name]["m08"]:
        return  # the fallback path has no per-horizon judge
    assert ideas and _horizon_rows(db_session) == len(ideas) * len(HORIZONS)
    rows = db_session.scalars(select(BrainHorizonDecision)).all()
    if SCENARIOS[name].get("halted"):
        return  # entries halted: records exist, but their words are held back
    assert {r.state for r in rows} == {"decided"}
    assert {(r.horizon_days, r.model_id, r.policy_code) for r in rows} == {
        (h, h, f"h{h}-policy-v1") for h in HORIZONS
    }
