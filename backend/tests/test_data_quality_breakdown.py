"""#771: data quality split into named components beside M01's single score (fictional data only).

M01 is trial-frozen; these tests pin its score (characterization) and prove the components add up to it."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pandas as pd
import pytest

from swing_trade_ml.brain.modules.m01_quality.quality import IST, PENALTY, assess_bars, is_trading_day
from swing_trade_ml.brain.reader import DatedReader
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.holidays import is_trading_holiday
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.session import User
from swing_trade_ml.services import data_quality_breakdown as dq

FRI = date(2026, 9, 25)
MON = date(2026, 9, 28)


# One bar 30% higher with a consistent high and low: a jump, but not an impossible bar.
_SPIKE = {(-5, "open"): 130.0, (-5, "high"): 131.0, (-5, "low"): 129.0, (-5, "close"): 130.0}


def _days_ending(last: date, n: int) -> list[date]:
    days, d = [], last
    while len(days) < n:
        if d.weekday() < 5 and not is_trading_holiday(d):
            days.append(d)
        d -= timedelta(days=1)
    return sorted(days)


def _bars(last: date = MON, n: int = 250, edits: dict | None = None) -> pd.DataFrame:
    df = pd.DataFrame(
        {
            "day": _days_ending(last, n),
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.0,
            "volume": 1000.0,
        }
    )
    for (i, col), value in (edits or {}).items():
        df.loc[len(df) + i if i < 0 else i, col] = value
    return df


def _assert_same_messages(b: dq.QualityBreakdown, q, bars: pd.DataFrame) -> None:
    """Rule by rule, the components say exactly what M01 says (same sentences; no clamping involved)."""
    said = sorted(d for c in b.components for d in c.details)
    if bars.empty:  # one 'no data' sentence, repeated under each component
        said = sorted(set(said))
    assert said == sorted(q.issues)


def _by_name(b: dq.QualityBreakdown) -> dict[str, dq.Component]:
    return {c.name: c for c in b.components}


def _breakdown(bars: pd.DataFrame, expected: date = MON, actions: set | None = None, **kw):
    return dq.breakdown_for_bars("ABC", bars, expected, actions or set(), **kw)


# ------------------------------------------------------------------ one component at a time


def test_a_clean_fresh_stock_has_every_component_ok_and_a_reason():
    b = _breakdown(_bars())
    assert [c.name for c in b.components] == list(dq.COMPONENT_NAMES)
    assert all(c.ok and c.score == 1.0 and c.penalty == 0.0 and c.reason for c in b.components)
    assert (b.score, b.fresh) == (1.0, True)


def test_freshness_names_a_stale_price():
    b = _breakdown(_bars(last=FRI), expected=MON)  # one trading day behind
    c = _by_name(b)[dq.FRESHNESS]
    assert (c.ok, c.penalty, c.score) == (False, PENALTY["behind_1"], 0.5)
    assert "25 Sep 2026" in c.reason and "1 trading day old" in c.reason
    assert all(x.ok for x in b.components if x.name != dq.FRESHNESS)


def test_freshness_two_or_more_days_behind_costs_more():
    c = _by_name(_breakdown(_bars(last=date(2026, 9, 24)), expected=MON))[dq.FRESHNESS]
    assert c.penalty == PENALTY["behind_2plus"]


def test_freshness_wording_follows_the_awaiting_contract():
    as_of = datetime(2026, 9, 28, 5, 0, tzinfo=UTC)  # 10:30 IST Monday: Monday's bar is not due yet
    c = _by_name(_breakdown(_bars(last=FRI), expected=MON, as_of=as_of))[dq.FRESHNESS]
    assert c.reason.startswith("Waiting for today's price")
    assert c.penalty == PENALTY["behind_1"]  # wording only, the penalty is the same


def test_completeness_names_short_history():
    c = _by_name(_breakdown(_bars(n=100)))[dq.COMPLETENESS]
    assert (c.ok, c.penalty) == (False, PENALTY["short_history"])
    assert "Only 100 days of history" in c.reason


def test_completeness_names_a_gap_in_recent_prices():
    bars = _bars()
    bars = bars.drop(index=range(len(bars) - 20, len(bars) - 10)).reset_index(drop=True)  # ten missing days
    c = _by_name(_breakdown(bars))[dq.COMPLETENESS]
    assert c.penalty == PENALTY["gap"] and "gap of" in c.reason


def test_plausibility_names_zero_volume():
    c = _by_name(_breakdown(_bars(edits={(-1, "volume"): 0.0})))[dq.PLAUSIBILITY]
    assert (c.ok, c.penalty) == (False, PENALTY["zero_volume"])
    assert "Zero trading volume" in c.reason


def test_plausibility_names_a_missing_latest_close_and_total_is_capped_like_m01():
    bars = _bars(edits={(-1, "close"): float("nan")})
    b = _breakdown(bars)
    c = _by_name(b)[dq.PLAUSIBILITY]
    assert not c.ok and "missing or not a valid price" in c.reason
    assert b.total_penalty == 1.0 and b.score == 0.0 and not b.fresh


def test_consistency_names_an_impossible_bar():
    c = _by_name(_breakdown(_bars(edits={(-3, "high"): 90.0})))[dq.CONSISTENCY]  # high below low
    assert (c.ok, c.penalty) == (False, PENALTY["impossible"])
    assert "impossible price bar" in c.reason


def test_corporate_action_integrity_names_an_unexplained_jump():
    bars = _bars(edits=_SPIKE)  # +30% then back
    c = _by_name(_breakdown(bars))[dq.CA_INTEGRITY]
    assert (c.ok, c.penalty) == (False, PENALTY["spike"])
    assert "no split or bonus on record" in c.reason


def test_a_jump_on_a_recorded_split_day_is_explained():
    bars = _bars(edits=_SPIKE)
    day = bars.loc[len(bars) - 5, "day"]
    b = _breakdown(bars, actions={day, bars.loc[len(bars) - 4, "day"]})
    assert _by_name(b)[dq.CA_INTEGRITY].ok


def test_no_price_data_fails_every_component_with_one_clear_reason():
    b = _breakdown(_bars().iloc[0:0])
    assert b.score == 0.0 and not b.fresh
    assert all(not c.ok and c.reason == "No price data for this stock." for c in b.components)


def test_source_confidence_and_cross_source_are_listed_as_not_measured():
    names = [n["name"] for n in _breakdown(_bars()).not_measured]
    assert names == ["source_confidence", "cross_source_agreement"]
    assert all(
        "one price source" in n["reason"] or "only one price source" in n["reason"]
        for n in _breakdown(_bars()).not_measured
    )
    assert not {"source_confidence", "cross_source_agreement"} & {
        c.name for c in _breakdown(_bars()).components
    }


# ------------------------------------------------------------------ characterization: M01 stays identical


def _scenarios():
    return {
        "clean": (_bars(), MON, set()),
        "behind_1": (_bars(last=FRI), MON, set()),
        "behind_2plus": (_bars(last=date(2026, 9, 23)), MON, set()),
        "short": (_bars(n=100), MON, set()),
        "zero_volume": (_bars(edits={(-2, "volume"): 0.0}), MON, set()),
        "impossible": (_bars(edits={(-3, "high"): 90.0}), MON, set()),
        "spike": (_bars(edits=_SPIKE), MON, set()),
        "bad_close": (_bars(edits={(-1, "close"): 0.0}), MON, set()),
        "stale_short_spike": (_bars(last=FRI, n=100, edits=_SPIKE), MON, set()),
        "everything": (
            _bars(
                last=date(2026, 9, 22),
                n=90,
                edits={(-2, "volume"): 0.0, (-4, "high"): 80.0, (-6, "close"): 140.0},
            ),
            MON,
            set(),
        ),
        "empty": (_bars().iloc[0:0], MON, set()),
    }


# What M01's single score is today. If M01 ever changes, this table is what the owner must approve.
M01_PINNED_SCORES = {
    "clean": 1.0,
    "behind_1": 0.5,
    "behind_2plus": 0.2,
    "short": 0.7,
    "zero_volume": 0.8,
    "impossible": 0.7,
    "spike": 0.7,
    "bad_close": 0.0,
    "stale_short_spike": 0.0,  # 0.5 + 0.3 + 0.3 penalty
    "everything": 0.0,
    "empty": 0.0,
}


@pytest.mark.parametrize("name", sorted(M01_PINNED_SCORES))
def test_the_single_m01_score_is_unchanged(name):
    bars, expected, actions = _scenarios()[name]
    q = assess_bars("ABC", bars, expected, actions)
    assert q.score == M01_PINNED_SCORES[name]
    b = dq.breakdown_for_bars("ABC", bars, expected, actions)
    assert (b.score, b.fresh, b.last_bar_date) == (q.score, q.fresh, q.last_bar_date)


@pytest.mark.parametrize("name", sorted(M01_PINNED_SCORES))
def test_components_add_up_to_exactly_m01s_score(name):
    bars, expected, actions = _scenarios()[name]
    b = dq.breakdown_for_bars("ABC", bars, expected, actions)
    assert round(max(0.0, 1.0 - b.total_penalty), 4) == b.score
    # and every problem M01 reports is explained by some component
    q = assess_bars("ABC", bars, expected, actions)
    assert bool(q.issues) == any(not c.ok for c in b.components)
    _assert_same_messages(b, q, bars)


def test_m01_penalty_table_is_pinned():
    assert PENALTY == {
        "behind_1": 0.5,
        "behind_2plus": 0.8,
        "short_history": 0.3,
        "gap": 0.2,
        "spike": 0.3,
        "zero_volume": 0.2,
        "impossible": 0.3,
    }


# ------------------------------------------------------------------ point in time, through the DatedReader


def _add_bars(db, symbol: str, token: int, last: date, n: int = 240) -> None:
    inst = Instrument(
        instrument_token=token, tradingsymbol=symbol, exchange="NSE", is_watchlisted=True, is_active=True
    )
    db.add(inst)
    db.flush()
    d, added = last, 0
    while added < n:
        if is_trading_day(d):
            ts = datetime.combine(d, time(0, 0), tzinfo=IST).astimezone(UTC)  # IST midnight, like Kite
            db.add(
                Candle(
                    instrument_id=inst.id,
                    interval="day",
                    ts=ts,
                    open=100,
                    high=101,
                    low=99,
                    close=100,
                    volume=1_000_000,
                )
            )
            added += 1
        d -= timedelta(days=1)
    db.flush()


def test_a_replay_sees_no_bar_after_as_of(db_session):
    _add_bars(db_session, "DQBPIT", 995101, FRI)
    db_session.commit()
    past = datetime(2026, 9, 18, 12, 0, tzinfo=UTC)  # 17:30 IST, after that day's ingest
    b = dq.breakdown_at(DatedReader(db_session, as_of=past, live=True), "DQBPIT", past)
    assert b.last_bar_date == "2026-09-18" and b.fresh
    assert b.as_of == past.isoformat()
    assert all(c.ok for c in b.components)
    now = datetime(2026, 9, 25, 12, 0, tzinfo=UTC)
    assert (
        dq.breakdown_at(DatedReader(db_session, as_of=now, live=True), "DQBPIT", now).last_bar_date
        == "2026-09-25"
    )


def test_the_breakdown_never_writes(db_session):
    _add_bars(db_session, "DQBRO", 995102, FRI)
    db_session.commit()
    before = db_session.query(Candle).count()
    as_of = datetime(2026, 9, 25, 12, 0, tzinfo=UTC)
    dq.breakdown_at(DatedReader(db_session, as_of=as_of, live=True), "DQBRO", as_of)
    assert not db_session.new and not db_session.dirty and db_session.query(Candle).count() == before


# ------------------------------------------------------------------ the owner-only read


HEADERS = {"X-API-Key": "test-api-key"}


def test_owner_can_read_the_breakdown_and_it_matches_the_service(client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    _add_bars(db_session, "DQBAPI", 995103, FRI)
    db_session.commit()
    as_of = "2026-09-25T18:29:00+00:00"  # 23:59 IST: a past replay time must be the end of its India-time day (D7)
    r = client.get("/api/v1/brain/data-quality/dqbapi", params={"as_of": as_of}, headers=HEADERS)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["symbol"] == "DQBAPI" and body["score"] == 1.0 and body["fresh"] is True
    assert [c["name"] for c in body["components"]] == list(dq.COMPONENT_NAMES)
    assert [n["name"] for n in body["not_measured"]] == ["source_confidence", "cross_source_agreement"]


def test_the_breakdown_is_not_open_without_credentials(client, monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    assert client.get("/api/v1/brain/data-quality/ANY").status_code in (401, 403)


# ------------------------------------------------------------------ boundaries: each rule right at its edge

_ALL_DAYS = _days_ending(MON, 400)


def _with_gap(missing: int, a_back: int, n: int = 250) -> pd.DataFrame:
    """`n` bars with `missing` trading days absent right after the bar `a_back` from the end."""
    full = _ALL_DAYS[-(n + missing) :]
    k = n + 1 - a_back
    days = full[:k] + full[k + missing :]
    assert len(days) == n
    return pd.DataFrame(
        {"day": days, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1000.0}
    )


def _step_up(back: int, factor: float = 1.3) -> pd.DataFrame:
    """Price steps up once, on the bar `back` from the end, and stays there (one move, no move back)."""
    px = 100.0 * factor
    edits = {}
    for i in range(-back, 0):
        edits.update({(i, "open"): px, (i, "high"): px + 1, (i, "low"): px - 1, (i, "close"): px})
    return _bars(edits=edits)


# name -> (bars, the components that must be flagged). One side of each edge flags, the other side does not.
BOUNDARIES = {
    "gap of 3 days is fine": (_with_gap(2, 60), set()),
    "gap of 4 days is flagged": (_with_gap(3, 60), {dq.COMPLETENESS}),
    "gap of 4 days, just outside the 60-bar window": (_with_gap(3, 61), set()),
    "spike of 19% is fine": (_step_up(10, 1.19), set()),
    "spike of 21% is flagged": (_step_up(10, 1.21), {dq.CA_INTEGRITY}),
    "spike 20 bars back is flagged": (_step_up(20), {dq.CA_INTEGRITY}),
    "spike 21 bars back is not looked at": (_step_up(21), set()),
    "zero volume 5 bars back is flagged": (_bars(edits={(-5, "volume"): 0.0}), {dq.PLAUSIBILITY}),
    "zero volume 6 bars back is not looked at": (_bars(edits={(-6, "volume"): 0.0}), set()),
    "impossible bar 20 bars back is flagged": (_bars(edits={(-20, "high"): 90.0}), {dq.CONSISTENCY}),
    "impossible bar 21 bars back is not looked at": (_bars(edits={(-21, "high"): 90.0}), set()),
    "219 bars of history is short": (_bars(n=219), {dq.COMPLETENESS}),
    "220 bars of history is enough": (_bars(n=220), set()),
}


@pytest.mark.parametrize("name", sorted(BOUNDARIES))
def test_each_rule_flags_exactly_at_its_edge_and_matches_m01_message_for_message(name):
    bars, flagged = BOUNDARIES[name]
    q = assess_bars("ABC", bars, MON, set())
    b = dq.breakdown_for_bars("ABC", bars, MON, set())
    assert {c.name for c in b.components if not c.ok} == flagged
    assert bool(q.issues) == bool(flagged)  # M01 itself sees the same edge
    assert (b.score, b.fresh) == (q.score, q.fresh)
    assert round(1.0 - b.total_penalty, 4) == b.score
    _assert_same_messages(b, q, bars)


def test_a_jump_of_exactly_twenty_percent_cannot_be_built_in_floating_point():
    """close 120 after 100 is 0.19999999999999996, and no pair of prices gives exactly 0.2 (1.2 is not exact),
    so '>' versus '>=' on the spike limit cannot be told apart by data. Just under and over are pinned."""
    assert 120.0 / 100.0 - 1 < 0.20
    assert _by_name(_breakdown(_step_up(10, 1.2)))[dq.CA_INTEGRITY].ok
    assert not _by_name(_breakdown(_step_up(10, 1.2000001)))[dq.CA_INTEGRITY].ok


# ------------------------------------------------------------------ who may read it


def _as(db, username: str, role: str) -> dict[str, str]:
    user = User(username=username, hashed_password="x", is_active=True, role=role, plan="free")
    db.add(user)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id, 'tv': 0})}"}


@pytest.mark.parametrize("role", ["member", "tester"])
def test_members_and_testers_are_refused(client, db_session, monkeypatch, role):
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    r = client.get("/api/v1/brain/data-quality/ANY", headers=_as(db_session, f"dq-{role}", role))
    assert r.status_code == 403


def test_a_stock_with_no_bars_is_not_available_not_zero(client, db_session, monkeypatch):
    """No price bars at all is a missing read (null), never 0.0; a stock with only old bars keeps its real score."""
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    as_of = "2026-09-25T18:29:00+00:00"  # 23:59 IST: a past replay time must be the end of its India-time day (D7)
    r = client.get("/api/v1/brain/data-quality/DQNOBARS", params={"as_of": as_of}, headers=HEADERS)
    assert r.status_code == 200 and r.json() is None
    _add_bars(db_session, "DQOLDBARS", 995104, FRI - timedelta(days=7))
    db_session.commit()
    old = client.get("/api/v1/brain/data-quality/DQOLDBARS", params={"as_of": as_of}, headers=HEADERS).json()
    assert old is not None and old["last_bar_date"] and old["score"] is not None
