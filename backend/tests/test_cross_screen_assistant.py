# ruff: noqa: E501, F811 (plain-English test text; pytest fixtures are imported then used as arguments)
"""V2-M02-T06, assistant part (TM-054): the explainer and the screens tell one story about a stock.

Over HTTP, with the fictional stock, clock and stored rows of test_cross_screen_evidence.py. Each stock line of an
answer is read back (company name, word, window, day, score, source id) and compared with what the owner's stock
read, the evidence report and the timeline show for the same rows. A member sees none of it.

The explainer's own rules (refusals, citations, limits, its switch) are in test_assistant_ask.py and
test_assistant_evaluation.py and are not repeated here."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from identity_fixtures import seed_renamed_stock
from swing_trade_ml.api.v1.endpoints import assistant as ep
from swing_trade_ml.core.config import settings
from swing_trade_ml.db.models.brain import BrainHorizonDecision, BrainRun
from swing_trade_ml.db.models.session import User
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem
from swing_trade_ml.services import ai_limits as lim
from swing_trade_ml.services import horizon_records as hr
from swing_trade_ml.services.identity import writer
from test_ai_limits_and_redaction import FakeRedis
from test_cross_screen_evidence import (  # noqa: F401
    BRAIN_SCORE,
    LATER,
    STOCK,
    _brain_run,
    _events,
    _get,
    _grade,
    _keys,
    _sources,
    _timeline,
    _views,
    _world,
    _write_later_rows,
    api,
    member,
    models,
    owner,
)
from test_evidence_report import _stamp
from test_s4_stock_intelligence import D1, D2, D3, HORIZONS, NOW, _as, _bar, _ficto, _record

ASK = "/api/v1/assistant/ask"

_BRAIN_LINE = re.compile(r"As of (.+?), the stored nightly run marked (\S+) (\w+) for the (\d+)-day window\.")
_RECORD_LINE = re.compile(r"As of (.+?), the (\d+)-day research record for (\S+) stored the word (\w+)\.")
_SCORE_LINE = re.compile(r"Its model score then was (\d+) out of 100")
_MODE_LINE = re.compile(r"As of (.+?), the stored nightly run had the market mode (\w+)\.")


@pytest.fixture()
def say(api, monkeypatch):
    """Ask the explainer (switched on, the fixtures' clock, a fake counter) and return its reply."""
    clock = {"now": NOW}
    monkeypatch.setattr(settings, "ALLOW_ASSISTANT", True)
    monkeypatch.setattr(ep, "_now", lambda: clock["now"])
    monkeypatch.setattr(ep, "_limiter", lambda: lim.Limiter(FakeRedis))

    def _say(question: str, headers, *, now: datetime = NOW) -> dict:
        clock["now"] = now
        r = api.post(ASK, json={"question": question}, headers=headers)
        assert r.status_code == 200, r.text
        return r.json()

    return _say


def _iso(day: str) -> str:
    return datetime.strptime(day, "%d %b %Y").date().isoformat()


def _lines(body: dict) -> dict[int, dict]:
    """{window in days: what the answer says about it}, every value read from the answer's own words and sources."""
    assert body["status"] == "answered", body
    days = {s["id"]: s["as_of"] for s in body["sources"]}
    out: dict[int, dict] = {}
    for s in body["sentences"]:
        kind, _, rest = s["source"].partition(":")
        if m := _BRAIN_LINE.fullmatch(s["text"]):
            run_id, row_id = rest.rsplit(":", 1)
            line = {
                "line": "brain",
                "day": _iso(m[1]),
                "symbol": m[2],
                "word": m[3],
                "run_id": run_id,
                "id": int(row_id),
            }
            window = int(m[4])
        elif m := _RECORD_LINE.fullmatch(s["text"]):
            line = {
                "line": "record",
                "day": _iso(m[1]),
                "symbol": m[3],
                "word": m[4],
                "run_id": None,
                "id": int(rest),
            }
            window = int(m[2])
        else:
            continue
        assert kind == line["line"] and window not in out
        assert days[s["source"]] == line["day"]  # the source list carries the same day as the sentence
        scores = [
            m[1]
            for t in body["sentences"]
            if t["source"] == s["source"] and (m := _SCORE_LINE.match(t["text"]))
        ]
        out[window] = {**line, "score": int(scores[0]) if scores else None}
    return out


def _expected(stock: dict) -> dict[int, dict]:
    """The same facts as the owner's stock read holds them: the Brain line of a window when there is one, else its
    research record (which the explainer gives without a score)."""
    out = {}
    symbol = stock["identity"]["symbol"]
    for window, block in stock["horizons"].items():
        brain, record = block.get("brain_latest"), block["latest"]
        item = brain or record
        if item is None:
            continue
        out[int(window)] = {
            "line": "brain" if brain else "record",
            "day": item["session_date"],
            "symbol": symbol,
            "word": item["word"] if brain else item["decision"],
            "run_id": item["provenance"]["run_id"] if brain else None,
            "id": item["provenance"]["id"],
            "score": round(item["score"] * 100) if brain else None,
        }
    return out


# ------------------------------------------------------------------------------------------------------- golden


def test_the_answer_says_what_the_stock_page_report_and_timeline_show(say, api, db_session, models, owner):
    inst, sid, hd = _world(db_session, models)
    run = db_session.get(BrainRun, hd.run_id)
    run.banner_mode, run.banner_headline = "DEFENSIVE", "Careful market: breadth is weak."
    db_session.flush()
    stock, row, trail, report = _views(api, owner, sid, inst.tradingsymbol)
    body = say(f"Why is {inst.tradingsymbol} on WATCH?", owner)
    lines = _lines(body)

    assert set(lines) == set(HORIZONS)  # nothing is left out
    assert lines == _expected(stock) == _expected(row)
    assert lines[5] == {
        "line": "brain", "day": D3.isoformat(), "symbol": inst.tradingsymbol, "word": "WATCH",
        "run_id": hd.run_id, "id": hd.id, "score": round(BRAIN_SCORE * 100),
    }  # fmt: skip
    assert body["as_of"] == D3.isoformat()

    # the same stored rows in the evidence report and the timeline
    assert {lines[5]["id"]} == _keys(_sources(report)["brain_decision"])
    timeline = _timeline(api, owner, sid)
    assert set(_events(timeline, "brain_horizon_decision", day=D3)) == {lines[5]["id"]}
    for window in (10, 15):
        assert set(_events(timeline, "horizon_record", day=D3, horizon=window)) == {lines[window]["id"]}
    # the score line rounds to the same number
    [point] = [p for p in trail["score_trail"] if p["date"] == D3.isoformat()]
    assert round(point["score"] * 100) == lines[5]["score"]

    # the market mode, in a stock answer and on its own
    market = stock["market_context"]
    assert (market["mode"], market["run_id"]) == ("DEFENSIVE", hd.run_id)
    for reply in (body, say("What is the market mode today?", owner)):
        [(day, mode, source)] = [
            (m[1], m[2], s["source"]) for s in reply["sentences"] if (m := _MODE_LINE.fullmatch(s["text"]))
        ]
        assert (_iso(day), mode, source) == (market["run_date"], market["mode"], f"run:{market['run_id']}")


def test_a_stock_with_nothing_stored_is_empty_on_the_page_and_in_the_answer(
    say, api, db_session, models, owner
):
    other, _, _ = _world(db_session, models)  # a finished run exists, about another stock
    inst, sid = _ficto(db_session, models, horizons=())
    stock = _get(api, f"{STOCK}/{sid}", owner)
    assert _expected(stock) == {}
    body = say(f"Why is {inst.tradingsymbol} on WATCH?", owner)
    assert body["status"] == "unsupported" and body["sources"] == [] and body["sentences"] == []
    assert other.tradingsymbol not in body["answer"]


def test_a_missing_window_is_not_borrowed_from_another(say, api, db_session, models, owner):
    _world(db_session, models)
    inst, sid = _ficto(db_session, models, horizons=(10, 15))
    _stamp(db_session)
    lines = _lines(say(f"Why is {inst.tradingsymbol} on TRADE?", owner))
    assert set(lines) == {10, 15}
    assert lines == _expected(_get(api, f"{STOCK}/{sid}", owner))


def test_a_question_that_names_the_wrong_word_still_gets_the_stored_one(say, api, db_session, models, owner):
    inst, sid, _ = _world(db_session, models)
    lines = _lines(say(f"Why is {inst.tradingsymbol} on TRADE?", owner))
    assert lines[5]["word"] == "WATCH" and lines == _expected(_get(api, f"{STOCK}/{sid}", owner))


# ------------------------------------------------------------------------------------------------------- cutoff


def test_the_answer_and_the_page_use_the_same_cutoff(say, api, db_session, models, owner):
    inst, sid, hd = _world(db_session, models)
    later_run, new_records, _ = _write_later_rows(db_session, models, inst, sid)  # known only at LATER
    question = f"Why is {inst.tradingsymbol} on WATCH?"

    before = _lines(say(question, owner))
    assert before == _expected(_get(api, f"{STOCK}/{sid}", owner, as_known_at=NOW.isoformat()))
    assert before[5]["run_id"] == hd.run_id

    # asked again once the later run has finished, the answer moves with the page
    after = _lines(say(question, owner, now=LATER))
    assert after == _expected(_get(api, f"{STOCK}/{sid}", owner, as_known_at=LATER.isoformat()))
    assert after[5]["run_id"] == later_run and after[5]["score"] == 12

    # and asked at that later time about the earlier day, it is the earlier line again
    past = _lines(
        say(
            f"Why was {inst.tradingsymbol} on WATCH on {D3.isoformat()}?",
            owner,
            now=LATER + timedelta(days=1),
        )
    )
    end_of_day = datetime(D3.year, D3.month, D3.day, 23, 59, 59, tzinfo=NOW.tzinfo)
    assert past == _expected(_get(api, f"{STOCK}/{sid}", owner, as_known_at=end_of_day.isoformat())) == before
    assert not {x["id"] for x in past.values() if x["line"] == "record"} & new_records


# ------------------------------------------------------------------------------------------------------- rename


def test_a_renamed_stock_is_one_company_in_the_answer_and_on_the_page(say, api, db_session, models, owner):
    r = seed_renamed_stock(db_session, renamed_on=D2)
    for day in (D1, D2, D3):
        _bar(db_session, r.instrument, day)
        symbol = r.old_symbol if day == D1 else r.new_symbol
        hr.save_record(db_session, _record(symbol, 5, day, 0.5), security_id=r.security_id, model_id=models[5].id, scan_key=f"h5:{day}")  # fmt: skip
    _brain_run(db_session, r.instrument)
    _stamp(db_session)
    stock = _get(api, f"{STOCK}/{r.security_id}", owner)
    lines = _lines(say(f"Why is {r.new_symbol} on WATCH?", owner))
    assert lines == _expected(stock) and lines[5]["symbol"] == r.new_symbol

    timeline = _timeline(api, owner, r.security_id)
    assert (timeline["security_id"], timeline["symbol"]) == (r.security_id, r.new_symbol)
    assert set(_events(timeline, "brain_horizon_decision", day=D3)) == {lines[5]["id"]}


def test_a_symbol_that_changed_hands_never_mixes_two_companies(say, api, db_session, models, owner):
    first, first_id, _ = _world(db_session, models)
    symbol = first.tradingsymbol
    _second, second_id = _ficto(db_session, models, horizons=(10,))
    taken_on = D3 + timedelta(days=1)
    writer.set_symbol(db_session, first_id, f"{symbol}OLD", taken_on)
    writer.set_symbol(db_session, second_id, symbol, taken_on)
    _stamp(db_session)

    now = LATER  # the day the symbol belongs to the second company
    assert _get(api, f"{STOCK}/resolve/{symbol}", owner, on=taken_on.isoformat())["security_id"] == second_id
    ids = {x["id"] for x in _lines(say(f"Why is {symbol} on TRADE?", owner, now=now)).values()}
    theirs = _expected(_get(api, f"{STOCK}/{second_id}", owner, as_known_at=now.isoformat()))
    others = _expected(_get(api, f"{STOCK}/{first_id}", owner, as_known_at=now.isoformat()))
    assert ids == {x["id"] for x in theirs.values()} and theirs and others
    assert not ids & {x["id"] for x in others.values()}


# ------------------------------------------------------------------------------------------------------ privacy


def test_nobody_but_the_owner_gets_any_of_it_from_the_explainer(say, api, db_session, models, member):
    """The member is on a plan with TradeMind and may open the stock page itself: only the explainer refuses."""
    inst, sid, hd = _world(db_session, models)
    assert api.get(f"{STOCK}/{sid}", headers=member).status_code == 200
    question = {"question": f"Why is {inst.tradingsymbol} on WATCH?"}
    for headers, status in ((member, 403), (_as(db_session, "x1-ask-tester", "tester"), 403), ({}, 401)):
        r = api.post(ASK, json=question, headers=headers)
        assert r.status_code == status and set(r.json()) == {"detail"}
        for text in (inst.tradingsymbol, "WATCH", hd.run_id, str(round(BRAIN_SCORE * 100))):
            assert text not in r.text, text


def test_the_answer_has_no_outcome_live_book_or_other_account(say, api, db_session, models, owner):
    """What the owner's other screens hold and the explainer must not say, even to the owner."""
    inst, sid, hd = _world(db_session, models)
    _grade(db_session, hd)
    at = NOW - timedelta(minutes=30)
    db_session.add(BrainRun(id="x1-live", kind="nightly", as_of=at, book="live", live=True, started_at=at, finished_at=at, status="done", banner_mode="NO_NEW_TRADES", banner_headline="x1-live-headline"))  # fmt: skip
    db_session.flush()
    db_session.add(BrainHorizonDecision(run_id="x1-live", symbol=inst.tradingsymbol, horizon_days=5, prediction_id="x1-live:5", state="decided", state_reason="x", word="AVOID", score=0.31, policy_code="p", target_pct=0.08, stop_pct=0.04))  # fmt: skip
    _as(db_session, "x1-other", "member")
    other_id = db_session.scalar(select(User.id).where(User.username == "x1-other"))
    db_session.add(UserWatchlistItem(user_id=other_id, symbol=inst.tradingsymbol, note="x1-other-private", buy_price=4321.77))  # fmt: skip
    db_session.flush()

    page = api.get(f"{STOCK}/{sid}", headers=owner)
    assert "0.0731913" in page.text  # the outcome is stored, and the owner's stock page carries it
    for question in (f"Why is {inst.tradingsymbol} on WATCH?", "What is the market mode today?"):
        body = str(say(question, owner))
        for secret in (
            "0.0731913",
            "0.0752917",
            "7.3",
            "7.5",
            "x1-live",
            "NO_NEW_TRADES",
            "AVOID",
            "31 out of 100",
            "x1-other",
            "4321.77",
        ):
            assert secret not in body, (question, secret)
    assert _lines(say(f"Why is {inst.tradingsymbol} on WATCH?", owner)) == _expected(
        _get(api, f"{STOCK}/{sid}", owner, as_known_at=NOW.isoformat())
    )
