"""#686 Groww holding score history: the Brain word and model score per session of one holding.

Only invented data. Reads the original saved marks, reviews and stock scores; writes nothing.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.groww import GrowwDailyMark
from swing_trade_ml.db.models.groww_review import GrowwBrainReview
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.db.models.session import User
from swing_trade_ml.db.models.trading import StockScore
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem
from swing_trade_ml.services.groww import history

API = "/api/v1"
NOW = datetime(2026, 12, 4, 11, 0, tzinfo=UTC)  # 16:30 IST Friday: Dec 4 is a closed session
D1, D2, D3, D4 = date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)
_tok = iter(range(980_001, 981_000))


@pytest.fixture(autouse=True)
def owner_only(monkeypatch):
    monkeypatch.setattr(settings, "REAL_ACCOUNT_USERS", "gsh-owner")


def _user(db, name, role="owner"):
    u = User(username=name, hashed_password="x", is_active=True, role=role, plan="free")
    db.add(u)
    db.flush()
    h = {"Authorization": f"Bearer {create_access_token(u.username, {'uid': u.id, 'tv': 0})}"}
    return u, h


def _inst(db, symbol):
    i = Instrument(instrument_token=next(_tok), tradingsymbol=symbol, name=symbol, exchange="NSE")
    db.add(i)
    db.flush()
    return i


def _item(db, user, symbol, start, isin="INE0GSH01011", **kw):
    row = UserWatchlistItem(
        user_id=user.id,
        symbol=symbol,
        added_at=datetime.combine(start, datetime.min.time(), tzinfo=IST),
        groww_isin=isin,
        held_state="held",
        quantity=10,
        buy_price=100.0,
        buy_date_known=True,
        **kw,
    )
    db.add(row)
    db.flush()
    return row


def _mark(db, item, day, score, model="m5", word=None):
    db.add(
        GrowwDailyMark(
            user_id=item.user_id,
            item_id=item.id,
            symbol=item.symbol,
            session_date=day,
            close=100.0,
            quantity=10,
            model_score=score,
            model_name=model,
            brain_word=word,
        )
    )


def _review(db, item, day, word, reasons=("steady",)):
    db.add(
        GrowwBrainReview(
            user_id=item.user_id,
            item_id=item.id,
            symbol=item.symbol,
            buy_date=history.ist_date(item.added_at),
            session_date=day,
            word=word,
            reasons=list(reasons),
        )
    )


def _score(db, inst, day, score, version, model="m5"):
    db.add(
        StockScore(
            instrument_id=inst.id,
            as_of=day,
            score=score,
            band="strong",
            model_name=model,
            model_version=version,
        )
    )


def _model(db, name, version, horizon):
    db.add(
        MLModel(name=name, version=version, algorithm="x", status="active", prediction_horizon_days=horizon)
    )
    db.flush()


def test_day_one_to_three_use_original_scores_with_gap_and_model_change(db_session):
    db = db_session
    u, _ = _user(db, "gsh-owner")
    inst = _inst(db, "HIS1")
    item = _item(db, u, "HIS1", D1)
    _model(db, "m5", "v1", 5)
    _model(db, "m5", "v2", 10)
    _mark(db, item, D1, 70.0, word="HOLD")
    _score(db, inst, D1, 70.0, "m5:v1")
    # D2: nothing saved at all. D3: new model version.
    _mark(db, item, D3, 55.0, word="MONITOR")
    _score(db, inst, D3, 55.0, "m5:v2")
    _review(db, item, D1, "HOLD")
    _review(db, item, D3, "MONITOR", ("score fell",))
    db.flush()
    out = history.build(db, u.id, "HIS1", NOW)
    assert out["holding"]["item_id"] == item.id and out["instrument"]["id"] == inst.id
    assert out["analysis_available"] is True
    assert out["coverage_start"] == D1.isoformat()
    rows = {r["session_date"]: r for r in out["sessions"]}
    assert [r["plan_day"] for r in out["sessions"]][:3] == [1, 2, 3]
    assert rows["2026-12-01"]["model"]["score"] == 70.0 and rows["2026-12-01"]["model"]["horizon_days"] == 5
    assert rows["2026-12-01"]["brain"]["word"] == "HOLD" and rows["2026-12-01"]["delta"] is None
    assert rows["2026-12-02"]["missing"] is True and rows["2026-12-02"]["model"] is None
    r3 = rows["2026-12-03"]
    assert r3["model"]["version"] == "m5:v2" and r3["model"]["horizon_days"] == 10
    assert r3["delta"] is None and r3["new_segment"] is True  # no change shown across a model change
    assert r3["action"]["reason"] == "score fell"


def test_delta_within_same_model(db_session):
    db = db_session
    u, _ = _user(db, "gsh-owner")
    inst = _inst(db, "HIS2")
    item = _item(db, u, "HIS2", D1)
    for d, s in ((D1, 60.0), (D2, 65.0)):
        _mark(db, item, d, s)
        _score(db, inst, d, s, "m5:v1")
    db.flush()
    rows = history.build(db, u.id, "HIS2", NOW)["sessions"]
    assert rows[1]["delta"] == 5.0


def test_rebuy_starts_a_new_timeline(db_session):
    db = db_session
    u, _ = _user(db, "gsh-owner")
    inst = _inst(db, "HIS3")
    item = _item(db, u, "HIS3", D3)  # re-bought on D3, restarting added_at
    _mark(db, item, D1, 90.0)  # belongs to the earlier holding of the same row
    _score(db, inst, D1, 90.0, "m5:v1")
    _review(db, item, D1, "EXIT")
    _mark(db, item, D3, 50.0)
    _score(db, inst, D3, 50.0, "m5:v1")
    db.flush()
    out = history.build(db, u.id, "HIS3", NOW)
    assert out["coverage_start"] == D3.isoformat()
    assert out["sessions"][0]["session_date"] == "2026-12-03"
    assert all(r["session_date"] >= "2026-12-03" for r in out["sessions"])
    assert out["sessions"][0]["model"]["score"] == 50.0 and out["sessions"][0]["brain"] is None


def test_score_only_session_falls_back_to_stock_scores(db_session):
    db = db_session
    u, _ = _user(db, "gsh-owner")
    inst = _inst(db, "HIS4")
    item = _item(db, u, "HIS4", D3)
    _score(db, inst, D3, 61.0, "m5:v1")  # no mark was written (before marks existed)
    db.flush()
    r = history.build(db, u.id, "HIS4", NOW)["sessions"][0]
    assert r["model"]["score"] == 61.0 and r["model"]["source"] == "stock_scores" and item.id


def test_unmatched_holding_stays_visible(db_session):
    db = db_session
    u, _ = _user(db, "gsh-owner")
    _item(db, u, "NOINST", D3)
    out = history.build(db, u.id, "NOINST", NOW)
    assert out["analysis_available"] is False and out["instrument"] is None and out["sessions"] == []
    assert out["holding"]["symbol"] == "NOINST"


def test_not_a_groww_holding_is_none(db_session):
    db = db_session
    u, _ = _user(db, "gsh-owner")
    assert history.build(db, u.id, "NOPE", NOW) is None


def test_route_is_owner_only_and_matches_instrument(db_session, client):
    db = db_session
    u, h = _user(db, "gsh-owner")
    _, h2 = _user(db, "someone", role="member")
    inst = _inst(db, "HIS5")
    _item(db, u, "HIS5", D3)
    db.flush()
    assert client.get(API + "/groww/history/HIS5", headers=h2).status_code in (401, 403)
    r = client.get(API + "/groww/history/HIS5", headers=h)
    assert r.status_code == 200 and r.json()["instrument"]["id"] == inst.id
    assert client.get(API + "/groww/history/NOPE", headers=h).json()["holding"] is None
