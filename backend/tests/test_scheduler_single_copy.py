# ruff: noqa: E501 (long explanatory lines)
"""V2-M08-T07 gap G5: exactly one process runs the scheduler, and that is pinned by tests (it was only an environment flag).

Two scheduler copies would run every job twice (two scans, two alerts). The audit found the only guard is
`ENABLE_SCHEDULER` and that nothing tested it. These tests read the compose files as text data and run
`start_scheduler` against a private scheduler. No Docker, no Redis, no database, no production access."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest
import yaml
from apscheduler.schedulers.background import BackgroundScheduler

# the package exposes a `scheduler` object under the same name, so the module is imported by path
scheduler_module = importlib.import_module("swing_trade_ml.workers.scheduler")

ROOT = Path(__file__).resolve().parents[2]
FILES = ("docker-compose.yml", "docker-compose.prod.yml", "docker-compose.staging.yml")


class _ComposeLoader(yaml.SafeLoader):
    """Compose files use merge tags such as `!reset` and `!override`; for these checks they only need to be skipped."""


for _tag in ("!reset", "!override"):
    _ComposeLoader.add_constructor(_tag, lambda loader, node: None)


def _services(name: str) -> dict:
    return (yaml.load((ROOT / name).read_text(encoding="utf-8"), Loader=_ComposeLoader) or {}).get("services", {})


def _flag(service: dict) -> str | None:
    env = service.get("environment") or {}
    if isinstance(env, list):  # "KEY=value" list form
        env = dict(item.split("=", 1) for item in env if "=" in item)
    value = env.get("ENABLE_SCHEDULER")
    return None if value is None else str(value).strip().lower()


def test_the_base_compose_gives_the_scheduler_to_the_worker_and_never_to_the_api():
    services = _services("docker-compose.yml")
    assert _flag(services["worker"]) == "true"
    assert _flag(services["api"]) == "false"


@pytest.mark.parametrize("name", FILES)
def test_no_compose_file_turns_the_scheduler_on_anywhere_but_the_worker(name):
    for svc_name, svc in _services(name).items():
        if svc_name != "worker":
            assert _flag(svc) != "true", f"{name}: {svc_name} would run a second scheduler"


@pytest.mark.parametrize("name", ("docker-compose.prod.yml", "docker-compose.staging.yml"))
def test_an_overlay_never_turns_the_workers_scheduler_off_in_production_by_accident(name):
    flag = _flag(_services(name).get("worker", {}))
    if name == "docker-compose.prod.yml":
        assert flag in (None, "true")  # None = inherited from the base file, which says true
    else:
        assert flag in (None, "false")  # staging deliberately schedules nothing


def _private_scheduler(monkeypatch, enabled: bool) -> BackgroundScheduler:
    fresh = BackgroundScheduler(timezone="UTC")
    real_start = fresh.start
    monkeypatch.setattr(fresh, "start", lambda *a, **k: real_start(paused=True))
    monkeypatch.setattr(scheduler_module.settings, "ENABLE_SCHEDULER", enabled)
    monkeypatch.setattr(scheduler_module.job_runs, "attach", lambda s: None)
    monkeypatch.setattr(scheduler_module, "scheduler", fresh)
    return fresh


def test_with_the_flag_off_the_process_registers_no_job_and_does_not_start(monkeypatch):
    fresh = _private_scheduler(monkeypatch, enabled=False)
    scheduler_module.start_scheduler()
    assert fresh.running is False and fresh.get_jobs() == []


def test_with_the_flag_on_the_process_registers_the_jobs_and_a_second_call_adds_none(monkeypatch):
    fresh = _private_scheduler(monkeypatch, enabled=True)
    scheduler_module.start_scheduler()
    try:
        ids = sorted(j.id for j in fresh.get_jobs())
        assert "heartbeat" in ids and len(ids) == len(set(ids)) and len(ids) > 10
        scheduler_module.start_scheduler()  # already running: returns at once
        assert sorted(j.id for j in fresh.get_jobs()) == ids
    finally:
        fresh.shutdown(wait=False)


def test_the_api_start_up_path_asks_the_flag_before_it_starts_the_scheduler():
    src = (Path(scheduler_module.__file__)).read_text(encoding="utf-8")
    start = src.index("def start_scheduler")
    guard = src.index("if not settings.ENABLE_SCHEDULER", start)
    first_job = src.index("scheduler.add_job", start)
    assert guard < first_job  # the flag is checked before any job is added
