"""The read-only ops digest: content, key auth, writes refused, and the seal (Docker Postgres)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.session import User
from swing_trade_ml.services import ops_digest, service_keys, trial_seal

URL = "/api/v1/ops/digest"
GB = 1024**3
LEGACY = {"X-API-Key": "test-api-key"}


@pytest.fixture(autouse=True)
def _healthy_disk(monkeypatch):
    """Pin a fictional healthy disk so no test depends on the machine running it."""
    _disk(monkeypatch, 100 * GB, 42 * GB)


def _disk(monkeypatch, total, used, free=None):
    from swing_trade_ml.services import server_health

    free = total - used if free is None else free
    monkeypatch.setattr(server_health, "disk_usage_reading", lambda *a, **k: (total, used, free))


def _key(db, scope):
    return {"X-API-Key": service_keys.create_key(db, name="t", scope=scope, created_by="o")[1]}


def _person(db, name, role):
    u = User(username=name, hashed_password="x", is_active=True, role=role)
    db.add(u)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(u.username, {'uid': u.id})}"}


def _run_with_ideas(db):
    now = datetime.now(UTC)
    run = BrainRun(
        id="ops-test-run",
        kind="nightly",
        as_of=now,
        book="paper",
        live=True,
        started_at=now,
        finished_at=now,
        status="done",
        banner_mode="NORMAL",
        banner_headline="All clear",
    )
    db.add(run)
    db.flush()
    for sym, word, conf in (("AAA", "TRADE", 0.8), ("BBB", "WATCH", 0.5), ("CCC", "AVOID", 0.1)):
        db.add(
            BrainDecision(
                run_id=run.id,
                symbol=sym,
                kind="idea",
                word=word,
                confidence=conf,
                reasons=["because"],
                outcome="WIN",
                outcome_return=0.08,
                max_up=0.1,
                max_down=-0.01,
            )
        )
    db.flush()


# ---- key auth ---------------------------------------------------------------------------


def test_no_credentials_is_401(client):
    assert client.get(URL).status_code == 401


def test_wrong_key_is_refused(client):
    assert client.get(URL, headers={"X-API-Key": "stk_wrong"}).status_code == 401
    assert client.get(URL, headers={"X-API-Key": "nope"}).status_code == 401


def test_unset_key_fails_closed_with_no_keys_in_the_database(client):
    # No ops key exists, so no stk_ value can open it.
    assert client.get(URL, headers={"X-API-Key": "stk_" + "a" * 43}).status_code == 401


@pytest.mark.parametrize("scope", ["read_ops", "read_all"])
def test_ops_capable_keys_read_the_digest(client, db_session, scope):
    r = client.get(URL, headers=_key(db_session, scope))
    assert r.status_code == 200
    body = r.json()
    for k in (
        "needs_attention",
        "brain",
        "v1_scan",
        "trading_paper",
        "scheduler",
        "data_freshness",
        "risk",
        "market",
    ):
        assert k in body


def test_read_status_key_cannot_read_the_digest(client, db_session):
    assert client.get(URL, headers=_key(db_session, "read_status")).status_code == 403


def test_read_ops_key_can_call_only_ops(client, db_session):
    h = _key(db_session, "read_ops")
    for path in ("/status", "/portfolio/positions", "/brain/stage", "/risk/limits", "/admin/service-keys"):
        assert client.get("/api/v1" + path, headers=h).status_code == 403, path


def test_read_ops_key_rejected_for_every_write_method(client, db_session):
    h = _key(db_session, "read_ops")
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert client.request(method, URL, headers=h, json={}).status_code in (403, 405)
        assert client.request(method, "/api/v1/orders", headers=h, json={}).status_code in (403, 405)
    assert client.post("/api/v1/ops/digest", headers=_key(db_session, "read_all"), json={}).status_code in (
        403,
        405,
    )


def test_owner_login_and_shared_key_can_read(client, db_session):
    assert client.get(URL, headers=LEGACY).status_code == 200
    assert client.get(URL, headers=_person(db_session, "ops-owner", "owner")).status_code == 200


@pytest.mark.parametrize("role", ["member", "tester"])
def test_members_and_testers_cannot_read(client, db_session, role):
    assert client.get(URL, headers=_person(db_session, f"ops-{role}", role)).status_code == 403


def test_revoked_ops_key_stops_working(client, db_session):
    row, raw = service_keys.create_key(db_session, name="t", scope="read_ops", created_by="o")
    assert client.get(URL, headers={"X-API-Key": raw}).status_code == 200
    service_keys.revoke(db_session, row.id)
    assert client.get(URL, headers={"X-API-Key": raw}).status_code == 401


def test_scope_policy_is_get_only_and_ops_only():
    assert service_keys.scope_allows("read_ops", "GET", "/ops/digest")
    assert not service_keys.scope_allows("read_ops", "GET", "/opsx")
    assert not service_keys.scope_allows("read_ops", "POST", "/ops/digest")
    assert not service_keys.scope_allows("read_ops", "GET", "/status")


# ---- content and seal -------------------------------------------------------------------


def test_digest_counts_ideas_by_word_and_shows_banner(client, db_session):
    _run_with_ideas(db_session)
    body = client.get(URL, headers=LEGACY).json()
    run = body["brain"]["latest_run"]
    assert run["id"] == "ops-test-run"
    assert run["ideas_by_word"] == {"TRADE": 1, "WATCH": 1, "WAIT": 0, "AVOID": 1}
    assert run["market_banner"]["mode"] == "NORMAL"
    assert run["top_ideas"][0]["symbol"] == "AAA"


@pytest.mark.parametrize("sealed", [False, True])
def test_digest_never_contains_outcomes_or_profit(client, db_session, monkeypatch, sealed):
    monkeypatch.setattr(trial_seal, "SEALED", sealed)
    _run_with_ideas(db_session)
    r = client.get(URL, headers=LEGACY)
    assert r.json()["trial_seal"]["active"] is sealed
    text = json.dumps({k: v for k, v in r.json().items() if k != "trial_seal"}).lower()
    for banned in (
        "outcome",
        "return",
        "pnl",
        "profit",
        "win_rate",
        "hit_rate",
        "max_up",
        "max_down",
        "net_pnl",
    ):
        assert banned not in text, banned


def test_a_broken_section_does_not_hide_the_others(client, db_session, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(ops_digest, "_v1_scan_section", boom)
    body = client.get(URL, headers=LEGACY).json()
    assert "error" in body["v1_scan"] and "secret detail" not in json.dumps(body)
    assert "drawdown_pct" in body["risk"]


def test_digest_never_lists_a_research_brain_signal_as_a_buy(client, db_session):
    """#697: the scan section lists buys; a Brain research experiment is not one. v1 buys stay."""
    from brain_m18_fixtures import brain_strategy, instrument, signal, v1_strategy

    day = datetime.now(UTC).astimezone(ops_digest.IST).date()
    brain, v1 = brain_strategy(db_session), v1_strategy(db_session)
    brain.owner_private = v1.owner_private = False  # the digest never describes private books
    research = signal(db_session, brain, instrument(db_session, "OPSRES", 918801), day)
    research.features = {"brain_decision_id": 10**9}  # no such decision: stays research
    signal(db_session, v1, instrument(db_session, "OPSVONE", 918802), day)
    db_session.flush()
    section = ops_digest._v1_scan_section(db_session, day)
    symbols = {r["symbol"] for r in section["top_buy_signals"]}
    assert "OPSVONE" in symbols and "OPSRES" not in symbols


def test_digest_is_read_only_no_rows_written(client, db_session):
    from sqlalchemy import func, select

    n = db_session.execute(select(func.count(BrainRun.id))).scalar_one()
    client.get(URL, headers=LEGACY)
    assert db_session.execute(select(func.count(BrainRun.id))).scalar_one() == n


# ---- server disk ------------------------------------------------------------------------


def _disk_part(client):
    body = client.get(URL, headers=LEGACY).json()
    return body, body["server_disk"]


def test_disk_ok_has_no_attention_line(client, db_session, monkeypatch):
    _disk(monkeypatch, int(95.5 * GB), int(55.4 * GB))
    body, d = _disk_part(client)
    assert d["status"] == "ok" and d["warn_at_pct"] == 85
    assert d["used_pct"] == 58.0 and d["total_gb"] == 95.5 and d["free_gb"] == 40.1
    assert d["plain"] == "Server disk 58.0% full (40.1 GB free)."
    assert not any("disk" in line.lower() for line in body["needs_attention"])


def test_disk_exactly_at_threshold_warns(client, db_session, monkeypatch):
    _disk(monkeypatch, 100 * GB, 85 * GB)
    body, d = _disk_part(client)
    assert d["status"] == "warn" and d["used_pct"] == 85.0
    assert body["all_clear"] is False


def test_disk_just_below_threshold_is_ok(client, db_session, monkeypatch):
    _disk(monkeypatch, 100 * GB, 84 * GB)
    assert _disk_part(client)[1]["status"] == "ok"


def test_disk_84_6_percent_is_ok_and_text_does_not_claim_85(client, db_session, monkeypatch):
    _disk(monkeypatch, 1000 * GB, 846 * GB)
    _, d = _disk_part(client)
    assert d["status"] == "ok" and d["used_pct"] == 84.6
    assert "84.6% full" in d["plain"] and "85" not in d["plain"].split("(")[0]


def test_disk_used_plus_free_above_total_is_unknown(client, db_session, monkeypatch):
    _disk(monkeypatch, 100 * GB, 42 * GB, 110 * GB)
    body, d = _disk_part(client)
    assert d["status"] == "unknown" and body["all_clear"] is False


def test_disk_84_96_percent_shows_85_and_warns(client, db_session, monkeypatch):
    _disk(monkeypatch, 10000 * GB, 8496 * GB)
    _, d = _disk_part(client)
    assert d["used_pct"] == 85.0 and d["status"] == "warn" and "85.0% full" in d["plain"]


@pytest.mark.parametrize("value", [0, -5, 101, 1000])
def test_disk_warn_setting_outside_1_to_100_is_rejected(value):
    from pydantic import ValidationError

    from swing_trade_ml.core.config import Settings

    with pytest.raises(ValidationError):
        Settings(OPS_DISK_WARN_PCT=value)


def test_disk_95_percent_warns_in_plain_english(client, db_session, monkeypatch):
    _disk(monkeypatch, 74 * GB, int(70.3 * GB))
    body, d = _disk_part(client)
    assert d["status"] == "warn" and d["free_gb"] == 3.7
    line = "Server disk 95.0% full (3.7 GB free). Free space before the next deploy."
    assert line in body["needs_attention"] and body["all_clear"] is False


def test_disk_custom_threshold(client, db_session, monkeypatch):
    from swing_trade_ml.core.config import settings

    monkeypatch.setattr(settings, "OPS_DISK_WARN_PCT", 90)
    _disk(monkeypatch, 100 * GB, 87 * GB)
    _body, d = _disk_part(client)
    assert d["status"] == "ok" and d["warn_at_pct"] == 90
    _disk(monkeypatch, 100 * GB, 90 * GB)
    assert _disk_part(client)[1]["status"] == "warn"


def _assert_unknown(client):
    body, d = _disk_part(client)
    assert d["status"] == "unknown"
    assert d["used_pct"] is None and d["free_gb"] is None and d["total_gb"] is None
    assert d["warn_at_pct"] == 85
    line = "Server disk use is unknown (it could not be read). Check free space before the next deploy."
    assert line in body["needs_attention"] and body["all_clear"] is False
    return body


def test_disk_read_error_is_unknown_and_leaks_nothing(client, db_session, monkeypatch):
    from swing_trade_ml.services import server_health

    def boom(*a, **k):
        raise OSError("/secret/path exploded")

    monkeypatch.setattr(server_health, "disk_usage_reading", boom)
    body = _assert_unknown(client)
    assert "/secret/path" not in json.dumps(body) and "exploded" not in json.dumps(body)


def test_disk_any_exception_is_unknown(client, db_session, monkeypatch):
    from swing_trade_ml.services import server_health

    def boom(*a, **k):
        raise RuntimeError("weird")

    monkeypatch.setattr(server_health, "disk_usage_reading", boom)
    _assert_unknown(client)


@pytest.mark.parametrize("total,used", [(0, 0), (None, None), (100 * GB, -1), (100 * GB, 101 * GB)])
def test_disk_nonsense_values_are_unknown(client, db_session, monkeypatch, total, used):
    from swing_trade_ml.services import server_health

    monkeypatch.setattr(server_health, "disk_usage_reading", lambda *a, **k: (total, used, 0))
    _assert_unknown(client)


def test_broken_disk_section_does_not_hide_the_others(client, db_session, monkeypatch):
    monkeypatch.setattr(ops_digest, "_classify_disk", lambda *a: 1 / 0)
    body = client.get(URL, headers=LEGACY).json()
    assert body["server_disk"]["status"] == "unknown" and "drawdown_pct" in body["risk"]
    assert body["all_clear"] is False


# ---- jobs that ran but did nothing, or did not start when expected (V2-M08-T03 slice 2, #404 JOB-07) ----

WEEKDAYS_1630 = "cron[day_of_week='mon-fri', hour='16', minute='30']"
SKIP_NOTE = "Skipped: no backup folder is set (MODEL_BACKUP_DIR), so no model was copied."


def _jobs_with(monkeypatch, runs, *, triggers, alive=True, available=True, now=None):
    """Run ops_digest._jobs_section against fictional run records and a fictional schedule."""
    import importlib
    from datetime import timedelta

    from swing_trade_ml.workers import heartbeat, job_runs

    scheduler = importlib.import_module("swing_trade_ml.workers.scheduler")  # the module, not the instance

    clock = now or datetime(2026, 12, 17, 17, 30, tzinfo=UTC) - timedelta(hours=5, minutes=30)
    monkeypatch.setattr(job_runs, "read_runs", lambda: (runs, available))
    monkeypatch.setattr(heartbeat, "is_alive", lambda: alive)
    monkeypatch.setattr(
        scheduler,
        "list_jobs",
        lambda: [{"id": j, "trigger": t, "next_run": None} for j, t in triggers.items()],
    )
    monkeypatch.setattr(ops_digest, "_now_utc", lambda: clock, raising=False)
    return ops_digest._jobs_section()


def _ran(job_status="ok", started="2026-12-17T11:00:03+00:00", **extra):
    return {"last_status": job_status, "last_started_at": started, "last_finished_at": started, **extra}


def _listed(section):
    return {j["id"]: j for j in section["jobs_needing_a_look"]}


def test_a_run_that_finished_but_skipped_its_work_is_listed_and_named(monkeypatch):
    section = _jobs_with(
        monkeypatch,
        {"backup_models": _ran(last_note=SKIP_NOTE), "daily_x": _ran()},
        triggers={"backup_models": WEEKDAYS_1630, "daily_x": WEEKDAYS_1630},
    )
    assert "backup_models" in _listed(section) and "daily_x" not in _listed(section)
    row = next(r for r in section["jobs"] if r["id"] == "backup_models")
    assert row["last_note"] == SKIP_NOTE
    lines = ops_digest.job_attention_lines(section)
    assert any("backup_models" in line and "skipped" in line.lower() for line in lines)
    assert not any("daily_x" in line for line in lines)


def test_recovery_the_next_clean_run_clears_the_skipped_job(monkeypatch):
    section = _jobs_with(
        monkeypatch, {"backup_models": _ran(last_note=None)}, triggers={"backup_models": WEEKDAYS_1630}
    )
    assert "backup_models" not in _listed(section)
    assert ops_digest.job_attention_lines(section) == []


def test_an_overdue_job_and_a_never_ran_job_are_listed_with_their_state(monkeypatch):
    section = _jobs_with(
        monkeypatch,
        {"stalled": _ran(started="2026-12-15T11:00:00+00:00")},
        triggers={"stalled": WEEKDAYS_1630, "fresh": WEEKDAYS_1630},
        now=datetime(2026, 12, 17, 12, 0, tzinfo=UTC),
    )
    assert {r["id"]: r["on_time_state"] for r in section["jobs"]}["stalled"] == "overdue"
    listed = _listed(section)
    assert listed["stalled"]["on_time_state"] == "overdue"
    assert listed["fresh"]["on_time_state"] == "never_ran"
    lines = ops_digest.job_attention_lines(section)
    assert any("stalled" in line for line in lines) and any("fresh" in line for line in lines)


def test_a_failed_job_keeps_its_existing_line_and_is_not_duplicated(monkeypatch):
    section = _jobs_with(
        monkeypatch,
        {"j": _ran("failed", last_error_kind="OSError")},
        triggers={"j": WEEKDAYS_1630},
    )
    lines = [line for line in ops_digest.job_attention_lines(section) if line.startswith("Scheduled job j ")]
    assert lines == ["Scheduled job j last ended as failed."]


def test_unknown_states_add_no_per_job_line(monkeypatch):
    # Worker down: every job is "unknown"; the digest already says so once, so no line per job.
    dead = _jobs_with(
        monkeypatch, {"j": _ran()}, triggers={"j": WEEKDAYS_1630, "k": WEEKDAYS_1630}, alive=False
    )
    assert dead["jobs_needing_a_look"] == []
    unreadable = _jobs_with(monkeypatch, {}, triggers={"j": WEEKDAYS_1630}, available=False)
    assert unreadable["jobs_needing_a_look"] == []
    assert ops_digest.job_attention_lines(dead) == []


def test_a_long_known_note_is_cut_short_in_the_attention_line(monkeypatch):
    section = _jobs_with(
        monkeypatch, {"backup_models": _ran(last_note=SKIP_NOTE)}, triggers={"backup_models": WEEKDAYS_1630}
    )
    section["jobs_needing_a_look"][0]["last_note"] = "Skipped: " + "x" * 300
    assert len(ops_digest.job_attention_lines(section)[0]) < 260


def test_a_note_that_is_not_a_known_sentence_never_reaches_the_digest_or_the_bundle(monkeypatch):
    # A note carrying fake error text (as a future f-string note might): only fixed words come out.
    secret = "postgresql://user:hunter2@db/prod failed"
    section = _jobs_with(
        monkeypatch, {"some_job": _ran(last_note=f"Skipped: {secret}")}, triggers={"some_job": WEEKDAYS_1630}
    )
    assert "hunter2" not in json.dumps(section)
    assert section["jobs"][0]["last_note"] == ops_digest.OTHER_NOTE
    lines = ops_digest.job_attention_lines(section)
    assert lines and "hunter2" not in " ".join(lines)
    # A known sentence still comes through unchanged.
    known = _jobs_with(
        monkeypatch, {"backup_models": _ran(last_note=SKIP_NOTE)}, triggers={"backup_models": WEEKDAYS_1630}
    )
    assert known["jobs"][0]["last_note"] == SKIP_NOTE


def test_the_skipped_line_does_not_say_skipped_twice(monkeypatch):
    section = _jobs_with(
        monkeypatch, {"backup_models": _ran(last_note=SKIP_NOTE)}, triggers={"backup_models": WEEKDAYS_1630}
    )
    line = ops_digest.job_attention_lines(section)[0]
    assert "skipped its work: no backup folder" in line
    assert "Skipped: " not in line


def test_the_jobs_section_judges_on_time_by_the_digests_own_clock(client, db_session, monkeypatch):
    # build_digest passes its `now` down, so one fixed now gives one answer.
    real = ops_digest._jobs_section
    seen = []
    with monkeypatch.context() as patch:
        patch.setattr(ops_digest, "_jobs_section", lambda now=None: seen.append(now) or {"error": "x"})
        fixed = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
        ops_digest.build_digest(db_session, fixed)
    assert seen == [fixed]
    section = _jobs_with(
        monkeypatch,
        {"j": _ran(started="2026-12-16T11:00:00+00:00")},
        triggers={"j": WEEKDAYS_1630},
        now=datetime(2026, 12, 17, 8, 0, tzinfo=UTC),  # the helper's own clock says "before the slot"
    )
    assert section["jobs"][0]["on_time_state"] == "on_time"  # the 16 Dec 16:30 slot is the one that counts
    late = real(datetime(2026, 12, 17, 12, 0, tzinfo=UTC))
    assert late["jobs"][0]["on_time_state"] == "overdue"


def test_the_digest_lists_a_skipped_job_in_needs_attention(client, db_session, monkeypatch):
    section = _jobs_with(
        monkeypatch, {"backup_models": _ran(last_note=SKIP_NOTE)}, triggers={"backup_models": WEEKDAYS_1630}
    )
    monkeypatch.setattr(ops_digest, "_jobs_section", lambda now=None: section)
    body = client.get(URL, headers=LEGACY).json()
    assert any("backup_models" in line for line in body["needs_attention"])
    assert body["scheduler"]["jobs_needing_a_look"][0]["id"] == "backup_models"
