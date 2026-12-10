"""#382 slice S1: one truthful state per favourite stock, read only.

Pure rules first (every state, order, wording), then the reader over real rows, the add/search defects,
the separation from Discover and the bot, account isolation, and the reason a scan records for a miss.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest
from sqlalchemy import select

from swing_trade_ml.api.v1.endpoints import my_watchlist as endpoint
from swing_trade_ml.brain.universe import brain_universe_live
from swing_trade_ml.core import bar_freshness
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.identity import ScoreLedger
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.session import User
from swing_trade_ml.db.models.trading import Strategy
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem
from swing_trade_ml.services import favourite_state as fs
from swing_trade_ml.services import held_read
from swing_trade_ml.services.engine import eligible_instruments
from swing_trade_ml.services.identity import ledger, writer
from swing_trade_ml.services.scan_readiness import scan_stocks

URL = "/api/v1/me/watchlist"
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)  # a Friday, 17:30 IST: Friday's session has closed
FRESH = date(2026, 12, 4)
OLD = date(2026, 11, 27)


def _facts(**kw) -> fs.Facts:
    base = {
        "is_share": True,
        "bars": 300,
        "latest_bar": FRESH,
        "model_available": True,
        "ledger": None,
        "identity_resolved": True,
    }
    base.update(kw)
    return fs.Facts(**base)


def _row(session=FRESH, status="scored", score=0.62, note=None, horizon=5) -> fs.LedgerFact:
    return fs.LedgerFact(session, status, score, "ml_swing_large", "v7", horizon, note)


# ---- pure rules ----


def test_not_a_share_wins_over_everything():
    out = fs.decide(_facts(is_share=False, bars=0, latest_bar=None, model_available=False), NOW)
    assert out["state"] == fs.NOT_A_SHARE and "not a company share" in out["text"]


def test_no_candles_is_waiting_for_data():
    out = fs.decide(_facts(bars=0, latest_bar=None), NOW)
    assert out["state"] == fs.WAITING_FOR_DATA and out["score"] is None
    assert "no price history" in out["text"]


def test_too_few_bars_is_insufficient_history_and_shows_the_count():
    out = fs.decide(_facts(bars=140), NOW)
    assert out["state"] == fs.INSUFFICIENT_HISTORY and out["bars"] == 140 and out["bars_needed"] == 260
    assert "140" in out["text"] and "260" in out["text"]


def test_exactly_the_minimum_bars_is_enough():
    assert fs.decide(_facts(bars=260), NOW)["state"] == fs.WAITING_FOR_SCAN


def test_insufficient_history_is_checked_before_stale():
    assert fs.decide(_facts(bars=140, latest_bar=OLD), NOW)["state"] == fs.INSUFFICIENT_HISTORY


def test_old_newest_bar_is_stale_and_names_the_date():
    out = fs.decide(_facts(latest_bar=OLD, ledger=_row(date(2026, 11, 27))), NOW)
    assert out["state"] == fs.STALE_DATA and "27 Nov" in out["text"] and out["score"] is None


def test_yesterdays_bar_still_awaiting_todays_is_not_stale():
    now = datetime(
        2026, 12, 4, 6, 0, tzinfo=UTC
    )  # 11:30 IST: Thursday's close is the newest finished session
    out = fs.decide(_facts(latest_bar=date(2026, 12, 3), ledger=_row(date(2026, 12, 3))), now)
    assert out["state"] == fs.ANALYZED


def test_no_active_model_is_unsupported_model():
    out = fs.decide(_facts(model_available=False), NOW)
    assert out["state"] == fs.UNSUPPORTED_MODEL and out["score"] is None


def test_enough_fresh_bars_and_no_score_yet_is_waiting_for_scan():
    out = fs.decide(_facts(), NOW)
    assert out["state"] == fs.WAITING_FOR_SCAN and "16:30" in out["text"]


def test_a_score_for_an_older_session_is_waiting_for_scan_not_analyzed():
    out = fs.decide(_facts(ledger=_row(date(2026, 12, 3))), NOW)
    assert out["state"] == fs.WAITING_FOR_SCAN and out["score"] is None


def test_a_recorded_miss_is_could_not_score_with_its_reason():
    out = fs.decide(_facts(ledger=_row(status="missing", score=None, note="model gave no score")), NOW)
    assert out["state"] == fs.COULD_NOT_SCORE and "model gave no score" in out["text"]


def test_a_miss_with_no_note_says_the_reason_was_not_recorded():
    out = fs.decide(_facts(ledger=_row(status="missing", score=None, note=None)), NOW)
    assert out["state"] == fs.COULD_NOT_SCORE and "not recorded" in out["text"]


def test_analyzed_shows_score_date_model_and_horizon_without_trade_words():
    out = fs.decide(_facts(ledger=_row()), NOW)
    assert out["state"] == fs.ANALYZED
    assert out["score"] == pytest.approx(0.62) and out["as_of"] == "2026-12-04"
    assert out["model"] == "ml_swing_large v7" and out["horizon_days"] == 5
    assert "Score 62" in out["text"] and "4 Dec" in out["text"] and "5-day view" in out["text"]
    assert "not a buy signal" in out["text"]
    for word in ("TRADE", "BUY", "WATCH", "rank"):
        assert word not in out["text"]


def test_unrecorded_horizon_is_said_not_guessed():
    out = fs.decide(_facts(ledger=_row(horizon=None)), NOW)
    assert "horizon not recorded" in out["text"] and out["horizon_days"] is None


def test_identity_pending_is_informational_and_blocks_nothing():
    out = fs.decide(_facts(identity_resolved=False), NOW)
    assert out["identity_pending"] is True and out["state"] == fs.WAITING_FOR_SCAN
    assert fs.decide(_facts(), NOW)["identity_pending"] is False


def test_no_state_is_ever_called_a_provider_failure():
    cases = [
        _facts(is_share=False),
        _facts(bars=0, latest_bar=None),
        _facts(bars=10),
        _facts(latest_bar=OLD),
        _facts(model_available=False),
        _facts(),
        _facts(ledger=_row()),
        _facts(ledger=_row(status="missing", score=None)),
    ]
    for facts in cases:
        out = fs.decide(facts, NOW)
        assert "provider" not in out["state"] and "provider" not in out["text"].lower()
        assert "security_id" not in out


# ---- the reader over real rows ----


def _user(db, name: str) -> tuple[User, dict[str, str]]:
    user = User(username=name, hashed_password="x", is_active=True, role="member", plan="free")
    db.add(user)
    db.flush()
    return user, {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id, 'tv': 0})}"}


def _instrument(db, token: int, symbol: str, **kw) -> Instrument:
    inst = Instrument(
        instrument_token=token, tradingsymbol=symbol, name=f"{symbol} Ltd", exchange="NSE", **kw
    )
    db.add(inst)
    db.flush()
    return inst


def _bars(db, inst: Instrument, n: int, last: date) -> None:
    """`n` daily bars ending on `last`, stamped IST midnight like the real ones."""
    for k in range(n):
        day = last - timedelta(days=k)
        db.add(
            Candle(
                instrument_id=inst.id,
                interval="day",
                ts=datetime(day.year, day.month, day.day, tzinfo=IST),
                open=100.0,
                high=101.0,
                low=99.0,
                close=100.0,
                volume=1000,
            )
        )
    db.flush()


def _fav(db, user: User, symbol: str) -> UserWatchlistItem:
    item = UserWatchlistItem(user_id=user.id, symbol=symbol)
    db.add(item)
    db.flush()
    return item


@pytest.fixture()
def model_on(monkeypatch):
    monkeypatch.setattr(held_read, "_reference_strategies", lambda db: {"large": object()})


@pytest.fixture()
def model_off(monkeypatch):
    monkeypatch.setattr(held_read, "_reference_strategies", lambda db: {})


def _score(db, inst: Instrument, session: date, score=0.62, status="scored", note=None) -> None:
    sid = writer.ensure_for_instrument(db, inst)
    ledger.append_score(
        db,
        security_id=sid,
        session_date=session,
        source="tracker",
        score=score,
        status=status,
        horizon_days=5,
        model_name="ml_swing_large",
        model_version="v7",
        note=note,
    )


def test_reader_gives_each_state_from_stored_data(db_session, model_on):
    user, _ = _user(db_session, "fs-reader")
    fresh = bar_freshness.expected_session(NOW)
    nothing = _instrument(db_session, 991_001, "FSNODATA")
    index = _instrument(db_session, 991_002, "FSINDEX", instrument_type="INDEX")
    young = _instrument(db_session, 991_003, "FSYOUNG")
    _bars(db_session, young, 140, fresh)
    old = _instrument(db_session, 991_004, "FSOLD")
    _bars(db_session, old, 300, OLD)
    ready = _instrument(db_session, 991_005, "FSREADY")
    _bars(db_session, ready, 300, fresh)
    done = _instrument(db_session, 991_006, "FSDONE")
    _bars(db_session, done, 300, fresh)
    _score(db_session, done, fresh)
    missed = _instrument(db_session, 991_007, "FSMISSED")
    _bars(db_session, missed, 300, fresh)
    _score(db_session, missed, fresh, score=None, status="missing", note="model gave no score")
    items = [
        _fav(db_session, user, i.tradingsymbol) for i in (nothing, index, young, old, ready, done, missed)
    ]

    got = fs.read_states(db_session, items, now=NOW)

    assert {s: b["state"] for s, b in got.items()} == {
        "FSNODATA": fs.WAITING_FOR_DATA,
        "FSINDEX": fs.NOT_A_SHARE,
        "FSYOUNG": fs.INSUFFICIENT_HISTORY,
        "FSOLD": fs.STALE_DATA,
        "FSREADY": fs.WAITING_FOR_SCAN,
        "FSDONE": fs.ANALYZED,
        "FSMISSED": fs.COULD_NOT_SCORE,
    }
    assert got["FSDONE"]["score"] == pytest.approx(0.62)
    assert got["FSYOUNG"]["bars"] == 140
    assert all("security_id" not in b for b in got.values())


def test_reader_without_a_model_says_unsupported(db_session, model_off):
    user, _ = _user(db_session, "fs-nomodel")
    inst = _instrument(db_session, 991_011, "FSNOMODEL")
    _bars(db_session, inst, 300, bar_freshness.expected_session(NOW))
    got = fs.read_states(db_session, [_fav(db_session, user, "FSNOMODEL")], now=NOW)
    assert got["FSNOMODEL"]["state"] == fs.UNSUPPORTED_MODEL


def test_reader_marks_identity_pending_until_the_stock_has_an_identity(db_session, model_on):
    user, _ = _user(db_session, "fs-ident")
    inst = _instrument(db_session, 991_021, "FSIDENT")
    _bars(db_session, inst, 300, bar_freshness.expected_session(NOW))
    item = _fav(db_session, user, "FSIDENT")
    assert fs.read_states(db_session, [item], now=NOW)["FSIDENT"]["identity_pending"] is True
    writer.ensure_for_instrument(db_session, inst)
    assert fs.read_states(db_session, [item], now=NOW)["FSIDENT"]["identity_pending"] is False


def test_reader_ignores_other_sources_ledger_rows(db_session, model_on):
    """A scan or brain row is not the favourite tracker's score: only `tracker` rows count."""
    user, _ = _user(db_session, "fs-source")
    inst = _instrument(db_session, 991_031, "FSSRC")
    fresh = bar_freshness.expected_session(NOW)
    _bars(db_session, inst, 300, fresh)
    sid = writer.ensure_for_instrument(db_session, inst)
    ledger.append_score(db_session, security_id=sid, session_date=fresh, source="v1_scan", score=0.9)
    got = fs.read_states(db_session, [_fav(db_session, user, "FSSRC")], now=NOW)
    assert got["FSSRC"]["state"] == fs.WAITING_FOR_SCAN


def test_removed_items_get_no_state(db_session, model_on):
    user, _ = _user(db_session, "fs-removed")
    _instrument(db_session, 991_041, "FSREM")
    item = _fav(db_session, user, "FSREM")
    item.removed_at = datetime.now(UTC)
    assert fs.read_states(db_session, [item], now=NOW) == {}


# ---- the routes ----


def test_list_and_tracker_carry_the_state_block_without_security_id(client, db_session, model_on):
    _, me = _user(db_session, "fs-routes")
    inst = _instrument(db_session, 991_051, "FSROUTE")
    _bars(db_session, inst, 140, bar_freshness.expected_session(datetime.now(UTC)))
    assert client.post(URL, json={"symbol": "FSROUTE"}, headers=me).status_code == 201

    listed = client.get(URL, headers=me).json()["items"][0]
    tracked = client.get(f"{URL}/tracker", headers=me).json()["items"][0]
    for block in (listed["favourite"], tracked["favourite"]):
        assert block["state"] == fs.INSUFFICIENT_HISTORY and block["bars"] == 140
        assert "security_id" not in block
    assert "security_id" not in listed and "security_id" not in tracked


def test_a_removed_stock_has_no_state_on_the_list(client, db_session, model_on):
    _, me = _user(db_session, "fs-routes-rm")
    _instrument(db_session, 991_052, "FSROUTERM")
    client.post(URL, json={"symbol": "FSROUTERM"}, headers=me)
    client.delete(f"{URL}/FSROUTERM", headers=me)
    assert client.get(URL, headers=me).json()["items"][0]["favourite"] is None


def test_index_rows_cannot_be_searched_or_added(client, db_session):
    _, me = _user(db_session, "fs-index")
    _instrument(db_session, 991_061, "FSNIFTY", instrument_type="INDEX")
    _instrument(db_session, 991_062, "FSNIFTYCO", instrument_type="EQ")
    hits = [h["symbol"] for h in client.get(f"{URL}/search?q=FSNIFTY", headers=me).json()]
    assert hits == ["FSNIFTYCO"]
    r = client.post(URL, json={"symbol": "FSNIFTY"}, headers=me)
    assert r.status_code == 422 and "index" in r.json()["detail"].lower()
    assert client.get(URL, headers=me).json()["items"] == []
    assert client.post(URL, json={"symbol": "FSNIFTYCO"}, headers=me).status_code == 201


def test_two_first_time_adds_at_once_return_the_existing_row(client, db_session, monkeypatch):
    """The loser of the race finds the row already there: the same row back, not a 500."""
    user, me = _user(db_session, "fs-race")
    _instrument(db_session, 991_071, "FSRACE")
    winner = _fav(db_session, user, "FSRACE")
    real = endpoint._mine
    calls = {"n": 0}

    def blind_first(db, who, symbol):
        calls["n"] += 1
        return None if calls["n"] == 1 else real(db, who, symbol)

    monkeypatch.setattr(endpoint, "_mine", blind_first)
    r = client.post(URL, json={"symbol": "FSRACE"}, headers=me)
    assert r.status_code == 201, r.text
    assert r.json()["symbol"] == "FSRACE" and r.json()["removed_at"] is None
    rows = (
        db_session.execute(select(UserWatchlistItem).where(UserWatchlistItem.user_id == user.id))
        .scalars()
        .all()
    )
    assert [x.id for x in rows] == [winner.id]


def test_re_adding_still_resets_added_at(client, db_session):
    """Owner decision D6 is pending: the re-add behaviour is deliberately unchanged."""
    user, me = _user(db_session, "fs-readd")
    _instrument(db_session, 991_081, "FSREADD")
    client.post(URL, json={"symbol": "FSREADD"}, headers=me)
    item = db_session.execute(
        select(UserWatchlistItem).where(UserWatchlistItem.user_id == user.id)
    ).scalar_one()
    item.added_at = datetime(2026, 1, 1, tzinfo=UTC)
    client.delete(f"{URL}/FSREADD", headers=me)
    client.post(URL, json={"symbol": "FSREADD"}, headers=me)
    db_session.refresh(item)
    assert item.removed_at is None and item.added_at.year == datetime.now(UTC).year


def test_adding_a_favourite_changes_nothing_in_discover_or_the_bot(client, db_session, model_on):
    _, me = _user(db_session, "fs-separate")
    plain = _instrument(db_session, 991_091, "FSSEP")
    _bars(db_session, plain, 300, bar_freshness.expected_session(datetime.now(UTC)))
    other = _instrument(db_session, 991_092, "FSBOT", is_watchlisted=True)
    strategy = Strategy(
        name="fs_sep_strategy", strategy_type="ml_swing", mode="paper", is_active=True, symbols=["FSBOT"]
    )
    db_session.add(strategy)
    db_session.flush()

    def snapshot():
        return (
            brain_universe_live(db_session),
            dict(scan_stocks(db_session)),
            [i.tradingsymbol for i in eligible_instruments(db_session, strategy)],
            list(strategy.symbols),
            {i.tradingsymbol: i.is_watchlisted for i in (plain, other)},
        )

    before = snapshot()
    assert client.post(URL, json={"symbol": "FSSEP"}, headers=me).status_code == 201
    client.get(URL, headers=me)
    client.get(f"{URL}/tracker", headers=me)
    db_session.expire_all()
    assert snapshot() == before
    assert "FSSEP" not in before[0] and "FSSEP" not in before[1].values()


def test_nobody_sees_another_persons_favourites_or_their_states(client, db_session, model_on):
    _, a = _user(db_session, "fs-iso-a")
    _, b = _user(db_session, "fs-iso-b")
    inst = _instrument(db_session, 991_101, "FSISO")
    _bars(db_session, inst, 140, bar_freshness.expected_session(datetime.now(UTC)))
    client.post(URL, json={"symbol": "FSISO"}, headers=a)
    assert client.get(URL, headers=b).json()["items"] == []
    assert client.get(f"{URL}/tracker", headers=b).json()["items"] == []
    mine = client.get(f"{URL}/tracker", headers=a).json()["items"]
    assert [i["symbol"] for i in mine] == ["FSISO"] and mine[0]["favourite"][
        "state"
    ] == fs.INSUFFICIENT_HISTORY


# ---- the reason a scan records for a miss ----


class _NoScoreModel:
    def min_bars_required(self):
        return 260

    def evaluate(self, df, instrument, db):
        return None


def _scan_with(monkeypatch, bars: int):
    import swing_trade_ml.ml.dataset as dataset
    import swing_trade_ml.strategies as strategies

    monkeypatch.setattr(
        held_read, "_reference_strategies", lambda db: {"large": Strategy(name="ref", params={})}
    )
    monkeypatch.setattr(strategies, "get_strategy", lambda strategy: _NoScoreModel())
    monkeypatch.setattr(dataset, "load_candles", lambda *a, **k: pd.DataFrame({"close": [100.0] * bars}))


def _tracker_note(db, inst: Instrument) -> str | None:
    sid = writer.ensure_for_instrument(db, inst)
    row = db.scalars(
        select(ScoreLedger).where(ScoreLedger.security_id == sid, ScoreLedger.source == "tracker")
    ).one()
    assert row.status == "missing" and row.score is None
    return row.note


@pytest.mark.parametrize(
    ("bars", "expected"),
    [(0, "no price history"), (140, "too few bars: 140 of 260"), (300, "model gave no score")],
)
def test_a_favourite_the_scan_cannot_score_gets_its_reason_in_the_ledger(
    db_session, monkeypatch, bars, expected
):
    user, _ = _user(db_session, f"fs-note-{bars}")
    inst = _instrument(db_session, 991_200 + bars, f"FSNOTE{bars}")
    _bars(db_session, inst, 1, bar_freshness.expected_session(datetime.now(UTC)))
    _fav(db_session, user, inst.tradingsymbol)
    _scan_with(monkeypatch, bars)

    assert held_read.score_tracked_stocks(db_session) == 0  # nothing scored: scoring itself is unchanged
    assert _tracker_note(db_session, inst) == expected


def test_a_renamed_stock_shows_the_state_of_its_new_symbol_through_its_stock_id(db_session, model_on):
    """The row was saved as FSRENA; the stock is now FSRENB. The saved symbol no longer names a share, but the
    row's stock id does, so the state must be the one the new symbol has (not "not a share")."""
    user, _ = _user(db_session, "fs-renamed")
    inst = _instrument(db_session, 991_051, "FSRENA")
    _bars(db_session, inst, 300, bar_freshness.expected_session(NOW))
    sid = writer.ensure_for_instrument(db_session, inst)
    inst.tradingsymbol = "FSRENB"
    db_session.flush()
    writer.set_symbol(db_session, sid, "FSRENB", date(2026, 12, 2))
    old = _fav(db_session, user, "FSRENA")
    old.security_id = sid
    new = _fav(db_session, _user(db_session, "fs-renamed2")[0], "FSRENB")
    got = fs.read_states(db_session, [old], now=NOW)["FSRENA"]
    assert got["state"] != fs.NOT_A_SHARE
    assert got["state"] == fs.read_states(db_session, [new], now=NOW)["FSRENB"]["state"] == fs.WAITING_FOR_SCAN


def test_a_row_without_a_stock_id_still_resolves_by_its_symbol(db_session, model_on):
    user, _ = _user(db_session, "fs-noid")
    inst = _instrument(db_session, 991_061, "FSNOID")
    _bars(db_session, inst, 300, bar_freshness.expected_session(NOW))
    assert fs.read_states(db_session, [_fav(db_session, user, "FSNOID")], now=NOW)["FSNOID"]["state"] == fs.WAITING_FOR_SCAN
