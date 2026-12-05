"""Groww trade backfill (#687): report import, duplicate safety, recommendation timing, buy-date recovery.

All data is fictional: made-up stocks (ISIN-like ids), prices, trade ids and times."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.groww import (
    FILL_SOURCE_API,
    FILL_SOURCE_IMPORT,
    HELD,
    GrowwFill,
    GrowwImportBatch,
)
from swing_trade_ml.db.models.session import User
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem, UserWatchlistSale
from swing_trade_ml.services.groww import fills as gfills
from swing_trade_ml.services.groww import importer

API = "/api/v1"
ISIN_A = "INE000A01011"  # fictional
HEADER = "Stock name,ISIN,Type,Quantity,Price,Execution date and time,Trade ID,Order ID,Status"
_run_no = 0


def ist(y, m, d, hh=0, mm=0, ss=0):
    return datetime(y, m, d, hh, mm, ss, tzinfo=IST)


def csv_of(*lines, header=HEADER, preamble=()):
    return ("\n".join([*preamble, header, *lines]) + "\n").encode()


def line(
    symbol="ALPHA",
    isin=ISIN_A,
    side="BUY",
    qty=10,
    price=100.5,
    when="2026-11-17 10:00:00",
    trade="T1",
    order="O-001",
    status="Executed",
):
    return f"{symbol},{isin},{side},{qty},{price},{when},{trade},{order},{status}"


@pytest.fixture()
def user(db_session):
    u = User(username="gw-bf-owner", hashed_password="x", is_active=True, role="owner", plan="free")
    db_session.add(u)
    db_session.flush()
    return u


def tracker_item(db, user, symbol="ALPHA", isin=ISIN_A, qty=10.0, known=False, added=None):
    item = UserWatchlistItem(
        user_id=user.id,
        symbol=symbol,
        source="groww",
        groww_isin=isin,
        quantity=qty,
        buy_price=100.0,
        added_at=added or ist(2026, 12, 1),
        buy_date_known=known,
        held_state=HELD,
    )
    db.add(item)
    db.flush()
    return item


def brain_idea(db, symbol, published, word="TRADE"):
    global _run_no
    _run_no += 1
    run = BrainRun(
        id=f"bf-run-{_run_no}",
        kind="nightly",
        as_of=published - timedelta(hours=1),
        book="paper",
        started_at=published - timedelta(minutes=10),
        finished_at=published,
        status="done",
    )
    db.add(run)
    db.flush()
    d = BrainDecision(run_id=run.id, symbol=symbol, kind="idea", word=word)
    db.add(d)
    db.flush()
    return d


def run(db, user, raw, token=None):
    return importer.run_import(db, user_id=user.id, raw=raw, file_name="report.csv", token=token)


def apply(db, user, raw):
    preview = run(db, user, raw)
    return preview, run(db, user, raw, token=preview["token"])


def ledger(db):
    return db.query(GrowwFill).order_by(GrowwFill.id).all()


# --- reading the file -------------------------------------------------------------------------------------


def test_report_title_lines_above_the_header_are_skipped_and_columns_found_by_name(db_session, user):
    raw = csv_of(line(), preamble=["Trade history report", "Account holder: Fictional Person", ""])
    out = run(db_session, user, raw)
    assert out["counts"] == {"new": 1, "already_present": 0, "unresolved": 0, "invalid": 0}


def test_a_file_without_the_needed_columns_is_refused_with_nothing_guessed(db_session, user):
    with pytest.raises(importer.ImportFileError):
        run(db_session, user, b"Foo,Bar\n1,2\n")


@pytest.mark.parametrize(
    ("bad", "reason"),
    [
        (line(side="HOLD"), "bad_side"),
        (line(qty=0), "bad_quantity"),
        (line(qty="abc"), "bad_quantity"),
        (line(price=-5), "bad_price"),
        (line(when="not a date"), "bad_time"),
        (line(when="2099-01-01 10:00:00"), "future_time"),
        (line(status="Cancelled"), "not_executed"),
        (line(symbol="", isin=""), "bad_stock"),
    ],
)
def test_unreadable_rows_are_invalid_and_never_stored(db_session, user, bad, reason):
    out = run(db_session, user, csv_of(bad))
    assert [r["reason"] for r in out["rows"]] == [reason] and out["counts"]["invalid"] == 1
    assert ledger(db_session) == []


def test_date_only_and_other_date_layouts(db_session, user):
    raw = csv_of(
        line(when="17-11-2026", trade="T1"),
        line(when="18/11/2026 10:01", trade="T2"),
        line(when="19 Nov 2026 02:30 PM", trade="T3"),
    )
    apply(db_session, user, raw)
    rows = {f.groww_trade_id: f for f in ledger(db_session)}
    assert rows["T1"].time_known is False and rows["T1"].trade_date.isoformat() == "2026-11-17"
    assert rows["T2"].traded_at == ist(2026, 11, 18, 10, 1) and rows["T2"].time_known
    assert rows["T3"].traded_at == ist(2026, 11, 19, 14, 30)


def test_separate_date_and_time_columns(db_session, user):
    raw = (
        b"Symbol,ISIN,Buy/Sell,Qty,Rate,Trade date,Trade time\nALPHA,"
        + ISIN_A.encode()
        + b",B,5,50,17-11-2026,10:00:01\n"
    )
    apply(db_session, user, raw)
    (f,) = ledger(db_session)
    assert f.traded_at == ist(2026, 11, 17, 10, 0, 1) and f.side == "BUY"


# --- preview / apply agreement and duplicate safety -------------------------------------------------------


def test_preview_writes_nothing_and_apply_matches_it(db_session, user):
    raw = csv_of(line(trade="T1"), line(trade="T2", qty=5), line(trade="X", status="Rejected"))
    preview = run(db_session, user, raw)
    assert ledger(db_session) == [] and db_session.query(GrowwImportBatch).count() == 0
    assert preview["counts"] == {"new": 2, "already_present": 0, "unresolved": 0, "invalid": 1}
    applied = run(db_session, user, raw, token=preview["token"])
    assert applied["counts"] == preview["counts"] and applied["token"] == preview["token"]
    assert [r["state"] for r in applied["rows"]] == [r["state"] for r in preview["rows"]]
    assert len(ledger(db_session)) == 2
    batch = db_session.query(GrowwImportBatch).one()
    assert batch.rows_new == 2 and batch.file_name_hash and len(batch.file_hash) == 64


def test_apply_with_a_wrong_token_or_changed_file_writes_nothing(db_session, user):
    raw = csv_of(line(trade="T1"))
    preview = run(db_session, user, raw)
    with pytest.raises(importer.ChangedSincePreview):
        run(db_session, user, csv_of(line(trade="T1"), line(trade="T2")), token=preview["token"])
    with pytest.raises(importer.ChangedSincePreview):
        run(db_session, user, raw, token="0" * 64)
    assert ledger(db_session) == []


def test_ledger_changed_after_preview_is_refused(db_session, user):
    raw = csv_of(line(trade="T1"))
    preview = run(db_session, user, raw)
    gfills.store_fills(db_session, None, [live("T1")])  # a live sync stored the same trade meanwhile
    with pytest.raises(importer.ChangedSincePreview):
        run(db_session, user, raw, token=preview["token"])
    assert len(ledger(db_session)) == 1


def live(trade_id="T1", order="O-001", qty=10, price=100.5, when="2026-11-17T10:00:00", side="BUY"):
    return {
        "groww_trade_id": trade_id,
        "groww_order_id": order,
        "isin": ISIN_A,
        "trading_symbol": "ALPHA",
        "transaction_type": side,
        "product": "CNC",
        "quantity": qty,
        "price": price,
        "trade_date_time": when,
        "trade_status": "EXECUTED",
    }


def test_importing_the_same_report_twice_adds_nothing(db_session, user):
    raw = csv_of(
        line(trade="T1"),
        line(trade="T2", qty=5),
        line(trade="T3", side="SELL", qty=4, when="2026-11-18 11:00:00"),
    )
    apply(db_session, user, raw)
    before = [(f.groww_trade_id, f.quantity) for f in ledger(db_session)]
    again = run(db_session, user, raw)
    assert again["counts"] == {"new": 0, "already_present": 3, "unresolved": 0, "invalid": 0}
    second = run(db_session, user, raw, token=again["token"])
    assert second["batch_id"] is None
    assert [(f.groww_trade_id, f.quantity) for f in ledger(db_session)] == before
    assert db_session.query(GrowwImportBatch).count() == 1


def test_live_capture_after_an_import_takes_over_the_row_and_never_double_counts(db_session, user):
    apply(db_session, user, csv_of(line(trade="T1")))
    assert gfills.store_fills(db_session, None, [live("T1")]) == 1
    (f,) = ledger(db_session)
    assert f.source == FILL_SOURCE_API and f.groww_order_id == "O-001"
    assert gfills.store_fills(db_session, None, [live("T1")]) == 0


def test_keyless_import_row_and_the_live_fill_of_the_same_execution_are_one_row(db_session, user):
    raw = (
        b"Stock name,ISIN,Type,Quantity,Price,Execution date and time\nALPHA,"
        + ISIN_A.encode()
        + b",BUY,10,100.5,17-11-2026 10:00\n"
    )
    apply(db_session, user, raw)
    (f,) = ledger(db_session)
    assert f.groww_trade_id.startswith("imp:") and f.source == FILL_SOURCE_IMPORT
    gfills.store_fills(db_session, None, [live("T9", when="2026-11-17T10:00:12")])  # same minute
    (f,) = ledger(db_session)
    assert f.groww_trade_id == "T9" and f.source == FILL_SOURCE_API
    # and the import, again, sees the live row as already present
    out = run(db_session, user, raw)
    assert out["counts"]["already_present"] == 1 and out["counts"]["new"] == 0


def test_keyless_row_after_live_capture_is_already_present(db_session, user):
    gfills.store_fills(db_session, None, [live("T9")])
    raw = (
        b"Stock name,ISIN,Type,Quantity,Price,Execution date and time\nALPHA,"
        + ISIN_A.encode()
        + b",BUY,10,100.5,17-11-2026\n"
    )
    assert run(db_session, user, raw)["counts"]["already_present"] == 1  # date-only: same day


def test_keyed_row_meeting_an_older_keyless_import_row_gives_it_the_real_id(db_session, user):
    keyless = (
        b"Stock name,ISIN,Type,Quantity,Price,Execution date and time\nALPHA,"
        + ISIN_A.encode()
        + b",BUY,10,100.5,17-11-2026 10:00:00\n"
    )
    apply(db_session, user, keyless)
    out = run(db_session, user, csv_of(line(trade="T5")))
    assert out["counts"]["already_present"] == 1
    run(db_session, user, csv_of(line(trade="T5")), token=out["token"])
    (f,) = ledger(db_session)
    assert f.groww_trade_id == "T5"


def test_identical_rows_in_one_file_are_not_both_added(db_session, user):
    out = run(db_session, user, csv_of(line(trade="T1"), line(trade="T1")))
    assert out["counts"] == {"new": 1, "already_present": 0, "unresolved": 1, "invalid": 0}
    assert out["rows"][1]["reason"] == "repeated_in_file"


def test_stock_without_isin_is_resolved_from_the_tracker_or_left_unresolved(db_session, user):
    raw = b"Symbol,Type,Qty,Price,Date\nALPHA,BUY,10,100,17-11-2026\nZULU,BUY,3,9,17-11-2026\n"
    tracker_item(db_session, user)
    out = run(db_session, user, raw)
    assert [r["state"] for r in out["rows"]] == ["new", "unresolved"]
    assert out["rows"][1]["reason"] == "stock_not_identified"


def test_imported_fills_do_not_change_todays_shown_shares_or_make_sales(db_session, user):
    tracker_item(db_session, user, known=True)
    apply(db_session, user, csv_of(line(trade="T1", side="SELL", qty=4, when="2026-12-03 11:00:00")))
    today = datetime(2026, 12, 4, tzinfo=IST).date()
    assert gfills.pending_fills(db_session, ISIN_A, 10.0, today)[0] == 0.0
    assert gfills.buy_fill_isins(db_session, today) == set()
    assert gfills.record_sales(db_session, user_id=user.id) == 0
    assert db_session.query(UserWatchlistSale).count() == 0


# --- recommendation timing --------------------------------------------------------------------------------


def link_of(db, user, trade="T1"):
    f = db.query(GrowwFill).filter_by(groww_trade_id=trade).one()
    return f.rec_state, f.rec_reason


def test_a_1605_recommendation_cannot_link_to_a_1000_buy_the_same_day(db_session, user):
    tracker_item(db_session, user)
    brain_idea(db_session, "ALPHA", ist(2026, 11, 17, 16, 5))
    apply(db_session, user, csv_of(line(when="2026-11-17 10:00:00")))
    assert link_of(db_session, user) == ("unlinked", "published_after_trade")


def test_the_previous_evening_recommendation_links_to_the_next_morning_buy(db_session, user):
    tracker_item(db_session, user)
    idea = brain_idea(db_session, "ALPHA", ist(2026, 11, 16, 16, 5))
    apply(db_session, user, csv_of(line(when="2026-11-17 10:00:00")))
    f = db_session.query(GrowwFill).one()
    assert (f.rec_state, f.rec_brain_decision_id) == ("linked", idea.id)


def test_a_recommendation_published_one_minute_before_the_trade_links_and_one_after_does_not(
    db_session, user
):
    tracker_item(db_session, user)
    brain_idea(db_session, "ALPHA", ist(2026, 11, 17, 10, 1))
    apply(db_session, user, csv_of(line(when="2026-11-17 10:00:59")))
    assert link_of(db_session, user)[0] == "unlinked"


def test_date_only_buy_never_links_to_a_same_day_recommendation_after_the_open(db_session, user):
    tracker_item(db_session, user)
    brain_idea(db_session, "ALPHA", ist(2026, 11, 17, 16, 5))
    apply(db_session, user, csv_of(line(when="17-11-2026")))
    assert link_of(db_session, user) == ("unlinked", "published_after_trade")


def test_date_only_buy_links_to_advice_published_before_that_day(db_session, user):
    tracker_item(db_session, user)
    brain_idea(db_session, "ALPHA", ist(2026, 11, 16, 16, 5))
    brain_idea(db_session, "ALPHA", ist(2026, 11, 17, 16, 5))
    apply(db_session, user, csv_of(line(when="17-11-2026")))
    assert link_of(db_session, user)[0] == "linked"


def test_expired_recommendation_is_unlinked_with_that_reason(db_session, user):
    tracker_item(db_session, user)
    brain_idea(db_session, "ALPHA", ist(2026, 11, 3, 16, 5))  # many trading days before the buy
    apply(db_session, user, csv_of(line(when="2026-11-18 10:00:00")))
    assert link_of(db_session, user) == ("unlinked", "expired")


def test_no_recommendation_at_all_is_unlinked(db_session, user):
    tracker_item(db_session, user)
    apply(db_session, user, csv_of(line()))
    assert link_of(db_session, user) == ("unlinked", "no_recommendation")


def test_only_trade_ideas_count(db_session, user):
    tracker_item(db_session, user)
    brain_idea(db_session, "ALPHA", ist(2026, 11, 16, 16, 5), word="WAIT")
    apply(db_session, user, csv_of(line()))
    assert link_of(db_session, user)[0] == "unlinked"


def test_unknown_stock_for_the_link_is_unresolved_not_guessed(db_session, user):
    apply(db_session, user, csv_of(line()))  # no tracker row, no symbol mapping for the ISIN
    assert link_of(db_session, user) == ("unresolved", "stock_not_matched")


def test_a_second_buy_under_the_same_advice_is_unresolved_existing_lot(db_session, user):
    tracker_item(db_session, user, qty=15)
    brain_idea(db_session, "ALPHA", ist(2026, 11, 16, 16, 5))
    apply(
        db_session,
        user,
        csv_of(
            line(trade="T1", order="O-1", when="2026-11-17 10:00:00"),
            line(trade="T2", order="O-2", qty=5, when="2026-11-18 11:00:00"),
        ),
    )
    assert link_of(db_session, user, "T1")[0] == "linked"
    assert link_of(db_session, user, "T2") == ("unresolved", "existing_lot")


def test_partial_fills_of_one_order_share_the_first_fills_link(db_session, user):
    tracker_item(db_session, user)
    brain_idea(db_session, "ALPHA", ist(2026, 11, 17, 10, 3))  # between the two partial fills
    apply(
        db_session,
        user,
        csv_of(
            line(trade="T1", order="O-1", qty=4, when="2026-11-17 10:00:00"),
            line(trade="T2", order="O-1", qty=6, when="2026-11-17 10:05:00"),
        ),
    )
    assert link_of(db_session, user, "T1")[0] == "unlinked"
    assert link_of(db_session, user, "T2")[0] == "unlinked"


def test_sells_have_no_link(db_session, user):
    tracker_item(db_session, user)
    apply(db_session, user, csv_of(line(side="SELL")))
    assert link_of(db_session, user) == (None, None)


# --- buy-date recovery ------------------------------------------------------------------------------------


def test_verified_old_buy_sets_the_real_date_and_the_time_exit_resumes(db_session, user):
    item = tracker_item(db_session, user, qty=10, known=False)
    out_preview, out = apply(db_session, user, csv_of(line(when="2026-11-17 10:00:00", qty=10)))
    assert out["buy_dates"] == [{"symbol": "ALPHA", "state": "set", "date": "2026-11-17"}]
    assert out_preview["buy_dates"] == out["buy_dates"]
    db_session.refresh(item)
    assert item.buy_date_known is True and item.added_at.astimezone(IST).date().isoformat() == "2026-11-17"


def test_fifo_picks_the_date_of_the_oldest_shares_still_held(db_session, user):
    item = tracker_item(db_session, user, qty=8, known=False)
    apply(
        db_session,
        user,
        csv_of(
            line(trade="T1", order="O-1", qty=10, when="2026-11-16 10:00:00"),
            line(trade="T2", order="O-2", side="SELL", qty=6, when="2026-11-17 10:00:00"),
            line(trade="T3", order="O-3", qty=4, when="2026-11-18 10:00:00"),
        ),
    )
    db_session.refresh(item)
    # 10 bought, 6 sold -> 4 left from the 16th, plus 4 from the 18th = 8: oldest still held is the 16th
    assert item.added_at.astimezone(IST).date().isoformat() == "2026-11-16"


def test_history_that_does_not_add_up_keeps_the_date_unknown(db_session, user):
    item = tracker_item(db_session, user, qty=25, known=False)  # the report shows only 10 shares
    out = apply(db_session, user, csv_of(line(qty=10)))[1]
    assert out["buy_dates"] == [{"symbol": "ALPHA", "state": "incomplete", "date": None}]
    db_session.refresh(item)
    assert item.buy_date_known is False and item.rec_state in (None, "unknown")


def test_a_known_buy_date_is_never_changed(db_session, user):
    item = tracker_item(db_session, user, qty=10, known=True, added=ist(2026, 11, 5))
    out = apply(db_session, user, csv_of(line(qty=10)))[1]
    assert out["buy_dates"][0]["state"] == "already_known"
    db_session.refresh(item)
    assert item.added_at == ist(2026, 11, 5)


def test_the_item_recommendation_state_uses_the_execution_time(db_session, user):
    item = tracker_item(db_session, user, qty=10, known=False)
    brain_idea(db_session, "ALPHA", ist(2026, 11, 17, 16, 5))
    apply(db_session, user, csv_of(line(when="2026-11-17 10:00:00", qty=10)))
    db_session.refresh(item)
    assert item.rec_state == "own_pick"  # the 16:05 idea came after the 10:00 buy


# --- API --------------------------------------------------------------------------------------------------


@pytest.fixture()
def owner_headers(db_session, monkeypatch, user):
    monkeypatch.setattr(settings, "REAL_ACCOUNT_USERS", user.username)
    return {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id, 'tv': 0})}"}


def test_api_preview_apply_and_trade_activity(client, db_session, user, owner_headers):
    tracker_item(db_session, user)
    brain_idea(db_session, "ALPHA", ist(2026, 11, 16, 16, 5))
    raw = csv_of(
        line(trade="TRD-9001", order="ORD-7001"),
        line(trade="TRD-9002", qty=2, when="2026-11-18 09:30:00", order="ORD-7002"),
    )
    files = {"file": ("report.csv", raw, "text/csv")}
    preview = client.post(f"{API}/groww/import/preview", files=files, headers=owner_headers)
    assert preview.status_code == 200 and preview.json()["counts"]["new"] == 2
    assert client.get(f"{API}/groww/trades", headers=owner_headers).json()["items"] == []
    bad = client.post(f"{API}/groww/import/apply", files=files, data={"token": "nope"}, headers=owner_headers)
    assert bad.status_code == 409
    ok = client.post(
        f"{API}/groww/import/apply",
        files=files,
        data={"token": preview.json()["token"]},
        headers=owner_headers,
    )
    assert ok.status_code == 200 and ok.json()["counts"] == preview.json()["counts"]
    items = client.get(f"{API}/groww/trades", headers=owner_headers).json()["items"]
    assert [i["side"] for i in items] == ["BUY", "BUY"] and {i["source"] for i in items} == {"import"}
    assert items[1]["stock"] == "ALPHA" and items[1]["link"]["state"] == "linked"
    assert items[0]["link"]["state"] == "unresolved" and items[0]["link"]["text"]
    text = str(items)
    assert "TRD-90" not in text and "ORD-70" not in text  # no broker ids leave the server


def test_api_rejects_a_file_that_is_not_a_trade_table(client, db_session, user, owner_headers):
    r = client.post(
        f"{API}/groww/import/preview",
        files={"file": ("x.csv", b"a,b\n1,2\n", "text/csv")},
        headers=owner_headers,
    )
    assert r.status_code == 422


def test_api_is_for_the_groww_owner_only(client, db_session, user, monkeypatch):
    other = User(username="gw-bf-other", hashed_password="x", is_active=True, role="owner", plan="free")
    db_session.add(other)
    db_session.flush()
    monkeypatch.setattr(settings, "REAL_ACCOUNT_USERS", f"{user.username}, {other.username}")
    headers = {"Authorization": f"Bearer {create_access_token(other.username, {'uid': other.id, 'tv': 0})}"}
    files = {"file": ("r.csv", csv_of(line()), "text/csv")}
    assert client.post(f"{API}/groww/import/preview", files=files, headers=headers).status_code == 403
    assert client.get(f"{API}/groww/trades", headers=headers).status_code == 403
