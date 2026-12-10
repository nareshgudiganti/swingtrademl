# ruff: noqa: E501 (long explanatory lines)
"""C2 (intel audit, M2): the score lines on stock pages read the append-only score ledger.

One history per stock, keyed by `security_id`: `/brain/score-trail` reads the ledger rows of source `brain`,
`/ml/score-trail` those of the daily check. The old stores (`brain_decisions`, `stock_scores`) only fill days the
ledger has no row for yet (the ledger backfill runs after a deploy). Fictional data only.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from identity_fixtures import instrument, seed_renamed_stock
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.trading import StockScore
from swing_trade_ml.services import brain_score_trail
from swing_trade_ml.services import score_history as sh
from swing_trade_ml.services.identity import ledger, writer

HEADERS = {"X-API-Key": "test-api-key"}
MODEL_LINE = "The active model (swing_classifier v2) scores this stock {p}; its buy level is 60%."
D1, D2, D3 = date(2026, 11, 12), date(2026, 11, 13), date(2026, 11, 16)


def _run(db, run_id, day: date, *, status="done"):
    started = datetime(day.year, day.month, day.day, 11, 30, tzinfo=UTC)  # 17:00 IST, same IST day
    db.add(BrainRun(id=run_id, kind="nightly", as_of=started, book="paper", live=True, started_at=started, status=status))
    db.flush()


def _idea(db, run_id, symbol, confidence):
    db.add(
        BrainDecision(
            run_id=run_id, symbol=symbol, kind="idea", word="WAIT", confidence=confidence,
            reasons=[MODEL_LINE.format(p=f"{confidence:.0%}")],
        )
    )
    db.flush()


def _brain_row(db, security_id, day, score, *, run_ref=None, horizon=None, status="scored"):
    ledger.append_score(
        db, security_id=security_id, session_date=day, source="brain", score=score,
        horizon_days=horizon, run_ref=run_ref, status=status,
    )


def _daily_row(db, security_id, day, score, *, name="swing_classifier", version="v2", source="v1_scan", status="scored"):
    ledger.append_score(
        db, security_id=security_id, session_date=day, source=source, score=score,
        model_name=name, model_version=version, status=status,
    )


def _legacy(db, instrument_id, day, score, *, name="swing_classifier", version="v2", band="strong"):
    db.add(StockScore(instrument_id=instrument_id, as_of=day, score=score, band=band, model_name=name, model_version=f"{name}:{version}"))
    db.flush()


# ----------------------------------------------------------------------------------- brain line


def test_brain_line_reads_the_ledger_with_no_decisions_at_all(db_session):
    inst = instrument(db_session, "C2BRAIN1")
    sid = writer.ensure_for_instrument(db_session, inst)
    _run(db_session, "c2-r1", D1)
    _idea(db_session, "c2-r1", "OTHERSTOCK", 0.5)  # names the model for the run; says nothing about this stock
    _brain_row(db_session, sid, D1, 0.61, run_ref="c2-r1")
    _brain_row(db_session, sid, D2, 0.72)
    trail = brain_score_trail.brain_trail(db_session, "C2BRAIN1")
    assert [(t["date"], t["score"]) for t in trail] == [("2026-11-12", 0.61), ("2026-11-13", 0.72)]
    assert trail[0]["model_version"] == "swing_classifier v2"  # named by the run the row came from
    assert trail[1]["model_version"] is None  # nothing names it: never guessed


def test_a_renamed_stock_keeps_its_old_days_on_the_brain_line(db_session):
    """The audit's C2 complaint: by symbol the old days were lost; by security_id they are kept."""
    r = seed_renamed_stock(db_session, renamed_on=date(2026, 11, 14))
    _brain_row(db_session, r.security_id, D1, 0.40)  # written while it was still OLD...
    _brain_row(db_session, r.security_id, D3, 0.55)  # ...and after the rename
    _run(db_session, "c2-old", D1)
    _idea(db_session, "c2-old", r.old_symbol, 0.40)  # the stored decision is under the OLD symbol
    trail = brain_score_trail.brain_trail(db_session, r.new_symbol)
    assert [t["date"] for t in trail] == ["2026-11-12", "2026-11-16"]


def test_decisions_fill_only_days_the_ledger_lacks_and_never_double_a_run(db_session):
    inst = instrument(db_session, "C2BRAIN2")
    sid = writer.ensure_for_instrument(db_session, inst)
    for run_id, day, score in (("c2-a", D1, 0.30), ("c2-b", D2, 0.50), ("c2-c", D3, 0.70)):
        _run(db_session, run_id, day)
        _idea(db_session, run_id, "C2BRAIN2", score)
    _brain_row(db_session, sid, D2, 0.51, run_ref="c2-b")  # the ledger holds run b (a slightly different value)
    trail = brain_score_trail.brain_trail(db_session, "C2BRAIN2")
    assert [(t["date"], t["score"]) for t in trail] == [("2026-11-12", 0.30), ("2026-11-13", 0.51), ("2026-11-16", 0.70)]


def test_a_gap_in_the_ledger_is_a_gap_not_a_zero_or_a_neighbour(db_session):
    inst = instrument(db_session, "C2BRAIN3")
    sid = writer.ensure_for_instrument(db_session, inst)
    _brain_row(db_session, sid, D1, 0.61)
    _brain_row(db_session, sid, D2, None, status="missing")
    _brain_row(db_session, sid, D3, 0.62)
    assert [t["date"] for t in brain_score_trail.brain_trail(db_session, "C2BRAIN3")] == ["2026-11-12", "2026-11-16"]


def test_the_newest_revision_of_a_session_is_the_one_shown(db_session):
    inst = instrument(db_session, "C2BRAIN4")
    sid = writer.ensure_for_instrument(db_session, inst)
    _brain_row(db_session, sid, D1, 0.40)
    _brain_row(db_session, sid, D1, 0.44)  # a changed re-run: revision 2
    assert [t["score"] for t in brain_score_trail.brain_trail(db_session, "C2BRAIN4")] == [0.44]


def test_two_horizons_in_one_session_never_zigzag_the_line(db_session):
    inst = instrument(db_session, "C2BRAIN5")
    sid = writer.ensure_for_instrument(db_session, inst)
    _brain_row(db_session, sid, D1, 0.40, horizon=None)
    _brain_row(db_session, sid, D2, 0.50, horizon=None)
    _brain_row(db_session, sid, D2, 0.90, horizon=5)
    _brain_row(db_session, sid, D3, 0.80, horizon=5)
    # the newest row is a 5-day one: that horizon wins where a session has both
    assert [(t["date"], t["score"]) for t in brain_score_trail.brain_trail(db_session, "C2BRAIN5")] == [
        ("2026-11-12", 0.40), ("2026-11-13", 0.90), ("2026-11-16", 0.80),
    ]


def test_an_unrecognised_symbol_still_falls_back_to_the_decisions(db_session):
    _run(db_session, "c2-nofx", D1)
    _idea(db_session, "c2-nofx", "NOTINSECURITIES", 0.33)
    assert [(t["date"], t["score"]) for t in brain_score_trail.brain_trail(db_session, "NOTINSECURITIES")] == [("2026-11-12", 0.33)]


def test_brain_endpoint_shape_is_unchanged(client, db_session, monkeypatch):
    from swing_trade_ml.core.config import settings

    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)  # the brain's API answers only while it is on
    inst = instrument(db_session, "C2BRAINAPI")
    sid = writer.ensure_for_instrument(db_session, inst)
    _brain_row(db_session, sid, D1, 0.61)
    db_session.commit()
    resp = client.get("/api/v1/brain/score-trail/c2brainapi", headers=HEADERS)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["symbol"] == "C2BRAINAPI"
    assert set(body["score_trail"][0]) == {"date", "score", "model_version"}


# ----------------------------------------------------------------------------------- daily-check line


def test_daily_line_reads_the_ledger_and_keeps_the_endpoint_shape(client, db_session):
    inst = instrument(db_session, "C2DAILY1")
    sid = writer.ensure_for_instrument(db_session, inst)
    _daily_row(db_session, sid, D1, 0.91)
    _daily_row(db_session, sid, D2, 0.50)
    db_session.commit()
    body = client.get("/api/v1/ml/score-trail/c2daily1", headers=HEADERS).json()
    assert [(t["date"], t["score"], t["band"], t["model_version"]) for t in body["score_trail"]] == [
        ("2026-11-12", 0.91, "strong", "swing_classifier:v2"), ("2026-11-13", 0.50, "easing", "swing_classifier:v2"),
    ]
    assert body["score_band"] == "easing" and body["last_score"] == 0.50


def test_a_renamed_stock_has_one_daily_history(db_session):
    r = seed_renamed_stock(db_session, renamed_on=date(2026, 11, 14))
    _daily_row(db_session, r.security_id, D1, 0.40)
    _daily_row(db_session, r.security_id, D3, 0.60)
    assert [t["date"] for t in sh.stock_trail(db_session, r.instrument.id)] == ["2026-11-12", "2026-11-16"]


def test_legacy_rows_only_fill_days_the_ledger_lacks_and_only_for_the_same_model(db_session):
    inst = instrument(db_session, "C2DAILY2")
    sid = writer.ensure_for_instrument(db_session, inst)
    _legacy(db_session, inst.id, D1, 0.30, band="weak")  # before the ledger: same model, fills the day
    _legacy(db_session, inst.id, D2, 0.31, name="other_model", version="v1")  # another model: never mixed in
    _daily_row(db_session, sid, D2, 0.52)  # the ledger's own day
    _legacy(db_session, inst.id, D2, 0.99)  # the old table's value for a day the ledger holds: ignored
    trail = sh.stock_trail(db_session, inst.id)
    assert [(t["date"], t["score"], t["band"]) for t in trail] == [("2026-11-12", 0.30, "weak"), ("2026-11-13", 0.52, "easing")]


def test_with_no_ledger_rows_the_old_table_is_read_as_before(db_session):
    inst = instrument(db_session, "C2DAILY3")
    _legacy(db_session, inst.id, D1, 0.70, band="strong")
    trail = sh.stock_trail(db_session, inst.id)
    assert trail == [{"date": "2026-11-12", "score": 0.70, "band": "strong", "model_version": "swing_classifier:v2"}]


def test_stale_and_missing_ledger_rows_are_gaps(db_session):
    inst = instrument(db_session, "C2DAILY4")
    sid = writer.ensure_for_instrument(db_session, inst)
    _daily_row(db_session, sid, D1, 0.70)
    _daily_row(db_session, sid, D2, None, status="stale")
    _daily_row(db_session, sid, D3, None, status="missing")
    assert [t["date"] for t in sh.stock_trail(db_session, inst.id)] == ["2026-11-12"]


def test_a_backfill_copy_never_replaces_a_live_row_and_stands_in_when_alone(db_session):
    inst = instrument(db_session, "C2DAILY5")
    sid = writer.ensure_for_instrument(db_session, inst)
    _daily_row(db_session, sid, D1, 0.70)  # live scan
    _daily_row(db_session, sid, D1, 0.65, source="backfill")  # the backfill's copy of the old table, written later
    _daily_row(db_session, sid, D2, 0.50, source="backfill")  # nothing live that day
    assert [(t["date"], t["score"]) for t in sh.stock_trail(db_session, inst.id)] == [("2026-11-12", 0.70), ("2026-11-13", 0.50)]


def test_the_brains_and_research_scores_are_never_on_the_daily_line(db_session):
    inst = instrument(db_session, "C2DAILY6")
    sid = writer.ensure_for_instrument(db_session, inst)
    _brain_row(db_session, sid, D1, 0.99)
    ledger.append_score(db_session, security_id=sid, session_date=D2, source="prediction", score=0.98, horizon_days=10, model_name="td", model_version="v1")
    _daily_row(db_session, sid, D3, 0.40)
    assert [t["score"] for t in sh.stock_trail(db_session, inst.id)] == [0.40]


def test_limit_keeps_the_newest_days(db_session):
    inst = instrument(db_session, "C2DAILY7")
    sid = writer.ensure_for_instrument(db_session, inst)
    for i, day in enumerate((D1, D2, D3)):
        _daily_row(db_session, sid, day, 0.5 + i / 100)
    assert [t["date"] for t in sh.stock_trail(db_session, inst.id, limit=2)] == ["2026-11-13", "2026-11-16"]


def test_the_lines_show_the_same_days_whether_or_not_the_ledger_read_is_bounded(db_session):
    from datetime import timedelta

    inst = instrument(db_session, "C2BOUND2")
    sid = writer.ensure_for_instrument(db_session, inst)
    for i in range(80):
        day = D1 + timedelta(days=i)
        _brain_row(db_session, sid, day, 0.5 + i / 1000)
        _daily_row(db_session, sid, day, 0.5 + i / 1000)
    brain = brain_score_trail.brain_trail(db_session, "C2BOUND2", limit=30)
    daily = sh.stock_trail(db_session, inst.id, limit=30)
    assert len(brain) == 30 and brain[-1]["date"] == (D1 + timedelta(days=79)).isoformat()
    assert len(daily) == 30 and daily[0]["date"] == (D1 + timedelta(days=50)).isoformat()


def test_a_recently_scored_stock_reads_only_its_recent_window_and_shows_the_same_line(db_session, monkeypatch):
    from datetime import timedelta

    from swing_trade_ml.core.market_session import IST

    inst = instrument(db_session, "C2BOUND3")
    sid = writer.ensure_for_instrument(db_session, inst)
    today = datetime.now(IST).date()
    for i in range(200):
        _daily_row(db_session, sid, today - timedelta(days=i), 0.5 + i / 10000)
    seen = []
    real = ledger.history
    monkeypatch.setattr(ledger, "history", lambda *a, **k: seen.append(k.get("since")) or real(*a, **k))
    line = sh.stock_trail(db_session, inst.id, limit=30)
    assert seen == [today - timedelta(days=120)]  # one bounded read, no fall-back to the full history
    assert [t["date"] for t in line] == [(today - timedelta(days=i)).isoformat() for i in range(29, -1, -1)]


def test_the_band_stored_with_the_score_is_shown_not_one_recomputed_with_the_default_level(db_session):
    inst = instrument(db_session, "C2BAND1")
    sid = writer.ensure_for_instrument(db_session, inst)
    _daily_row(db_session, sid, D1, 0.52)  # the default level calls 0.52 "easing"
    _legacy(db_session, inst.id, D1, 0.52, band="strong")  # the band stored when that score was made (other level)
    _daily_row(db_session, sid, D2, 0.52)  # no stored band for this day: computed as before
    _daily_row(db_session, sid, D3, 0.52)
    _legacy(db_session, inst.id, D3, 0.99, band="weak")  # a different score: not this row's band
    trail = sh.stock_trail(db_session, inst.id)
    assert [(t["date"], t["band"]) for t in trail] == [("2026-11-12", "strong"), ("2026-11-13", "easing"), ("2026-11-16", "easing")]
