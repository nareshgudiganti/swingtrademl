"""V2-M07-T03: synthetic source metadata and citation adapter. Fixture only, no network, no database."""

import json
import socket
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from swing_trade_ml.services import source_citations as sc
from swing_trade_ml.services.source_citations import (
    IST,
    Citation,
    FixtureSourceReader,
    SourceMeta,
    SourceReaderError,
    citations_for,
    provenance_sources,
)

FIXTURE = Path(__file__).parent / "fixtures" / "source_adapter_synthetic_t02.json"
CASES = json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"]


@pytest.fixture
def reader():
    return FixtureSourceReader(FIXTURE)


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_fixture_cases(reader, case):
    res = citations_for(
        reader,
        case["symbol"],
        date.fromisoformat(case["as_of"]),
        datetime.fromisoformat(case["now"]),
        source_id=case.get("source_id"),
    )
    assert res.state == case["expect_state"]
    assert [c.citation_id for c in res.citations] == case["expect_citations"]


class _Fake:
    def __init__(self, records, stale_after_days=60):
        self._records = tuple(records)
        self._meta = (SourceMeta("s", "Synthetic", "disclosure", "file", stale_after_days=stale_after_days),)

    def sources(self):
        return self._meta

    def records(self, symbol):
        return tuple(r for r in self._records if r.symbol == symbol)


def _rec(published, fetched, cid="s:1"):
    return Citation(cid, "s", "ZZDEMO", "t", published, fetched, None)


DAY = date(2026, 12, 11)
END = datetime(2026, 12, 12, 0, 0, tzinfo=IST)  # end of 11 Dec IST
NOW_LATE = datetime(2026, 12, 24, 10, 0, tzinfo=IST)


LAST = END - timedelta(microseconds=1)  # the last instant of 11 Dec IST
US = timedelta(microseconds=1)


def test_published_at_midnight_next_ist_day_is_excluded():
    r = _Fake([_rec(END, END - timedelta(hours=1))])
    assert citations_for(r, "ZZDEMO", DAY, NOW_LATE).state == sc.NOT_RECORDED


def test_published_last_microsecond_of_day_is_included():
    r = _Fake([_rec(LAST, END - timedelta(hours=1))])
    assert citations_for(r, "ZZDEMO", DAY, NOW_LATE).state == sc.OK


def test_fetched_at_the_last_microsecond_is_included_next_midnight_is_not():
    pub = END - timedelta(hours=5)
    assert citations_for(_Fake([_rec(pub, LAST)]), "ZZDEMO", DAY, NOW_LATE).state == sc.OK
    late = _rec(pub, LAST + US)
    assert citations_for(_Fake([late]), "ZZDEMO", DAY, NOW_LATE).state == sc.NOT_RECORDED


def test_now_earlier_than_end_of_day_bounds_fetch_time():
    pub = END - timedelta(hours=8)
    fetched = END - timedelta(hours=2)
    r = _Fake([_rec(pub, fetched)])
    assert citations_for(r, "ZZDEMO", DAY, fetched - timedelta(minutes=1)).state == sc.NOT_RECORDED
    assert citations_for(r, "ZZDEMO", DAY, fetched).state == sc.OK


def test_utc_times_use_ist_day():
    # 18:30 UTC on 11 Dec = 00:00 IST 12 Dec: next IST day, excluded
    pub = datetime(2026, 12, 11, 18, 30, tzinfo=UTC)
    r = _Fake([_rec(pub, pub - timedelta(hours=1))])
    assert citations_for(r, "ZZDEMO", DAY, NOW_LATE).state == sc.NOT_RECORDED


def test_missing_or_naive_times_are_never_history():
    ok = END - timedelta(hours=5)
    for rec in (
        _rec(None, ok),
        _rec(ok, None),
        _rec(datetime(2026, 12, 11, 10, 0), ok),
        _rec(ok, datetime(2026, 12, 11, 12, 0)),
    ):
        assert citations_for(_Fake([rec]), "ZZDEMO", DAY, NOW_LATE).state == sc.NOT_RECORDED


def test_unregistered_source_record_is_left_out():
    rec = Citation("x:1", "x", "ZZDEMO", "t", END - timedelta(hours=5), END - timedelta(hours=4))
    assert citations_for(_Fake([rec]), "ZZDEMO", DAY, NOW_LATE).state == sc.NOT_RECORDED


def test_stale_boundary_is_per_source_window():
    pub = datetime(2026, 12, 1, 10, 0, tzinfo=IST)
    r = _Fake([_rec(pub, pub)], stale_after_days=10)
    assert citations_for(r, "ZZDEMO", date(2026, 12, 11), NOW_LATE).state == sc.OK
    res = citations_for(r, "ZZDEMO", date(2026, 12, 12), NOW_LATE)
    assert res.state == sc.OUT_OF_DATE and len(res.citations) == 1


def test_capped_and_newest_first():
    base = datetime(2026, 12, 1, 10, 0, tzinfo=IST)
    recs = [_rec(base + timedelta(hours=i), base + timedelta(hours=i), f"s:{i}") for i in range(8)]
    res = citations_for(_Fake(recs), "ZZDEMO", DAY, NOW_LATE)
    assert [c.citation_id for c in res.citations] == ["s:7", "s:6", "s:5", "s:4", "s:3"]


def test_citation_shape_and_provenance(reader):
    res = citations_for(reader, "ZZDEMO", DAY, datetime(2026, 12, 11, 23, 0, tzinfo=IST))
    (item,) = provenance_sources(res)
    assert item == {
        "citation_id": "demo_exchange_filings:A-1001",
        "source_id": "demo_exchange_filings",
        "source_name": "Demo exchange filings (fictional)",
        "licence_status": "unverified",
        "title": "Board meeting outcome (fictional)",
        "published_at": "2026-12-01T16:10:00+05:30",
        "fetched_at": "2026-12-01T19:40:00+05:30",
        "url": None,
    }


def test_sources_are_never_active_and_default_licence_is_cautious(reader):
    assert all(not m.active for m in reader.sources())
    assert SourceMeta("a", "b", "c", "d").licence_status == "not_licensed"


def test_lowercase_symbol_is_normalised(reader):
    res = citations_for(reader, "zzdemo", DAY, datetime(2026, 12, 11, 23, 0, tzinfo=IST))
    assert res.state == sc.OK


def test_missing_fixture_degrades_to_not_recorded(tmp_path):
    res = citations_for(FixtureSourceReader(tmp_path / "nope.json"), "ZZDEMO", DAY, NOW_LATE)
    assert res.state == sc.NOT_RECORDED and not res.citations and res.limitations


def test_corrupt_fixture_degrades_to_not_recorded(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text("{not json", encoding="utf-8")
    assert citations_for(FixtureSourceReader(p), "ZZDEMO", DAY, NOW_LATE).state == sc.NOT_RECORDED


def test_bad_record_is_skipped_good_one_kept(tmp_path):
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    data["records"].append(
        {
            "citation_id": "x",
            "source_id": "demo_exchange_filings",
            "symbol": "ZZDEMO",
            "title": "t",
            "published_at": "garbage",
            "fetched_at": None,
        }
    )
    data["records"].append({"symbol": "ZZDEMO"})
    p = tmp_path / "f.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    res = citations_for(FixtureSourceReader(p), "ZZDEMO", DAY, datetime(2026, 12, 11, 23, 0, tzinfo=IST))
    assert [c.citation_id for c in res.citations] == ["demo_exchange_filings:A-1001"]


def test_reader_exception_never_raises():
    class Boom:
        def sources(self):
            raise SourceReaderError("down")

        def records(self, symbol):
            raise RuntimeError("down")

    res = citations_for(Boom(), "ZZDEMO", DAY, NOW_LATE)
    assert res.state == sc.NOT_RECORDED and res.citations == ()


def test_no_network_no_wiring(monkeypatch, reader):
    def no_net(*a, **k):
        raise AssertionError("network used")

    monkeypatch.setattr(socket, "socket", no_net)
    citations_for(reader, "ZZDEMO", DAY, NOW_LATE)
    src = Path(sc.__file__).read_text(encoding="utf-8")
    imports = [ln for ln in src.splitlines() if ln.startswith(("import ", "from "))]
    for banned in ("httpx", "requests", "sqlalchemy", "http_client", "scheduler", "api"):
        assert not any(banned in ln for ln in imports), banned
    assert ".commit(" not in src and "execute(" not in src


def test_stale_age_is_counted_on_the_ist_date_not_the_utc_date():
    # 20:00 UTC on 30 Nov is 01:30 IST on 1 Dec: 10 days old on 11 Dec, not 11
    pub = datetime(2026, 11, 30, 20, 0, tzinfo=UTC)
    r = _Fake([_rec(pub, pub)], stale_after_days=10)
    assert citations_for(r, "ZZDEMO", DAY, NOW_LATE).state == sc.OK


def test_a_source_the_file_calls_active_is_never_active(tmp_path):
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    for source in data["sources"]:
        source["active"] = True
    p = tmp_path / "active.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    metas = FixtureSourceReader(p).sources()
    assert metas and not any(m.active for m in metas)


@pytest.mark.parametrize("records", [[], [_rec(END - timedelta(hours=5), END - timedelta(hours=4))]])
def test_naive_now_is_refused_with_or_without_records(records):
    with pytest.raises(ValueError, match="timezone-aware"):
        citations_for(_Fake(records), "ZZDEMO", DAY, datetime(2026, 12, 24, 10, 0))
