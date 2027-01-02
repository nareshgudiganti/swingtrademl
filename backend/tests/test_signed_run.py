# ruff: noqa: E501 (long lines in test code)
"""V3-B-04 slice 2: a test runs only from its signed form, once, and the verdict is worked out from the signed pass mark.

Every form, day, number and result here is made up. Each test has a small git repository of its own; nothing is fetched.
No database, no market data. The real record would be docs/brain/test-results/TEST-RUNS.jsonl, which is checked against
RESERVED-DATES.jsonl and SIGNED-FORMS.jsonl.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from functools import partial, wraps
from pathlib import Path
from types import FunctionType

import numpy as np
import pandas as pd
import pytest

from swing_trade_ml.core import market_session
from swing_trade_ml.ml import reserved_dates as rd
from swing_trade_ml.ml import signed_forms as sf
from swing_trade_ml.ml import signed_run as sr
from swing_trade_ml.ml.future_check import Table

REPO = Path(__file__).resolve().parents[2]
RECORD = "docs/brain/test-results/TEST-RUNS.jsonl"
REFUSED = sr.RunRefusedError
SIGNED_ON = date(2031, 12, 1)
AFTER = date(2032, 7, 15)
GAIN = "average gain per idea after costs, lower bound"
RATE = "share of winning ideas"

FORM = {
    "form": "form-v1",
    "test_id": "old-days",
    "question": "Do the best five beat every eligible stock?",
    "pass_mark": [
        {"measure": GAIN, "rule": "above", "value": 0.0},
        {"measure": RATE, "rule": "at_least", "value": 0.5},
    ],
    "data": "Made-up prices",
    "first_day": "2022-01-03",
    "last_day": "2022-03-31",
    "stocks": "Made-up stocks",
    "horizon_days": 10,
    "costs": {"slippage_bps": 10.0},
    "comparisons": ["every_stock"],
    "minimum_cases": 200,
    "inconclusive_when": "Prices are missing",
    "one_run": True,
}
FINAL = {"test_id": "final-test", "first_day": "2032-03-01", "last_day": "2032-05-28"}


@pytest.fixture(autouse=True)
def _made_up_calendar(monkeypatch):
    monkeypatch.setitem(market_session.NSE_HOLIDAYS, 2032, {date(2032, 6, 10)})


class Repo:
    def __init__(self, root: Path):
        self.root = root

    def git(self, *args: str) -> str:
        on = "2031-12-02T12:00:00+05:30"
        env = {**os.environ, "GIT_AUTHOR_DATE": on, "GIT_COMMITTER_DATE": on}
        done = subprocess.run(
            ["git", "-C", str(self.root), *args], check=True, capture_output=True, env=env, text=True
        )
        return done.stdout.strip()

    def merge(self) -> None:
        """Commit everything and make it what main holds: in real life, the owner's merge."""
        self.git("add", "--all")
        self.git("commit", "-q", "--allow-empty", "-m", "c")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def write_form(self, **changes) -> Path:
        body = FORM | changes
        path = self.root / sf.FOLDER / f"{body['test_id']}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((json.dumps(body, indent=1) + "\n").encode())
        return path

    def sign(self, **changes) -> None:
        self.write_form(**changes)
        sf.propose_signature(
            changes.get("test_id", "old-days"), owner_words="yes", signed_on=SIGNED_ON, repo=self.root
        )

    def approve(self, result_file=RECORD, rules=None) -> None:
        kw = {"why": "final test", "owner_words": "yes", "signed_on": SIGNED_ON, "repo": self.root}
        rd.propose_reservation("period-a", date(2032, 3, 1), date(2032, 6, 30), **kw)
        rd.propose_approval(
            "final-test",
            period_id="period-a",
            rules_sha256=rules or sf.read_form("final-test", self.root)[1],
            first=date(2032, 3, 1),
            last=date(2032, 5, 28),
            horizon_days=10,
            result_file=result_file,
            **kw,
        )

    @property
    def record(self) -> Path:
        return self.root / RECORD

    @property
    def journal(self) -> Path:
        return self.root / ".git" / "signed-runs" / "runs.jsonl"

    def entries(self, path: Path | None = None) -> list[dict]:
        path = path or self.record
        return [json.loads(x) for x in path.read_text("utf-8").splitlines()] if path.exists() else []

    def rewrite(self, entries: list[dict]) -> None:
        """Somebody edits the record with care: the chain is whole again afterwards."""
        self.record.unlink()
        for e in entries:
            sr._append(self.record, {k: v for k, v in e.items() if k not in ("seq", "prev_sha256")})

    def run(self, test_id="old-days", gain=0.01, rate=0.6, cases=250, why=None, today=AFTER) -> str:
        def measure(form, picks, tables) -> sr.Measured:
            assert form.test_id == test_id
            assert all(form.first_day <= day <= form.last_day for day in picks)
            assert set(tables) == {"prices"}
            return sr.Measured({GAIN: gain, RATE: rate}, cases, why)

        return self.start(test_id, measure, today)

    def start(self, test_id, measure, today=AFTER, file="backend/src/code.py", load=None, pick=None) -> str:
        """Run a program as if it was written in this file of the made-up repository."""
        load = load or (must_not_read if measure is must_not_read else made_up_prices)
        parts = (self.there(part, file) for part in (load, pick or made_up_pick, measure))
        return sr.run(test_id, sr.Program(*parts), today=today, repo=self.root)

    def there(self, part, file="backend/src/code.py"):
        code = part.__code__.replace(co_filename=str(self.root / file))
        return FunctionType(code, part.__globals__, part.__name__, None, part.__closure__)


def made_up_prices(form, until):
    days = [d.date() for d in pd.bdate_range(form.first_day, until)]
    return {"prices": Table(pd.DataFrame({"day": days, "stock": "AAA", "close": 1.0}), known_on="day")}


def made_up_pick(tables, _day, _form):
    return list(tables["prices"]["stock"].unique())


def must_not_read(*_):
    raise AssertionError("data was read")


@pytest.fixture(scope="module")
def prepared(tmp_path_factory) -> Path:
    """Two signed forms on main; the days of one are reserved and that test is approved."""
    repo = Repo(tmp_path_factory.mktemp("prepared"))
    repo.git("init", "-q", "-b", "work", "--template=")
    for key, value in (("user.name", "t"), ("user.email", "t@example.invalid"), ("core.autocrlf", "false")):
        repo.git("config", key, value)
    (repo.root / "backend/src").mkdir(parents=True)
    (repo.root / "backend/src/code.py").write_text("x = 1\n", encoding="utf-8")
    repo.merge()
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(market_session.NSE_HOLIDAYS, 2032, {date(2032, 6, 10)})
        repo.sign()
        repo.sign(**FINAL)
        repo.approve()
        repo.merge()
    return repo.root


@pytest.fixture()
def repo(prepared, tmp_path) -> Repo:
    shutil.copytree(prepared, tmp_path / "repo")
    return Repo(tmp_path / "repo")


# ------------------------------------------------------------------------------------------------ no run without a signed form


@pytest.mark.parametrize("case", ["no form", "not merged", "changed", "code changed", "no origin/main"])
def test_no_data_is_read_when_something_is_not_in_order(repo, case):
    test_id = "old-days"
    if case == "no form":
        test_id = "no-such-test"
    elif case == "not merged":
        test_id = "only-here"
        repo.sign(test_id=test_id)
    elif case == "changed":
        repo.write_form(minimum_cases=100)
    elif case == "code changed":
        (repo.root / "backend/src/code.py").write_text("x = 2\n", encoding="utf-8")
    else:
        repo.git("update-ref", "-d", "refs/remotes/origin/main")
    with pytest.raises(REFUSED):
        repo.start(test_id, must_not_read)
    assert not repo.journal.exists(), "a refusal must not use up the run"


@pytest.mark.parametrize("case", ["new file", "ignored file", "changed file", "outside the repository"])
def test_the_program_of_the_test_must_be_committed(repo, tmp_path, case):
    """Its numbers could not be repeated from the recorded code version."""
    file = repo.root / "backend/scripts/my_test.py"
    file.parent.mkdir(parents=True)
    file.write_text("x = 1\n", encoding="utf-8")
    if case == "ignored file":
        (repo.root / ".gitignore").write_text("my_test.py\n", encoding="utf-8")
    elif case == "changed file":
        repo.merge()
        file.write_text("x = 2\n", encoding="utf-8")
    elif case == "outside the repository":
        file = tmp_path / "my_test.py"
        file.write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(REFUSED, match="committed"):
        repo.start("old-days", must_not_read, file=file)
    assert not repo.journal.exists()


@pytest.mark.parametrize("part", ["load", "pick", "measure"])
def test_every_part_of_the_program_must_be_committed(repo, part):
    parts = {name: repo.there(must_not_read) for name in ("load", "pick", "measure")}
    with pytest.raises(REFUSED, match="committed"):
        sr.run("old-days", sr.Program(**parts | {part: must_not_read}), today=AFTER, repo=repo.root)
    assert not repo.journal.exists()


def test_src_is_checked_when_the_program_is_elsewhere(repo):
    file = repo.root / "backend/scripts/my_test.py"
    file.parent.mkdir(parents=True)
    file.write_text("x = 1\n", encoding="utf-8")
    repo.merge()
    (repo.root / "backend/src/new.py").write_text("x = 2\n", encoding="utf-8")
    with pytest.raises(REFUSED, match="committed"):
        repo.start("old-days", must_not_read, file=file)


def test_a_committed_program_outside_src_may_run_and_an_object_may_not(repo):
    file = repo.root / "backend/scripts/my test.py"
    file.parent.mkdir(parents=True)
    file.write_text("x = 1\n", encoding="utf-8")
    repo.merge()
    for part in (partial(must_not_read), wraps(must_not_read)(repo.there(must_not_read))):
        with pytest.raises(REFUSED, match="plain function"):
            sr.run("old-days", sr.Program(part, part, part), today=AFTER, repo=repo.root)
    with pytest.raises(ZeroDivisionError):
        repo.start("old-days", lambda *_: 1 / 0, file=file)


def test_outcomes_must_be_finished(repo):
    repo.sign(test_id="new-days", first_day="2032-07-01", last_day="2032-07-09")
    repo.merge()
    end = rd.outcome_end(date(2032, 7, 9), 10)
    with pytest.raises(REFUSED, match="not finished"):
        repo.start("new-days", must_not_read, end)
    assert repo.run("new-days", today=date(2032, 7, 31)).startswith("development only")


# ------------------------------------------------------------------------------------------------ one run


def test_the_start_is_on_disk_before_data_is_read(repo):
    seen = []

    def measure(*_):
        seen.extend(e["type"] for e in repo.entries(repo.journal))
        seen.extend(e["type"] for e in repo.entries())
        return sr.Measured({GAIN: 1.0, RATE: 1.0}, 250)

    repo.start("old-days", measure)
    assert seen == ["STARTED", "STARTED"]


@pytest.mark.parametrize("test_id", ["old-days", "final-test"])
def test_a_crash_while_reading_data_uses_up_the_run(repo, test_id):
    def crash(*_):
        raise ZeroDivisionError("made up")

    with pytest.raises(ZeroDivisionError):
        repo.start(test_id, crash)
    with pytest.raises(REFUSED, match="already"):
        repo.start(test_id, must_not_read)
    if test_id == "final-test":
        last = json.loads((repo.root / rd.RECORD).read_text("utf-8").splitlines()[-1])
        assert last["type"] == "STOPPED"


def test_a_finished_test_does_not_run_again(repo):
    repo.run()
    before = repo.journal.read_bytes()
    with pytest.raises(REFUSED, match="already"):
        repo.start("old-days", must_not_read)
    assert repo.journal.read_bytes() == before


@pytest.mark.parametrize("known_from", ["main", "the record here", "the journal"])
def test_a_run_is_remembered_from_each_place(repo, known_from):
    repo.run()
    if known_from == "main":
        repo.merge()
        repo.record.unlink()
    if known_from == "the journal":
        repo.record.unlink()
    else:
        repo.journal.unlink()
    with pytest.raises(REFUSED, match="already"):
        repo.start("old-days", must_not_read)


def test_a_run_in_another_worktree_counts_here_and_can_be_saved_here(repo, tmp_path):
    repo.git("worktree", "add", "-q", "-b", "second", str(tmp_path / "second"))
    Repo(tmp_path / "second").run()
    with pytest.raises(REFUSED, match="already"):
        repo.start("old-days", must_not_read)
    assert sr.save_runs(repo=repo.root) == 2
    assert sr.save_runs(repo=repo.root) == 0
    assert sr.problems(repo.root) == []


def test_another_test_here_does_not_bring_half_of_a_final_test_along(repo, tmp_path):
    repo.git("worktree", "add", "-q", "-b", "second", str(tmp_path / "second"))
    Repo(tmp_path / "second").run("final-test")
    repo.run()
    assert {e["test_id"] for e in repo.entries()} == {"old-days"}
    assert sr.problems(repo.root) == []
    assert sr.save_runs(repo=repo.root) == 5  # two lines of the run, three of its look
    assert sr.save_runs(repo=repo.root) == 0
    assert sr.problems(repo.root) == []


def test_a_crash_after_the_result_is_repaired_by_saving(repo, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(rd, "mark_finished", lambda *a, **k: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            repo.run("final-test")
    assert sr.problems(repo.root)
    assert sr.save_runs(repo=repo.root) == 1
    assert sr.problems(repo.root) == []


def test_starts_at_the_same_moment_give_one_run(repo):
    def go(_):
        try:
            return repo.run()[:11]
        except REFUSED:
            return "refused"

    with ThreadPoolExecutor(3) as pool:
        assert sorted(pool.map(go, range(3))) == ["development", "refused", "refused"]


# ------------------------------------------------------------------------------------------------ the verdict


@pytest.mark.parametrize(
    "numbers, verdict",
    [
        ({}, "pass"),
        ({"gain": 0.0}, "fail"),  # "above" is not "at least"
        ({"rate": 0.5}, "pass"),
        ({"rate": 0.49}, "fail"),  # every condition must hold
        ({"cases": 199}, "inconclusive"),
        ({"cases": 199, "gain": -1.0}, "inconclusive"),
        ({"cases": 200}, "pass"),
        ({"why": "prices are missing for nine days"}, "inconclusive"),
    ],
)
def test_the_verdict_follows_from_the_signed_pass_mark(numbers, verdict):
    form = sf.Form.model_validate_json(json.dumps(FORM))
    n = {"gain": 0.01, "rate": 0.6, "cases": 250, "why": None} | numbers
    measures = {GAIN: n["gain"], RATE: n["rate"]}
    assert sr.verdict_of(form, measures, n["cases"], n["why"], reserved=True) == verdict
    plain = sr.verdict_of(form, measures, n["cases"], n["why"], reserved=False)
    expected = {"pass": "development only: conditions met", "fail": "development only: conditions not met"}
    assert plain == expected.get(verdict, verdict)


@pytest.mark.parametrize(
    "rule, value, met",
    [("above", 1.0, False), ("at_least", 1.0, True), ("below", 1.0, False), ("at_most", 1.0, True)],
)
def test_each_rule_at_its_edge(rule, value, met):
    form = sf.Form.model_validate_json(
        json.dumps(FORM | {"pass_mark": [{"measure": GAIN, "rule": rule, "value": value}]})
    )
    assert (sr.verdict_of(form, {GAIN: 1.0}, 200, None, reserved=True) == "pass") is met


@pytest.mark.parametrize(
    "measured",
    [
        sr.Measured({GAIN: 1.0}, 250),  # one is missing
        sr.Measured({GAIN: 1.0, RATE: 1.0, "another number": 1.0}, 250),
        sr.Measured({GAIN: float("nan"), RATE: 1.0}, 250),
        sr.Measured({GAIN: float("inf"), RATE: 1.0}, 250),
        sr.Measured({GAIN: True, RATE: 1.0}, 250),
        sr.Measured({GAIN: "1", RATE: 1.0}, 250),
        sr.Measured({GAIN: 1.0, RATE: 1.0}, -1),
        sr.Measured({GAIN: 1.0, RATE: 1.0}, 250.5),
        sr.Measured({GAIN: 1.0, RATE: 1.0}, 250, " "),
        None,
    ],
)
def test_numbers_that_do_not_fit_the_form_give_no_verdict(measured):
    form = sf.Form.model_validate_json(json.dumps(FORM))
    with pytest.raises(REFUSED):
        sr._checked(form, measured)


def test_numpy_numbers_do_not_waste_the_only_run(repo):
    verdict = repo.run(gain=np.float64(0.01), rate=np.float32(0.75), cases=np.int64(250))
    assert verdict == "development only: conditions met"
    result = repo.entries()[1]
    assert (result["measures"], result["finished_cases"]) == ({GAIN: 0.01, RATE: 0.75}, 250)
    assert sr.problems(repo.root) == []


# ------------------------------------------------------------------------------------------------ reserved and other days


def test_used_days_never_read_pass(repo):
    assert repo.run() == "development only: conditions met"
    started, result = repo.entries()
    assert (started["type"], started["days"], result["verdict"]) == (
        "STARTED",
        "used",
        "development only: conditions met",
    )
    assert sr.problems(repo.root) == []


def test_an_approved_test_on_reserved_days_can_pass_and_closes_its_look(repo):
    assert repo.run("final-test") == "pass"
    looks = [json.loads(x) for x in (repo.root / rd.RECORD).read_text("utf-8").splitlines()]
    assert [e["type"] for e in looks[-3:]] == ["STARTED", "SEEN", "FINISHED"]
    assert repo.entries()[0]["days"] == "reserved"
    assert looks[-1]["result_sha256"] == sr.result_sha256(repo.entries()[1])
    assert sr.problems(repo.root) == []


def test_reserved_days_need_their_own_approval(repo):
    repo.sign(**FINAL | {"test_id": "uninvited"})
    repo.merge()
    with pytest.raises(REFUSED, match="period-a"):
        repo.start("uninvited", must_not_read)
    assert not repo.journal.exists()


@pytest.mark.parametrize("other", [{"result_file": "somewhere/else.json"}, {"rules": "0" * 64}])
def test_an_approval_for_other_rules_or_another_place_is_refused(repo, other):
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD~1")  # as if the first approval was never merged
    (repo.root / rd.RECORD).unlink()
    repo.approve(**other)
    repo.git("add", "--all")
    repo.git("commit", "-q", "--amend", "-m", "c")
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
    with pytest.raises(REFUSED, match=r"result file|rules"):
        repo.start("final-test", must_not_read)
    assert not (repo.root / ".git/reserved-dates/looks.jsonl").exists()
    assert not repo.journal.exists()


@pytest.mark.parametrize("test_id", ["old-days", "final-test"])
def test_a_test_that_uses_the_future_gets_no_verdict(repo, test_id):
    def cheat(form, until):
        prices = made_up_prices(form, until)["prices"].rows
        prices["last"] = prices["day"].max().toordinal()
        return {"prices": Table(prices, known_on="day")}

    with pytest.raises(REFUSED, match="everything after that day is left out"):
        repo.start(test_id, must_not_read, load=cheat)
    assert [e["type"] for e in repo.entries()] == ["STARTED"]
    if test_id == "final-test":
        assert json.loads((repo.root / rd.RECORD).read_text("utf-8").splitlines()[-1])["type"] == "STOPPED"


@pytest.mark.parametrize("first, last", [("2032-02-02", "2032-02-10"), ("2022-01-03", "2022-03-31")])
def test_no_data_is_loaded_from_after_the_last_outcome(repo, first, last):
    """The reserved days of the made-up period start soon after: a test next to them must not load them."""
    repo.sign(test_id="close-by", first_day=first, last_day=last)
    repo.merge()
    asked = []

    def load(form, until):
        asked.append(until)
        return made_up_prices(form, until)

    repo.start("close-by", lambda *_: sr.Measured({GAIN: 1.0, RATE: 1.0}, 250), load=load)
    end = rd.outcome_end(date.fromisoformat(last), 10) if first > "2032" else date(2022, 5, 30)
    assert max(asked) <= end
    assert max(asked) < date(2032, 3, 1)


def _history_from(first):
    def load(form, until):
        days = [d.date() for d in pd.bdate_range(first, until)]
        return {"prices": Table(pd.DataFrame({"day": days, "stock": "AAA", "close": 1.0}), known_on="day")}

    return load


def test_history_may_not_reach_into_reserved_days_of_another_test(repo):
    """A later test that learns from days kept for a final test would use them up without an approval."""
    for test_id in ("after-it", "after-it-too"):
        repo.sign(test_id=test_id, first_day="2032-07-01", last_day="2032-07-09")
    repo.merge()
    with pytest.raises(REFUSED, match="period-a"):
        repo.start("after-it", must_not_read, today=date(2032, 8, 15), load=_history_from(date(2032, 6, 1)))
    assert [e["type"] for e in repo.entries()] == ["STARTED"]
    good = lambda *_: sr.Measured({GAIN: 1.0, RATE: 1.0}, 250)  # noqa: E731
    repo.start("after-it-too", good, today=date(2032, 8, 15), load=_history_from(date(2032, 7, 1)))


def test_a_final_test_that_starts_inside_its_period_may_read_the_days_before_it(repo):
    first, last = date(2032, 4, 1), date(2032, 5, 28)
    repo.sign(test_id="inner-test", first_day=str(first), last_day=str(last))
    rd.propose_approval(
        "inner-test",
        period_id="period-a",
        rules_sha256=sf.read_form("inner-test", repo.root)[1],
        first=first,
        last=last,
        horizon_days=10,
        result_file=RECORD,
        why="second final test",
        owner_words="yes",
        signed_on=SIGNED_ON,
        repo=repo.root,
    )
    repo.merge()
    good = lambda *_: sr.Measured({GAIN: 1.0, RATE: 1.0}, 250)  # noqa: E731
    assert repo.start("inner-test", good, load=_history_from(date(2032, 2, 2))) == "pass"


def test_a_final_test_may_read_the_history_before_its_own_period(repo):
    good = lambda *_: sr.Measured({GAIN: 1.0, RATE: 1.0}, 250)  # noqa: E731
    assert repo.start("final-test", good, load=_history_from(date(2031, 11, 3))) == "pass"


# ------------------------------------------------------------------------------------------------ stored results


def _pass_mark(result):
    result["pass_mark"][0]["value"] = -1.0


def _measure(result):
    result["measures"][GAIN] = 5.0


def _verdict(result):
    result["verdict"] = "pass"


def _cases(result):
    result["finished_cases"] = 9999


def _minimum(result):
    result["minimum_cases"] = 1


def _form(result):
    result["form_sha256"] = "0" * 64


@pytest.mark.parametrize("edit", [_pass_mark, _verdict, _form, _minimum])
def test_an_edited_result_is_noticed_even_with_a_whole_chain(repo, edit):
    repo.run(gain=-0.5)
    entries = repo.entries()
    edit(entries[1])
    repo.rewrite(entries)
    assert sr.problems(repo.root)


@pytest.mark.parametrize("edit", [_measure, _cases])
def test_edited_numbers_are_noticed(repo, edit):
    repo.run("final-test", gain=-0.5)
    entries = repo.entries()
    edit(entries[1])
    entries[1]["verdict"] = "pass"  # the verdict would follow from the edited numbers
    repo.rewrite(entries)
    assert sr.problems(repo.root)


def test_a_result_of_used_days_cannot_be_relabelled_as_final(repo):
    repo.run()
    started, result = repo.entries()
    started["days"], result["verdict"] = "reserved", "pass"
    repo.rewrite([started, result])
    assert sr.problems(repo.root)


@pytest.mark.parametrize("merged", [False, True])
def test_a_second_result_cannot_be_added_below_the_first(repo, merged):
    assert repo.run("final-test", gain=-0.5) == "fail"
    if merged:
        repo.merge()
    result = repo.entries()[1]
    result["measures"][GAIN], result["verdict"] = 5.0, "pass"
    repo.rewrite([*repo.entries(), result])
    assert sr.problems(repo.root)


def test_a_final_result_cannot_be_relabelled_as_development(repo):
    repo.run("final-test", gain=-0.5)
    started, result = repo.entries()
    started["days"], result["measures"][GAIN] = "used", 5.0
    result["verdict"] = "development only: conditions met"
    repo.rewrite([started, result])
    assert sr.problems(repo.root)


def test_a_form_changed_after_the_result_is_noticed(repo):
    repo.run()
    repo.write_form(pass_mark=[{"measure": GAIN, "rule": "above", "value": -1.0}])
    assert sr.problems(repo.root)


def test_a_line_of_main_cannot_be_changed_or_dropped(repo):
    repo.run(gain=-0.5)
    repo.merge()
    entries = repo.entries()
    repo.rewrite(entries[:1])
    assert sr.problems(repo.root), "the pull request must fail before its merge"
    repo.merge()
    with pytest.raises(REFUSED, match="lost or changed"):
        repo.start("final-test", must_not_read)


def test_a_checkout_behind_main_is_refused_before_the_approval_is_used(repo):
    repo.run()
    repo.merge()
    repo.record.unlink()
    with pytest.raises(REFUSED, match="bring main into this branch"):
        repo.start("final-test", must_not_read)
    assert not (repo.root / ".git/reserved-dates/looks.jsonl").exists()
    assert all(e["test_id"] != "final-test" for e in repo.entries(repo.journal))


@pytest.mark.parametrize("where", ["record", "journal"])
def test_a_damaged_file_stops_every_run(repo, where):
    path = getattr(repo, where)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'{"type":"STARTED"')
    with pytest.raises(REFUSED, match="damaged"):
        repo.start("old-days", must_not_read)


def test_a_result_that_could_not_be_copied_is_kept_and_saved_later(repo, monkeypatch):
    append = sr._append

    def broken(path, fields):
        if path == repo.record and fields["type"] == "RESULT":
            raise OSError("disk full")
        append(path, fields)

    monkeypatch.setattr(sr, "_append", broken)
    assert repo.run() == "development only: conditions met"
    assert [e["type"] for e in repo.entries()] == ["STARTED"]
    monkeypatch.setattr(sr, "_append", append)
    assert sr.save_runs(repo=repo.root) == 1
    assert sr.problems(repo.root) == []


# ------------------------------------------------------------------------------------------------ this repository


def test_this_repositorys_own_results_are_in_order():
    assert sr.problems(REPO) == []


@pytest.mark.parametrize("record", [RECORD, rd.RECORD, sf.RECORD])
def test_github_runs_this_file_when_only_a_record_changes(record):
    spec = importlib.util.spec_from_file_location("ci_scope", REPO / ".github/scripts/ci_scope.py")
    ci_scope = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ci_scope)
    assert sr.RECORD == RECORD
    assert "test_signed_run.py" in json.dumps(ci_scope.plan([record], REPO))
