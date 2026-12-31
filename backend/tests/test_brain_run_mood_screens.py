"""V3-D-03 market mood wording: the newest night, as Today, Market, Portfolio and Reports read it, also
carries a newer, stricter daytime check. The night's own mood and time are unchanged, and nobody gains access.

Fictional data. The route reads the clock itself, so the times are hours before now.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.brain import BrainRun
from swing_trade_ml.db.models.session import User
from swing_trade_ml.services import public_verdict, stock_profile_context

NOW = datetime.now(UTC).replace(second=0, microsecond=0)
NIGHT = NOW - timedelta(hours=20)
MORNING = NOW - timedelta(hours=2)
OWNER = {"X-API-Key": "test-api-key"}
TYPED = "Owner paused new buys: ring Sam on 98xxxx."
URL = "/api/v1/brain/runs/latest"


@pytest.fixture(autouse=True)
def _brain_on(monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)


def _run(db, run_id, mode, *, kind="nightly", as_of=NIGHT, headline="Stored reason."):
    db.add(
        BrainRun(
            id=run_id, kind=kind, as_of=as_of, book="paper", live=True, status="done", started_at=as_of,
            finished_at=as_of + timedelta(minutes=5), banner_mode=mode, banner_headline=headline,
        )
    )  # fmt: skip
    db.flush()


def _member(db):
    user = User(username="mood-member", hashed_password="x", is_active=True, role="member", plan="pro")
    db.add(user)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id, 'tv': 0})}"}


def _latest(client, headers=OWNER, query="?kind=nightly"):
    got = client.get(URL + query, headers=headers)
    assert got.status_code == 200, got.text
    return got.json()


def test_a_newer_stricter_daytime_check_comes_with_the_night(client, db_session):
    _run(db_session, "MOOD-N", "NORMAL")
    _run(db_session, "MOOD-D", "NO_NEW_TRADES", kind="intraday", as_of=MORNING)
    got = _latest(client)
    assert (got["run_id"], got["banner"]) == ("MOOD-N", {"mode": "NORMAL", "headline": "Stored reason."})
    assert got["stricter_daytime_check"] == {
        "run_id": "MOOD-D",
        "run_at": MORNING.astimezone(ZoneInfo("Asia/Kolkata")).isoformat(timespec="minutes"),
        "mode": "NO_NEW_TRADES",
        "reason": "Stored reason.",
    }


def test_no_warning_when_the_daytime_check_is_not_stricter(client, db_session):
    _run(db_session, "MOOD-N", "DEFENSIVE")
    assert _latest(client)["stricter_daytime_check"] is None
    _run(db_session, "MOOD-D", "NORMAL", kind="intraday", as_of=MORNING)
    assert _latest(client)["stricter_daytime_check"] is None


def test_a_member_never_reads_the_owners_typed_pause_text(client, db_session):
    _run(db_session, "MOOD-N", "NORMAL")
    _run(db_session, "MOOD-D", "NO_NEW_TRADES", kind="intraday", as_of=MORNING, headline=TYPED)
    assert _latest(client)["stricter_daytime_check"]["reason"] == TYPED
    member = _latest(client, _member(db_session))
    assert member["stricter_daytime_check"]["reason"] == public_verdict.PUBLIC_PAUSE_LINE
    assert "ring Sam" not in str(member)


def test_one_stored_run_opened_by_its_id_has_no_later_warning(client, db_session):
    _run(db_session, "MOOD-N", "NORMAL")
    _run(db_session, "MOOD-D", "NO_NEW_TRADES", kind="intraday", as_of=MORNING)
    got = client.get("/api/v1/brain/runs/MOOD-N", headers=OWNER).json()
    assert "stricter_daytime_check" not in got


def test_the_screens_and_the_stock_page_give_the_same_warning(client, db_session):
    _run(db_session, "MOOD-N", "NORMAL")
    _run(db_session, "MOOD-D", "DEFENSIVE", kind="intraday", as_of=MORNING)
    page = stock_profile_context.context_for(db_session, "TCS", now=NOW, owner=True)["market_context"]
    assert page["stricter_daytime_check"] == _latest(client)["stricter_daytime_check"]
