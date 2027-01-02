# ruff: noqa: E501 (long lines in messages)
"""Days kept for one final test: who may look, and only once (V3-B-02 slice 2). RESEARCH-ONLY.

Why it exists: a result on days somebody has already examined proves nothing. A period is reserved before it happens,
each test on it is approved by name, and each approved test looks once.

  docs/brain/reserved-dates/RESERVED-DATES.jsonl   the record, append-only, each line holding the previous line's hash
  <git folder>/reserved-dates/looks.jsonl          the looks of this clone, shared by all its worktrees

  RESERVED -> APPROVED -> STARTED -> SEEN -> FINISHED        STOPPED may follow APPROVED, STARTED or SEEN
  RESERVED -> RELEASED    a reservation made by mistake, while nobody has looked

THE OWNER'S MERGE IS THE APPROVAL. `propose_*` only write a line on a branch; RESERVED, APPROVED and RELEASED count once they
are on `origin/main`. A test program calls `start_look` BEFORE it reads any data: STARTED is then on disk, so a crash is a look.
Every other program that reads results calls `require_not_reserved`.

- Days include the outcomes: an idea of the last day finishes up to `horizon_days` trading days later, plus one spare.
- Several tests may share a period only when all were approved on main before the first look.
- Days open again once every test that could still look has finished or stopped. They are then used days: add a ledger row.
- Whatever cannot be shown to be in order is a refusal: a damaged record, no `origin/main`, no git, no holiday list.

Limits: it stops programs that ask, not a person reading the database. A look in another clone is known here only after its
line is on main, and main is only as new as the last fetch. Used days are those of this checkout's `used_dates.py`. Somebody who deletes the looks file and its copy in the record hides a look that was not merged yet.
Nothing is reserved today. `holdout_registry.py` lends its chain and lock helpers; it and its own record are not changed.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from swing_trade_ml.core import market_session
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.ml import holdout_registry as chain
from swing_trade_ml.ml import merged_record, used_dates

log = get_logger(__name__)
REPO_ROOT = Path(__file__).resolve().parents[4]
RECORD = "docs/brain/reserved-dates/RESERVED-DATES.jsonl"
MAX_HORIZON = 15  # trading days; the settled limit
FURTHEST_OUTCOME_DAYS = 60  # calendar days that surely hold MAX_HORIZON trading days and the spare one

_ID = re.compile(r"[a-z0-9][a-z0-9-]{2,59}")
_SHA = re.compile(r"[0-9a-f]{64}")
_SIGNED = {"why", "owner_words", "signed_on"}
_FIELDS = {
    "RESERVED": {"period_id", "first_day", "last_day"} | _SIGNED,
    "APPROVED": {
        "test_id",
        "period_id",
        "rules_sha256",
        "first_day",
        "last_day",
        "horizon_days",
        "outcome_end",
        "result_file",
    }
    | _SIGNED,
    "RELEASED": {"period_id"} | _SIGNED,
    "STARTED": {"test_id", "at", "approved_then"},
    "SEEN": {"test_id", "at"},
    "FINISHED": {"test_id", "at", "result_sha256"},
    "STOPPED": {"test_id", "at", "reason"},
}
_LOOKS = ("STARTED", "SEEN", "FINISHED", "STOPPED")
_MAY_FOLLOW = {
    "STARTED": ("APPROVED",),
    "SEEN": ("STARTED",),
    "FINISHED": ("SEEN",),
    "STOPPED": ("APPROVED", "STARTED", "SEEN"),
}


class ReservedRefusedError(RuntimeError):
    """The days are reserved, or it cannot be shown that they are not."""


@dataclass
class _Period:
    first: date
    last: date
    merged_on: date | None = None  # India date of the merge; None: not on main
    started: list[dict] = field(default_factory=list)  # STARTED lines, in order
    released: bool = False


@dataclass
class _Test:
    entry: dict
    state: str = "APPROVED"


@dataclass
class _Book:
    periods: dict[str, _Period] = field(default_factory=dict)
    tests: dict[str, _Test] = field(default_factory=dict)
    looks: list[dict] = field(default_factory=list)


# ------------------------------------------------------------------------------------------------ reading the record


def _parsed(lines: list[str]) -> list[dict]:
    try:
        entries = chain._parse_chain(lines)
    except chain.RegistryCorrupt as exc:
        raise ReservedRefusedError(f"the record of reserved dates is damaged: {exc}") from exc
    return [{k: v for k, v in e.items() if k not in ("seq", "prev_sha256", "_line_sha256")} for e in entries]


def _add(book: _Book, e: dict, merged_on: date | None = None) -> None:
    """Apply one line. Anything out of order is a refusal."""
    kind = e.get("type")
    if kind not in _FIELDS or set(e) != _FIELDS[kind] | {"type"}:
        raise ReservedRefusedError("the record of reserved dates is damaged: a line has the wrong fields")
    try:
        if kind == "RESERVED":
            _add_period(book, e, merged_on)
        elif kind == "APPROVED":
            _add_test(book, e)
        elif kind == "RELEASED":
            _add_release(book, e)
        else:
            _add_look(book, e)
    except (TypeError, ValueError) as exc:
        raise ReservedRefusedError(f"the record of reserved dates is damaged: {exc}") from exc


def _filled(e: Mapping[str, Any], *names: str) -> None:
    for name in names:
        if not isinstance(e[name], str) or not e[name].strip():
            raise ReservedRefusedError(f"{name} is missing")


def _check_id(value: Any) -> None:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ReservedRefusedError(f"{value!r} is not an id: 3 to 60 small letters, digits and dashes")


def _check_sha(value: Any, name: str) -> None:
    if not isinstance(value, str) or not _SHA.fullmatch(value):
        raise ReservedRefusedError(f"{name} is not a fingerprint (64 characters, sha256)")


def _span(e: Mapping[str, Any]) -> tuple[date, date]:
    first, last = date.fromisoformat(e["first_day"]), date.fromisoformat(e["last_day"])
    if last < first:
        raise ReservedRefusedError(f"the period {first} to {last} ends before it starts")
    return first, last


def _add_period(book: _Book, e: dict, merged_on: date | None) -> None:
    _check_id(e["period_id"])
    _filled(e, "why", "owner_words")
    first, last = _span(e)
    if first <= date.fromisoformat(e["signed_on"]):
        raise ReservedRefusedError("only days after the day of signing can be reserved")
    if e["period_id"] in book.periods:
        raise ReservedRefusedError(f"{e['period_id']} is already reserved")
    for name, p in book.periods.items():
        if not p.released and first <= p.last and p.first <= last:
            raise ReservedRefusedError(f"{first} to {last} shares days with {name} ({p.first} to {p.last})")
    book.periods[e["period_id"]] = _Period(first, last, merged_on)


def _usable(book: _Book, period_id: str) -> _Period:
    period = book.periods.get(period_id)
    if period is None:
        raise ReservedRefusedError(f"{period_id} is not reserved")
    if period.released:
        raise ReservedRefusedError(f"{period_id} was released")
    return period


def _add_release(book: _Book, e: dict) -> None:
    _filled(e, "why", "owner_words")
    date.fromisoformat(e["signed_on"])
    period = _usable(book, e["period_id"])
    if period.started:
        raise ReservedRefusedError(f"{e['period_id']} has already been looked at, so it cannot be released")
    period.released = True


def _add_test(book: _Book, e: dict) -> None:
    _check_id(e["test_id"])
    _filled(e, "why", "owner_words", "result_file")
    _check_sha(e["rules_sha256"], "rules_sha256")
    first, last = _span(e)
    date.fromisoformat(e["signed_on"])
    end = date.fromisoformat(e["outcome_end"])
    if e["test_id"] in book.tests:
        raise ReservedRefusedError(
            f"{e['test_id']} is already approved. Changed rules need a new approval with a new test id"
        )
    period = _usable(book, e["period_id"])
    _check_horizon(e["horizon_days"], 1)
    if not (period.first <= first and last < end <= period.last):
        raise ReservedRefusedError(
            f"{e['test_id']}: its days and outcomes ({first} to {end}) do not fit inside {e['period_id']} "
            f"({period.first} to {period.last})"
        )
    book.tests[e["test_id"]] = _Test(e)


def _has_started(book: _Book, test_id: str) -> bool:
    return any(k["type"] == "STARTED" and k["test_id"] == test_id for k in book.looks)


def _add_look(book: _Book, e: dict) -> None:
    test = book.tests.get(e["test_id"])
    if test is None:
        raise ReservedRefusedError(f"{e['test_id']} is not approved")
    # Given up in one clone after it had started in another: the look happened, and must never be dropped.
    late_start = e["type"] == "STARTED" and test.state == "STOPPED" and not _has_started(book, e["test_id"])
    if not late_start and test.state not in _MAY_FOLLOW[e["type"]]:
        raise ReservedRefusedError(
            f"{e['test_id']} is already {test.state}, so {e['type']} cannot follow: a test looks once"
        )
    datetime.fromisoformat(e["at"])
    if e["type"] == "STARTED":
        if not isinstance(e["approved_then"], list) or e["test_id"] not in e["approved_then"]:
            raise ReservedRefusedError("the record of reserved dates is damaged: a start names no approval")
        book.periods[test.entry["period_id"]].started.append(e)
    elif e["type"] == "FINISHED":
        _check_sha(e["result_sha256"], "the fingerprint of the result")
    elif e["type"] == "STOPPED":
        _filled(e, "reason")
    if not late_start:
        test.state = e["type"]
    book.looks.append(e)


def _is_new(book: _Book, look: dict) -> bool:
    """Not known yet. The same step of the same test from another clone adds nothing: the look is used up already."""
    if look["type"] == "STARTED":
        return not _has_started(book, look["test_id"])
    test = book.tests.get(look["test_id"])
    ended = test is not None and test.state in ("FINISHED", "STOPPED")
    return not ended and all((k["type"], k["test_id"]) != (look["type"], look["test_id"]) for k in book.looks)


def _add_new_looks(book: _Book, entries: Iterable[dict]) -> None:
    for e in entries:
        if _is_new(book, e):
            _add(book, e)


def _book_on_main(repo: Path) -> tuple[_Book, list[str]]:
    merged = merged_record.merged_lines(repo, RECORD)
    lines = [line for line, _ in merged]
    book = _Book()
    for e, (_, at) in zip(_parsed(lines), merged, strict=True):
        _add(book, e, at.astimezone(market_session.IST).date())
    return book, lines


def _local(repo: Path) -> tuple[_Book, list[str]]:
    lines, book = merged_record.local_lines(repo / RECORD), _Book()
    for e in _parsed(lines):
        _add(book, e)
    return book, lines


def _journal(repo: Path) -> Path:
    folder = merged_record.git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if folder is None:
        raise ReservedRefusedError("this is not a git checkout, so nobody can say which days are reserved")
    return Path(folder.decode().strip()) / "reserved-dates" / "looks.jsonl"


def _looks_in(looks_file: Path) -> list[dict]:
    try:
        looks = _parsed(merged_record.local_lines(looks_file))
    except (ReservedRefusedError, merged_record.RecordError) as exc:
        raise ReservedRefusedError(f"the looks file {looks_file} is damaged: {exc}") from exc
    if any(e.get("type") not in _LOOKS or not isinstance(e.get("test_id"), str) for e in looks):
        raise ReservedRefusedError(f"the looks file {looks_file} is damaged: a line is not a look")
    return looks


def _everything_known(repo: Path, looks_file: Path) -> tuple[_Book, _Book, list[str]]:
    """What main holds plus every look known here; the record of this checkout; the lines of main."""
    book, held = _book_on_main(repo)
    here, _ = _local(repo)
    journal = _looks_in(looks_file)
    _add_new_looks(book, (e for e in here.looks if e["test_id"] in book.tests))
    _add_new_looks(book, journal)
    return book, here, held


@contextmanager
def _plain_refusals() -> Iterator[None]:
    try:
        yield
    except (merged_record.RecordError, chain.HoldoutRegistryError) as exc:
        raise ReservedRefusedError(str(exc)) from exc


@contextmanager
def _alone(repo: Path) -> Iterator[Path]:
    """One writer at a time on this computer, across all its worktrees. Gives the looks file."""
    with _plain_refusals():
        looks_file = _journal(repo)
        with chain._FileLock(looks_file.with_suffix(".lock")):
            yield looks_file


# ------------------------------------------------------------------------------------------------ writing


def _append(path: Path, fields: Mapping[str, Any]) -> None:
    lines = merged_record.local_lines(path)
    prev = chain._line_sha(lines[-1]) if lines else chain.GENESIS
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0))
    try:
        line = chain._canon({**fields, "seq": len(lines), "prev_sha256": prev}) + "\n"
        chain._write_all(fd, line.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)


def _writable(repo: Path, held: list[str]) -> _Book:
    """The record of this checkout, if a line may be added to it: it must hold every line of main (`held`)."""
    book, lines = _local(repo)
    if lines[: len(held)] != held:
        raise ReservedRefusedError(
            "the record here does not hold every line of main: bring main into this branch first"
        )
    return book


def _save(repo: Path, looks_file: Path, held: list[str]) -> int:
    book, added = _writable(repo, held), 0
    for e in _looks_in(looks_file):
        if _is_new(book, e):
            _add(book, e)
            _append(repo / RECORD, e)
            added += 1
    return added


def _write_look(repo: Path, looks_file: Path, held: list[str], fields: dict) -> None:
    """First the looks file, which every worktree reads; then its copy in the record.

    Without a copy a test may not begin. One that is running goes on: its look is used up, and `save_looks` copies later."""
    _append(looks_file, fields)
    try:
        _save(repo, looks_file, held)
    except (OSError, ReservedRefusedError, merged_record.RecordError) as exc:
        if fields["type"] != "STARTED":
            log.warning("reserved_dates_look_not_copied", test_id=fields["test_id"], why=str(exc))
            return
        raise ReservedRefusedError(
            f"{fields['test_id']}: {fields['type']} is written down and counts, but it could not be copied into the "
            f"record. Put that right, then call save_looks: {exc}"
        ) from exc


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------------------------------------ outcome days


def _check_horizon(value: Any, least: int) -> None:
    if type(value) is not int or not least <= value <= MAX_HORIZON:
        raise ReservedRefusedError(f"horizon_days must be a whole number from {least} to {MAX_HORIZON}")


def outcome_end(last_day: date, horizon_days: int) -> date:
    """The last day whose prices can decide an idea of `last_day`: the horizon in trading days, and one spare."""
    day = last_day
    for _ in range(horizon_days + 1):
        day = market_session.next_trading_day(day)
    for year in range(last_day.year, day.year + 1):
        if year not in market_session.NSE_HOLIDAYS:
            raise ReservedRefusedError(f"there is no holiday list for {year}, so outcome days are not known")
    return day


# ------------------------------------------------------------------------------------------------ what others call


def require_not_reserved(
    first_day: date, last_day: date, *, horizon_days: int, repo: Path = REPO_ROOT
) -> None:
    """For every program that reads results: refuses when its days, or the days of its outcomes, touch a reserved day.

    `horizon_days=0` when `last_day` is already the last day of prices that the program reads."""
    if last_day < first_day:
        raise ReservedRefusedError(f"the period {first_day} to {last_day} ends before it starts")
    _check_horizon(horizon_days, 0)
    with _plain_refusals():
        book, here, _ = _everything_known(repo, _journal(repo))
    periods = {**here.periods, **book.periods}
    # No outcome is further away than this, so days far from every reserved day need no holiday list.
    reach = last_day + timedelta(days=FURTHEST_OUTCOME_DAYS if horizon_days else 0)
    closed = {
        name: p
        for name, p in periods.items()
        if not p.released and not _open_again(book, name) and first_day <= p.last and p.first <= reach
    }
    if not closed:
        return
    end = outcome_end(last_day, horizon_days) if horizon_days else last_day
    for name, p in closed.items():
        if p.first <= end:
            raise ReservedRefusedError(
                f"{first_day} to {end} (outcomes included) touches the reserved days {p.first} to {p.last} ({name}). "
                "Choose other days, or ask the owner to approve this exact test"
            )


def _open_again(book: _Book, period_id: str) -> bool:
    """Somebody has looked, and every test that still could has finished or stopped."""
    period = book.periods.get(period_id)
    if period is None or not period.started:
        return False
    return all(book.tests[t].state in ("FINISHED", "STOPPED") for t in period.started[0]["approved_then"])


def approval_of(test_id: str, *, repo: Path = REPO_ROOT) -> dict | None:
    """The approval of this test on main, used up or not; None when there is none. It permits nothing: `start_look` does."""
    with _plain_refusals():
        test = _everything_known(repo, _journal(repo))[0].tests.get(test_id)
    return dict(test.entry) if test else None


def start_look(
    test_id: str,
    *,
    rules_sha256: str,
    first: date,
    last: date,
    horizon_days: int,
    today: date | None = None,
    repo: Path = REPO_ROOT,
) -> None:
    """Call BEFORE reading any data. Returns only if this exact test is approved on main and has never looked."""
    today = today or datetime.now(market_session.IST).date()
    with _alone(repo) as looks_file:
        book, _, held = _everything_known(repo, looks_file)
        test = book.tests.get(test_id)
        if test is None:
            raise ReservedRefusedError(f"{test_id} is not approved on main, so it may not look")
        if test.state != "APPROVED":
            raise ReservedRefusedError(f"{test_id} is already {test.state}: a test looks once")
        asked = {
            "rules_sha256": rules_sha256,
            "first_day": first.isoformat(),
            "last_day": last.isoformat(),
            "horizon_days": horizon_days,
        }
        changed = [name for name, value in asked.items() if test.entry[name] != value]
        if changed:
            raise ReservedRefusedError(f"{test_id}: not what was approved ({', '.join(changed)})")
        name = test.entry["period_id"]
        period = _usable(book, name)
        _check_still_clean(name, period, test_id)
        end = outcome_end(last, horizon_days)  # counted again: the holiday list may have changed
        if end > period.last:
            raise ReservedRefusedError(f"{test_id}: its outcomes now run to {end}, past the end of {name}")
        if today <= end:
            raise ReservedRefusedError(f"{test_id}: its outcomes are not finished before {end} is over")
        _writable(repo, held)  # so that the look can be saved
        approved = sorted(t for t, other in book.tests.items() if other.entry["period_id"] == name)
        _write_look(
            repo,
            looks_file,
            held,
            {"type": "STARTED", "test_id": test_id, "at": _now(), "approved_then": approved},
        )


def _check_still_clean(name: str, period: _Period, test_id: str) -> None:
    if period.merged_on is None or period.merged_on >= period.first:
        raise ReservedRefusedError(
            f"{name} was merged on {period.merged_on}, not before its first day {period.first}"
        )
    if period.started:
        if test_id not in period.started[0]["approved_then"]:
            raise ReservedRefusedError(
                f"{name} had already been looked at when {test_id} was approved, so its rules prove nothing"
            )
        return  # the first look has its own ledger row by now
    answer = used_dates.period_use(period.first, period.last, today=period.merged_on)
    if answer.use is not used_dates.Use.UNUSED:
        raise ReservedRefusedError(f"{name}: {answer.day} is {answer.use.value}. {answer.reason}")


def _mark(repo: Path, kind: str, test_id: str, **more: str) -> None:
    with _alone(repo) as looks_file:
        book, _, held = _everything_known(repo, looks_file)
        fields = {"type": kind, "test_id": test_id, "at": _now(), **more}
        _add(book, fields)  # refuses a step out of order
        _write_look(repo, looks_file, held, fields)


def mark_seen(test_id: str, *, repo: Path = REPO_ROOT) -> None:
    """Call before the first result is shown, stored or used."""
    _mark(repo, "SEEN", test_id)


def mark_finished(test_id: str, result_sha256: str, *, repo: Path = REPO_ROOT) -> None:
    """The result is stored. Add a row to docs/brain/EXPOSURE-LEDGER.md for the days it used."""
    _mark(repo, "FINISHED", test_id, result_sha256=result_sha256)


def mark_stopped(test_id: str, reason: str, *, repo: Path = REPO_ROOT) -> None:
    """The test ends without a result: a crash, or given up before it started. It may not look again."""
    _mark(repo, "STOPPED", test_id, reason=reason)


def save_looks(*, repo: Path = REPO_ROOT) -> int:
    """Copy this computer's looks into the record of this checkout; how many were new. May be repeated, for example
    after a merge conflict: take main's version of the record, then call this."""
    with _alone(repo) as looks_file:
        return _save(repo, looks_file, _everything_known(repo, looks_file)[2])


def propose_reservation(
    period_id: str,
    first: date,
    last: date,
    *,
    why: str,
    owner_words: str,
    signed_on: date,
    repo: Path = REPO_ROOT,
) -> dict:
    """Write a reservation on the current branch. It can be used once the owner has merged it, before `first`."""
    fields = {
        "type": "RESERVED",
        "period_id": period_id,
        "first_day": first.isoformat(),
        "last_day": last.isoformat(),
        "why": why,
        "owner_words": owner_words,
        "signed_on": signed_on.isoformat(),
    }
    with _alone(repo) as looks_file:
        _add(_writable(repo, _everything_known(repo, looks_file)[2]), fields)
        answer = used_dates.period_use(first, last, today=signed_on)
        if answer.use is not used_dates.Use.UNUSED:
            raise ReservedRefusedError(f"{answer.day} is {answer.use.value}: {answer.reason}")
        _append(repo / RECORD, fields)
    return fields


def propose_approval(
    test_id: str,
    *,
    period_id: str,
    rules_sha256: str,
    first: date,
    last: date,
    horizon_days: int,
    result_file: str,
    why: str,
    owner_words: str,
    signed_on: date,
    repo: Path = REPO_ROOT,
) -> dict:
    """Write an approval on the current branch for decision days `first` to `last`. The owner's merge approves it."""
    _check_horizon(horizon_days, 1)
    fields = {
        "type": "APPROVED",
        "test_id": test_id,
        "period_id": period_id,
        "rules_sha256": rules_sha256,
        "first_day": first.isoformat(),
        "last_day": last.isoformat(),
        "horizon_days": horizon_days,
        "outcome_end": outcome_end(last, horizon_days).isoformat(),
        "result_file": result_file,
        "why": why,
        "owner_words": owner_words,
        "signed_on": signed_on.isoformat(),
    }
    with _alone(repo) as looks_file:
        book, _, held = _everything_known(repo, looks_file)
        _add(_writable(repo, held), fields)
        known = book.periods.get(period_id)
        if known and known.started:
            raise ReservedRefusedError(f"{period_id} has already been looked at: no new test may use it")
        _append(repo / RECORD, fields)
    return fields


def propose_release(
    period_id: str, *, why: str, owner_words: str, signed_on: date, repo: Path = REPO_ROOT
) -> dict:
    """Write on the current branch that a reservation is given up. The days open once the owner has merged it.

    Only while nobody has looked. The id is not used again; days still to come may be reserved under a new one."""
    fields = {
        "type": "RELEASED",
        "period_id": period_id,
        "why": why,
        "owner_words": owner_words,
        "signed_on": signed_on.isoformat(),
    }
    with _alone(repo) as looks_file:
        book, _, held = _everything_known(repo, looks_file)
        known = book.periods.get(period_id)
        if known and known.started:
            raise ReservedRefusedError(f"{period_id} has already been looked at, so it cannot be released")
        _add(_writable(repo, held), fields)
        _append(repo / RECORD, fields)
    return fields


def problems(repo: Path = REPO_ROOT) -> list[str]:
    """What is wrong with the record in this checkout, merged or not (for the test suite). Empty: nothing.

    A pull request that loses or changes one of main's lines must fail BEFORE its merge: main's history would show the
    loss for good, and every program that asks would be refused."""
    try:
        with _plain_refusals():
            _, lines = _local(repo)
            held = merged_record.lines_branch_started_with(repo, RECORD)
    except ReservedRefusedError as exc:
        return [str(exc)]
    if lines[: len(held)] != held:
        return ["the record here does not hold every line of main that this branch started from"]
    return []
