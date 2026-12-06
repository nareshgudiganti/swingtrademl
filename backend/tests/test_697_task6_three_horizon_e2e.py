# ruff: noqa: E501 (long lines in test code)
"""#697 task 6: one synthetic end-to-end run, 5D (+2/-4), 10D (+6/-3.5) and 15D (+8/-4), switch on.

Chain under test, per horizon, through the real code and a real test database:
  L2 score (DatedReader.horizon_scores, real model rows, real file-hash check; only the scorer's number is a sentinel)
  -> L1 judge + T4 evidence + L4 memory -> L1 stored record (brain_horizon_decisions)
  -> L3 outcome (brain_horizon_outcomes) -> T3 open trades.

Nothing is trained, no real model, no real validated list (a test-only list is patched in), nothing activated.
Each horizon gets its own disjoint sentinel scores, so a score leaking into another horizon is caught by value.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
from dataclasses import replace
from datetime import date
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from brain_fakes import (
    AS_OF,
    FakeReader,
    allow_all_risk_gate,
    fresh_quality,
    normal_market_judge,
    registry,
    request,
)
from swing_trade_ml.brain import horizon_memory, service
from swing_trade_ml.brain import horizon_outcomes as ho
from swing_trade_ml.brain import score_evidence as se
from swing_trade_ml.brain.module import Mode
from swing_trade_ml.brain.modules.m08_decide.module import DecisionEngine
from swing_trade_ml.brain.reader import DatedReader
from swing_trade_ml.brain.runner import execute
from swing_trade_ml.core import research_config
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import ModelStatus
from swing_trade_ml.db.models.brain import (
    BrainHorizonDecision,
    BrainHorizonExperience,
    BrainHorizonOutcome,
)
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.ml import scoring
from swing_trade_ml.ml.features import FEATURE_COLUMNS
from test_brain_l1_horizons import entry
from test_brain_l3_horizon_outcomes import candles, sessions
from test_brain_l4_horizon_memory import CandleSource, _memory_modules, bars

HORIZONS = (5, 10, 15)
RULES = {5: (0.02, 0.04), 10: (0.06, 0.035), 15: (0.08, 0.04)}
SYMBOLS = ("ALPHA", "BETA")
# One disjoint set of scores per horizon: (ALPHA, BETA). The experiment's own scores are 0.72 / 0.71.
SCORES = {
    5: {"ALPHA": 0.911, "BETA": 0.884},
    10: {"ALPHA": 0.933, "BETA": 0.862},
    15: {"ALPHA": 0.957, "BETA": 0.891},
}
SIGNAL = AS_OF.date()  # 2026-09-29, a Tuesday; the run is after the close, so session 1 is the next day
DAYS = sessions(15, SIGNAL)  # sessions 1..15 after the signal


def _path(spikes: dict[int, tuple[float, float]]) -> dict[date, tuple[float, float, float, float]]:
    rows = {SIGNAL: (100.0, 100.5, 99.5, 100.0)}
    for n, day in enumerate(DAYS, start=1):
        high, low = spikes.get(n, (100.9, 99.2))
        rows[day] = (100.0, high, low, 100.3)
    return rows


# ALPHA: +2.5% on session 3 (5D target), +6.5% on session 8 (10D target), +8.5% on session 12 (15D target).
ALPHA_BARS = _path({3: (102.5, 99.2), 8: (106.5, 99.2), 12: (108.5, 99.2)})
# BETA: -3.8% on session 7: through the 10D stop (3.5%), not through the 15D stop (4%), after the 5D window.
BETA_BARS = _path({7: (100.9, 96.2)})
EXPECTED_EXIT = {
    ("ALPHA", 5): ("target", 3),
    ("ALPHA", 10): ("target", 8),
    ("ALPHA", 15): ("target", 12),
    ("BETA", 5): ("time", 5),
    ("BETA", 10): ("stop", 7),
    ("BETA", 15): ("time", 15),
}


class Reader(FakeReader):
    """The experiment's fallback score plus the real DatedReader answers for horizon scores and cases."""

    def __init__(self, db, **kwargs):
        super().__init__(symbols=SYMBOLS, probabilities={"ALPHA": 0.72, "BETA": 0.71}, **kwargs)
        self.db = db
        self._live = DatedReader(db, as_of=AS_OF, live=True)
        self._past = DatedReader(db, as_of=AS_OF, live=False)

    def horizon_scores(self, symbols):
        return self._live.horizon_scores(symbols)

    def horizon_experience(self, horizon, target, stop):
        return self._past.horizon_experience(horizon, target, stop)

    def dated_bars(self, symbol):
        return bars()

    def ohlcv(self, symbol, n=400):
        return bars().tail(n).reset_index(drop=True).rename(columns={"day": "ts"})


def _model(db, tmp_path, horizon, **changes) -> MLModel:
    name = f"m{horizon}"
    path = tmp_path / f"{name}.joblib"
    path.write_bytes(name.encode())
    target, stop = RULES[horizon]
    values = {
        "name": name,
        "version": "v1",
        "algorithm": "logreg",
        "status": ModelStatus.ACTIVE,
        "feature_names": list(FEATURE_COLUMNS),
        "training_symbols": list(SYMBOLS),
        "artifact_path": str(path),
        "label_kind": "barrier",
        "prediction_horizon_days": horizon,
        "target_return_pct": target,
        "stop_return_pct": stop,
        "metrics": {"artifact_sha256": hashlib.sha256(name.encode()).hexdigest()},
    }
    row = MLModel(**{**values, **changes})
    db.add(row)
    db.flush()
    return row


def _evidence_rows(windows=8, per=200):
    out = []
    for w in range(windows):
        for i in range(per):
            day = date(2026, 1, 1 + (i % 20))
            out.append(
                {
                    "fold": f"w{w}",
                    "end": "2026-06-30",
                    "day": date(2026, 1 + w, day.day).isoformat(),
                    "p": ((i * 7 + w) % 100) / 100,
                    "hit": int((i + w) % 5 == 0),
                }
            )
    return out


def _write_evidence(tmp_path, monkeypatch, model: MLModel) -> None:
    horizon = model.prediction_horizon_days
    measured = {**se.model_identity(model), "protocol": "synthetic walk-forward"}
    built = se.build_horizon(horizon, _evidence_rows(), "2026-12-05", measured)
    path = tmp_path / f"evidence{horizon}.json"
    path.write_text(json.dumps(built), encoding="utf-8")
    monkeypatch.setitem(se.EVIDENCE_FILES, horizon, path)


def _fake_scorer(no_score_for=()):
    """The scorer's number is a sentinel per (model, stock); everything else in L2 is the real code."""

    def score_stock(db, instrument, model, as_of=None):
        if model.name in no_score_for:
            return scoring.NoScore(scoring.NoScoreReason.TOO_LITTLE_HISTORY, "stale or short data")
        symbol = instrument.tradingsymbol
        return scoring.ScoreResult(
            instrument_id=instrument.id,
            symbol=symbol,
            probability=SCORES[model.prediction_horizon_days][symbol],
            predicted_class=1,
            price=100.0,
            ts=as_of,
            features={},
            recipe=None,
        )

    return score_stock


def build(
    db,
    monkeypatch,
    tmp_path,
    *,
    horizons=HORIZONS,
    validated=HORIZONS,
    model_changes=None,
    no_score_for=(),
    evidence=True,
    multi=True,
    run_id="e2e",
    again: SimpleNamespace | None = None,
) -> SimpleNamespace:
    monkeypatch.setattr(settings, "BRAIN_MULTI_HORIZON", multi)
    monkeypatch.setattr(settings, "BRAIN_DECISION_EVIDENCE", True)
    monkeypatch.setattr(settings, "BRAIN_SECTOR_GATE_TOP_N", 0)
    monkeypatch.setattr(settings, "BRAIN_PLAYBOOK_GATE", False)
    monkeypatch.setattr(scoring, "score_stock", _fake_scorer(no_score_for))
    monkeypatch.setattr(scoring, "clear_cache", lambda: None)
    models = (
        again.models
        if again
        else {h: _model(db, tmp_path, h, **(model_changes or {}).get(h, {})) for h in horizons}
    )
    if evidence and not again:
        for model in models.values():
            with contextlib.suppress(
                ValueError
            ):  # the builder refuses another definition or an unhashed model
                _write_evidence(tmp_path, monkeypatch, model)
    # Test-only validated list: never the real one (which is empty).
    entries = tuple(
        entry(h, model_id=models[h].id, model_name=models[h].name) for h in validated if h in models
    )
    monkeypatch.setattr(research_config, "VALIDATED_MODELS_V1", entries)
    monkeypatch.setattr(research_config, "is_research_only", lambda h, version=None: False)
    if not db.scalar(select(func.count()).select_from(BrainHorizonExperience)):
        horizon_memory.rebuild_from_reader(db, CandleSource(bars()))
    if not again:
        for symbol, token, rows in (("ALPHA", 970101, ALPHA_BARS), ("BETA", 970102, BETA_BARS)):
            candles(db, symbol, token, rows)
    reader = Reader(db)
    reg = registry(
        fresh_quality(),
        normal_market_judge(),
        allow_all_risk_gate(),
        DecisionEngine,
        *_memory_modules(),
    )
    req = replace(request(universe=SYMBOLS), multi_horizon=multi, run_id=run_id)
    ctx = execute(req, reader, reg, {"M05": Mode.ON, "M12": Mode.ON})
    service._store(db, ctx, reg, {}, 0)
    db.flush()
    rows = {
        (r.symbol, r.horizon_days): r
        for r in db.scalars(select(BrainHorizonDecision).where(BrainHorizonDecision.run_id == run_id))
    }
    return SimpleNamespace(ctx=ctx, rows=rows, models=models, run_id=run_id)


@pytest.fixture()
def chain(db_session, monkeypatch, tmp_path):
    return build(db_session, monkeypatch, tmp_path)


# --- L2 score + L1 record ---------------------------------------------------------------------


def test_every_horizon_is_scored_and_decided_by_its_own_model_only(chain):
    assert sorted(chain.rows) == [(s, h) for s in SYMBOLS for h in HORIZONS]
    for (symbol, h), row in chain.rows.items():
        model, (target, stop) = chain.models[h], RULES[h]
        assert row.state == "decided" and row.word in {"TRADE", "WATCH", "WAIT", "AVOID"}
        assert row.score == SCORES[h][symbol]  # its own number, never another horizon's
        assert (row.model_id, row.model_name, row.model_version) == (model.id, f"m{h}", "v1")
        assert (row.prediction_horizon_days, row.label_kind) == (h, "barrier")
        assert (row.model_target_pct, row.model_stop_pct) == (target, stop)
        assert (row.policy_code, row.target_pct, row.stop_pct) == (f"h{h}-policy-v1", target, stop)
        assert row.prediction_id == f"e2e:idea:{symbol}:{h}d"


def test_no_score_from_one_horizon_appears_anywhere_in_another(chain):
    others = {h: {s for k, v in SCORES.items() if k != h for s in v.values()} for h in HORIZONS}
    for (symbol, h), row in chain.rows.items():
        assert row.score not in others[h]
        blob = json.dumps(
            [row.state_reason, row.reasons, row.evidence_text, row.memory, row.score_evidence], default=str
        )
        words = json.dumps([row.state_reason, row.reasons, row.evidence_text], default=str)
        assert f"{SCORES[h][symbol] * 100:.0f}" in words  # its own score is the one quoted
        for other in HORIZONS:
            if other == h:
                continue
            for value in SCORES[other].values():
                shown = f"{value * 100:.0f}"  # how the words print a score: a whole number out of 100
                assert not re.search(rf"(?<![\d.]){shown}(?![\d.])", words), (symbol, h, other, shown)
            assert chain.models[other].name not in blob  # another horizon's model is never named
    for h in HORIZONS:
        assert {r.model_id for (_, hh), r in chain.rows.items() if hh == h} == {chain.models[h].id}


def test_the_experiment_is_identical_with_the_switch_on_or_off(db_session, monkeypatch, tmp_path):
    on = build(db_session, monkeypatch, tmp_path, run_id="on")
    off = build(db_session, monkeypatch, tmp_path, multi=False, run_id="off", again=on)
    assert (on.ctx.opinions, on.ctx.decisions, on.ctx.verdicts) == (
        off.ctx.opinions,
        off.ctx.decisions,
        off.ctx.verdicts,
    )
    assert off.ctx.horizon_decisions == {} and off.ctx.horizon_opinions == {} and off.rows == {}


def test_a_matching_model_decides_only_when_it_is_on_the_validated_list(db_session, monkeypatch, tmp_path):
    got = build(db_session, monkeypatch, tmp_path, validated=(5, 15))
    states = {h: {got.rows[s, h].state for s in SYMBOLS} for h in HORIZONS}
    assert states == {5: {"decided"}, 10: {"unvalidated"}, 15: {"decided"}}
    assert all(got.rows[s, 10].word is None or got.rows[s, 10].state != "decided" for s in SYMBOLS)
    assert "has not been validated" in got.rows["ALPHA", 10].state_reason


def test_the_real_validated_list_is_empty_so_nothing_decides_without_a_test_list(
    db_session, monkeypatch, tmp_path
):
    got = build(db_session, monkeypatch, tmp_path, validated=())
    assert {r.state for r in got.rows.values()} == {"unvalidated"}


def test_a_model_trained_for_another_rule_is_refused_not_used(db_session, monkeypatch, tmp_path):
    got = build(db_session, monkeypatch, tmp_path, model_changes={15: {"target_return_pct": 0.10}})
    for s in SYMBOLS:
        assert got.rows[s, 15].state == "incompatible" and got.rows[s, 15].word is None
        assert got.rows[s, 10].state == "decided"
    assert "this horizon's rule is +8% / -4%" in got.rows["ALPHA", 15].state_reason


@pytest.mark.parametrize(
    "case",
    ["no_model", "not_active", "no_hash", "changed_file", "no_score_stale", "wrong_label_kind"],
)
def test_a_horizon_without_a_usable_model_says_so_and_borrows_nothing(
    db_session, monkeypatch, tmp_path, case
):
    changes, kwargs, horizons = {}, {}, HORIZONS
    if case == "no_model":
        horizons = (5, 15)
    elif case == "not_active":
        changes = {10: {"status": ModelStatus.TRAINED}}
    elif case == "no_hash":
        changes = {10: {"metrics": {}}}
    elif case == "changed_file":
        changes = {10: {"metrics": {"artifact_sha256": "0" * 64}}}
    elif case == "no_score_stale":
        kwargs = {"no_score_for": ("m10",)}
    elif case == "wrong_label_kind":
        changes = {10: {"label_kind": "endpoint"}}
    got = build(db_session, monkeypatch, tmp_path, horizons=horizons, model_changes=changes, **kwargs)
    expected = "incompatible" if case == "wrong_label_kind" else "missing"
    for s in SYMBOLS:
        ten = got.rows[s, 10]
        assert ten.state == expected and ten.word is None
        if expected == "missing":
            assert (ten.score, ten.model_id, ten.model_name) == (None, None, None)
        # The 5D and 15D scores and the experiment's own 5-session fallback never stand in for the 10D.
        assert got.rows[s, 5].state == "decided" and got.rows[s, 15].state == "decided"
        assert ten.score not in (SCORES[5][s], SCORES[15][s], 0.72, 0.71)


# --- T4 evidence --------------------------------------------------------------------------------


def test_each_horizons_record_carries_only_its_own_evidence_and_trace(chain):
    for (_symbol, h), row in chain.rows.items():
        ev = row.score_evidence["horizon_evidence"]
        assert ev["horizon_days"] == h
        assert ev["status"] in {"missing", "insufficient", "unvalidated", "available"}
        trace = ev["trace"]
        assert trace is not None, "evidence is on file for every horizon, so its source must be traced"
        model = chain.models[h]
        assert (trace["model_id"], trace["name"], trace["version"]) == (model.id, model.name, "v1")
        assert trace["artifact_sha256"] == hashlib.sha256(model.name.encode()).hexdigest()
        assert trace["prediction_definition"] == se.applies_to(h, *RULES[h])
        assert trace["as_of"] == trace["data_range"]["to"] and trace["created_at"] == "2026-12-05"


def test_a_horizon_with_no_evidence_file_is_missing_never_lent_another(db_session, monkeypatch, tmp_path):
    got = build(db_session, monkeypatch, tmp_path, evidence=False)
    monkeypatch.setattr(se, "EVIDENCE_FILES", {})
    for (_symbol, h), row in got.rows.items():
        assert row.score_evidence["horizon_evidence"]["horizon_days"] == h
        assert row.score_evidence["horizon_evidence"]["status"] in {"missing", "unvalidated"}
        assert row.score_evidence["status"] in {"none", "unverified_evidence"}


def test_today_the_live_path_reports_unvalidated_because_the_record_carries_no_hash(chain):
    """Documents the defect pinned by the xfail test below, so the cause is checked, not assumed."""
    for row in chain.rows.values():
        ev = row.score_evidence["horizon_evidence"]
        assert ev["status"] == "unvalidated" and "No artifact hash is recorded" in ev["reason"]


@pytest.mark.xfail(
    strict=True,
    reason="DEFECT (#697 T4): brain/horizon_judge.py:_score_record builds the evidence identity from the record, "
    "which has no artifact_sha256 or inputs_fingerprint; only the experiment's own model (score_model) carries "
    "them. So a 5D/10D/15D horizon-reader model can never reach 'available'.",
)
def test_evidence_for_a_matching_horizon_model_can_reach_available(chain):
    statuses = {r.score_evidence["horizon_evidence"]["status"] for r in chain.rows.values()}
    assert statuses == {"available"}


# --- L3 outcome ---------------------------------------------------------------------------------


def _outcomes(db):
    return {
        (row.symbol, row.horizon_days): out
        for row, out in db.execute(
            select(BrainHorizonDecision, BrainHorizonOutcome).join(
                BrainHorizonOutcome, BrainHorizonOutcome.horizon_decision_id == BrainHorizonDecision.id
            )
        )
    }


def test_each_record_is_graded_over_its_own_window_and_rule(db_session, chain):
    assert ho.grade_pending(db_session, DAYS[-1]) == 6
    got = _outcomes(db_session)
    assert set(got) == set(EXPECTED_EXIT)
    for key, (reason, session_n) in EXPECTED_EXIT.items():
        out = got[key]
        assert (out.status, out.exit_reason, out.exit_session) == ("complete", reason, DAYS[session_n - 1]), (
            key
        )
        assert out.input_session == SIGNAL and out.entry_session == DAYS[0] and out.entry_price == 100.0
        assert out.horizon_decision_id == chain.rows[key].id
    # Same candles, different rule: BETA's -3.8% day stops the 10D plan and not the 15D plan.
    assert got["BETA", 10].net_return < 0 < got["ALPHA", 10].net_return
    assert got["BETA", 15].exit_reason == "time"
    assert ho.grade_pending(db_session, DAYS[-1]) == 0  # written once, never rewritten


def test_the_report_groups_by_horizon_and_never_mixes_them(db_session, chain):
    ho.grade_pending(db_session, DAYS[-1])
    groups = ho.horizon_report(db_session)["groups"]
    assert sorted({g["horizon_days"] for g in groups}) == [5, 10, 15]
    for g in groups:
        assert g["policy_code"] == f"h{g['horizon_days']}-policy-v1"
        assert g["model_name"] == f"m{g['horizon_days']}" and g["n"] == 2


def test_no_outcome_is_written_for_a_horizon_that_could_not_decide(db_session, monkeypatch, tmp_path):
    got = build(db_session, monkeypatch, tmp_path, horizons=(5, 15))
    assert ho.grade_pending(db_session, DAYS[-1]) == 4
    assert {h for _, h in _outcomes(db_session)} == {5, 15}
    assert all(got.rows[s, 10].state == "missing" for s in SYMBOLS)


# --- L4 memory ---------------------------------------------------------------------------------


def test_memory_cases_are_kept_and_read_per_horizon(db_session, chain):
    t = BrainHorizonExperience
    for h in HORIZONS:
        target, stop = RULES[h]
        rows = db_session.execute(select(t.target_pct, t.stop_pct, t.path).where(t.horizon_days == h)).all()
        assert rows and {(a, b) for a, b, _ in rows} == {(target, stop)}
        assert {len(p) for *_, p in rows} == {h}  # a horizon's cases span exactly its own window
    for (_symbol, h), row in chain.rows.items():
        mem = row.memory
        assert (mem["horizon_days"], mem["target_pct"], mem["stop_pct"]) == (h, *RULES[h])
        assert mem["n_similar"] > 0 and mem["used"] is True


# --- T3 tracker --------------------------------------------------------------------------------


def test_unfinished_practice_trades_show_their_own_window_and_plan(db_session, chain):
    trades = [r for r in chain.rows.values() if r.word == "TRADE"]
    assert trades, "the synthetic scores are high enough for practice trades"
    upto = DAYS[3]  # session 4: ALPHA's 5D target (session 3) is done, everything else is still open
    ho.grade_pending(db_session, upto)
    shown = ho.open_trades(db_session, upto)
    assert shown and all(t["day_n"] == 4 for t in shown)
    for t in shown:
        h = t["horizon_days"]
        target, stop = RULES[h]
        assert t["policy_code"] == f"h{h}-policy-v1"
        assert f"of up to {h}:" in t["reason"] and f"+{target * 100:g}% / -{stop * 100:g}%" in t["reason"]
        assert t["target"] == round(100.0 * (1 + target), 2) and t["stop"] == round(100.0 * (1 - stop), 2)
    assert ("ALPHA", 5) not in {(t["symbol"], t["horizon_days"]) for t in shown}  # already finished
    assert {(t["symbol"], t["horizon_days"]) for t in shown} <= {(r.symbol, r.horizon_days) for r in trades}


def test_the_switch_off_shows_and_grades_nothing(db_session, chain, monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_MULTI_HORIZON", False)
    assert ho.open_trades(db_session, DAYS[3]) == []
    assert ho.grade_if_enabled(db_session, AS_OF) is None


# --- traceability -------------------------------------------------------------------------------


def test_every_record_names_its_model_version_and_run_time(db_session, chain):
    from swing_trade_ml.db.models.brain import BrainRun

    run = db_session.get(BrainRun, chain.run_id)
    assert run.as_of == AS_OF and run.live is True and run.status == "done"
    for row in chain.rows.values():
        assert row.run_id == chain.run_id
        assert row.model_id is not None and row.model_name and row.model_version
        assert row.policy_code and row.prediction_id.startswith(f"{chain.run_id}:idea:")


@pytest.mark.xfail(
    strict=True,
    reason="DEFECT (#697 traceability): brain_horizon_decisions has no artifact-hash column and the record's "
    "score_evidence carries the hash only from the evidence file (db/models/brain.py BrainHorizonDecision; "
    "brain/horizon_judge.py:_score_record). A record with no evidence on file cannot name the file that scored it.",
)
def test_every_record_names_its_artifact_hash_even_without_evidence(db_session, monkeypatch, tmp_path):
    got = build(db_session, monkeypatch, tmp_path, evidence=False)
    for (_symbol, h), row in got.rows.items():
        want = hashlib.sha256(got.models[h].name.encode()).hexdigest()
        assert want in json.dumps([row.score_evidence, row.memory, row.reasons], default=str)
