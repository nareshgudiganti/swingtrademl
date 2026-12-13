"""D16: the stock page takes the stock id from the brain decision (a fast path; resolve now also works).

So the stock page takes the stock's permanent id from a response the member CAN read: the latest brain run's
decisions (`security_id` on each). Fictional stocks.
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from identity_fixtures import seed_renamed_stock
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.session import User

IST = ZoneInfo("Asia/Kolkata")


def _member(db, plan):
    user = User(username=f"d16m-{plan}", hashed_password="x", is_active=True, role="member", plan=plan)
    db.add(user)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id, 'tv': 0})}"}


def test_a_trademind_member_gets_the_stock_id_from_the_latest_run_and_may_resolve(
    client, db_session, monkeypatch
):
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    r = seed_renamed_stock(db_session, renamed_on=date(2026, 11, 10))
    run = BrainRun(
        id="d16-run-1",
        kind="nightly",
        book="paper",
        live=True,
        status="done",
        as_of=datetime(2026, 11, 12, 21, 0, tzinfo=IST),
        started_at=datetime(2026, 11, 12, 21, 0, tzinfo=IST),
    )
    db_session.add(run)
    db_session.flush()
    db_session.add(
        BrainDecision(
            run_id=run.id, symbol=r.new_symbol, kind="idea", word="WATCH", reasons=["r"], horizon_days=15
        )
    )
    db_session.commit()
    pro, free = _member(db_session, "pro"), _member(db_session, "free")

    got = client.get("/api/v1/brain/runs/latest?kind=nightly", headers=pro)
    assert got.status_code == 200
    row = next(d for d in got.json()["decisions"] if d["symbol"] == r.new_symbol)
    assert row["security_id"] == r.security_id
    # D24 opened the resolve route to TradeMind plans (the id above needs no resolve call); a plan without
    # TradeMind reads neither
    resolve = f"/api/v1/ml/stock-intelligence/resolve/{r.new_symbol}"
    assert client.get(resolve, headers=pro).status_code == 200
    assert client.get(resolve, headers=free).status_code == 403
    assert client.get("/api/v1/brain/runs/latest?kind=nightly", headers=free).status_code == 403
