"""#618: the API carries `no_score_reason` next to a missing score, and only then."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.services import no_score_reason as nsr
from swing_trade_ml.services.beginner_views import stock_brief

HEADERS = {"X-API-Key": "test-api-key"}
AS_OF = datetime(2026, 10, 16, 10, 20, tzinfo=UTC)
TODAY = date(2026, 10, 16)
RID = "nsr-run-1"


@pytest.fixture(autouse=True)
def _model_present(monkeypatch):
    monkeypatch.setattr(nsr, "_model_is_active", lambda db: True)


def _seed(db, *decisions):
    db.add(Instrument(instrument_token=7_200_000_001, tradingsymbol="NSRAPI1"))
    db.add(BrainRun(id=RID, kind="nightly", as_of=AS_OF, book="paper", live=True, status="done"))
    db.flush()
    for d in decisions:
        db.add(BrainDecision(run_id=RID, kind="idea", word="WAIT", **d))
    db.flush()


def test_run_decisions_carry_the_reason_only_without_a_score(client, db_session):
    _seed(
        db_session,
        {"symbol": "NSRAPI1", "reasons": ["No model score is available for this stock today."]},
        {"symbol": "NSRAPI2", "reasons": ["No price data for this stock yet."]},
        {
            "symbol": "NSRAPI3",
            "confidence": 0.4,
            "score_source": "model",
            "reasons": ["Model score 40% is below."],
        },
    )
    body = client.get(f"/api/v1/brain/runs/{RID}", headers=HEADERS).json()
    by = {d["symbol"]: d for d in body["decisions"]}
    # no bars stored for NSRAPI1 up to the run: proven missing_bar
    assert by["NSRAPI1"]["no_score_reason"]["code"] == "missing_bar"
    assert by["NSRAPI2"]["no_score_reason"] == nsr.reason("missing_bar")
    assert by["NSRAPI3"]["no_score_reason"] is None
    assert by["NSRAPI3"]["confidence"] == 0.4  # the score itself is untouched


def test_stock_brief_says_not_checked_when_the_run_has_no_decision_for_it(db_session):
    _seed(db_session, {"symbol": "NSRAPI1", "reasons": ["x"]})
    db_session.add(Instrument(instrument_token=7_200_000_009, tradingsymbol="NSRBRIEF"))
    db_session.flush()
    out = stock_brief(db_session, "NSRBRIEF", TODAY)
    assert out["no_score_reason"] == nsr.not_checked_by_brain()
    assert out["no_score_reason"]["code"] == "not_checked_by_brain"


def test_stock_brief_reason_from_the_brains_decision(db_session):
    _seed(
        db_session,
        {"symbol": "NSRAPI1", "reasons": ["The model score for this stock is not a usable number today."]},
    )
    out = stock_brief(db_session, "NSRAPI1", TODAY)
    assert out["no_score_reason"]["code"] == "missing_input"


def test_stock_brief_has_no_reason_when_the_decision_has_a_score(db_session):
    _seed(db_session, {"symbol": "NSRAPI1", "confidence": 0.7, "score_source": "model", "reasons": ["ok"]})
    assert stock_brief(db_session, "NSRAPI1", TODAY)["no_score_reason"] is None


def test_stock_brief_with_no_brain_run_does_not_say_last_run(db_session):
    db_session.add(Instrument(instrument_token=7_200_000_010, tradingsymbol="NSRNORUN"))
    db_session.flush()
    got = stock_brief(db_session, "NSRNORUN", TODAY)["no_score_reason"]
    assert got["code"] == "unknown"
    assert got["text"] == "The brain has not run yet."
    assert "last run" not in got["text"]
