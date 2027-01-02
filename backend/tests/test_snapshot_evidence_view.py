# ruff: noqa: E501 (long lines in test code)
"""V2-M01-T04 R0: the read-only snapshot evidence view (what is stored about the saved inputs behind one decision).

Rules pinned here: it reads only (SELECT statements); the five states are used honestly (stored, superseded_kept,
not_kept, rebuilt, not_observed); an overwritten or deleted saved row is "not kept" with the reason in plain English,
never replaced by the newer row's values; anything unknown is "Not recorded"; the rebuilt bars are bound by the
known-at rule and labelled "rebuilt now"; the route is owner only.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time

import pytest
from sqlalchemy import event, func, select

from brain_m18_fixtures import instrument as m18_instrument
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun, FeatureSnapshot
from swing_trade_ml.db.models.market import Candle, CandleArrival, CandleCorrection
from swing_trade_ml.services import snapshot_evidence
from test_tenant_isolation import API, make_user

D1, D2, D3 = date(2026, 12, 14), date(2026, 12, 15), date(2026, 12, 16)  # Mon, Tue, Wed
OWNER = {"X-API-Key": "test-api-key"}
_tokens = iter(range(974_000, 974_900))
V1 = {"data_manifest": {"feature_set_version": "fs1"}}  # a run that recorded its feature-set version
FIVE = ["stored", "superseded_kept", "not_kept", "rebuilt", "not_observed"]


def _at(day: date, hh: int, mm: int = 0) -> datetime:
    return datetime.combine(day, time(hh, mm), tzinfo=IST)


def _ts(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=IST).astimezone(UTC)


def _run(db, run_id, day, *, hh=18, mm=0, live=True, kind="nightly", status="done", context=None):
    finished = _at(day, hh, mm + 5)
    db.add(
        BrainRun(
            id=run_id,
            kind=kind,
            as_of=_at(day, hh, mm),
            book="paper",
            live=live,
            started_at=_at(day, hh, mm),
            finished_at=finished,
            status=status,
            context=context,
        )
    )
    db.flush()


def _decision(db, run_id, symbol, word="WATCH"):
    db.add(
        BrainDecision(
            run_id=run_id, symbol=symbol, kind="idea", word=word, confidence=0.6, evidence_text="because"
        )
    )
    db.flush()


def _snap(db, symbol, day, run_id, close=100.0, feats=None, version="fs1"):
    db.add(
        FeatureSnapshot(
            symbol=symbol,
            bar_date=day,
            feature_set_version=version,
            run_id=run_id,
            close=close,
            atr_14=2.0,
            adv_inr_20=5e7,
            features=feats or {"rsi_14": 55.0},
        )
    )
    db.flush()


def _bar(db, inst, day, close=100.0, arrived=None):
    db.add(
        Candle(
            instrument_id=inst.id,
            interval="day",
            ts=_ts(day),
            open=close,
            high=close + 1,
            low=close - 1,
            close=close,
            volume=1000,
        )
    )
    if arrived is not None:
        db.add(CandleArrival(instrument_id=inst.id, interval="day", ts=_ts(day), received_at=arrived))
    db.flush()


def _correct(db, inst, day, old, new, when):
    db.add(
        CandleCorrection(
            instrument_id=inst.id,
            interval="day",
            ts=_ts(day),
            old_open=old,
            old_high=old + 1,
            old_low=old - 1,
            old_close=old,
            old_volume=1000,
            new_open=new,
            new_high=new + 1,
            new_low=new - 1,
            new_close=new,
            new_volume=1000,
            corrected_at=when,
        )
    )
    db.flush()


def _build(db, run_id, symbol):
    return snapshot_evidence.build(db, run_id, symbol)


# ------------------------------------------------------------------------------------- stored


def test_a_saved_row_of_this_run_is_stored_with_its_hash_and_the_decision(db_session):
    _run(db_session, "ev-a", D2, context={"data_manifest": {"score_model": "m1"}})
    _decision(db_session, "ev-a", "SE1", "TRADE")
    _snap(db_session, "SE1", D2, "ev-a", close=101.5)
    out = _build(db_session, "ev-a", "SE1")
    snap = out["snapshot"]
    assert snap["state"] == "stored" and snap["bar_date"] == D2.isoformat()
    assert snap["close"] == 101.5 and snap["features"] == {"rsi_14": 55.0}
    assert len(snap["content_hash"]) == 64 and snap["held_by_run_id"] == "ev-a"
    assert out["decision"]["recorded"] is True and out["decision"]["word"] == "TRADE"
    assert (
        out["run"]["id"] == "ev-a"
        and out["run"]["live"] is True
        and out["run"]["as_of_day"] == D2.isoformat()
    )
    assert out["run"]["manifest"]["recorded"] is True and out["run"]["manifest"]["data"] == {
        "score_model": "m1"
    }
    assert out["states"] == FIVE


def test_a_run_without_a_manifest_says_not_recorded(db_session):
    _run(db_session, "ev-m", D2)
    _snap(db_session, "SE2", D2, "ev-m")
    out = _build(db_session, "ev-m", "SE2")
    assert out["run"]["manifest"]["recorded"] is False and out["run"]["manifest"]["message"].startswith(
        "Not recorded"
    )
    assert out["decision"]["recorded"] is False and out["decision"]["message"].startswith("Not recorded")


def test_the_hash_is_the_same_for_the_same_content_and_differs_when_inputs_differ(db_session):
    _run(db_session, "ev-h1", D1)
    _run(db_session, "ev-h2", D2)
    _snap(db_session, "SE3", D1, "ev-h1", close=100.0)
    _snap(db_session, "SE3", D2, "ev-h2", close=100.0)
    a = _build(db_session, "ev-h1", "SE3")["snapshot"]["content_hash"]
    b = _build(db_session, "ev-h2", "SE3")["snapshot"]["content_hash"]
    assert a != b  # the bar day is part of the content
    row = db_session.scalar(select(FeatureSnapshot).where(FeatureSnapshot.run_id == "ev-h2"))
    row.close = 101.0
    db_session.flush()
    assert _build(db_session, "ev-h2", "SE3")["snapshot"]["content_hash"] != b


# ------------------------------------------------------------------------------------- fixture 1: rerun (D18)


def test_a_rerun_replaced_it_so_the_earlier_run_is_not_kept_and_shows_no_values_of_the_new_row(db_session):
    _run(db_session, "ev-ra", D2, hh=16, context=V1)
    _run(db_session, "ev-rb", D2, hh=18)
    _decision(db_session, "ev-ra", "SE4", "WATCH")
    _decision(db_session, "ev-rb", "SE4", "TRADE")
    _snap(db_session, "SE4", D2, "ev-rb", close=222.0, feats={"rsi_14": 99.0})
    a = _build(db_session, "ev-ra", "SE4")
    assert a["snapshot"]["state"] == "not_kept"
    assert a["snapshot"]["reason_code"] == "replaced_by_rerun"
    assert "later run of the same day" in a["snapshot"]["reason"]
    assert a["snapshot"]["held_by_run_id"] == "ev-rb"
    assert (
        "close" not in a["snapshot"]
        and "features" not in a["snapshot"]
        and "content_hash" not in a["snapshot"]
    )
    assert a["decision"]["word"] == "WATCH"  # the decision itself is intact
    b = _build(db_session, "ev-rb", "SE4")
    assert b["snapshot"]["state"] == "stored" and b["snapshot"]["close"] == 222.0


# ------------------------------------------------------------------------------------- fixture 2: replay


def test_a_replay_replaced_it_and_is_told_apart_from_a_live_rerun(db_session):
    _run(db_session, "ev-pa", D2, hh=18, context=V1)
    _run(db_session, "ev-pr", D2, hh=19, live=False)  # a replay stored later
    _snap(db_session, "SE5", D2, "ev-pr", close=333.0)
    out = _build(db_session, "ev-pa", "SE5")["snapshot"]
    assert out["state"] == "not_kept" and out["reason_code"] == "replaced_by_replay"
    assert "replay of this day" in out["reason"]
    assert "close" not in out
    assert _build(db_session, "ev-pr", "SE5")["snapshot"]["state"] == "stored"


# ------------------------------------------------------------------------------------- fixture 3: late correction


def test_a_late_correction_removed_it_and_the_rebuilt_bar_is_the_original_value(db_session):
    inst = m18_instrument(db_session, "SE6", next(_tokens))
    run_time = _at(D2, 18, 5)
    _bar(db_session, inst, D1, 100.0, arrived=_at(D1, 17))
    _bar(db_session, inst, D2, 105.0, arrived=_at(D2, 17))  # stored value is the corrected one
    _bar(db_session, inst, D3, 110.0, arrived=_at(D3, 17))
    _correct(db_session, inst, D2, old=100.0, new=105.0, when=_at(D3, 9))  # after the D2 run
    _run(db_session, "ev-c2", D2)  # its saved row for D2 was deleted by the correction (nothing there now)
    out = _build(db_session, "ev-c2", "SE6")
    snap = out["snapshot"]
    assert snap["state"] == "not_kept" and snap["reason_code"] == "removed_by_correction"
    assert "price correction" in snap["reason"] and D2.isoformat() in snap["reason"]
    rebuilt = out["rebuilt"]
    assert rebuilt["state"] == "rebuilt" and "rebuilt now" in rebuilt["message"].lower()
    assert (
        rebuilt["bar_date"] == D2.isoformat()
        and rebuilt["close_as_known"] == 100.0
        and rebuilt["close_now"] == 105.0
    )
    assert rebuilt["changed_since"] is True and rebuilt["known_at"] == run_time.astimezone(IST).isoformat()


def test_a_correction_made_before_the_run_does_not_make_a_missing_row_not_kept(db_session):
    inst = m18_instrument(db_session, "SE7", next(_tokens))
    _bar(db_session, inst, D2, 105.0, arrived=_at(D2, 9))
    _correct(db_session, inst, D2, old=100.0, new=105.0, when=_at(D2, 12))  # before the run at 18:05
    _run(db_session, "ev-c3", D2)
    out = _build(db_session, "ev-c3", "SE7")
    assert out["snapshot"]["state"] == "not_observed"
    assert out["rebuilt"]["close_as_known"] == 105.0  # the corrected value was already known at the run


def test_a_correction_after_the_run_is_not_applied_to_the_rebuilt_bar(db_session):
    inst = m18_instrument(db_session, "SE8", next(_tokens))
    _bar(db_session, inst, D2, 105.0, arrived=_at(D2, 9))
    _correct(db_session, inst, D2, old=100.0, new=105.0, when=_at(D2, 23))
    _run(db_session, "ev-c4", D2)
    assert _build(db_session, "ev-c4", "SE8")["rebuilt"]["close_as_known"] == 100.0


def test_a_bar_that_arrived_after_the_run_is_not_yet_arrived_and_never_shown(db_session):
    inst = m18_instrument(db_session, "SE9", next(_tokens))
    _bar(db_session, inst, D2, 105.0, arrived=_at(D2, 20))
    _run(db_session, "ev-c5", D2)
    rebuilt = _build(db_session, "ev-c5", "SE9")["rebuilt"]
    assert rebuilt["bar_state"] == "not_yet_arrived" and rebuilt["close_as_known"] is None


def test_a_replay_is_bound_at_the_end_of_its_own_day_not_at_the_time_it_ran(db_session):
    inst = m18_instrument(db_session, "SEA", next(_tokens))
    _bar(db_session, inst, D2, 105.0, arrived=_at(D2, 9))
    _correct(db_session, inst, D2, old=100.0, new=105.0, when=_at(D2, 22))  # same day, late evening
    _run(db_session, "ev-c6", D2, hh=19, live=False)  # ran later, but is bound at the end of D2
    out = _build(db_session, "ev-c6", "SEA")
    assert out["rebuilt"]["close_as_known"] == 105.0
    assert out["run"]["bound_rule"].startswith("A replay")


# ------------------------------------------------------------------------------------- not observed, and honesty


@pytest.mark.parametrize("kind", ["intraday", "why"])
def test_runs_that_do_not_save_inputs_are_not_observed(db_session, kind):
    _run(db_session, f"ev-{kind}", D2, kind=kind)
    out = _build(db_session, f"ev-{kind}", "SEB")
    assert out["snapshot"]["state"] == "not_observed" and "does not save" in out["snapshot"]["reason"]
    assert out["rebuilt"]["recorded"] is False and out["rebuilt"]["message"].startswith("Not recorded")


def test_no_saved_row_and_no_correction_is_not_observed_never_assumed_stored(db_session):
    _run(db_session, "ev-n1", D2)
    out = _build(db_session, "ev-n1", "SEC")
    assert out["snapshot"]["state"] == "not_observed"
    assert out["rebuilt"]["recorded"] is False  # no price history for the symbol at all


def test_a_row_held_by_an_older_run_means_this_run_saved_nothing(db_session):
    _run(db_session, "ev-o1", D2, hh=16)
    _run(db_session, "ev-o2", D2, hh=18)
    _snap(db_session, "SED", D2, "ev-o1")  # the earlier run's row; the later run never wrote one
    assert _build(db_session, "ev-o2", "SED")["snapshot"]["state"] == "not_observed"


def test_a_row_whose_run_was_removed_is_not_kept_not_guessed(db_session):
    _run(db_session, "ev-g1", D2, context=V1)
    _snap(db_session, "SEE", D2, None)
    snap = _build(db_session, "ev-g1", "SEE")["snapshot"]
    assert snap["state"] == "not_kept" and snap["reason_code"] == "replaced_by_unknown_run"
    assert "close" not in snap


def test_a_weekend_run_looks_at_the_last_trading_day(db_session):
    sat = date(2026, 12, 19)
    _run(db_session, "ev-w1", sat)
    _snap(db_session, "SEF", date(2026, 12, 18), "ev-w1")  # Friday
    snap = _build(db_session, "ev-w1", "SEF")["snapshot"]
    assert snap["state"] == "stored" and snap["bar_date"] == "2026-12-18"


def test_an_unknown_run_is_none(db_session):
    assert _build(db_session, "no-such-run", "X") is None


def test_every_state_returned_is_one_of_the_five_and_superseded_kept_needs_an_archive(db_session):
    _run(db_session, "ev-s1", D2)
    out = _build(db_session, "ev-s1", "SEG")
    assert out["snapshot"]["state"] in FIVE and out["snapshot"]["state"] != "superseded_kept"
    assert "archive" in out["archive"]["message"].lower() and out["archive"]["recorded"] is False


# ------------------------------------------------------------------------------------- day attribution, version


@pytest.mark.parametrize(("hh", "mm", "covered"), [(10, 0, D1), (15, 39, D1), (15, 40, D2), (18, 0, D2)])
def test_a_run_before_the_days_bar_is_final_covers_the_previous_trading_day(db_session, hh, mm, covered):
    # the same rule the run uses for the newest bar it should have (m01_quality.expected_bar_day): 15:40 IST
    inst = m18_instrument(db_session, "SEJ", next(_tokens))
    _bar(db_session, inst, D1, 100.0, arrived=_at(D1, 17))
    _run(db_session, "ev-d0", D1)
    _run(db_session, "ev-d1", D2, hh=hh, mm=mm)
    _snap(db_session, "SEJ", D1, "ev-d0")
    out = _build(db_session, "ev-d1", "SEJ")
    assert out["snapshot"]["bar_date"] == covered.isoformat()
    assert out["rebuilt"]["bar_date"] == covered.isoformat()
    assert out["run"]["as_of_day"] == D2.isoformat()


@pytest.mark.parametrize(("other_version", "state"), [("fs-old", "not_observed"), ("fs1", "not_kept")])
def test_only_a_row_of_the_runs_own_feature_set_version_replaces_it(db_session, other_version, state):
    _run(db_session, "ev-v1", D2, hh=16, context={"data_manifest": {"feature_set_version": "fs1"}})
    _run(db_session, "ev-v2", D2, hh=18)
    _snap(db_session, "SEK", D2, "ev-v2", version=other_version)
    assert _build(db_session, "ev-v1", "SEK")["snapshot"]["state"] == state


# ------------------------------------------------------------------------------------- read only, and the route


def test_the_view_only_selects_and_two_reads_are_identical(db_session):
    inst = m18_instrument(db_session, "SEH", next(_tokens))
    _bar(db_session, inst, D2, arrived=_at(D2, 9))
    _run(db_session, "ev-r1", D2)
    _snap(db_session, "SEH", D2, "ev-r1")
    before = db_session.scalar(select(func.count()).select_from(FeatureSnapshot))
    statements: list[str] = []
    engine = db_session.get_bind()

    def grab(conn, cursor, statement, *a):
        statements.append(statement.lstrip().split(None, 1)[0].upper())

    event.listen(engine, "before_cursor_execute", grab)
    try:
        first = _build(db_session, "ev-r1", "SEH")
    finally:
        event.remove(engine, "before_cursor_execute", grab)
    assert statements and set(statements) == {"SELECT"}
    assert db_session.scalar(select(func.count()).select_from(FeatureSnapshot)) == before
    assert _build(db_session, "ev-r1", "SEH") == first


def test_the_route_is_owner_only_and_validates_input(client, db_session):
    _, member = make_user(db_session, "se-member")
    _run(db_session, "ev-rt", D2)
    _snap(db_session, "SEI", D2, "ev-rt")
    url = f"{API}/ops/snapshot-evidence"
    params = {"run_id": "ev-rt", "symbol": "SEI"}
    assert client.get(url, params=params, headers=member).status_code == 403
    assert client.get(url, params=params).status_code in (401, 403)
    ok = client.get(url, params=params, headers=OWNER)
    assert (
        ok.status_code == 200
        and ok.json()["snapshot"]["state"] == "stored"
        and ok.json()["read_only"] is True
    )
    assert client.get(url, params={"run_id": "nope", "symbol": "SEI"}, headers=OWNER).status_code == 404
    assert client.get(url, params={"run_id": "ev-rt"}, headers=OWNER).status_code == 422
    assert client.get(url, headers=OWNER).status_code == 422


@pytest.mark.parametrize("method", ["post", "put", "delete", "patch"])
def test_the_route_accepts_get_only(client, method):
    r = getattr(client, method)(f"{API}/ops/snapshot-evidence", headers=OWNER)
    assert r.status_code == 405


def test_the_route_normalises_the_symbol(client, db_session):
    _run(db_session, "ev-up", D2)
    _snap(db_session, "SEL", D2, "ev-up")
    r = client.get(
        f"{API}/ops/snapshot-evidence", params={"run_id": "ev-up", "symbol": "  sel "}, headers=OWNER
    )
    assert r.status_code == 200
    assert r.json()["symbol"] == "SEL" and r.json()["snapshot"]["state"] == "stored"


def test_the_route_refuses_a_tester(client, db_session):
    _, tester = make_user(db_session, "se-tester", role="tester")
    _run(db_session, "ev-te", D2)
    r = client.get(
        f"{API}/ops/snapshot-evidence", params={"run_id": "ev-te", "symbol": "SEI"}, headers=tester
    )
    assert r.status_code == 403


def test_an_ops_service_key_cannot_read_it(client, db_session):
    from swing_trade_ml.services import service_keys

    key = service_keys.create_key(db_session, name="se-ops", scope="read_ops", created_by="o")[1]
    r = client.get(
        f"{API}/ops/snapshot-evidence", params={"run_id": "x", "symbol": "y"}, headers={"X-API-Key": key}
    )
    assert r.status_code == 403


def test_the_view_imports_no_writer_and_never_calls_the_run_or_the_frozen_stores():
    import ast
    from pathlib import Path

    src = Path(snapshot_evidence.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {
        n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)
    }
    for banned in (
        "run_brain",
        "_store_snapshots",
        "_upsert_prediction",
        "insert",
        "update",
        "delete",
        "add",
        "commit",
        "flush",
    ):
        assert banned not in names, banned


# ------------------------------------------------------------------------------------- V3-A-13


def test_the_covered_day_is_the_newest_price_the_run_recorded_not_the_clock(db_session):
    inst = m18_instrument(db_session, "SEM", next(_tokens))
    _bar(db_session, inst, D1, 100.0, arrived=_at(D1, 17))
    context = {"data_manifest": {"feature_set_version": "fs1", "latest_bar_date": D1.isoformat()}}
    _run(db_session, "ev-l1", D2, context=context)  # 18:00, but the day's price had not come in
    _run(db_session, "ev-l2", D2, hh=20, context=V1)
    _snap(db_session, "SEM", D2, "ev-l2")  # another day's row: it replaced nothing of ev-l1
    out = _build(db_session, "ev-l1", "SEM")
    assert out["snapshot"]["state"] == "not_observed"
    assert out["snapshot"]["bar_date"] == out["rebuilt"]["bar_date"] == D1.isoformat()
    assert out["rebuilt"]["close_as_known"] == 100.0


@pytest.mark.parametrize("recorded", ["soon", 20261214, None])
def test_an_unreadable_newest_price_day_falls_back_to_the_clock(db_session, recorded):
    _run(db_session, "ev-l3", D2, context={"data_manifest": {"latest_bar_date": recorded}})
    assert _build(db_session, "ev-l3", "SEN")["snapshot"]["bar_date"] == D2.isoformat()


@pytest.mark.parametrize("live", [True, False])
def test_a_run_without_a_recorded_version_blames_no_other_row(db_session, live):
    _run(db_session, "ev-x1", D2, hh=16)  # no version recorded
    _run(db_session, "ev-x2", D2, hh=18, live=live)
    _snap(db_session, "SEO", D2, "ev-x2")
    snap = _build(db_session, "ev-x1", "SEO")["snapshot"]
    assert snap["state"] == "not_observed" and snap["reason_code"] == "cause_unknown"
    assert "cannot be told" in snap["reason"]
    assert "held_by_run_id" not in snap and "close" not in snap


def test_a_replay_without_saved_inputs_says_a_replay_saves_none(db_session):
    _run(db_session, "ev-y1", D2, live=False, context=V1)
    _run(db_session, "ev-y2", D2, hh=20, context=V1)
    _snap(db_session, "SEQ", D2, "ev-y2")
    for symbol in ("SEP", "SEQ"):  # no row at all, and a later run's row
        snap = _build(db_session, "ev-y1", symbol)["snapshot"]
        assert snap["state"] == "not_observed"
        assert snap["reason"].startswith("A replay does not save model inputs")


def test_the_list_of_gaps_names_the_same_day_catch_up_run():
    assert any("catch-up run" in line for line in snapshot_evidence.NOT_RECORDED_LIST)


def test_a_symbol_of_only_spaces_is_refused(client, db_session):
    _run(db_session, "ev-sp", D2)
    r = client.get(f"{API}/ops/snapshot-evidence", params={"run_id": "ev-sp", "symbol": "   "}, headers=OWNER)
    assert r.status_code == 400
