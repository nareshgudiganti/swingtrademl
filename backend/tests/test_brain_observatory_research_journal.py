# ruff: noqa: E501 (plain-English test text)
"""V2-M05-T02 (TM-067): the research journal and its limitations.

Records are reviewed entries kept in code (`services/research_journal_entries.py`); the app only reads them. Every
entry names its sources and quotes them. A bad entry is shown as invalid, never dropped. Fictional entries in a
temporary folder, plus checks of the real entries against the real repository files.
"""

from __future__ import annotations

import ast
import copy
import inspect
import json
from pathlib import Path

import pytest

from swing_trade_ml.core.config import REPO_ROOT
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.session import PlanSettings, User
from swing_trade_ml.services import research_journal as rj
from swing_trade_ml.services import research_journal_entries as rje
from swing_trade_ml.services import trial_seal

OWNER = {"X-API-Key": "test-api-key"}
URL = "/api/v1/brain/observatory/research-journal"
SRC = "docs/brain/FAKE.md"
QUOTE = "The **made-up** test lost 7 of 9 rounds on `fictional` data."


@pytest.fixture(autouse=True)
def _seal_as_in_production(monkeypatch):
    """conftest turns the blind trial's seal on for every test; production has it off. The seal tests turn it on."""
    monkeypatch.setattr(trial_seal, "SEALED", False)


def _tree(root: Path, body: str = f"# Fake\n\n{QUOTE}\n") -> Path:
    (root / "docs" / "brain").mkdir(parents=True, exist_ok=True)
    (root / SRC).write_text(body, encoding="utf-8")
    return root


def _entry(**over) -> dict:
    e = {
        "id": "RJ-901",
        "date": "2026-01-05",
        "kind": "observation",
        "text": "A made-up test lost 7 of 9 rounds.",
        "data": "Fictional prices",
        "data_type": "historical",
        "period_from": "2024-01-01",
        "period_to": "2024-06-30",
        "validity": "as_recorded",
        "validity_note": "",
        "sources": [{"path": SRC, "quote": "The made-up test lost 7 of 9 rounds on fictional data."}],
    }
    e.update(over)
    return e


def _one(tmp_path, **over) -> dict:
    return rj.build_journal(_tree(tmp_path), [_entry(**over)])["entries"][0]


# ---------------------------------------------------------------------------------------- validation


def test_a_complete_entry_is_valid_and_keeps_its_stored_words(tmp_path):
    got = _one(tmp_path)
    assert got["valid"] is True and got["problems"] == [] and got["withheld"] is False
    assert got["id"] == "RJ-901" and got["text"] == "A made-up test lost 7 of 9 rounds."
    assert got["period_from"] == "2024-01-01" and got["data_type"] == "historical"


@pytest.mark.parametrize(
    "over,word",
    [
        ({"id": ""}, "id"),
        ({"id": "note one"}, "id"),
        ({"date": "yesterday"}, "date"),
        ({"date": None}, "date"),
        ({"kind": "recommendation"}, "kind"),
        ({"text": "   "}, "text"),
        ({"data": ""}, "data"),
        ({"data_type": "live"}, "historical or synthetic"),
        ({"period_from": None}, "period"),
        ({"period_from": "2024-07-01"}, "period"),
        ({"data_type": "synthetic"}, "period"),
        ({"validity": "proven"}, "validity"),
        ({"validity": "withdrawn"}, "validity note"),
        ({"sources": []}, "source"),
        ({"sources": None}, "source"),
        ({"sources": [{"path": SRC}]}, "quote"),
        ({"sources": [{"path": SRC, "quote": "made-up"}]}, "quote"),
        (
            {"sources": [{"path": "docs/brain/NOPE.md", "quote": "The made-up test lost 7 of 9 rounds."}]},
            "not found",
        ),
        (
            {"sources": [{"path": "docs/brain/../brain/FAKE.md", "quote": "The made-up test lost 7 of 9"}]},
            "approved",
        ),
        ({"sources": [{"path": "backend/secret.md", "quote": "The made-up test lost 7 of 9"}]}, "approved"),
        (
            {"sources": [{"path": "docs/brain/evidence/h05/x.md", "quote": "The made-up test lost 7 of 9"}]},
            "approved",
        ),
        ({"sources": [{"path": SRC, "quote": "The made-up test won every single round."}]}, "not in"),
        ({"text": "A made-up test lost 8 of 9 rounds."}, "8"),
        ({"data": "49 fictional stocks"}, "49"),
    ],
)
def test_a_bad_entry_is_shown_as_invalid_never_dropped(tmp_path, over, word):
    got = _one(tmp_path, **over)
    assert got["valid"] is False
    assert any(word in p for p in got["problems"]), got["problems"]


@pytest.mark.parametrize(
    "text",
    [
        "You should buy this.",
        "We recommend waiting.",
        "This predicts a rise.",
        "The model will rise.",
        "This is proven to work.",
        "Activate the model.",
    ],
)
def test_words_that_advise_predict_or_claim_proof_make_an_entry_invalid(tmp_path, text):
    got = _one(tmp_path, text=text)
    assert got["valid"] is False and any("describe" in p for p in got["problems"])


@pytest.mark.parametrize("field", ["data", "validity_note"])
def test_the_advice_words_are_refused_in_every_shown_field(tmp_path, field):
    got = _one(tmp_path, **{field: "You should buy these fictional prices."})
    assert got["valid"] is False and any("describe" in p for p in got["problems"])


def test_a_sealed_record_that_failed_a_check_gives_no_reasons(tmp_path, monkeypatch):
    monkeypatch.setattr(trial_seal, "SEALED", True)
    over = {"period_to": None, "sources": [{"path": "docs/brain/HIDDEN-NAME.md", "quote": "x" * 20}]}
    got = _one(tmp_path, **over)
    assert got["withheld"] is True and got["problems"] == [rj.HIDDEN_PROBLEM]
    assert "HIDDEN-NAME" not in json.dumps(got)


@pytest.mark.parametrize("path", ["C:/docs/brain/x.md", "docs/brain/FAKE.md:other", "docs/brain:x/FAKE.md"])
def test_a_path_with_a_colon_is_never_a_source(path):
    assert rj.source_path(path) is None and rj.barred_source(path) is True


def test_a_synthetic_entry_has_no_market_period(tmp_path):
    assert _one(tmp_path, data_type="synthetic", period_from=None, period_to=None)["valid"] is True


def test_two_entries_with_one_id_are_both_invalid(tmp_path):
    out = rj.build_journal(_tree(tmp_path), [_entry(), _entry()])
    assert [e["valid"] for e in out["entries"]] == [False, False]
    assert out["counts"]["invalid"] == 2


def test_something_that_is_not_an_entry_is_still_listed(tmp_path):
    out = rj.build_journal(_tree(tmp_path), ["oops", {"id": "RJ-902"}, _entry()])
    assert len(out["entries"]) == 3 and out["counts"]["invalid"] == 2
    assert all(e["problems"] for e in out["entries"] if not e["valid"])


def test_a_source_edited_so_the_quote_is_gone_makes_the_entry_invalid(tmp_path):
    root = _tree(tmp_path, "# Fake\n\nRewritten.\n")
    assert rj.build_journal(root, [_entry()])["entries"][0]["valid"] is False


def test_counts_cover_valid_entries_by_kind(tmp_path):
    out = rj.build_journal(
        _tree(tmp_path), [_entry(), _entry(id="RJ-902", kind="limitation"), _entry(id="bad")]
    )
    assert out["counts"] == {"observation": 1, "limitation": 1, "invalid": 1}


def test_no_entries_says_not_recorded(tmp_path):
    out = rj.build_journal(tmp_path, [])
    assert out["state"] == "not_recorded" and out["entries"] == [] and "Not recorded" in out["note"]


# ------------------------------------------------------------------------------------------- the seal


def test_while_the_blind_trial_is_sealed_an_entry_reaching_it_shows_no_words(tmp_path, monkeypatch):
    monkeypatch.setattr(trial_seal, "SEALED", True)
    day = trial_seal.SEALED_FROM.isoformat()
    got = _one(tmp_path, period_from="2026-01-01", period_to=day)
    assert got["withheld"] is True and got["text"] == trial_seal.SEALED_TEXT
    assert got["sources"] == [] and got["data"] == ""
    assert "7 of 9" not in str(got)
    assert _one(tmp_path)["withheld"] is False  # an earlier period stays readable


def test_no_real_entry_covers_the_forward_trial():
    """A merged entry never carries the live trial's results: every historical period ends before it began,
    except the obv_slope data note, which is a code difference and quotes no outcome."""
    late = [
        e["id"]
        for e in rje.ENTRIES
        if e["period_to"] and e["period_to"] >= trial_seal.SEALED_FROM.isoformat()
    ]
    assert late == ["RJ-005"]


def test_the_journal_reads_no_database_and_no_result_store():
    """Its only inputs are the entries in code and two document folders, so no stored or unreleased result can
    reach it."""
    seen = set()
    for module in (rj, rje):
        for node in ast.walk(ast.parse(inspect.getsource(module))):
            if isinstance(node, ast.ImportFrom):
                seen |= {f"{node.module}.{a.name}" for a in node.names}
            elif isinstance(node, ast.Import):
                seen |= {a.name for a in node.names}
    ours = {n for n in seen if n.startswith("swing_trade_ml")}
    assert ours == {
        "swing_trade_ml.ml.promotion.evidence_root",
        "swing_trade_ml.services.trial_seal",
        "swing_trade_ml.services.research_journal_entries.ENTRIES",
    }
    assert not any(n.startswith("sqlalchemy") for n in seen)


@pytest.mark.parametrize(
    "path",
    [
        "docs/brain/evidence/h05/x.md",
        "docs/brain/evidence//h05/x.md",
        "docs/brain/./evidence/h05/x.md",
        "docs/brain/evidence/H05/x.md",
        "docs/brain/a/../evidence/h05/x.md",
        "docs/brain/evidence/h05::$INDEX_ALLOCATION/x.md",
        "docs/brain/evidence/h05/x.md::$DATA",
    ],
)
def test_a_record_with_a_barred_source_shows_no_words_or_quote(tmp_path, path):
    target = tmp_path / "docs/brain/evidence/h05"
    target.mkdir(parents=True)
    quote = "Demo sealed lane words that must not show."
    (target / "x.md").write_text(quote, encoding="utf-8")
    (tmp_path / "docs/brain/a").mkdir()
    entry = {
        "id": "RJ-901",
        "date": "2026-01-05",
        "kind": "observation",
        "text": "Demo sealed lane note.",
        "data": "Demo sealed data",
        "data_type": "historical",
        "period_from": "2024-01-01",
        "period_to": "2024-02-01",
        "validity": "as_recorded",
        "validity_note": "",
        "sources": [{"path": path, "quote": quote}],
    }
    out = rj.build_journal(tmp_path, [entry])
    shown = json.dumps(out)
    assert "must not show" not in shown and "sealed lane note" not in shown and "sealed data" not in shown
    (record,) = out["entries"]
    assert record["valid"] is False and record["withheld"] is True and record["sources"] == []
    assert record["problems"] == [rj.HIDDEN_PROBLEM] and "h05" not in shown.lower()


# ------------------------------------------------------------------------------- the real repository


def test_every_seeded_entry_is_valid_against_the_real_files():
    out = rj.build_journal(REPO_ROOT)
    assert {e["id"]: e["problems"] for e in out["entries"] if not e["valid"]} == {}
    assert len(out["entries"]) == len(rje.ENTRIES) >= 5
    assert out["counts"]["observation"] and out["counts"]["limitation"]
    assert {e["data_type"] for e in out["entries"]} == {"historical", "synthetic"}


def test_every_source_of_every_seeded_entry_exists_in_the_repository():
    for e in rje.ENTRIES:
        assert e["sources"], e["id"]
        for s in e["sources"]:
            assert (REPO_ROOT / s["path"]).is_file(), s["path"]
            assert s["path"].startswith(rj.SOURCE_ROOTS), s["path"]


def test_both_source_folders_are_mounted_read_only_in_production():
    from test_promotion_evidence_in_prod import _api

    root = _api()["environment"]["EVIDENCE_ROOT"]
    mounts = {v.split(":")[1]: v.split(":")[2] for v in _api()["volumes"] if len(v.split(":")) == 3}
    for folder in rj.SOURCE_ROOTS:
        assert mounts[f"{root}/{folder.rstrip('/')}"] == "ro"


def test_reading_it_changes_no_stored_entry():
    before = copy.deepcopy(rje.ENTRIES)
    rj.build_journal(REPO_ROOT)
    assert before == rje.ENTRIES


# ------------------------------------------------------------------------------------------ the route


def test_the_owner_reads_the_journal_unchanged_by_redaction(client, monkeypatch):
    monkeypatch.setenv("EVIDENCE_ROOT", str(REPO_ROOT))
    r = client.get(URL, headers=OWNER)
    assert r.status_code == 200
    body = r.json()
    assert body["redacted_fields"] == [] and body["limits"]
    assert [e["id"] for e in body["entries"]] == [e["id"] for e in rje.ENTRIES]
    assert all(e["valid"] for e in body["entries"])


def test_on_a_server_without_the_documents_every_entry_is_listed_as_unchecked(client, monkeypatch, tmp_path):
    monkeypatch.setenv("EVIDENCE_ROOT", str(tmp_path))
    body = client.get(URL, headers=OWNER).json()
    assert body["counts"]["invalid"] == len(rje.ENTRIES) == len(body["entries"])


def _user(db, name, plan, **kw):
    user = User(username=name, hashed_password="x", is_active=True, plan=plan, **kw)
    db.add(user)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id, 'tv': 0})}"}


@pytest.mark.parametrize("plans_on", [False, True])
def test_no_one_but_the_owner_may_open_it(client, db_session, plans_on):
    row = db_session.get(PlanSettings, 1) or PlanSettings(id=1)
    row.enabled = plans_on
    db_session.add(row)
    db_session.flush()
    assert client.get(URL).status_code == 401
    for name, plan, role in (
        ("rj-free", "free", "member"),
        ("rj-pro", "pro", "member"),
        ("rj-test", "pro", "tester"),
    ):
        assert client.get(URL, headers=_user(db_session, name, plan, role=role)).status_code == 403, name
    owner = _user(db_session, "rj-owner", "free", role="owner")
    assert client.get(URL, headers=owner).status_code == 200


def test_it_can_only_be_read(client):
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client, method)(URL, headers=OWNER).status_code == 405, method


def test_the_split_record_points_to_the_later_audit_and_keeps_its_words():
    record = next(e for e in rj.build_journal(REPO_ROOT)["entries"] if e["id"] == "RJ-004")
    assert record["valid"] is True and record["validity"] == "superseded"
    assert record["text"].startswith("There was no record of splits")
    path = "docs/brain/evidence/corporate_actions/corporate_actions_audit.md"
    assert path in record["validity_note"] and (REPO_ROOT / path).is_file()


def test_the_test_files_named_in_the_records_module_exist():
    import re

    named = re.findall(r"tests/[a-z0-9_]+\.py", rje.__doc__)
    assert named and all((REPO_ROOT / "backend" / n).is_file() for n in named)
