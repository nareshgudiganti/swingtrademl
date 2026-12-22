# ruff: noqa: E501 (long explanatory lines)
"""The owner's read-only Evidence index (V2-M05-T01 follow-up C1).

One list of the stored research evidence, in plain words: what it is, when, what it showed, where it lives.
Three sources, each shown as it is stored:

  verdicts  the reviewed verdict registry (`validation_verdicts` / `verdicts`): what each claim has proved.
  ledger    `docs/brain/EXPOSURE-LEDGER.md`: every period of data that has been looked at, and what it decided.
  tools     `docs/brain/evidence/INDEX.md`: which code produces which evidence, under which protocol.

Read only: it reads two text files and the in-code registry. It writes nothing, runs nothing, adds no verdict
and edits no registry entry (adding a verdict is a separate, owner-approved commit). The registry is a Python
module, so it ships in the image; the two markdown files do not (the image has no docs/ folder: the same limit
`ml/promotion.py:evidence_root` describes). A file that is missing or has no table says "Not recorded", never
an empty page that looks like "no evidence".
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from swing_trade_ml.ml.promotion import evidence_root
from swing_trade_ml.services.brain_observatory import verdicts

NOT_RECORDED = "Not recorded"
INDEX_REL = "docs/brain/evidence/INDEX.md"
LEDGER_REL = "docs/brain/EXPOSURE-LEDGER.md"

_PIPE = re.compile(r"(?<!\\)\|")
_BUILT = re.compile(r"\bBuilt (\d{4}-\d{2}-\d{2})\b")

LIMITS = [
    "This lists what is stored. It does not run anything and it does not judge the evidence.",
    "A verdict appears only once it is in the reviewed registry. Research records that are not in it are listed below with their own status.",
    "The index and the ledger are read from the project's documents; where they are not on this server they say so.",
    "Phase B and the selection lab produced no evidence (V2-M05-T01 G7).",
]


def _clean(cell: str) -> str:
    """A table cell in plain words: no bold or code marks, one line, one space between words."""
    text = cell.replace("**", "").replace("`", "").replace("\\|", "|")
    return " ".join(text.split())


def parse_tables(text: str) -> list[dict[str, Any]]:
    """Every markdown table in `text` as {heading, header, rows}. A table ends at the first line that is not a row."""
    tables: list[dict[str, Any]] = []
    heading, cur = "", None
    for line in text.splitlines():
        if line.startswith("#"):
            heading, cur = line.lstrip("#").strip(), None
            continue
        if not line.startswith("|"):
            cur = None
            continue
        cells = [_clean(c) for c in _PIPE.split(line.strip())[1:-1]]
        if cur is None:
            cur = {"heading": heading, "header": cells, "rows": [], "_sep": False}
            tables.append(cur)
        elif not cur["_sep"]:
            cur["_sep"] = True  # the |---|---| line under the header
        else:
            cur["rows"].append(cells)
    for t in tables:
        t.pop("_sep")
    return tables


def _col(header: list[str], *names: str) -> int | None:
    low = [h.lower() for h in header]
    for name in names:
        for i, h in enumerate(low):
            if h.startswith(name):
                return i
    return None


def _cell(row: list[str], i: int | None) -> str:
    return (row[i] if i is not None and i < len(row) else "") or NOT_RECORDED


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _not_recorded(sid: str, title: str, why: str) -> dict[str, Any]:
    return {"id": sid, "title": title, "state": "not_recorded", "note": f"{NOT_RECORDED}: {why}", "built": None, "skipped_rows": 0, "items": []}


def _tools(root: Path) -> dict[str, Any]:
    title = "Research tools and where their evidence is kept"
    text = _read(root / INDEX_REL)
    if text is None or not text.strip():
        return _not_recorded("tools", title, "the evidence index file is missing or empty on this server.")
    built = _BUILT.search(text)
    items, skipped = [], 0
    for t in parse_tables(text):
        h = t["header"]
        code, purpose, docs, status = _col(h, "code"), _col(h, "purpose"), _col(h, "protocol"), _col(h, "freeze")
        if code is None or purpose is None:
            continue
        for row in t["rows"]:
            if len(row) != len(h):
                skipped += 1
                continue
            what = f"{row[purpose]} ({row[code]})" if row[purpose] and row[code] else _cell(row, purpose)
            items.append({"what": what, "when": NOT_RECORDED, "period": NOT_RECORDED, "status": _cell(row, status), "where": _cell(row, docs), "note": ""})
    if not items:
        return _not_recorded("tools", title, "no table of tools was found in the evidence index.")
    return {"id": "tools", "title": title, "state": "ok", "note": "", "built": built.group(1) if built else None, "skipped_rows": skipped, "items": items}


def _ledger(root: Path) -> dict[str, Any]:
    title = "Periods of data that have been looked at"
    text = _read(root / LEDGER_REL)
    if text is None or not text.strip():
        return _not_recorded("ledger", title, "the exposure ledger file is missing or empty on this server.")
    items, skipped = [], 0
    for t in parse_tables(text):
        h = t["header"]
        dates, looked, used, when, source = (
            _col(h, "dates"), _col(h, "looked at"), _col(h, "used for"), _col(h, "date of use"), _col(h, "source"),
        )
        if None in (dates, looked, used, when, source):
            continue  # another table (for example "what is still clean"): not a record of a look
        for row in t["rows"]:
            if len(row) != len(h):
                skipped += 1
                continue
            items.append({"what": _cell(row, looked), "when": _cell(row, when), "period": _cell(row, dates), "status": _cell(row, used), "where": _cell(row, source), "note": ""})
    if not items:
        return _not_recorded("ledger", title, "no table of records was found in the exposure ledger.")
    return {"id": "ledger", "title": title, "state": "ok", "note": "", "built": None, "skipped_rows": skipped, "items": items}


def _verdicts() -> dict[str, Any]:
    """One line per claim the registry knows. A claim no frozen protocol has tested says "No frozen protocol yet"."""
    registry = verdicts.load_registry()
    entries = {e.get("protocol_id"): e for e in registry.get("entries", [])}
    items = []
    for claim in verdicts.evaluate(registry):
        entry = entries.get(claim["protocol_id"]) or {}
        sample = entry.get("sample") or {}
        period = f"{sample['from']} to {sample['to']}" if sample.get("from") and sample.get("to") else NOT_RECORDED
        md = ((entry.get("report_files") or {}).get("md") or {}).get("path")
        where = "; ".join(p for p in (entry.get("protocol_file"), md) if p) or NOT_RECORDED
        items.append(
            {
                "what": claim["label"],
                "when": NOT_RECORDED,  # the registry holds no record date
                "period": period,
                "status": claim["word"],
                "where": where,
                "note": claim.get("independence_note") or "",
            }
        )
    return {"id": "verdicts", "title": "What the research has proved", "state": "ok", "note": "", "built": None, "skipped_rows": 0, "items": items}


def build_evidence_index(root: Path | None = None) -> dict[str, Any]:
    """The index for the owner. `root` is the folder that holds docs/ (default: the evidence root, see `ml/promotion.py`)."""
    base = root if root is not None else evidence_root()
    return {"sections": [_verdicts(), _ledger(base), _tools(base)], "limits": list(LIMITS)}
