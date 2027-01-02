# ruff: noqa: E501 (long lines in messages)
"""The one way to run a new research test: signed form first, one run, a verdict nobody writes by hand (V3-B-04 slices 2 and 3).

RESEARCH-ONLY. `run(test_id, Program(load, pick, measure))` goes in this order, and every doubt is a refusal before any data is read:

  1. the form is exactly the one signed on main (`signed_forms.py`), and `backend/src` and the files of the program are committed
  2. days and horizon come from the form; all outcomes are finished; the test never ran before
  3. reserved days need this test's own approval (`reserved_dates.py`); other tests may not touch a reserved day
  4. STARTED is written to disk. From here the run is used up, whatever happens
  5. `load` reads the data and `pick` chooses stocks, checked for information from the future (`future_check.py`): any sign of it ends
     the run without a verdict. `measure(form, picks, tables)` then gives back numbers, never a verdict
  6. the verdict is worked out here from the signed pass mark, and RESULT is written with both

Only a test on reserved days can read "pass" or "fail". On days somebody may have seen it reads "development only: ...".
Too few finished cases is "inconclusive", never a pass.

  docs/brain/test-results/TEST-RUNS.jsonl   the record, append-only, each line holding the previous line's hash
  <git folder>/signed-runs/runs.jsonl       the runs of this clone, shared by all its worktrees

`problems()` works every stored verdict out again from the signed form, so a pass mark or verdict edited later is found.
Limits: it governs tests that use it, not a person with a database. `measure` must be honest about its numbers; `future_check.py`
names what it cannot see. Helpers outside `backend/src` that the program imports are not checked. A run in another clone is known here
only once merged and fetched. Before the first merge, edited numbers of a development run are not noticed, nor those of a final
test when the record of reserved dates is edited to match. Older signed tests keep their own ways.
"""

from __future__ import annotations

import hashlib
import math
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from numbers import Integral, Real
from pathlib import Path
from typing import Any

import pandas as pd

from swing_trade_ml.core import market_session
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.ml import future_check, merged_record, reserved_dates, signed_forms, used_dates
from swing_trade_ml.ml import holdout_registry as chain

log = get_logger(__name__)
REPO_ROOT = Path(__file__).resolve().parents[4]
RECORD = "docs/brain/test-results/TEST-RUNS.jsonl"
RESERVED = "reserved"
_FIELDS = {
    "STARTED": {"type", "test_id", "form_sha256", "days", "code_version", "at"},
    "RESULT": {
        "type",
        "test_id",
        "form_sha256",
        "pass_mark",
        "minimum_cases",
        "measures",
        "finished_cases",
        "inconclusive_because",
        "verdict",
        "at",
    },
}
_append = reserved_dates._append
Runs = dict[str, dict[str, dict]]  # test id -> {"STARTED": line, "RESULT": line}


class RunRefusedError(RuntimeError):
    """The test may not run, or its numbers give no verdict."""


@dataclass(frozen=True)
class Measured:
    """What a test gives back: one number for each measure of its pass mark, and how many cases were finished."""

    measures: Mapping[str, float]
    finished_cases: int
    inconclusive_because: str | None = (
        None  # the form's other reasons; it can only make the verdict more careful
    )


@dataclass(frozen=True)
class Program:
    """A test in three plain functions. All three take days, horizon, costs and stocks from the form they are given."""

    load: future_check.Load  # (form, until): its tables as they stood at the end of that day
    pick: future_check.Pick  # (tables, day, form): the stocks of that day
    measure: Callable[[signed_forms.Form, dict[date, future_check.Picks], dict[str, pd.DataFrame]], Measured]


# ------------------------------------------------------------------------------------------------ the verdict


def _checked(form: signed_forms.Form, got: Any) -> Measured:
    """The numbers as plain Python numbers (numpy's are welcome: a wrong type would waste the only run)."""
    if not isinstance(got, Measured) or not isinstance(got.measures, Mapping):
        raise RunRefusedError(f"{form.test_id}: the test gave back no measures")
    wanted = {rule.measure for rule in form.pass_mark}
    if set(got.measures) != wanted:
        raise RunRefusedError(f"{form.test_id}: the measures are not those of the form: {sorted(wanted)}")
    for name, value in got.measures.items():
        if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value):
            raise RunRefusedError(f"{form.test_id}: {name} is {value!r}, not a number")
    cases = got.finished_cases
    if isinstance(cases, bool) or not isinstance(cases, Integral) or cases < 0:
        raise RunRefusedError(f"{form.test_id}: finished_cases must be a whole number")
    why = got.inconclusive_because
    if why is not None and (not isinstance(why, str) or not why.strip()):
        raise RunRefusedError(f"{form.test_id}: the reason for no verdict is empty")
    return Measured({name: float(value) for name, value in got.measures.items()}, int(cases), why)


def _holds(rule: signed_forms.PassRule, value: float) -> bool:
    match rule.rule:
        case "above":
            return value > rule.value
        case "at_least":
            return value >= rule.value
        case "below":
            return value < rule.value
        case "at_most":
            return value <= rule.value


def verdict_of(
    form: signed_forms.Form, measures: Mapping[str, float], cases: int, why: str | None, *, reserved: bool
) -> str:
    """The only place where a verdict is made."""
    if why is not None or cases < form.minimum_cases:
        return "inconclusive"
    met = all(_holds(rule, measures[rule.measure]) for rule in form.pass_mark)
    if reserved:
        return "pass" if met else "fail"
    return f"development only: conditions {'met' if met else 'not met'}"


# ------------------------------------------------------------------------------------------------ the record


@contextmanager
def _plain_refusals() -> Iterator[None]:
    try:
        yield
    except (
        merged_record.RecordError,
        chain.HoldoutRegistryError,
        signed_forms.FormRefusedError,
        reserved_dates.ReservedRefusedError,
        future_check.FutureDataError,
    ) as exc:
        raise RunRefusedError(str(exc)) from exc


def _bare(entry: Mapping[str, Any]) -> dict:
    return {k: v for k, v in entry.items() if k not in ("seq", "prev_sha256", "_line_sha256")}


def _parsed(lines: list[str], name: str) -> list[dict]:
    try:
        entries = [_bare(e) for e in chain._parse_chain(lines)]
    except chain.RegistryCorrupt as exc:
        raise RunRefusedError(f"{name} is damaged: {exc}") from exc
    for e in entries:
        if set(e) != _FIELDS.get(e.get("type"), set()) or not isinstance(e["test_id"], str):
            raise RunRefusedError(f"{name} is damaged: a line has the wrong fields")
    return entries


def _add(runs: Runs, entries: list[dict]) -> None:
    """The first line of each kind stays: the same step from another clone adds nothing."""
    for e in entries:
        mine = runs.setdefault(e["test_id"], {})
        if e["type"] == "RESULT" and "STARTED" not in mine:
            raise RunRefusedError(
                f"the record of test runs is damaged: {e['test_id']} has a result but no start"
            )
        mine.setdefault(e["type"], e)


def _here(repo: Path) -> tuple[Runs, list[str]]:
    lines, runs = merged_record.local_lines(repo / RECORD), {}
    _add(runs, _parsed(lines, RECORD))
    return runs, lines


def _journal(repo: Path) -> Path:
    folder = merged_record.git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if folder is None:
        raise RunRefusedError("this is not a git checkout, so nobody can say which tests already ran")
    return Path(folder.decode().strip()) / "signed-runs" / "runs.jsonl"


def _known(repo: Path, journal: Path) -> tuple[Runs, list[str]]:
    """Every run known here, and the lines of main."""
    held = [line for line, _ in merged_record.merged_lines(repo, RECORD)]
    runs: Runs = {}
    _add(runs, _parsed(held, RECORD))
    _add(runs, [e for mine in _here(repo)[0].values() for e in mine.values()])
    _add(runs, _parsed(merged_record.local_lines(journal), str(journal)))
    return runs, held


def _refuse_second_run(runs: Runs, test_id: str) -> None:
    if test_id in runs:
        raise RunRefusedError(
            f"{test_id} already ran. A test runs once; changed rules need a new form with a new test id"
        )


def _save(repo: Path, journal: Path, held: list[str], only: str | None = None) -> int:
    """Copy the journal into the record here; `only` one test, so that a run never brings half of another test along."""
    runs, lines = _here(repo)
    if lines[: len(held)] != held:
        raise RunRefusedError(
            "the record of test runs here does not hold every line of main: bring main into this branch first"
        )
    added = 0
    for e in _parsed(merged_record.local_lines(journal), str(journal)):
        if only in (None, e["test_id"]) and e["type"] not in runs.get(e["test_id"], {}):
            _add(runs, [e])
            _append(repo / RECORD, e)
            added += 1
    return added


@contextmanager
def _alone(repo: Path) -> Iterator[Path]:
    with _plain_refusals():
        journal = _journal(repo)
        with chain._FileLock(journal.with_suffix(".lock")):
            yield journal


def _write_start(repo: Path, fields: dict) -> None:
    with _alone(repo) as journal:
        runs, held = _known(repo, journal)
        _refuse_second_run(runs, fields["test_id"])
        _append(journal, fields)
        try:
            _save(repo, journal, held, fields["test_id"])
        except OSError as exc:
            raise RunRefusedError(
                f"{fields['test_id']}: its start is written down and counts, but could not be copied into the record: {exc}"
            ) from exc


def _write_result(repo: Path, fields: dict) -> None:
    with _alone(repo) as journal:
        _append(journal, fields)
        try:
            _save(repo, journal, [], fields["test_id"])
        except (OSError, RunRefusedError, merged_record.RecordError) as exc:
            log.warning("signed_run_result_not_copied", test_id=fields["test_id"], why=str(exc))


def result_sha256(result: Mapping[str, Any]) -> str:
    """The fingerprint of a RESULT line without its place in the record."""
    return hashlib.sha256(chain._canon(_bare(result)).encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------------------------------------ one run


def _file_of(part: Any, name: str, repo: Path) -> str:
    """The file a part of the program is written in, which must be a committed file of this checkout."""
    code = getattr(part, "__code__", None)
    if code is None or hasattr(part, "__wrapped__"):
        raise RunRefusedError(
            f"{name} must be a plain function without a decorator, so that its file can be checked"
        )
    try:
        file = Path(code.co_filename).resolve().relative_to(repo.resolve()).as_posix()
    except ValueError:
        file = None
    if file is None or merged_record.git(repo, "ls-files", "--error-unmatch", "--", file) is None:
        raise RunRefusedError(
            f"{code.co_filename} is not committed in this checkout, so the run could not be repeated"
        )
    return file


def _code_version(program: Program, repo: Path) -> str:
    parts = {name: getattr(program, name, None) for name in ("load", "pick", "measure")}
    files = ("backend/src", *sorted({_file_of(part, name, repo) for name, part in parts.items()}))
    changed = merged_record.git(repo, "status", "--porcelain", "--untracked-files=all", "--", *files)
    head = merged_record.git(repo, "rev-parse", "HEAD")
    if changed is None or head is None:
        raise RunRefusedError("git cannot say which code is running")
    if changed.strip():
        raise RunRefusedError(
            f"{' or '.join(files)} has changes that are not committed, so the run could not be repeated"
        )
    return head.decode().strip()


def _signed(test_id: str, repo: Path) -> tuple[signed_forms.Form, str]:
    form = signed_forms.require_signed(test_id, repo=repo)
    again, sha = signed_forms.read_form(test_id, repo)
    if again != form:
        raise RunRefusedError(f"{test_id}: the form changed while it was read")
    return form, sha


def _outcome_end(form: signed_forms.Form, today: date) -> date:
    """The last outcome day, which is also the last day of data that the test is given. Refuses while it is not over."""
    far = form.last_day + timedelta(days=reserved_dates.FURTHEST_OUTCOME_DAYS)
    try:
        end = reserved_dates.outcome_end(form.last_day, form.horizon_days)
    except reserved_dates.ReservedRefusedError:
        if far >= today:
            raise
        return far  # an old year without a holiday list; `require_not_reserved` refuses if a reserved day is this close
    if today <= end:
        raise RunRefusedError(f"{form.test_id}: its outcomes are not finished before {end} is over")
    return end


def _history_guard(
    form: signed_forms.Form, approval: Mapping[str, Any] | None, repo: Path
) -> Callable[[date], None]:
    """Refuses history that reaches into days reserved for another test. Days of the test itself were checked before."""
    own = form.first_day
    if approval is not None:
        own = min(own, reserved_dates._local(repo)[0].periods[approval["period_id"]].first)

    def may_read(first: date) -> None:
        if first < own:
            reserved_dates.require_not_reserved(first, own - timedelta(days=1), horizon_days=0, repo=repo)

    return may_read


def run(
    test_id: str,
    program: Program,
    *,
    today: date | None = None,
    repo: Path = REPO_ROOT,
) -> str:
    """Run the signed test once and give its verdict. No part of the program is called before everything is in order."""
    today = today or datetime.now(market_session.IST).date()
    with _plain_refusals():
        form, sha = _signed(test_id, repo)
        code = _code_version(program, repo)
        end = _outcome_end(form, today)
        runs, held = _known(repo, _journal(repo))
        _refuse_second_run(runs, test_id)
        if _here(repo)[1][: len(held)] != held:
            raise RunRefusedError(
                "the record of test runs here does not hold every line of main: bring main into this branch first"
            )
        approval = reserved_dates.approval_of(test_id, repo=repo)
        if approval is None:
            reserved_dates.require_not_reserved(
                form.first_day, form.last_day, horizon_days=form.horizon_days, repo=repo
            )
            days = used_dates.period_use(form.first_day, end, today=today).use.value
        else:
            if approval["result_file"] != RECORD:
                raise RunRefusedError(f"{test_id}: the approval names another result file than {RECORD}")
            days = RESERVED
            reserved_dates.start_look(
                test_id,
                rules_sha256=sha,
                first=form.first_day,
                last=form.last_day,
                horizon_days=form.horizon_days,
                today=today,
                repo=repo,
            )
    try:
        _write_start(
            repo,
            {
                "type": "STARTED",
                "test_id": test_id,
                "form_sha256": sha,
                "days": days,
                "code_version": code,
                "at": _now(),
            },
        )
        with _plain_refusals():
            picks, tables = future_check.make_picks(
                form, program.load, program.pick, end, may_read=_history_guard(form, approval, repo)
            )
        got = _checked(form, program.measure(form, picks, tables))
        if approval is not None:
            reserved_dates.mark_seen(test_id, repo=repo)
    except BaseException as exc:
        if approval is not None:
            _stop_look(test_id, exc, repo)
        raise
    verdict = verdict_of(
        form, got.measures, got.finished_cases, got.inconclusive_because, reserved=approval is not None
    )
    result = {
        "type": "RESULT",
        "test_id": test_id,
        "form_sha256": sha,
        "pass_mark": [rule.model_dump() for rule in form.pass_mark],
        "minimum_cases": form.minimum_cases,
        "measures": dict(got.measures),
        "finished_cases": got.finished_cases,
        "inconclusive_because": got.inconclusive_because,
        "verdict": verdict,
        "at": _now(),
    }
    _write_result(repo, result)
    if approval is not None:
        with _plain_refusals():
            reserved_dates.mark_finished(test_id, result_sha256(result), repo=repo)
    return verdict


def _stop_look(test_id: str, why: BaseException, repo: Path) -> None:
    """Note the crash. The look is used up with or without this note, and the first error is the one to show."""
    try:
        reserved_dates.mark_stopped(test_id, f"the run ended early: {type(why).__name__}", repo=repo)
    except Exception as exc:  # noqa: BLE001
        log.warning("signed_run_stop_not_noted", test_id=test_id, why=str(exc))


def save_runs(*, repo: Path = REPO_ROOT) -> int:
    """Copy this clone's runs, and its looks at reserved days, into the records of this checkout; how many lines were new. May be
    repeated, for example after a merge conflict (take main's version of the records first) or a crash after the result."""
    with _plain_refusals():
        new = reserved_dates.save_looks(repo=repo) + _close_looks(repo)
    with _alone(repo) as journal:
        return new + _save(repo, journal, _known(repo, journal)[1])


def _close_looks(repo: Path) -> int:
    """Finish a look whose result was written just before a crash. Only results in the journal count, not edited ones."""
    runs, journal = {}, _journal(repo)
    _add(runs, _parsed(merged_record.local_lines(journal), str(journal)))
    tests = reserved_dates._local(repo)[0].tests
    open_ones = [
        mine["RESULT"]
        for test_id, mine in runs.items()
        if "RESULT" in mine and test_id in tests and tests[test_id].state == "SEEN"
    ]
    for result in open_ones:
        reserved_dates.mark_finished(result["test_id"], result_sha256(result), repo=repo)
    return len(open_ones)


# ------------------------------------------------------------------------------------------------ checking what is stored


def _final_tests(repo: Path) -> dict[str, str | None]:
    """Each test approved for reserved days -> the fingerprint of its result, as the record of reserved dates here holds it."""
    with _plain_refusals():
        book, _ = reserved_dates._local(repo)
    finished = {k["test_id"]: k["result_sha256"] for k in book.looks if k["type"] == "FINISHED"}
    return {test_id: finished.get(test_id) for test_id in book.tests}


def _wrong_with(mine: Mapping[str, dict], finals: Mapping[str, str | None], repo: Path) -> str | None:
    started, result = mine["STARTED"], mine.get("RESULT")
    form, sha = signed_forms.read_form(started["test_id"], repo)
    if started["form_sha256"] != sha or (result and result["form_sha256"] != sha):
        return "it does not belong to the signed form"
    reserved = started["days"] == RESERVED
    if reserved != (started["test_id"] in finals):
        return "reserved days or not: it does not agree with the record of reserved dates"
    if result is None:
        return None  # started and never finished: used up, and nothing to check
    if result["pass_mark"] != [rule.model_dump() for rule in form.pass_mark]:
        return "its pass mark is not the signed one"
    if result["minimum_cases"] != form.minimum_cases:
        return "its minimum number of cases is not the signed one"
    got = _checked(
        form, Measured(result["measures"], result["finished_cases"], result["inconclusive_because"])
    )
    if reserved and finals[started["test_id"]] != result_sha256(result):
        return "the record of reserved dates does not hold this result (after a crash: save_runs)"
    if result["verdict"] != verdict_of(
        form, got.measures, got.finished_cases, got.inconclusive_because, reserved=reserved
    ):
        return "its verdict does not follow from its numbers and the signed pass mark"
    return None


def problems(repo: Path = REPO_ROOT) -> list[str]:
    """What is wrong with the stored runs in this checkout, merged or not (for the test suite). Empty: nothing."""
    try:
        with _plain_refusals():
            runs, lines = _here(repo)
            held = merged_record.lines_branch_started_with(repo, RECORD)
            signed = signed_forms._signatures(signed_forms._local_lines(repo))
            finals = _final_tests(repo) if runs else {}
            steps = Counter((e["test_id"], e["type"]) for e in _parsed(lines, RECORD))
    except RunRefusedError as exc:
        return [str(exc)]
    found = []
    if lines[: len(held)] != held:
        found.append("the record of test runs does not hold every line of main that this branch started from")
    found += [f"{test_id}: more than one {kind} line" for (test_id, kind), n in steps.items() if n > 1]
    for test_id, mine in runs.items():
        entry = signed.get(test_id)
        if entry is None or entry["form_sha256"] != mine["STARTED"]["form_sha256"]:
            found.append(f"{test_id}: it ran, but not from the signed form")
            continue
        try:
            with _plain_refusals():
                wrong = _wrong_with(mine, finals, repo)
        except RunRefusedError as exc:
            wrong = str(exc)
        if wrong:
            found.append(f"{test_id}: {wrong}")
    return found
