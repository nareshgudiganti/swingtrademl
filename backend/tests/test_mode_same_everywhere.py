# ruff: noqa: E501 (long lines in test code)
"""INT-09: every screen shows the same stored market mode and reason. For one fictional newest nightly run, every
API that returns a market mode/banner gives the mode and reason of the stored record (#702's market-context record,
which is the run's own stored banner). Nothing recomputes the mode on read. Fictional data only.

Not covered on purpose: GET /brain/why/{symbol} runs a NEW brain run for the one stock (its own, fresh answer, stored
as its own run), and /market/regime is the v1 statistical regime (a different thing from the brain's mode)."""

from __future__ import annotations

from datetime import datetime, time
from datetime import date as _date

import pytest

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.brain import BrainRun
from swing_trade_ml.db.models.session import User
from swing_trade_ml.services import market_context

OWNER = {"X-API-Key": "test-api-key"}
RUN_AT = datetime.combine(
    _date(2099, 6, 8), time(15, 50), tzinfo=IST
)  # newest run of any kind in the test DB
PLAIN = "Fictional: markets are choppy, the brain waits for a second quiet day."
TYPED = "Owner paused new buys: my broker is moving my account, ring Sam."
RID = "same-mode-1"


@pytest.fixture(autouse=True)
def _brain_on(monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    market_context._CACHE.clear()


def _run(db, mode, headline):
    db.add(
        BrainRun(
            id=RID,
            kind="nightly",
            as_of=RUN_AT,
            book="paper",
            live=True,
            started_at=RUN_AT,
            status="done",
            banner_mode=mode,
            banner_headline=headline,
            finished_at=RUN_AT,
        )  # fmt: skip
    )
    db.flush()


def _as(db, role):
    user = User(username=f"same-{role}", hashed_password="x", is_active=True, role=role, plan="pro")
    db.add(user)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id, 'tv': 0})}"}


def _seen(client, headers) -> dict[str, tuple]:
    """(mode, reason) as every mode-returning route gives it for the one run."""
    latest = client.get("/api/v1/brain/runs/latest?kind=nightly", headers=headers).json()
    detail = client.get(f"/api/v1/brain/runs/{RID}", headers=headers).json()
    market = client.get(f"/api/v1/brain/runs/{RID}/market", headers=headers).json()
    seen = {
        "runs/latest": (latest["banner"]["mode"], latest["banner"]["headline"]),
        "runs/{id}": (detail["banner"]["mode"], detail["banner"]["headline"]),
        "runs/{id}/market": (market["mode"], market["reason"]),
    }
    if headers is OWNER:  # the run list is an owner-only route
        resp = client.get("/api/v1/brain/runs?kind=nightly&limit=5", headers=headers)
        assert resp.status_code == 200, resp.text
        listed = next(r for r in resp.json() if r["run_id"] == RID)
        seen["runs (list)"] = (listed["banner"]["mode"], listed["banner"]["headline"])
    return seen


@pytest.mark.parametrize("mode", ["NORMAL", "DEFENSIVE", "NO_NEW_TRADES"])
def test_every_route_gives_the_stored_mode_and_reason(client, db_session, mode):
    _run(db_session, mode, PLAIN)
    for who, headers in (("owner", OWNER), ("member", _as(db_session, "member"))):
        seen = _seen(client, headers)
        assert set(seen.values()) == {(mode, PLAIN)}, (who, seen)


def test_the_pause_text_reads_the_same_on_every_route_for_each_viewer(client, db_session):
    _run(db_session, "NO_NEW_TRADES", TYPED)
    owner = _seen(client, OWNER)
    assert set(owner.values()) == {("NO_NEW_TRADES", TYPED)}, owner
    member = _seen(client, _as(db_session, "member"))
    assert len(set(member.values())) == 1, member
    ((mode, reason),) = set(member.values())
    assert mode == "NO_NEW_TRADES" and reason == "New buys are paused." and "ring Sam" not in str(member)
