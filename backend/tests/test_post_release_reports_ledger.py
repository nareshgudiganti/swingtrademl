# ruff: noqa: E501  (long plain-English test text)
"""Post-release item 4: Reports rows read the score LEDGER first, and the stored decision only fills gaps.

The decision keeps what only it holds (word, WHY, outcome). The scores, their model and their age come from the
ledger by the permanent stock ID. A missing score is null, never 0. Fictional stocks only."""

from __future__ import annotations

from datetime import date

import pytest

from identity_fixtures import instrument, seed_renamed_stock
from swing_trade_ml.services import idea_report, trial_seal
from swing_trade_ml.services.identity import ledger, writer
from test_m2_entry_evidence import _decision, _run


@pytest.fixture(autouse=True)
def _unsealed(monkeypatch):
    monkeypatch.setattr(trial_seal, "SEALED", False)


def _stock(db, symbol, token):
    inst = instrument(db, symbol, token=token)
    inst.security_id = writer.ensure_for_instrument(db, inst)
    db.flush()
    return inst, inst.security_id


def _led(db, sid, day, score, *, model="swing_classifier", version="v7"):
    ledger.append_score(db, security_id=sid, session_date=day, source="brain", score=score, model_name=model, model_version=version)


def _rows(db, **kw):
    return {r["symbol"]: r for r in idea_report.build(db, date(2026, 11, 1), date(2026, 11, 20), "paper", **kw)["rows"]}


def test_the_ledger_score_wins_and_the_decision_only_fills_a_gap(db_session):
    _, sid = _stock(db_session, "RPLA", 983_001)
    _stock(db_session, "RPLB", 983_002)
    d1 = date(2026, 11, 2)
    run = _run(db_session, d1)  # one nightly run holds both stocks
    _decision(db_session, run, "RPLA", word="WATCH", score=0.81)  # the decision says 81
    _decision(db_session, run, "RPLB", word="WATCH", score=0.64)  # no ledger row at all
    _led(db_session, sid, d1, 0.70)  # the ledger says 70
    rows = _rows(db_session)
    a, b = rows["RPLA"], rows["RPLB"]
    assert a["entry_score"] == 70 and a["entry_score_source"] == "ledger" and a["score_band"] == "70-80"
    assert b["entry_score"] == 64 and b["entry_score_source"] == "decision" and b["latest_score_source"] == "decision"
    assert b["latest_score_session"] is None and b["latest_score_model"] is None  # no ledger: no claim
    assert a["word"] == "WATCH"  # the decision's own word is untouched


def test_no_score_anywhere_is_null_never_zero(db_session):
    _stock(db_session, "RPLC", 983_003)
    from swing_trade_ml.db.models.brain import BrainDecision

    _decision(db_session, _run(db_session, date(2026, 11, 2)), "RPLC", word="WAIT", score=None)
    db_session.query(BrainDecision).filter_by(symbol="RPLC").update({"score_source": None})
    db_session.flush()
    r = _rows(db_session)["RPLC"]
    assert r["entry_score"] is None and r["entry_score_source"] is None and r["latest_score"] is None
    assert r["latest_score_source"] is None and r["score_band"] is None


def test_latest_score_carries_its_session_model_and_age(db_session):
    _, sid = _stock(db_session, "RPLD", 983_004)
    d1, d2, d3 = date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 6)
    _decision(db_session, _run(db_session, d1), "RPLD", word="WATCH", score=0.61)
    _run(db_session, d3)  # the report's last session is 6 Nov
    _led(db_session, sid, d1, 0.61, version="v7")
    _led(db_session, sid, d2, 0.66, version="v7")
    _led(db_session, sid, d3, 0.30, model="swing_classifier", version="v8")  # a new model scores very differently
    r = _rows(db_session)["RPLD"]
    assert r["latest_score"] == 30 and r["latest_score_source"] == "ledger"
    assert r["latest_score_session"] == "2026-11-06" and r["latest_score_age_sessions"] == 0
    assert "v8" in r["latest_score_model"] and r["entry_score"] == 61  # entry keeps its own day's reading


def test_an_old_latest_score_is_flagged_by_its_age(db_session):
    _, sid = _stock(db_session, "RPLE", 983_005)
    d1 = date(2026, 11, 2)
    _decision(db_session, _run(db_session, d1), "RPLE", word="WATCH", score=0.6)
    _run(db_session, date(2026, 11, 9))  # six sessions later is the report's last day
    _led(db_session, sid, d1, 0.6)
    r = _rows(db_session)["RPLE"]
    assert r["latest_score_session"] == "2026-11-02" and r["latest_score_age_sessions"] == 5


def test_a_renamed_stock_keeps_its_ledger_days(db_session):
    r = seed_renamed_stock(db_session, renamed_on=date(2026, 11, 10))
    r.instrument.security_id = r.security_id
    db_session.flush()
    _decision(db_session, _run(db_session, date(2026, 11, 6)), r.old_symbol, word="WATCH", score=0.5)  # entered under the old symbol
    _decision(db_session, _run(db_session, date(2026, 11, 11)), r.new_symbol, word="AVOID", score=0.4)
    _led(db_session, r.security_id, date(2026, 11, 6), 0.72)
    _led(db_session, r.security_id, date(2026, 11, 11), 0.44)
    rows = _rows(db_session)
    assert rows[r.old_symbol]["entry_score"] == 72 and rows[r.old_symbol]["entry_score_source"] == "ledger"
    assert rows[r.new_symbol]["entry_score"] == 44 and rows[r.new_symbol]["current_symbol"] == r.new_symbol


def test_the_band_filter_uses_the_ledger_score(db_session):
    _, sid = _stock(db_session, "RPLF", 983_006)
    d1 = date(2026, 11, 2)
    _decision(db_session, _run(db_session, d1), "RPLF", word="WATCH", score=0.95)  # decision band 90+
    _led(db_session, sid, d1, 0.72)  # ledger band 70-80
    assert "RPLF" in _rows(db_session, bands=["70-80"]) and "RPLF" not in _rows(db_session, bands=["90+"])


def test_a_sealed_row_still_carries_scores_but_no_result(db_session, monkeypatch):
    monkeypatch.setattr(trial_seal, "SEALED", True)
    monkeypatch.setattr(trial_seal, "SEALED_FROM", date(2026, 11, 1))
    _, sid = _stock(db_session, "RPLG", 983_007)
    _decision(db_session, _run(db_session, date(2026, 11, 2)), "RPLG", word="WATCH", score=0.6)
    _led(db_session, sid, date(2026, 11, 2), 0.66)
    r = _rows(db_session)["RPLG"]
    assert r["sealed"] and r["entry_score"] == 66 and r["outcome"] is None and r["return_pct"] is None
