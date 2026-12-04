"""GET /ml/thresholds (#616 row 3): the buy and exit levels the v1 bot really uses,
so the classic Dashboard stops hard-coding them (mismatch M7)."""

from __future__ import annotations

from swing_trade_ml.core.config import settings
from swing_trade_ml.db.models.trading import Strategy

KEY = {"X-API-Key": "test-api-key"}
URL = "/api/v1/ml/thresholds"


def test_defaults_match_the_bot(client):
    r = client.get(URL, headers=KEY)
    assert r.status_code == 200
    body = r.json()
    assert body == {
        "buy_bar": settings.ML_MIN_CONFIDENCE,
        "downtrend_boost": 0.10,
        "downtrend_buy_bar": round(settings.ML_MIN_CONFIDENCE + 0.10, 10),
        "exit_confidence": settings.ML_EXIT_CONFIDENCE,
        "watch_gap": 0.10,
        "strong_gap": 0.10,
    }


def test_strategy_row_overrides_are_used_including_downtrend_boost(client, db_session):
    db_session.add(
        Strategy(
            name="t-ml-swing",
            strategy_type="ml_swing",
            params={"min_confidence": 0.55, "bear_market_confidence_boost": 0.15, "exit_confidence": 0.30},
            is_active=True,
            execution_mode="auto",
        )
    )
    db_session.commit()
    body = client.get(URL, headers=KEY).json()
    assert body["buy_bar"] == 0.55
    assert body["downtrend_boost"] == 0.15
    assert body["downtrend_buy_bar"] == 0.70  # the +boost the strategy adds when NIFTY is in a downtrend
    assert body["exit_confidence"] == 0.30


def test_refused_without_a_key(client):
    assert client.get(URL).status_code in (401, 403)


def test_get_only(client):
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client, method)(URL, headers=KEY).status_code == 405
