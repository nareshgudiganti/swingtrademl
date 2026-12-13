# ruff: noqa: E501  (long plain-English test text)
"""Post-release item 2: the score change, the short trend and the stored buy level are worked out ONCE on the server.

Never across a model switch, never a zero for "no data". Served on the two score-trail routes and on each Brain
decision. Fictional stocks only."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from identity_fixtures import instrument
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.session import User
from swing_trade_ml.services import score_change as sc
from swing_trade_ml.services.identity import ledger, writer

IST = ZoneInfo("Asia/Kolkata")
HEADERS = {"X-API-Key": "test-api-key"}


def pt(date, score, model="m:v1"):
    return {"date": date, "score": score, "model_version": model}


# ---------------------------------------------------------------- the change


def test_change_between_two_days_of_one_model_is_whole_points():
    c = sc.change_from_trail([pt("2026-12-01", 0.604), pt("2026-12-02", 0.706)])
    assert c["state"] == "ok" and c["points"] == 71 - 60
    assert c["from"] == {"date": "2026-12-01", "score": 0.604, "model": "m:v1"} and c["to"]["date"] == "2026-12-02"


def test_a_model_switch_is_never_a_change():
    c = sc.change_from_trail([pt("2026-12-01", 0.80, "m:v1"), pt("2026-12-02", 0.20, "m:v2")])
    assert c["state"] == "new_model" and c["points"] is None
    assert c["from"]["model"] == "m:v1" and c["to"]["model"] == "m:v2"  # the screen can say "new model since"


def test_one_reading_and_no_reading_are_plain_states_never_zero():
    one = sc.change_from_trail([pt("2026-12-01", 0.5)])
    assert one["state"] == "no_previous" and one["points"] is None and one["from"] is None and one["to"]["score"] == 0.5
    none = sc.change_from_trail([])
    assert none == {"state": "no_score", "points": None, "from": None, "to": None}
    assert sc.change_from_trail([pt("2026-12-01", None)])["state"] == "no_score"  # a gap is not a reading


def test_a_gap_day_is_skipped_not_compared_as_zero():
    c = sc.change_from_trail([pt("2026-12-01", 0.5), pt("2026-12-02", None), pt("2026-12-03", 0.55)])
    assert c["state"] == "ok" and c["points"] == 5 and c["from"]["date"] == "2026-12-01"


# ---------------------------------------------------------------- the trend


def test_trend_up_days_delta_steady_and_too_short():
    assert sc.trend_from_trail([pt("d1", 0.5), pt("d2", 0.52), pt("d3", 0.55)]) == {"kind": "up_days", "days": 2, "points": None}
    assert sc.trend_from_trail([pt("d1", 0.5), pt("d2", 0.58), pt("d3", 0.55)]) == {"kind": "delta_up", "days": 3, "points": 5}
    assert sc.trend_from_trail([pt("d1", 0.55), pt("d2", 0.50), pt("d3", 0.52)]) == {"kind": "delta_down", "days": 3, "points": 3}
    assert sc.trend_from_trail([pt("d1", 0.50), pt("d2", 0.51)])["kind"] == "steady"
    assert sc.trend_from_trail([pt("d1", 0.5)]) == {"kind": None, "days": None, "points": None}
    assert sc.trend_from_trail([]) == {"kind": None, "days": None, "points": None}


def test_the_trend_stops_at_a_model_switch():
    trail = [pt("d1", 0.2, "m:v1"), pt("d2", 0.3, "m:v1"), pt("d3", 0.6, "m:v2"), pt("d4", 0.61, "m:v2")]
    assert sc.trend_from_trail(trail) == {"kind": "steady", "days": 2, "points": None}  # only the new model's days
    assert sc.trend_from_trail([*trail[:2], pt("d3", 0.6, "m:v2")])["kind"] is None  # one day of the new model


# ---------------------------------------------------------------- the stored buy level


def test_buy_level_is_read_only_from_the_decisions_own_stored_line():
    reasons = ["Strong trend.", "The model scores this stock 62 out of 100 against a buy level of 60."]
    assert sc.buy_level_from_reasons(reasons) == {"value": 60, "source": "stored_reason"}
    assert sc.buy_level_from_reasons(["Model score 55 is below the buy level 60 (a ranking, not a chance)."])["value"] == 60
    assert sc.buy_level_from_reasons(["against a buy level of 62.4"])["value"] == 62
    for none in (["Nothing about it."], [], None, [123, None]):
        assert sc.buy_level_from_reasons(none) == {"value": None, "source": None}  # today's setting never stands in


# ---------------------------------------------------------------- the routes


def _put(db, sid, back, score, *, source, model="swing_classifier", version="v7"):
    today = datetime.now(IST).date()
    ledger.append_score(
        db, security_id=sid, session_date=today - timedelta(days=back), source=source, score=score,
        model_name=model, model_version=version,
    )  # fmt: skip


def _stock(db, symbol, token):
    inst = instrument(db, symbol, token=token)
    inst.security_id = writer.ensure_for_instrument(db, inst)
    db.flush()
    return inst, inst.security_id


def test_both_score_trail_routes_carry_change_and_trend_and_never_cross_a_model_switch(client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    _, sid = _stock(db_session, "PRSCA", 981_001)
    for back, score, ver in ((3, 0.60, "v7"), (2, 0.70, "v7"), (1, 0.30, "v8")):
        _put(db_session, sid, back, score, source="brain", version=ver)
    for back, score, model in ((3, 0.50, "daily_a"), (2, 0.55, "daily_a"), (1, 0.62, "daily_a")):
        _put(db_session, sid, back, score, source="v1_scan", model=model, version="1")
    db_session.commit()

    brain = client.get("/api/v1/brain/score-trail/PRSCA", headers=HEADERS).json()
    assert brain["change"]["state"] == "new_model" and brain["change"]["points"] is None  # v7 -> v8
    assert brain["trend"]["kind"] is None  # one day of the new model

    daily = client.get("/api/v1/ml/score-trail/PRSCA", headers=HEADERS).json()
    assert daily["change"]["state"] == "ok" and daily["change"]["points"] == 7
    assert daily["trend"]["kind"] == "up_days" and daily["trend"]["days"] == 2
    assert daily["score_trail"][-1]["score"] == 0.62  # the existing fields are unchanged


def test_a_stock_with_no_score_says_so_on_both_routes(client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    _stock(db_session, "PRSCB", 981_002)
    db_session.commit()
    for path in ("/api/v1/brain/score-trail/PRSCB", "/api/v1/ml/score-trail/PRSCB"):
        body = client.get(path, headers=HEADERS).json()
        assert body["change"] == {"state": "no_score", "points": None, "from": None, "to": None}
        assert body["trend"] == {"kind": None, "days": None, "points": None}


def _member(db, plan):
    user = User(username=f"prsc-{plan}", hashed_password="x", is_active=True, role="member", plan=plan)
    db.add(user)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id, 'tv': 0})}"}


@pytest.mark.parametrize("who", ["owner", "pro"])
def test_each_brain_decision_carries_the_stored_buy_level_or_null(client, db_session, monkeypatch, who):
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    run = BrainRun(
        id=f"prsc-run-{who}", kind="nightly", book="paper", live=True, status="done",
        as_of=datetime(2026, 11, 12, 21, 0, tzinfo=IST), started_at=datetime(2026, 11, 12, 21, 0, tzinfo=IST),
    )  # fmt: skip
    db_session.add(run)
    db_session.flush()
    stored = "The model scores this stock 62 out of 100 against a buy level of 60."
    for sym, reasons in (("PRSCC", [stored]), ("PRSCD", ["Nothing about a level here."])):
        db_session.add(BrainDecision(run_id=run.id, symbol=sym, kind="idea", word="WATCH", reasons=reasons, horizon_days=15))
    db_session.commit()
    headers = HEADERS if who == "owner" else _member(db_session, "pro")
    rows = {d["symbol"]: d for d in client.get("/api/v1/brain/runs/latest?kind=nightly", headers=headers).json()["decisions"]}
    assert rows["PRSCD"]["buy_level"] == {"value": None, "source": None}
    if who == "owner":
        assert rows["PRSCC"]["buy_level"] == {"value": 60, "source": "stored_reason"}
    else:  # a member's line is the scrubbed one: the level is given only if the line they are shown names it
        assert rows["PRSCC"]["buy_level"] == sc.buy_level_from_reasons(rows["PRSCC"]["reasons"])
