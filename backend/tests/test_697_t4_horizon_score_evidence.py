"""#697 T4: independent score evidence for 5D, 10D and 15D. Synthetic fixtures only; nothing is trained.

A horizon's evidence is looked up by its own rule and never borrowed from another horizon. Statuses:
missing, insufficient, unvalidated, available.
"""

from __future__ import annotations

import json
import random
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from swing_trade_ml.brain import score_evidence as se
from swing_trade_ml.brain.horizons.policy import DEFAULT_POLICIES

HASH = "a" * 64
RULES = {5: (0.02, 0.04), 10: (0.06, 0.035), 15: (0.08, 0.04)}


def rows(windows=8, per=200):
    rng = random.Random(1)
    out = []
    for w in range(windows):
        start = datetime(2026, 1, 1) + timedelta(days=28 * w)
        for i in range(per):
            out.append(
                {
                    "fold": start.date().isoformat(),
                    "end": (start + timedelta(days=27)).date().isoformat(),
                    "day": (start + timedelta(days=i % 20)).date().isoformat(),
                    "p": rng.random(),
                    "hit": int(rng.random() < 0.2),
                }
            )
    return out


def identity(horizon, **changes):
    target, stop = RULES[horizon]
    base = {
        "model_id": 40 + horizon,
        "name": f"m{horizon}",
        "version": "v1",
        "artifact_sha256": HASH,
        "inputs_fingerprint": "f" * 64,
        "label_kind": "barrier",
        "horizon_days": horizon,
        "target_return": target,
        "stop_return": stop,
    }
    return {**base, **changes}


def write(tmp_path, monkeypatch, horizon, measured=None, data=None, name=None):
    measured = {**identity(horizon), "protocol": "synthetic walk-forward"} if measured is None else measured
    built = se.build_horizon(horizon, data if data is not None else rows(), "2026-12-05", measured)
    path = tmp_path / (name or f"h{horizon}.json")
    path.write_text(json.dumps(built), encoding="utf-8")
    monkeypatch.setitem(se.EVIDENCE_FILES, horizon, path)
    return built


@pytest.mark.parametrize("horizon", [5, 10, 15])
def test_each_horizon_is_available_only_from_its_own_matching_evidence(tmp_path, monkeypatch, horizon):
    write(tmp_path, monkeypatch, horizon)
    got = se.horizon_evidence(horizon, identity(horizon))
    assert got["status"] == "available" and got["horizon_days"] == horizon
    trace = got["trace"]
    assert trace["model_id"] == 40 + horizon and trace["version"] == "v1" and trace["artifact_sha256"] == HASH
    assert trace["prediction_definition"] == {
        "label_kind": "barrier",
        "horizon_days": horizon,
        "target_return": RULES[horizon][0],
        "stop_return": RULES[horizon][1],
    }
    assert trace["count"] == 8 * 200 and set(trace["data_range"]) == {"from", "to"}
    assert trace["created_at"] == "2026-12-05" and trace["as_of"] == trace["data_range"]["to"]
    assert trace["count"] >= se.MIN_STOCK_DAYS


def test_a_horizon_never_borrows_another_horizons_evidence(tmp_path, monkeypatch):
    write(tmp_path, monkeypatch, 15)
    monkeypatch.delitem(se.EVIDENCE_FILES, 5, raising=False)
    monkeypatch.delitem(se.EVIDENCE_FILES, 10, raising=False)
    for horizon in (5, 10):
        got = se.horizon_evidence(horizon, identity(horizon))
        assert got["status"] == "missing" and got["trace"] is None
    # a 15D model asked about 5D is not a matching model for 5D: nothing is lent either way
    assert se.horizon_evidence(5, identity(15))["status"] == "missing"
    # and the 15D file cannot be read as 5D evidence even if it were filed under 5
    monkeypatch.setitem(se.EVIDENCE_FILES, 5, se.EVIDENCE_FILES[15])
    assert se.horizon_evidence(5, identity(5))["status"] == "unvalidated"


def test_no_file_no_policy_or_no_model_is_missing(monkeypatch, tmp_path):
    monkeypatch.delitem(se.EVIDENCE_FILES, 5, raising=False)
    assert se.horizon_evidence(5, identity(5))["status"] == "missing"
    assert se.horizon_evidence(5, None)["status"] == "missing"
    assert se.horizon_evidence(7, identity(5))["status"] == "missing"  # no such horizon policy


def test_a_model_without_a_recorded_hash_gets_no_evidence(tmp_path, monkeypatch):
    write(tmp_path, monkeypatch, 5)
    got = se.horizon_evidence(5, identity(5, artifact_sha256=None))
    assert got["status"] == "unvalidated" and "hash" in got["reason"]


def test_evidence_measured_without_a_hash_is_unvalidated(tmp_path, monkeypatch):
    measured = {**identity(10, artifact_sha256=None), "protocol": "synthetic"}
    old = se.build(rows(), "2026-12-05", measured, applies=se.applies_to(10, 0.06, 0.035), rule="r")
    path = tmp_path / "old10.json"
    path.write_text(json.dumps(old), encoding="utf-8")
    monkeypatch.setitem(se.EVIDENCE_FILES, 10, path)
    got = se.horizon_evidence(10, identity(10))
    assert got["status"] == "unvalidated" and got["trace"]["artifact_sha256"] is None


@pytest.mark.parametrize(
    "change",
    [
        {"model_id": 999},
        {"version": "v2"},
        {"artifact_sha256": "b" * 64},
        {"target_return": 0.09},  # same horizon, another prediction definition
        {"label_kind": "return"},
    ],
)
def test_another_model_or_another_prediction_definition_is_unvalidated(tmp_path, monkeypatch, change):
    write(tmp_path, monkeypatch, 5)
    got = se.horizon_evidence(5, identity(5, **change))
    assert got["status"] == "unvalidated" and got["evidence"] is None


def test_too_little_history_is_insufficient(tmp_path, monkeypatch):
    write(tmp_path, monkeypatch, 5, data=rows(windows=2, per=100))
    got = se.horizon_evidence(5, identity(5))
    assert got["status"] == "insufficient" and got["trace"]["count"] == 200
    write(tmp_path, monkeypatch, 10, data=rows(windows=3, per=1000))  # many cases, too few windows
    assert se.horizon_evidence(10, identity(10))["status"] == "insufficient"


def test_the_shipped_15_day_failed_result_is_kept_and_gets_no_availability():
    before = se.EVIDENCE_FILE.read_bytes()
    got = se.horizon_evidence(15, identity(15))
    assert got["status"] == "unvalidated"  # the old file records no model of its own
    assert se.EVIDENCE_FILE.read_bytes() == before and se.load()["version"] == 1


def test_the_builder_refuses_evidence_for_another_definition_or_an_unhashed_model():
    ok = {**identity(5), "protocol": "synthetic"}
    with pytest.raises(ValueError):
        se.build_horizon(5, rows(), "2026-12-05", {**ok, "horizon_days": 10})
    with pytest.raises(ValueError):
        se.build_horizon(5, rows(), "2026-12-05", {**ok, "target_return": 0.03})
    with pytest.raises(ValueError):
        se.build_horizon(5, rows(), "2026-12-05", {**ok, "artifact_sha256": None})
    with pytest.raises(ValueError):
        se.build_horizon(5, rows(), "2026-12-05", {**ok, "protocol": ""})
    with pytest.raises(ValueError):
        se.build_horizon(7, rows(), "2026-12-05", ok)


def test_the_policy_is_the_source_of_the_definition(tmp_path, monkeypatch):
    for horizon, policy in DEFAULT_POLICIES.items():
        write(tmp_path, monkeypatch, horizon)
        applies = json.loads(se.EVIDENCE_FILES[horizon].read_text())["applies_to"]
        assert (applies["horizon_days"], applies["target_return"], applies["stop_return"]) == (
            horizon,
            policy.target_pct,
            policy.stop_pct,
        )


def test_only_an_active_model_can_be_looked_up(tmp_path, monkeypatch):
    model = SimpleNamespace(
        id=45,
        name="m5",
        version="v1",
        status="ACTIVE",
        feature_names=["a", "b"],
        metrics={"artifact_sha256": HASH},
        label_kind="barrier",
        prediction_horizon_days=5,
        target_return_pct=0.02,
        stop_return_pct=0.04,
    )
    write(tmp_path, monkeypatch, 5, measured={**se.model_identity(model), "protocol": "synthetic"})
    assert se.horizon_evidence_for_model(5, model)["status"] == "available"
    model.status = "ARCHIVED"
    assert se.horizon_evidence_for_model(5, model)["status"] == "missing"
    assert se.horizon_evidence_for_model(5, None)["status"] == "missing"
