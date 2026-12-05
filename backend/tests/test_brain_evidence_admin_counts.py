"""#261 S5 (AC-24): the owner sees each check's pass / block / unavailable counts; members never do."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from observatory_fixtures import RUN_PREFIX, SYM_PREFIX, make_decision, make_run
from swing_trade_ml.db.models.brain import BrainRun
from swing_trade_ml.services import brain_daily_check as daily
from test_brain_daily_check import NOW, _run
from test_brain_member_owner_routes import _member

OWNER = {"X-API-Key": "test-api-key"}
BASE = "/api/v1/brain/observatory"
AS_OF = datetime(2026, 10, 15, 10, 20, tzinfo=UTC)
SYM = f"{SYM_PREFIX}E"
COUNTS = {
    "data_freshness": {"PASS": 5, "BLOCK": 0, "UNAVAILABLE": 2, "SKIPPED": 0},
    "risk_gate": {"PASS": 6, "BLOCK": 0, "UNAVAILABLE": 1, "SKIPPED": 0},
    "sector_gate": {"PASS": 3, "BLOCK": 1, "UNAVAILABLE": 4, "SKIPPED": 0},  # optional: no line
}
CHECKS = [
    {
        "check": "risk_gate",
        "required": True,
        "state": "PASS",
        "module": "M07",
        "mode": "on",
        "reason_code": None,
        "reason": "Room to trade.",
        "inputs_as_of": None,
        "value": None,
    }
]


# --- daily check ---------------------------------------------------------------------------------


def test_daily_record_keeps_the_counts_and_warns_on_required_unavailable(db_session, tmp_path):
    _run(db_session, "s5-n", "nightly", [], {})
    db_session.get(BrainRun, "s5-n").context = {"check_counts": COUNTS}
    db_session.flush()
    r = daily.compute(db_session, NOW, backup_dir=str(tmp_path))
    assert r["run"]["check_counts"] == COUNTS
    line = next(c for c in r["checks"] if c["name"] == "Evidence")
    assert line["level"] == "warn" and not line["ok"]
    assert "required checks had no data 3 times" in line["detail"]  # counts checks, not stocks
    assert "data freshness 2" in line["detail"] and "risk gate 1" in line["detail"]
    assert "sector" not in line["detail"]


def test_no_counts_no_evidence_line(db_session, tmp_path):
    _run(db_session, "s5-off", "nightly", [], {})
    r = daily.compute(db_session, NOW, backup_dir=str(tmp_path))
    assert r["run"]["check_counts"] is None
    assert not any(c["name"] == "Evidence" for c in r["checks"])


def test_all_required_available_is_a_pass_line(db_session, tmp_path):
    ok = {"risk_gate": {"PASS": 4, "BLOCK": 1, "UNAVAILABLE": 0, "SKIPPED": 0}}
    _run(db_session, "s5-ok", "nightly", [], {})
    db_session.get(BrainRun, "s5-ok").context = {"check_counts": ok}
    db_session.flush()
    r = daily.compute(db_session, NOW, backup_dir=str(tmp_path))
    line = next(c for c in r["checks"] if c["name"] == "Evidence")
    assert line["ok"]


# --- observatory ---------------------------------------------------------------------------------


@pytest.fixture()
def ro_db(db_session):
    """The Observatory reads through its own session; point it at the test's uncommitted one."""
    from swing_trade_ml.main import app
    from swing_trade_ml.services.brain_observatory.db import get_readonly_db

    app.dependency_overrides[get_readonly_db] = lambda: db_session
    yield db_session
    app.dependency_overrides.pop(get_readonly_db, None)


def _seed(db, counts, checks):
    run = make_run("e1", as_of=AS_OF, context={"check_counts": counts} if counts else None)
    kw = {}
    if checks is not None:
        kw = {
            "checks": checks,
            "primary_reason_code": "TRADE_OK",
            "prediction_id": f"{RUN_PREFIX}e1:idea:{SYM}",
            "model_id": 7,
            "model_name": "m7",
            "model_version": "v3",
            "prediction_horizon_days": 5,
            "input_cutoff": AS_OF,
            "evidence_version": 1,
        }
    db.add(run)
    db.flush()
    db.add(make_decision("e1", SYM, word="TRADE", **kw))
    db.flush()


def _stock(client):
    items = client.get(f"{BASE}/runs/{RUN_PREFIX}e1/stocks?symbol={SYM}", headers=OWNER).json()["items"]
    return client.get(f"{BASE}/runs/{RUN_PREFIX}e1/stocks/{items[0]['id']}", headers=OWNER).json()


def test_owner_sees_counts_and_decision_evidence(client, ro_db):
    _seed(ro_db, COUNTS, CHECKS)
    run = client.get(f"{BASE}/runs/{RUN_PREFIX}e1", headers=OWNER).json()
    stock = _stock(client)
    listing = client.get(f"{BASE}/runs/{RUN_PREFIX}e1/stocks", headers=OWNER).json()
    assert run["check_counts"] == COUNTS
    ev = stock["evidence"]
    assert ev["checks"] == CHECKS and ev["primary_reason_code"] == "TRADE_OK"
    assert ev["prediction_id"].endswith(f"idea:{SYM}") and ev["model_name"] == "m7"
    assert ev["model_version"] == "v3" and ev["model_id"] == 7
    assert ev["prediction_horizon_days"] == 5 and ev["evidence_version"] == 1
    assert ev["input_cutoff"].startswith("2026-10-15")
    assert "checks" not in str(listing)


def test_unrecorded_rows_say_so(client, ro_db):
    _seed(ro_db, None, None)
    run = client.get(f"{BASE}/runs/{RUN_PREFIX}e1", headers=OWNER).json()
    stock = _stock(client)
    assert run["check_counts"] is None
    assert stock["evidence"] == {"state": "not_recorded"}


# --- members -------------------------------------------------------------------------------------


def test_member_cannot_read_the_evidence_and_member_routes_do_not_carry_it(client, ro_db):
    member = _member(ro_db, "s5-member", "pro")
    _seed(ro_db, COUNTS, CHECKS)
    for path in (f"/runs/{RUN_PREFIX}e1", f"/runs/{RUN_PREFIX}e1/stocks/1"):
        assert client.get(BASE + path, headers=member).status_code == 403, path
    # The member and owner brain routes never serialise the evidence.
    for headers in (member, OWNER):
        text = client.get(f"/api/v1/brain/runs/{RUN_PREFIX}e1", headers=headers).text
        for word in ("check_counts", "primary_reason_code", "prediction_id", "Room to trade."):
            assert word not in text, (word, headers)
        # #386 (#716) shows each check's name and state on these routes: nothing more, and never the
        # account safety check to a member.
        for decision in client.get(f"/api/v1/brain/runs/{RUN_PREFIX}e1", headers=headers).json()["decisions"]:
            for check in decision["checks"] or []:
                assert set(check) == {"check", "state", "required"}, headers
                assert headers == OWNER or check["check"] != "risk_gate"
