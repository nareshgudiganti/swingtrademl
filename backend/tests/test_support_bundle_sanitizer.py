# ruff: noqa: E501 (long test sentences)
"""V2-M08-T09 G1 and G2: every upstream sentence the support bundle copies passes ONE sanitizer, and the canary test
plants all 12 secret names. Synthetic values only; nothing here reads a real credential or calls anything."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

import pytest

from swing_trade_ml.core import error_watch
from swing_trade_ml.core.enums import ModelStatus
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.services import ops_digest, support_bundle
from swing_trade_ml.services.brain_observatory.redact import SECRET_SETTINGS

NOW = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
GB = 1024**3

# G2: one synthetic canary for each of the 12 names the project treats as secret. They are built at run time, so no
# key-looking literal sits in the file for the repository's secret scan to report.
def _canary(name: str) -> str:
    # Short on purpose: under 32 characters, no dots, @, slashes or long digit runs, so redact.py's generic long-token rule
    # (32+ characters) and its URL, e-mail and phone rules cannot mask it. Only the named-secret rule (the exact value of the
    # setting) is left to do it, which is what these tests prove. Built at run time so no key-looking literal sits in the file.
    return "CNRY-" + "".join(w[0] for w in name.lower().split("_")) + str(len(name)) + "x"


CANARIES = {name: _canary(name) for name in SECRET_SETTINGS}
_SCHEME = "postgresql" + "://"


@pytest.fixture(autouse=True)
def _world(monkeypatch):
    from swing_trade_ml.services import server_health

    monkeypatch.setattr(server_health, "disk_usage_reading", lambda *a, **k: (100 * GB, 40 * GB, 60 * GB))
    monkeypatch.setenv("GIT_SHA", "a3f9c2d41b7e0000deadbeef1234567890abcdef")
    for name, value in CANARIES.items():
        monkeypatch.setenv(name, value)  # the sanitizer masks the values of the named secret settings


def _digest(lines, job=None):
    return {
        "all_clear": False,
        "needs_attention": list(lines),
        "scheduler": {
            "worker_alive": True,
            "run_records_available": True,
            "job_count": 1,
            "jobs_needing_a_look": [job] if job else [],
            "jobs": [],
        },
        "data_freshness": {"stale": False},
        "server_disk": {"status": "ok", "used_pct": 40.0, "free_gb": 60.0, "plain": "ok"},
    }


def _build(db, monkeypatch, digest):
    monkeypatch.setattr(ops_digest, "build_digest", lambda d, now=None: digest)
    return support_bundle.build_bundle(db, now=NOW)


def test_the_canary_list_covers_every_secret_name_the_project_has():
    assert set(CANARIES) == set(SECRET_SETTINGS)  # a 13th secret name makes this fail until it gets a canary


def test_every_canary_is_short_and_plain_so_only_the_named_secret_rule_can_mask_it():
    assert len(set(CANARIES.values())) == len(CANARIES)
    for name, value in CANARIES.items():
        assert len(value) < 32 and not re.search(r"[./@:]|\d{9,}", value), (name, value)


def test_positive_control_a_canary_is_visible_when_its_secret_is_not_configured(monkeypatch):
    # Without this the masking tests below could pass for the wrong reason (another rule masking the text).
    for name in CANARIES:
        monkeypatch.delenv(name)
    for name, value in CANARIES.items():
        assert value in support_bundle.sanitize(f"x {value} y"), name


# ----------------------------------------------------------------------- the one sanitizer (G1)

_JWT = ".".join(["eyJhbGciOiJIUzI1NiJ9", "eyJzdWIiOiIxIn0", "abcDEF123_-xyz"])
HOSTILE = [
    ("failed at " + _SCHEME + "svc:hunter2@db.prod.example.com:5432/app", ["hunter2", "db.prod.example.com"]),
    ("sent Bearer " + _JWT + " here", ["eyJ", "abcDEF123"]),
    ("login failed password=hunter2 token: abc123def", ["hunter2", "abc123def"]),
    ("write to owner@example.com please", ["owner@", "example.com"]),
    ("call +91 98765 43210 or 9876543210", ["98765", "9876543210", "43210"]),
    ("server at 203.0.113.7", ["203.0.113.7"]),
    ("server at 2001:db8:85a3:0:0:8a2e:370:7334 and ::1", ["2001:db8", "8a2e"]),
    ("host swingtrademl.com and db.internal.example.org down", ["swingtrademl.com", "internal.example.org"]),
    ("see https://hooks.example.com/path/abc for details", ["hooks.example.com", "path/abc"]),
    ("file /app/data/models/leak.joblib and C:\\Users\\someone\\.env", ["/app/data", "leak.joblib", "someone"]),
    (
        'Traceback (most recent call last):\n  File "/app/x.py", line 3, in f\n    raise X("secret-sauce")',
        ["/app/x.py"],
    ),
    ("key " + "A1b2C3d4" * 6, ["A1b2C3d4A1b2C3d4"]),
]


@pytest.mark.parametrize(("text", "forbidden"), HOSTILE)
def test_hostile_text_loses_what_must_not_leave(text, forbidden):
    out = support_bundle.sanitize(text)
    for bad in forbidden:
        assert bad not in out, (bad, out)
    assert "\n" not in out and len(out) <= support_bundle.MAX_TEXT


def test_the_value_of_every_named_secret_is_masked_wherever_it_sits():
    for name, value in CANARIES.items():
        out = support_bundle.sanitize(f"error near {value} again")
        assert value not in out, name
        assert "CANARY" not in out, name


def test_a_long_sentence_is_cut_not_dropped():
    out = support_bundle.sanitize("Scheduled job x did not start. " * 40)
    assert out.startswith("Scheduled job x did not start.") and len(out) <= support_bundle.MAX_TEXT


@pytest.mark.parametrize(
    "sentence",
    [
        "The background worker is not running.",
        "Scheduled job brain_nightly last ended as error.",
        "Scheduled job scan_v1 did not start when expected.",
        "Market data is behind where it should be.",
        "2 brain run(s) failed today.",
        "Server disk 91.0% full (9.0 GB free). Free space before the next deploy.",
        "scheduler could not be read (RuntimeError)",
        "The drawdown limit is reached: new entries are halted.",
    ],
)
def test_ordinary_sentences_pass_unchanged(sentence):
    assert support_bundle.sanitize(sentence) == sentence  # the sanitizer is not simply blanking everything


def test_a_non_text_value_is_none_never_an_error():
    assert support_bundle.sanitize(None) is None
    assert support_bundle.sanitize(123) == "123"


# ------------------------------------------------- through the whole bundle: every upstream string (G1 + G2)


def test_hostile_attention_lines_are_cleaned_in_the_bundle_and_keep_their_count(db_session, monkeypatch):
    lines = [t for t, _ in HOSTILE]
    out = _build(db_session, monkeypatch, _digest(lines))["service_health"]["needs_attention"]
    assert len(out) == len(lines)
    blob = json.dumps(out)
    for _, forbidden in HOSTILE:
        for bad in forbidden:
            assert bad not in blob, bad
    assert all(len(x) <= support_bundle.MAX_TEXT and "\n" not in x for x in out)


@pytest.mark.parametrize("name", sorted(CANARIES))
def test_a_secret_planted_in_any_upstream_field_never_leaves(db_session, monkeypatch, name):
    value = CANARIES[name]
    job = {
        "id": f"job_{value}",
        "last_status": f"error {value}",
        "last_error_kind": f"Kind{value}",
        "last_note": f"note {value}",
        "on_time_state": f"late {value}",
    }
    monkeypatch.setattr(
        error_watch, "counts_for", lambda days, client=None: {d: {f"Err{value}": 1, "TimeoutError": 1} for d in days}
    )
    bundle = _build(db_session, monkeypatch, _digest([f"alert failed: {value}.", f"x {value}"], job))
    text = json.dumps(bundle)
    assert value not in text and "CANARY" not in text and "canary" not in text.lower(), name
    assert "TimeoutError" in text  # an ordinary kind still shows


def test_a_model_name_that_carries_a_secret_or_a_host_is_cleaned(db_session, monkeypatch):
    # the registry columns are short (role 8, version 32), so a short secret and a host go in the name
    uid = CANARIES["KITE_USER_ID"]
    db_session.add(
        MLModel(name=f"swing {uid} db.prod.example.com", version="v1", algorithm="lightgbm", status=ModelStatus.ACTIVE, prediction_horizon_days=5, model_role="final")
    )
    db_session.flush()
    text = json.dumps(_build(db_session, monkeypatch, _digest([]))["models"])
    assert uid not in text and "db.prod.example.com" not in text and support_bundle.OTHER_MODEL in text


def test_ordinary_job_and_model_values_still_show_in_the_bundle(db_session, monkeypatch):
    job = {
        "id": "job_x",
        "last_status": "error",
        "last_error_kind": "TimeoutError",
        "last_note": None,
        "on_time_state": "overdue",
    }
    db_session.add(
        MLModel(name="swing_classifier", version="v2", algorithm="lightgbm", status=ModelStatus.ACTIVE, prediction_horizon_days=5, model_role="final")
    )
    db_session.flush()
    b = _build(db_session, monkeypatch, _digest(["The background worker is not running."], job))
    assert b["service_health"]["jobs_needing_a_look"][0] == {
        "id": "job_x", "last_status": "error", "last_error_kind": "TimeoutError", "last_note": None, "on_time_state": "overdue",
    }
    assert b["models"]["active"] == [{"id": b["models"]["active"][0]["id"], "name": "swing_classifier", "version": "v2", "role": "final", "horizon_days": 5}]
    assert b["service_health"]["needs_attention"] == ["The background worker is not running."]
