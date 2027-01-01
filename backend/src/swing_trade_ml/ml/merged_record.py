# ruff: noqa: E501 (long lines in messages)
"""An append-only record that counts only once it is on `main`, where only the owner merges. RESEARCH-ONLY.

The lines are read from `origin/main` (the last one fetched), and every version the record ever had there must be the
start of the next one: a hash chain alone cannot show that its last line was dropped. Whatever cannot be read is an
error, never "empty". Read-only git commands; nothing is fetched.
"""

from __future__ import annotations

import subprocess
from datetime import datetime
from pathlib import Path

MAIN = "refs/remotes/origin/main"


class RecordError(RuntimeError):
    """The record cannot be shown to be in order."""


def git(repo: Path, *args: str, send: bytes = b"") -> bytes | None:
    """The output of a read-only git command, or None when git refuses."""
    try:
        done = subprocess.run(
            ["git", "-C", str(repo), *args], input=send, capture_output=True, timeout=30, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def lines_of(raw: bytes, name: str) -> list[str]:
    try:
        text = raw.replace(b"\r\n", b"\n").decode("utf-8")
    except UnicodeDecodeError as exc:
        raise RecordError(f"{name} is damaged: it is not plain text") from exc
    if text and not text.endswith("\n"):
        raise RecordError(f"{name} is damaged: its last line is not finished")
    return text.split("\n")[:-1]


def local_lines(path: Path) -> list[str]:
    """The lines of a file in this checkout; no file, no lines."""
    try:
        return lines_of(path.read_bytes(), path.name)
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise RecordError(f"{path.name} cannot be read") from exc


def _versions(repo: Path, commits: list[str], record: str) -> list[list[str] | None]:
    """The record in each commit, read by one git process. None where the commit does not hold it."""
    asked = "".join(f"{commit}:{record}\n" for commit in commits).encode()
    out = git(repo, "cat-file", "--batch", send=asked) if commits else b""
    if out is None:
        raise RecordError(f"the history of {record} cannot be read")
    found: list[list[str] | None] = []
    for _ in commits:
        head, _, out = out.partition(b"\n")
        if head.endswith(b" missing"):
            found.append(None)
            continue
        parts = head.split()
        if len(parts) != 3 or parts[1] != b"blob":
            raise RecordError(f"the history of {record} cannot be read")
        size = int(parts[2])
        found.append(lines_of(out[:size], record))
        out = out[size + 1 :]
    return found


def merged_lines(repo: Path, record: str) -> list[tuple[str, datetime]]:
    """Each line of the record on main, with the moment it was merged."""
    tip = git(repo, "rev-parse", "--verify", "--quiet", f"{MAIN}^{{commit}}")
    if tip is None:
        raise RecordError("origin/main cannot be read here, so nothing can be confirmed")
    if (git(repo, "rev-parse", "--is-shallow-repository") or b"").strip() != b"false":
        raise RecordError("this copy of the repository has no full history, so nothing can be confirmed")
    log = git(
        repo, "log", "--first-parent", "--reverse", "--format=%H %cI", tip.decode().strip(), "--", record
    )
    if log is None:
        raise RecordError(f"the history of {record} cannot be read")
    rows = [row.split() for row in log.decode().splitlines()]
    held: list[tuple[str, datetime]] = []
    for (commit, at), newer in zip(rows, _versions(repo, [c for c, _ in rows], record), strict=True):
        # Each of these commits touched the record, so "not there" is a removal (or unreadable), never "empty".
        if newer is None or newer[: len(held)] != [line for line, _ in held]:
            raise RecordError(f"{record} lost or changed a line on main (commit {commit[:8]})")
        held += [(line, datetime.fromisoformat(at)) for line in newer[len(held) :]]
    return held


def lines_branch_started_with(repo: Path, record: str) -> list[str]:
    """The record on main where this branch left it. Empty where there is no origin/main to compare with."""
    base = git(repo, "merge-base", MAIN, "HEAD")
    return (_versions(repo, [base.decode().strip()], record)[0] or []) if base else []
