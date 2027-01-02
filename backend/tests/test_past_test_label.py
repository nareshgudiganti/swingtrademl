"""TM-046 decision D2 on screen (owner, 24 Dec 2026): the score card's track record, the measured-evidence
status and the Observatory's "development" score-band table come from past runs with no same-session record
of the stock list, so each is labelled diagnostic only. Only the label is added: no number changes, and live
practice results never carry it.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from swing_trade_ml.api.v1.endpoints.brain import _honest_score
from swing_trade_ml.brain import score_evidence
from swing_trade_ml.db.models.brain import BrainDecision
from swing_trade_ml.services import past_test_label as words
from swing_trade_ml.services import research_validity as rv
from swing_trade_ml.services import score_contract
from swing_trade_ml.services import stock_intelligence as si
from swing_trade_ml.services.brain_observatory import score_bands
from test_brain_score_evidence import _rows

SENTENCE = (
    "Past test only. The stock list was not recorded on those days, so this is not proof of how the "
    "score performs."
)
LABEL = {"research_status": "diagnostic_only", "research_note": SENTENCE}


def _evidence() -> dict:
    return score_evidence.build(_rows(), "2026-10-12")


def _without_label(out: dict) -> dict:
    return {k: v for k, v in out.items() if k not in LABEL}


def test_the_label_is_one_shared_sentence_and_status():
    assert words.past_test_label() == LABEL
    assert LABEL["research_status"] == rv.DIAGNOSTIC_ONLY  # the same status word the research rule uses


def test_a_measured_score_card_is_labelled_and_its_numbers_are_the_evidence_files():
    evidence = _evidence()
    out = score_evidence.present(0.55, evidence)
    assert {k: out[k] for k in LABEL} == LABEL
    band = next(b for b in evidence["bands"] if b["low"] <= 0.55 < b["high"])
    record = out["track_record"]
    assert {k: record[k] for k in ("hit_rate", "n", "windows")} == {
        k: band[k] for k in ("hit_rate", "n", "windows")
    }
    assert set(_without_label(out)) == {"status", "honest_chance", "rule", "period", "caveat", "track_record"}


def test_a_thin_band_still_carries_the_label_with_its_chance():
    thin = score_evidence.build(_rows(n_per_window=10, windows=1), "2026-10-12")
    out = score_evidence.present(0.55, thin)
    assert out["track_record"] == {"enough_evidence": False}
    assert out["research_note"] == SENTENCE


def test_no_label_where_no_past_test_evidence_is_shown():
    assert not set(LABEL) & set(score_evidence.present(0.55, None))
    assert not set(LABEL) & set(score_evidence.present(None, _evidence()))
    combined = BrainDecision(kind="idea", confidence=0.31, score_source="combined")
    assert _honest_score(combined, None) == {"status": "calibrated", "honest_chance": 0.31}


def test_members_get_the_same_card_with_only_the_label_added():
    d = BrainDecision(
        kind="idea", confidence=0.55, score_source="model", symbol="DEMO", reasons=[], word="WATCH"
    )
    choice = score_evidence.Choice(_evidence(), "match")
    member = _honest_score(d, choice)
    assert {k: member[k] for k in LABEL} == LABEL
    assert _without_label(member) == _without_label(
        score_evidence.present(0.55, choice.evidence, reason="match")
    )


def test_only_the_development_table_is_labelled_not_the_live_results(db_session):
    out = score_bands.build(db_session, date(2026, 9, 1), date(2026, 12, 1), "paper")
    assert {k: out["development"][k] for k in LABEL} == LABEL
    assert out["development"]["bands"] == score_bands.DEVELOPMENT["bands"]
    assert out["live"]
    for part in out["live"]:
        assert not set(LABEL) & set(part)


class _Stub:
    """Quotes past-test evidence; the model is not on the validated list (it is empty)."""

    def __init__(self, status: str) -> None:
        self.status = status

    def of(self, model_id, horizon):
        return {"status": self.status, "reason": "r", "trace": None}

    def role(self, model_id):
        return None

    def validation(self, row, *, score_source, plan=True):
        return score_contract.validate(
            None,
            model_name=row.model_name,
            model_version=row.model_version,
            horizon_days=row.horizon_days,
            score_source=score_source,
            policy_code=row.policy_code,
            target_pct=row.target_pct,
            stop_pct=row.stop_pct,
            half_out_pct=row.half_out_pct,
        )


def _record(status: str, owner: bool) -> dict:
    row = SimpleNamespace(
        id=1,
        model_id=1,
        model_name="m",
        model_version="v1",
        horizon_days=15,
        session_date=date(2026, 12, 1),
        decision="WATCH",
        reason="x",
        score=0.6,
        input_close=100.0,
        policy_code="p",
        target_pct=0.08,
        stop_pct=0.04,
        half_out_pct=0.05,
        revision=1,
        research_only=False,
        scan_key="s",
        run_ref="r",
        input_cutoff=None,
        evaluation_due_session=None,
        scored_at=None,
        research_config_version=None,
        research_config_sha256=None,
    )
    return si._record_item(row, _Stub(status), None, owner, date(2026, 12, 1))


def _brain(status: str | None) -> dict:
    a = SimpleNamespace(
        decision_id=1,
        run_id="r",
        session_date=date(2026, 12, 1),
        horizon_days=15,
        state="decided",
        word="WATCH",
        score=0.6,
        score_source="model",
        model_id=1,
        model_name="m",
        model_version="v1",
        policy_code="p",
        target_pct=0.08,
        stop_pct=0.04,
        half_out_pct=0.05,
        evidence_status=status,
        outcome=None,
    )
    return si._brain_item(a, _Stub(status), date(2026, 12, 1))


# "match" is the Brain's own word for quoted evidence
@pytest.mark.parametrize("status", ["available", "match"])
def test_a_record_quoting_measured_evidence_is_labelled_for_owner_and_member(status):
    for owner in (True, False):
        item = _record(status, owner)
        assert {k: item[k] for k in LABEL} == LABEL
        assert item["evidence_status"] == status
        assert item["actionable"] is False  # V3-E-05: only the validated list decides
    assert {k: _brain(status)[k] for k in LABEL} == LABEL


def test_a_record_with_no_quoted_evidence_is_not_labelled():
    for status in ("missing", "insufficient", "unvalidated"):
        assert not set(LABEL) & set(_record(status, True))
        assert not set(LABEL) & set(_brain(status))
    assert not set(LABEL) & set(_brain(None))
