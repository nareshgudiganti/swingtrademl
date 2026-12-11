"""INT-06 nightly: the daily brain check reads score_consistency for a small fixed-hash sample of the
night's stocks. Agree = ok row; mismatch = warning naming the stock and the two places; error = warning.
Fictional FICTO4* stocks only."""

from __future__ import annotations

import pytest

from swing_trade_ml.db.models.brain import BrainHorizonDecision
from swing_trade_ml.services import brain_daily_check as daily
from swing_trade_ml.services import score_consistency as sc
from test_s4_stock_intelligence import NOW, _models
from test_score_consistency import _world


@pytest.fixture()
def models(db_session):
    return _models(db_session)


def test_agreeing_scores_make_an_ok_row(db_session, models):
    inst, _, _ = _world(db_session, models)
    row = daily.check_score_consistency(db_session, NOW)
    assert row["name"] == daily.CONSISTENCY_CHECK
    assert row["ok"] is True and row.get("level") != "warn"
    assert inst.tradingsymbol in row["detail"]


def test_a_mismatch_is_a_warning_naming_the_stock_and_the_two_places(db_session, models):
    # The score line now reads the ledger itself (#834), so plant the disagreement where two places still
    # read separately: the Brain's stored headline against the ledger row.
    inst, _, hd = _world(db_session, models)
    db_session.get(BrainHorizonDecision, hd.id).score = 0.31
    db_session.flush()
    row = daily.check_score_consistency(db_session, NOW)
    assert row["ok"] is False and row["level"] == "warn"
    assert inst.tradingsymbol in row["detail"] and "ledger_vs_brain_headline" in row["detail"]


def test_an_error_is_a_warning_not_a_raise(db_session, models, monkeypatch):
    _world(db_session, models)

    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(sc, "check_stock_session", boom)
    row = daily.check_score_consistency(db_session, NOW)
    assert row["ok"] is False and row["level"] == "warn" and "RuntimeError" in row["detail"]


def test_no_nightly_run_is_only_information(db_session):
    row = daily.check_score_consistency(db_session, NOW)
    assert row["ok"] is True and row["level"] == "info"


def test_a_mismatch_sends_one_alert_a_clean_run_none_and_a_repeat_none(db_session, models):
    """The row feeds the shared consistency alert (services/why_mismatch_alert.py): one per run."""
    from swing_trade_ml.services import why_mismatch_alert as alert

    alert.reset_dedupe()
    inst, _, hd = _world(db_session, models)
    sent: list[str] = []

    def send(text):
        sent.append(text)
        return True

    clean = daily.check_score_consistency(db_session, NOW)
    assert clean["ok"] and alert.alert_for_result({"day": "2026-12-10", "checks": [clean]}, send=send) is False
    assert sent == []

    db_session.get(BrainHorizonDecision, hd.id).score = 0.31
    db_session.flush()
    bad = daily.check_score_consistency(db_session, NOW)
    assert bad["symbols"] == [inst.tradingsymbol]
    result = {"day": "2026-12-10", "checks": [bad]}
    assert alert.alert_for_result(result, send=send) is True
    assert len(sent) == 1 and inst.tradingsymbol in sent[0] and "Scores agree across places" in sent[0]
    assert alert.alert_for_result(result, send=send) is False  # the same run again: nothing more
    assert len(sent) == 1
