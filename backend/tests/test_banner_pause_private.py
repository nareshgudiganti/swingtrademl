"""The owner's typed pause reason stays private.

While the kill switch is on, the stored banner headline reads "Owner paused new buys: <what the owner typed>."
(brain/constitution.py). The run endpoints send that headline to everyone, so for a member or tester the API
replaces it with "New buys are paused."; the owner still reads the full text, and every other headline is
returned exactly as stored. The stored run is never changed. Fictional data."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.brain import BrainRun
from swing_trade_ml.db.models.session import User

OWNER = {"X-API-Key": "test-api-key"}
TYPED = "Owner paused new buys: my broker is moving my account, ring Sam on 98xxxx."
NORMAL = "The market looks steady."
WHEN = datetime(2031, 3, 3, 10, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _brain_on(monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)


@pytest.fixture(autouse=True)
def _read_only_db_is_the_test_session(db_session):
    """The plain stock brief reads through the read-only session: point it at the test transaction."""
    from swing_trade_ml.main import app
    from swing_trade_ml.services.brain_observatory.db import get_readonly_db

    app.dependency_overrides[get_readonly_db] = lambda: db_session
    yield
    app.dependency_overrides.pop(get_readonly_db, None)


def _as(db, username: str, role: str) -> dict[str, str]:
    user = User(username=username, hashed_password="x", is_active=True, role=role, plan="pro")
    db.add(user)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id, 'tv': 0})}"}


def _run(db, run_id: str, mode: str, headline: str | None) -> str:
    db.add(
        BrainRun(
            id=run_id, kind="nightly", as_of=WHEN, book="paper", live=True, started_at=WHEN, status="done",
            banner_mode=mode, banner_headline=headline,
        )
    )  # fmt: skip
    db.flush()
    return run_id


def _banners(client, run_id: str, headers, *, lists: bool) -> list[dict]:
    """The banner as each run endpoint sends it: one run, the newest run and the run list (open to the owner
    and a tester; a member's plan closes it: 403, no banner at all)."""
    one = client.get(f"/api/v1/brain/runs/{run_id}", headers=headers)
    latest = client.get("/api/v1/brain/runs/latest", headers=headers)
    listed = client.get("/api/v1/brain/runs?kind=nightly&limit=100", headers=headers)
    assert (one.status_code, latest.status_code) == (200, 200), (one.text, latest.text)
    assert latest.json()["run_id"] == run_id
    out = [one.json()["banner"], latest.json()["banner"]]
    if lists:
        assert listed.status_code == 200
        mine = [r for r in listed.json() if r["run_id"] == run_id]
        assert len(mine) == 1
        out.append(mine[0]["banner"])
    else:
        assert listed.status_code == 403
    return out


def test_the_owner_still_reads_the_typed_reason(client, db_session):
    run_id = _run(db_session, "bp-owner", "NO_NEW_TRADES", TYPED)
    for banner in _banners(client, run_id, OWNER, lists=True):
        assert banner == {"mode": "NO_NEW_TRADES", "headline": TYPED}


@pytest.mark.parametrize("role", ["member", "tester"])
def test_a_member_or_tester_is_told_only_that_buys_are_paused(client, db_session, role):
    run_id = _run(db_session, f"bp-{role}", "NO_NEW_TRADES", TYPED)
    headers = _as(db_session, f"bp-{role}-user", role)
    for banner in _banners(client, run_id, headers, lists=role == "tester"):
        assert banner == {"mode": "NO_NEW_TRADES", "headline": "New buys are paused."}
    assert "ring Sam" not in client.get(f"/api/v1/brain/runs/{run_id}", headers=headers).text
    # The stored run is untouched, so the owner (and the record) keep the full text.
    assert db_session.get(BrainRun, run_id).banner_headline == TYPED


@pytest.mark.parametrize("who", ["owner", "member", "tester"])
@pytest.mark.parametrize(
    ("mode", "headline"),
    [
        ("NORMAL", NORMAL),
        (
            "DEFENSIVE",
            "The market looks better today, but the brain waits for a second day to confirm before relaxing.",
        ),
        ("NO_NEW_TRADES", "Market data is not reliable today: NIFTY is stale."),
        ("DEFENSIVE", None),
    ],
)
def test_every_other_headline_is_unchanged_for_everyone(client, db_session, who, mode, headline):
    run_id = _run(db_session, f"bp-other-{who}-{mode}-{abs(hash(headline)) % 9999}", mode, headline)
    headers = (
        OWNER if who == "owner" else _as(db_session, f"bp-o-{who}-{mode}-{abs(hash(headline)) % 9999}", who)
    )
    for banner in _banners(client, run_id, headers, lists=who != "member"):
        assert banner == {"mode": mode, "headline": headline}


# --- the ideas the pause capped carry the same typed text as their downgrade reason -------------------------


def _paused_idea(db, run_id: str):
    from swing_trade_ml.db.models.brain import BrainDecision

    d = BrainDecision(
        run_id=run_id, symbol="PAUSEFX", kind="idea", word="WATCH", reasons=[TYPED, "The trend is up."],
        downgraded_from="TRADE", downgrade_reason=TYPED, qty=0, horizon_days=15,
    )  # fmt: skip
    db.add(d)
    db.flush()
    return d


@pytest.mark.parametrize("role", ["member", "tester"])
def test_the_ideas_a_pause_capped_never_carry_the_owners_typed_text_to_a_member_or_tester(
    client, db_session, role
):
    run_id = _run(db_session, f"bp-ideas-{role}", "NO_NEW_TRADES", TYPED)
    _paused_idea(db_session, run_id)
    viewer = _as(db_session, f"bp-ideas-{role}-user", role)
    body = client.get(f"/api/v1/brain/runs/{run_id}", headers=viewer)
    assert body.status_code == 200
    assert "ring Sam" not in body.text
    idea = next(d for d in body.json()["decisions"] if d["symbol"] == "PAUSEFX")
    assert not any("ring Sam" in r for r in idea["reasons"])
    assert "ring Sam" not in (idea["downgrade_reason"] or "")
    assert "New buys are paused." in idea["reasons"] and idea["downgrade_reason"] == "New buys are paused."
    assert "The trend is up." in idea["reasons"]  # the other reasons are left as they were
    owner = client.get(f"/api/v1/brain/runs/{run_id}", headers=OWNER)
    owner_idea = next(d for d in owner.json()["decisions"] if d["symbol"] == "PAUSEFX")
    assert (
        owner_idea["downgrade_reason"] == TYPED and TYPED in owner_idea["reasons"]
    )  # the owner still reads it


# --- the plain stock brief and "what would change" for a paused idea ------------------------------------

OVERRULE = "secret overrule note: sell before my tax date"


def _brief_idea(db):
    from swing_trade_ml.db.models.brain import BrainDecision
    from swing_trade_ml.db.models.market import Instrument

    db.add(Instrument(instrument_token=889_777, tradingsymbol="BPBRIEF", name="Brief Co", exchange="NSE"))
    run_id = _run(db, "bp-brief", "NO_NEW_TRADES", TYPED)
    db.add(
        BrainDecision(
            run_id=run_id, symbol="BPBRIEF", kind="idea", word="WATCH", reasons=[TYPED, "The trend is up."],
            downgraded_from="TRADE", downgrade_reason=TYPED, qty=0, horizon_days=15,
            overruled_word="AVOID", overrule_reason=OVERRULE, overruled_by="owner",
        )
    )  # fmt: skip
    db.flush()


@pytest.mark.parametrize("role", ["member", "tester"])
def test_the_plain_stock_brief_hides_the_typed_text_and_the_overrule_note_from_a_non_owner(
    client, db_session, role
):
    _brief_idea(db_session)
    viewer = _as(db_session, f"bp-brief-{role}", role)
    r = client.get("/api/v1/beginner/stock/BPBRIEF", headers=viewer)
    if r.status_code == 403:  # a member's plan may not open the brief at all: then nothing is sent
        return
    assert r.status_code == 200
    assert "ring Sam" not in r.text and "secret overrule" not in r.text and "tax date" not in r.text
    q2 = r.json()["q2_brain"]
    dec = q2["decision"]
    assert "New buys are paused." in dec["reasons"] and dec["downgrade_reason"] == "New buys are paused."
    assert dec["overrule_reason"] is None and dec["overruled_by"] is None and dec["overruled_at"] is None
    assert "ring Sam" not in q2["answer"] and "secret overrule" not in q2["answer"]


def test_the_plain_stock_brief_is_unchanged_for_the_owner(client, db_session):
    _brief_idea(db_session)
    r = client.get("/api/v1/beginner/stock/BPBRIEF", headers=OWNER)
    assert r.status_code == 200
    dec = r.json()["q2_brain"]["decision"]
    assert TYPED in dec["reasons"] and dec["downgrade_reason"] == TYPED and dec["overrule_reason"] == OVERRULE


def test_what_would_change_for_a_paused_idea_is_owner_paused_for_a_customer_too():
    from swing_trade_ml.services import public_verdict

    fields = public_verdict.public_fields(
        kind="idea", word="WATCH", downgraded_from="TRADE", downgrade_reason=TYPED,
        reasons=[TYPED, "The trend is up."], banner_mode="NO_NEW_TRADES",
    )  # fmt: skip
    assert fields["reasons"][0] == "New buys are paused."
    lines = public_verdict.public_what_would_change(
        fields, kind="idea", banner_mode="NO_NEW_TRADES", banner_headline="New buys are paused."
    )
    assert [line["key"] for line in lines] == ["owner_paused"]
    assert lines[0]["text"] == "The owner would need to switch new buys back on."
    assert "ring Sam" not in str(lines)
