# ruff: noqa: E501 (long plain-English test text)
"""#390 contract rule 5: account rows are per account; identity answers "which stock", not "whose".

docs/architecture/STOCK-IDENTITY-CONTRACT.md rule 5 was specified but never tested with two accounts side by side
(REVIEW.md, "Issue #390 verification (d9)", criterion 3). Here two fictional members put the SAME stock (one
security_id) on their own lists and the tests prove:

1. Each gets their own tracking row; both rows carry the same security_id.
2. A's reads (list, tracker, sold) never return B's row, note or prices, and the reverse.
3. B can't change, remove or sell A's row of that stock; B's own changes touch only B's row.
4. The identity checks are per account: A's entry under the old symbol never blocks, or is named to, B adding the
   new symbol after a rename.
5. Shared, non-personal intelligence (the stock's tracker score history) is the same for both, and the owner's
   stock intelligence carries nobody's personal data.
6. The backfill and account deletion work per row: they never merge or remove another account's row.

Tests only; application code is not touched. Fictional symbols (ISO390*) and people only.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import func, select

from swing_trade_ml.core import bar_freshness
from swing_trade_ml.db.models.identity import ScoreLedger
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem, UserWatchlistSale
from swing_trade_ml.services import account_deletion, held_read, watchlist_identity
from swing_trade_ml.services.identity import ledger, writer
from swing_trade_ml.services.identity.consumers import security_for_symbol
from test_tenant_isolation import make_user

URL = "/api/v1/me/watchlist"


@pytest.fixture()
def pair(db_session):
    alice, a = make_user(db_session, "i390-alice")
    bob, b = make_user(db_session, "i390-bob")
    return alice, a, bob, b


def _stock(db, symbol: str, token: int):
    from identity_fixtures import instrument

    return instrument(
        db, symbol, name=f"Fixture {token} Ltd", token=token
    )  # the name never repeats the symbol


def _rows(db, symbol: str | None = None) -> dict[int, UserWatchlistItem]:
    """user_id -> that person's row (of `symbol`, when given)."""
    db.expire_all()
    q = select(UserWatchlistItem)
    if symbol:
        q = q.where(UserWatchlistItem.symbol == symbol)
    return {r.user_id: r for r in db.scalars(q)}


def _both_add(client, a, b, symbol):
    for h in (a, b):
        assert client.post(URL, json={"symbol": symbol}, headers=h).status_code == 201


# --------------------------------------------------------------------- 1. one stock, one row per account


def test_two_accounts_tracking_one_stock_get_two_rows_with_the_same_stock_id(client, db_session, pair):
    alice, a, bob, b = pair
    _stock(db_session, "ISO390A", 939_001)
    _both_add(client, a, b, "ISO390A")

    rows = _rows(db_session, "ISO390A")
    assert set(rows) == {alice.id, bob.id}
    assert rows[alice.id].id != rows[bob.id].id  # two rows, not one shared row
    sid = security_for_symbol(db_session, "ISO390A")
    assert sid is not None and rows[alice.id].security_id == rows[bob.id].security_id == sid


# --------------------------------------------------------------------- 2. reads never cross accounts


def test_each_accounts_reads_of_the_shared_stock_hold_only_their_own_row(client, db_session, pair):
    _, a, _, b = pair
    _stock(db_session, "ISO390R", 939_002)
    _both_add(client, a, b, "ISO390R")
    for headers, body in (
        (a, {"note": "alice-note-390", "buy_price": 111.11, "quantity": 3}),
        (b, {"note": "bob-note-390", "buy_price": 222.22, "quantity": 9}),
    ):
        assert client.patch(f"{URL}/ISO390R", json=body, headers=headers).status_code == 200
    assert client.post(f"{URL}/ISO390R/sold", json={"sell_price": 333.33}, headers=a).status_code == 200
    # Alice's own data is really there, so "B never sees it" below is not true only because it was never saved.
    assert "alice-note-390" in client.get(URL, headers=a).text

    mine = {"a": ("alice-note-390", "111.11", "333.33"), "b": ("bob-note-390", "222.22")}
    for me, other in (("a", "b"), ("b", "a")):
        headers = a if me == "a" else b
        for path in ("", "/tracker", "/sold"):
            text = client.get(f"{URL}{path}", headers=headers).text
            for secret in mine[other]:
                assert secret not in text, (me, path, secret)

    listed_b = client.get(URL, headers=b).json()["items"]
    assert [(i["note"], i["buy_price"], i["removed_at"]) for i in listed_b] == [
        ("bob-note-390", 222.22, None)
    ]
    assert client.get(f"{URL}/sold", headers=b).json()["items"] == []  # A's sale is not B's
    assert len(client.get(f"{URL}/sold", headers=a).json()["items"]) == 1


# --------------------------------------------------------------------- 3. writes never cross accounts


def test_b_changing_removing_and_selling_the_shared_stock_touches_only_bs_row(client, db_session, pair):
    alice, a, bob, b = pair
    _stock(db_session, "ISO390W", 939_003)
    _both_add(client, a, b, "ISO390W")
    patched = client.patch(f"{URL}/ISO390W", json={"note": "keep", "buy_price": 50, "quantity": 2}, headers=a)
    assert patched.status_code == 200

    assert client.patch(f"{URL}/ISO390W", json={"note": "bob", "buy_price": 1}, headers=b).status_code == 200
    assert client.post(f"{URL}/ISO390W/sold", json={"sell_price": 2}, headers=b).status_code == 200
    # Selling already takes the stock off B's list, so B adds it again before removing it: both really run.
    assert client.post(URL, json={"symbol": "ISO390W"}, headers=b).status_code == 201
    assert client.delete(f"{URL}/ISO390W", headers=b).status_code == 200

    rows = _rows(db_session, "ISO390W")
    assert (
        rows[alice.id].note,
        rows[alice.id].buy_price,
        rows[alice.id].quantity,
        rows[alice.id].removed_at,
    ) == (
        "keep",
        50,
        2,
        None,
    )
    assert rows[bob.id].removed_at is not None
    sales = db_session.scalars(select(UserWatchlistSale).where(UserWatchlistSale.symbol == "ISO390W")).all()
    assert [s.user_id for s in sales] == [bob.id]


def test_a_sale_by_one_member_never_changes_the_other_members_tracker_advice(client, db_session, pair):
    """Review F1: the tracker's "half already sold" comes from the caller's own sales only.

    Both bought on the same day, so a sale by A and B's holding share the same (symbol, buy day). B is up
    about 5% (past the "take half off" line) with 2 shares, so B's advice is "sell half". If A's sale leaked
    into B's read, B would be told half was already sold and the advice would drop to "hold".
    """
    _alice, a, bob, b = pair
    from test_favourite_state import _bars

    inst = _stock(db_session, "ISO390T", 939_009)
    _bars(db_session, inst, 5, bar_freshness.expected_session(datetime.now(UTC)))  # every close is 100.0
    _both_add(client, a, b, "ISO390T")
    for headers in (a, b):  # bought at 95: up 5.3% on the 100.0 close
        body = {"buy_price": 95, "quantity": 2}
        assert client.patch(f"{URL}/ISO390T", json=body, headers=headers).status_code == 200
    _rows(db_session, "ISO390T")[bob.id].held_state = "held"
    db_session.flush()

    def advice(headers):
        items = client.get(f"{URL}/tracker", headers=headers).json()["items"]
        return next(i["action"] for i in items if i["symbol"] == "ISO390T")

    before = advice(b)
    assert before is not None and before["kind"] == "sell_half" and before["shares"] == 1, before

    assert client.post(f"{URL}/ISO390T/sold", json={"sell_price": 100, "quantity": 1}, headers=a).status_code == 200
    assert len(client.get(f"{URL}/sold", headers=a).json()["items"]) == 1  # A's sale really was recorded

    assert advice(b) == before  # B's own advice is untouched by A's sale


# --------------------------------------------------------------------- 4. identity checks are per account


def test_after_a_rename_one_accounts_old_entry_never_blocks_or_is_named_to_the_other(
    client, db_session, pair
):
    alice, a, bob, b = pair
    inst = _stock(db_session, "ISO390OLD", 939_004)
    assert client.post(URL, json={"symbol": "ISO390OLD"}, headers=a).status_code == 201
    sid = _rows(db_session)[alice.id].security_id
    inst.tradingsymbol = "ISO390NEW"
    db_session.flush()

    resp = client.post(URL, json={"symbol": "ISO390NEW"}, headers=b)  # B has nothing yet: a plain add
    assert resp.status_code == 201 and "ISO390OLD" not in resp.text
    assert _rows(db_session)[bob.id].security_id == sid  # same company, B's own row

    # A's own duplicate is still refused, naming A's own entry only.
    dup = client.post(URL, json={"symbol": "ISO390NEW"}, headers=a)
    assert dup.status_code == 409 and "ISO390OLD" in dup.json()["detail"]

    assert watchlist_identity.active_row_for_security(db_session, bob.id, sid, other_than="ISO390NEW") is None
    found = watchlist_identity.active_row_for_security(db_session, alice.id, sid, other_than="ISO390NEW")
    assert found is not None and found.user_id == alice.id


# --------------------------------------------------------------------- 5. shared intelligence is the same


def test_the_stocks_score_history_is_the_same_for_both_and_carries_no_personal_data(
    client, db_session, pair, monkeypatch
):
    _, a, _, b = pair
    monkeypatch.setattr(held_read, "_reference_strategies", lambda db: {"large": object()})
    from test_favourite_state import _bars

    inst = _stock(db_session, "ISO390S", 939_005)
    session = bar_freshness.expected_session(datetime.now(UTC))
    _bars(db_session, inst, 300, session)
    sid = writer.ensure_for_instrument(db_session, inst)
    ledger.append_score(
        db_session,
        security_id=sid,
        session_date=session,
        source="tracker",
        score=0.62,
        horizon_days=5,
        model_name="ml_swing_large",
        model_version="v7",
    )
    _both_add(client, a, b, "ISO390S")
    patched = client.patch(f"{URL}/ISO390S", json={"note": "alice-private", "buy_price": 77.7}, headers=a)
    assert patched.status_code == 200

    blocks = {
        who: (
            client.get(URL, headers=h).json()["items"][0]["favourite"],
            client.get(f"{URL}/tracker", headers=h).json()["items"][0]["favourite"],
        )
        for who, h in (("a", a), ("b", b))
    }
    assert blocks["a"] == blocks["b"]  # one stock, one shared answer
    listed = blocks["a"][0]
    assert listed is not None and "security_id" not in listed
    assert "0.62" in str(listed) or listed.get("score") == pytest.approx(0.62)  # it is the ledger's score
    assert "alice-private" not in str(blocks["b"]) and "77.7" not in str(blocks["b"])

    # The ledger itself has no account column: the history is one list for the stock, whoever asks.
    assert not any(c.name in {"user_id", "account_id"} for c in ScoreLedger.__table__.columns)


def test_the_owners_stock_intelligence_carries_no_ones_personal_rows(client, db_session, pair):
    alice, a, bob, b = pair
    _, owner = make_user(db_session, "i390-owner", role="owner")
    _stock(db_session, "ISO390I", 939_006)
    _both_add(client, a, b, "ISO390I")
    for headers, body in (
        # Five digits before the point: 44.4 once matched the clock in a response ("23:10:44.487").
        (a, {"note": "alice-intel-note", "buy_price": 40044.4}),
        (b, {"note": "bob-intel-note", "buy_price": 50055.5}),
    ):
        assert client.patch(f"{URL}/ISO390I", json=body, headers=headers).status_code == 200
    sid = security_for_symbol(db_session, "ISO390I")

    resp = client.get(f"/api/v1/ml/stock-intelligence/{sid}", headers=owner)
    assert resp.status_code == 200
    for secret in ("alice-intel-note", "bob-intel-note", "40044.4", "50055.5", "i390-alice", "i390-bob"):
        assert secret not in resp.text, secret
    # D16: a plan with TradeMind may open the profile. The two accounts here are on the free plan, so they stay out
    # (403), and what a TradeMind member gets is the shared, 5D-only profile with no one's private rows in it.
    for member in (a, b):
        assert client.get(f"/api/v1/ml/stock-intelligence/{sid}", headers=member).status_code == 403
    for user in (alice, bob):
        user.plan = "pro"
    db_session.flush()
    for member in (a, b):
        shared = client.get(f"/api/v1/ml/stock-intelligence/{sid}", headers=member)
        assert shared.status_code == 200 and shared.json()["audience"] == "member"
        for secret in ("alice-intel-note", "bob-intel-note", "40044.4", "50055.5", "i390-alice", "i390-bob"):
            assert secret not in shared.text, secret


# --------------------------------------------------------------------- 6. backfill and deletion are per row


def test_the_backfill_links_each_accounts_old_row_on_its_own(db_session, pair):
    alice, _, bob, _ = pair
    inst = _stock(db_session, "ISO390B", 939_007)
    sid = writer.ensure_for_instrument(db_session, inst)
    added = datetime(2026, 11, 20, 6, 0, tzinfo=UTC)
    for user in (alice, bob):
        db_session.add(UserWatchlistItem(user_id=user.id, symbol="ISO390B", added_at=added))
    db_session.flush()

    watchlist_identity.backfill_watchlist_security_ids(db_session)

    rows = _rows(db_session, "ISO390B")
    assert set(rows) == {alice.id, bob.id} and rows[alice.id].id != rows[bob.id].id
    assert rows[alice.id].security_id == rows[bob.id].security_id == sid


def test_deleting_one_account_keeps_the_others_row_and_the_shared_history(client, db_session, pair):
    alice, a, bob, b = pair
    _stock(db_session, "ISO390D", 939_008)
    _both_add(client, a, b, "ISO390D")
    sid = security_for_symbol(db_session, "ISO390D")
    ledger.append_score(
        db_session,
        security_id=sid,
        session_date=date(2026, 12, 4),
        source="tracker",
        score=0.5,
        horizon_days=5,
    )
    history = select(func.count()).select_from(ScoreLedger).where(ScoreLedger.security_id == sid)
    before = db_session.scalar(history)

    account_deletion.anonymise(db_session, alice)
    db_session.flush()

    rows = _rows(db_session, "ISO390D")
    assert set(rows) == {bob.id} and rows[bob.id].security_id == sid and rows[bob.id].removed_at is None
    assert db_session.scalar(history) == before  # the stock's shared history is not personal data
