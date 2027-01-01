# ruff: noqa: E501 (long lines in test code)
"""V3-B-04 slice 1: a test's rules are written in a form and signed before the test. No database, no market data.

Each test builds a small git repository of its own; `origin/main` there is a local reference, nothing is fetched.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest

from swing_trade_ml.brain.lanes import h05_protocol
from swing_trade_ml.ml import signed_forms as sf

REPO = Path(__file__).resolve().parents[2]
RECORD = "docs/brain/test-forms/SIGNED-FORMS.jsonl"
DAY = date(2027, 1, 4)

FORM = {
    "form": "form-v1",
    "test_id": "example-10d",
    "question": "Do the best five beat every eligible stock over ten days?",
    "pass_mark": [
        {"measure": "average gain per idea after costs, lower bound", "rule": "above", "value": 0.0}
    ],
    "data": "Daily candles, local database",
    "first_day": "2030-01-01",
    "last_day": "2030-06-28",
    "stocks": "The 52 large stocks of lane_universe_v1",
    "horizon_days": 10,
    "costs": {"slippage_bps": 10.0, "tax_bps_sell": 10.0},
    "comparisons": ["every_stock", "random_five", "nifty50"],
    "minimum_cases": 200,
    "inconclusive_when": "Fewer finished cases than the minimum",
    "one_run": True,
}


class Repo:
    def __init__(self, root: Path):
        self.root = root

    def start(self) -> Repo:
        self.git("init", "-q", "-b", "work")
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "core.autocrlf", "false")
        (self.root / "start.txt").write_text("x", encoding="utf-8")
        self.merge()
        return self

    def git(self, *args: str) -> None:
        subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

    def merge(self) -> None:
        """Commit everything and make it what main holds: in real life, the owner's merge."""
        self.git("add", "--all")
        self.git("commit", "-q", "--allow-empty", "-m", "c")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def form_path(self, test_id: str = "example-10d") -> Path:
        return self.root / "docs/brain/test-forms" / f"{test_id}.json"

    def write(self, test_id: str = "example-10d", **changes) -> Path:
        path = self.form_path(test_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        body = {**FORM, "test_id": test_id, **changes}
        path.write_bytes((json.dumps(body, indent=1) + "\n").encode())
        return path

    def sign(self, test_id: str = "example-10d") -> dict:
        return sf.propose_signature(test_id, owner_words="approve the form", signed_on=DAY, repo=self.root)

    def signed(self, test_id: str = "example-10d") -> Path:
        path = self.write(test_id)
        self.sign(test_id)
        self.merge()
        return path

    def require(self, test_id: str = "example-10d") -> sf.Form:
        return sf.require_signed(test_id, repo=self.root)


@pytest.fixture(scope="module")
def prepared(tmp_path_factory) -> Path:
    """One empty repository, copied for each test: starting git is the slow part."""
    return Repo(tmp_path_factory.mktemp("prepared")).start().root


@pytest.fixture(scope="module")
def prepared_signed(prepared, tmp_path_factory) -> Path:
    """The same with one signed and merged form."""
    root = tmp_path_factory.mktemp("signed") / "repo"
    shutil.copytree(prepared, root)
    Repo(root).signed()
    return root


@pytest.fixture()
def repo(prepared, tmp_path) -> Repo:
    shutil.copytree(prepared, tmp_path / "repo")
    return Repo(tmp_path / "repo")


@pytest.fixture()
def signed_repo(prepared_signed, tmp_path) -> Repo:
    shutil.copytree(prepared_signed, tmp_path / "repo")
    return Repo(tmp_path / "repo")


@pytest.fixture()
def folder(tmp_path) -> Repo:
    """Only files, no git: for the form itself."""
    return Repo(tmp_path)


# --- the form ------------------------------------------------------------------------------------------------------


def test_a_signed_and_merged_form_is_accepted(signed_repo):
    form = signed_repo.require()
    assert form.test_id == "example-10d" and form.pass_mark[0].value == 0.0 and form.horizon_days == 10


@pytest.mark.parametrize("field", sorted(FORM))
def test_a_form_with_a_missing_field_is_refused(folder, field):
    path = folder.write()
    path.write_text(json.dumps({k: v for k, v in FORM.items() if k != field}), encoding="utf-8")
    with pytest.raises(sf.FormRefusedError, match=field):
        sf.read_form("example-10d", folder.root)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("form", "form-v2"),
        ("question", "  "),
        ("question", "TBD"),
        ("stocks", "to be decided"),
        ("inconclusive_when", "TODO later"),
        ("pass_mark", []),
        ("pass_mark", [{"measure": "gain", "rule": "roughly", "value": 1.0}]),
        ("pass_mark", [{"measure": "gain", "rule": "above"}]),
        ("pass_mark", [{"measure": "gain", "rule": "above", "value": "0"}]),
        ("first_day", "soon"),
        ("last_day", "2029-12-31"),
        ("horizon_days", 0),
        ("horizon_days", 16),
        ("horizon_days", "10"),
        ("costs", {}),
        ("costs", {"slippage_bps": -1.0}),
        ("comparisons", []),
        ("comparisons", ["every_stock", "every_stock"]),
        ("comparisons", ["my_favourite"]),
        ("minimum_cases", 0),
        ("one_run", False),
        ("one_run", 1),
        ("question", "\u200b"),
        ("question", "T\u200bBD"),
        ("stocks", "large \u202estocks"),
        ("costs", {"slippage_bps": 10.0, "slippage_bps\u200b": 1.0}),
        ("note", "a field nobody knows"),
    ],
)
def test_a_half_filled_or_wrong_form_is_refused(folder, field, value):
    folder.write(**{field: value})
    with pytest.raises(sf.FormRefusedError, match=field):
        sf.read_form("example-10d", folder.root)


def test_a_field_written_twice_is_refused(folder):
    """Plain JSON keeps the last one, so a reader could approve one pass mark and the program use another."""
    path = folder.write()
    path.write_text(
        path.read_text("utf-8").replace('"minimum_cases": 200', '"minimum_cases": 200,\n "minimum_cases": 5'),
        encoding="utf-8",
    )
    with pytest.raises(sf.FormRefusedError, match="minimum_cases is written twice"):
        sf.read_form("example-10d", folder.root)


@pytest.mark.parametrize("number", ["NaN", "Infinity", "1e999"])
def test_a_pass_mark_that_is_not_a_real_number_is_refused(folder, number):
    path = folder.write()
    path.write_text(path.read_text("utf-8").replace('"value": 0.0', f'"value": {number}'), encoding="utf-8")
    with pytest.raises(sf.FormRefusedError):
        sf.read_form("example-10d", folder.root)


def test_a_form_nested_without_end_is_refused(folder):
    folder.write().write_text("[" * 100_000, encoding="utf-8")
    with pytest.raises(sf.FormRefusedError, match="cannot be read"):
        sf.read_form("example-10d", folder.root)


def test_the_form_names_its_own_file(folder):
    folder.write(test_id="example-10d")
    folder.form_path().rename(folder.form_path("another-test"))
    with pytest.raises(sf.FormRefusedError, match="test_id"):
        sf.read_form("another-test", folder.root)


@pytest.mark.parametrize("test_id", ["../outside", "a/b", "UPPER", "", "x" * 80, "ends\n"])
def test_an_odd_test_id_is_refused(repo, test_id):
    with pytest.raises(sf.FormRefusedError, match="test id"):
        repo.sign(test_id)
    with pytest.raises(sf.FormRefusedError, match="test id"):
        repo.require(test_id)


# --- signing -------------------------------------------------------------------------------------------------------


def test_an_unsigned_form_is_refused(repo):
    repo.write()
    repo.merge()
    with pytest.raises(sf.FormRefusedError, match="not signed"):
        repo.require()


def test_a_signature_counts_only_once_it_is_on_main(repo):
    """The owner's merge is the signature: a session can propose one, never grant it."""
    repo.write()
    repo.sign()
    with pytest.raises(sf.FormRefusedError, match="not signed on main"):
        repo.require()
    repo.git("add", "--all")
    repo.git("commit", "-q", "-m", "on a branch")
    with pytest.raises(sf.FormRefusedError, match="not signed on main"):
        repo.require()
    repo.merge()
    assert repo.require()


def test_one_changed_character_stops_the_run(signed_repo):
    path = signed_repo.form_path()
    path.write_bytes(path.read_bytes().replace(b'"value": 0.0', b'"value": 0.1'))
    with pytest.raises(sf.FormRefusedError, match="changed after it was signed"):
        signed_repo.require()
    signed_repo.merge()  # merging the edit does not help: the signature is for the old text
    with pytest.raises(sf.FormRefusedError, match="changed after it was signed"):
        signed_repo.require()


def test_even_a_blank_changes_the_form(signed_repo):
    path = signed_repo.form_path()
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(sf.FormRefusedError, match="changed after it was signed"):
        signed_repo.require()


def test_line_endings_do_not_matter(signed_repo):
    path = signed_repo.form_path()
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    assert signed_repo.require()


def test_a_test_is_signed_once(signed_repo):
    with pytest.raises(sf.FormRefusedError, match="already signed"):
        signed_repo.sign()
    signed_repo.write(minimum_cases=5)
    with pytest.raises(sf.FormRefusedError, match="new test id"):
        signed_repo.sign()


def test_a_change_is_a_new_form_with_a_new_id(signed_repo):
    signed_repo.write("example-10d-b", minimum_cases=300)
    signed_repo.sign("example-10d-b")
    signed_repo.merge()
    assert signed_repo.require().minimum_cases == 200
    assert signed_repo.require("example-10d-b").minimum_cases == 300


def test_an_incomplete_form_cannot_be_signed(repo):
    repo.write(question="TBD")
    with pytest.raises(sf.FormRefusedError, match="question"):
        repo.sign()
    assert not (repo.root / RECORD).exists()


def test_signing_needs_the_owners_words(repo):
    repo.write()
    with pytest.raises(sf.FormRefusedError, match="words"):
        sf.propose_signature("example-10d", owner_words=" ", signed_on=DAY, repo=repo.root)


# --- the record ----------------------------------------------------------------------------------------------------


def _two(repo: Repo) -> Path:
    repo.signed("second-test")
    return repo.root / RECORD


@pytest.mark.parametrize(
    "damage",
    [
        lambda lines: [lines[0].replace(b"approve", b"APPROVE"), lines[1]],
        lambda lines: [lines[1]],
        lambda lines: [lines[1], lines[0]],
        lambda lines: [lines[0], b"", lines[1]],
        lambda lines: [lines[0], lines[1][:-5]],
    ],
)
def test_a_damaged_record_stops_every_run_and_every_signature(signed_repo, damage):
    path = _two(signed_repo)
    path.write_bytes(b"\n".join(damage(path.read_bytes().splitlines())) + b"\n")
    signed_repo.write("third-test")
    with pytest.raises(sf.FormRefusedError, match="record"):
        signed_repo.sign("third-test")
    signed_repo.merge()
    with pytest.raises(sf.FormRefusedError, match="record"):
        signed_repo.require("second-test")


def test_a_removed_signature_cannot_make_room_for_a_second_one(signed_repo):
    """Dropping the last line leaves a valid chain, so main's history is checked too."""
    path = _two(signed_repo)
    path.write_bytes(path.read_bytes().splitlines(keepends=True)[0])
    signed_repo.write("second-test", minimum_cases=5)
    with pytest.raises(sf.FormRefusedError, match="record"):
        signed_repo.sign("second-test")
    signed_repo.merge()
    for test_id in ("example-10d", "second-test"):
        with pytest.raises(sf.FormRefusedError, match="record"):
            signed_repo.require(test_id)


def _on_a_branch(repo: Repo) -> None:
    repo.git("add", "--all")
    repo.git("commit", "-q", "-m", "on a branch")


def test_a_pull_request_that_loses_a_signature_of_main_is_noticed(signed_repo):
    """Merged, it would stop every test for good: main's history can never be repaired. So the check runs before."""
    repo = signed_repo
    path = repo.root / RECORD
    one = path.read_bytes()
    repo.signed("second-test")
    path.write_bytes(one)  # a conflict resolved by keeping the wrong side
    _on_a_branch(repo)
    assert any("does not hold every signature of main" in p for p in sf.problems(repo.root))
    repo.write("third-test")
    last = one.splitlines()[-1]
    entry = {
        **json.loads(last),
        "seq": 1,
        "prev_sha256": hashlib.sha256(last).hexdigest(),
        "test_id": "third-test",
    }
    entry["form_sha256"] = hashlib.sha256(repo.form_path("third-test").read_bytes()).hexdigest()
    path.write_bytes(one + json.dumps(entry, sort_keys=True, separators=(",", ":")).encode() + b"\n")
    _on_a_branch(repo)
    assert any("does not hold every signature of main" in p for p in sf.problems(repo.root))


def test_a_branch_that_is_only_behind_main_is_fine(signed_repo):
    repo = signed_repo
    repo.signed("second-test")
    repo.git("checkout", "-q", "HEAD~1")
    assert sf.problems(repo.root) == []


@pytest.mark.parametrize("broken", ["show", "ls-tree"])
def test_a_git_failure_is_a_refusal_not_an_empty_record(signed_repo, monkeypatch, broken):
    real = sf._git
    monkeypatch.setattr(sf, "_git", lambda repo, *a: None if a[0] == broken else real(repo, *a))
    with pytest.raises(sf.FormRefusedError, match="history"):
        signed_repo.require()


def test_a_deleted_record_stops_every_run(signed_repo):
    _two(signed_repo).unlink()
    signed_repo.merge()
    with pytest.raises(sf.FormRefusedError, match="record"):
        signed_repo.require()


def test_no_main_to_compare_with_is_a_refusal(signed_repo):
    signed_repo.git("update-ref", "-d", "refs/remotes/origin/main")
    with pytest.raises(sf.FormRefusedError, match="origin/main"):
        signed_repo.require()


def test_a_half_copied_repository_is_a_refusal(signed_repo, tmp_path_factory):
    """A shallow copy does not hold the record's history, so it cannot show that nothing was removed."""
    _two(signed_repo)
    copy = tmp_path_factory.mktemp("shallow") / "copy"
    subprocess.run(
        ["git", "clone", "-q", "--depth", "1", signed_repo.root.as_uri(), str(copy)],
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "-C", str(copy), "update-ref", "refs/remotes/origin/main", "HEAD"], check=True)
    with pytest.raises(sf.FormRefusedError, match="history"):
        sf.require_signed("example-10d", repo=copy)


def test_the_check_of_a_whole_repository_names_each_problem(signed_repo):
    path = _two(signed_repo)
    assert sf.problems(signed_repo.root) == []
    signed_repo.form_path().unlink()
    signed_repo.form_path("second-test").write_text("{}", encoding="utf-8")
    found = sf.problems(signed_repo.root)
    assert len(found) == 2 and "example-10d" in found[0] and "second-test" in found[1]
    path.write_bytes(b"{}\n")
    assert len(sf.problems(signed_repo.root)) == 1 and "record" in sf.problems(signed_repo.root)[0]


# --- this repository -----------------------------------------------------------------------------------------------


def test_every_signature_in_this_repository_is_good():
    """Reads docs/brain/test-forms/SIGNED-FORMS.jsonl, so a pull request that adds a signature runs this file."""
    assert sf.RECORD == RECORD
    assert sf.problems(REPO) == []


_SPECS = "docs/superpowers/specs/"
# The rules signed before this form existed, as they stand on 1 Jan 2027: sha256, line endings ignored. They stay valid
# as they are and need no form. A failure means signed rules were edited: restore the file, do not update the pin.
ALREADY_SIGNED = {
    # Frozen 15 Oct 2026; one line added on 21 Oct records the owner's Amendment 1, after the tag evidence-defs-v1.
    _SPECS
    + "2026-10-15-evidence-and-pilot-plan.md": "dac7f34cfddff030360a46b34243f312e5e355637fd7384ba2d384e2b22e533f",
    _SPECS
    + "2026-10-21-evidence-plan-amendment-1.md": "52002e187593c0c3e40ab4567a300ce8cad06a821ea3eba44618543f53833447",
    _SPECS
    + "2026-11-02-evidence-plan-amendment-2.md": "2596a86c92b9036d9714bb1aa4b188576d067c3d7f4c82ade65f12c56a8e677c",
    _SPECS
    + "2026-10-22-phase-b-settings.md": "8fdfa3a202a15d45e421366b5e766d473fe11662f5164f75175bdc49c810c922",
    _SPECS
    + "2026-10-12-walk-forward-protocol.md": "63c71d054a27390b9dbb03123d48c4f9102f8c1de51a661314dd24de90e6e70e",
    # Signed 24 Oct 2026; its decision D6 was signed on 25 Oct, after the tag fd-protocol-v1.
    _SPECS
    + "2026-10-24-five-day-protocol.md": "76df5dd8c3d2e2dd92f7bf83dcc2f20a499364ebb328392b82d2d5eae457fc7a",
    _SPECS
    + "2026-10-26-td-protocol-v1-PROPOSAL.md": "c200a90d4ed6e54b485d0dfd35c0eb83c3b4312742a579d59eaf032d92509471",
    _SPECS
    + "2026-10-30-h05-protocol-v1-DRAFT.md": "66fd62f17538f1a924a67710800564fb6e68233d76c0bd3d3330f39868f49742",
    _SPECS
    + "2026-11-05-phase-b-completion-protocol-FINAL-DRAFT.md": "07834367676b30c3d20fde51aca7fd4bbbe70b5e2d98931220870f384e4fa36b",
    _SPECS
    + "phase-b-signature-package-v2.md": "a29acf081e48252cff6dd88a54bbd312e066c17891c0316e559f43b51914af11",
    _SPECS
    + "2026-11-14-5d-paper-trial-protocol-v1.md": "c5cfbaf1c137311c31559a9da7b7cda52004c83f4badc4f8b64e4e0f965f934f",
    "docs/brain/evidence/sl_v1/EVIDENCE_PLAN_AMENDMENT_SIGNED.md": "24c88f41541271156bd7c3e8f4df2d7719ee4615e108896c7a751a8ce00b83e6",
    "docs/model-audit/2026-11-25-219-preregistration.md": "3a2c019446f44840f71739346f9c4a306f01bb058cf5e83a64218a419e2e3d3d",
    "docs/model-audit/2026-11-25-219-fingerprints.json": "a31fe75b5559c070ed75a1de3f1957dcc7966082941bf046825efb71422172fd",
    "docs/model-audit/2026-12-03-d1a-preregistration.md": "7866af43f76897df65277c4bb319a9f333e7e63eefbafcdca0d0ee85c85ce763",
    "docs/model-audit/2026-12-03-d1a-fingerprints.json": "ba29c5c257fac169ac7c66282d9e034f13b796b7b87fb349f8695e353079cc2a",
}


@pytest.mark.parametrize("rel", list(ALREADY_SIGNED))
def test_rules_signed_earlier_are_unchanged(rel):
    assert (
        hashlib.sha256((REPO / rel).read_bytes().replace(b"\r\n", b"\n")).hexdigest() == ALREADY_SIGNED[rel]
    )


def test_the_rules_of_the_running_5_day_evaluation_are_unchanged():
    assert h05_protocol.protocol_hash() == "6f541008eaa6febca502688f39d3e832e5e12d8bbbc70eec15a4b5e6756d4e12"
