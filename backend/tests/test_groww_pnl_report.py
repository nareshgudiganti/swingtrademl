"""#715: the Groww Stocks P&L report upload. All data here is invented."""

from __future__ import annotations

import io
import zipfile
from datetime import date
from xml.sax.saxutils import escape

import pytest

from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.session import User
from swing_trade_ml.services.groww import pnl_report as rep
from swing_trade_ml.services.groww import sync as gsync

HEAD = [
    "Stock name",
    "ISIN",
    "Quantity",
    "Buy date",
    "Buy price",
    "Buy value",
    "Sell date",
    "Sell price",
    "Sell value",
    "Realised P&L",
    "Remark",
]


def trade(name, isin, sold, pnl, remark=""):
    return [name, isin, 10, "01-11-2026", 100, 1000, sold, 100 + pnl / 10, 1000 + pnl, pnl, remark]


def book(trades, start="01-01-2026", end="04-12-2026", sheet="Trade Level") -> bytes:
    rows = [
        ["Name", "Fictional Person"],
        [f"P&L Statement for stocks from {start} TO {end}"],
        ["P&L"],
        ["Realised P&L", 150],
        ["Unrealised P&L", -20],
        ["Charges"],
        ["STT", 12.5],
        ["Brokerage", 20],
        ["Total", 32.5],
        ["Realised trades"],
        HEAD,
        *trades,
        ["Unrealised trades"],
        HEAD,
        trade("NOT COUNTED LTD", "INE000Z01019", "01-12-2026", 5),
    ]
    xml = []
    for r, row in enumerate(rows, 1):
        cells = "".join(
            f'<c r="{chr(65 + i)}{r}"><v>{v}</v></c>'
            if isinstance(v, (int, float))
            else f'<c r="{chr(65 + i)}{r}" t="inlineStr"><is><t>{escape(v)}</t></is></c>'
            for i, v in enumerate(row)
            if v != ""
        )
        xml.append(f'<row r="{r}">{cells}</row>')
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{ns}" xmlns:r="{rel}"><sheets>'
            f'<sheet name="{sheet}" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        z.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Target="worksheets/sheet1.xml" Type="x"/></Relationships>',
        )
        z.writestr(
            "xl/worksheets/sheet1.xml",
            f'<worksheet xmlns="{ns}"><sheetData>{"".join(xml)}</sheetData></worksheet>',
        )
    return out.getvalue()


TWO = [
    trade("ALPHA LTD", "INE000A01011", "05-11-2026", 200),
    trade("BETA LTD", "INE000B01012", "03-12-2026", -50, "Intraday trade"),
]


def test_parse_reads_period_totals_and_realised_trades_only():
    got = rep.parse(book(TWO))
    assert (got["period_start"], got["period_end"]) == (date(2026, 1, 1), date(2026, 12, 4))
    assert (got["realised"], got["unrealised"], got["charges_total"]) == (150, -20, 32.5)
    assert got["charges"] == {"STT": 12.5, "Brokerage": 20}
    assert [t["name"] for t in got["trades"]] == ["ALPHA LTD", "BETA LTD"]  # unrealised rows left out
    assert got["trades"][1]["remark"] == "Intraday trade" and got["trades"][0]["buy_date"] == date(
        2026, 11, 1
    )
    assert "Fictional Person" not in str(got)  # the name at the top is never read into the result


@pytest.mark.parametrize("raw", [b"not a zip", book(TWO, sheet="Something else")])
def test_another_file_is_refused_in_plain_words(raw):
    with pytest.raises(rep.ReportError, match="not a Groww Stocks P&L report"):
        rep.parse(raw)


@pytest.fixture
def owner(db_session, monkeypatch):
    from swing_trade_ml.core.config import settings

    monkeypatch.setattr(settings, "REAL_ACCOUNT_USERS", "pnl-owner")
    user = User(username="pnl-owner", hashed_password="x", is_active=True, role="owner", plan="free")
    db_session.add(user)
    db_session.flush()
    monkeypatch.setattr(gsync, "owner_user_id", lambda db: user.id)
    monkeypatch.setattr(db_session, "commit", db_session.flush)
    return {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id, 'tv': 0})}"}


def _upload(client, headers, raw):
    return client.post("/api/v1/groww/pnl/upload", headers=headers, files={"file": ("r.xlsx", raw)})


def test_upload_twice_never_counts_twice_and_the_owner_reads_it_back(client, owner):
    assert client.get("/api/v1/groww/pnl", headers=owner).json() == {"file": None, "trades": []}
    assert _upload(client, owner, book(TWO)).json() == {"added": 2, "skipped": 0}
    assert _upload(client, owner, book(TWO)).status_code == 200
    body = client.get("/api/v1/groww/pnl", headers=owner).json()
    assert [t["name"] for t in body["trades"]] == ["BETA LTD", "ALPHA LTD"]  # newest sale first
    assert body["file"]["charges_total"] == 32.5 and body["file"]["trades_count"] == 2
    assert _upload(client, owner, b"nonsense").status_code == 422


def test_only_the_groww_owner(client, db_session, owner):
    other = User(username="pnl-other", hashed_password="x", is_active=True, role="member", plan="free")
    db_session.add(other)
    db_session.flush()
    hdr = {"Authorization": f"Bearer {create_access_token(other.username, {'uid': other.id, 'tv': 0})}"}
    assert client.get("/api/v1/groww/pnl", headers=hdr).status_code in (403, 404)


def test_holding_details_come_from_the_latest_complete_sync_with_its_trades(db_session):
    from datetime import UTC, datetime

    from swing_trade_ml.db.models.groww import GrowwFill, GrowwHolding, GrowwSync
    from swing_trade_ml.services.groww import details

    sync = GrowwSync(started_at=datetime.now(UTC), trigger="manual", status="complete")
    db_session.add(sync)
    db_session.flush()
    extra = {"demat_free_quantity": 8, "t1_quantity": 2, "tradable_exchanges": ["NSE", "BSE"]}
    db_session.add(
        GrowwHolding(
            sync_id=sync.id,
            isin="INE000A01011",
            trading_symbol="ALPHA",
            quantity=10,
            average_price=100,
            match_state="confirmed",
            extra=extra,
        )
    )
    at = datetime(2026, 12, 4, 4, 37, tzinfo=UTC)
    db_session.add(
        GrowwFill(
            groww_trade_id="d1",
            groww_order_id="o",
            isin="INE000A01011",
            side="BUY",
            quantity=2,
            price=101,
            traded_at=at,
            trade_date=at.date(),
        )
    )
    db_session.flush()
    got = details.for_isins(db_session, ["INE000A01011", "INE000Z01019", ""])
    assert list(got) == ["INE000A01011"]
    one = got["INE000A01011"]
    assert (one["demat_free_quantity"], one["t1_quantity"], one["pledge_quantity"]) == (8, 2, None)
    assert one["exchanges"] == ["NSE", "BSE"]
    assert one["trades"] == [{"side": "BUY", "quantity": 2, "price": 101, "at": "2026-12-04T10:07:00+05:30"}]


def test_buy_date_comes_from_the_unsold_rows_only_when_the_shares_still_add_up(db_session, owner):
    from sqlalchemy import select

    user_id = db_session.scalar(select(User.id).where(User.username == "pnl-owner"))
    rep.store(db_session, user_id=user_id, report=rep.parse(book(TWO)))  # one unsold row: 10 on 01-11-2026
    got = rep.buy_dates(db_session, user_id=user_id, held={"INE000Z01019": 10})
    assert got == {"INE000Z01019": date(2026, 11, 1)}
    assert rep.buy_dates(db_session, user_id=user_id, held={"INE000Z01019": 7}) == {}  # holding changed
    assert "open" not in rep.load(db_session, user_id=user_id)["file"]


def test_the_unsold_rows_give_a_dated_price_to_show_where_the_app_has_none(db_session, owner):
    from sqlalchemy import select

    user_id = db_session.scalar(select(User.id).where(User.username == "pnl-owner"))
    rep.store(db_session, user_id=user_id, report=rep.parse(book(TWO)))
    got = rep.report_prices(db_session, user_id=user_id)
    assert got == {"INE000Z01019": {"price": 100.5, "date": "2026-12-01"}}
