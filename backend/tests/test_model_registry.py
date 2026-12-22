# ruff: noqa: E501 (long test sentences)
"""Model registry, phase 1: strict mapping, honest status and usage, stored-only provenance, deterministic
priorities, owner-only access, a write that touches nothing else, and isolation from the brain and activation."""

from __future__ import annotations

import ast
import builtins
import importlib.util
from pathlib import Path

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import func, select, text

from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.audit import AuditLog
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.db.models.registry import ModelResearchSlot
from swing_trade_ml.db.models.session import User
from swing_trade_ml.db.models.trading import Strategy
from swing_trade_ml.services import model_registry as svc

PKG = Path(svc.__file__).resolve().parents[1]
MIGRATION = (
    Path(__file__).resolve().parents[1] / "alembic" / "versions" / "20261101_1200_model_research_slots.py"
)


def _migration():
    spec = importlib.util.spec_from_file_location("mrs_migration", MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def seed(db):
    for key, horizon, tier, status, priority in _migration().SEED:
        db.add(
            ModelResearchSlot(
                slot_key=key,
                horizon_days=horizon,
                cap_tier=tier,
                research_status=status,
                priority=priority,
                version=1,
            )
        )
    db.flush()


def model(db, name="swing_classifier", version="v1", horizon=5, status="ACTIVE", **kw):
    m = MLModel(
        name=name,
        version=version,
        algorithm="lightgbm",
        status=status,
        prediction_horizon_days=horizon,
        feature_names=kw.pop("feature_names", ["a", "b", "c"]),
        training_symbols=kw.pop("training_symbols", ["X", "Y"]),
        **kw,
    )
    db.add(m)
    db.flush()
    return m


def strategy(db, name, model_name=None, active=True, strategy_type="ml_swing"):
    params = {} if model_name is None else {"model_name": model_name}
    s = Strategy(name=name, strategy_type=strategy_type, params=params, is_active=active)
    db.add(s)
    db.flush()
    return s


def headers(db, role):
    u = User(
        username=f"reg-{role}",
        hashed_password="x",
        is_active=True,
        is_superuser=role == "owner",
        plan="pro",
        role=role,
    )
    db.add(u)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(u.username, {'uid': u.id})}"}


@pytest.fixture()
def reg(db_session):
    seed(db_session)
    return db_session


# --------------------------------------------------------------- 1. strict mapping


@pytest.mark.parametrize(
    ("name", "horizon", "slot"),
    [
        ("swing_classifier", 5, "5d-large"),
        ("swing_classifier_midcap", 5, "5d-midcap"),
        ("swing_classifier_smallcap", 15, "15d-smallcap"),
        ("swing_classifier", 10, "10d-large"),
    ],
)
def test_verified_names_map_to_their_slot(name, horizon, slot):
    assert svc.slot_for(name, horizon) == slot


@pytest.mark.parametrize(
    ("name", "horizon"),
    [
        ("wf_h15_20260101", 15),  # experimental
        ("swing_classifier_barrier", 15),  # looks like large, but not a verified name
        ("swing_classifier_midcap_barrier_cal", 15),
        ("swing_classifier_v2", 5),
        ("Swing_Classifier", 5),
        ("swing_classifier", 7),  # not one of the three horizons
        ("swing_classifier", None),
        (None, 5),
        ("", 5),
    ],
)
def test_unknown_or_experimental_names_stay_unassigned_never_guessed(name, horizon):
    assert svc.slot_for(name, horizon) is None


def test_the_list_puts_experiments_in_a_read_only_unassigned_section(reg):
    a = model(reg, "swing_classifier_midcap", "v2", horizon=5)
    b = model(reg, "wf_h15_20260101", "v1", horizon=15, status="TRAINED")
    out = svc.list_slots(reg)
    assert len(out["slots"]) == 9
    mid5 = next(s for s in out["slots"] if s["slot_key"] == "5d-midcap")
    assert [m["provenance"]["model_id"] for m in mid5["models"]] == [a.id]
    assert [m["provenance"]["model_id"] for m in out["unassigned"]] == [b.id]
    assert all(m["slot"] is None for m in out["unassigned"])


# --------------------------------------------------------------- 2. registry status vs strategy usage


def test_an_active_model_with_no_strategy_is_not_reported_as_used(reg):
    m = model(reg, status="ACTIVE")
    v = svc.model_view(m, svc.active_strategy_usage(reg))
    assert v["registry_status"] == "ACTIVE" and v["active_strategies"] == []
    assert "deployed" not in str(v).lower()  # no merged "Deployed / Not deployed" label


def test_usage_lists_only_active_ml_swing_strategies_naming_the_model(reg):
    m = model(reg, "swing_classifier_midcap", horizon=5)
    strategy(reg, "mid-live", "swing_classifier_midcap")
    strategy(reg, "mid-off", "swing_classifier_midcap", active=False)
    strategy(reg, "other-model", "swing_classifier_smallcap")
    strategy(reg, "sma", "swing_classifier_midcap", strategy_type="sma_crossover")
    v = svc.model_view(m, svc.active_strategy_usage(reg))
    assert [u["strategy"] for u in v["active_strategies"]] == ["mid-live"]


def test_an_older_version_of_the_same_name_is_not_credited_with_the_strategy(reg):
    new = model(reg, version="v2", status="ACTIVE")
    old = model(reg, version="v1", status="ARCHIVED")
    strategy(reg, "large-live", "swing_classifier")
    usage = svc.active_strategy_usage(reg)
    assert [u["strategy"] for u in svc.model_view(new, usage)["active_strategies"]] == ["large-live"]
    assert svc.model_view(old, usage)["active_strategies"] == []


def test_a_strategy_with_no_model_name_uses_the_default_model_like_the_strategy_itself(reg):
    m = model(reg)
    strategy(reg, "default-live", None)
    assert [
        u["strategy"] for u in svc.model_view(m, svc.active_strategy_usage(reg))["active_strategies"]
    ] == ["default-live"]


def test_the_real_question_suffix_is_applied_the_way_the_strategy_applies_it(reg, monkeypatch):
    from swing_trade_ml.core.config import settings

    monkeypatch.setattr(settings, "ML_REAL_QUESTION_SUFFIX", "_barrier_cal")
    base = model(reg, "swing_classifier", horizon=15)
    cal = model(reg, "swing_classifier_barrier_cal", horizon=15)
    strategy(reg, "large-live", "swing_classifier")
    usage = svc.active_strategy_usage(reg)
    assert svc.model_view(base, usage)["active_strategies"] == []
    assert [u["strategy"] for u in svc.model_view(cal, usage)["active_strategies"]] == ["large-live"]


def test_unreadable_strategies_mean_unknown_not_empty(reg):
    v = svc.model_view(model(reg), None)
    assert v["active_strategies"] is None and "Unknown" in v["active_strategies_note"]


# --------------------------------------------------------------- 3. provenance is stored-only


def test_the_model_file_is_never_opened_and_its_fingerprint_is_unknown_unless_stored(
    reg, monkeypatch, tmp_path
):
    f = tmp_path / "m.joblib"
    f.write_bytes(b"x")
    m = model(reg, artifact_path=str(f))

    def boom(*a, **k):
        raise AssertionError("the model file must not be read")

    monkeypatch.setattr(builtins, "open", boom)
    monkeypatch.setattr(Path, "open", boom)
    monkeypatch.setattr(Path, "read_bytes", boom)
    assert svc.provenance(m)["model_file_fingerprint"] == "Unknown"


def test_a_stored_file_fingerprint_is_shown_as_stored(reg):
    m = model(reg, metrics={"artifact_sha256": "ab" * 32, "calibration": {"x": 1}})
    p = svc.provenance(m)
    assert p["model_file_fingerprint"] == "ab" * 32 and p["calibration"] == "Calibrated"


def test_calibration_is_unknown_without_metrics_and_not_recorded_when_absent(reg):
    assert svc.provenance(model(reg, "swing_classifier", "v1", metrics={}))["calibration"] == "Unknown"
    assert (
        svc.provenance(model(reg, "swing_classifier", "v2", metrics={"roc_auc": 0.6}))["calibration"]
        == "No calibration recorded"
    )


def test_input_and_universe_fingerprints_are_deterministic_and_react_to_changes(reg):
    a = svc.provenance(
        model(reg, "swing_classifier", "v1", feature_names=["a", "b"], training_symbols=["Y", "X"])
    )
    b = svc.provenance(
        model(reg, "swing_classifier", "v2", feature_names=["a", "b"], training_symbols=["X", "Y"])
    )
    c = svc.provenance(
        model(reg, "swing_classifier", "v3", feature_names=["b", "a"], training_symbols=["X", "Y", "Z"])
    )
    assert (
        a["inputs_fingerprint"] == b["inputs_fingerprint"]
        and a["training_universe_fingerprint"] == b["training_universe_fingerprint"]
    )
    assert (
        c["inputs_fingerprint"] != a["inputs_fingerprint"]
        and c["training_universe_fingerprint"] != a["training_universe_fingerprint"]
    )


def test_an_empty_model_shows_none_for_what_is_not_stored(reg):
    p = svc.provenance(model(reg, feature_names=[], training_symbols=[]))
    assert (
        p["n_inputs"] is None
        and p["inputs_fingerprint"] is None
        and p["train_end"] is None
        and p["n_samples"] is None
    )


# --------------------------------------------------------------- 3c. history test shown as stored (V2-M03-T02)

HIST = {
    "test_rows": 1200,
    "train_rows": 9000,
    "threshold": 0.6,
    "confident_signal_count": 100,
    "precision_at_threshold": 0.5,
    "embargo_days": 15,
    "asof_cutoff": "2026-06-30T00:00:00+00:00",
    "split": {"test_start": "2026-01-02T00:00:00", "test_end": "2026-06-30T00:00:00", "purged_rows": 7},
    "walk_forward": [
        {
            "fold": 1,
            "skipped": False,
            "n_test": 400,
            "test_start": "a",
            "test_end": "b",
            "metrics": {"roc_auc": 0.55, "precision_at_threshold": 0.4, "confident_signal_count": 50},
        },
        {
            "fold": 2,
            "skipped": False,
            "n_test": 500,
            "metrics": {"roc_auc": 0.65, "precision_at_threshold": 0.6, "confident_signal_count": 40},
        },
        {
            "fold": 3,
            "skipped": False,
            "n_test": 300,
            "metrics": {"roc_auc": 0.60, "precision_at_threshold": 0.0, "confident_signal_count": 0},
        },
        {"fold": 4, "skipped": True, "reason": "test window has only one class", "n_test": 10},
    ],
}


def test_wilson_interval_known_values():
    iv = svc.wilson_interval(0.5, 100)
    assert iv["low"] == pytest.approx(0.4038, abs=1e-3) and iv["high"] == pytest.approx(0.5962, abs=1e-3)
    zero = svc.wilson_interval(0.0, 10)
    assert zero["low"] == 0.0 and zero["high"] == pytest.approx(0.2775, abs=1e-3)
    assert svc.wilson_interval(0.5, 0) is None and svc.wilson_interval(None, 10) is None
    assert svc.wilson_interval(1.5, 10) is None and svc.wilson_interval(0.5, None) is None


def test_a_populated_history_test_is_shown_as_stored(reg):
    m = model(reg, metrics=HIST, accuracy=0.7, precision=0.5, recall=0.4, f1_score=0.44, roc_auc=0.61)
    e = svc.provenance(m)["evaluation"]
    assert (e["n_test"], e["n_train"], e["embargo_days"], e["threshold"]) == (1200, 9000, 15, 0.6)
    assert e["test_start"] == "2026-01-02T00:00:00" and e["asof_cutoff"].startswith("2026-06-30")
    assert e["at_threshold"]["n_signals"] == 100 and e["at_threshold"]["precision"] == 0.5
    assert e["at_threshold"]["interval_95"]["low"] == pytest.approx(0.4038, abs=1e-3)
    assert e["held_out"] == {"accuracy": 0.7, "precision": 0.5, "recall": 0.4, "f1": 0.44, "roc_auc": 0.61}
    wf = e["walk_forward"]
    assert (wf["n_folds"], wf["n_scored"]) == (4, 3)
    assert wf["spread"]["roc_auc"] == {"min": 0.55, "median": 0.60, "max": 0.65}
    assert wf["spread"]["n_test"] == {"min": 300.0, "median": 400.0, "max": 500.0}
    # the fold with no confident calls has no precision (its stored 0.0 is a placeholder) and no range
    assert wf["folds"][2]["precision"] is None and wf["folds"][2]["interval_95"] is None
    assert wf["spread"]["precision"] == {"min": 0.4, "median": 0.5, "max": 0.6}
    assert wf["folds"][3]["scored"] is False and wf["folds"][3]["skipped_reason"].startswith("test window")


def test_a_model_with_no_history_test_data_is_all_none(reg):
    for m in (model(reg, metrics=None), model(reg, "swing_classifier", "v2", metrics={})):
        e = svc.provenance(m)["evaluation"]
        assert e["n_test"] is None and e["test_start"] is None and e["threshold"] is None
        assert e["at_threshold"] == {"precision": None, "n_signals": None, "interval_95": None}
        assert set(e["held_out"].values()) == {None}
        assert e["walk_forward"]["n_folds"] == 0 and e["walk_forward"]["spread"]["roc_auc"] is None


def test_partial_history_keeps_what_is_there_and_no_range_without_counts(reg):
    e = svc.provenance(model(reg, metrics={"precision_at_threshold": 0.7, "test_rows": 50}, roc_auc=0.58))[
        "evaluation"
    ]
    assert e["n_test"] == 50 and e["at_threshold"]["precision"] == 0.7
    assert e["at_threshold"]["interval_95"] is None and e["at_threshold"]["n_signals"] is None
    assert e["held_out"]["roc_auc"] == 0.58 and e["held_out"]["accuracy"] is None
    zero = svc.provenance(
        model(
            reg,
            "swing_classifier",
            "v2",
            metrics={"precision_at_threshold": 0.0, "confident_signal_count": 0},
        )
    )
    assert zero["evaluation"]["at_threshold"] == {"precision": None, "n_signals": 0, "interval_95": None}


def test_history_values_of_the_wrong_type_are_none_never_guessed(reg):
    bad = {
        "test_rows": True,
        "train_rows": "9000",
        "embargo_days": -1,
        "threshold": "0.6",
        "confident_signal_count": 2.5,
        "precision_at_threshold": True,
        "asof_cutoff": 5,
        "split": {"test_start": 3, "test_end": None},
        "walk_forward": [
            "x",
            {"fold": "1", "skipped": False, "n_test": True, "metrics": {"roc_auc": "0.6"}},
            7,
        ],
    }
    e = svc.provenance(model(reg, metrics=bad, roc_auc=None))["evaluation"]
    assert (
        e["n_test"] is None and e["n_train"] is None and e["embargo_days"] is None and e["threshold"] is None
    )
    assert e["asof_cutoff"] is None and e["test_start"] is None
    assert e["at_threshold"] == {"precision": None, "n_signals": None, "interval_95": None}
    f = e["walk_forward"]["folds"]
    assert len(f) == 1 and f[0]["fold"] is None and f[0]["n_test"] is None and f[0]["roc_auc"] is None
    assert (
        svc.provenance(model(reg, "swing_classifier", "v2", metrics={"walk_forward": "nope", "split": []}))[
            "evaluation"
        ]["walk_forward"]["n_folds"]
        == 0
    )


def test_the_history_test_reads_no_file_and_no_holdout_registry(reg, monkeypatch, tmp_path):
    f = tmp_path / "m.joblib"
    f.write_bytes(b"x")

    def boom(*a, **k):
        raise AssertionError("no file may be read")

    monkeypatch.setattr(builtins, "open", boom)
    monkeypatch.setattr(Path, "open", boom)
    monkeypatch.setattr(Path, "read_text", boom)
    monkeypatch.setattr(Path, "read_bytes", boom)
    assert svc.provenance(model(reg, artifact_path=str(f), metrics=HIST))["evaluation"]["n_test"] == 1200


# --------------------------------------------------------------- 3b. model card kept in the row (V2-M03-T04 G1)

ROW_CARD = {
    "card_version": 1,
    "feature_code_sha256": "fc" * 32,
    "git": {"sha": "0123456789abcdef0123456789abcdef01234567", "dirty": False},
    "training": {"seed": 42, "invoked_by": "cli"},
    "libraries": {"python": "3.12.4", "lightgbm": "4.5.0", "scikit-learn": None},
    "artifact_sha256": "ab" * 32,
}


def test_a_card_kept_in_the_row_is_shown_as_stored(reg):
    p = svc.provenance(model(reg, metrics={"card": ROW_CARD}))
    assert p["card"] == {
        "git_sha": "0123456789abcdef0123456789abcdef01234567",
        "git_dirty": False,
        "feature_code_sha256": "fc" * 32,
        "libraries": {"python": "3.12.4", "lightgbm": "4.5.0", "scikit-learn": None},
        "seed": 42,
    }


def test_a_model_with_no_card_anywhere_says_so(reg, tmp_path):
    assert svc.provenance(model(reg, metrics={"roc_auc": 0.6}))["card"] is None
    p = svc.provenance(model(reg, "swing_classifier", "v2", metrics=None))
    assert p["card"] is None and p["card_source"] is None
    assert svc.provenance(model(reg, "swing_classifier", "v3", metrics={"card": "x"}))["card"] is None


# ----------------------------------------------------- 3c. card kept beside the model file (V2-M03-T04 S-B)

SIDE_CARD = {
    "card_version": 1,
    "model": {"name": "swing_classifier", "version": "v1"},
    "feature_code_sha256": "cd" * 32,
    "git": {"sha": "fedcba9876543210fedcba9876543210fedcba98", "dirty": True},
    "training": {"seed": 7},
    "libraries": {"python": "3.12.4", "lightgbm": None},
}


def _models_dir():
    from pathlib import Path

    from swing_trade_ml.core.config import settings

    d = Path(settings.MODEL_ARTIFACT_DIR)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _sidecar(reg, payload=None, raw: bytes | None = None, name="swing_classifier", version="v1", **kw):
    import json as _json

    d = _models_dir()
    f = d / f"{name}_{version}.joblib"
    f.write_bytes(b"not read")
    (d / f"{f.name}.card.json").write_bytes(raw if raw is not None else _json.dumps(SIDE_CARD if payload is None else payload).encode())
    return model(reg, name, version, artifact_path=str(f), **kw)


def test_a_card_in_a_file_beside_the_model_is_shown_with_the_same_fields_as_a_row_card(reg):
    p = svc.provenance(_sidecar(reg))
    assert p["card_source"] == "file"
    assert p["card"] == {
        "git_sha": "fedcba9876543210fedcba9876543210fedcba98",
        "git_dirty": True,
        "feature_code_sha256": "cd" * 32,
        "libraries": {"python": "3.12.4", "lightgbm": None},
        "seed": 7,
    }


def test_a_card_in_the_row_wins_and_the_file_is_not_opened(reg, monkeypatch):
    m = _sidecar(reg, metrics={"card": ROW_CARD})

    def boom(*a, **k):
        raise AssertionError("the file may not be read when the row has a card")

    monkeypatch.setattr(Path, "open", boom)
    p = svc.provenance(m)
    assert p["card_source"] == "row" and p["card"]["seed"] == 42


def test_the_model_file_itself_is_never_opened_for_the_card(reg, monkeypatch):
    m = _sidecar(reg)
    real_open = Path.open
    opened: list[str] = []

    def spy(self, *a, **k):
        opened.append(self.name)
        return real_open(self, *a, **k)

    monkeypatch.setattr(Path, "open", spy)
    svc.provenance(m)
    assert opened == ["swing_classifier_v1.joblib.card.json"]


@pytest.mark.parametrize(
    "raw",
    [
        b"{not json",
        b"[1, 2, 3]",
        b'"just text"',
        b"\xff\xfe\x00",
        b"",
        b" " * (svc.MAX_CARD_BYTES + 1),  # too big, even though it is only blanks
    ],
    ids=["bad-json", "list", "string", "bad-utf8", "empty", "over-the-cap"],  # an id keeps the 64 KB value out of the test name
)
def test_an_invalid_or_oversized_card_file_is_not_recorded_never_an_error(reg, raw):
    p = svc.provenance(_sidecar(reg, raw=raw))
    assert p["card"] is None and p["card_source"] is None


def test_a_card_exactly_at_the_size_cap_is_still_read(reg):
    import json as _json

    body = _json.dumps({**SIDE_CARD, "pad": ""}).encode()
    pad = b" " * (svc.MAX_CARD_BYTES - len(body))
    assert svc.provenance(_sidecar(reg, raw=body + pad))["card_source"] == "file"


def test_a_card_that_names_another_model_is_not_used(reg):
    other = {**SIDE_CARD, "model": {"name": "swing_classifier", "version": "v9"}}
    assert svc.provenance(_sidecar(reg, payload=other))["card"] is None


def test_a_missing_file_or_no_artifact_path_is_not_recorded(reg):
    d = _models_dir()
    (d / "gone.joblib").write_bytes(b"x")  # the model file exists, no card beside it
    assert svc.provenance(model(reg, artifact_path=str(d / "gone.joblib")))["card"] is None
    assert svc.provenance(model(reg, "swing_classifier", "v2", artifact_path=None))["card"] is None
    assert svc.provenance(model(reg, "swing_classifier", "v3", artifact_path=""))["card"] is None


def test_a_path_that_climbs_out_of_the_model_folder_is_not_read(reg, tmp_path, monkeypatch):
    import json as _json

    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "m.joblib").write_bytes(b"x")
    (outside / "m.joblib.card.json").write_text(_json.dumps(SIDE_CARD), encoding="utf-8")
    d = _models_dir()
    paths = (str(outside / "m.joblib"), str(d / ".." / "elsewhere" / "m.joblib"), str(d / ".." / ".." / "x" / ".." / "elsewhere" / "m.joblib"))
    for n, path in enumerate(paths):
        assert svc.provenance(model(reg, "swing_classifier", f"v{n + 1}", artifact_path=path))["card"] is None


def test_a_card_file_that_is_a_symlink_out_of_the_folder_is_not_read(reg, tmp_path):
    import json as _json

    secret = tmp_path / "secret.json"
    secret.write_text(_json.dumps(SIDE_CARD), encoding="utf-8")
    d = _models_dir()
    f = d / "swing_classifier_v1.joblib"
    f.write_bytes(b"x")
    link = d / (f.name + ".card.json")
    try:
        link.symlink_to(secret)
    except OSError:
        pytest.skip("this machine does not allow symlinks")
    assert svc.provenance(model(reg, artifact_path=str(f)))["card"] is None


def test_a_card_file_that_is_a_symlink_inside_the_folder_is_also_refused(reg):
    import json as _json

    d = _models_dir()
    real = d / "real.json"
    real.write_text(_json.dumps(SIDE_CARD), encoding="utf-8")
    f = d / "swing_classifier_v1.joblib"
    f.write_bytes(b"x")
    try:
        (d / (f.name + ".card.json")).symlink_to(real)
    except OSError:
        pytest.skip("this machine does not allow symlinks")
    assert svc.provenance(model(reg, artifact_path=str(f)))["card"] is None


def test_a_card_file_that_is_a_folder_is_not_recorded(reg):
    d = _models_dir()
    f = d / "swing_classifier_v1.joblib"
    f.write_bytes(b"x")
    (d / (f.name + ".card.json")).mkdir()
    assert svc.provenance(model(reg, artifact_path=str(f)))["card"] is None


def test_card_values_of_the_wrong_type_are_none_never_guessed(reg):
    bad = {
        "feature_code_sha256": 7,
        "git": {"sha": 123, "dirty": "yes"},
        "training": {"seed": "42"},
        "libraries": {"python": 3.12, "numpy": "2.1.0"},
    }
    p = svc.provenance(model(reg, metrics={"card": bad}))
    assert p["card"] == {
        "git_sha": None,
        "git_dirty": None,
        "feature_code_sha256": None,
        "libraries": {"numpy": "2.1.0"},
        "seed": None,
    }
    empty = svc.provenance(
        model(reg, "swing_classifier", "v2", metrics={"card": {"git": "x", "training": None}})
    )
    assert empty["card"] == {
        "git_sha": None,
        "git_dirty": None,
        "feature_code_sha256": None,
        "libraries": None,
        "seed": None,
    }


# --------------------------------------------------------------- 5. metrics honesty


def test_missing_metrics_are_none_not_zero_and_replay_blocks_are_never_filled(reg):
    e = svc.evidence(model(reg, roc_auc=None))
    h = e["historical"]
    assert h["held_out_auc"]["value"] is None and h["precision_at_threshold"]["value"] is None
    for k in ("top5_ranking", "net_return_after_costs", "drawdown"):
        assert h[k]["value"] is None and h[k]["note"] == "Not measured"
    assert "top-5" in h["held_out_auc"]["label"].lower() and "not top-5" in h["held_out_auc"]["label"].lower()
    assert e["forward"]["value"] is None


def test_a_stored_auc_is_shown_as_is(reg):
    assert svc.evidence(model(reg, roc_auc=0.61))["historical"]["held_out_auc"]["value"] == 0.61


# --------------------------------------------------------------- 4. priorities: deterministic, versioned


def order(db):
    return [s["slot_key"] for s in svc.list_slots(db)["slots"]]


def test_the_seeded_order_is_the_owners_and_unranked_slots_follow_in_a_fixed_order(reg):
    assert order(reg) == [
        "15d-large", "15d-midcap", "10d-large",
        "15d-smallcap", "10d-midcap", "10d-smallcap", "5d-large", "5d-midcap", "5d-smallcap",
    ]  # fmt: skip
    st = {s["slot_key"]: s["research_status"] for s in svc.list_slots(reg)["slots"]}
    assert st["5d-large"] == st["5d-midcap"] == st["5d-smallcap"] == "researching"
    assert st["15d-large"] == "not_started"


def test_duplicate_priorities_are_allowed_and_ordered_deterministically(reg):
    for key in ("5d-smallcap", "10d-midcap", "15d-smallcap"):
        v = reg.get(ModelResearchSlot, key).version
        svc.update_slot(reg, key, v, svc.Change(priority_set=True, priority=1), None, "owner")
    first = order(reg)
    assert first[:4] == [
        "15d-large",
        "15d-smallcap",
        "10d-midcap",
        "5d-smallcap",
    ]  # all priority 1: longer horizon first
    assert order(reg) == first  # same answer every time


def test_priority_can_be_cleared_and_must_be_in_range(reg):
    v = reg.get(ModelResearchSlot, "15d-large").version
    out = svc.update_slot(reg, "15d-large", v, svc.Change(priority_set=True, priority=None), None, "owner")
    assert out["priority"] is None and out["version"] == v + 1
    for bad in (0, 10, -1):
        with pytest.raises(svc.InvalidChange):
            svc.update_slot(
                reg, "15d-large", out["version"], svc.Change(priority_set=True, priority=bad), None, "owner"
            )


def test_a_stale_update_is_refused_and_the_first_change_survives(reg):
    v = reg.get(ModelResearchSlot, "10d-large").version
    svc.update_slot(reg, "10d-large", v, svc.Change(note_set=True, note="first owner"), None, "a")
    with pytest.raises(svc.VersionConflict) as exc:
        svc.update_slot(reg, "10d-large", v, svc.Change(note_set=True, note="second owner"), None, "b")
    assert exc.value.current["note"] == "first owner" and exc.value.current["version"] == v + 1
    assert reg.get(ModelResearchSlot, "10d-large").note == "first owner"


def test_status_and_note_validation(reg):
    v = reg.get(ModelResearchSlot, "10d-large").version
    with pytest.raises(svc.InvalidChange):
        svc.update_slot(
            reg, "10d-large", v, svc.Change(status="validated"), None, "o"
        )  # not a research label
    with pytest.raises(svc.InvalidChange):
        svc.update_slot(reg, "10d-large", v, svc.Change(note_set=True, note="x" * 2001), None, "o")
    with pytest.raises(svc.InvalidChange):
        svc.update_slot(reg, "10d-large", v, svc.Change(), None, "o")
    with pytest.raises(LookupError):
        svc.update_slot(reg, "99d-nothing", 1, svc.Change(status="paused"), None, "o")
    assert "validated" not in svc.RESEARCH_STATUSES and "active" not in svc.RESEARCH_STATUSES


# --------------------------------------------------------------- 5. the write changes nothing else


def _counts(db):
    out = {}
    for t in (
        "ml_models",
        "strategies",
        "predictions",
        "signals",
        "orders",
        "positions",
        "trades",
        "instruments",
    ):
        out[t] = db.execute(text(f"select count(*) from {t}")).scalar()
    return out


def test_changing_status_priority_and_note_touches_only_the_slot_and_the_audit_log(client, reg, monkeypatch):
    model(reg)
    strategy(reg, "live", "swing_classifier")
    own = headers(reg, "owner")

    import swing_trade_ml.ml.registry as ml_registry

    def boom(*a, **k):
        raise AssertionError("must never be called")

    monkeypatch.setattr(ml_registry, "activate_model", boom)
    before = _counts(reg)
    audits = reg.scalar(select(func.count()).select_from(AuditLog))
    snapshot = (
        reg.execute(select(MLModel.id, MLModel.status)).all(),
        reg.execute(select(Strategy.id, Strategy.is_active)).all(),
    )
    v = reg.get(ModelResearchSlot, "15d-large").version
    r = client.patch(
        "/api/v1/model-registry/slots/15d-large",
        headers=own,
        json={
            "expected_version": v,
            "research_status": "researching",
            "priority": 4,
            "note": "start with large caps",
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["research_status"], body["priority"], body["note"], body["version"]) == (
        "researching",
        4,
        "start with large caps",
        v + 1,
    )
    assert _counts(reg) == before
    assert reg.scalar(select(func.count()).select_from(AuditLog)) == audits + 1
    assert (
        reg.execute(select(MLModel.id, MLModel.status)).all(),
        reg.execute(select(Strategy.id, Strategy.is_active)).all(),
    ) == snapshot
    row = reg.scalars(select(AuditLog).where(AuditLog.action == "model_slot.update")).one()
    assert row.target_id == "15d-large" and row.after["priority"] == 4


def test_changing_the_label_to_researching_does_not_change_what_the_slot_reports_about_models(reg):
    model(reg, "swing_classifier", horizon=15, status="TRAINED")
    before = svc.list_slots(reg)["slots"][0]["models"]
    v = reg.get(ModelResearchSlot, "15d-large").version
    svc.update_slot(reg, "15d-large", v, svc.Change(status="researching"), None, "o")
    assert svc.list_slots(reg)["slots"][0]["models"] == before


# --------------------------------------------------------------- authorization over HTTP


ROUTES = [
    ("get", "/api/v1/model-registry/slots", None),
    ("get", "/api/v1/model-registry/models/1", None),
    ("patch", "/api/v1/model-registry/slots/15d-large", {"expected_version": 1, "priority": 2}),
]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_only_the_owner_gets_in(client, reg, method, path, body):
    call = getattr(client, method)
    kw = {"json": body} if body else {}
    assert call(path, **kw).status_code in (401, 403)
    for role in ("member", "tester"):
        assert call(path, headers=headers(reg, role), **kw).status_code == 403, role
    assert reg.get(ModelResearchSlot, "15d-large").priority == 1  # nothing changed by the refused calls


def test_the_owner_reads_the_slots_and_a_model(client, reg):
    own = headers(reg, "owner")
    m = model(reg)
    out = client.get("/api/v1/model-registry/slots", headers=own).json()
    assert (
        len(out["slots"]) == 9 and out["unassigned"] == [] and "does not mean validated" in out["status_note"]
    )
    one = client.get(f"/api/v1/model-registry/models/{m.id}", headers=own).json()
    assert one["slot"] == "5d-large" and one["registry_status"] == "ACTIVE"
    assert one["provenance"]["card"] is None
    carded = model(reg, "swing_classifier", "v2", metrics={"card": ROW_CARD})
    got = client.get(f"/api/v1/model-registry/models/{carded.id}", headers=own).json()
    assert got["provenance"]["card"]["git_sha"] == ROW_CARD["git"]["sha"]
    hist = model(reg, "swing_classifier", "v3", metrics=HIST)
    ev = client.get(f"/api/v1/model-registry/models/{hist.id}", headers=own).json()["provenance"][
        "evaluation"
    ]
    assert ev["n_test"] == 1200 and ev["at_threshold"]["interval_95"] is not None
    assert one["provenance"]["evaluation"]["n_test"] is None and one["provenance"]["model_id"] == m.id
    assert client.get("/api/v1/model-registry/models/999999", headers=own).status_code == 404


def test_the_patch_rejects_anything_but_the_three_fields_and_a_missing_change(client, reg):
    own = headers(reg, "owner")
    p = "/api/v1/model-registry/slots/15d-large"
    assert client.patch(p, headers=own, json={"expected_version": 1, "model_id": 2}).status_code == 422
    assert (
        client.patch(p, headers=own, json={"expected_version": 1, "deployment_status": "active"}).status_code
        == 422
    )
    assert client.patch(p, headers=own, json={"expected_version": 1}).status_code == 422
    assert (
        client.patch(p, headers=own, json={"priority": 3}).status_code == 422
    )  # must name the version it saw
    assert (
        client.patch(p, headers=own, json={"expected_version": 1, "research_status": "validated"}).status_code
        == 422
    )
    assert (
        client.patch(
            "/api/v1/model-registry/slots/nope", headers=own, json={"expected_version": 1, "priority": 2}
        ).status_code
        == 404
    )


def test_a_conflicting_patch_returns_409_with_the_current_slot(client, reg):
    own = headers(reg, "owner")
    p = "/api/v1/model-registry/slots/15d-large"
    assert client.patch(p, headers=own, json={"expected_version": 1, "priority": 5}).status_code == 200
    r = client.patch(p, headers=own, json={"expected_version": 1, "priority": 6})
    assert r.status_code == 409 and r.json()["detail"]["current"]["priority"] == 5


# --------------------------------------------------------------- isolation


FORBIDDEN_PREFIXES = (
    "swing_trade_ml.brain",
    "swing_trade_ml.ml.train",
    "swing_trade_ml.ml.registry",
    "swing_trade_ml.workers",
    "swing_trade_ml.strategies",
    "swing_trade_ml.services.engine",
    "swing_trade_ml.services.execution",
)


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found |= {f"{node.module}.{a.name}" for a in node.names}
    return found


@pytest.mark.parametrize(
    "rel", ["services/model_registry.py", "api/v1/endpoints/model_registry.py", "db/models/registry.py"]
)
def test_the_registry_imports_no_brain_training_activation_or_trading_code(rel):
    bad = [i for i in _imports(PKG / rel) if i.startswith(FORBIDDEN_PREFIXES)]
    assert bad == [], bad
    src = (PKG / rel).read_text(encoding="utf-8")
    assert "activate_model" not in src and "/activate" not in src


def test_nothing_in_the_brain_ml_strategies_workers_or_trading_imports_the_registry():
    users = []
    for d in ("brain", "ml", "strategies", "workers", "services"):
        for f in (PKG / d).rglob("*.py"):
            if f.name == "model_registry.py":
                continue
            if f.relative_to(PKG).as_posix() == "services/admin_model_overview.py":
                continue  # #385: owner-only admin console reads a model's research role for display (role_of), read only
            if any(
                i.endswith(("model_registry", "db.models.registry", "ModelResearchSlot"))
                or "model_registry" in i
                for i in _imports(f)
            ):
                users.append(f.relative_to(PKG).as_posix())
    assert users == []


def test_the_registry_routes_are_get_and_patch_only_and_the_activate_route_is_untouched(client):
    from swing_trade_ml.api.v1.endpoints import model_registry

    assert {m for r in model_registry.router.routes for m in r.methods} <= {"GET", "PATCH"}
    paths = client.app.openapi()["paths"]
    assert "post" in paths["/api/v1/ml/models/{model_id}/activate"]
    assert not any("activate" in p for p in paths if "model-registry" in p)
    ml_src = (PKG / "api/v1/endpoints/ml.py").read_text(encoding="utf-8")
    assert "model_registry" not in ml_src


# --------------------------------------------------------------- migration safety and rollback


def _run(db_session, fn):
    ctx = MigrationContext.configure(db_session.connection())
    with Operations.context(ctx):
        fn()


def test_the_migration_seeds_nine_slots_creates_a_missing_table_and_is_safe_to_run_twice(db_session):
    mod = _migration()
    db_session.execute(
        text("drop table model_research_slots")
    )  # DDL is transactional on Postgres; rolled back at the end
    _run(db_session, mod.upgrade)
    rows = db_session.execute(
        text(
            "select slot_key, research_status, priority, version from model_research_slots order by slot_key"
        )
    ).all()
    assert len(rows) == 9
    got = {r[0]: (r[1], r[2]) for r in rows}
    assert (
        got["15d-large"] == ("not_started", 1)
        and got["15d-midcap"] == ("not_started", 2)
        and got["10d-large"] == ("not_started", 3)
    )
    assert all(got[k][0] == "researching" for k in ("5d-large", "5d-midcap", "5d-smallcap"))
    db_session.execute(
        text("update model_research_slots set note='keep me', priority=7 where slot_key='15d-large'")
    )
    _run(db_session, mod.upgrade)  # second run: nothing overwritten
    assert db_session.execute(
        text("select note, priority from model_research_slots where slot_key='15d-large'")
    ).one() == ("keep me", 7)
    assert db_session.scalar(text("select count(*) from model_research_slots")) == 9


def test_the_migration_chains_from_the_h05_head_and_the_head_is_single():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    assert _migration().down_revision == "h05l4n3e1a2b"
    cfg = Config(str(MIGRATION.parents[2] / "alembic.ini"))
    cfg.set_main_option("script_location", str(MIGRATION.parents[1]))
    script = ScriptDirectory.from_config(cfg)
    assert len(script.get_heads()) == 1  # a later migration (lane tables) sits on top; the chain stays linear
    assert "mrs5p1a8c3d2" in {r.revision for r in script.walk_revisions()}


def test_the_downgrade_keeps_the_table_and_the_owners_notes(db_session):
    mod = _migration()
    seed(db_session)
    db_session.execute(
        text("update model_research_slots set note='my research note' where slot_key='15d-large'")
    )
    _run(db_session, mod.downgrade)
    assert (
        db_session.scalar(text("select note from model_research_slots where slot_key='15d-large'"))
        == "my research note"
    )


def test_the_migration_touches_no_other_table():
    src = MIGRATION.read_text(encoding="utf-8")
    assert 'create_table(\n            "model_research_slots"' in src
    assert "alter_table" not in src and "drop_table" not in src and "add_column" not in src
    assert not any(w in src.lower() for w in ("insert into ml_models", "update ml_models", "strategies"))


def test_a_non_finite_number_is_not_a_number_here():
    assert svc._num(float("nan")) is None and svc._num(float("inf")) is None and svc._num(True) is None
    assert svc._num(0) == 0.0 and svc._count(3) == 3 and svc._count(True) is None


def test_a_huge_integer_is_not_recorded_rather_than_an_error():
    assert svc._num(10**400) is None


# --------------------------------------------------------------- V2-M03-T02 slice 2: placeholders vs measured values
# ml/train.py:fit_and_score stores AUC 0.5 when the test set has one outcome, precision 0.0 when the model made no
# positive call (zero_division=0) and precision_at_threshold 0.0 when no call was confident. The deciding fields
# (test_positive_rate, confusion_matrix [[tn, fp], [fn, tp]], confident_signal_count) sit in the same metrics JSON.

BOTH = {"test_positive_rate": 0.3, "confusion_matrix": [[60, 10], [20, 10]]}
ONE_NEG = {"test_positive_rate": 0.0, "confusion_matrix": [[90, 10], [0, 0]]}
ONE_POS = {"test_positive_rate": 1.0, "confusion_matrix": [[0, 0], [30, 70]]}
NO_CALLS = {"test_positive_rate": 0.3, "confusion_matrix": [[70, 0], [30, 0]]}


@pytest.mark.parametrize(
    ("value", "metrics", "status"),
    [
        (0.63, BOTH, "measured"),
        (0.5, BOTH, "measured"),  # a real 0.5 on a two-outcome test set stays a result
        (0.63, {}, "measured"),  # legacy row: 0.63 cannot be the 0.5 fallback
        (0.5, ONE_NEG, "placeholder"),
        (0.5, ONE_POS, "placeholder"),
        (0.5, {"confusion_matrix": [[90, 10], [0, 0]]}, "placeholder"),  # only the matrix says one outcome
        (0.5, {"test_positive_rate": 1.0}, "placeholder"),
        (0.5, {}, "ambiguous"),  # legacy row: cannot tell
        (0.5, {"confusion_matrix": [[1, 2]]}, "ambiguous"),  # malformed matrix
        (0.5, {"confusion_matrix": [[1, -2], [3, 4]]}, "ambiguous"),
        (0.5, {"confusion_matrix": [[1.5, 2], [3, 4]]}, "ambiguous"),
        (0.5, {"confusion_matrix": [[0, 0], [0, 0]]}, "ambiguous"),
        (
            0.5,
            {"test_positive_rate": 0.3, "confusion_matrix": [[90, 10], [0, 0]]},
            "ambiguous",
        ),  # fields disagree
        (0.5, {"test_positive_rate": True}, "ambiguous"),  # a bool is not a rate
        (0.5, {"test_positive_rate": float("nan")}, "ambiguous"),
        (0.71, ONE_NEG, "ambiguous"),  # a real AUC cannot come from a one-outcome test set
        (0.71, {"test_positive_rate": 0.3, "confusion_matrix": [[90, 10], [0, 0]]}, "ambiguous"),
    ],
)
def test_auc_check(value, metrics, status):
    assert svc.auc_check(value, metrics)["status"] == status


def test_auc_check_has_no_status_without_a_value():
    assert svc.auc_check(None, ONE_NEG) is None


@pytest.mark.parametrize(
    ("value", "metrics", "status"),
    [
        (0.5, BOTH, "measured"),
        (
            0.0,
            {"confusion_matrix": [[60, 10], [30, 0]]},
            "measured",
        ),  # 10 positive calls, none right: a real zero
        (0.42, {}, "measured"),  # legacy row: not the 0.0 fallback
        (0.0, NO_CALLS, "placeholder"),
        (0.0, {}, "ambiguous"),
        (0.0, {"confusion_matrix": "bad"}, "ambiguous"),
        (0.0, {"confusion_matrix": [[1, 2], [3]]}, "ambiguous"),
        (0.0, {"confusion_matrix": [[True, 0], [3, 0]]}, "ambiguous"),
        (0.6, NO_CALLS, "ambiguous"),  # a non-zero precision with no positive call contradicts itself
    ],
)
def test_precision_check(value, metrics, status):
    assert svc.precision_check(value, metrics)["status"] == status


@pytest.mark.parametrize(
    ("value", "count", "status"),
    [
        (0.6, 40, "measured"),
        (0.0, 12, "measured"),  # confident calls made, none right
        (0.6, None, "measured"),  # legacy row: 0.6 is not the 0.0 fallback
        (0.0, 0, "placeholder"),
        (0.0, None, "ambiguous"),
        (0.0, -1, "ambiguous"),
        (0.0, True, "ambiguous"),
        (0.6, 0, "ambiguous"),
    ],
)
def test_line_precision_check(value, count, status):
    assert svc.line_precision_check(value, count)["status"] == status


def test_every_check_says_why_in_words():
    for c in (
        svc.auc_check(0.5, ONE_NEG),
        svc.auc_check(0.5, {}),
        svc.precision_check(0.0, NO_CALLS),
        svc.precision_check(0.0, {}),
        svc.line_precision_check(0.0, None),
    ):
        assert isinstance(c["reason"], str) and len(c["reason"]) > 20
    assert svc.auc_check(0.63, BOTH)["reason"] is None


def test_a_placeholder_auc_and_precision_are_hidden_with_their_reason(reg):
    m = model(reg, metrics={**ONE_NEG, "confusion_matrix": [[100, 0], [0, 0]]}, roc_auc=0.5, precision=0.0)
    e = svc.provenance(m)["evaluation"]
    assert e["held_out"]["roc_auc"] is None and e["held_out"]["precision"] is None
    assert e["checks"]["held_out_roc_auc"]["status"] == "placeholder"
    assert e["checks"]["held_out_precision"]["status"] == "placeholder"
    h = svc.evidence(m)["historical"]["held_out_auc"]
    assert h["value"] is None and "one outcome" in h["note"]


def test_an_ambiguous_auc_keeps_its_stored_number_with_a_label(reg):
    m = model(reg, metrics={}, roc_auc=0.5, precision=0.0)
    e = svc.provenance(m)["evaluation"]
    assert e["held_out"]["roc_auc"] == 0.5 and e["held_out"]["precision"] == 0.0
    assert e["checks"]["held_out_roc_auc"]["status"] == "ambiguous"
    assert e["checks"]["held_out_precision"]["status"] == "ambiguous"
    h = svc.evidence(m)["historical"]["held_out_auc"]
    assert h["value"] == 0.5 and "does not show whether" in h["note"]


def test_a_real_half_auc_is_shown_as_measured(reg):
    m = model(reg, metrics=BOTH, roc_auc=0.5, precision=0.5)
    e = svc.provenance(m)["evaluation"]
    assert e["held_out"]["roc_auc"] == 0.5 and e["checks"]["held_out_roc_auc"]["status"] == "measured"
    assert "note" not in svc.evidence(m)["historical"]["held_out_auc"]


def test_line_precision_with_no_count_keeps_its_number_labelled_and_has_no_range(reg):
    e = svc.provenance(model(reg, metrics={"precision_at_threshold": 0.0}))["evaluation"]
    assert e["at_threshold"]["precision"] == 0.0 and e["at_threshold"]["interval_95"] is None
    assert e["checks"]["at_threshold_precision"]["status"] == "ambiguous"
    ev = svc.evidence(model(reg, "swing_classifier", "v2", metrics={"precision_at_threshold": 0.0}))
    assert ev["historical"]["precision_at_threshold"]["value"] == 0.0
    assert "does not show whether" in ev["historical"]["precision_at_threshold"]["note"]


def test_window_values_get_checks_and_only_measured_values_enter_the_spreads(reg):
    folds = [
        {"fold": 1, "skipped": False, "n_test": 100,
         "metrics": {**BOTH, "roc_auc": 0.6, "precision_at_threshold": 0.5, "confident_signal_count": 20}},
        {"fold": 2, "skipped": False, "n_test": 100,
         "metrics": {"roc_auc": 0.5, "precision_at_threshold": 0.0}},  # legacy window: both ambiguous
        {"fold": 3, "skipped": False, "n_test": 100,
         "metrics": {**BOTH, "roc_auc": 0.7, "precision_at_threshold": 0.0, "confident_signal_count": 0}},
    ]  # fmt: skip
    wf = svc.provenance(model(reg, metrics={"walk_forward": folds}))["evaluation"]["walk_forward"]
    assert [f["checks"]["roc_auc"]["status"] for f in wf["folds"]] == ["measured", "ambiguous", "measured"]
    assert [f["checks"]["precision"]["status"] for f in wf["folds"]] == [
        "measured",
        "ambiguous",
        "placeholder",
    ]
    assert wf["folds"][1]["roc_auc"] == 0.5 and wf["folds"][1]["precision"] == 0.0  # kept, labelled
    assert wf["folds"][1]["interval_95"] is None
    assert wf["spread"]["roc_auc"] == pytest.approx(
        {
            "min": 0.6,
            "median": 0.65,
            "max": 0.7,
        }
    )  # the ambiguous 0.5 is left out
    assert wf["spread"]["precision"] == {"min": 0.5, "median": 0.5, "max": 0.5}


def test_a_window_auc_uses_the_window_positive_rate_when_its_metrics_lack_one(reg):
    folds = [{"fold": 1, "skipped": False, "n_test": 10, "test_positive_rate": 0.0,
              "metrics": {"roc_auc": 0.5, "precision_at_threshold": 0.0, "confident_signal_count": 0}}]  # fmt: skip
    f = svc.provenance(model(reg, metrics={"walk_forward": folds}))["evaluation"]["walk_forward"]["folds"][0]
    assert f["roc_auc"] is None and f["checks"]["roc_auc"]["status"] == "placeholder"


def test_no_value_means_no_check(reg):
    e = svc.provenance(model(reg, metrics={}))["evaluation"]
    assert e["checks"] == {
        "held_out_roc_auc": None,
        "held_out_precision": None,
        "at_threshold_precision": None,
    }


def test_provenance_lists_input_descriptions(reg):
    """V2-M03-T04 S-C: a plain-English line per stored input; "No description yet" for a name not in the glossary."""
    m = model(reg, feature_names=["rsi_14", "mystery_input"])
    out = svc.provenance(m)["input_descriptions"]
    assert [o["name"] for o in out] == ["rsi_14", "mystery_input"]
    assert out[0]["described"] is True and "14" in out[0]["description"]
    assert out[1] == {"name": "mystery_input", "description": "No description yet", "described": False}
    assert svc.provenance(model(reg, "swing_classifier", "v2", feature_names=[]))["input_descriptions"] == []
