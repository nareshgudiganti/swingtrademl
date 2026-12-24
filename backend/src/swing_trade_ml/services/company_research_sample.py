"""Made-up company research sections for the Company tab (V2-M06-T06).

SAMPLE DATA ONLY. The company ZZDEMO does not exist and every fact below is invented. There is no provider,
network call, database read or write, job or setting behind this, and it feeds no pick, order, stop, size or
limit. It shows how dated, attributed facts will look. Which record counts on a day, and whether it is out of
date or not recorded, is decided by `source_citations`, not here. Owner only until licensing is verified.

The records live in code because the test fixtures are not part of the installed package.
"""

from __future__ import annotations

from datetime import date, datetime

from swing_trade_ml.services.source_citations import (
    IST,
    OUT_OF_DATE,
    Citation,
    SourceMeta,
    SourceReader,
    citations_for,
    provenance_sources,
)

COMPANY = "ZZDEMO"
NOTICE = (
    "Sample data only. ZZDEMO is a made-up company and everything in this section is made-up. "
    "It says nothing about the stock you are looking at, and no live source is connected."
)

_PERMISSION = {
    "unverified": "Permission to use: not checked yet",
    "personal_only": "Permission to use: personal use only",
    "licensed": "Permission to use: licensed",
    "not_licensed": "Permission to use: none",
}


def _source(source_id: str, name: str, kind: str, stale_after_days: int) -> SourceMeta:
    return SourceMeta(
        source_id,
        name,
        kind,
        access="file",
        licence_status="unverified",
        published_at_kind="source_time",
        stale_after_days=stale_after_days,
    )


_SOURCES = (
    _source("sample_filings", "Sample company filings (made-up)", "disclosure", 60),
    _source("sample_results", "Sample results filing (made-up)", "fundamentals", 140),
    _source("sample_ratios", "Sample ratio sheet (made-up)", "fundamentals", 140),
    _source("sample_news", "Sample news wire (made-up)", "news", 60),
)


def _at(year: int, month: int, day: int, hour: int) -> datetime:
    return datetime(year, month, day, hour, tzinfo=IST)


def _record(
    source_id: str, number: int, title: str, published: datetime | None, fetched: datetime
) -> Citation:
    return Citation(f"{source_id}:{number}", source_id, COMPANY, title, published, fetched)


_RECORDS = (
    _record(
        "sample_filings", 1, "Board approved a new factory (made-up)",
        _at(2026, 12, 1, 16), _at(2026, 12, 1, 19),
    ),
    _record(
        "sample_filings", 2, "Shareholding pattern filed (made-up)",
        _at(2026, 12, 10, 11), _at(2026, 12, 10, 19),
    ),
    _record(
        "sample_results", 1, "Sales for July to September: 120 crore, up 8% on a year earlier (made-up)",
        _at(2026, 11, 5, 17), _at(2026, 11, 5, 19),
    ),
    _record(
        "sample_results", 2, "Profit for July to September: 14 crore (made-up)",
        _at(2026, 11, 5, 17), _at(2026, 11, 5, 19),
    ),
    _record(
        "sample_ratios", 1, "Borrowed money was 0.4 times the owners' own money (made-up)",
        _at(2026, 5, 20, 10), _at(2026, 5, 20, 19),
    ),
    # No publish time on purpose: it must never be shown as dated history.
    _record("sample_news", 1, "A news item with no publish time (made-up)", None, _at(2026, 12, 8, 9)),
)  # fmt: skip

# (section id, source id, plain title, what to say when nothing is recorded)
_SECTIONS = (
    ("filings", "sample_filings", "Filings history", "No filing is recorded for this day."),
    ("results", "sample_results", "Business results", "No results are recorded for this day."),
    ("ratios", "sample_ratios", "Key numbers", "No key numbers are recorded for this day."),
    (
        "news",
        "sample_news",
        "News about the company",
        "Nothing can be shown: there is no item with a known publish time.",
    ),
)


class SampleSourceReader:
    """A `source_citations.SourceReader` over the made-up records above."""

    name = "sample"

    def sources(self) -> tuple[SourceMeta, ...]:
        return _SOURCES

    def records(self, symbol: str) -> tuple[Citation, ...]:
        return tuple(r for r in _RECORDS if r.symbol == symbol.upper())


def build_sample_view(as_of: date, now: datetime, reader: SourceReader | None = None) -> dict:
    """The sample sections as they would be known on `as_of` (IST)."""
    reader = reader or SampleSourceReader()
    sections = []
    for section_id, source_id, title, missing in _SECTIONS:
        result = citations_for(reader, COMPANY, as_of, now, source_id=source_id)
        facts = [
            {
                "id": item["citation_id"],
                "text": item["title"],
                "source_name": item["source_name"],
                "published_at": item["published_at"],
                "collected_at": item["fetched_at"],
                "permission": _PERMISSION.get(item["licence_status"], _PERMISSION["not_licensed"]),
            }
            for item in provenance_sources(result)
        ]
        note = None if facts else missing
        if result.state == OUT_OF_DATE:
            # One source per section, so its newest record and its own limit explain the state.
            last = result.citations[0].published_at.astimezone(IST).date()
            note = (
                f"Last updated {last.day} {last:%b %Y}. This is older than the source's "
                f"{result.sources[0].stale_after_days}-day limit, so it may not be current."
            )
        sections.append(
            {
                "id": section_id,
                "title": title,
                "state": result.state,
                "facts": facts,
                "note": note,
            }
        )
    return {
        "sample": True,
        "company": COMPANY,
        "as_of": as_of.isoformat(),
        "notice": NOTICE,
        "sections": sections,
    }
