"""V2-M06-T06: owner-only company research placeholders. Made-up company ZZDEMO only; no feed, no network."""

import socket
from dataclasses import replace
from datetime import date, datetime

import pytest

from swing_trade_ml.api import deps
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.session import User
from swing_trade_ml.services import company_research_sample as sample
from swing_trade_ml.services import service_keys
from swing_trade_ml.services.plans import set_plans_enabled
from swing_trade_ml.services.source_citations import IST, SourceReaderError

URL = "/api/v1/company/research-sample"
DAY = date(2026, 12, 24)
NOW = datetime(2026, 12, 24, 18, 0, tzinfo=IST)


def _view(reader=None, as_of=DAY, now=NOW):
    return sample.build_sample_view(as_of, now, reader)


def _sections(view):
    return {s["id"]: s for s in view["sections"]}


def test_every_fact_is_dated_attributed_and_made_up():
    view = _view()
    assert view["sample"] is True
    assert view["company"] == "ZZDEMO"
    assert "made-up" in view["notice"]
    facts = [f for s in view["sections"] for f in s["facts"]]
    assert facts
    for f in facts:
        assert "(made-up)" in f["text"]
        assert "made-up" in f["source_name"]
        assert f["published_at"] and f["collected_at"]
        assert f["permission"]


def test_states_cover_ok_out_of_date_and_not_recorded():
    s = _sections(_view())
    assert s["filings"]["state"] == "ok"
    assert s["results"]["state"] == "ok"
    assert s["ratios"]["state"] == "out_of_date"
    assert s["news"]["state"] == "not_recorded"
    assert s["news"]["facts"] == []
    assert s["news"]["note"]


def test_out_of_date_says_why_with_the_sources_own_date_and_limit():
    s = _sections(_view())
    assert s["ratios"]["note"] == (
        "Last updated 20 May 2026. This is older than the source's 140-day limit, so it may not be current."
    )
    assert s["filings"]["note"] is None


def test_the_out_of_date_reason_follows_the_record_and_is_not_fixed_text():
    class Short(sample.SampleSourceReader):
        def sources(self):
            return tuple(replace(m, stale_after_days=7) for m in super().sources())

    note = _sections(_view(Short()))["filings"]["note"]
    assert note.startswith("Last updated 10 Dec 2026.")
    assert "7-day limit" in note


def test_a_past_day_shows_nothing_published_or_collected_later():
    s = _sections(_view(as_of=date(2026, 10, 1), now=NOW))
    assert s["filings"]["state"] == "not_recorded"
    assert s["results"]["state"] == "not_recorded"
    assert s["ratios"]["state"] == "ok"


def test_an_unreadable_source_is_not_recorded_never_a_made_up_value():
    class Broken:
        def sources(self):
            raise SourceReaderError("boom")

        def records(self, symbol):
            raise SourceReaderError("boom")

    view = _view(Broken())
    assert [s["state"] for s in view["sections"]] == ["not_recorded"] * 4
    assert all(s["facts"] == [] for s in view["sections"])


def test_building_the_sample_opens_no_network_connection(monkeypatch):
    def _no_network(*a, **k):
        raise AssertionError("the sample must not use the network")

    monkeypatch.setattr(socket.socket, "connect", _no_network)
    assert _view()["sections"]


def test_the_sample_reader_switches_nothing_on():
    reader = sample.SampleSourceReader()
    assert all(not m.active for m in reader.sources())
    assert reader.records("KEI") == ()
    assert {r.symbol for r in reader.records("ZZDEMO")} == {"ZZDEMO"}


# ------------------------------------------------------------------- route --


def _token(db_session, name: str, role: str) -> dict[str, str]:
    user = User(username=name, hashed_password="x", is_active=True, role=role, plan="free")
    db_session.add(user)
    db_session.flush()
    return {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id})}"}


@pytest.mark.parametrize("who", ["api_key", "owner"])
def test_owner_gets_the_sample(client, db_session, who):
    headers = (
        {"X-API-Key": "test-api-key"} if who == "api_key" else _token(db_session, "tm076-owner", "owner")
    )

    r = client.get(URL, headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["sample"] is True and body["company"] == "ZZDEMO"
    assert [s["id"] for s in body["sections"]] == ["filings", "results", "ratios", "news"]


# capability_access_335.json records the gate-level check only: it shows "ok" for a read_all key and for a
# tester with plans off. The refusal for those comes from the route's own require_owner, tested here.
OWNER_ONLY = "Only the owner can do this."


def _assert_owner_guard_refused(r) -> None:
    assert r.status_code == 403
    assert r.json()["detail"] == OWNER_ONLY
    assert "ZZDEMO" not in r.text


def test_a_tester_with_plans_off_passes_the_gate_and_is_refused_as_not_the_owner(client, db_session):
    set_plans_enabled(db_session, False)
    _assert_owner_guard_refused(client.get(URL, headers=_token(db_session, "tm076-tester", "tester")))


def test_a_read_all_service_key_is_refused_as_not_the_owner(client, db_session):
    _, raw = service_keys.create_key(db_session, name="tm076", scope="read_all", created_by="o")
    _assert_owner_guard_refused(client.get(URL, headers={"X-API-Key": raw}))


def test_a_member_the_plan_check_lets_through_is_still_refused(client, db_session, monkeypatch):
    # No real plan opens this route to a member today. Force the plan check open, so that only require_owner
    # is left between them and the sample.
    open_plan = deps.PlanAccess(unrestricted=True, plan=None)
    monkeypatch.setattr(deps, "plan_access_for", lambda *a, **k: open_plan)
    _assert_owner_guard_refused(client.get(URL, headers=_token(db_session, "tm076-member", "member")))


@pytest.mark.parametrize("role", ["member", "tester"])
def test_non_owner_is_refused_with_plans_on(client, db_session, role):
    set_plans_enabled(db_session, True)
    r = client.get(URL, headers=_token(db_session, f"tm076-{role}", role))
    assert r.status_code == 403
    assert "ZZDEMO" not in r.text


def test_anonymous_is_refused(client):
    assert client.get(URL).status_code == 401
