# ruff: noqa: E501 (fixture text and sentences kept whole)
"""V2-M05-T05 (TM-070): the owner's read-only list of past validation runs.

For each run: lineage, missing inputs, errors and limitations, read from the recorded report itself and linked to it.
Nothing is computed, run or judged. What a report does not say is "not recorded". Fictional fixtures, plus checks
against the real repository.
"""

from __future__ import annotations

import ast
import copy
import inspect
import json
from datetime import date

import pytest

from swing_trade_ml.core.config import REPO_ROOT
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models import PlanSettings, User
from swing_trade_ml.services import trial_seal
from swing_trade_ml.services.brain_observatory import validation_runs as vr
from swing_trade_ml.services.brain_observatory import validation_verdicts

URL = "/api/v1/brain/observatory/validation-runs"
OWNER = {"X-API-Key": "test-api-key"}
JSON_REL = "docs/brain/evidence/demo/demo_run.json"
MD_REL = "docs/brain/evidence/demo/demo_run.md"

FULL = {
    "protocol": "demo-protocol-v1",
    "horizon": 7,
    "rule": {"horizon": 7, "target": 0.06, "stop": 0.03},
    "top_k": 3,
    "stocks": 12,
    "window": {"from": "2024-01-01", "to": "2024-03-31", "failed_days": ["2024-02-02"]},
    "model": {"name": "demo_model", "version": "v3", "cutoff": "2023-12-29", "days_without_score": 4},
    "track_a": {"ideas": 9, "no_price_data": 2, "avg_net_return": 0.123456},
    "generated_at": "2026-01-05T10:00:00+00:00",
    "manifest": {"Code commit": "a" * 40, "Universe": "12 demo stocks"},
    "limitations": ["Demo limit from the report file."],
    "verdict": {"word": "fail", "reading": "Demo verdict reading words."},
}
MD = "# Demo run\n\n## Verdict\n\nDemo words.\n\n## Limits\n\n- Demo limit from the **written** report,\n  on two lines.\n\n## Honest limits (weak spots)\n\n1. Demo numbered limit (demo_attempt_log.txt).\n\n## After\n\n- Not a limit.\n"


@pytest.fixture(autouse=True)
def _as_production(monkeypatch):
    """The seal is off in production (conftest turns it on for every test); the seal has its own test below."""
    monkeypatch.setattr(trial_seal, "SEALED", False)


def _run(rid="demo", report=JSON_REL, md=MD_REL, notes=None, quotes=()):
    return {"id": rid, "title": "Demo run", "data": report, "doc": md, "notes": notes, "quotes": list(quotes)}


def _tree(tmp_path, data=FULL, md=MD):
    folder = tmp_path / "docs/brain/evidence/demo"
    folder.mkdir(parents=True, exist_ok=True)
    if data is not None:
        (folder / "demo_run.json").write_text(
            data if isinstance(data, str) else json.dumps(data), encoding="utf-8"
        )
    if md is not None:
        (folder / "demo_run.md").write_text(md, encoding="utf-8")
    return tmp_path


def _one(tmp_path, runs=None, **kw):
    return vr.build_runs(_tree(tmp_path, **kw), runs=runs or [_run()])["runs"][0]


def _lineage(run):
    return {f["id"]: f for f in run["lineage"]}


def _texts(run, part):
    return [i["text"] for i in run[part]]


# ------------------------------------------------------------------------------------------- what is shown


def test_lineage_comes_from_the_report_and_names_where(tmp_path):
    run = _one(tmp_path)
    got = _lineage(run)
    assert list(got) == ["period", "protocol", "model", "rule", "data", "costs", "commit", "written"]
    assert got["period"]["value"] == "2024-01-01 to 2024-03-31"
    assert (run["period_from"], run["period_to"]) == ("2024-01-01", "2024-03-31")
    assert got["protocol"]["value"] == "demo-protocol-v1"
    assert got["model"]["value"] == "demo_model, version v3, trained on data up to 2023-12-29"
    assert got["rule"]["value"] == "hold up to 7 trading days; target +6%; stop -3%; best 3 a day"
    assert got["data"]["value"] == "12 stocks. 12 demo stocks"
    assert got["commit"]["value"] == "a" * 40
    assert got["written"]["value"] == "2026-01-05"
    for fact in got.values():
        if fact["value"] is not None:
            assert fact["source"].startswith(JSON_REL), fact
        else:
            assert fact["source"] is None, fact
    assert got["costs"]["value"] is None and got["costs"]["source"] is None


def test_missing_inputs_errors_and_limits_are_each_linked(tmp_path):
    run = _one(tmp_path)
    assert _texts(run, "missing") == ["Days with no model score: 4.", "Ideas with no price data: 2."]
    assert _texts(run, "errors") == ["Days that failed to replay: 1 (2024-02-02)."]
    assert _texts(run, "limitations") == [
        "Demo limit from the report file.",
        "Demo limit from the written report, on two lines.",
        "Demo numbered limit.",
    ]
    assert [i["source"].split(" ")[0] for i in run["limitations"]] == [JSON_REL, MD_REL, MD_REL]
    for part in ("missing", "errors", "limitations"):
        assert all(i["source"] for i in run[part])


def test_no_result_field_or_verdict_is_read_out(tmp_path):
    out = json.dumps(vr.build_runs(_tree(tmp_path), runs=[_run()]))
    assert "0.123456" not in out
    assert "Demo verdict reading words" not in out and "Demo words" not in out


def test_no_real_report_has_its_verdict_printed():
    out = {r["id"]: json.dumps(r, ensure_ascii=False) for r in vr.build_runs(REPO_ROOT)["runs"]}
    checked = 0
    for run in vr.RUNS:
        if not run["data"].endswith(".json"):
            continue
        data = json.loads((REPO_ROOT / run["data"]).read_text(encoding="utf-8"))
        verdict = data.get("verdict") if isinstance(data, dict) else None
        words = [verdict.get(k) for k in ("reading", "why")] if isinstance(verdict, dict) else []
        if isinstance(data, dict) and isinstance(data.get("reading"), str):
            words.append(data["reading"])
        for sentence in (w for w in words if w):
            checked += 1
            assert sentence not in out[run["id"]], (run["id"], sentence)
    assert checked >= 5
    assert "both parts FAIL" not in out["five-day"]


def test_what_the_report_does_not_say_is_not_recorded_never_guessed(tmp_path):
    run = _one(tmp_path, data={"stocks_tested": 5}, md="# Demo\n")
    assert run["state"] == "ok"
    assert all(f["value"] is None and f["source"] is None for f in run["lineage"])
    assert run["missing"] == run["errors"] == run["limitations"] == run["checks"] == []
    assert run["period_from"] is None
    assert "not recorded" not in json.dumps(run).lower()


def test_a_missing_or_broken_report_says_so_and_is_still_listed(tmp_path):
    for data in (None, "{not json", "[1, 2]"):
        run = _one(tmp_path / str(len(str(data))), data=data, md=None)
        assert run["state"] == "not_recorded" and run["note"].startswith("Not recorded")
        assert run["report"] == JSON_REL


@pytest.mark.parametrize(
    "data,period",
    [
        ({"window": ["2024-01-01", "2024-02-01"]}, "2024-01-01 to 2024-02-01"),
        ({"from": "2024-01-01", "to": "2024-02-01"}, "2024-01-01 to 2024-02-01"),
        ({"start": "2024-01-01", "end": "2024-02-01"}, "2024-01-01 to 2024-02-01"),
        ({"sample": {"first_start": "2024-01-01", "last_end": "2024-02-01"}}, "2024-01-01 to 2024-02-01"),
        ({"meta": {"first_start": "2024-01-01", "last_end": "2024-02-01"}}, "2024-01-01 to 2024-02-01"),
        (
            {
                "folds": [
                    {"start": "2024-01-01", "end": "2024-01-09"},
                    {"start": "2024-01-10", "end": "2024-02-01"},
                ]
            },
            "2024-01-01 to 2024-02-01",
        ),
        ({"days": ["2024-01-01", "2024-01-02", "2024-02-01"]}, "2024-01-01 to 2024-02-01"),
        ({"sample": "confirmation"}, None),
    ],
)
def test_the_period_is_read_from_the_shapes_the_reports_use(tmp_path, data, period):
    assert _lineage(_one(tmp_path, data=data, md=None))["period"]["value"] == period


def test_a_period_written_only_in_the_heading_of_the_written_report_is_used(tmp_path):
    run = _one(tmp_path, data={"a": 1}, md="# Demo: 2024-01-01 to 2024-02-01\n")
    assert _lineage(run)["period"] == {
        "id": "period",
        "label": "Days tested",
        "value": "2024-01-01 to 2024-02-01",
        "source": f"{MD_REL} (opening lines)",
        "problem": False,
    }


def test_run_notes_that_report_a_problem_are_listed_under_errors(tmp_path):
    root = _tree(tmp_path)
    notes = "docs/brain/evidence/demo/RUN-NOTES.md"
    (root / notes).write_text(
        "- Run once.\n- Attempt 0 failed before any row was written.\n- Result: both parts FAIL.\n",
        encoding="utf-8",
    )
    run = vr.build_runs(root, runs=[_run(notes=notes)])["runs"][0]
    assert "FAIL" not in json.dumps(run["errors"])
    assert run["errors"][-1] == {
        "text": "Attempt 0 failed before any row was written.",
        "source": f"{notes} (run notes)",
        "problem": False,
    }


def test_a_research_journal_limit_that_cites_the_report_is_linked(tmp_path, monkeypatch):
    record = {
        "id": "RJ-901",
        "date": "2026-01-05",
        "kind": "limitation",
        "text": "Demo: the written report has no price check.",
        "data": "Demo prices",
        "data_type": "historical",
        "period_from": "2024-01-01",
        "period_to": "2024-03-31",
        "validity": "as_recorded",
        "validity_note": "",
        "sources": [{"path": MD_REL, "quote": "Demo limit from the written report,"}],
    }
    monkeypatch.setattr("swing_trade_ml.services.research_journal.ENTRIES", [record])
    last = _one(tmp_path)["limitations"][-1]
    assert last == {
        "text": "Demo: the written report has no price check.",
        "source": "Research journal RJ-901",
        "problem": False,
    }


def test_the_reviewed_verdict_record_adds_its_lineage_but_no_verdict_words(tmp_path):
    before = copy.deepcopy(validation_verdicts.REGISTRY)
    entry = validation_verdicts.REGISTRY["entries"][0]
    real = next(r for r in vr.RUNS if r["data"] == entry["report_files"]["json"]["path"])
    run = vr.build_runs(REPO_ROOT, runs=[real])["runs"][0]
    assert run["reviewed_verdict"] is True
    assert _lineage(run)["commit"]["value"] is None  # the report records no code commit: not guessed
    saved = next(f for f in run["lineage"] if f["id"] == "saved_in")
    assert entry["evidence_commit"] in saved["value"] and "validation_verdicts" in saved["source"]
    assert entry["sample"]["independence_note"] in _texts(run, "limitations")
    assert "Not proven" not in json.dumps(run)
    assert before == validation_verdicts.REGISTRY


def test_while_the_trial_is_sealed_a_run_reaching_a_sealed_day_shows_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(trial_seal, "SEALED", True)
    monkeypatch.setattr(trial_seal, "SEALED_FROM", date(2024, 3, 1))
    run = _one(tmp_path)
    assert run["state"] == "withheld" and run["note"] == trial_seal.SEALED_TEXT
    assert run["lineage"] == run["missing"] == run["errors"] == run["limitations"] == run["checks"] == []
    # A run with no readable period cannot be shown to be outside the seal.
    assert _one(tmp_path / "b", data={"a": 1}, md=None)["state"] == "withheld"


# ------------------------------------------------------------------------------- the real repository


def test_every_catalogued_file_exists_and_none_is_sealed_lane_evidence():
    assert len({r["id"] for r in vr.RUNS}) == len(vr.RUNS)
    for run in vr.RUNS:
        for key in ("data", "doc", "notes"):
            path = run.get(key)
            if path:
                assert (REPO_ROOT / path).is_file(), path
                assert path.startswith("docs/brain/") and not path.startswith("docs/brain/evidence/h05/"), (
                    path
                )


def test_every_stored_report_is_listed_or_named_as_not_a_run():
    """A new report under docs/brain/evidence needs a line in RUNS (or in NOT_RUNS), or the screen misses it."""
    base = REPO_ROOT / "docs/brain/evidence"
    listed = {r["data"] for r in vr.RUNS}
    for path in base.rglob("*.json"):
        rel = path.relative_to(REPO_ROOT).as_posix()
        assert rel in listed or rel.startswith(vr.NOT_RUNS), (
            f"{rel}: add it to validation_runs.RUNS or NOT_RUNS"
        )


def test_the_real_reports_are_all_readable():
    out = vr.build_runs(REPO_ROOT)
    assert out["counts"]["runs"] == len(vr.RUNS) == len(out["runs"]) >= 20
    assert {r["id"]: r["note"] for r in out["runs"] if r["state"] != "ok"} == {}
    by = {r["id"]: r for r in out["runs"]}
    assert _lineage(by["ten-day"])["commit"]["value"] == "45880ac1922a3b073f2992af3b50a25f5a2144ce"
    assert _lineage(by["five-day"])["commit"]["value"].startswith("271eb1c")
    assert any("Attempt 0" in e["text"] for e in by["five-day"]["errors"])
    ends = [r["period_to"] for r in out["runs"] if r["period_to"]]
    assert ends == sorted(ends, reverse=True)
    assert [r["period_to"] for r in out["runs"]][: len(ends)] == ends  # undated runs come last
    assert out["counts"]["commit_not_found"] == sum(
        1 for r in out["runs"] if not _lineage(r)["commit"]["value"]
    )
    assert out["counts"]["quote_problems"] == 0


def test_it_reads_no_database_and_runs_nothing():
    seen = set()
    for node in ast.walk(ast.parse(inspect.getsource(vr))):
        if isinstance(node, ast.ImportFrom):
            seen |= {f"{node.module}.{a.name}" for a in node.names}
        elif isinstance(node, ast.Import):
            seen |= {a.name for a in node.names}
    assert {n for n in seen if n.startswith("swing_trade_ml")} == {
        "swing_trade_ml.ml.promotion.evidence_root",
        "swing_trade_ml.services.research_journal",
        "swing_trade_ml.services.trial_seal",
        "swing_trade_ml.services.brain_observatory.evidence_index",
        "swing_trade_ml.services.brain_observatory.verdicts",
        "swing_trade_ml.services.brain_observatory.validation_run_quotes.QUOTES",
    }
    assert not any(n.startswith("sqlalchemy") for n in seen)


# ------------------------------------------------------------------- reviewed quotes and recorded zeros


def test_a_reviewed_quote_is_shown_with_its_file_and_checked_against_it(tmp_path):
    quotes = [
        ("costs", MD_REL, "Demo limit from the **written** report,"),
        ("errors", MD_REL, "Demo limit from the written report, on two lines."),
    ]
    run = _one(tmp_path, runs=[_run(quotes=quotes)])
    assert _lineage(run)["costs"] == {
        "id": "costs",
        "label": "Trading costs assumed",
        "value": "Demo limit from the written report,",
        "source": MD_REL,
        "problem": False,
    }
    assert run["errors"][-1]["text"] == "Demo limit from the written report, on two lines."


@pytest.mark.parametrize("part", ["costs", "missing", "errors", "limitations"])
def test_a_quote_no_longer_in_its_file_shows_as_a_problem(tmp_path, part):
    gone = "Demo words that are no longer in the file."
    out = vr.build_runs(_tree(tmp_path), runs=[_run(quotes=[(part, MD_REL, gone)])])
    run = out["runs"][0]
    items = [f for f in run["lineage"] if f["id"] == part] if part == "costs" else run[part]
    bad = [i for i in items if i["problem"]]
    assert len(bad) == 1 and MD_REL in (bad[0].get("value") or bad[0].get("text"))
    assert gone not in json.dumps(run) and out["counts"]["quote_problems"] == 1


def test_a_period_quote_with_one_span_gives_the_dates(tmp_path):
    md = "# Demo\n\nTested on the days 2024-02-01 to 2024-03-01 only.\n\n\n\n\n"
    quote = ("period", MD_REL, "Tested on the days 2024-02-01 to 2024-03-01 only.")
    run = _one(tmp_path, data={"a": 1}, md="\n\n\n\n\n" + md, runs=[_run(quotes=[quote])])
    assert (run["period_from"], run["period_to"]) == ("2024-02-01", "2024-03-01")


def test_a_recorded_zero_is_a_check_that_found_nothing_not_a_problem(tmp_path):
    data = {
        "window": {"from": "2024-01-01", "to": "2024-02-01", "failed_days": []},
        "integrity": {
            "duplicate_stock_days": 0,
            "folds_whose_model_cutoff_is_missing_or_not_before_the_fold": [],
        },
        "ideas": {"mismatched": 0, "no_price_data": 0},
        "model": {"name": "demo", "days_without_score": 0},
    }
    run = _one(tmp_path, data=data, md=None)
    assert run["errors"] == run["missing"] == []
    assert len(run["checks"]) == 6


def test_dropped_modules_and_cost_settings_are_read_from_the_data(tmp_path):
    data = {
        "window": ["2024-01-01", "2024-02-01"],
        "settings": ["normal costs", "2x charges"],
        "brain_days": {"rules_only": [{"day": "2024-01-02", "modules_dropped": {"M99": "too slow"}}]},
    }
    run = _one(tmp_path, data=data, md=None)
    assert _lineage(run)["costs"]["value"] == "settings compared: normal costs; 2x charges"
    assert _texts(run, "missing") == ["Module M99 did not answer on 2024-01-02 (rules_only run): too slow."]


@pytest.mark.parametrize(
    "path",
    [
        "docs/brain/evidence/h05/x.md",
        "docs/brain/evidence//h05/x.md",
        "docs/brain/./evidence/h05/x.md",
        "docs/brain/evidence/H05/x.md",
        "docs/brain/a/../evidence/h05/x.md",
    ],
)
def test_a_sealed_lane_file_is_never_read_however_its_path_is_written(tmp_path, path):
    target = tmp_path / "docs/brain/evidence/h05"
    target.mkdir(parents=True)
    (target / "x.md").write_text("- Demo sealed lane words that must not show.\n", encoding="utf-8")
    (tmp_path / "docs/brain/a").mkdir()
    out = vr.build_runs(
        _tree(tmp_path),
        runs=[
            _run(report=path, md=path),
            _run("b", notes=path, quotes=[("errors", path, "Demo sealed lane words that must not show.")]),
        ],
    )
    assert "must not show" not in json.dumps(out)
    assert next(r for r in out["runs"] if r["id"] == "demo")["state"] == "withheld"


#: Facts the reports state, which the screen must show (part is a lineage id or a list of items).
STATED = [
    (
        "portfolio-replay",
        "errors",
        "An earlier version of this file (commit d7f2a7e) reported worst falls of 25-35%",
    ),
    ("portfolio-replay", "errors", "the local .env sets the drawdown halt to 20%"),
    ("portfolio-replay", "missing", "No market-mode history exists"),
    ("pit-replay", "missing", "Module M14 did not answer on 2026-08-04"),
    ("pit-replay", "missing", "Module M02 did not answer on 2026-08-05"),
    ("pit-replay", "errors", "the rules-only runs dropped M02 on 1 day and M14 on 1 day"),
    ("cost-stress", "costs", "2x charges, fills 0.30% worse"),
    ("cost-stress", "period", "2023-07-01 to 2025-01-31; 2026-07-13 to 2026-08-14"),
    ("module-switch", "errors", "which is wrong"),
    ("weakness", "data", "49 watchlist stocks"),
    ("weakness", "rule", "+8% target"),
    ("weakness", "costs", "real costs and slippage"),
    ("weakness", "limitations", "NOT out-of-sample"),
    ("weakness", "limitations", "Nothing is proven"),
    ("extra-inputs", "data", "49 watchlist stocks"),
    ("extra-inputs", "rule", "+8% target"),
    ("extra-inputs", "costs", "real costs and slippage"),
    ("extra-inputs", "limitations", "Treat as direction, not proof"),
    ("extra-inputs", "limitations", "Cautions: 69 days"),
    ("retrain", "model", "real15d_cal_20261008:v1"),
    ("retrain", "data", "(49), 47,606 rows"),
    ("retrain", "rule", "+8% before -4%"),
    ("calibrated", "model", "swing_classifier_smallcap_barrier_cal"),
    ("calibrated", "data", "51 / 150 / 104 stocks"),
    ("calibrated", "rule", "+8% reached before -4%"),
    ("calibrated", "period", "2025-11-02 to 2026-08-16"),
    ("fifteen-day-confirm", "costs", "costs and slippage included"),
    ("fifteen-day-first", "costs", "costs and slippage included"),
    ("grid-2025-h1", "costs", "Costs and slippage included"),
    ("grid-2025-h2", "costs", "Costs and slippage included"),
    ("grid-2026", "costs", "Costs and slippage included"),
    ("score-groups", "rule", "+8% / -4%, half out at +5%"),
    ("brain-groups", "rule", "+8% / -4%, half out at +5%"),
]


@pytest.mark.parametrize("rid,part,words", STATED)
def test_a_fact_the_report_states_is_shown(rid, part, words):
    real = next(r for r in vr.RUNS if r["id"] == rid)
    run = vr.build_runs(REPO_ROOT, runs=[real])["runs"][0]
    if part in ("missing", "errors", "limitations"):
        texts = _texts(run, part)
    else:
        texts = [f["value"] for f in run["lineage"] if f["id"] == part and f["value"]]
    assert any(words in t for t in texts), texts


def test_every_reviewed_quote_is_still_in_its_file():
    out = vr.build_runs(REPO_ROOT)
    assert out["counts"]["quote_problems"] == 0
    ids = {r["id"] for r in vr.RUNS}
    assert set(vr.QUOTES) <= ids
    for quotes in vr.QUOTES.values():
        for part, path, quote in quotes:
            assert part in vr.PARTS and len(quote) >= 20 and path.startswith("docs/brain/"), (
                part,
                path,
                quote,
            )


def test_nothing_readable_claims_a_fact_is_not_recorded():
    for run in vr.build_runs(REPO_ROOT)["runs"]:
        assert "not recorded" not in json.dumps(run).lower(), run["id"]


def test_the_stored_ideas_dates_are_not_called_days_tested():
    out = {r["id"]: r for r in vr.build_runs(REPO_ROOT)["runs"]}
    assert _lineage(out["brain-groups"])["period"]["label"] == "Dates of the stored ideas"
    assert out["brain-groups"]["period_label"] == "Stored ideas"


# ------------------------------------------------------------------------------------------ the route


def test_the_owner_reads_the_runs_unchanged_by_redaction(client, monkeypatch):
    monkeypatch.setenv("EVIDENCE_ROOT", str(REPO_ROOT))
    r = client.get(URL, headers=OWNER)
    assert r.status_code == 200
    body = r.json()
    assert body["redacted_fields"] == [] and body["limits"]
    assert len(body["runs"]) == len(vr.RUNS)


def test_on_a_server_without_the_documents_every_run_says_not_recorded(client, monkeypatch, tmp_path):
    monkeypatch.setenv("EVIDENCE_ROOT", str(tmp_path))
    body = client.get(URL, headers=OWNER).json()
    assert {r["state"] for r in body["runs"]} == {"not_recorded"}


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
        ("vr-free", "free", "member"),
        ("vr-pro", "pro", "member"),
        ("vr-test", "pro", "tester"),
    ):
        assert client.get(URL, headers=_user(db_session, name, plan, role=role)).status_code == 403, name
    owner = _user(db_session, "vr-owner", "free", role="owner")
    assert client.get(URL, headers=owner).status_code == 200


def test_it_can_only_be_read(client):
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client, method)(URL, headers=OWNER).status_code == 405, method
