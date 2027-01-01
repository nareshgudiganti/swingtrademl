# ruff: noqa: E501 (long lines in messages)
"""A test's rules, written in a form and signed by the owner before the test starts (V3-B-04 slice 1). RESEARCH-ONLY.

Why it exists: a pass mark that can move after the result is seen proves nothing. One form per test holds the question,
the pass mark, the data, costs and the number of cases. Its fingerprint goes into an append-only record.

  docs/brain/test-forms/<test id>.json       the form
  docs/brain/test-forms/SIGNED-FORMS.jsonl   the record: one line per signed form, each holding the previous line's hash

THE OWNER'S MERGE IS THE SIGNATURE. `propose_signature` only writes a line on a branch; `require_signed` reads the record
of `origin/main`, where only the owner merges. A change to the rules is a new form with a new test id, never an edit.

Everything that cannot be shown to be in order is a refusal: no form, a changed form, a damaged or shortened record, no
`origin/main` to compare with. `origin/main` is the last one fetched; an old one can only refuse more.
Nothing calls this yet: a later slice makes the test tool ask. Rules signed earlier, in their own ways, stay as they are.
The chain and lock helpers are those of `holdout_registry.py`. No market data, no database, no network.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import unicodedata
from datetime import date
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    ValidationError,
    model_validator,
)

from swing_trade_ml.ml import holdout_registry as chain

REPO_ROOT = Path(__file__).resolve().parents[4]
FOLDER = "docs/brain/test-forms"
RECORD = f"{FOLDER}/SIGNED-FORMS.jsonl"
MAIN = "refs/remotes/origin/main"
_TEST_ID = re.compile(r"[a-z0-9][a-z0-9-]{2,59}")
_PLACEHOLDER = re.compile(r"\b(tbd|tbc|todo|to be (decided|written|confirmed))\b", re.IGNORECASE)


class FormRefusedError(RuntimeError):
    """The form is not in order, so the test may not start (or the form may not be signed)."""


def _filled_in(text: str) -> str:
    if not text.strip() or _PLACEHOLDER.search(text):
        raise ValueError("is empty or still to be decided")
    if any(unicodedata.category(c)[0] == "C" for c in text):  # what the owner reads must be what is signed
        raise ValueError("holds a hidden character")
    return text


def _is_true(value: bool) -> bool:
    if value is not True:
        raise ValueError("must be true: a test runs once")
    return value


Text = Annotated[str, AfterValidator(_filled_in)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class PassRule(_Strict):
    """One condition. Every condition of a form must hold for a pass."""

    measure: Text
    rule: Literal["above", "at_least", "below", "at_most"]
    value: FiniteFloat


class Form(_Strict):
    form: Literal["form-v1"]
    test_id: str
    question: Text
    pass_mark: Annotated[tuple[PassRule, ...], Field(min_length=1)]
    data: Text
    first_day: date  # first and last DECISION day; results run up to `horizon_days` trading days longer
    last_day: date
    stocks: Text
    horizon_days: Annotated[int, Field(ge=1, le=15)]  # trading days; 15 is the settled limit
    costs: Annotated[dict[Text, Annotated[FiniteFloat, Field(ge=0)]], Field(min_length=1)]
    comparisons: Annotated[
        tuple[Literal["every_stock", "random_five", "strongest_risers", "nifty50", "cash"], ...],
        Field(min_length=1),
    ]
    minimum_cases: Annotated[int, Field(ge=1)]  # fewer finished cases: inconclusive, never a pass
    inconclusive_when: Text
    one_run: Annotated[bool, AfterValidator(_is_true)]

    @model_validator(mode="after")
    def _in_order(self) -> Self:
        if self.last_day < self.first_day:
            raise ValueError("last_day is before first_day")
        if len(set(self.comparisons)) != len(self.comparisons):
            raise ValueError("comparisons names one twice")
        return self


# ------------------------------------------------------------------------------------------------ the form


def _no_repeats(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"{key} is written twice")
        out[key] = value
    return out


def _check_id(test_id: str) -> None:
    if not _TEST_ID.fullmatch(test_id):
        raise FormRefusedError(f"{test_id!r} is not a test id: 3 to 60 small letters, digits and dashes")


def read_form(test_id: str, repo: Path) -> tuple[Form, str]:
    """The form and its fingerprint (sha256, line endings ignored), from one read of the file."""
    path = repo / FOLDER / f"{test_id}.json"
    try:
        raw = path.read_bytes().replace(b"\r\n", b"\n")
    except OSError as exc:
        raise FormRefusedError(f"{test_id}: there is no readable form at {FOLDER}/{test_id}.json") from exc
    try:
        body = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_repeats)
        form = Form.model_validate_json(json.dumps(body))
    except ValidationError as exc:
        found = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'form'}: {e['msg']}" for e in exc.errors())
        raise FormRefusedError(f"{test_id}: the form is not complete. {found}") from exc
    except (
        ValueError,
        RecursionError,
    ) as exc:  # not UTF-8, not JSON, endless nesting, or a field written twice
        raise FormRefusedError(f"{test_id}: the form cannot be read. {exc}") from exc
    if form.test_id != test_id:
        raise FormRefusedError(f"{test_id}: the form's test_id is {form.test_id!r}, not its file name")
    return form, hashlib.sha256(raw).hexdigest()


# ------------------------------------------------------------------------------------------------ the record


def _lines(raw: bytes) -> list[str]:
    try:
        text = raw.replace(b"\r\n", b"\n").decode("utf-8")
    except UnicodeDecodeError as exc:
        raise FormRefusedError("the record of signed forms is damaged: it is not plain text") from exc
    if text and not text.endswith("\n"):
        raise FormRefusedError("the record of signed forms is damaged: its last line is not finished")
    return text.split("\n")[:-1]


def _signatures(lines: list[str]) -> dict[str, dict]:
    """Test id -> its entry. Refuses an edited, reordered or unchained record, and a test signed twice."""
    try:
        entries = chain._parse_chain(lines)
    except chain.RegistryCorrupt as exc:
        raise FormRefusedError(f"the record of signed forms is damaged: {exc}") from exc
    found: dict[str, dict] = {}
    for e in entries:
        if e.get("type") != "SIGNED" or not isinstance(e.get("test_id"), str) or "form_sha256" not in e:
            raise FormRefusedError(
                f"the record of signed forms is damaged: line {e['seq'] + 1} is not a signature"
            )
        if e["test_id"] in found:
            raise FormRefusedError(f"the record of signed forms is damaged: {e['test_id']} is signed twice")
        found[e["test_id"]] = e
    return found


def _git(repo: Path, *args: str) -> bytes | None:
    """The output of a read-only git command, or None when git refuses."""
    try:
        done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def _main(repo: Path) -> str:
    tip = _git(repo, "rev-parse", "--verify", "--quiet", f"{MAIN}^{{commit}}")
    if tip is None:
        raise FormRefusedError("origin/main cannot be read here, so no signature can be confirmed")
    return tip.decode().strip()


def _lines_at(repo: Path, commit: str) -> list[str]:
    """The record in one commit. No such file there: no lines. A git failure is never taken for an empty record."""
    listed = _git(repo, "ls-tree", commit, "--", RECORD)
    raw = _git(repo, "show", f"{commit}:{RECORD}") if listed else listed
    if raw is None:
        raise FormRefusedError("the history of the record of signed forms cannot be read")
    return _lines(raw)


def _merged_lines(repo: Path) -> list[str]:
    """The record on main, after checking that no version of it there ever lost or changed a line.

    The chain alone cannot show a dropped last line, and dropping one would let the same test be signed again."""
    tip = _main(repo)
    if (_git(repo, "rev-parse", "--is-shallow-repository") or b"").strip() != b"false":
        raise FormRefusedError(
            "this copy of the repository has no full history, so the record cannot be confirmed"
        )
    log = _git(repo, "log", "--first-parent", "--reverse", "--format=%H", tip, "--", RECORD)
    if log is None:
        raise FormRefusedError("the history of the record of signed forms cannot be read")
    lines: list[str] = []
    for commit in log.decode().split():
        newer = _lines_at(repo, commit)
        if newer[: len(lines)] != lines:
            raise FormRefusedError(
                f"the record of signed forms lost or changed a line on main (commit {commit[:8]})"
            )
        lines = newer
    return lines


def _local_lines(repo: Path) -> list[str]:
    path = repo / RECORD
    return _lines(path.read_bytes()) if path.exists() else []


# ------------------------------------------------------------------------------------------------ what others call


def propose_signature(test_id: str, *, owner_words: str, signed_on: date, repo: Path = REPO_ROOT) -> dict:
    """Write the signature line for a complete form, on the current branch. It counts once the owner merges it."""
    _check_id(test_id)
    if not owner_words.strip():
        raise FormRefusedError(f"{test_id}: the owner's words of approval are missing")
    with chain._FileLock(repo / "backend" / "data" / "signed_forms.lock"):
        merged, lines = _merged_lines(repo), _local_lines(repo)
        signed = _signatures(lines)
        if lines[: len(merged)] != merged:
            raise FormRefusedError(
                "the record here does not hold every signature of main: bring main into this branch first"
            )
        if test_id in signed:
            raise FormRefusedError(
                f"{test_id} is already signed. Changed rules need a new form with a new test id"
            )
        _, sha = read_form(test_id, repo)
        entry = {
            "seq": len(lines),
            "prev_sha256": chain._line_sha(lines[-1]) if lines else chain.GENESIS,
            "type": "SIGNED",
            "test_id": test_id,
            "form_sha256": sha,
            "owner_words": owner_words.strip(),
            "signed_on": signed_on.isoformat(),
        }
        fd = os.open(repo / RECORD, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0))
        try:
            chain._write_all(fd, (chain._canon(entry) + "\n").encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
    return entry


def require_signed(test_id: str, *, repo: Path = REPO_ROOT) -> Form:
    """The form, if it is exactly the one signed on main. Anything else is refused. A test calls this first."""
    _check_id(test_id)
    entry = _signatures(_merged_lines(repo)).get(test_id)
    if entry is None:
        raise FormRefusedError(f"{test_id} is not signed on main, so this test may not start")
    form, sha = read_form(test_id, repo)
    if sha != entry["form_sha256"]:
        raise FormRefusedError(
            f"{test_id}: the form was changed after it was signed, so this test may not start"
        )
    return form


def problems(repo: Path = REPO_ROOT) -> list[str]:
    """What is wrong with the signatures in this checkout, merged or not (for the test suite). Empty: nothing.

    Also compares with main, so that a pull request losing one of main's signatures fails BEFORE it is merged. After a
    merge it could not be repaired: main's history would show the loss for good, and every test would be refused."""
    try:
        lines = _local_lines(repo)
        signed = _signatures(lines)
        base = _git(repo, "merge-base", MAIN, "HEAD")  # None where there is no origin/main to compare with
        held = _lines_at(repo, base.decode().strip()) if base else []
    except FormRefusedError as exc:
        return [str(exc)]
    found = []
    if lines[: len(held)] != held:
        found.append("the record here does not hold every signature of main that this branch started from")
    for test_id, entry in signed.items():
        try:
            _check_id(test_id)
            if read_form(test_id, repo)[1] != entry["form_sha256"]:
                found.append(f"{test_id}: the form was changed after it was signed")
        except FormRefusedError as exc:
            found.append(str(exc))
    return found
