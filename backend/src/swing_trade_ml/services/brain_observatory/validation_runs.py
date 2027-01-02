# ruff: noqa: E501 (plain-English text and file paths)
"""The owner's read-only view of past validation runs (V2-M05-T05).

For each run: its lineage, missing inputs, errors and limitations, each with where it was read from. Sources are the
report files under docs/brain (the folder production mounts read-only), the lineage fields of the reviewed verdict
registry and the research journal's limitation records. Some facts are read from a data file's fields; the ones
written in sentences are reviewed quotes (`validation_run_quotes`), each checked against its file when read. `RUNS`
only says which files make up a run and what to call it.

The screen picks facts out, so what it lacks is "not found by this screen", never "not recorded": the report may
state it. A run's result is what its own report concluded, shown as a reviewed quote (`validation_run_register`,
V3-A-06) that is checked against the file when read; if the quote is gone, no result is shown. No result or verdict field
of a data file is read out, though a quoted limitation or run note can contain figures.

Read only: no database, nothing is run, scored or decided. Verdicts stay in the reviewed registry (Evidence index).
A file in the 5-day lane's sealed evidence is never read, and while the blind trial's seal is on
(`trial_seal.SEALED`) a run whose period reaches a sealed day shows nothing.
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

from swing_trade_ml.ml.promotion import evidence_root
from swing_trade_ml.services import research_journal, trial_seal
from swing_trade_ml.services.brain_observatory import evidence_index, validation_run_register, verdicts
from swing_trade_ml.services.brain_observatory.validation_run_quotes import NOTES, QUOTES

_E = "docs/brain/evidence/"
_A = "docs/model-audit/"
_SOURCE_URL = "https://github.com/nareshgudiganti/swingtrademl/blob/main/"
NO_RESULT = "No result shown"
_REGISTRY = "Reviewed verdict registry (brain_observatory/validation_verdicts.py)"


def _r(rid: str, title: str, data: str, doc: str | None = None, notes: str | None = None) -> dict:
    """One run. `data` is its main record (.json, or .md when there is no data file), `doc` the written report. Names are
    under docs/brain/evidence unless they start with docs/."""
    if doc is None and data.endswith(".json"):
        doc = data[: -len(".json")] + ".md"
    return {
        "id": rid,
        "title": title,
        "data": data if data.startswith("docs/") else _E + data,
        "doc": (doc if doc.startswith("docs/") else _E + doc) if doc else None,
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
    {
        **_r(
            "brain-groups",
            "Brain ideas, apart from model quality",
            "scoreboard/s2_2026-07-13_2026-10-31.json",
        ),
        "period_label": "Stored ideas",
        "period_heading": "Dates of the stored ideas",
    },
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
    _r("large-cap-219", "Three 5-day models for large companies", _A + "2026-11-25-219-results.json"),
    _r("mid-small-d1a", "5-day models for mid-size and small companies", _A + "2026-12-03-d1a-results.json"),
    _r(
        "patterns-220",
        "A separate model for each chart pattern",
        _A + "2026-12-04-220-per-pattern-breakdown.json",
    ),
    _r(
        "early-inputs",
        "First models: sector and market inputs",
        "early_2026_09/2026-09-15-ablation-results-recovered.md",
    ),
    _r(
        "first-barrier-model",
        "First model on the 15-day question",
        "early_2026_09/2026-09-15-barrier-model-retrain.md",
    ),
    _r("delivery-inputs", "Delivery inputs", "early_2026_09/2026-09-21-delivery-ablation.md"),
    _r("strategy-replay", "Replay of the whole strategy", "early_2026_09/2026-09-21-system-replay.md"),
    _r(
        "volatility-stops",
        "Target and stop set by each stock's movement",
        "early_2026_09/2026-09-21-volatility-label-experiment.md",
    ),
    _r("market-labels", "Market labels", "brain_rule_checks_2026-10-02.md"),
    _r("similar-cases", "Similar past cases", "brain_rule_checks_2026-10-02.md"),
    _r("chart-setups", "Chart setups", "brain_rule_checks_2026-10-02.md"),
    _r("delivery-rule", "Delivery rule", "brain_rule_checks_2026-10-02.md"),
]

PARTS = (
    "period",
    "protocol",
    "model",
    "rule",
    "data",
    "costs",
    "commit",
    "written",
    "missing",
    "errors",
    "limitations",
)

LIMITS = [
    "This shows what the screen picked out of each report. It can miss facts: the report is the record.",
    "Nothing is run again, and no fact is worked out from other facts.",
    "It does not judge a run. A result is only what that report concluded; reviewed verdicts are on the Evidence index.",
    "The list of runs is kept in code, so a new report appears after a reviewed code change.",
    "A source is named by its file in the project's documents.",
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
            names = f"named {named[0]} to {named[-1]}" if named else "model names not found by this screen"
            return f"{len(cuts)} training cut-off dates, {cuts[0]} to {cuts[-1]}; {names}", key
    if isinstance(d.get("mid_model_id"), int):
        return f"mid-size stock model number {d['mid_model_id']}", "mid_model_id"
    if _day(d.get("cutoff")):
        return f"trained on data up to {d['cutoff']}; model name not found by this screen", "cutoff"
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
    settings = d.get("settings")
    if isinstance(settings, list) and settings and all(isinstance(x, str) for x in settings):
        return f"settings compared: {'; '.join(settings)}", "settings"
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


def _missing(d: dict, checks: list[Fact]) -> list[Fact]:
    """Inputs the data file says were absent. A recorded zero goes to `checks`: it is not a problem."""
    out: list[Fact] = []

    def count(n: int | None, words: str, field: str) -> None:
        if n is not None:
            (out if n else checks).append((f"{words}: {n}.", field))

    count(
        _number(_dict(d.get("model")).get("days_without_score")),
        "Days with no model score",
        "model.days_without_score",
    )
    for key in ("track_a", "ideas"):
        count(
            _number(_dict(d.get(key)).get("no_price_data")),
            "Ideas with no price data",
            f"{key}.no_price_data",
        )
    coverage = _dict(d.get("coverage"))
    scored, finished = (
        _number(coverage.get("scored_stock_days")),
        _number(coverage.get("finished_stock_days")),
    )
    if scored is not None and finished is not None:
        words = f"Stock-days scored: {scored}. Of these, with a finished result: {finished}."
        (out if finished < scored else checks).append((words, "coverage"))
    count(
        _number(_dict(d.get("result")).get("days_dropped_too_few_stocks")),
        "Days left out because too few stocks had a score",
        "result.days_dropped_too_few_stocks",
    )
    for name, why in _dict(d.get("not_tested")).items():
        out.append((f"Module {name} could not be tested: {why}.", f"not_tested.{name}"))
    for variant, days in _dict(d.get("brain_days")).items():
        for day in days if isinstance(days, list) else []:
            for name, why in _dict(_dict(day).get("modules_dropped")).items():
                words = f"Module {name} did not answer on {_dict(day).get('day')} ({variant} run): {why}."
                out.append((words, f"brain_days.{variant}.modules_dropped"))
    return out


def _errors(d: dict, checks: list[Fact]) -> list[Fact]:
    out: list[Fact] = []

    def count(n: int | None, words: str, field: str) -> None:
        if n is not None:
            (out if n else checks).append((f"{words}: {n}.", field))

    failed = _dict(d.get("window")).get("failed_days")
    if isinstance(failed, list):
        days = f" ({', '.join(str(x) for x in failed)})" if failed else ""
        (out if failed else checks).append(
            (f"Days that failed to replay: {len(failed)}{days}.", "window.failed_days")
        )
    count(
        _number(_dict(d.get("ideas")).get("mismatched")),
        "Stored ideas that could not be reproduced",
        "ideas.mismatched",
    )
    for field, integrity in (
        ("integrity", d.get("integrity")),
        ("meta.integrity", _dict(d.get("meta")).get("integrity")),
    ):
        integrity = _dict(integrity)
        count(
            _number(integrity.get("duplicate_stock_days")),
            "Stock-days counted twice",
            f"{field}.duplicate_stock_days",
        )
        late = integrity.get("folds_whose_model_cutoff_is_missing_or_not_before_the_fold")
        if isinstance(late, list):
            count(len(late), "Test windows whose model cut-off was missing or too late", field)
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
    clean = research_journal.source_path(rel) if rel else None
    if clean is None:
        return None
    try:
        return (root / clean).read_text(encoding="utf-8")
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


def _item(text: str, source: str, problem: bool = False) -> dict:
    return {"text": text, "source": source, "problem": problem}


def _items(path: str, facts: list[Fact]) -> list[dict]:
    return [_item(text, f"{path} (field {field})") for text, field in facts]


def _field(fid: str, label: str, fact: tuple[str, str] | None, problem: bool = False) -> dict:
    value, source = fact if fact else (None, None)
    return {"id": fid, "label": label, "value": value, "source": source, "problem": problem}


def _quoted(root: Path, run: dict) -> list[tuple[str, str, str, bool]]:
    """The run's reviewed quotes as (part, file, words to show, found). A lost quote's words are not shown."""
    out = []
    cache: dict[str, str] = {}
    for part, path, quote in run["quotes"] if "quotes" in run else QUOTES.get(run["id"], []):
        if path not in cache:
            cache[path] = research_journal._plain(_read(root, path) or "")
        words = research_journal._plain(quote)
        if words in cache[path]:
            # A note of ours goes with the file name, outside the quoted words.
            source = f"{path}. {NOTES[quote]}" if quote in NOTES else path
            out.append((part, source, words.strip("| "), True))
        else:
            out.append(
                (
                    part,
                    path,
                    f"A reviewed quote for this run is no longer in {path}. Check the report.",
                    False,
                )
            )
    return out


def _add_result(root: Path, run: dict, out: dict) -> None:
    """The question and the report's own conclusion. One lost quote and no result is shown."""
    if (record := run.get("record", validation_run_register.RESULTS.get(run["id"]))) is None:
        return
    question, word, said = record
    found = _quoted(root, {"quotes": [("result", path, quote) for path, quote in said]})
    lost = [q for q in found if not q[3]]
    out["question"] = question
    out["result_quotes"] = [_item(words, path, not ok) for _, path, words, ok in lost or found]
    if found and not lost:
        out["result"] = out["result_label"] = word


def _add_later(runs: list[dict], built: list[dict]) -> None:
    """Beside an older run, the later test of the same idea, so that an old pass is not read alone."""
    by_id = {r["id"]: r for r in built}
    for run, out in zip(runs, built, strict=True):
        later = by_id.get(run.get("later", validation_run_register.LATER.get(run["id"])))
        if later is None or out["state"] != "ok":
            continue
        out["later_test"] = {"id": later["id"], "title": later["title"], "result": later["result"]}
        if out["result"]:
            failed = later["result"] == "Failed" and out["result"] in ("Passed", "Mixed")
            out["result_label"] += ", a later test failed" if failed else ", see a later test"


def _not_finished(root: Path) -> list[dict]:
    """Planned tests that never ran, and the running trial: a status, never a result."""
    out = []
    for item in validation_run_register.NOT_FINISHED:
        path, quote = item["path"], item["quote"]
        found = path is not None and validation_run_register.quote_found(root, path, quote)
        out.append(
            {
                "id": item["id"],
                "title": item["title"],
                "status": item["status"],
                "quote": quote if found else None,
                "source": path,
                "source_url": _SOURCE_URL + path if path else None,
                "problem": path is not None and not found,
            }
        )
    return out


def _build(root: Path, run: dict, journal: list[dict]) -> dict[str, Any]:
    path, doc, notes = run["data"], run.get("doc"), run.get("notes")
    if not path.endswith(".json"):
        doc = path
    out: dict[str, Any] = {
        "id": run["id"],
        "title": run["title"],
        "report": path,
        "state": "ok",
        "note": "",
        "period_from": None,
        "period_to": None,
        "period_label": run.get("period_label", "Days tested"),
        "reviewed_verdict": False,
        "lineage": [],
        "missing": [],
        "errors": [],
        "limitations": [],
        "checks": [],
        "question": None,
        "result": None,
        "result_label": NO_RESULT,
        "result_quotes": [],
        "later_test": None,
        "source_url": None,
    }
    if research_journal.source_path(path) is None:
        out.update(state="withheld", note="This file may not be used as a source.")
        return out
    data = _load(root, path)
    if data is None:
        out.update(
            state="not_recorded",
            note="Could not be read: the report file is on this server but its contents cannot be used."
            if (root / path).is_file()
            else "Not recorded: the report file is missing on this server.",
        )
    d = data or {}
    text = _read(root, doc)
    quotes = _quoted(root, run) if data is not None else []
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
    spans = (
        []
        if period
        else [(m, q[1]) for q in quotes if q[0] == "period" and q[3] for m in _SPAN.findall(q[2])]
    )
    quoted_span = _span(*spans[0][0]) if len(spans) == 1 else None
    if period or quoted_span:
        out["period_from"], out["period_to"] = period[0] if period else quoted_span
    start, end = (date.fromisoformat(out[k]) if out[k] else None for k in ("period_from", "period_to"))
    if trial_seal.touches_seal(start, end):
        out.update(state="withheld", note=trial_seal.SEALED_TEXT)
        return out
    if research_journal.source_path(doc or path) is not None:
        out["source_url"] = _SOURCE_URL + (doc or path)
    if data is None:
        return out
    _add_result(root, run, out)

    extracted = {"period": (f"{period[0][0]} to {period[0][1]}", period[1]) if period else None}
    for fid, _, read in LINEAGE:
        fact = read(d)
        extracted[fid] = (fact[0], f"{path} (field {fact[1]})") if fact else None
    heading = run.get("period_heading", "Days tested")
    for fid, label in [("period", heading), *((i, name) for i, name, _ in LINEAGE)]:
        rows = [_field(fid, label, extracted[fid])] if extracted[fid] else []
        rows += [
            _field(fid, label, (words, source), not ok) for part, source, words, ok in quotes if part == fid
        ]
        out["lineage"] += rows or [_field(fid, label, None)]

    checks: list[Fact] = []
    out["missing"] = _items(path, _missing(d, checks))
    out["errors"] = _items(path, _errors(d, checks))
    out["checks"] = _items(path, checks)
    out["limitations"] = _items(path, _limitations(d))
    if text:
        out["limitations"] += [
            _item(b, f"{doc} (its limits section)") for b in _bullets(text, _LIMIT_HEADING)
        ]
    for part, source, words, ok in quotes:
        if part in ("missing", "errors", "limitations"):
            out[part].append(_item(words, source, not ok))
    out["errors"] += [
        _item(b, f"{notes} (run notes)") for b in _bullets(_read(root, notes) or "") if _PROBLEM.search(b)
    ]
    _add_verdict_record(out, path)
    out["limitations"] += [
        _item(e["text"], f"Research journal {e['id']}")
        for e in journal
        if e["kind"] == "limitation"
        and e["valid"]
        and not e["withheld"]
        and any(research_journal.source_path(s["path"]) in (path, doc) for s in e["sources"])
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
            out["limitations"].append(_item(note, _REGISTRY))


def build_runs(root: Path | None = None, runs: list[dict] | None = None) -> dict[str, Any]:
    """The runs for the owner, latest tested period first, undated ones last. `root` is the folder that holds docs/."""
    base = root if root is not None else evidence_root()
    journal = research_journal.build_journal(base)["entries"]
    runs = RUNS if runs is None else runs
    out = [_build(base, run, journal) for run in runs]
    _add_later(runs, out)
    out.sort(key=lambda r: r["period_to"] or "", reverse=True)
    unfinished = _not_finished(base)
    readable = [r for r in out if r["state"] == "ok"]
    counts = {
        "runs": len(out),
        "unreadable": sum(1 for r in out if r["state"] == "not_recorded"),
        "withheld": sum(1 for r in out if r["state"] == "withheld"),
        "commit_not_found": sum(
            1 for r in readable if not any(f["id"] == "commit" and f["value"] for f in r["lineage"])
        ),
        "limits_not_found": sum(1 for r in readable if not r["limitations"]),
        "quote_problems": sum(
            i["problem"]
            for r in readable
            for part in ("lineage", "missing", "errors", "limitations", "result_quotes")
            for i in r[part]
        ),
        # Every run is in exactly one of these: a result word (failures first), or no result shown.
        "results": [
            {"result": word, "count": sum(1 for r in out if r["result"] == word)}
            for word in validation_run_register.RESULT_WORDS
        ],
        "no_result": sum(1 for r in out if r["result"] is None),
        "never_run": sum(1 for i in unfinished if i["status"] == "Never run"),
        "running": sum(1 for i in unfinished if i["status"] != "Never run"),
    }
    return {"runs": out, "not_finished": unfinished, "counts": counts, "limits": list(LIMITS)}
