# ruff: noqa: E501 (long test sentences)
"""V2-M03-T02 live record: what the bot's own graded calls showed, read from `predictions`, for the owner-only Model
Registry. Two shares (all calls matched; yes calls reached the target), barrier and endpoint kept apart, waiting vs
ended-but-not-graded, distinct prediction days counted by IST day, and a range only from 20 days. Read only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import event

from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.ml import MLModel, Prediction
from swing_trade_ml.services import model_registry as svc

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 22, 10, 0, tzinfo=UTC)


def _model(db, horizon=5, name="swing_classifier", version="v1"):
    m = MLModel(name=name, version=version, algorithm="lightgbm", status="ACTIVE", prediction_horizon_days=horizon, feature_names=["a"], training_symbols=["X"])
    db.add(m)
    db.flush()
    return m


_token = [900_000]


def _inst(db):
    _token[0] += 1
    i = Instrument(instrument_token=_token[0], tradingsymbol=f"LR{_token[0]}", exchange="NSE")
    db.add(i)
    db.flush()
    return i


def _pred(db, m, inst, ts, cls=0, ok: bool | None = True, kind="barrier"):
    """ok None = not graded yet."""
    db.add(Prediction(model_id=m.id, instrument_id=inst.id, ts=ts, predicted_class=cls, probability=0.4, price_at_prediction=100.0, label_kind=kind, was_correct=ok, evaluated_at=None if ok is None else NOW, actual_return=None if ok is None else 0.01))
    db.flush()


def _days(db, m, inst, n, start=datetime(2026, 1, 5, 4, 0, tzinfo=UTC), **kw):
    for d in range(n):
        _pred(db, m, inst, start + timedelta(days=d), **kw)


def _live(db, m, now=NOW):
    return svc.live_records(db, [m], now)[m.id]


def _grp(rec, kind="barrier"):
    return next(g for g in rec["groups"] if g["label_kind"] == kind)


def test_19_distinct_days_give_counts_but_no_range(db_session):
    m, i = _model(db_session), _inst(db_session)
    _days(db_session, m, i, 19)
    g = _grp(_live(db_session, m))
    assert g["days"] == 19 and g["graded"] == 19 and g["matched"]["share"] == 1.0
    assert g["range_shown"] is False and g["matched"]["range"] is None


def test_20_distinct_days_give_a_range(db_session):
    m, i = _model(db_session), _inst(db_session)
    _days(db_session, m, i, 20)
    rec = _live(db_session, m)
    g = _grp(rec)
    assert rec["min_days"] == 20 and g["days"] == 20 and g["range_shown"] is True
    assert 0.0 < g["matched"]["range"]["low"] < g["matched"]["range"]["high"] <= 1.0


def test_many_calls_on_one_day_are_one_day(db_session):
    m = _model(db_session)
    for _ in range(30):
        _pred(db_session, m, _inst(db_session), datetime(2026, 1, 5, 4, 0, tzinfo=UTC))
    g = _grp(_live(db_session, m))
    assert g["graded"] == 30 and g["days"] == 1 and g["range_shown"] is False


def test_days_are_counted_in_ist_not_utc(db_session):
    m, i = _model(db_session), _inst(db_session)
    # 18:45 UTC on 5 Jan is 00:15 IST on 6 Jan; 03:00 UTC on 6 Jan is 08:30 IST on 6 Jan: the same IST day.
    _pred(db_session, m, i, datetime(2026, 1, 5, 18, 45, tzinfo=UTC))
    _pred(db_session, m, i, datetime(2026, 1, 6, 3, 0, tzinfo=UTC))
    # 17:00 UTC on 6 Jan is 22:30 IST on 6 Jan: still that day. 19:00 UTC on 6 Jan is 00:30 IST on 7 Jan: a new day.
    _pred(db_session, m, i, datetime(2026, 1, 6, 17, 0, tzinfo=UTC))
    _pred(db_session, m, i, datetime(2026, 1, 6, 19, 0, tzinfo=UTC))
    assert _grp(_live(db_session, m))["days"] == 2


def test_matched_share_and_yes_call_share_are_separate(db_session):
    m, i = _model(db_session), _inst(db_session)
    base = datetime(2026, 1, 5, 4, 0, tzinfo=UTC)
    rows = [(0, True)] * 6 + [(0, False)] * 2 + [(1, True)] * 1 + [(1, False)] * 3  # 12 graded, 7 matched; 4 yes calls, 1 reached
    for n, (cls, ok) in enumerate(rows):
        _pred(db_session, m, i, base + timedelta(days=n), cls=cls, ok=ok)
    g = _grp(_live(db_session, m))
    assert (g["graded"], g["matched"]["k"], g["matched"]["n"]) == (12, 7, 12)
    assert (g["yes_calls"]["n"], g["yes_calls"]["k"]) == (4, 1) and g["yes_calls"]["share"] == 0.25


def test_no_yes_calls_is_not_recorded_never_zero_percent(db_session):
    m, i = _model(db_session), _inst(db_session)
    _days(db_session, m, i, 3, cls=0, ok=True)
    g = _grp(_live(db_session, m))
    assert g["yes_calls"]["n"] == 0 and g["yes_calls"]["share"] is None and g["yes_calls"]["range"] is None


def test_barrier_and_endpoint_rows_are_never_pooled(db_session):
    m, i = _model(db_session), _inst(db_session)
    _days(db_session, m, i, 4, kind="barrier", ok=True)
    _days(db_session, m, _inst(db_session), 3, kind="endpoint", ok=False)
    rec = _live(db_session, m)
    assert [g["label_kind"] for g in rec["groups"]] == ["barrier", "endpoint"]
    assert _grp(rec, "barrier")["matched"]["share"] == 1.0 and _grp(rec, "endpoint")["matched"]["share"] == 0.0


def test_pending_rows_are_split_waiting_vs_ended_not_graded_and_never_counted_as_graded(db_session):
    m, i = _model(db_session, horizon=5), _inst(db_session)
    _pred(db_session, m, i, datetime(2026, 12, 16, 4, 0, tzinfo=UTC), ok=None)  # Wed 16 Dec: 5 sessions end Wed 23 Dec 23:59 IST
    _pred(db_session, m, i, datetime(2026, 12, 15, 4, 0, tzinfo=UTC), ok=None)  # ends Tue 22 Dec 23:59 IST: still waiting at 15:30 IST
    _pred(db_session, m, i, datetime(2026, 12, 9, 4, 0, tzinfo=UTC), ok=None)  # ended long ago, no grade stored
    g = _grp(_live(db_session, m, NOW))
    assert g["graded"] == 0 and g["waiting"] == 2 and g["ended_not_graded"] == 1
    assert g["matched"]["share"] is None  # no graded rows: "Not recorded", not 0%


def test_the_horizon_skips_a_market_holiday(db_session):
    m, i = _model(db_session, horizon=4), _inst(db_session)
    _pred(db_session, m, i, datetime(2026, 12, 21, 4, 0, tzinfo=UTC), ok=None)  # 4 sessions: 22, 23, 24, 28 Dec (25 Dec is shut)
    on_26 = datetime(2026, 12, 26, 10, 0, tzinfo=UTC)
    on_29 = datetime(2026, 12, 29, 4, 0, tzinfo=UTC)
    assert (_grp(_live(db_session, m, on_26))["waiting"], _grp(_live(db_session, m, on_26))["ended_not_graded"]) == (1, 0)
    assert (_grp(_live(db_session, m, on_29))["waiting"], _grp(_live(db_session, m, on_29))["ended_not_graded"]) == (0, 1)


def test_a_model_with_no_prediction_rows_has_no_live_record(db_session):
    m = _model(db_session)
    assert svc.live_records(db_session, [m], NOW) == {}
    assert svc.get_model(db_session, m.id)["provenance"]["live_record"] is None


def test_the_live_record_sits_under_provenance_on_the_registry_view(db_session):
    m, i = _model(db_session), _inst(db_session)
    _days(db_session, m, i, 2)
    v = svc.get_model(db_session, m.id)
    assert v["provenance"]["live_record"]["groups"][0]["graded"] == 2


def test_only_the_models_own_rows_are_counted(db_session):
    a, b, i = _model(db_session), _model(db_session, version="v2"), _inst(db_session)
    _days(db_session, a, i, 3)
    _days(db_session, b, i, 5)
    both = svc.live_records(db_session, [a, b], NOW)
    assert _grp(both[a.id])["graded"] == 3 and _grp(both[b.id])["graded"] == 5


def test_yes_calls_count_their_own_days_not_the_overall_days(db_session):
    # 20 graded days (the matched range shows) but yes calls on only 3 of them: the yes line has 3 days, so no range.
    m, i = _model(db_session), _inst(db_session)
    base = datetime(2026, 1, 5, 4, 0, tzinfo=UTC)
    for d in range(20):
        _pred(db_session, m, i, base + timedelta(days=d), cls=1 if d < 3 else 0, ok=True)
    g = _grp(_live(db_session, m))
    assert g["days"] == 20 and g["range_shown"] is True and g["matched"]["range"] is not None
    assert g["yes_calls"]["n"] == 3 and g["yes_calls"]["days"] == 3 and g["yes_calls"]["range"] is None


def test_the_reader_issues_only_selects(db_session):
    m, i = _model(db_session), _inst(db_session)
    _days(db_session, m, i, 3)
    _pred(db_session, m, i, datetime(2026, 12, 16, 4, 0, tzinfo=UTC), ok=None)
    seen: list[str] = []

    def spy(conn, cursor, statement, parameters, context, executemany):
        seen.append(statement)

    conn = db_session.get_bind()
    event.listen(conn, "before_cursor_execute", spy)
    try:
        svc.live_records(db_session, [m], NOW)
    finally:
        event.remove(conn, "before_cursor_execute", spy)
    assert seen, "the spy saw no statements, so the test proves nothing"
    assert all(s.lstrip().split(None, 1)[0].upper() == "SELECT" for s in seen)
