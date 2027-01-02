# ruff: noqa: E501 (long lines in test code)
"""V3-B-02 slice 2: a test on reserved dates needs the owner's merged approval and may look once.

Every date, rule and reservation here is made up (the year 2032). Each test has a small git repository of its own;
`origin/main` there is a local reference and nothing is fetched. No database, no market data.
The real record would be docs/brain/reserved-dates/RESERVED-DATES.jsonl.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import pytest

from swing_trade_ml.core import market_session
from swing_trade_ml.ml import reserved_dates as rd
from swing_trade_ml.ml import used_dates

REPO = Path(__file__).resolve().parents[2]
RECORD = "docs/brain/reserved-dates/RESERVED-DATES.jsonl"
SIGNED_ON = date(2031, 12, 1)
FIRST, LAST = date(2032, 3, 1), date(2032, 6, 30)
DECIDED_FIRST, DECIDED_LAST = date(2032, 3, 1), date(2032, 5, 28)
AFTER = date(2032, 7, 15)
RULES, OTHER_RULES, RESULT = "a" * 64, "b" * 64, "c" * 64
REFUSED = rd.ReservedRefusedError


@pytest.fixture(autouse=True)
def _made_up_calendar(monkeypatch):
    monkeypatch.setitem(market_session.NSE_HOLIDAYS, 2032, {date(2032, 6, 10)})


class Repo:
    def __init__(self, root: Path):
        self.root = root

    def git(self, *args: str, on: str = "2031-12-02T12:00:00+05:30") -> str:
        env = {**os.environ, "GIT_AUTHOR_DATE": on, "GIT_COMMITTER_DATE": on}
        done = subprocess.run(
            ["git", "-C", str(self.root), *args], check=True, capture_output=True, env=env, text=True
        )
        return done.stdout.strip()

    def start(self) -> Repo:
        self.git("init", "-q", "-b", "work", "--template=")
        for key, value in (
            ("user.name", "t"),
            ("user.email", "t@example.invalid"),
            ("core.autocrlf", "false"),
        ):
            self.git("config", key, value)
        (self.root / "start.txt").write_text("x", encoding="utf-8")
        self.merge()
        return self

    def commit(self, on: str = "2031-12-02T12:00:00+05:30") -> None:
        self.git("add", "--all")
        self.git("commit", "-q", "--allow-empty", "-m", "c", on=on)

    def merge(self, on: str = "2031-12-02T12:00:00+05:30") -> None:
        """Commit everything and make it what main holds: in real life, the owner's merge."""
        self.commit(on)
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    @property
    def record(self) -> Path:
        return self.root / RECORD

    @property
    def journal(self) -> Path:
        return self.root / ".git" / "reserved-dates" / "looks.jsonl"

    def entries(self) -> list[dict]:
        return [json.loads(x) for x in self.record.read_text(encoding="utf-8").splitlines()]

    def reserve(self, period_id="period-a", first=FIRST, last=LAST, **kw) -> dict:
        kw = {
            "why": "final test",
            "owner_words": "reserve these made-up days",
            "signed_on": SIGNED_ON,
        } | kw
        return rd.propose_reservation(period_id, first, last, repo=self.root, **kw)

    def approve(self, test_id="test-one", **kw) -> dict:
        kw = {
            "period_id": "period-a",
            "rules_sha256": RULES,
            "first": DECIDED_FIRST,
            "last": DECIDED_LAST,
            "horizon_days": 10,
            "result_file": f"results/{test_id}.json",
            "why": "the one final test",
            "owner_words": "approve this made-up test",
            "signed_on": SIGNED_ON,
        } | kw
        return rd.propose_approval(test_id, repo=self.root, **kw)

    def look(self, test_id="test-one", **kw) -> None:
        kw = {
            "rules_sha256": RULES,
            "first": DECIDED_FIRST,
            "last": DECIDED_LAST,
            "horizon_days": 10,
            "today": AFTER,
        } | kw
        rd.start_look(test_id, repo=self.root, **kw)

    def guard(self, first, last, horizon_days=0) -> None:
        rd.require_not_reserved(first, last, horizon_days=horizon_days, repo=self.root)


@pytest.fixture(scope="module")
def prepared(tmp_path_factory) -> Path:
    return Repo(tmp_path_factory.mktemp("prepared")).start().root


@pytest.fixture(scope="module")
def prepared_approved(prepared, tmp_path_factory) -> Path:
    """One reserved period and one approved test, both merged."""
    root = tmp_path_factory.mktemp("approved") / "repo"
    shutil.copytree(prepared, root)
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(market_session.NSE_HOLIDAYS, 2032, {date(2032, 6, 10)})
        repo = Repo(root)
        repo.reserve()
        repo.approve()
        repo.merge()
    return root


@pytest.fixture()
def empty(prepared, tmp_path) -> Repo:
    shutil.copytree(prepared, tmp_path / "repo")
    return Repo(tmp_path / "repo")


@pytest.fixture()
def repo(prepared_approved, tmp_path) -> Repo:
    shutil.copytree(prepared_approved, tmp_path / "repo")
    return Repo(tmp_path / "repo")


# ------------------------------------------------------------------------------------------------ the one look


def test_the_approved_test_may_start(repo):
    repo.look()
    assert repo.entries()[-1]["type"] == "STARTED"


def test_started_is_written_before_the_program_gets_control_back_so_a_crash_is_a_look(repo):
    repo.look()  # ... and the program dies here
    before = repo.journal.read_bytes()
    with pytest.raises(REFUSED, match="already"):
        repo.look()
    assert repo.journal.read_bytes() == before, "a refused look must leave no line behind"


def test_a_full_run_is_recorded_in_order(repo):
    repo.look()
    rd.mark_seen("test-one", repo=repo.root)
    rd.mark_finished("test-one", RESULT, repo=repo.root)
    assert [e["type"] for e in repo.entries()] == ["RESERVED", "APPROVED", "STARTED", "SEEN", "FINISHED"]
    assert repo.entries()[-1]["result_sha256"] == RESULT
    with pytest.raises(REFUSED, match="already"):
        repo.look()


def test_a_stopped_test_stays_used(repo):
    repo.look()
    rd.mark_stopped("test-one", "the computer stopped", repo=repo.root)
    with pytest.raises(REFUSED, match="already"):
        repo.look()


@pytest.mark.parametrize("first_step", ["finished", "seen twice", "seen before start", "after the end"])
def test_steps_out_of_order_are_refused(repo, first_step):
    def seen():
        rd.mark_seen("test-one", repo=repo.root)

    def finished():
        rd.mark_finished("test-one", RESULT, repo=repo.root)

    if first_step == "seen before start":
        step = seen
    else:
        repo.look()
        step = finished
        if first_step != "finished":
            seen()
            step = seen
        if first_step == "after the end":
            finished()
    with pytest.raises(REFUSED):
        step()


def test_finished_needs_the_fingerprint_of_the_result(repo):
    repo.look()
    rd.mark_seen("test-one", repo=repo.root)
    with pytest.raises(REFUSED, match="fingerprint"):
        rd.mark_finished("test-one", "done", repo=repo.root)


@pytest.mark.parametrize(
    "change",
    [
        {"rules_sha256": OTHER_RULES},
        {"first": date(2032, 3, 2)},
        {"last": date(2032, 5, 31)},
        {"last": date(2032, 5, 27)},
        {"horizon_days": 5},
    ],
)
def test_anything_other_than_what_was_approved_is_refused(repo, change):
    with pytest.raises(REFUSED, match="approved"):
        repo.look(**change)
    assert not repo.journal.exists(), "a refusal must not use up the look"
    repo.look()


def test_another_test_is_refused(repo):
    with pytest.raises(REFUSED, match="not approved"):
        repo.look("test-two")


def test_an_approval_that_is_not_on_main_is_refused(empty):
    empty.reserve()
    empty.merge()
    empty.approve()
    with pytest.raises(REFUSED, match="not approved on main"):
        empty.look()
    empty.commit()  # committed on the branch is still not merged
    with pytest.raises(REFUSED, match="not approved on main"):
        empty.look()
    empty.merge()
    empty.look()


def test_a_look_waits_until_every_outcome_is_known(repo):
    end = rd.outcome_end(DECIDED_LAST, 10)
    with pytest.raises(REFUSED, match="not finished"):
        repo.look(today=end)
    repo.look(today=date(2032, 6, 30))


def test_two_starts_at_the_same_moment_give_one_look(repo):
    def go(_):
        try:
            repo.look()
            return "started"
        except REFUSED:
            return "refused"

    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(go, range(4))) == ["refused"] * 3 + ["started"]


# ------------------------------------------------------------------------------------------------ several tests, one period


def test_tests_approved_before_the_first_look_may_each_look_once(empty):
    empty.reserve()
    empty.approve()
    empty.approve("test-two", horizon_days=5)
    empty.merge()
    empty.look()
    empty.look("test-two", horizon_days=5)
    with pytest.raises(REFUSED, match="already"):
        empty.look("test-two", horizon_days=5)


def test_a_test_approved_after_the_first_look_is_refused(repo):
    repo.look()
    with pytest.raises(REFUSED, match="already been looked at"):
        repo.approve("test-two")


def test_an_approval_merged_after_the_first_look_is_refused_at_the_start(repo):
    merged = repo.record.read_bytes()
    repo.approve("test-two")  # on a branch while nobody has looked; merged only after the look below
    branch = repo.record.read_bytes()
    repo.record.write_bytes(merged)
    repo.look()
    repo.record.write_bytes(branch)
    repo.merge()
    with pytest.raises(REFUSED, match="already been looked at"):
        repo.look("test-two")


# ------------------------------------------------------------------------------------------------ two checkouts


def test_a_look_in_one_checkout_counts_in_the_other(repo, tmp_path):
    repo.git("worktree", "add", "-q", "-b", "second", str(tmp_path / "second"))
    second = Repo(tmp_path / "second")
    second.look()
    with pytest.raises(REFUSED, match="already"):
        repo.look()


def test_looks_can_be_saved_into_another_checkouts_record_and_only_once(repo, tmp_path):
    repo.git("worktree", "add", "-q", "-b", "second", str(tmp_path / "second"))
    Repo(tmp_path / "second").look()
    assert rd.save_looks(repo=repo.root) == 1
    assert rd.save_looks(repo=repo.root) == 0
    assert repo.entries()[-1]["type"] == "STARTED"
    assert rd.problems(repo.root) == []


def test_a_look_saved_on_main_counts_where_the_journal_is_gone(repo):
    repo.look()
    repo.merge()
    repo.journal.unlink()
    with pytest.raises(REFUSED, match="already"):
        repo.look()


def test_a_look_in_the_working_record_counts_where_the_journal_is_gone(repo):
    repo.look()
    repo.journal.unlink()
    with pytest.raises(REFUSED, match="already"):
        repo.look()
    assert not repo.journal.exists(), "a refused look must leave no line behind"


def test_main_moving_on_during_a_run_does_not_stop_the_run(repo):
    merged = repo.record.read_bytes()
    repo.look()
    with_look = repo.record.read_bytes()
    repo.record.write_bytes(merged)
    other = rd._parsed(rd.merged_record.local_lines(repo.record))[0]
    later = {"period_id": "period-b", "first_day": "2032-09-01", "last_day": "2032-10-29"}
    rd._append(repo.record, other | later)
    repo.merge()
    repo.record.write_bytes(with_look)  # this checkout still has the older record, plus its own look
    rd.mark_seen("test-one", repo=repo.root)
    rd.mark_finished("test-one", RESULT, repo=repo.root)
    assert len(repo.journal.read_text(encoding="utf-8").splitlines()) == 3
    repo.guard(date(2032, 7, 1), date(2032, 8, 2))
    repo.git("checkout", "-q", "-f", "HEAD")  # main's version of the record, as after a merge conflict
    assert rd.save_looks(repo=repo.root) == 3


def test_the_same_test_started_on_two_computers_does_not_lock_this_one(repo):
    repo.look()
    here = repo.record.read_text(encoding="utf-8").splitlines()
    elsewhere = json.loads(here[-1]) | {"at": "2032-07-16T09:00:00Z"}
    repo.record.write_bytes(("\n".join([*here[:-1], rd.chain._canon(elsewhere)]) + "\n").encode())
    repo.merge()
    rd.mark_seen("test-one", repo=repo.root)
    repo.guard(date(2032, 7, 1), date(2032, 8, 2))
    with pytest.raises(REFUSED, match="already"):
        repo.look()


@pytest.mark.parametrize("look_known_from", ["the journal", "the record here"])
def test_a_test_given_up_elsewhere_after_it_started_here_still_looked(repo, look_known_from):
    merged = repo.record.read_bytes()
    repo.look()
    with_look, journal = repo.record.read_bytes(), repo.journal.read_bytes()
    repo.record.write_bytes(merged)
    repo.journal.unlink()
    rd.mark_stopped("test-one", "given up in a clone that does not know of the start", repo=repo.root)
    repo.merge()
    repo.journal.unlink()
    if look_known_from == "the journal":
        repo.journal.write_bytes(journal)
    else:
        repo.record.write_bytes(with_look)
    with pytest.raises(REFUSED, match="already"):
        repo.look()
    if look_known_from == "the journal":  # the other checkout is behind main and may write nothing at all
        with pytest.raises(REFUSED, match="already been looked at"):
            repo.approve("test-two")
        assert rd.save_looks(repo=repo.root) == 1
        assert rd.save_looks(repo=repo.root) == 0
        assert rd.problems(repo.root) == []
        repo.merge()
        repo.journal.unlink()
    with pytest.raises(REFUSED, match="already been looked at"):
        rd.propose_release("period-a", why="w", owner_words="o", signed_on=SIGNED_ON, repo=repo.root)


def test_a_copy_without_full_history_is_refused(repo):
    (repo.root / ".git" / "shallow").write_text(repo.git("rev-parse", "HEAD") + "\n", encoding="utf-8")
    with pytest.raises(REFUSED, match="full history"):
        repo.look()


def test_lines_rewritten_on_a_branch_before_its_merge_do_not_count_as_lost(empty):
    empty.git("checkout", "-q", "-b", "side")
    empty.reserve(why="first wording")
    empty.commit()
    empty.record.unlink()
    empty.reserve(why="second wording")
    empty.commit()
    empty.git("checkout", "-q", "work")
    empty.git("merge", "-q", "--no-ff", "-m", "the owner's merge", "side")
    empty.git("update-ref", "refs/remotes/origin/main", "HEAD")
    empty.guard(date(2032, 1, 5), date(2032, 1, 9))


def test_outcomes_are_counted_again_at_the_start(repo, monkeypatch):
    june = {date(2032, 6, d) for d in range(1, 31)}
    monkeypatch.setitem(market_session.NSE_HOLIDAYS, 2032, june)
    with pytest.raises(REFUSED, match="past the end"):
        repo.look()


def test_a_run_can_go_on_from_the_record_when_the_journal_is_lost_halfway(repo):
    repo.look()
    repo.journal.unlink()
    rd.mark_seen("test-one", repo=repo.root)
    rd.mark_finished("test-one", RESULT, repo=repo.root)
    assert [e["type"] for e in repo.entries()][-3:] == ["STARTED", "SEEN", "FINISHED"]


def test_a_look_that_could_not_be_saved_still_counts_and_can_be_saved_later(repo, monkeypatch):
    append = rd._append

    def broken(path, fields):
        if path == repo.record:
            raise OSError("disk full")
        append(path, fields)

    monkeypatch.setattr(rd, "_append", broken)
    with pytest.raises(REFUSED, match="save_looks"):
        repo.look()
    monkeypatch.setattr(rd, "_append", append)
    with pytest.raises(REFUSED, match="already"):
        repo.look()
    assert rd.save_looks(repo=repo.root) == 1


# ------------------------------------------------------------------------------------------------ a damaged record


def _edit(lines):
    lines[0] = lines[0].replace("final test", "final tesT")


def _drop_first(lines):
    del lines[0]


def _swap(lines):
    lines[0], lines[1] = lines[1], lines[0]


@pytest.mark.parametrize("damage", [_edit, _drop_first, _swap])
@pytest.mark.parametrize("merged", [True, False])
def test_an_edited_shortened_or_reordered_record_stops_everything(repo, damage, merged):
    lines = repo.record.read_text(encoding="utf-8").splitlines()
    damage(lines)
    repo.record.write_bytes(("\n".join(lines) + "\n").encode())
    if merged:
        repo.merge()
    with pytest.raises(REFUSED):
        repo.look()
    with pytest.raises(REFUSED):
        repo.guard(date(2020, 1, 1), date(2020, 2, 1))
    assert rd.problems(repo.root)


def test_a_last_line_lost_on_main_is_noticed(repo):
    repo.look()
    repo.merge()
    repo.journal.unlink()
    lines = repo.record.read_text(encoding="utf-8").splitlines()
    repo.record.write_bytes(("\n".join(lines[:-1]) + "\n").encode())
    assert rd.problems(repo.root), "the pull request must fail before it is merged"
    repo.merge()
    with pytest.raises(REFUSED, match="lost or changed"):
        repo.look()


def test_a_removed_record_is_not_an_empty_one(repo):
    repo.record.unlink()
    repo.merge()
    with pytest.raises(REFUSED, match="lost or changed"):
        repo.guard(date(2020, 1, 1), date(2020, 2, 1))


@pytest.mark.parametrize("raw", [b"{", b"not json\n", b"\xff\n", b"\n"])
def test_a_damaged_journal_stops_everything(repo, raw):
    repo.journal.parent.mkdir(parents=True, exist_ok=True)
    repo.journal.write_bytes(raw)
    with pytest.raises(REFUSED):
        repo.look()
    with pytest.raises(REFUSED):
        repo.guard(date(2020, 1, 1), date(2020, 2, 1))


def test_an_unknown_or_extra_field_is_damage(empty):
    empty.reserve()
    entry = empty.entries()[0]
    empty.record.write_bytes((rd.chain._canon({**entry, "note": "x"}) + "\n").encode())
    assert rd.problems(empty.root)


def test_no_origin_main_is_a_refusal(repo):
    repo.git("update-ref", "-d", "refs/remotes/origin/main")
    with pytest.raises(REFUSED, match="origin/main"):
        repo.look()
    with pytest.raises(REFUSED, match="origin/main"):
        repo.guard(date(2020, 1, 1), date(2020, 2, 1))


def test_outside_a_git_checkout_everything_is_refused(tmp_path):
    with pytest.raises(REFUSED):
        rd.require_not_reserved(date(2020, 1, 1), date(2020, 2, 1), horizon_days=5, repo=tmp_path)


# ------------------------------------------------------------------------------------------------ reserving


@pytest.mark.parametrize(
    "first, last",
    [
        (date(2026, 9, 1), date(2032, 6, 30)),  # holds used days
        (date(2031, 12, 1), LAST),  # starts on the day it is signed
        (date(2031, 11, 1), LAST),  # starts in the past
        (LAST, FIRST),
    ],
)
def test_only_unused_future_days_can_be_reserved(empty, first, last):
    with pytest.raises(REFUSED):
        empty.reserve(first=first, last=last)
    assert not empty.record.exists()


def test_a_reservation_merged_too_late_cannot_be_used(empty):
    empty.reserve()
    empty.approve()
    empty.merge(on="2032-02-29T18:30:00+00:00")  # midnight in India: already 1 March, the first reserved day
    with pytest.raises(REFUSED, match="merged"):
        empty.look()
    with pytest.raises(REFUSED, match="reserved"):  # it still protects the days
        empty.guard(FIRST, FIRST)


def test_a_reservation_merged_the_evening_before_is_in_time(empty):
    empty.reserve()
    empty.approve()
    empty.merge(on="2032-02-29T18:29:59+00:00")
    empty.look()


def test_days_somebody_else_looked_at_meanwhile_cannot_be_used(repo, monkeypatch):
    day = date(2032, 4, 1)
    look = used_dates.Entry("local", "2032-04-01", "0" * 64, ((day, day),), "made up")
    monkeypatch.setattr(used_dates, "ENTRIES", (*used_dates.ENTRIES, look))
    with pytest.raises(REFUSED, match="2032-04-01"):
        repo.look()


@pytest.mark.parametrize("first, last", [(LAST, date(2032, 8, 1)), (date(2032, 2, 2), FIRST)])
def test_two_reserved_periods_never_share_a_day(repo, first, last):
    with pytest.raises(REFUSED, match="period-a"):
        repo.reserve("period-b", first, last)


@pytest.mark.parametrize("call", ["reserve", "approve"])
def test_an_id_is_used_once(repo, call):
    with pytest.raises(REFUSED, match="already"):
        getattr(repo, call)()


@pytest.mark.parametrize("call", ["reserve", "approve"])
@pytest.mark.parametrize("field", ["why", "owner_words"])
def test_why_and_the_owners_words_are_needed(empty, call, field):
    if call == "approve":
        empty.reserve()
    with pytest.raises(REFUSED, match="missing"):
        getattr(empty, call)(**{field: "  "})


@pytest.mark.parametrize(
    "change",
    [
        {"period_id": "period-b"},
        {"first": date(2032, 2, 27)},
        {"last": date(2032, 6, 25)},  # the decisions fit, their outcomes do not
        {"first": DECIDED_LAST, "last": DECIDED_FIRST},
        {"horizon_days": 0},
        {"horizon_days": 16},
        {"rules_sha256": "abc"},
        {"result_file": ""},
    ],
)
def test_an_approval_must_fit_its_period(empty, change):
    empty.reserve()
    with pytest.raises(REFUSED):
        empty.approve(**change)


@pytest.mark.parametrize("bad", ["", "A", "a b", "../x", "x" * 61])
def test_ids_are_plain(empty, bad):
    with pytest.raises(REFUSED):
        empty.reserve(bad)


def test_a_branch_behind_main_must_be_updated_first(repo):
    repo.git("checkout", "-q", "-b", "old", "HEAD~1")
    with pytest.raises(REFUSED, match="bring main"):
        repo.reserve("period-b", date(2032, 9, 1), date(2032, 10, 1))
    with pytest.raises(REFUSED, match="bring main"):
        repo.look()
    assert not repo.journal.exists(), "a refusal must not use up the look"


# ------------------------------------------------------------------------------------------------ other programs


@pytest.mark.parametrize(
    "first, last, horizon, refused",
    [
        (date(2032, 1, 5), date(2032, 2, 27), 0, False),  # ends the trading day before
        (date(2032, 1, 5), date(2032, 2, 27), 5, True),  # decisions before, outcomes inside
        (date(2032, 1, 5), date(2032, 2, 13), 10, True),  # the spare day lands on the first reserved day
        (date(2032, 1, 5), date(2032, 2, 12), 10, False),
        (date(2032, 1, 5), FIRST, 0, True),
        (LAST, date(2032, 9, 1), 5, True),
        (date(2032, 7, 1), date(2032, 9, 1), 5, False),
        (date(2032, 1, 5), date(2032, 9, 1), 0, True),
        (date(2032, 4, 1), date(2032, 4, 1), 0, True),
    ],
)
def test_a_program_may_not_touch_a_reserved_day(repo, first, last, horizon, refused):
    if refused:
        with pytest.raises(REFUSED, match="period-a"):
            repo.guard(first, last, horizon)
    else:
        repo.guard(first, last, horizon)


def test_with_nothing_reserved_every_program_runs(empty):
    empty.guard(date(2020, 1, 1), date(2040, 1, 1), 15)


def test_a_reservation_still_on_a_branch_already_protects_the_days_there(empty):
    empty.reserve()
    with pytest.raises(REFUSED, match="period-a"):
        empty.guard(FIRST, FIRST)


def test_a_period_that_ends_before_it_starts_is_refused(empty):
    with pytest.raises(REFUSED):
        empty.guard(LAST, FIRST)


def test_days_stay_protected_until_every_approved_test_has_ended(empty):
    empty.reserve()
    empty.approve()
    empty.approve("test-two")
    empty.merge()
    empty.look()
    rd.mark_seen("test-one", repo=empty.root)
    rd.mark_finished("test-one", RESULT, repo=empty.root)
    with pytest.raises(REFUSED, match="period-a"):
        empty.guard(FIRST, FIRST)
    rd.mark_stopped("test-two", "the owner gave it up", repo=empty.root)  # approved, never started
    empty.guard(FIRST, FIRST)
    with pytest.raises(REFUSED, match="already"):
        empty.look("test-two")


def test_giving_up_the_only_test_does_not_open_the_days(repo):
    rd.mark_stopped("test-one", "given up", repo=repo.root)
    with pytest.raises(REFUSED, match="period-a"):
        repo.guard(FIRST, FIRST)


@pytest.fixture()
def given_up(repo) -> Repo:
    """A reservation made by mistake, released by the owner."""
    rd.propose_release("period-a", why="wrong", owner_words="release it", signed_on=SIGNED_ON, repo=repo.root)
    return repo


def test_a_release_opens_the_days_once_it_is_merged(given_up):
    with pytest.raises(REFUSED, match="period-a"):
        given_up.guard(FIRST, FIRST)
    given_up.merge()
    given_up.guard(FIRST, FIRST)
    with pytest.raises(REFUSED, match="released"):
        given_up.look()
    with pytest.raises(REFUSED, match="released"):
        given_up.approve("test-two")
    given_up.reserve("period-b", FIRST, LAST)  # the same days may be reserved again under a new name
    with pytest.raises(REFUSED, match="already"):
        given_up.reserve("period-a", date(2032, 9, 1), date(2032, 10, 1))


def test_days_somebody_looked_at_cannot_be_released(repo):
    saved = repo.record.read_bytes()
    repo.look()
    for only_in_the_journal in (False, True):
        if only_in_the_journal:
            repo.record.write_bytes(saved)
        with pytest.raises(REFUSED, match="looked at"):
            rd.propose_release("period-a", why="w", owner_words="o", signed_on=SIGNED_ON, repo=repo.root)


@pytest.mark.parametrize(
    "change", [{"why": ""}, {"owner_words": " "}, {"period_id": "period-b"}], ids=["why", "words", "period"]
)
def test_a_release_needs_a_period_a_reason_and_the_owners_words(repo, change):
    kw = {"why": "w", "owner_words": "o"} | change
    with pytest.raises(REFUSED):
        rd.propose_release(kw.pop("period_id", "period-a"), signed_on=SIGNED_ON, repo=repo.root, **kw)


def test_old_days_need_no_holiday_list(repo):
    repo.guard(date(2023, 1, 2), date(2024, 1, 31), 15)


# ------------------------------------------------------------------------------------------------ outcome days


def test_outcome_days_count_trading_days_and_one_spare():
    assert rd.outcome_end(date(2032, 5, 28), 5) == date(
        2032, 6, 7
    )  # Friday: five days to 4 June, then Monday
    assert rd.outcome_end(date(2032, 6, 4), 5) == date(
        2032, 6, 15
    )  # the made-up holiday of 10 June is skipped


def test_a_year_without_a_holiday_list_is_refused(repo, monkeypatch):
    with pytest.raises(REFUSED, match="2033"):
        rd.outcome_end(date(2032, 12, 30), 5)
    monkeypatch.delitem(market_session.NSE_HOLIDAYS, 2032)
    with pytest.raises(REFUSED, match="2032"):
        repo.guard(date(2032, 1, 5), date(2032, 2, 13), 10)


# ------------------------------------------------------------------------------------------------ this repository


def test_this_repositorys_own_record_is_in_order():
    assert rd.problems(REPO) == []


def test_it_stays_apart_from_the_sector_registry():
    """`holdout_registry.py` and its record belong to SX5 and SX10. This record never stands in for it."""
    assert rd.RECORD == RECORD
    assert "HOLDOUT-REGISTRY" not in Path(rd.__file__).read_text(encoding="utf-8")
