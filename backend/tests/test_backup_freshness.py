"""D27: is the nightly backup running, and is the off-server copy recent? (services/backup_freshness.py)

Fictional files in a temporary folder. Cases: ok, missed run, overdue off-server copy, failed run, no
off-server copy yet, unreadable record; the alert (one per condition per day, a failed send tries again);
and the digest, job and scheduler wiring."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from swing_trade_ml.core.config import settings
from swing_trade_ml.services import backup_freshness as bf
from swing_trade_ml.services import ops_digest

NOW = datetime(2026, 12, 11, 2, 0, tzinfo=UTC)  # 07:30 IST


def _stamp(hours_ago: float) -> str:
    return (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _folder(tmp_path: Path, *, run_hours=3.0, result="ok", offsite="ok", offsite_hours=3.0) -> Path:
    if run_hours is not None:
        (tmp_path / "daily-last.txt").write_text(
            f"{result} {_stamp(run_hours)} local=/root/backups/daily-x/database.sql.gz offsite={offsite}\n",
            encoding="utf-8",
        )
    if offsite_hours is not None:
        (tmp_path / "offsite-last-ok.txt").write_text(_stamp(offsite_hours) + "\n", encoding="utf-8")
    return tmp_path


class FakeRedis:
    def __init__(self):
        self.keys: dict[str, str] = {}

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.keys:
            return None
        self.keys[key] = value
        return True

    def delete(self, key):
        self.keys.pop(key, None)


@pytest.fixture(autouse=True)
def _clean():
    bf.reset_dedupe()
    yield
    bf.reset_dedupe()


# ----------------------------------------------------------------------------------------------- states


def test_a_recent_good_run_with_a_recent_off_server_copy_is_ok(tmp_path):
    r = bf.evaluate(NOW, _folder(tmp_path))
    assert r["status"] == "ok" and r["last_run_hours_ago"] == 3.0 and r["last_offsite_ok_hours_ago"] == 3.0
    assert bf.attention_line(r) is None


def test_a_run_that_did_not_happen_is_missed(tmp_path):
    r = bf.evaluate(NOW, _folder(tmp_path, run_hours=30, offsite_hours=30))
    assert r["status"] == "missed" and "has not run" in r["plain"] and "30 hours" in r["plain"]
    assert bf.attention_line(r) == r["plain"]


def test_the_limit_is_26_hours_and_exactly_at_the_limit_is_still_fine(tmp_path):
    assert settings.BACKUP_OVERDUE_HOURS == 26
    assert bf.evaluate(NOW, _folder(tmp_path, run_hours=26, offsite_hours=26))["status"] == "ok"
    assert bf.evaluate(NOW, _folder(tmp_path, run_hours=26.5, offsite_hours=26.5))["status"] == "missed"


def test_an_overdue_off_server_copy_is_flagged_while_the_server_copy_is_fresh(tmp_path):
    r = bf.evaluate(NOW, _folder(tmp_path, run_hours=3, offsite="failed", offsite_hours=50))
    assert r["status"] == "offsite_overdue" and "off-server" in r["plain"] and "50 hours" in r["plain"]


def test_a_failed_run_is_shown_and_named_failed(tmp_path):
    r = bf.evaluate(NOW, _folder(tmp_path, result="failed", offsite="failed", offsite_hours=3))
    assert r["status"] == "failed" and bf.attention_line(r)


def test_no_off_server_copy_yet_is_local_only_and_not_a_problem(tmp_path):
    r = bf.evaluate(NOW, _folder(tmp_path, offsite="not set up", offsite_hours=None))
    assert r["status"] == "local_only" and bf.attention_line(r) is None


def test_a_missing_or_garbled_record_is_unavailable_never_fine(tmp_path):
    assert bf.evaluate(NOW, tmp_path)["status"] == "unavailable"  # folder set, no record
    (tmp_path / "daily-last.txt").write_text("nonsense\n", encoding="utf-8")
    r = bf.evaluate(NOW, tmp_path)
    assert r["status"] == "unavailable" and bf.attention_line(r)


def test_no_folder_set_means_not_judged(monkeypatch):
    monkeypatch.setattr(settings, "BACKUP_STATUS_DIR", None)
    r = bf.evaluate(NOW)
    assert r["status"] == "not_configured" and bf.attention_line(r) is None


def test_a_record_dated_in_the_future_is_not_called_overdue(tmp_path):
    r = bf.evaluate(NOW, _folder(tmp_path, run_hours=-2, offsite_hours=-2))
    assert r["status"] == "ok" and r["last_run_hours_ago"] == 0.0


# ----------------------------------------------------------------------------------------------- alert


def test_a_missed_run_sends_one_alert_and_a_repeat_the_same_day_sends_none(tmp_path):
    sent: list[str] = []
    redis = FakeRedis()
    result = bf.evaluate(NOW, _folder(tmp_path, run_hours=30, offsite_hours=30))
    first = bf.alert_if_needed(
        NOW, result, send=lambda t: sent.append(t) or True, client_factory=lambda: redis
    )
    again = bf.alert_if_needed(
        NOW, result, send=lambda t: sent.append(t) or True, client_factory=lambda: redis
    )
    assert (first, again) == ("missed", None) and len(sent) == 1
    assert "has not run" in sent[0] and "/root" not in sent[0] and "token" not in sent[0].lower()


def test_the_duplicate_is_suppressed_even_after_a_restart_because_redis_remembers(tmp_path):
    sent: list[str] = []
    redis = FakeRedis()
    result = bf.evaluate(NOW, _folder(tmp_path, run_hours=30, offsite_hours=30))
    bf.alert_if_needed(NOW, result, send=lambda t: sent.append(t) or True, client_factory=lambda: redis)
    bf.reset_dedupe()  # a new process: nothing in memory
    bf.alert_if_needed(NOW, result, send=lambda t: sent.append(t) or True, client_factory=lambda: redis)
    assert len(sent) == 1


def test_the_next_day_may_alert_again(tmp_path):
    sent: list[str] = []
    redis = FakeRedis()
    result = bf.evaluate(NOW, _folder(tmp_path, run_hours=30, offsite_hours=30))
    bf.alert_if_needed(NOW, result, send=lambda t: sent.append(t) or True, client_factory=lambda: redis)
    bf.alert_if_needed(
        NOW + timedelta(days=1), result, send=lambda t: sent.append(t) or True, client_factory=lambda: redis
    )
    assert len(sent) == 2


def test_two_different_conditions_on_one_day_each_get_their_own_alert(tmp_path):
    sent: list[str] = []
    redis = FakeRedis()
    missed = bf.evaluate(NOW, _folder(tmp_path, run_hours=30, offsite_hours=30))
    overdue = bf.evaluate(NOW, _folder(tmp_path, run_hours=3, offsite="failed", offsite_hours=50))
    bf.alert_if_needed(NOW, missed, send=lambda t: sent.append(t) or True, client_factory=lambda: redis)
    bf.alert_if_needed(NOW, overdue, send=lambda t: sent.append(t) or True, client_factory=lambda: redis)
    assert len(sent) == 2


def test_without_redis_this_process_still_sends_only_once(tmp_path):
    def no_redis():
        raise ConnectionError("down")

    sent: list[str] = []
    result = bf.evaluate(NOW, _folder(tmp_path, run_hours=30, offsite_hours=30))
    for _ in range(3):
        bf.alert_if_needed(NOW, result, send=lambda t: sent.append(t) or True, client_factory=no_redis)
    assert len(sent) == 1


def test_a_message_that_was_not_delivered_does_not_use_up_the_days_slot(tmp_path):
    redis = FakeRedis()
    sent: list[str] = []
    result = bf.evaluate(NOW, _folder(tmp_path, run_hours=30, offsite_hours=30))
    assert bf.alert_if_needed(NOW, result, send=lambda t: False, client_factory=lambda: redis) is None
    assert (
        bf.alert_if_needed(NOW, result, send=lambda t: sent.append(t) or True, client_factory=lambda: redis)
        == "missed"
    )
    assert len(sent) == 1


@pytest.mark.parametrize(
    "make",
    [
        lambda p: _folder(p),  # ok
        lambda p: _folder(p, result="failed", offsite="failed"),  # failed: the workflow already messages
        lambda p: _folder(p, offsite="not set up", offsite_hours=None),  # local only
    ],
)
def test_nothing_is_sent_when_ok_failed_or_local_only(tmp_path, make):
    sent: list[str] = []
    result = bf.evaluate(NOW, make(tmp_path))
    assert (
        bf.alert_if_needed(NOW, result, send=lambda t: sent.append(t) or True, client_factory=FakeRedis)
        is None
    )
    assert sent == []


def test_a_send_that_raises_never_raises_out(tmp_path):
    def boom(_t):
        raise RuntimeError("telegram down")

    result = bf.evaluate(NOW, _folder(tmp_path, run_hours=30, offsite_hours=30))
    assert bf.alert_if_needed(NOW, result, send=boom, client_factory=FakeRedis) is None


# ----------------------------------------------------------------------------------- digest, job, scheduler


def test_the_ops_digest_shows_backup_freshness_and_a_missed_run_needs_attention(
    db_session, tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "BACKUP_STATUS_DIR", str(_folder(tmp_path, run_hours=30, offsite_hours=30)))
    digest = ops_digest.build_digest(db_session, NOW)
    assert digest["backup"]["status"] == "missed" and digest["backup"]["limit_hours"] == 26
    assert any("nightly backup has not run" in line for line in digest["needs_attention"])
    assert digest["all_clear"] is False


def test_a_fresh_backup_adds_nothing_to_needs_attention(db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "BACKUP_STATUS_DIR", str(_folder(tmp_path)))
    digest = ops_digest.build_digest(db_session, NOW)
    assert digest["backup"]["status"] == "ok"
    assert not any("backup" in line.lower() for line in digest["needs_attention"])


def test_the_digest_without_a_backup_folder_is_unchanged(db_session, monkeypatch):
    monkeypatch.setattr(settings, "BACKUP_STATUS_DIR", None)
    digest = ops_digest.build_digest(db_session, NOW)
    assert digest["backup"]["status"] == "not_configured"
    assert not any("backup" in line.lower() for line in digest["needs_attention"])


def test_the_job_alerts_once_and_is_a_no_op_without_a_folder(tmp_path, monkeypatch):
    from swing_trade_ml.notifications import notifier
    from swing_trade_ml.workers import jobs

    sent: list[str] = []
    monkeypatch.setattr(notifier, "send_sync", lambda text, *a, **k: sent.append(text) or True)
    monkeypatch.setattr(bf, "_redis_client", FakeRedis)
    monkeypatch.setattr(settings, "BACKUP_STATUS_DIR", None)
    jobs.job_backup_freshness()
    assert sent == []
    folder = _folder(tmp_path, run_hours=300, offsite_hours=300)  # absolute times far in the past: missed now
    monkeypatch.setattr(settings, "BACKUP_STATUS_DIR", str(folder))
    jobs.job_backup_freshness()
    assert len(sent) == 1 and "has not run" in sent[0]


def test_the_job_is_registered_daily_at_0745_ist_with_a_plain_name():
    from swing_trade_ml.workers import job_runs

    source = (
        Path(__file__).resolve().parents[1] / "src" / "swing_trade_ml" / "workers" / "scheduler.py"
    ).read_text(encoding="utf-8")
    block = source.split("jobs.job_backup_freshness", 1)[1].split("replace_existing", 1)[0]
    assert "hour=7, minute=45" in block and "day_of_week" not in block and 'id="backup_freshness"' in block
    assert "backup_freshness" in job_runs.JOB_LABELS


def test_compose_mounts_only_the_status_subfolder_read_only_never_the_dumps():
    compose = (Path(__file__).resolve().parents[2] / "docker-compose.prod.yml").read_text(encoding="utf-8")
    api = compose.split(chr(10) + "  api:", 1)[1].split(chr(10) + "  worker:", 1)[0]
    worker = compose.split(chr(10) + "  worker:", 1)[1].split(chr(10) + "  frontend:", 1)[0]
    for section in (
        api,
        worker,
    ):  # the two services that read it: the digest (api) and the daily job (worker)
        assert "- /root/backups/status:/host-backups:ro" in section
        assert "BACKUP_STATUS_DIR: /host-backups" in section
    assert "/root/backups:" not in compose  # never the whole backup folder (the database dumps)
