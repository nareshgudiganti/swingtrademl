# ruff: noqa: E501 (long lines in test code)
"""Feature 9: the owner-only, read-only support bundle (services/support_bundle.py, GET /ops/support-bundle).

What it shows: the deployed commit, service health, the active models, the last backup record and a sanitised error
summary. A check that cannot be read says "unavailable", never "ok". It never carries credentials, tokens, private
account data, raw logs, file paths or infrastructure secrets: a scan below plants canary secrets and file paths and
proves none of them can come out. Fictional data only; no production access."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

import pytest

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import ModelStatus
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.db.models.session import User
from swing_trade_ml.services import support_bundle

URL = "/api/v1/ops/support-bundle"
OWNER = {"X-API-Key": "test-api-key"}
GB = 1024**3
NOW = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)

CANARIES = {
    "GOOGLE_CLIENT_SECRET": "CANARY-google-secret-7f3a",
    "KITE_API_SECRET": "CANARY-kite-secret-55de",
    "KITE_PASSWORD": "CANARY-kite-pass-91bc",
    "KITE_TOTP_SECRET": "CANARY-totp-seed-02aa",
    "TELEGRAM_BOT_TOKEN": "CANARY-telegram-token-8e11",
}
SECRET_WORDS = re.compile(
    r"password|secret|token|api[_-]?key|postgres(ql)?(\+\w+)?://|redis://|bearer ", re.I
)
PATHS = re.compile(r"(/app/|/home/|/data/|/var/|/tmp/|[A-Za-z]:\\|\.joblib|\.json\b|/models?/)")


@pytest.fixture(autouse=True)
def _world(monkeypatch, tmp_path):
    from swing_trade_ml.services import server_health

    monkeypatch.setattr(server_health, "disk_usage_reading", lambda *a, **k: (100 * GB, 40 * GB, 60 * GB))
    for name, value in CANARIES.items():
        monkeypatch.setattr(settings, name, value, raising=False)
    monkeypatch.setattr(settings, "MODEL_BACKUP_DIR", str(tmp_path / "secret-backup-folder"))
    monkeypatch.setenv("GIT_SHA", "a3f9c2d41b7e0000deadbeef1234567890abcdef")


def _model(db, name="swing_classifier", version="v2", *, status=ModelStatus.ACTIVE, role="final", horizon=5):
    m = MLModel(
        name=name,
        version=version,
        algorithm="lightgbm",
        status=status,
        prediction_horizon_days=horizon,
        model_role=role,
        artifact_path=f"/app/data/models/{name}_{version}.joblib",
    )
    db.add(m)
    db.flush()
    return m


def _build(db):
    return support_bundle.build_bundle(db, now=NOW)


# ------------------------------------------------------------------ what it shows


def test_the_deployed_commit_is_a_short_sha_and_nothing_else(db_session):
    assert _build(db_session)["deployed_commit"] == {"status": "ok", "sha": "a3f9c2d41b7e"}


def test_a_missing_or_odd_commit_says_unavailable(db_session, monkeypatch):
    monkeypatch.delenv("GIT_SHA")
    assert _build(db_session)["deployed_commit"] == {"status": "unavailable", "sha": None}
    monkeypatch.setenv("GIT_SHA", "not a sha; drop table users")
    assert _build(db_session)["deployed_commit"]["status"] == "unavailable"


def test_models_list_the_active_registry_rows_without_file_paths(db_session):
    _model(db_session)
    _model(db_session, "old_model", "v1", status=ModelStatus.ARCHIVED)
    out = _build(db_session)["models"]
    assert out["status"] == "ok"
    assert [(m["name"], m["version"], m["role"], m["horizon_days"]) for m in out["active"]] == [
        ("swing_classifier", "v2", "final", 5)
    ]
    assert set(out["active"][0]) == {"id", "name", "version", "role", "horizon_days"}


def test_models_with_none_active_is_attention_not_ok(db_session):
    out = _build(db_session)["models"]
    assert out["status"] == "attention" and out["active"] == []


def test_the_last_backup_record_is_shown_as_counts_and_a_time(db_session, tmp_path):
    from swing_trade_ml.ml.backup import write_run_record

    folder = tmp_path / "secret-backup-folder"
    folder.mkdir()
    write_run_record(
        folder,
        {"copied": 2, "already_present": 5, "cards_copied": 1, "missing": ["a.joblib"]},
        at=NOW - timedelta(days=1),
    )
    b = _build(db_session)["backup"]
    assert b["status"] == "attention" and b["missing_count"] == 1  # only the count shows, never the names
    assert b["files_kept"] == 7 and b["last_run_at"].startswith("2026-12-08")
    assert "a.joblib" not in json.dumps(b)


def test_a_backup_nobody_can_read_is_unavailable_never_ok(db_session):
    assert _build(db_session)["backup"]["status"] == "unavailable"  # the folder does not exist
    settings.MODEL_BACKUP_DIR = None
    assert _build(db_session)["backup"]["status"] == "unavailable"


def test_a_clean_recent_backup_is_ok(db_session, tmp_path):
    from swing_trade_ml.ml.backup import write_run_record

    folder = tmp_path / "secret-backup-folder"
    folder.mkdir()
    write_run_record(folder, {"copied": 0, "already_present": 7, "cards_copied": 0, "missing": []}, at=NOW)
    assert _build(db_session)["backup"]["status"] == "ok"


def test_a_stale_backup_is_attention(db_session, tmp_path):
    from swing_trade_ml.ml.backup import write_run_record

    folder = tmp_path / "secret-backup-folder"
    folder.mkdir()
    write_run_record(
        folder,
        {"copied": 0, "already_present": 7, "cards_copied": 0, "missing": []},
        at=NOW - timedelta(days=30),
    )
    assert _build(db_session)["backup"]["status"] == "attention"


def test_the_error_summary_is_counts_by_kind(db_session, monkeypatch):
    from swing_trade_ml.core import error_watch

    day = NOW.date()
    monkeypatch.setattr(
        error_watch,
        "counts_for",
        lambda days, client=None: {
            d: ({"TimeoutError": 3, "ValueError": 1} if d == day else {}) for d in days
        },
    )
    out = _build(db_session)["errors"]
    assert out["status"] == "attention"
    assert out["by_kind"] == {"TimeoutError": 3, "ValueError": 1} and out["total"] == 4


def test_no_errors_is_ok_and_an_unreadable_count_is_unavailable_never_ok(db_session, monkeypatch):
    from swing_trade_ml.core import error_watch

    monkeypatch.setattr(error_watch, "counts_for", lambda days, client=None: {d: {} for d in days})
    assert _build(db_session)["errors"] == {"status": "ok", "total": 0, "by_kind": {}}

    def boom(days, client=None):
        raise ConnectionError("redis down at redis://secret-host:6379")

    monkeypatch.setattr(error_watch, "counts_for", boom)
    assert _build(db_session)["errors"] == {"status": "unavailable", "total": None, "by_kind": {}}


def test_service_health_reuses_the_ops_digest(db_session, monkeypatch):
    from swing_trade_ml.services import ops_digest

    digest = {
        "all_clear": False,
        "needs_attention": ["The background worker is not running."],
        "scheduler": {
            "worker_alive": False,
            "run_records_available": True,
            "job_count": 3,
            "jobs_needing_a_look": [
                {
                    "id": "job_x",
                    "last_status": "error",
                    "last_error_kind": "TimeoutError",
                    "last_finished_at": "t",
                    "last_missed_at": None,
                    "running_since": None,
                }
            ],
            "jobs": [],
        },
        "data_freshness": {"stale": True, "latest_daily_candle": "2026-12-01", "trading_days_behind": 5},
        "server_disk": {
            "status": "warn",
            "used_pct": 91.0,
            "free_gb": 9.0,
            "total_gb": 100.0,
            "plain": "Server disk 91.0% full (9.0 GB free). Free space before the next deploy.",
        },
    }
    monkeypatch.setattr(ops_digest, "build_digest", lambda db, now=None: digest)
    h = _build(db_session)["service_health"]
    assert h["status"] == "attention" and h["worker_alive"] is False and h["data_stale"] is True
    assert h["jobs_needing_a_look"] == [
        {
            "id": "job_x",
            "last_status": "error",
            "last_error_kind": "TimeoutError",
            "last_note": None,
            "on_time_state": None,
        }
    ]
    assert h["disk"] == {"status": "warn", "used": "85% full or more"}
    assert h["database"] == "ok"
    assert h["needs_attention"] == ["The background worker is not running."]


@pytest.mark.parametrize(
    ("pct", "words"),
    [
        (0, "under 70% full"),
        (69.9, "under 70% full"),
        (70, "70% to 85% full"),
        (84.9, "70% to 85% full"),
        (85, "85% full or more"),
        (None, None),
        ("91", None),
    ],
)
def test_the_disk_is_a_range(pct, words):
    from swing_trade_ml.services import support_bundle

    assert support_bundle.disk_range(pct) == words


def test_no_exact_disk_size_leaves_even_in_a_sentence(db_session, monkeypatch):
    """The digest's own sentence names the exact figures; the shared file must not (owner, 26 Dec 2026)."""
    from swing_trade_ml.services import ops_digest

    disk = ops_digest._classify_disk((100 * GB, 91 * GB, 9 * GB), 85)
    digest = {"all_clear": False, "needs_attention": [disk["plain"]], "server_disk": disk}
    monkeypatch.setattr(ops_digest, "build_digest", lambda db, now=None: digest)
    h = _build(db_session)["service_health"]
    assert h["needs_attention"] == ["The server disk is above its warning level. Free space before the next deploy."]
    assert "91" not in str(h) and "GB" not in str(h)


def test_a_digest_section_that_could_not_be_read_is_unavailable_not_ok(db_session, monkeypatch):
    from swing_trade_ml.services import ops_digest

    digest = {
        "all_clear": False,
        "needs_attention": ["scheduler could not be read (RuntimeError)"],
        "scheduler": {"error": "scheduler could not be read (RuntimeError)"},
        "data_freshness": {"error": "data_freshness could not be read (OperationalError)"},
        "server_disk": {"status": "unknown", "used_pct": None, "free_gb": None, "plain": "unknown"},
    }
    monkeypatch.setattr(ops_digest, "build_digest", lambda db, now=None: digest)
    h = _build(db_session)["service_health"]
    assert h["worker_alive"] is None and h["data_stale"] is None and h["disk"]["status"] == "unavailable"
    assert h["status"] == "attention"  # something is unreadable: never "ok"


def test_a_digest_that_cannot_be_built_is_unavailable(db_session, monkeypatch):
    from swing_trade_ml.services import ops_digest

    def boom(db, now=None):
        raise RuntimeError("digest broke at a secret path")

    monkeypatch.setattr(ops_digest, "build_digest", boom)
    h = _build(db_session)["service_health"]
    assert h["status"] == "unavailable" and h["needs_attention"] == []
    assert "secret path" not in json.dumps(_build(db_session))


def test_a_section_that_fails_does_not_hide_the_rest(db_session, monkeypatch):
    def boom(db):
        raise RuntimeError("broke at a secret path")

    monkeypatch.setattr(support_bundle, "_models_section", boom)
    b = _build(db_session)
    assert b["models"] == {"status": "unavailable", "active": []}
    assert b["deployed_commit"]["status"] == "ok"
    assert "secret path" not in json.dumps(b)


# ------------------------------------------------------------------ what it never contains


def test_no_secret_path_or_private_data_can_come_out(db_session, monkeypatch, tmp_path):
    from swing_trade_ml.core import error_watch
    from swing_trade_ml.ml.backup import write_run_record

    _model(db_session)
    folder = tmp_path / "secret-backup-folder"
    folder.mkdir()
    write_run_record(
        folder,
        {"copied": 1, "already_present": 1, "cards_copied": 1, "missing": ["/app/data/models/leak.joblib"]},
        at=NOW,
    )
    monkeypatch.setattr(
        error_watch, "counts_for", lambda days, client=None: {d: {"TimeoutError": 1} for d in days}
    )
    text = json.dumps(_build(db_session))
    for canary in CANARIES.values():
        assert canary not in text
    assert str(tmp_path) not in text and "secret-backup-folder" not in text
    assert not SECRET_WORDS.search(text), SECRET_WORDS.search(text)
    assert not PATHS.search(text), PATHS.search(text)
    # nothing private to an account: no real-account strategy, no money figures, no per-position data
    for banned in ("real_trading", "realized", "pnl", "quantity", "entry_price", "zerodha", "kite_"):
        assert banned not in text.lower()


# ------------------------------------------------------------------ the route


def test_the_route_serves_the_owner_and_only_the_owner(client, db_session):
    assert client.get(URL, headers=OWNER).status_code == 200
    assert client.get(URL).status_code == 401
    for role in ("member", "tester"):
        u = User(username=f"sb-{role}", hashed_password="x", is_active=True, role=role, plan="pro")
        db_session.add(u)
        db_session.flush()
        token = create_access_token(u.username, {"uid": u.id, "tv": 0})
        assert client.get(URL, headers={"Authorization": f"Bearer {token}"}).status_code == 403


def test_an_ops_service_key_is_not_enough_for_the_support_bundle(client, db_session):
    from swing_trade_ml.services import service_keys

    key = service_keys.create_key(db_session, name="t", scope="read_ops", created_by="o")[1]
    assert client.get(URL, headers={"X-API-Key": key}).status_code == 403


def test_the_route_is_read_only(client):
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client, method)(URL, headers=OWNER).status_code in (404, 405)


def test_the_route_writes_nothing(client, db_session):
    from sqlalchemy import func, select

    from swing_trade_ml.db.base import Base

    def counts():
        return {
            t.name: db_session.execute(select(func.count()).select_from(t)).scalar_one()
            for t in Base.metadata.sorted_tables
        }

    before = counts()
    assert client.get(URL, headers=OWNER).status_code == 200
    assert counts() == before


def test_service_health_carries_the_skipped_note_and_state_of_a_listed_job(db_session, monkeypatch):
    from swing_trade_ml.services import ops_digest

    row = {"id": "backup_models", "last_status": "ok", "last_error_kind": None}
    row |= {
        "last_note": "Skipped: no backup folder is set (MODEL_BACKUP_DIR), so no model was copied.",
        "on_time_state": "on_time",
    }
    digest = {
        "scheduler": {"worker_alive": True, "run_records_available": True, "jobs_needing_a_look": [row]}
    }
    monkeypatch.setattr(ops_digest, "build_digest", lambda db, now=None: digest)
    listed = _build(db_session)["service_health"]["jobs_needing_a_look"]
    assert listed[0]["last_note"].startswith("Skipped: no backup folder is set")
    assert listed[0]["on_time_state"] == "on_time"


def test_service_health_never_carries_a_note_that_is_not_a_known_sentence(db_session, monkeypatch):
    from swing_trade_ml.services import ops_digest

    row = {"id": "x", "last_status": "ok", "last_error_kind": None, "last_note": "Skipped: pw=hunter2 at db"}
    digest = {
        "scheduler": {"worker_alive": True, "run_records_available": True, "jobs_needing_a_look": [row]}
    }
    monkeypatch.setattr(ops_digest, "build_digest", lambda db, now=None: digest)
    listed = _build(db_session)["service_health"]["jobs_needing_a_look"]
    assert "hunter2" not in str(listed)
    assert listed[0]["last_note"] == ops_digest.OTHER_NOTE


@pytest.mark.parametrize(
    "name",
    ["swing_classifier", "swing_classifier_midcap", "swing_classifier_smallcap_barrier_cal"],
)
def test_a_known_model_name_is_shown(db_session, name):
    _model(db_session, name)
    assert [m["name"] for m in _build(db_session)["models"]["active"]] == [name]


@pytest.mark.parametrize(
    "name", ["asha_rao_model", "demo-laptop", "swing_classifier_asha", "Swing Classifier"]
)
def test_any_other_model_name_is_replaced_by_a_neutral_word(db_session, name):
    row = _model(db_session, name)
    (shown,) = _build(db_session)["models"]["active"]
    assert shown["name"] == "Other model" and shown["id"] == row.id
