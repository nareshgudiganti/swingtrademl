# ruff: noqa: E501 (long plain-English test text)
"""#768 (target architecture §8 scenario 13): Redis is DOWN for the whole app at once.

Earlier tests break one Redis user at a time with a hand-made stand-in (test_rate_limit, test_admin_jobs,
test_error_watch, test_server_watch). Here every Redis client the app builds fails, because
redis.Redis.from_url itself hands back a client whose every call raises redis.ConnectionError. Then the key
pages are opened: nothing answers 500, rate limits fail open, job records degrade as designed, and the
digest must not report the scheduler as healthy when its records could not be read.
Fictional data only. Tests only: no app code is changed.
"""

from __future__ import annotations

import importlib

import pytest
import redis

from swing_trade_ml.api import rate_limit
from swing_trade_ml.core import error_watch
from swing_trade_ml.core.config import settings
from swing_trade_ml.services import ops_digest, server_watch
from swing_trade_ml.workers import heartbeat, job_runs

worker_scheduler = importlib.import_module(
    "swing_trade_ml.workers.scheduler"
)  # the package attribute is the scheduler object

OWNER = {"X-API-Key": "test-api-key"}


class _DownPipeline:
    def __getattr__(self, name):
        def fail(*a, **k):
            raise redis.exceptions.ConnectionError("Redis is down (test)")

        return fail


class _DownRedis:
    """Every command fails as if the Redis server were unreachable."""

    def __init__(self) -> None:
        self.calls = 0

    def pipeline(self, *a, **k):
        self.calls += 1
        return _DownPipeline()

    def __getattr__(self, name):
        def fail(*a, **k):
            self.calls += 1
            raise redis.exceptions.ConnectionError("Redis is down (test)")

        return fail


@pytest.fixture()
def redis_down(monkeypatch):
    built: list[_DownRedis] = []

    def from_url(cls, *a, **k):
        client = _DownRedis()
        built.append(client)
        return client

    monkeypatch.setattr(redis.Redis, "from_url", classmethod(from_url))
    # Clients already cached in the process are dropped, so they are rebuilt (down) on first use.
    rate_limit.set_redis_client(None)
    monkeypatch.setattr(error_watch, "_counter", error_watch._Counter())
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    yield built
    rate_limit.set_redis_client(None)


# ------------------------------------------------------------------ the key pages answer

KEY_PAGES = (
    "/api/v1/status",
    "/api/v1/ops/digest",
    "/api/v1/brain/runs/latest?kind=nightly",  # what the Today screen reads first
    "/api/v1/brain/health",
    "/api/v1/admin/jobs",
    "/api/v1/admin/server-health",
    "/api/v1/admin/alert-health",
)


@pytest.mark.parametrize("path", KEY_PAGES)
def test_with_redis_down_the_key_pages_answer_without_a_server_error(client, redis_down, path):
    r = client.get(path, headers=OWNER)
    assert r.status_code < 500, f"{path} answered {r.status_code} with Redis down"


def test_the_redis_down_switch_really_reaches_the_app(client, redis_down):
    """A control: the pages above did try Redis and got the failure (a no-op stand-in would prove nothing)."""
    client.get("/api/v1/admin/jobs", headers=OWNER)
    client.get("/api/v1/admin/server-health", headers=OWNER)
    assert redis_down and sum(c.calls for c in redis_down) >= 2


# ------------------------------------------------------------------ rate limits, job records, caches


def test_rate_limits_fail_open_and_rest_redis_after_one_failure(client, redis_down, monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_PUBLIC_PER_MINUTE", 1)
    codes = [client.get("/api/v1/auth/options").status_code for _ in range(5)]
    assert codes == [200] * 5  # a limit of 1 a minute would refuse 4 of these if Redis were counting
    assert (
        sum(c.calls for c in redis_down) == 1
    )  # one failed try, then Redis is left alone (no timeout per request)


def test_a_once_only_claim_says_unknown_so_the_caller_falls_back(redis_down):
    assert rate_limit.claim_once("notice:test-768", 60) is None


def test_job_records_read_as_unavailable_and_the_jobs_page_says_so(client, redis_down):
    runs, available = job_runs.read_runs()
    assert runs == {} and available is False
    body = client.get("/api/v1/admin/jobs", headers=OWNER).json()
    assert body.get("runs_available") is False


def test_server_health_samples_and_the_error_counter_degrade_quietly(redis_down):
    assert server_watch.read_samples(10) == []
    assert error_watch._counter.record("job_failed") is False


# ------------------------------------------------------------------ the digest must not look healthy


@pytest.fixture()
def worker_with_jobs(monkeypatch):
    """The worker is alive and has jobs registered: only the run records (in Redis) are missing."""
    monkeypatch.setattr(heartbeat, "is_alive", lambda: True)
    monkeypatch.setattr(
        worker_scheduler, "list_jobs", lambda: [{"id": "daily_ingest"}, {"id": "brain_nightly"}]
    )


def test_the_digest_records_that_job_runs_could_not_be_read(db_session, redis_down, worker_with_jobs):
    jobs = ops_digest.build_digest(db_session)["scheduler"]
    assert "error" not in jobs
    assert jobs["run_records_available"] is False and jobs["job_count"] == 2


@pytest.mark.xfail(
    strict=True,
    reason="DEFECT (#768): with Redis down the digest's needs_attention never says the job run records could not be read; "
    "a missing status counts as OK (services/ops_digest.py:39 OK_JOB_STATUSES includes None; _jobs_section line 244; "
    "build_digest lines 352-358), so the scheduler reads as healthy",
)
def test_the_digest_says_in_plain_words_that_job_runs_could_not_be_read(
    db_session, redis_down, worker_with_jobs
):
    digest = ops_digest.build_digest(db_session)
    lines = " ".join(digest["needs_attention"]).lower()
    assert "job" in lines and ("record" in lines or "redis" in lines), digest["needs_attention"]
