# ruff: noqa: E501 (plain-English text and file paths)
"""The owner's read-only view of past validation runs (V2-M05-T05).

For each run: its lineage, missing inputs, errors and limitations, each with where it was read from. Everything comes
from the report files already under docs/brain (the folder production mounts read-only), plus the lineage fields of
the reviewed verdict registry and the research journal's limitation records. `RUNS` only says which files make up a
run and what to call it: it holds no result, verdict or claim. What a file does not say is "not recorded", never
worked out from somewhere else.

Read only: no database, nothing is run, scored or decided. No result figure is read out (verdicts stay in the reviewed
registry, see the Evidence index). The 5-day lane's sealed evidence is never a source, and while the blind trial's
seal is on (`trial_seal.SEALED`) a run whose period reaches a sealed day shows nothing.
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

from swing_trade_ml.ml.promotion import evidence_root
from swing_trade_ml.services import research_journal, trial_seal
from swing_trade_ml.services.brain_observatory import evidence_index, verdicts

_E = "docs/brain/evidence/"
_REGISTRY = "Reviewed verdict registry (brain_observatory/validation_verdicts.py)"


def _r(rid: str, title: str, data: str, doc: str | None = None, notes: str | None = None) -> dict:
    """One run. `data` is its main record (.json, or .md when there is no data file), `doc` the written report."""
    if doc is None and data.endswith(".json"):
        doc = data[: -len(".json")] + ".md"
    return {
        "id": rid,
        "title": title,
        "data": _E + data,
        "doc": _E + doc.removeprefix(_E) if doc else None,
        "notes": _E + notes if notes else None,
    }


RUNS: list[dict] = [
    _r("fifteen-day-confirm", "15-day model: history test", "wf_v1/walk_forward_2023-07-01_2025-01-31.json"),
    _r("fifteen-day-first", "15-day model: first history test", "walk_forward_2025-10-01_2026-08-15.json"),
    _r(
        "five-day",
        "5-day model: history test",
        "fd_v1/five_day_2023-07-01_2025-01-31.json",
        notes="fd_v1/RUN-NOTES.md",
    ),
    _r("ten-day", "10-day model: history test", "td_v1/ten_day_2023-07-01_2025-01-31.json"),
    _r("replay", "Replay of past days as if live", "asof_replay_2026-07-13_2026-08-14.json"),
    _r(
        "grid-2025-h1",
        "Comparison of target, stop and holding time",
        "horizon_grid_2025-02-03_2025-06-30.json",
    ),
    _r(
        "grid-2025-h2",
        "Comparison of target, stop and holding time",
        "horizon_grid_2025-08-01_2025-12-31.json",
    ),
    _r("grid-2026", "Comparison of target, stop and holding time", "horizon_grid_2026-05-01_2026-08-14.json"),
    _r(
        "ranking",
        "Does the score put better stocks first?",
        "ranking_diag/ranking_diagnostics_2025-02-01_2026-08-15.json",
    ),
    _r("score-groups", "Results by score group", "scoreboard/s1_2025-02-01_2026-08-15.json"),
    _r("brain-groups", "Brain ideas, apart from model quality", "scoreboard/s2_2026-07-13_2026-10-31.json"),
    _r("score-reliability", "How often a score came true", "score_reliability.json", doc=""),
    _r("baselines", "15-day rule with no model", "baselines_15d/baseline_15d.json", doc=""),
    _r(
        "portfolio-replay",
        "One shared account over past picks",
        "portfolio_replay_2025-10-01_2026-09-17.json",
    ),
    _r("pit-replay", "Brain against simpler choices on one account", "pit_replay/pit_replay.json"),
    _r("module-switch", "Brain modules switched off one at a time", "module_ablation/module_ablation.json"),
    _r("wait-check", "Was waiting the right call?", "wait_check/wait_check.json"),
    _r("bad-market", "Behaviour in bad markets", "bad_market/bad_market.json"),
    _r("cost-stress", "Results with higher trading costs", "cost_stress/cost_stress.json"),
    _r("pause-check", "Would the pause rules fire by bad luck?", "pause_check/pause_check.json"),
    _r("retrain", "Model retrained on the 15-day question", "retrain_real_question_20261008.md"),
    _r("calibrated", "Models with adjusted scores", "real_question_calibrated_models_20261009.md"),
    _r("weakness", "Does buying after a fall help?", "weakness_experiment_2026-10-12.md"),
    _r("extra-inputs", "Extra inputs and market mood", "input_and_regime_spike_2026-10-12.md"),
]

#: Data files under docs/brain/evidence that are not a validation run (preparation files, checkpoints, row dumps) or
#: may not be shown (h05 is sealed). tests/test_brain_observatory_validation_runs.py checks nothing else is left out.
NOT_RUNS = tuple(
    _E + p
    for p in (
        "h05/",
        "sector_prep/",
        "corporate_actions/",
        "sl_v1/",
        "stock_split/",
        "lane_universe/",
        "pit_replay/checkpoint_",
        "score_reliability_rows.json",
        "wait_check/judged_all_modules.json",
    )
)

LIMITS = [
    "This shows what each report itself records. Nothing is run again, and no fact is filled in from elsewhere.",
    "It does not judge a run. Verdicts are only in the reviewed registry, shown on the Evidence index.",
    "The list of runs is kept in code, so a new report appears after a reviewed code change.",
    "A source is named by its file in the project's documents. It cannot be opened from this screen.",
]

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_SPAN = re.compile(r"(\d{4}-\d{2}-\d{2}) to (\d{4}-\d{2}-\d{2})")
_LIMIT_HEADING = re.compile(r"(?i)^#{2,}\s.*(\blimit|does and does not)")
_BULLET = re.compile(r"(?:-|\d+\.) +")
_FILE_NAME = re.compile(
    r" \([\w.\-]+\.(?:txt|log)\)"
)  # a pointer in a note; the source already names the file
# A run note counts as a problem only when it is about an attempt, an error or a changed checkout, not about the result.
_PROBLEM = re.compile(r"(?i)^attempt \d|\buncommitted\b|\berror\b")

Fact = tuple[str, str]  # (what it says, the field it was read from)


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _day(value: Any) -> str | None:
    if not isinstance(value, str) or not _DATE.fullmatch(value[:10]):
        return None
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return None


def _span(first: Any, last: Any) -> tuple[str, str] | None:
    a, b = _day(first), _day(last)
    return (a, b) if a and b else None


def _period(d: dict) -> tuple[tuple[str, str], str] | None:
    window, folds, days = d.get("window"), d.get("folds"), d.get("decision_days") or d.get("days")
    tries: list[tuple[Any, Any, str]] = []
    if isinstance(window, dict):
        tries.append((window.get("from"), window.get("to"), "window"))
    if isinstance(window, list) and len(window) == 2:
        tries.append((window[0], window[1], "window"))
    tries += [(d.get("from"), d.get("to"), "from, to"), (d.get("start"), d.get("end"), "start, end")]
    for key in ("sample", "meta"):
        tries.append((_dict(d.get(key)).get("first_start"), _dict(d.get(key)).get("last_end"), key))
    if isinstance(folds, list) and folds:
        tries.append((_dict(folds[0]).get("start"), _dict(folds[-1]).get("end"), "folds"))
    if isinstance(days, list) and len(days) > 2:
        # Either a list of days, or [first day, last day, how many].
        tries.append((days[0], days[-1] if _day(days[-1]) else days[1], "days"))
    for first, last, field in tries:
        if span := _span(first, last):
            return span, field
    return None


def _cutoffs(items: list) -> list[str]:
    return sorted({c for c in (_day(_dict(i).get("cutoff")) for i in items) if c})


def _model(d: dict) -> Fact | None:
    if isinstance(d.get("asof_model"), str):
        return d["asof_model"], "asof_model"
    m = _dict(d.get("model"))
    if isinstance(m.get("name"), str):
        out = m["name"]
        if m.get("version"):
            out += f", version {m['version']}"
        if _day(m.get("cutoff")):
            out += f", trained on data up to {m['cutoff']}"
        return out, "model"
    for key in ("models", "folds"):
        items = d.get(key)
        if isinstance(items, list) and (cuts := _cutoffs(items)):
            named = sorted({str(_dict(i)["name"]) for i in items if _dict(i).get("name")})
            names = f"named {named[0]} to {named[-1]}" if named else "model names not recorded"
            return f"{len(cuts)} training cut-off dates, {cuts[0]} to {cuts[-1]}; {names}", key
    if isinstance(d.get("mid_model_id"), int):
        return f"mid-size stock model number {d['mid_model_id']}", "mid_model_id"
    if _day(d.get("cutoff")):
        return f"trained on data up to {d['cutoff']}; model name not recorded", "cutoff"
    return None


def _pct(value: Any, sign: str) -> str | None:
    return f"{sign}{round(value * 100, 2):g}%" if isinstance(value, int | float) else None


def _rule(d: dict) -> Fact | None:
    rule = d.get("rule")
    if isinstance(rule, str):
        return rule, "rule"
    r = _dict(rule)
    parts = [f"what the model learned: {r['label']}"] if isinstance(r.get("label"), str) else []
    if isinstance(r.get("trade"), str):
        parts.append(f"how it traded: {r['trade']}")
    if isinstance(r.get("horizon"), int):
        parts.append(f"hold up to {r['horizon']} trading days")
    if target := _pct(r.get("target"), "+"):
        parts.append(f"target {target}")
    if stop := _pct(r.get("stop"), "-"):
        parts.append(f"stop {stop}")
    if isinstance(d.get("top_k"), int):
        parts.append(f"best {d['top_k']} a day")
    fields = ["rule"] if parts else []
    if "top_k" in d:
        fields = [*fields, "top_k"]
    rows = d.get("rows")
    if isinstance(rows, list) and (settings := sum(1 for row in rows if _dict(row).get("setting"))):
        parts.append(f"{settings} target, stop and holding-time settings compared")
        fields.append("rows")
    return ("; ".join(parts), ", ".join(fields)) if parts else None


def _data(d: dict) -> Fact | None:
    stocks, fields = d.get("stocks"), []
    parts = []
    if not isinstance(stocks, int):
        stocks = _dict(_dict(d.get("meta")).get("integrity")).get("stocks_in_universe")
        stocks = stocks if isinstance(stocks, int) else _dict(d.get("integrity")).get("stocks_in_universe")
    if isinstance(stocks, int):
        parts.append(f"{stocks} stocks")
        fields.append("stocks")
    universe = _dict(d.get("manifest")).get("Universe")
    if isinstance(universe, str):
        parts.append(universe)
        fields.append("manifest.Universe")
    walk = _dict(d.get("walk_forward_window"))
    if span := _span(walk.get("from"), walk.get("to")):
        parts.append(f"past-test picks from {span[0]} to {span[1]}")
        fields.append("walk_forward_window")
    if isinstance(d.get("ideas_source"), str):
        parts.append(f"stored ideas from {d['ideas_source']}")
        fields.append("ideas_source")
    if _day(d.get("data_to")):
        parts.append(f"prices up to {d['data_to']}")
        fields.append("data_to")
    return (". ".join(parts), ", ".join(fields)) if parts else None


def _costs(d: dict) -> Fact | None:
    if isinstance(d.get("costs"), str):
        return d["costs"], "costs"
    if isinstance(d.get("slippage_bps"), int | float):
        return f"slippage {d['slippage_bps']:g} basis points (hundredths of a percent)", "slippage_bps"
    return None


def _commit(d: dict) -> Fact | None:
    value = _dict(d.get("manifest")).get("Code commit")
    return (value, "manifest.Code commit") if isinstance(value, str) and value else None


def _written(d: dict) -> Fact | None:
    for value, field in (
        (d.get("generated_at"), "generated_at"),
        (_dict(d.get("manifest")).get("Written"), "manifest.Written"),
    ):
        if day := _day(value):
            return day, field
    return None


def _protocol(d: dict) -> Fact | None:
    value = d.get("protocol")
    return (value, "protocol") if isinstance(value, str) and value else None


LINEAGE = (
    ("protocol", "Test plan", _protocol),
    ("model", "Model", _model),
    ("rule", "Trade rule tested", _rule),
    ("data", "Data used", _data),
    ("costs", "Trading costs assumed", _costs),
    ("commit", "Code version (commit)", _commit),
    ("written", "Report written", _written),
)


def _number(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _missing(d: dict) -> list[Fact]:
    out: list[Fact] = []
    if (n := _number(_dict(d.get("model")).get("days_without_score"))) is not None:
        out.append((f"Days with no model score: {n}.", "model.days_without_score"))
    for key in ("track_a", "ideas"):
        if (n := _number(_dict(d.get(key)).get("no_price_data"))) is not None:
            out.append((f"Ideas with no price data: {n}.", f"{key}.no_price_data"))
    coverage = _dict(d.get("coverage"))
    scored, finished = (
        _number(coverage.get("scored_stock_days")),
        _number(coverage.get("finished_stock_days")),
    )
    if scored is not None and finished is not None:
        out.append(
            (f"Stock-days scored: {scored}. Of these, with a finished result: {finished}.", "coverage")
        )
    if (n := _number(_dict(d.get("result")).get("days_dropped_too_few_stocks"))) is not None:
        out.append(
            (f"Days left out because too few stocks had a score: {n}.", "result.days_dropped_too_few_stocks")
        )
    for name, why in _dict(d.get("not_tested")).items():
        out.append((f"Module {name} could not be tested: {why}.", f"not_tested.{name}"))
    return out


def _errors(d: dict) -> list[Fact]:
    out: list[Fact] = []
    failed = _dict(d.get("window")).get("failed_days")
    if isinstance(failed, list):
        days = f" ({', '.join(str(x) for x in failed)})" if failed else ""
        out.append((f"Days that failed to replay: {len(failed)}{days}.", "window.failed_days"))
    if (n := _number(_dict(d.get("ideas")).get("mismatched"))) is not None:
        out.append((f"Stored ideas that could not be reproduced: {n}.", "ideas.mismatched"))
    for field, integrity in (
        ("integrity", d.get("integrity")),
        ("meta.integrity", _dict(d.get("meta")).get("integrity")),
    ):
        integrity = _dict(integrity)
        if (n := _number(integrity.get("duplicate_stock_days"))) is not None:
            out.append((f"Stock-days counted twice: {n}.", f"{field}.duplicate_stock_days"))
        late = integrity.get("folds_whose_model_cutoff_is_missing_or_not_before_the_fold")
        if isinstance(late, list):
            out.append((f"Test windows whose model cut-off was missing or too late: {len(late)}.", field))
    if "uncommitted" in str(_dict(d.get("manifest")).get("Code commit", "")):
        out.append(
            (
                "The report records that there were uncommitted changes when it was made.",
                "manifest.Code commit",
            )
        )
    return out


def _limitations(d: dict) -> list[Fact]:
    out: list[Fact] = []
    for key in ("limitations", "limits"):
        if isinstance(d.get(key), list):
            out += [(x, key) for x in d[key] if isinstance(x, str)]
    for key in ("label", "note"):
        if isinstance(d.get(key), str):
            out.append((d[key], key))
    for field, integrity in (
        ("integrity", d.get("integrity")),
        ("meta.integrity", _dict(d.get("meta")).get("integrity")),
    ):
        if isinstance(_dict(integrity).get("survivorship"), str):
            out.append((integrity["survivorship"], f"{field}.survivorship"))
    return out


def _bullets(text: str, under: re.Pattern | None = None) -> list[str]:
    """The `- ` or numbered bullets of a written report, in plain words; with `under`, only those below a matching heading."""
    out: list[str] = []
    inside, open_ = under is None, False
    for line in text.splitlines():
        if line.startswith("#"):
            inside, open_ = under is None or bool(under.search(line)), False
        elif inside and (mark := _BULLET.match(line)):
            out.append(line[mark.end() :])
            open_ = True
        elif open_ and line.startswith("  ") and line.strip():
            out[-1] += " " + line.strip()
        else:
            open_ = False
    return [_FILE_NAME.sub("", evidence_index._clean(b)) for b in out]


def _read(root: Path, rel: str | None) -> str | None:
    if not rel:
        return None
    try:
        return (root / rel).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _load(root: Path, rel: str) -> dict | None:
    """The run's data file as a mapping; an empty one for a run that only has a written report."""
    text = _read(root, rel)
    if text is None:
        return None
    if not rel.endswith(".json"):
        return {}
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _items(path: str, facts: list[Fact]) -> list[dict]:
    return [{"text": text, "source": f"{path} (field {field})"} for text, field in facts]


def _field(fid: str, label: str, fact: tuple[str, str] | None) -> dict:
    value, source = fact if fact else (None, None)
    return {"id": fid, "label": label, "value": value, "source": source}


def _build(root: Path, run: dict, journal: list[dict]) -> dict[str, Any]:
    path, doc, notes = run["data"], run.get("doc"), run.get("notes")
    if doc == path or not path.endswith(".json"):
        doc = path if not path.endswith(".json") else doc
    out: dict[str, Any] = {
        "id": run["id"],
        "title": run["title"],
        "report": path,
        "state": "ok",
        "note": "",
        "period_from": None,
        "period_to": None,
        "reviewed_verdict": False,
        "lineage": [],
        "missing": [],
        "errors": [],
        "limitations": [],
    }
    data = _load(root, path)
    if data is None:
        out.update(
            state="not_recorded",
            note="Not recorded: the report file is missing or cannot be read on this server.",
        )
    d = data or {}
    text = _read(root, doc)
    period = None
    if found := _period(d):
        span, field = found
        period = (span, f"{path} (field {field})")
    elif (
        text
        and (match := _SPAN.search("\n".join(text.splitlines()[:5])))
        and (span := _span(*match.groups()))
    ):
        period = (span, f"{doc} (opening lines)")
    if period:
        out["period_from"], out["period_to"] = period[0]
    start, end = (date.fromisoformat(out[k]) if out[k] else None for k in ("period_from", "period_to"))
    if trial_seal.touches_seal(start, end):
        out.update(state="withheld", note=trial_seal.SEALED_TEXT)
        return out
    if data is None:
        return out

    out["lineage"] = [
        _field("period", "Days tested", (f"{period[0][0]} to {period[0][1]}", period[1]) if period else None)
    ]
    for fid, label, read in LINEAGE:
        fact = read(d)
        out["lineage"].append(_field(fid, label, (fact[0], f"{path} (field {fact[1]})") if fact else None))
    out["missing"] = _items(path, _missing(d))
    out["errors"] = _items(path, _errors(d))
    out["limitations"] = _items(path, _limitations(d))
    if text:
        out["limitations"] += [
            {"text": b, "source": f"{doc} (its limits section)"} for b in _bullets(text, _LIMIT_HEADING)
        ]
    out["errors"] += [
        {"text": b, "source": f"{notes} (run notes)"}
        for b in _bullets(_read(root, notes) or "")
        if _PROBLEM.search(b)
    ]
    _add_verdict_record(out, path)
    out["limitations"] += [
        {"text": e["text"], "source": f"Research journal {e['id']}"}
        for e in journal
        if e["kind"] == "limitation"
        and e["valid"]
        and not e["withheld"]
        and any(s["path"] in (path, doc) for s in e["sources"])
    ]
    seen: set[str] = set()
    out["limitations"] = [i for i in out["limitations"] if not (i["text"] in seen or seen.add(i["text"]))]
    return out


def _add_verdict_record(out: dict, path: str) -> None:
    """What the reviewed registry records about this run's lineage. Its verdict words stay on the Evidence index."""
    for entry in verdicts.load_registry().get("entries", []):
        if _dict(_dict(entry.get("report_files")).get("json")).get("path") != path:
            continue
        out["reviewed_verdict"] = True
        if entry.get("evidence_commit"):
            tag = (
                f"; test plan tag {entry['tag']} at commit {entry['tag_commit']}"
                if entry.get("tag_commit")
                else ""
            )
            out["lineage"].append(
                _field("saved_in", "Report saved in", (f"commit {entry['evidence_commit']}{tag}", _REGISTRY))
            )
        if note := _dict(entry.get("sample")).get("independence_note"):
            out["limitations"].append({"text": note, "source": _REGISTRY})


def build_runs(root: Path | None = None, runs: list[dict] | None = None) -> dict[str, Any]:
    """The runs for the owner, latest tested period first, undated ones last. `root` is the folder that holds docs/."""
    base = root if root is not None else evidence_root()
    journal = research_journal.build_journal(base)["entries"]
    out = [_build(base, run, journal) for run in (RUNS if runs is None else runs)]
    out.sort(key=lambda r: r["period_to"] or "", reverse=True)
    readable = [r for r in out if r["state"] == "ok"]
    counts = {
        "runs": len(out),
        "unreadable": sum(1 for r in out if r["state"] == "not_recorded"),
        "withheld": sum(1 for r in out if r["state"] == "withheld"),
        "without_commit": sum(
            1 for r in readable if not any(f["id"] == "commit" and f["value"] for f in r["lineage"])
        ),
        "without_limits": sum(1 for r in readable if not r["limitations"]),
    }
    return {"runs": out, "counts": counts, "limits": list(LIMITS)}
