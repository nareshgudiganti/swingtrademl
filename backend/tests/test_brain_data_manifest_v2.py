"""V2-M01-T02 slice N2: data manifest v2 keys (bars, feeds, corrections, price basis), as_of-bounded.

The known-at rule: for a replay (live=False) nothing first known after the run's as_of may shape the manifest.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time

from sqlalchemy import event, text

from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain import data_manifest as dm
from swing_trade_ml.brain.context import BrainContext
from swing_trade_ml.brain.modules.m01_quality.quality import IST
from swing_trade_ml.db.models.brain import BrainRun
from swing_trade_ml.db.models.feeds import DailyDelivery
from swing_trade_ml.db.models.market import Candle, CandleArrival, CandleCorrection, Instrument

SYM = "N2STOCK"
D1, D2, D3 = date(2026, 12, 14), date(2026, 12, 15), date(2026, 12, 16)
V2_KEYS = (
    "manifest_version",
    "price_basis",
    "price_source",
    "bars",
    "feeds_latest_created_at",
    "corrections_since_previous_live_run",
    "corrections_known_by_as_of",
)


def _ts(day: date) -> datetime:
    return datetime.combine(day, time(0, 0), tzinfo=IST).astimezone(UTC)


def _at(day: date, hh: int, mm: int = 0) -> datetime:
    return datetime.combine(day, time(hh, mm), tzinfo=IST).astimezone(UTC)


def _instrument(db, symbol=SYM, token=990001) -> Instrument:
    inst = Instrument(instrument_token=token, tradingsymbol=symbol, exchange="NSE", is_active=True)
    db.add(inst)
    db.flush()
    return inst


def _bar(db, inst, day, received_at, close=100.0):
    db.add(
        Candle(
            instrument_id=inst.id,
            interval="day",
            ts=_ts(day),
            open=close,
            high=close,
            low=close,
            close=close,
            volume=10,
        )
    )
    if received_at is not None:
        db.add(CandleArrival(instrument_id=inst.id, interval="day", ts=_ts(day), received_at=received_at))


def _correction(db, inst, day, corrected_at):
    db.add(
        CandleCorrection(
            instrument_id=inst.id, interval="day", ts=_ts(day),
            old_open=1, old_high=1, old_low=1, old_close=1, old_volume=1,
            new_open=2, new_high=2, new_low=2, new_close=2, new_volume=2,
            corrected_at=corrected_at,
        )
    )  # fmt: skip


def _manifest(db, *, as_of, live, symbols=(SYM,), kind="nightly", run_id="n2-run"):
    req = c.RunRequest(run_id=run_id, kind=kind, as_of=as_of, universe=tuple(symbols), live=live)
    return dm.build_data_manifest(db, req, BrainContext(request=req, reader=None))


def test_a_live_manifest_has_the_v2_keys(db_session):
    inst = _instrument(db_session)
    _bar(db_session, inst, D1, _at(D1, 18))
    _bar(db_session, inst, D2, _at(D2, 18))
    db_session.flush()
    now = _at(D3, 9)
    m = _manifest(db_session, as_of=now, live=True)

    assert m["manifest_version"] == 2
    assert m["price_basis"] == "as_traded" and m["price_source"] == "kite_historical"
    assert m["bars"] == {
        "latest_bar_date": D2.isoformat(),
        "latest_received_at": _at(D2, 18).isoformat(),
        "bars_without_arrival_count": 0,
        "bars_arrived_after_as_of_count": 0,
    }
    assert set(m["feeds_latest_created_at"]) == {"delivery", "bulk and block deals", "FII/DII flows"}
    assert m["corrections_since_previous_live_run"] is None  # no earlier live run
    assert m["corrections_known_by_as_of"] is None  # replays only
    for old in (
        "feature_set_version",
        "universe_snapshot_date",
        "connectors",
        "score_model",
        "policy",
        "as_of",
    ):
        assert old in m  # the existing keys stay


def test_a_replay_manifest_ignores_everything_known_after_its_as_of(db_session):
    inst = _instrument(db_session)
    _bar(db_session, inst, D1, _at(D1, 18))
    _bar(db_session, inst, D2, _at(D3, 10))  # the D2 bar only reached us the next morning: late
    _correction(db_session, inst, D1, _at(D2, 9))  # before the replay's as_of
    _correction(db_session, inst, D1, _at(D3, 9))  # after it
    db_session.add(DailyDelivery(symbol=SYM, series="EQ", trade_date=D1, delivery_pct=40.0))
    db_session.flush()
    db_session.execute(
        text("UPDATE daily_delivery SET created_at = :t"), {"t": _at(D3, 12)}
    )  # loaded after as_of
    as_of = _at(D2, 23, 59)

    m = _manifest(db_session, as_of=as_of, live=False)

    assert m["bars"]["latest_bar_date"] == D2.isoformat()  # what the reader sees (event-at) ...
    assert m["bars"]["bars_arrived_after_as_of_count"] == 1  # ... and the manifest says it was not yet known
    assert m["bars"]["latest_received_at"] is None
    assert m["corrections_known_by_as_of"] == 1
    assert m["corrections_since_previous_live_run"] is None
    assert m["feeds_latest_created_at"]["delivery"] is None


def test_the_v2_keys_of_a_replay_do_not_change_after_later_data_arrives(db_session):
    inst = _instrument(db_session)
    _bar(db_session, inst, D1, _at(D1, 18))
    db_session.flush()
    as_of = _at(D1, 23, 59)
    before = _manifest(db_session, as_of=as_of, live=False)

    _bar(db_session, inst, D2, _at(D2, 18))
    _correction(db_session, inst, D1, _at(D2, 9))
    db_session.add(DailyDelivery(symbol=SYM, series="EQ", trade_date=D1, delivery_pct=40.0))
    db_session.flush()
    db_session.execute(text("UPDATE daily_delivery SET created_at = :t"), {"t": _at(D2, 20)})
    after = _manifest(db_session, as_of=as_of, live=False)

    # The new keys do not move. (The older `connectors` key is event-at and is not part of N2.)
    assert {k: after[k] for k in V2_KEYS} == {k: before[k] for k in V2_KEYS}


def test_a_live_manifest_counts_corrections_since_the_previous_live_run(db_session):
    inst = _instrument(db_session)
    _bar(db_session, inst, D1, _at(D1, 18))
    db_session.add(
        BrainRun(
            id="n2-prev",
            kind="nightly",
            as_of=_at(D1, 18),
            book="paper",
            live=True,
            status="done",
            started_at=_at(D2, 18),
        )
    )
    _correction(db_session, inst, D1, _at(D2, 9))  # before the previous run: not counted
    _correction(db_session, inst, D1, _at(D3, 8))  # after it
    db_session.flush()

    m = _manifest(db_session, as_of=_at(D3, 9), live=True, run_id="n2-now")

    assert m["corrections_since_previous_live_run"] == 1
    assert m["corrections_known_by_as_of"] is None


def test_a_key_that_fails_is_none_and_the_manifest_still_builds(db_session, monkeypatch):
    inst = _instrument(db_session)
    _bar(db_session, inst, D1, _at(D1, 18))
    db_session.flush()

    def boom(db, *a, **k):
        db.execute(text("SELECT * FROM table_that_does_not_exist"))

    monkeypatch.setattr(dm, "_bars_record", boom)
    m = _manifest(db_session, as_of=_at(D2, 9), live=True)

    assert m["bars"] is None
    assert m["manifest_version"] == 2 and m["feeds_latest_created_at"] is not None
    assert db_session.execute(text("SELECT 1")).scalar() == 1  # the failed key did not poison the transaction


def test_the_signature_is_unchanged_and_an_empty_universe_is_fine(db_session):
    req = c.RunRequest(run_id="n2-x", kind="intraday", as_of=_at(D2, 11), universe=(), live=True)
    m = dm.build_data_manifest(
        db_session, req, BrainContext(request=req, reader=None)
    )  # positional, as service.py calls it
    assert m["bars"] is None and m["manifest_version"] == 2


def test_the_queries_do_not_grow_with_the_universe(db_session):
    insts = [_instrument(db_session, f"N2S{i}", 990100 + i) for i in range(5)]
    for inst in insts:
        _bar(db_session, inst, D1, _at(D1, 18))
    db_session.flush()
    counts = []
    engine = db_session.get_bind()

    def count(symbols):
        n = []
        listener = lambda *a, **k: n.append(1)  # noqa: E731
        event.listen(engine, "before_cursor_execute", listener)
        try:
            _manifest(db_session, as_of=_at(D2, 9), live=True, symbols=symbols)
        finally:
            event.remove(engine, "before_cursor_execute", listener)
        return len(n)

    counts = [count(("N2S0",)), count(tuple(f"N2S{i}" for i in range(5)))]
    assert counts[0] == counts[1]
