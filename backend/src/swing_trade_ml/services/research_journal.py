# ruff: noqa: E501 (plain-English text)
"""The owner's read-only research journal (V2-M05-T02): past research notes and data limitations, with sources.

The records live in `research_journal_entries.py` and change only by a reviewed commit (a table would need its own
owner approval). Each is checked when it is read: a bad one is still listed, marked invalid with the reasons, and
is never silently left out. A source must be a document under docs/brain or docs/model-audit (the two folders the
production server mounts read-only) and must still contain the quoted words.

Read only and descriptive: no database, no run, no verdict (verdicts stay in the reviewed registry, see the
Evidence index). While the blind trial's seal is on (`trial_seal.SEALED`), a record whose period reaches a sealed
day shows no words, data or quotes.
"""

from __future__ import annotations

import posixpath
import re
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

from swing_trade_ml.ml.promotion import evidence_root
from swing_trade_ml.services import trial_seal
from swing_trade_ml.services.research_journal_entries import ENTRIES

SOURCE_ROOTS = ("docs/brain/", "docs/model-audit/")
BARRED_SOURCES = ("docs/brain/evidence/h05/",)  # the 5-day lane's trial is sealed
KINDS = ("observation", "limitation")
DATA_TYPES = ("historical", "synthetic")
VALIDITY = ("as_recorded", "superseded", "withdrawn")
MIN_QUOTE = 20
BARRED_TEXT = "Hidden: this record names a source that may not be shown."
HIDDEN_PROBLEM = "This record failed the checks (for example, a source that is not approved). The reasons are hidden with it."

LIMITS = [
    "These are notes about past research. They are not advice and they do not say what a price is going to do.",
    "A note is checked against its quoted words only. It is not re-checked against today's code or data.",
    "Records change only through a reviewed code change. Nothing can be added or edited on this screen.",
]

_ID = re.compile(r"RJ-\d{3}")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_ADVICE = re.compile(r"(?i)\b(recommend\w*|should|will|predict\w*|activat\w*|proven|proves?|guarantee\w*)\b")


def _plain(text: str) -> str:
    """Markdown bold and code marks removed, any run of white space as one space."""
    return " ".join(text.replace("**", "").replace("`", "").split())


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _normal(path: str) -> str:
    return posixpath.normpath(path.replace("\\", "/"))


def barred_source(path: str) -> bool:
    """A path into sealed evidence, however it is written (doubled slashes, dot parts, capitals, trailing dots). A path
    with a colon is refused whole: on Windows it can name the same file or folder in another way."""
    if ":" in path:
        return True
    parts = "/".join(p.rstrip(". ") or p for p in _normal(path).split("/")).lower()
    return (parts + "/").startswith(tuple(b.lower() for b in BARRED_SOURCES))


def source_path(path: str) -> str | None:
    """The normalised path when it may be used as a source (in an approved folder, not sealed), else None."""
    clean = _normal(path)
    if (
        ".." in path.replace("\\", "/").split("/")
        or not clean.startswith(SOURCE_ROOTS)
        or barred_source(clean)
    ):
        return None
    return clean


def _source_problem(root: Path, source: Any, cache: dict[str, str | None]) -> str | None:
    if (
        not isinstance(source, dict)
        or not _text(source.get("path"))
        or len(_text(source.get("quote"))) < MIN_QUOTE
    ):
        return f"A source needs a path and a quote of at least {MIN_QUOTE} characters."
    path, quote = source["path"], source["quote"]
    clean = source_path(path)
    if clean is None:
        return f"Source {path} is not in an approved document folder."
    if path not in cache:
        try:
            cache[path] = _plain((root / clean).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            cache[path] = None
    if cache[path] is None:
        return f"Source file {path} was not found on this server."
    if _plain(quote) not in cache[path]:
        return f"The quoted words are not in {path}."
    return None


def _problems(root: Path, e: dict, ids: Counter, cache: dict[str, str | None]) -> list[str]:
    out: list[str] = []
    rid = _text(e.get("id"))
    if not _ID.fullmatch(rid):
        out.append("The id is missing or not in the form RJ-000.")
    elif ids[rid] > 1:
        out.append("The id is used by more than one record.")
    if _day(e.get("date")) is None:
        out.append("The date is missing or not a date.")
    if e.get("kind") not in KINDS:
        out.append("The kind must be observation or limitation.")
    text, data = _text(e.get("text")), _text(e.get("data"))
    if not text:
        out.append("The text is missing.")
    if not data:
        out.append("What data it covers is missing.")
    if any(_ADVICE.search(t) for t in (text, data, _text(e.get("validity_note")))):
        out.append("The text must only describe: no advice, prediction, activation or claim of proof.")
    start, end = e.get("period_from"), e.get("period_to")
    if e.get("data_type") not in DATA_TYPES:
        out.append("The data must be marked historical or synthetic.")
    elif e["data_type"] == "synthetic":
        if start is not None or end is not None:
            out.append("Made-up data has no market period: leave the period empty.")
    elif _day(start) is None or _day(end) is None or _day(start) > _day(end):
        out.append("The period needs a first and a last date, in order.")
    if e.get("validity") not in VALIDITY:
        out.append("The validity status is missing or unknown.")
    elif e["validity"] != "as_recorded" and not _text(e.get("validity_note")):
        out.append("A replaced or withdrawn record needs a validity note saying why.")

    sources = e.get("sources")
    if not isinstance(sources, list) or not sources:
        return [*out, "No source is named."]
    bad = [p for p in (_source_problem(root, s, cache) for s in sources) if p]
    if bad:
        return out + bad
    quoted = {n for s in sources for n in _NUMBER.findall(_plain(s["quote"]))}
    missing = [n for n in dict.fromkeys(_NUMBER.findall(f"{text} {data}")) if n not in quoted]
    if missing:
        out.append(f"Numbers not found in any quoted source: {', '.join(missing)}.")
    return out


def _record(e: dict, problems: list[str]) -> dict[str, Any]:
    sources = e.get("sources") if isinstance(e.get("sources"), list) else []
    out = {
        key: _text(e.get(key))
        for key in ("id", "date", "kind", "text", "data", "data_type", "validity", "validity_note")
    }
    out["period_from"] = _text(e.get("period_from")) or None
    out["period_to"] = _text(e.get("period_to")) or None
    out["sources"] = [
        {"path": _text(s.get("path")), "quote": _text(s.get("quote"))} for s in sources if isinstance(s, dict)
    ]
    out.update(valid=not problems, problems=problems, withheld=False)
    if any(barred_source(s["path"]) for s in out["sources"]):
        out.update(text=BARRED_TEXT, data="", validity_note="", sources=[], withheld=True)
    start, end = _day(e.get("period_from")), _day(e.get("period_to"))
    # A record with no readable period cannot be shown to be outside the seal, unless it is made-up data.
    if trial_seal.active() and e.get("data_type") != "synthetic" and trial_seal.touches_seal(start, end):
        out.update(text=trial_seal.SEALED_TEXT, data="", validity_note="", sources=[], withheld=True)
    if out["withheld"] and problems:
        out["problems"] = [HIDDEN_PROBLEM]  # a reason can name the hidden file
    return out


def build_journal(root: Path | None = None, entries: list | None = None) -> dict[str, Any]:
    """The journal for the owner. `root` is the folder that holds docs/ (default: the evidence root)."""
    base = root if root is not None else evidence_root()
    raw = ENTRIES if entries is None else entries
    records = [e if isinstance(e, dict) else {} for e in raw]
    ids = Counter(_text(e.get("id")) for e in records)
    cache: dict[str, str | None] = {}
    out = [_record(e, _problems(base, e, ids, cache)) for e in records]
    counts = {kind: sum(1 for r in out if r["valid"] and r["kind"] == kind) for kind in KINDS}
    counts["invalid"] = sum(1 for r in out if not r["valid"])
    return {
        "state": "ok" if out else "not_recorded",
        "note": "" if out else "Not recorded: the journal has no records yet.",
        "entries": out,
        "counts": counts,
        "limits": list(LIMITS),
    }
