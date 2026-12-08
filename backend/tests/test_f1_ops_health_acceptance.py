"""F1 "Operations health alerting" acceptance (QA). Scenario coverage on the merged branch.

Scenario IDs (A1-A10 disk in the ops digest, B1-B6 required off-server backup, D1-D2 deploy smoke list)
are in each test name. Fictional disk numbers only; the real disk is never read (A9).
Most scenarios already have a developer test; this file adds only what was missing.
"""

from __future__ import annotations

import inspect
import json
import math
import re
import shutil
from pathlib import Path

import pytest

from swing_trade_ml.services import ops_digest, server_health

URL = "/api/v1/ops/digest"
LEGACY = {"X-API-Key": "test-api-key"}
GB = 1024**3
REPO = Path(__file__).resolve().parents[2]


def _disk(monkeypatch, total, used, free=None):
    free = (total - used) if free is None else free
    monkeypatch.setattr(server_health, "disk_usage_reading", lambda *a, **k: (total, used, free))


@pytest.fixture(autouse=True)
def _pin_disk(monkeypatch):
    _disk(monkeypatch, 100 * GB, 42 * GB)


def _digest(client):
    return client.get(URL, headers=LEGACY).json()


# ---------------------------------------------------------------- A2 boundary 84.9 / 85.0 / 85.1 ----


@pytest.mark.parametrize("used_tenths,status", [(849, "ok"), (850, "warn"), (851, "warn")])
def test_a2_boundary_around_85_percent(client, monkeypatch, used_tenths, status):
    _disk(monkeypatch, 1000 * GB, used_tenths * GB)  # 1000 GB disk: 849 GB = 84.9%
    assert _digest(client)["server_disk"]["status"] == status


# ---------------------------------------------------------------- A5 NaN and other unknowns ----

# DEFECT (found by this test, reported to the feature manager, not fixed here): ops_digest._classify_disk
# lets NaN / infinite numbers through its checks (every comparison with NaN is False), so the digest says
# status "ok" with null numbers. A reading that makes no sense must be "unknown". strict=True: when the
# developer fixes it, these start passing and the marker must be removed.
DEFECT_NAN = pytest.mark.xfail(strict=True, reason="_classify_disk accepts NaN/inf readings as ok")


@pytest.mark.parametrize(
    "reading",
    [
        pytest.param((100 * GB, math.nan, 0), marks=DEFECT_NAN, id="used-nan"),
        pytest.param((math.nan, 10, 0), marks=DEFECT_NAN, id="total-nan"),
        pytest.param((100 * GB, 10, math.nan), marks=DEFECT_NAN, id="free-nan"),
        pytest.param((math.inf, 10, 0), marks=DEFECT_NAN, id="total-inf"),
        pytest.param((100 * GB, math.inf, 0), id="used-inf"),
    ],
)
def test_a5_nan_and_infinite_readings_are_unknown_never_ok(client, monkeypatch, reading):
    monkeypatch.setattr(server_health, "disk_usage_reading", lambda *a, **k: reading)
    body = _digest(client)
    assert body["server_disk"]["status"] == "unknown", body["server_disk"]
    assert body["all_clear"] is False


# ---------------------------------------------------------------- A6 nothing leaks ----


def test_a6_digest_has_no_paths_error_text_or_secret_shapes(client, monkeypatch):
    def boom(*a, **k):
        raise OSError("[Errno 13] /var/lib/docker/volumes/model_data denied token=abc123")

    monkeypatch.setattr(server_health, "disk_usage_reading", boom)
    text = json.dumps(_digest(client))
    for needle in ("/var/lib", "model_data", "Errno", "denied", "token=", "abc123", "OSError"):
        assert needle not in text, needle


def test_a6_ok_and_warn_sections_carry_only_numbers_and_plain_words(client, monkeypatch):
    _disk(monkeypatch, 100 * GB, 95 * GB)
    section = _digest(client)["server_disk"]
    assert set(section) == {"status", "used_pct", "free_gb", "total_gb", "warn_at_pct", "plain"}
    assert "/" not in section["plain"]


# ---------------------------------------------------------------- A7 other sections unaffected ----


def test_a7_other_sections_are_identical_whatever_the_disk_says(client, monkeypatch):
    _disk(monkeypatch, 100 * GB, 10 * GB)
    healthy = _digest(client)
    _disk(monkeypatch, 100 * GB, 99 * GB)
    full = _digest(client)
    for key in ("brain", "scheduler", "data_freshness", "risk", "telegram", "v1_scan"):
        if key in healthy:
            assert healthy[key] == full[key], key
    assert set(healthy) == set(full)
    # Only the disk sentence is added to needs_attention.
    extra = [x for x in full["needs_attention"] if x not in healthy["needs_attention"]]
    assert len(extra) == 1 and "Server disk" in extra[0]


# ---------------------------------------------------------------- A8 check_disk unchanged ----


@pytest.mark.parametrize(
    "used,level,ok",
    [(80, "ok", True), (81, "warn", False), (90, "warn", False), (91, "fail", False)],
)
def test_a8_check_disk_keeps_its_80_and_90_levels_and_wording(monkeypatch, used, level, ok):
    monkeypatch.undo()  # drop the digest pin: check_disk gets its own usage below
    c = server_health.check_disk(usage=(100 * GB, used * GB, (100 - used) * GB), path="/")
    assert (c["name"], c["level"], c["ok"]) == ("Server disk", level, ok)
    assert c["detail"].startswith(f"{used}% used ({100 - used}.0 GB free of 100.0 GB).")


def test_a8_check_disk_ignores_the_digest_threshold(monkeypatch):
    from swing_trade_ml.core.config import settings

    monkeypatch.undo()
    monkeypatch.setattr(settings, "OPS_DISK_WARN_PCT", 50)
    c = server_health.check_disk(usage=(100 * GB, 70 * GB, 30 * GB), path="/")
    assert c["level"] == "ok"


# ---------------------------------------------------------------- A9 deterministic ----


def test_a9_digest_does_not_touch_the_real_disk(client, monkeypatch):
    def forbidden(*a, **k):
        raise AssertionError("real disk read")

    monkeypatch.setattr(shutil, "disk_usage", forbidden)
    assert _digest(client)["server_disk"]["status"] == "ok"


def test_a9_a_failing_real_disk_cannot_break_the_pinned_tests(client, monkeypatch):
    monkeypatch.undo()  # drop the pin: now the REAL reader runs, and we make it fail
    monkeypatch.setattr(shutil, "disk_usage", lambda *a, **k: (_ for _ in ()).throw(OSError("full")))
    body = _digest(client)
    assert body["server_disk"]["status"] == "unknown" and body["all_clear"] is False


# ---------------------------------------------------------------- A10 read-only ----


def test_a10_disk_section_takes_no_db_and_digest_sends_nothing(client, monkeypatch):
    assert list(inspect.signature(ops_digest._disk_section).parameters) == []
    import httpx

    sent = []
    monkeypatch.setattr(httpx.Client, "post", lambda *a, **k: sent.append(1))
    monkeypatch.setattr(httpx.AsyncClient, "post", lambda *a, **k: sent.append(1))
    _disk(monkeypatch, 100 * GB, 99 * GB)
    assert _digest(client)["server_disk"]["status"] == "warn"
    assert sent == []


def test_a10_digest_get_only_no_write_methods(client):
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client, method)(URL, headers=LEGACY).status_code in (404, 405)


# ---------------------------------------------------------------- B6 no secret echoed ----


def test_b6_backup_output_never_contains_the_passphrase(tmp_path):
    from test_daily_backup_script import BASH, run_backup

    if BASH is None or shutil.which("gzip") is None:
        pytest.skip("needs bash and gzip")
    for kwargs in (
        {"offsite": True, "extra_env": {"OFFSITE_BACKUP_REQUIRED": "1"}},
        {"offsite": True, "fail": "copy", "extra_env": {"OFFSITE_BACKUP_REQUIRED": "1"}},
    ):
        d = tmp_path / ("a" if "fail" not in kwargs else "b")
        d.mkdir()
        done, record, _ = run_backup(d, release_folder=False, **kwargs)
        assert "drill-passphrase" not in done.stdout + done.stderr + (record or "")
    d = tmp_path / "c"
    d.mkdir()
    done, record, _ = run_backup(d, release_folder=False, extra_env={"OFFSITE_BACKUP_REQUIRED": "yes"})
    assert done.returncode != 0 and "drill-passphrase" not in done.stdout + done.stderr


# ---------------------------------------------------------------- D1 / D2 deploy smoke list ----


def _smoke_section() -> str:
    text = (REPO / "docs" / "DEPLOY.md").read_text(encoding="utf-8")
    start = text.index("## Post-deploy smoke list")
    end = text.index("\n## ", start + 5)
    return text[start:end]


def test_d1_exactly_eight_checks_all_read_only_no_secrets():
    sec = _smoke_section()
    items = re.findall(r"^(\d+)\. \*\*", sec, flags=re.M)
    assert items == [str(i) for i in range(1, 9)]
    assert "Nothing here changes anything" in sec
    # Only GET endpoints are named; no write verbs or secret material.
    bad_words = ("POST ", "PUT ", "PATCH ", "DELETE ", "-X ", "--data", "Bearer ", "X-API-Key:")
    for bad in bad_words:
        assert bad not in sec, bad
    assert not re.search(r"[A-Za-z0-9_\-]{32,}", sec), "long token-like string"
    assert not re.search(r"(api[_-]?key|secret|password|token)\s*[=:]\s*\S{6,}", sec, flags=re.I)


def test_d2_names_in_the_doc_match_the_code():
    from swing_trade_ml.core.config import Settings
    from swing_trade_ml.services import horizon_research_nightly, paper_forward_job, scan_rank_writer

    sec = _smoke_section()
    assert "OPS_DISK_WARN_PCT" in Settings.model_fields and "`OPS_DISK_WARN_PCT`" in sec
    assert "BRAIN_MULTI_HORIZON" in Settings.model_fields and "BRAIN_MULTI_HORIZON" in sec
    # Job ids named in the doc are the real ones.
    assert paper_forward_job.JOB_ID == "paper_forward_daily" and "paper_forward_daily" in sec
    assert scan_rank_writer.JOB_ID == "scan_rank_final" and "scan_rank_final" in sec
    src = inspect.getsource(horizon_research_nightly)
    assert 'f"horizon{horizon}_nightly"' in src
    for h in (10, 15):
        assert f"horizon{h}_nightly" in sec
    # Digest field names the doc relies on exist in the code.
    code = inspect.getsource(ops_digest)
    fields = ("worker_alive", "jobs_needing_a_look", "latest_daily_candle", "expected_latest_candle")
    for field in (*fields, "all_clear", "server_disk"):
        assert field in code and field in sec, field
    assert "needs_attention" in code and "needs_attention" in sec
    # Endpoints the doc names exist.
    from swing_trade_ml.main import app

    paths = set(app.openapi()["paths"])
    for p in ("/status", "/ready", "/health", "/ops/digest", "/brain/modules"):
        assert f"/api/v1{p}" in paths, p
