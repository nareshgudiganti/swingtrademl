# ruff: noqa: E501 (plain-English test text)
"""Data-integrity fix: the forward journal's per-day intelligence (`paper_forward_positions._intel`) is a HISTORICAL view
(it asks "as of the last journal day, 23:00 IST"). Before the fix it read the stock profile with no written-at cutoff, so a
score or record written AFTER that moment (a re-run, a backfill) showed in a past day. Now `_intel` passes
`known_by=<that moment>`: a row written after is absent, a row written before is kept, and the default
(`known_by=None`) read of the profile is unchanged. Fictional data; PAPER_FORWARD_ENABLED is never touched."""

from __future__ import annotations

from datetime import datetime, time, timedelta

import pytest
from sqlalchemy import update

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.horizon import HorizonRecordRow
from swing_trade_ml.db.models.identity import ScoreLedger
from swing_trade_ml.services import horizon_records as hr
from swing_trade_ml.services import paper_forward_positions as fp
from swing_trade_ml.services import stock_intelligence as si
from swing_trade_ml.services.identity import ledger
from test_s4_stock_intelligence import D1, D3, NOW, _ficto, _models, _record

CUT = datetime.combine(D3, time(23, 0), tzinfo=IST)  # what _intel uses for last=D3
BEFORE, AFTER = CUT - timedelta(hours=5), CUT + timedelta(days=3)
ORIGINAL_D3 = 0.5 + 0.01 * 2 + 0.001 * 5  # _ficto's 5-day score for the third session
LATE = 0.99


@pytest.fixture()
def world(db_session):
    models = _models(db_session)
    inst, sid = _ficto(db_session, models)
    # Everything the helper wrote counts as written before the cutoff; then a re-run lands after it.
    db_session.execute(update(ScoreLedger).values(scored_at=BEFORE))
    db_session.execute(update(HorizonRecordRow).values(scored_at=BEFORE))
    late = ledger.append_score(
        db_session, security_id=sid, session_date=D3, source="v1_scan", score=LATE, horizon_days=5,
        model_name="s4_model_5", model_version="v5", scan_key=f"h5:{D3}",
    )  # fmt: skip
    db_session.execute(update(ScoreLedger).where(ScoreLedger.id == late.row_id).values(scored_at=AFTER))
    late_rec = hr.save_record(
        db_session, _record(inst.tradingsymbol, 5, D3, LATE), security_id=sid, model_id=models[5].id, scan_key=f"h5:{D3}"
    )  # fmt: skip
    db_session.execute(
        update(HorizonRecordRow).where(HorizonRecordRow.id == late_rec.row_id).values(scored_at=AFTER)
    )
    db_session.expire_all()
    return sid, models


def _scores(intel):
    return {d: round(i["score"], 6) for d, i in intel["model"].items()}


def test_a_score_written_after_the_journal_day_is_not_shown_on_it(db_session, world):
    sid, _ = world
    intel = fp._intel(db_session, sid, 5, D1, D3, "s4_model_5")
    assert _scores(intel)[D3] == pytest.approx(
        ORIGINAL_D3
    )  # the late 0.99 re-run is absent, the earlier row kept
    assert LATE not in _scores(intel).values()
    assert intel["records"][D3]["score"] == pytest.approx(ORIGINAL_D3)  # same for the research record


def test_earlier_days_and_rows_written_before_the_cutoff_are_kept(db_session, world):
    sid, _ = world
    intel = fp._intel(db_session, sid, 5, D1, D3, "s4_model_5")
    assert len(intel["model"]) == 3 and len(intel["records"]) == 3


def test_the_default_profile_read_is_unchanged_and_still_sees_the_later_row(db_session, world):
    """known_by=None is today's behaviour: the live profile shows the newest revision whenever it was written."""
    sid, _ = world
    kw = {"now": NOW, "include_research": True, "horizons": [5], "since": D1, "until": D3, "limit": si.MAX_LIST_ITEMS}
    live = si.detail(db_session, sid, **kw)["horizons"]["5"]["score_history"]
    assert any(round(i["score"], 6) == LATE for i in live)
    past = si.detail(db_session, sid, known_by=CUT, **kw)["horizons"]["5"]["score_history"]
    assert not any(round(i["score"], 6) == LATE for i in past)


def test_a_naive_cutoff_is_refused(db_session, world):
    sid, _ = world
    with pytest.raises(ValueError):
        si.detail(db_session, sid, now=NOW, known_by=datetime(2026, 11, 18, 23, 0))


def test_a_past_day_carries_the_not_as_of_label_and_no_registry_role(db_session, world):
    """Review of #1167 (Major 3): `_intel` passes known_by, so today's registry evidence is labelled, not shown."""
    sid, _ = world
    intel = fp._intel(db_session, sid, 5, D1, D3, "s4_model_5")
    assert intel["records"] and all(r["evidence_status"] == "not_as_of" for r in intel["records"].values())
    assert all(r["model"].get("role") is None for r in intel["records"].values())
