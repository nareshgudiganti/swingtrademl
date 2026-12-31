# ruff: noqa: E501, RUF001 (quotes are kept whole so they can be found in their documents)
"""What each past test asked and what its own report concluded, and the check that no test is left out (V3-A-06).

`RESULTS` holds, per run in `validation_runs.RUNS`: a question, one of `RESULT_WORDS`, and the report's own words behind
it. The word says what that report concluded. It is not a new judgement and says nothing about a model being reliable:
reviewed verdicts stay in their registry. Every quote is checked against its file when read; if one is gone, no result
is shown. Changed only by a reviewed commit.

`problems` compares the evidence folders with this register. A new report, data file or script there must belong to a run
(`validation_runs.RUNS` or `RUN_FILES`) or be named in `NOT_TESTS` with a reason. It cannot find a test nobody wrote down.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

from swing_trade_ml.services import research_journal

_B = "docs/brain/"
_E = _B + "evidence/"
_A = "docs/model-audit/"
_SEP = _E + "early_2026_09/"
_NOTES = _B + "BUILD_NOTES.md"

FAILED, INCONCLUSIVE, MIXED, PASSED, DESCRIBED = "Failed", "Inconclusive", "Mixed", "Passed", "Described only"
#: Failures first: the order in which the results are counted.
RESULT_WORDS = (FAILED, INCONCLUSIVE, MIXED, PASSED, DESCRIBED)

Record = tuple[str, str, list[tuple[str, str]]]  # question, result word, [(file, quote)]


def _grid(days: str) -> Record:
    said = "'Model top' = the best 5 stocks a day by the model's score for that setting."
    return (
        "How do 15 settings of target, stop and holding time compare on these days?",
        DESCRIBED,
        [(f"{_E}horizon_grid_{days}.md", said)],
    )


RESULTS: dict[str, Record] = {
    "fifteen-day-confirm": (
        "Do the 15-day model's best 5 stocks beat buying every stock, and make money after costs?",
        FAILED,
        [
            (
                _E + "wf_v1/walk_forward_2023-07-01_2025-01-31.md",
                "Verdict: No evidence of skill and no profit.",
            )
        ],
    ),
    "fifteen-day-first": (
        "Do the 15-day model's best 5 stocks beat buying every stock?",
        PASSED,
        [
            (
                _E + "walk_forward_2025-10-01_2026-08-15.md",
                "Verdict: skill Beats every-stock by a margin that is unlikely to be luck, in most windows.",
            )
        ],
    ),
    "five-day": (
        "Does the 5-day model pick better stocks than chance, and does its trade rule make money after costs?",
        FAILED,
        [
            (
                _E + "fd_v1/five_day_2023-07-01_2025-01-31.md",
                "5-day verdict: No evidence of skill and no profit for the 5-day strategy.",
            )
        ],
    ),
    "ten-day": (
        "Do the 10-day model's best 5 stocks beat buying every stock, and make money after costs?",
        FAILED,
        [
            (
                _E + "td_v1/ten_day_2023-07-01_2025-01-31.md",
                "Reading: No evidence of skill and no profit.",
            )
        ],
    ),
    "replay": (
        "Replayed as if live, were the Brain's ideas better than random picks?",
        FAILED,
        [
            (
                _E + "asof_replay_2026-07-13_2026-08-14.md",
                "on these 25 days the brain's picks were no better than random picks on the same days.",
            )
        ],
    ),
    "grid-2025-h1": _grid("2025-02-03_2025-06-30"),
    "grid-2025-h2": _grid("2025-08-01_2025-12-31"),
    "grid-2026": _grid("2026-05-01_2026-08-14"),
    "ranking": (
        "Do stocks with a higher score do better on the same day?",
        DESCRIBED,
        [
            (
                _E + "ranking_diag/ranking_diagnostics_2025-02-01_2026-08-15.md",
                "Score ranking diagnostics (development data, not a pass or fail)",
            ),
            (
                _E + "ranking_diag/ranking_diagnostics_2025-02-01_2026-08-15.md",
                "Average daily rank correlation +0.011 over 379 days (lower bound -0.015 using 15-day blocks); positive on 52% of days. Zero means no ranking information.",
            ),
        ],
    ),
    "score-groups": (
        "Do results fall step by step from the best 5 stocks down to ranks 16 to 20?",
        DESCRIBED,
        [
            (
                _E + "scoreboard/s1_2025-02-01_2026-08-15.md",
                "Top 5 beat all eligible stocks in 11 of 20 folds (folds with at least 20 completed Top-5 ideas). Average falls steadily from Top 5 down to ranks 16-20: False.",
            )
        ],
    ),
    "brain-groups": (
        "How did the ideas the Brain approved and blocked turn out?",
        DESCRIBED,
        [
            (
                _E + "scoreboard/s2_2026-07-13_2026-10-31.md",
                "Descriptive only. Approved and blocked ideas are different stocks on different days, so this comparison does not by itself show that the brain improves returns.",
            )
        ],
    ),
    "score-reliability": (
        "When the model gives a score, how often does the idea really reach its target?",
        DESCRIBED,
        [
            (
                _E + "score_reliability.py",
                "Do the model's scores come true? Claimed score vs how often the idea really hit +8% before -4%.",
            )
        ],
    ),
    "baselines": (
        "What does the 15-day rule earn with no model at all?",
        DESCRIBED,
        [(_E + "baselines_15d/baseline_15d.py", "No model is trained or scored.")],
    ),
    "portfolio-replay": (
        "What happens to one shared account that follows the model's past picks?",
        DESCRIBED,
        [
            (
                _E + "portfolio_replay_2025-10-01_2026-09-17.md",
                "With the fix the model's worst fall was 11-14% and the 15% trigger never fired",
            )
        ],
    ),
    "pit-replay": (
        "On one account with the same rules, does the Brain choose stocks better than chance?",
        FAILED,
        [
            (
                _E + "pit_replay/pit_replay.md",
                "so its picks were no better than chance on these days.",
            )
        ],
    ),
    "module-switch": (
        "Which Brain modules change the ideas when they are switched off?",
        INCONCLUSIVE,
        [
            (
                _E + "module_ablation/module_ablation.md",
                "Turning off any other tested module changed nothing on these 25 days.",
            ),
            (
                _E + "module_ablation/module_ablation.md",
                "This does not prove the other modules are useless.",
            ),
        ],
    ),
    "wait-check": (
        "Was the Brain right to wait, and were the ideas it wanted better?",
        MIXED,
        [
            (
                _E + "wait_check/wait_check.md",
                "WAIT was the right call on average (buying anyway averaged -0.40% after costs). The ideas the brain wanted did no better than the ones it waited on.",
            )
        ],
    ),
    "bad-market": (
        "Did the Brain's market banner turn careful in time in falling markets?",
        DESCRIBED,
        [
            (
                _E + "bad_market/bad_market.md",
                "Development data only: a good result here is not evidence; a bad one is a real warning.",
            )
        ],
    ),
    "cost-stress": (
        "Does the model still make money when trading costs more?",
        FAILED,
        [
            (
                _E + "cost_stress/cost_stress.md",
                "the model's average result per trade does not stay above zero (-1.09%); its edge over every stock does not stay above zero (-0.17% a day).",
            )
        ],
    ),
    "pause-check": (
        "Can the pause rules tell a bad strategy from bad luck?",
        FAILED,
        [
            (
                _E + "pause_check/pause_check.md",
                "all three rules read 'consider loosening' - each fires 'often by chance' for a no-skill strategy (over 33% within 12 months).",
            )
        ],
    ),
    "retrain": (
        "Does a model trained on the app's real 15-day question find winners?",
        MIXED,
        [
            (
                _E + "retrain_real_question_20261008.md",
                "The edge is weak and unstable: AUC is about 0.50 in 4 of 5 folds and only clearly useful in the last one.",
            )
        ],
    ),
    "calibrated": (
        "Does adjusting the scores make them mean what they say?",
        MIXED,
        [
            (
                _E + "real_question_calibrated_models_20261009.md",
                "It works better than the old models, but the edge is modest and not steady.",
            )
        ],
    ),
    "weakness": (
        "Does buying after a fall help?",
        INCONCLUSIVE,
        [
            (
                _E + "weakness_experiment_2026-10-12.md",
                "every gap is smaller than its error, there are only 62 weak days, and the first period goes the other way.",
            )
        ],
    ),
    "extra-inputs": (
        "Do delivery share and rank against other stocks improve the model?",
        FAILED,
        [
            (
                _E + "input_and_regime_spike_2026-10-12.md",
                "No variant is clearly better than taking every stock, and none beats it in more than 2 of 5 periods. These inputs do not lift the edge.",
            )
        ],
    ),
    "large-cap-219": (
        "Is any of three 5-day models for large companies usable?",
        FAILED,
        [
            (
                _A + "2026-11-25-219-results.md",
                "No candidate made money after costs. ECONOMIC is FAIL for C1, C2 and C3 in both windows.",
            ),
            (
                _A + "2026-11-25-219-results.md",
                "No candidate beat the average stock out-of-sample. SELECTION is INCONCLUSIVE for all three in the primary window: every range includes zero.",
            ),
        ],
    ),
    "mid-small-d1a": (
        "Does correcting one input (obv_slope) give a usable 5-day model for mid-size or small companies?",
        FAILED,
        [
            (
                _A + "2026-12-03-d1a-results.md",
                "Neither candidate beat every stock, neither beat momentum, and neither made money after costs.",
            ),
            (
                _A + "2026-12-03-d1a-results.md",
                "the combined SELECTION verdict is INCONCLUSIVE for M and for S: the range of the average edge includes zero",
            ),
        ],
    ),
    "patterns-220": (
        "Would a separate model for each chart pattern work better than one shared model?",
        FAILED,
        [
            (
                _A + "2026-12-04-220-per-pattern-breakdown.md",
                "There is no pattern where the shared scorer shows an edge with enough samples to justify a pattern-specific model.",
            )
        ],
    ),
    "early-inputs": (
        "Do sector, market breadth or market fear (VIX) inputs improve the first models?",
        FAILED,
        [
            (
                _SEP + "2026-09-15-ablation-results-recovered.md",
                "sector context, market breadth, and INDIA VIX did not produce a measurable edge, at either cap tier, and no horizon/threshold combination tried produced strong separation.",
            )
        ],
    ),
    "first-barrier-model": (
        "Can a model learn whether a stock reaches +8% before -4%?",
        MIXED,
        [
            (
                _SEP + "2026-09-15-barrier-model-retrain.md",
                "this is evidence of a real if small edge, not evidence of a working trading model yet.",
            )
        ],
    ),
    "delivery-inputs": (
        "Do delivery inputs improve the 15-day model?",
        FAILED,
        [
            (
                _SEP + "2026-09-21-delivery-ablation.md",
                "Delivery % as designed adds nothing to the price model. Do not wire it in.",
            )
        ],
    ),
    "strategy-replay": (
        "Does the whole strategy make money after costs when replayed on past days?",
        FAILED,
        [
            (
                _SEP + "2026-09-21-system-replay.md",
                "In a realistic replay the strategy has no edge after costs.",
            )
        ],
    ),
    "volatility-stops": (
        "Do a target and stop set by each stock's own movement beat the fixed +8% / -4%?",
        FAILED,
        [
            (
                _SEP + "2026-09-21-volatility-label-experiment.md",
                "Volatility-scaled labels do not beat the fixed label.",
            )
        ],
    ),
    "market-labels": (
        "After a day with a cautious market label (M04), did stocks do worse?",
        INCONCLUSIVE,
        [
            (_NOTES, "the spec's caution goes AGAINST this data."),
            (
                _NOTES,
                "Few independent events (9 crash days, 16 unknown days) and a survivor-biased list (today's 49 stocks) — both inflate buy-the-dip results",
            ),
        ],
    ),
    "similar-cases": (
        "Does looking up similar past cases (M05) say what happens next?",
        FAILED,
        [(_NOTES, "similar-case memory does not predict on unseen months.")],
    ),
    "chart-setups": (
        "Does a chart setup (M12) beat any other day?",
        FAILED,
        [
            (_NOTES, "any day 17.6%: pullback 16.7%, breakout 16.4%, tight base 13.0%, breakdown 20.4%"),
            (_NOTES, "So setups carry no weight and are not card lines"),
        ],
    ),
    "delivery-rule": (
        "Does high delivery (M12) come before a rise?",
        MIXED,
        [
            (
                _NOTES,
                'the build book\'s delivery rule ("above average 3 of 5 days") fired on 53% of days with no edge (18.8%), 1.2× fired on 6% and reached 22.3%.',
            )
        ],
    ),
}

#: An older run -> a later test of the same idea. Only where the records themselves connect the two.
LATER = {
    "fifteen-day-first": "fifteen-day-confirm",  # the frozen test that followed it (EXPOSURE-LEDGER.md)
    "volatility-stops": "strategy-replay",  # "Why this disagrees with the earlier +0.22 R 'top 5%' result"
}

#: Planned tests that never ran, and the running trial. No result and no figure; the trial gets no link either.
NOT_FINISHED: list[dict] = [
    {
        "id": "phase-b",
        "title": "Phase B: three ways to choose 15-day ideas",
        "status": "Never run",
        "path": _B + "EXPOSURE-LEDGER.md",
        "quote": "Phase B ran 0 of its 3 candidates.",
    },
    {
        "id": "selection-lab",
        "title": "15-day selection lab",
        "status": "Never run",
        "path": _B + "EXPOSURE-LEDGER.md",
        "quote": "the 15-day selection lab (S0-S2 and S0M-S2M) is NOT started.",
    },
    {
        "id": "sector-5-day",
        "title": "Sector inputs, 5 days (SX5)",
        "status": "Never run",
        "path": _B + "NOVEMBER-COMPLETION-REPORT.md",
        "quote": "Phase B, the lab and SX5 have never run on real data; nothing was trained",
    },
    {
        "id": "sector-10-day",
        "title": "Sector inputs, 10 days (SX10)",
        "status": "Never run",
        "path": _B + "SX5-RUN.md",
        "quote": "SX10 stays deferred; this script has no SX10 mode.",
    },
    {
        "id": "replay-v2",
        "title": "Account replay with every limit, version 2",
        "status": "Never run",
        "path": _E + "pit_replay_v2/PROTOCOL-DRAFT.md",
        "quote": "No code is written and nothing is run until the owner approves it",
    },
    {
        "id": "five-day-trial",
        "title": "5-day paper trial",
        "status": "Running, results sealed",
        "path": None,
        "quote": None,
    },
]

#: Files that belong to a run besides its report, data file and notes: test plans, scripts, raw rows.
RUN_FILES: dict[str, tuple[str, ...]] = {
    "score-reliability": (_E + "score_reliability.py", _E + "score_reliability_rows.json"),
    "baselines": (_E + "baselines_15d/baseline_15d.py",),
    "pit-replay": tuple(
        _E + "pit_replay/" + n for n in ("PROTOCOL.md", "checkpoint_brain.json", "checkpoint_rules_only.json")
    ),
    "module-switch": (_E + "module_ablation/PROTOCOL.md",),
    "wait-check": (_E + "wait_check/PROTOCOL.md", _E + "wait_check/judged_all_modules.json"),
    "bad-market": (_E + "bad_market/PROTOCOL.md",),
    "cost-stress": (_E + "cost_stress/PROTOCOL.md",),
    "pause-check": (_E + "pause_check/PROTOCOL.md",),
    "large-cap-219": (_A + "2026-11-25-219-preregistration.md", _A + "2026-11-25-219-fingerprints.json"),
    "mid-small-d1a": (_A + "2026-12-03-d1a-preregistration.md", _A + "2026-12-03-d1a-fingerprints.json"),
    "delivery-inputs": (_SEP + "scripts/delivery_ablation.py",),
    "strategy-replay": (_SEP + "scripts/system_replay.py",),
    "volatility-stops": (_SEP + "scripts/vol_label_experiment.py",),
    "market-labels": (_E + "m04_labels_vs_outcomes.py",),
    "similar-cases": (_E + "m05_memory_walk_forward.py",),
    "chart-setups": (_E + "m12_setups_vs_any_day.py",),
    "delivery-rule": (_E + "m12_delivery_rules.py",),
}


def _in(folder: str, names: str) -> tuple[str, ...]:
    return tuple(folder + n for n in names.split())


#: reason -> exact files. A whole folder is never named, so a result added later to one of them is caught.
NOT_TESTS: dict[str, tuple[str, ...]] = {
    "The index of the research tools.": _in(_E, "INDEX.md"),
    "An empty form for evidence that was not collected.": _in(_E, "PHASE2_EVIDENCE_TEMPLATE.md"),
    "A deploy, database or backup note.": _in(
        _E, "alembic_local_20261005.md model_artifact_backup.md prod_deploy_20261005.md"
    ),
    "A check of the code, the screens or the paper account, not of a trading idea.": _in(
        _E,
        "bad-data-bugs-severity-2026-10-20.md human-picks-guard-2026-10-22.md lookahead-audit-2026-10-20.md"
        " paper-balance-reconciliation-2026-10-15.md watch_levels_display_20261006.md",
    ),
    "A check of the stored price data.": _in(
        _E,
        "split_check_20261005.md split_contamination_latest.md wider_universe_data_check_2026-10-12.md",
    ),
    "Company events (splits, bonuses, demergers): an audit of the price data and its scripts.": _in(
        _E + "corporate_actions/",
        "FETCH-INSTRUCTIONS.md README.md corporate_actions_audit.md phase_b_anomaly_impact.md sens.json verify49_report.md"
        " audit_scripts/arr.py audit_scripts/build.py audit_scripts/dbcheck.py audit_scripts/known.py"
        " audit_scripts/mk_tables.py audit_scripts/q1.py audit_scripts/scan.py audit_scripts/scan2.py"
        " audit_scripts/scan3.py audit_scripts/show.py phase_b_impact_scripts/phase_b_row_shares.py"
        " phase_b_impact_scripts/phase_b_step_counts.py verify49_scripts/q.py verify49_scripts/q2.py"
        " verify49_scripts/q3.py verify49_scripts/q4.py verify49_scripts/q5.py verify49_scripts/q6.py"
        " verify49_scripts/q7.py verify49_scripts/sens.py",
    ),
    "A list of stocks chosen before a test.": _in(
        _E,
        "lane_universe/lane_universe_v1.json stock_split/stock_split_ev15.json stock_split/stock_split_ev15.md"
        " sl_v1/mid_universe_snapshot.json",
    ),
    "Preparation of the 15-day selection lab, which never ran.": _in(
        _E + "sl_v1/", "EVIDENCE_PLAN_AMENDMENT_SIGNED.md gap_classification.json gap_classification.md"
    ),
    "The plan of a test that never ran.": _in(_E, "pit_replay_v2/PROTOCOL-DRAFT.md"),
    "Preparation of the sector tests (SX5, SX10), which never ran: rows, inputs, hashes and sample sizes.": _in(
        _E + "sector_prep/",
        "apollohosp_mutation_check_v1.md arm_row_counts.json arm_row_counts_v3.json c56_decision_v3.json"
        " exclusion_report_h10.md exclusion_report_h10_v2.md exclusion_report_h5.md exclusion_report_h5_v2.md"
        " feature_audit_53.json feature_manifests_v3.json feature_overlap_v3.json final_hashes_v3.json"
        " final_hashes_v4.json final_hashes_v5.json final_verification_v3.md full_date_parity_sx.json"
        " index_availability_v2.md model2_saved_features_v1.json r37_semantic_drift_v1.json reconciliation_v2.json"
        " reconciliation_v2.md reconciliation_v3.json reconciliation_v3.md sector_coverage_sx.json"
        " sector_coverage_sx_v2.json sector_coverage_sx_v3.json sx_idea_rule_sim_v1.json sx_mde_estar_v1.json"
        " sx_s9_power_v1.json",
    ),
    "A plan, proposal or decision paper about models.": _in(
        _A,
        "2026-11-24-279-approval-table.md 2026-11-24-279-decision-brief.md 2026-11-24-279-requirements-draft.md"
        " 2026-11-24-prediction-provenance-proposal.md 2026-11-25-research-proposal-r4-remaining.md"
        " 2026-12-03-274-final-results-plan.md",
    ),
    "An audit or list of models, inputs and records. It tests no trading idea.": _in(
        _A,
        "2026-11-24-as-built-models-2-16-17.md 2026-11-24-research-candidates-10d-15d.md"
        " 2026-11-24-score-trace-and-obv-slope.md 2026-11-25-280-requirements-vs-as-built.md"
        " 2026-11-25-model-lifecycle-audit.md 2026-12-03-272-input-verification.md"
        " 2026-12-03-325-score-reconciliation.md 2026-12-04-intelligence-gap-analysis.md"
        " 2026-12-04-registry-dead-paths.md 2026-12-04-research-artifact-archive.md"
        " 2026-12-12-model-inputs-by-model.md",
    ),
}

#: The running trial's folder. These files are never opened: only their names are compared.
SEALED_NAMES = _in(_E + "h05/power/", "power_support.json power_support.md")

FOLDERS = (_E, _A)
_KINDS = (".md", ".json", ".py")
_CLAIM = re.compile(r"(?i)\b(?:in)?validated\b|\b(?:un)?proven\b")


def problems(
    root: Path,
    runs: list[dict],
    not_tests: dict[str, Iterable[str]] | None = None,
    sealed: Iterable[str] | None = None,
    extra: dict[str, tuple[str, ...]] | None = None,
    unfinished: list[dict] | None = None,
) -> list[str]:
    """Everything that is wrong with the register, in plain sentences. Empty when it is complete."""
    named = NOT_TESTS if not_tests is None else not_tests
    whole = extra is None  # the real register, not a made-up one
    names_only = SEALED_NAMES if sealed is None else tuple(sealed)
    extra = RUN_FILES if extra is None else extra
    out: list[str] = []
    ids = {r["id"] for r in runs}
    owned = {r[k] for r in runs for k in ("data", "doc", "notes") if r.get(k)}
    owned |= {f for files in extra.values() for f in files}
    aside: set[str] = set()
    for reason, files in named.items():
        for f in files:
            if not reason.strip():
                out.append(f"{f}: named as not a test, without a reason.")
            if f in owned or f in aside:
                out.append(f"{f}: listed twice. A file belongs to one test, or is not a test.")
            aside.add(f)
    known = owned | aside | set(names_only)
    out += [
        f"{f}: listed in the register, but the file is gone."
        for f in sorted(known)
        if not (root / f).is_file()
    ]
    for folder in FOLDERS:
        for path in sorted((root / folder).rglob("*")):
            rel = path.relative_to(root).as_posix()
            if path.suffix.lower() in _KINDS and path.is_file() and rel not in known:
                out.append(
                    f"{rel}: not sorted. If it records a test, add it to validation_runs.RUNS and"
                    " validation_run_register.RESULTS; if not, add it to NOT_TESTS with a reason."
                )
    for r in runs:
        out += [f"{r['id']}: {p}" for p in _record_problems(root, r)]
        later = r.get("later", LATER.get(r["id"]))
        if later is not None and later not in ids:
            out.append(f"{r['id']}: its later test {later} is not in the register.")
    if whole:
        out += [
            f"{rid}: in the register, but not in validation_runs.RUNS."
            for rid in sorted({*RESULTS, *extra} - ids)
        ]
    for item in NOT_FINISHED if unfinished is None else unfinished:
        if item["path"] is not None and not quote_found(root, item["path"], item["quote"]):
            out.append(f"{item['id']}: its quote is not in {item['path']}.")
    return out


def quote_found(root: Path, path: str, quote: str) -> bool:
    clean = research_journal.source_path(path)
    if clean is None:
        return False
    try:
        text = (root / clean).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    return research_journal._plain(quote) in research_journal._plain(text)


def _record_problems(root: Path, run: dict) -> list[str]:
    record = run.get("record", RESULTS.get(run["id"]))
    if record is None:
        return ["no question and no result in validation_run_register.RESULTS."]
    question, word, said = record
    out = []
    if not question.strip():
        out.append("no question.")
    if word not in RESULT_WORDS:
        out.append(f"{word} is not one of: {', '.join(RESULT_WORDS)}.")
    if _CLAIM.search(f"{run['title']} {question}"):
        out.append("our own words may not say validated or proven.")
    if not said:
        out.append("no quote behind the result.")
    for path, quote in said:
        if len(quote) < research_journal.MIN_QUOTE:
            out.append(f"a quote needs at least {research_journal.MIN_QUOTE} characters.")
        elif not quote_found(root, path, quote):
            out.append(f"the quoted words are not in {path}, or it may not be used as a source.")
    return out
