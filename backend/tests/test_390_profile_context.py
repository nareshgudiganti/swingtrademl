# ruff: noqa: E501 (long lines in test code)
"""#390 / INT-03 item 5: the stock profile carries the stored market-context record and the stock's sector as of the
latest brain run. Read from what the run stored; never recomputed per stock. Fictional data."""

from __future__ import annotations

from datetime import datetime, time, timedelta

import pytest

from identity_fixtures import instrument
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainRun
from swing_trade_ml.services import market_context, public_verdict
from swing_trade_ml.services import stock_intelligence as si
from swing_trade_ml.services.identity import writer

NOW = datetime(2026, 11, 18, 17, 0, tzinfo=IST)
RUN_AT = datetime.combine(NOW.date(), time(15, 50), tzinfo=IST)
SECTORS = [
    {
        "sector": "NIFTY IT",
        "rank": 2,
        "of_total": 15,
        "strength_20d": 0.031,
        "rotation": "leading",
        "name": "IT",
    },
    {
        "sector": "NIFTY BANK",
        "rank": 9,
        "of_total": 15,
        "strength_20d": -0.01,
        "rotation": "lagging",
        "name": "Banks",
    },
]
_ids = iter(range(391_000, 391_100))


@pytest.fixture(autouse=True)
def _fresh_cache():
    market_context._CACHE.clear()
    yield
    market_context._CACHE.clear()


def _run(
    db,
    run_id="pc-1",
    at=RUN_AT,
    mode="DEFENSIVE",
    headline="The brain waits for a second day.",
    sectors=SECTORS,
):
    run = BrainRun(
        id=run_id, kind="nightly", as_of=at, book="paper", live=True, started_at=at, status="done",
        banner_mode=mode, banner_headline=headline, finished_at=at, context={"sectors": sectors},
    )  # fmt: skip
    db.add(run)
    db.flush()
    return run


def _stock(db, symbol):
    inst = instrument(db, symbol, token=next(_ids))
    return writer.ensure_for_instrument(db, inst)


def test_profile_carries_the_stored_mode_reason_and_run_date(db_session):
    _run(db_session)
    sid = _stock(db_session, "TCS")
    got = si.detail(db_session, sid, now=NOW, include_research=False)
    mc = got["market_context"]
    assert mc["status"] == "available"
    assert (mc["mode"], mc["reason"]) == ("DEFENSIVE", "The brain waits for a second day.")
    assert mc["run_date"] == NOW.date().isoformat() and mc["run_id"] == "pc-1"
    assert mc["reconstructed"] is True and "not stored" in mc["label"]
    assert set(mc["inputs"]) == set(market_context.INPUT_NAMES)  # same record every screen reads


def test_sector_block_gives_the_stored_rank_label_and_top_flag(db_session, monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_SECTOR_GATE_TOP_N", 0)
    _run(db_session)
    sid = _stock(db_session, "TCS")
    sec = si.detail(db_session, sid, now=NOW)["sector"]
    assert sec["status"] == "ranked" and sec["sector"] == "NIFTY IT" and sec["name"] == "IT"
    assert (sec["rank"], sec["of_total"], sec["rotation"]) == (2, 15, "leading")
    assert sec["top_n"] == 5 and sec["in_top_sectors"] is True and sec["gate_on"] is False
    assert sec["run_id"] == "pc-1" and sec["run_date"] == NOW.date().isoformat()


def test_top_sector_uses_the_gate_setting_when_it_is_on(db_session, monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_SECTOR_GATE_TOP_N", 1)
    _run(db_session)
    sec = si.detail(db_session, _stock(db_session, "TCS"), now=NOW)["sector"]
    assert sec["top_n"] == 1 and sec["in_top_sectors"] is False and sec["gate_on"] is True


def test_an_unmapped_stock_says_no_sector_explicitly(db_session):
    _run(db_session)
    sid = _stock(db_session, "FICTOUNMAPPED")
    sec = si.detail(db_session, sid, now=NOW)["sector"]
    assert sec["status"] == "no_sector" and sec["sector"] is None and sec["rank"] is None
    assert sec["in_top_sectors"] is None and sec["note"]


def test_a_mapped_sector_missing_from_the_run_is_not_ranked_not_zero(db_session):
    _run(db_session, sectors=[])
    sec = si.detail(db_session, _stock(db_session, "TCS"), now=NOW)["sector"]
    assert sec["status"] == "not_ranked" and sec["sector"] == "NIFTY IT"
    assert sec["rank"] is None and sec["in_top_sectors"] is None


def test_no_run_is_an_explicit_missing_state(db_session):
    got = si.detail(db_session, _stock(db_session, "TCS"), now=NOW)
    assert got["market_context"]["status"] == "no_run" and got["market_context"]["mode"] is None
    assert got["sector"]["status"] == "no_run" and got["sector"]["rank"] is None


def test_a_run_after_the_read_time_is_not_used(db_session):
    _run(db_session, at=RUN_AT + timedelta(days=2))
    assert si.detail(db_session, _stock(db_session, "TCS"), now=NOW)["market_context"]["status"] == "no_run"


def test_a_member_never_reads_the_owners_typed_pause_text(db_session):
    typed = "Owner paused new buys: my broker is moving my account, ring Sam."
    assert public_verdict.is_owner_pause(typed)
    _run(db_session, mode="NO_NEW_TRADES", headline=typed)
    sid = _stock(db_session, "TCS")
    member = si.detail(db_session, sid, now=NOW, include_research=False)["market_context"]
    owner = si.detail(db_session, sid, now=NOW, include_research=True)["market_context"]
    assert member["reason"] == public_verdict.PUBLIC_PAUSE_LINE and "Sam" not in str(member)
    assert owner["reason"] == typed


def test_the_profile_context_carries_no_account_figures(db_session):
    _run(db_session)
    got = si.detail(db_session, _stock(db_session, "TCS"), now=NOW, include_research=False)
    text = str({"m": got["market_context"], "s": got["sector"]}).lower()
    for word in ("equity", "balance", "cash", "holding", "portfolio", "pnl"):
        assert word not in text


def test_an_unreadable_context_never_breaks_the_profile(db_session, monkeypatch):
    _run(db_session)

    def boom(*a, **k):
        raise RuntimeError("feed down")

    monkeypatch.setattr(market_context, "market_context", boom)
    got = si.detail(db_session, _stock(db_session, "TCS"), now=NOW)
    mc = got["market_context"]  # the stored mode and reason still show; only the re-read inputs are missing
    assert (mc["status"], mc["mode"]) == ("available", "DEFENSIVE")
    assert mc["inputs"] is None and mc["inputs_status"] == "unavailable"
    assert got["sector"]["status"] == "ranked"  # the sector comes from the stored table, not the feeds


def test_collection_carries_each_stocks_stored_sector_from_one_run_read(db_session, monkeypatch):
    """Discover reads the stored sector and rank from the collection: mapped -> ranked, unmapped -> no_sector."""
    monkeypatch.setattr(settings, "BRAIN_SECTOR_GATE_TOP_N", 0)
    _run(db_session)
    _stock(db_session, "TCS")
    _stock(db_session, "ZZNOSEC")
    got = si.collection(db_session, now=NOW, symbols=["TCS", "ZZNOSEC"])
    by = {s["identity"]["symbol"]: s["sector"] for s in got["stocks"]}
    assert by["TCS"]["status"] == "ranked" and (
        by["TCS"]["name"],
        by["TCS"]["rank"],
        by["TCS"]["of_total"],
    ) == ("IT", 2, 15)
    assert (
        by["ZZNOSEC"]["status"] == "no_sector"
        and by["ZZNOSEC"]["rank"] is None
        and by["ZZNOSEC"]["name"] is None
    )
    assert got["audience"] == "member"  # the same block for a member; no owner-only field


def test_collection_sector_without_a_run_is_no_run_never_a_guess(db_session):
    _stock(db_session, "TCS")
    got = si.collection(db_session, now=NOW, symbols=["TCS"])
    assert got["stocks"][0]["sector"]["status"] == "no_run" and got["stocks"][0]["sector"]["rank"] is None
