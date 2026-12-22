# ruff: noqa: E501 (plain-English test text)
"""V2-M05-T01 follow-up C1: the owner's read-only Evidence index.

It lists the stored research evidence (the evidence INDEX, the reviewed verdict registry and the exposure ledger),
in plain words: what it is, when, what it showed, where it lives. It reads files and the registry only: no writes,
no runs, no new verdicts. Owner only (the Observatory router). A missing or empty file says "Not recorded".
Fictional files in a temporary folder, plus one check that the real repository files still parse.
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

from swing_trade_ml.core.config import REPO_ROOT
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.session import User
from swing_trade_ml.services.brain_observatory import evidence_index as ei
from swing_trade_ml.services.brain_observatory import validation_verdicts, verdicts

OWNER = {"X-API-Key": "test-api-key"}
URL = "/api/v1/brain/observatory/evidence-index"

INDEX_MD = """# Evidence and research tools: index

Built 2026-11-21 from the files in the repository at `40bf4b0`.

| Code | Purpose | Protocol / documents | Entry command | Freeze / hash status |
|---|---|---|---|---|
| `brain/fake_tool.py` | **Fictional** tool: does the made-up thing | `docs/fake/protocol.md`; evidence `fake_v1/` | `python -m fake --dry-run` | Git tag `fake-protocol-v1` |
| `brain/other_tool.py` | Another made-up tool | | `unknown` | unknown |
| broken row with too few cells | only two |

Not covered here: one-off scripts.
"""

LEDGER_MD = """# Exposure ledger

## Local data (development database)

| Dates | Looked at | Used for / decided | Date of use | Source |
|---|---|---|---|---|
| 2023-01-01 to 2023-06-30 | **Fictional** test of a made-up rule | Nothing adopted | 2026-10-12 | `fake_v1/` |
| 2024-01 | A second fictional look | Rule kept | 2026-10-13 | `notes.md` |

## Production data (only on the server)

| Dates | Looked at | Used for / decided | Date of use | Source |
|---|---|---|---|---|
| 2026-10-13 | Prod settings only | No outcomes seen | 2026-10-13 | `AUDIT.md` |

## What is still clean

| Period | Status | Why |
|---|---|---|
| 2026-10-14 onward | Clean today | Nothing looked at yet |
"""


def _tree(root: Path, index: str | None = INDEX_MD, ledger: str | None = LEDGER_MD) -> Path:
    (root / "docs" / "brain" / "evidence").mkdir(parents=True)
    if index is not None:
        (root / "docs" / "brain" / "evidence" / "INDEX.md").write_text(index, encoding="utf-8")
    if ledger is not None:
        (root / "docs" / "brain" / "EXPOSURE-LEDGER.md").write_text(ledger, encoding="utf-8")
    return root


def _section(out: dict, sid: str) -> dict:
    return next(s for s in out["sections"] if s["id"] == sid)


# ---------------------------------------------------------------------------------------------- content


def test_tool_rows_say_what_where_and_status_and_never_how_to_run_it(tmp_path):
    out = ei.build_evidence_index(_tree(tmp_path))
    tools = _section(out, "tools")
    assert tools["state"] == "ok" and tools["built"] == "2026-11-21"
    first = tools["items"][0]
    assert first["what"] == "Fictional tool: does the made-up thing (brain/fake_tool.py)"
    assert first["where"] == "docs/fake/protocol.md; evidence fake_v1/"
    assert first["status"] == "Git tag fake-protocol-v1"
    assert first["when"] == ei.NOT_RECORDED  # the index records no date per tool
    assert "python -m" not in str(out) and "--dry-run" not in str(out)  # nothing here invites a run


def test_empty_cells_say_not_recorded_and_a_short_row_is_counted_not_guessed(tmp_path):
    tools = _section(ei.build_evidence_index(_tree(tmp_path)), "tools")
    second = tools["items"][1]
    assert second["where"] == ei.NOT_RECORDED
    assert len(tools["items"]) == 2 and tools["skipped_rows"] == 1


def test_ledger_rows_keep_their_stored_words_and_dates(tmp_path):
    ledger = _section(ei.build_evidence_index(_tree(tmp_path)), "ledger")
    assert ledger["state"] == "ok" and len(ledger["items"]) == 3
    a = ledger["items"][0]
    assert a["what"] == "Fictional test of a made-up rule"
    assert a["period"] == "2023-01-01 to 2023-06-30"
    assert a["when"] == "2026-10-12" and a["status"] == "Nothing adopted" and a["where"] == "fake_v1/"
    assert [i["when"] for i in ledger["items"]] == ["2026-10-12", "2026-10-13", "2026-10-13"]  # both tables, in order


def test_a_different_table_in_the_ledger_is_not_mistaken_for_a_record(tmp_path):
    ledger = _section(ei.build_evidence_index(_tree(tmp_path)), "ledger")
    assert all("Clean today" not in str(i) for i in ledger["items"])


def test_verdicts_come_only_from_the_reviewed_registry_and_nothing_is_added(tmp_path):
    before = copy.deepcopy(validation_verdicts.REGISTRY)
    out = ei.build_evidence_index(_tree(tmp_path))
    assert before == validation_verdicts.REGISTRY  # read only (unchanged)
    items = _section(out, "verdicts")["items"]
    assert [i["what"] for i in items] == [label for _, label in verdicts.CLAIMS]
    words = {i["what"]: i["status"] for i in items}
    assert words["Model top-5 ranking: picks better than a random pick"] == "Not proven"
    assert words["Full brain decisions"] == "No frozen protocol yet"
    proven = next(i for i in items if i["what"].startswith("Model top-5 ranking: picks"))
    assert proven["period"] == "2023-07-01 to 2025-01-31" and "walk_forward_2023-07-01_2025-01-31.md" in proven["where"]
    nothing = next(i for i in items if i["what"] == "Full brain decisions")
    assert nothing["where"] == ei.NOT_RECORDED and nothing["period"] == ei.NOT_RECORDED
    assert "fd-protocol" not in str(items) and "td-protocol" not in str(items)  # no fd or td verdict is invented here


# ------------------------------------------------------------------------------------ missing and empty


@pytest.mark.parametrize("index,ledger", [(None, None), ("", ""), ("   \n", "no table here\n")])
def test_a_missing_or_empty_file_says_not_recorded(tmp_path, index, ledger):
    out = ei.build_evidence_index(_tree(tmp_path, index, ledger))
    for sid in ("tools", "ledger"):
        s = _section(out, sid)
        assert s["state"] == "not_recorded" and s["items"] == [] and ei.NOT_RECORDED in s["note"]
    assert _section(out, "verdicts")["state"] == "ok"  # the registry ships in the code, not as a file


def test_the_g7_limit_shows_even_when_no_file_is_present(tmp_path):
    out = ei.build_evidence_index(tmp_path)  # no docs folder, as in prod
    assert "Phase B and the selection lab produced no evidence (V2-M05-T01 G7)." in out["limits"]


def test_a_folder_with_no_docs_at_all_still_answers(tmp_path):
    out = ei.build_evidence_index(tmp_path)
    assert _section(out, "tools")["state"] == "not_recorded"
    assert _section(out, "ledger")["state"] == "not_recorded"


# ------------------------------------------------------------------------------------------- the route


def test_the_owner_gets_the_index_over_http(client, monkeypatch, tmp_path):
    monkeypatch.setenv("EVIDENCE_ROOT", str(_tree(tmp_path)))
    r = client.get(URL, headers=OWNER)
    assert r.status_code == 200
    body = r.json()
    assert [s["id"] for s in body["sections"]] == ["verdicts", "ledger", "tools"]
    assert _section(body, "tools")["items"][0]["where"] == "docs/fake/protocol.md; evidence fake_v1/"
    assert body["limits"]


def test_missing_files_over_http_is_a_normal_answer_not_an_error(client, monkeypatch, tmp_path):
    monkeypatch.setenv("EVIDENCE_ROOT", str(tmp_path))  # no docs folder under it
    r = client.get(URL, headers=OWNER)
    assert r.status_code == 200
    assert _section(r.json(), "ledger")["state"] == "not_recorded"


def _user(db, name, plan, **kw):
    user = User(username=name, hashed_password="x", is_active=True, plan=plan, **kw)
    db.add(user)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id, 'tv': 0})}"}


def test_no_one_but_the_owner_may_open_it(client, db_session):
    assert client.get(URL).status_code == 401
    for name, plan in (("eix-free", "free"), ("eix-pro", "pro")):
        assert client.get(URL, headers=_user(db_session, name, plan)).status_code == 403, plan
    member = _user(db_session, "eix-member", "pro", role="member")
    assert client.get(URL, headers=member).status_code == 403


def test_it_is_a_get_only_route_that_writes_nothing(client, monkeypatch, tmp_path):
    root = _tree(tmp_path)
    monkeypatch.setenv("EVIDENCE_ROOT", str(root))
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert client.post(URL, headers=OWNER).status_code == 405
    assert client.get(URL, headers=OWNER).status_code == 200
    after = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert after == before  # no file changed and none was added


# --------------------------------------------------------------------------- the real files still parse


def test_the_real_index_and_ledger_in_the_repository_parse_into_complete_rows():
    out = ei.build_evidence_index(REPO_ROOT)
    tools, ledger = _section(out, "tools"), _section(out, "ledger")
    assert tools["state"] == "ok" and len(tools["items"]) >= 10 and tools["built"]
    assert ledger["state"] == "ok" and len(ledger["items"]) >= 20
    for item in [*tools["items"], *ledger["items"]]:
        assert item["what"] and item["status"] and item["where"] and item["when"]
        assert "**" not in str(item) and "`" not in str(item)  # plain words, no markdown marks
    assert tools["skipped_rows"] == 0 and ledger["skipped_rows"] == 0
    assert all(i["when"] != ei.NOT_RECORDED and i["period"] != ei.NOT_RECORDED for i in ledger["items"])


def test_the_service_never_reads_the_database_or_writes_a_file():
    src = Path(ei.__file__).read_text(encoding="utf-8")
    for banned in ("Session", "db.execute", "write_text", "open(", ".commit(", "subprocess"):
        assert banned not in src, banned
