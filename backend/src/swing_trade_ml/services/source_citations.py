"""Read-only source metadata and citations (V2-M07-T03 prototype of the V2-M07-T02 design).

Display and evidence only. Nothing here feeds a pick, order, stop, size or limit. It has no network call,
no database write, no provider and no job, and it activates no feed. It is NOT wired into any endpoint or
the research context yet (owner gates O2, O4, O5 in docs/ai/v2-tracker/audits/V2-M07-T02.md).

A `SourceReader` (a small Protocol, like `holdings_port`) hands back source metadata and citation records
exactly as stored. `citations_for` applies the point-in-time rule and the safe fallbacks. The only reader
today is `FixtureSourceReader`, which reads a synthetic JSON file.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Protocol

from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.services.company_filings import IST, known_on_day

log = get_logger(__name__)

OK = "ok"
OUT_OF_DATE = "out_of_date"
NOT_RECORDED = "not_recorded"
STATES = (OK, OUT_OF_DATE, NOT_RECORDED)
MAX_CITATIONS = 5  # the filings view caps at 5 as well

# Licence words (T01). The most cautious value is the default for any new source.
LICENCE_STATUSES = ("unverified", "personal_only", "licensed", "not_licensed")


class SourceReaderError(Exception):
    """A reader could not be read. The message never carries a secret."""


@dataclass(frozen=True)
class SourceMeta:
    source_id: str
    name: str
    kind: str
    access: str
    licence_status: str = "not_licensed"
    published_at_kind: str = "none"
    stale_after_days: int = 60
    active: bool = False  # the adapter never switches a feed on


@dataclass(frozen=True)
class Citation:
    citation_id: str
    source_id: str
    symbol: str
    title: str
    published_at: datetime | None
    fetched_at: datetime | None
    url: str | None = None


@dataclass(frozen=True)
class CitationResult:
    state: str
    sources: tuple[SourceMeta, ...] = field(default_factory=tuple)
    citations: tuple[Citation, ...] = field(default_factory=tuple)
    limitations: tuple[str, ...] = field(default_factory=tuple)


class SourceReader(Protocol):
    def sources(self) -> tuple[SourceMeta, ...]:
        """Static source metadata. No side effects."""
        ...

    def records(self, symbol: str) -> tuple[Citation, ...]:
        """Every stored record for the symbol, unfiltered. Raise SourceReaderError on failure."""
        ...


def _aware(value: datetime | None) -> bool:
    return value is not None and value.tzinfo is not None


class FixtureSourceReader:
    """Reads a synthetic JSON file (fictional data only). No network, no database."""

    name = "fixture"

    def __init__(self, path: str | Path):
        self._path = Path(path)

    def _load(self) -> dict:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SourceReaderError(f"fixture unreadable: {type(exc).__name__}") from exc
        if not isinstance(data, dict):
            raise SourceReaderError("fixture is not an object")
        return data

    def sources(self) -> tuple[SourceMeta, ...]:
        out = []
        for raw in self._load().get("sources", []):
            try:
                out.append(
                    SourceMeta(
                        source_id=raw["source_id"],
                        name=raw["name"],
                        kind=raw["kind"],
                        access=raw["access"],
                        licence_status=raw.get("licence_status", "not_licensed"),
                        published_at_kind=raw.get("published_at_kind", "none"),
                        stale_after_days=int(raw["stale_after_days"]),
                        active=False,  # whatever the file says, nothing is switched on
                    )
                )
            except (KeyError, TypeError, ValueError):
                log.warning("source_citations_bad_source_skipped")
        return tuple(out)

    def records(self, symbol: str) -> tuple[Citation, ...]:
        out = []
        for raw in self._load().get("records", []):
            try:
                if str(raw["symbol"]).upper() != symbol.upper():
                    continue
                out.append(
                    Citation(
                        citation_id=raw["citation_id"],
                        source_id=raw["source_id"],
                        symbol=str(raw["symbol"]).upper(),
                        title=raw["title"],
                        published_at=_parse(raw.get("published_at")),
                        fetched_at=_parse(raw.get("fetched_at")),
                        url=raw.get("url"),
                    )
                )
            except (KeyError, TypeError, ValueError):
                log.warning("source_citations_bad_record_skipped")
        return tuple(out)


def _parse(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


def citations_for(
    reader: SourceReader,
    symbol: str,
    as_of: date,
    now: datetime,
    source_id: str | None = None,
) -> CitationResult:
    """Citations a viewer could have seen on `as_of` (IST), newest published first.

    A record counts only if published <= the end of `as_of` AND collected <= min(`now`, the end of `as_of`),
    where the end of the day is 23:59:59.999999 IST; this is `company_filings.known_on_day`. A record with no
    publish time, no collection time, a time without a time zone, or an unregistered source is left out, never
    dated by guess. Any read failure gives `not_recorded` (it never raises for a bad source, and never gives
    a zero or a made-up record). The one exception is a caller error: a `now` without a time zone raises
    ValueError."""
    if now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    symbol = symbol.upper()
    try:
        metas = {m.source_id: m for m in reader.sources()}
        records = reader.records(symbol)
    except Exception as exc:  # noqa: BLE001 - a broken source can only make the answer more cautious
        log.warning("source_citations_read_failed", error=type(exc).__name__)
        return CitationResult(NOT_RECORDED, limitations=("Sources could not be read: Not recorded.",))

    usable = []
    for rec in records:
        if source_id is not None and rec.source_id != source_id:
            continue
        if rec.source_id not in metas:
            continue
        if not _aware(rec.published_at) or not _aware(rec.fetched_at):
            continue  # missing or naive time evidence is never presented as verified history
        if not known_on_day(rec.published_at, rec.fetched_at, as_of, now):
            continue
        usable.append(rec)
    usable.sort(key=lambda r: r.published_at, reverse=True)
    usable = usable[:MAX_CITATIONS]

    if not usable:
        return CitationResult(
            NOT_RECORDED, limitations=(f"No source record is known for {symbol} on {as_of.isoformat()}.",)
        )

    used = tuple(metas[sid] for sid in dict.fromkeys(r.source_id for r in usable))
    # Staleness is judged per source on that source's own newest record.
    stale_ids = set()
    for m in used:
        own = max(r.published_at for r in usable if r.source_id == m.source_id).astimezone(IST).date()
        if (as_of - own).days > m.stale_after_days:
            stale_ids.add(m.source_id)
    if stale_ids:
        return CitationResult(
            OUT_OF_DATE,
            used,
            tuple(usable),
            ("Some source records are out of date and are not current.",),
        )
    return CitationResult(OK, used, tuple(usable))


def provenance_sources(result: CitationResult) -> list[dict]:
    """The `sources` list shaped for `provenance` in the research context (V2-M01-T06). Not wired yet."""
    by_id = {m.source_id: m for m in result.sources}
    out = []
    for c in result.citations:
        m = by_id[c.source_id]
        out.append(
            {
                "citation_id": c.citation_id,
                "source_id": c.source_id,
                "source_name": m.name,
                "licence_status": m.licence_status,
                "title": c.title,
                "published_at": c.published_at.isoformat() if c.published_at else None,
                "fetched_at": c.fetched_at.isoformat() if c.fetched_at else None,
                "url": c.url,
            }
        )
    return out
