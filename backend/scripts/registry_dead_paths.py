"""List every ml_models row whose artifact_path does not exist on disk (read-only).

Workstream B4 of #218. This script only READS. It never writes to the database and never deletes a row
(`predictions.model_id` is ON DELETE CASCADE, so deleting a model row would destroy stored predictions).

Each dead row is put in one class:
- "archived copy matches": the file is missing at its recorded path, but the research archive holds a
  file with the same name whose sha256 equals the one in the 2026-11-24 research-candidates appendix;
- "file lost": the file is missing and there is no verified archived copy;
- "no path": the row has no artifact_path at all.

Rows are read from a local Postgres Docker container with `docker exec ... psql`, using the container's
own environment (no .env, no password in this script), in a read-only session. For tests or offline
use pass `--csv rows.csv` (columns: id,name,version,status,artifact_path,notes) instead.

    python backend/scripts/registry_dead_paths.py --markdown report.md --json rows.json
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path, PureWindowsPath

DEFAULT_ARCHIVE = Path("D:/machine learning/trademind-research-archive/models")
DEFAULT_APPENDIX = (
    Path(__file__).resolve().parents[2] / "docs/model-audit/2026-11-24-research-candidates-10d-15d.md"
)
CONTAINER = "stml-postgres"
DATABASE = "swing_trade_ml"
QUERY = (
    "COPY (SELECT id, name, version, status, artifact_path, notes FROM ml_models ORDER BY id) "
    "TO STDOUT WITH (FORMAT csv, HEADER true)"
)

ARCHIVED = "archived copy matches"
LOST = "file lost"
NO_PATH = "no path"


@dataclass(frozen=True)
class DeadRow:
    id: int
    name: str
    version: str
    status: str
    artifact_path: str | None
    family: str
    classification: str
    archived_copy: str | None  # archive path when classification == ARCHIVED
    notes: str | None


def family_of(name: str) -> str:
    """wf_h15_20250930 -> wf_h15; gridtest_h10_t3 -> gridtest_h10; else the text before the first digit."""
    m = re.match(r"^([A-Za-z0-9]+_h\d+)", name)
    if m:
        return m.group(1)
    return re.split(r"_?\d", name, maxsplit=1)[0] or name


def appendix_hashes(text: str) -> dict[str, str]:
    """file name -> sha256, from the per-file table of the research-candidates audit."""
    pattern = r"\| (\w+\.joblib) \| ([\d,]+) \| ([0-9a-f]{64}) \|"
    return {m.group(1): m.group(3) for m in re.finditer(pattern, text)}


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def find_archived(artifact_path: str, archive: Path, known: dict[str, str]) -> Path | None:
    """The archived copy of this artifact: same file name, and a sha256 equal to the audit appendix's."""
    file_name = PureWindowsPath(artifact_path).name
    want = known.get(file_name)
    if want is None or not archive.exists():
        return None
    for candidate in archive.rglob(file_name):
        if candidate.is_file() and sha256_of(candidate) == want:
            return candidate
    return None


def classify(rows: Iterable[dict], archive: Path, known: dict[str, str]) -> list[DeadRow]:
    dead = []
    for row in rows:
        path = (row.get("artifact_path") or "").strip()
        if path and Path(path).exists():
            continue
        archived = None
        if not path:
            kind = NO_PATH
        else:
            archived = find_archived(path, archive, known)
            kind = ARCHIVED if archived else LOST
        dead.append(
            DeadRow(
                id=int(row["id"]),
                name=row["name"],
                version=row["version"],
                status=row["status"],
                artifact_path=path or None,
                family=family_of(row["name"]),
                classification=kind,
                archived_copy=str(archived).replace("\\", "/") if archived else None,
                notes=row.get("notes") or None,
            )
        )
    return dead


def fetch_rows_from_docker() -> list[dict]:
    """Read-only: the container's own psql login, a read-only session, one COPY ... TO STDOUT."""
    cmd = [
        "docker",
        "exec",
        "-e",
        "PGOPTIONS=-c default_transaction_read_only=on",
        CONTAINER,
        "sh",
        "-c",
        f'psql -U "$POSTGRES_USER" -d {DATABASE} -v ON_ERROR_STOP=1 -c "{QUERY}"',
    ]
    done = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=True)
    return list(csv.DictReader(io.StringIO(done.stdout)))


def summary(rows: list[DeadRow]) -> dict:
    by_class = Counter(r.classification for r in rows)
    by_family = Counter((r.family, r.version, r.classification) for r in rows)
    return {"total_dead": len(rows), "by_class": dict(by_class), "by_family_version": by_family}


def render_markdown(rows: list[DeadRow], total_rows: int) -> str:
    s = summary(rows)
    out = [
        f"Registry rows read: {total_rows}. Rows whose artifact_path is missing on disk: {s['total_dead']}.",
        "",
        "| Class | Rows |",
        "|---|---|",
    ]
    out += [f"| {k} | {v} |" for k, v in sorted(s["by_class"].items())]
    out += ["", "| Family | Version | Class | Rows |", "|---|---|---|---|"]
    out += [f"| {f} | {v} | {c} | {n} |" for (f, v, c), n in sorted(s["by_family_version"].items())]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", type=Path, help="read rows from this CSV instead of the Docker database")
    ap.add_argument("--archive", type=Path, default=DEFAULT_ARCHIVE)
    ap.add_argument("--appendix", type=Path, default=DEFAULT_APPENDIX)
    ap.add_argument("--json", type=Path, help="write the dead rows here as JSON")
    ap.add_argument("--markdown", type=Path, help="write the summary tables here")
    args = ap.parse_args(argv)

    if args.csv:
        with args.csv.open(newline="", encoding="utf-8") as f:
            source = list(csv.DictReader(f))
    else:
        source = fetch_rows_from_docker()
    known = appendix_hashes(args.appendix.read_text(encoding="utf-8"))
    dead = classify(source, args.archive, known)
    text = render_markdown(dead, len(source))
    sys.stdout.write(text)
    if args.markdown:
        args.markdown.write_text(text, encoding="utf-8")
    if args.json:
        args.json.write_text(json.dumps([asdict(r) for r in dead], indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
