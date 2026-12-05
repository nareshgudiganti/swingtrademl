"""#386 part 1: the stock page's Brain steps read the checks each decision saved (#261).

Only the check name, its state and whether it was required are sent: never the stored reason text or
values (they can quote the account's money). A customer never gets the account safety check.
"""

from __future__ import annotations

from swing_trade_ml.api.v1.endpoints.brain import _decision_out
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun

RUN = BrainRun(id="c386", kind="nightly", live=True, status="done", book="paper", banner_mode="NORMAL")

CHECKS = [
    {
        "check": "data_quality",
        "required": True,
        "state": "PASS",
        "module": "M01",
        "mode": "on",
        "reason_code": None,
        "reason": None,
        "inputs_as_of": None,
        "value": None,
    },
    {
        "check": "similar_cases",
        "required": False,
        "state": "UNAVAILABLE",
        "module": "M05",
        "mode": "on",
        "reason_code": "no_history",
        "reason": "no similar cases",
        "inputs_as_of": None,
        "value": None,
    },
    {
        "check": "risk_gate",
        "required": True,
        "state": "BLOCK",
        "module": "M07",
        "mode": "on",
        "reason_code": "room",
        "reason": "Account room ₹12,345 below minimum",
        "inputs_as_of": None,
        "value": 12345,
    },
]


def _decision(checks):
    return BrainDecision(
        id=1,
        run_id="c386",
        symbol="ABC",
        kind="idea",
        word="WATCH",
        reasons=[],
        confidence=0.6,
        evidence_text=None,
        checks=checks,
    )


def test_owner_gets_name_state_and_required_only():
    out = _decision_out(_decision(CHECKS), run=RUN, owner=True, db=None)
    assert out["checks"] == [
        {"check": "data_quality", "state": "PASS", "required": True},
        {"check": "similar_cases", "state": "UNAVAILABLE", "required": False},
        {"check": "risk_gate", "state": "BLOCK", "required": True},
    ]
    assert "12,345" not in repr(out["checks"])


def test_customer_never_gets_the_account_safety_check():
    out = _decision_out(_decision(CHECKS), run=RUN, owner=False, db=None)
    assert [c["check"] for c in out["checks"]] == ["data_quality", "similar_cases"]


def test_no_saved_checks_is_none():
    assert _decision_out(_decision(None), run=RUN, owner=True, db=None)["checks"] is None
    assert _decision_out(_decision(None), run=RUN, owner=False, db=None)["checks"] is None
