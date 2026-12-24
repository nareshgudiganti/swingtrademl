"""Historical decision evidence guarantee: today's scores never rewrite what was stored.

Two kinds of proof:
1. Behaviour (test database): a same-day nightly rerun, a stored WHY run, an owner overrule.
2. A write-path inventory: every place in `src` that can UPDATE, DELETE or UPSERT a protected evidence
   table is listed here. A new one fails the test until someone reads it and adds it on purpose.

Already proven elsewhere (not repeated): the score ledger and horizon records refuse UPDATE/DELETE/TRUNCATE in
the database (test_identity_migration, test_horizon_records), the ledger appends revisions
(test_identity_s2_ledger), predictions never overwrite a row with an outcome (test_prediction_store_616).

Known overwrites that are NOT fixed here (frozen or pinned files) are listed in KNOWN_OVERWRITES and
reported in the PR.
"""

from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy import select

from brain_m18_fixtures import DAY, at, decision, run
from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain import service
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun

SRC = Path(__file__).resolve().parents[1] / "src" / "swing_trade_ml"


def _decision_row(db, run_id, symbol) -> BrainDecision:
    return db.execute(
        select(BrainDecision).where(BrainDecision.run_id == run_id, BrainDecision.symbol == symbol)
    ).scalar_one()


def test_a_same_day_nightly_rerun_and_a_why_run_leave_earlier_runs_decisions_untouched(db_session):
    run(db_session, "hev-n1", DAY)
    first = decision(db_session, "hev-n1", "HEVA", "TRADE")
    before = (first.word, first.stop, first.target, first.confidence, list(first.reasons))
    # A stored WHY answer (its own run kind) and a later nightly rerun of the same day.
    run(db_session, "hev-why", DAY, kind="why", live=False)
    why = decision(db_session, "hev-why", "HEVA", "WAIT")
    why_before = (why.word, why.stop, list(why.reasons))
    run(db_session, "hev-n2", DAY)
    decision(db_session, "hev-n2", "HEVA", "AVOID")
    service._supersede_earlier(db_session, _request("hev-n2"))
    db_session.flush()
    db_session.expire_all()

    n1 = _decision_row(db_session, "hev-n1", "HEVA")
    assert (n1.word, n1.stop, n1.target, n1.confidence, list(n1.reasons)) == before  # original kept
    assert db_session.get(BrainRun, "hev-n1").status == "superseded"  # hidden, never deleted
    w = _decision_row(db_session, "hev-why", "HEVA")
    assert (w.word, w.stop, list(w.reasons)) == why_before  # a stored WHY answer never changes
    assert db_session.get(BrainRun, "hev-why").status != "superseded"


def _request(run_id):
    return c.RunRequest(run_id=run_id, kind="nightly", as_of=at(DAY, 16, 30), universe=(), live=True)


def test_an_owner_overrule_keeps_the_brains_own_word(db_session):
    run(db_session, "hev-ov", DAY)
    d = decision(db_session, "hev-ov", "HEVB", "TRADE")
    service.overrule(db_session, d.id, "AVOID", "Results next week", "owner")
    db_session.expire_all()
    row = _decision_row(db_session, "hev-ov", "HEVB")
    assert row.word == "TRADE" and row.overruled_word == "AVOID"


# --- write-path inventory ----------------------------------------------------------------------------------

PROTECTED = (
    "ScoreLedger",
    "HorizonRecordRow",
    "ScanAttemptRow",
    "PredictionRevision",
    "BrainDecision",
    "BrainHorizonDecision",
    "BrainHorizonOutcome",
    "FeatureSnapshot",
    "FeatureSnapshotHistory",
    "Prediction",
)

# (file relative to src/swing_trade_ml, model) -> why it is allowed or what is still open.
KNOWN_OVERWRITES = {
    # Frozen file (brain/service.py): a same-day nightly rerun upserts the stock's snapshot for that bar.
    ("brain/service.py", "FeatureSnapshot"): "OPEN: same-day rerun overwrites the snapshot (frozen file)",
    # Deliberate: a corrected candle makes the stored features wrong, so they are dropped. A copy is kept
    # first, in feature_snapshot_history (V2-M01-T04 D2).
    # Only the newest day is saved again by the next nightly; earlier days are not rebuilt.
    ("services/feature_snapshots.py", "FeatureSnapshot"): "candle correction invalidates stale snapshots",
    # Pinned by the h05 lane. Not used by the live watchlist job (it stores through prediction_store).
    ("ml/predict.py", "Prediction"): "pinned file; live job uses prediction_store (no outcome overwrite)",
    # The guarded refresh: only while the row has no outcome, and the revision is appended first.
    ("ml/prediction_store.py", "Prediction"): "guarded: only while evaluated_at IS NULL",
}


def _found() -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for path in SRC.rglob("*.py"):
        rel = path.relative_to(SRC).as_posix()
        if rel.startswith("db/models"):
            continue
        text = path.read_text(encoding="utf-8")
        for m in re.finditer(r"\b(update|delete)\(\s*(\w+)\s*\)", text):
            if m.group(2) in PROTECTED:
                found.add((rel, m.group(2)))
        for m in re.finditer(r"\b(?:pg_)?insert\(\s*(\w+)\s*\)", text):
            model = m.group(1)
            if model in PROTECTED and "on_conflict_do_update" in text:
                found.add((rel, model))
    return found


def test_no_new_code_path_can_update_delete_or_upsert_evidence_tables():
    assert _found() == set(KNOWN_OVERWRITES), (
        "A write path to a protected evidence table changed. Read it; if it can overwrite a stored score, "
        f"snapshot, model version or decision, fix it. Found: {sorted(_found())}"
    )


def test_the_live_watchlist_job_stores_through_the_revision_writer_not_the_silent_overwrite():
    text = (SRC / "services" / "watchlist_prediction.py").read_text(encoding="utf-8")
    assert "store_prediction" in text and "_upsert_prediction(" not in text
