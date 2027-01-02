# ruff: noqa: E501, RUF001 (quotes are kept whole so they can be found in their documents)
"""Reviewed quotes for the past test runs view (V2-M05-T05): facts a report states in its prose.

`validation_runs` reads some fields from a run's data file; the rest is written in sentences. Each entry here is
(part, file, quote). `part` is a lineage id or "missing", "errors" or "limitations". The quote is copied from the file
(bold and code marks and line breaks may be left out) and is checked every time it is read: one that is no longer in
its file is shown as a problem. Changed only by a reviewed commit. A limitation or a correction may contain a figure;
never quote a result or a verdict here: those are in `validation_run_register`.
"""

_B = "docs/brain/"
_E = _B + "evidence/"
_LEDGER = _B + "EXPOSURE-LEDGER.md"
_AUDIT = _B + "AUDIT-2026-10-13.md"
_WF = _E + "wf_v1/walk_forward_2023-07-01_2025-01-31.md"
_WF1 = _E + "walk_forward_2025-10-01_2026-08-15.md"
_FD = _E + "fd_v1/five_day_2023-07-01_2025-01-31.md"
_REPLAY = _E + "asof_replay_2026-07-13_2026-08-14.md"
_RANK = _E + "ranking_diag/ranking_diagnostics_2025-02-01_2026-08-15.md"
_S1 = _E + "scoreboard/s1_2025-02-01_2026-08-15.md"
_S2 = _E + "scoreboard/s2_2026-07-13_2026-10-31.md"
_RELY = _E + "score_reliability.py"
_BASE = _E + "baselines_15d/baseline_15d.py"
_PORT = _E + "portfolio_replay_2025-10-01_2026-09-17.md"
_PIT = _E + "pit_replay/pit_replay.md"
_PITP = _E + "pit_replay/PROTOCOL.md"
_MOD = _E + "module_ablation/module_ablation.md"
_MODP = _E + "module_ablation/PROTOCOL.md"
_WAIT = _E + "wait_check/wait_check.md"
_BAD = _E + "bad_market/bad_market.md"
_PAUSE = _E + "pause_check/pause_check.md"
_RETRAIN = _E + "retrain_real_question_20261008.md"
_CAL = _E + "real_question_calibrated_models_20261009.md"
_WEAK = _E + "weakness_experiment_2026-10-12.md"
_INPUT = _E + "input_and_regime_spike_2026-10-12.md"
_A = "docs/model-audit/"
_R219 = _A + "2026-11-25-219-results.md"
_D1A = _A + "2026-12-03-d1a-results.md"
_R220 = _A + "2026-12-04-220-per-pattern-breakdown.md"
_SEP = _E + "early_2026_09/"
_EARLY = _SEP + "2026-09-15-ablation-results-recovered.md"
_BARRIER = _SEP + "2026-09-15-barrier-model-retrain.md"
_DELIV = _SEP + "2026-09-21-delivery-ablation.md"
_SYSTEM = _SEP + "2026-09-21-system-replay.md"
_VOL = _SEP + "2026-09-21-volatility-label-experiment.md"
_NOTES = _B + "BUILD_NOTES.md"

_WF_COSTS = ("costs", "15 trading days, costs and slippage included.")
_F13 = "Cost model and baselines are decent but miss size-dependent slippage, the live trailing stop, tax, and a NIFTY buy-and-hold baseline."


def _grid(half: str) -> list[tuple[str, str, str]]:
    path = f"{_E}horizon_grid_{half}.md"
    return [
        ("rule", path, "no half-out; entry at the next open."),
        ("costs", path, "Costs and slippage included; no half-out; entry at the next open."),
    ]


#: {quote: note}: our own words beside a quote that is unclear or out of date on its own. The quote is never changed.
NOTES: dict[str, str] = {
    "Days from 2026-10-14 on are sealed: counts only, never a result.": "Note, 2027-01-02: this was true when the report was written; the seal was taken off on 2026-11-11.",
    "The old artifacts are not on the local disk, so this comparison uses the numbers stored in each model's record, not a fresh re-score.": "Note: the old artifacts are the saved files of the earlier models.",
    "Nothing is proven. B and B5 are above the baseline in most periods that had weak days, but every gap is smaller than its error, there are only 62 weak days, and the first period goes the other way.": "Note: B is every stock on days when the market was weak; B5 is the model's best 5 stocks on those days.",
}

QUOTES: dict[str, list[tuple[str, str, str]]] = {
    "fifteen-day-confirm": [
        (_WF_COSTS[0], _WF, _WF_COSTS[1]),
        ("limitations", _WF, "This is not a drawdown: layer 1 has no account simulation."),
        ("limitations", _AUDIT, _F13),
    ],
    "fifteen-day-first": [
        (_WF_COSTS[0], _WF1, _WF_COSTS[1]),
        ("limitations", _AUDIT, _F13),
    ],
    "five-day": [
        ("costs", _FD, "costs and slippage. Target and stop on the same day count as the stop."),
        (
            "missing",
            _FD,
            "Rules only | missing: waits for tv7 to name the official 'rules only' yardstick (D5)",
        ),
    ],
    "ten-day": [],
    "replay": [
        ("rule", _REPLAY, "It tests the model score at the 60% buy level, scored without any look-ahead"),
        (
            "missing",
            _REPLAY,
            'The risk gate in a replay reads today\'s portfolio, so all 561 ideas were "blocked by the risk check" and the portfolio track is empty.',
        ),
        (
            "limitations",
            _REPLAY,
            "It does not test the whole brain. M05 memory, M06 combiner and M12 stock brain are in shadow and not part of this.",
        ),
    ],
    "grid-2025-h1": _grid("2025-02-03_2025-06-30"),
    "grid-2025-h2": _grid("2025-08-01_2025-12-31"),
    "grid-2026": _grid("2026-05-01_2026-08-14"),
    "ranking": [
        ("rule", _RANK, "Same rule and costs as wf-protocol-v1."),
        ("costs", _RANK, "Same rule and costs as wf-protocol-v1."),
        ("limitations", _RANK, "Score ranking diagnostics (development data, not a pass or fail)"),
        ("limitations", _RANK, "Nothing was retrained or tuned. The confirmation sample is not used."),
    ],
    "score-groups": [
        (
            "rule",
            _S1,
            "15-day rule: enter at the next open, +8% / -4%, half out at +5%, 15 trading days, costs and slippage.",
        ),
        ("costs", _S1, "half out at +5%, 15 trading days, costs and slippage."),
        ("limitations", _S1, "#12 survivorship, today's sector map, no corporate-action table: known limits"),
        (
            "limitations",
            _S1,
            "Development-data diagnostics only. They change no threshold, pass rule or the Phase B schedule",
        ),
    ],
    "brain-groups": [
        (
            "rule",
            _S2,
            "Same trade assumptions as S1 (next open, +8% / -4%, half out at +5%, 15 days, costs).",
        ),
        (
            "costs",
            _S2,
            "Same trade assumptions as S1 (next open, +8% / -4%, half out at +5%, 15 days, costs).",
        ),
        ("missing", _S2, "blocked: risk check (replay used today's account - an artifact of replays)"),
        ("limitations", _S2, "Days from 2026-10-14 on are sealed: counts only, never a result."),
    ],
    "score-reliability": [
        ("period", _LEDGER, "| 2025-10-01 to 2026-08-15 | First walk-forward; score reliability |"),
        (
            "model",
            _RELY,
            "each fold trains a model that knows outcomes only up to its cutoff, scores the unseen days after it",
        ),
        ("rule", _RELY, "Claimed score vs how often the idea really hit +8% before -4%."),
    ],
    "baselines": [
        ("period", _LEDGER, "| 2022-06-24 to 2023-06-30 (49 large + 14 mid stocks) |"),
        ("costs", _BASE, "half out at +5% and Zerodha-checked costs"),
        ("limitations", _BASE, "No model is trained or scored. The held-back 129 stocks are never loaded."),
    ],
    "portfolio-replay": [
        ("rule", _PORT, "13 windows, 49 stocks, 1155 daily picks (top 5 a day)."),
        (
            "missing",
            _PORT,
            "No market-mode history exists for these days, so every day is NORMAL (top 5 a day, full size).",
        ),
        (
            "errors",
            _PORT,
            "Correction (2026-10-12). An earlier version of this file (commit d7f2a7e) reported worst falls of 25-35%.",
        ),
        (
            "errors",
            _PORT,
            "That was wrong, for two reasons: (1) cash from selling half a position was only credited when the whole position closed, so equity was understated while a trade was open;",
        ),
        (
            "errors",
            _PORT,
            "(2) the local .env sets the drawdown halt to 20%, not the settled 15%, and the simulator read it. Both are fixed;",
        ),
    ],
    "pit-replay": [
        (
            "rule",
            _PIT,
            "Every account has the same start money, days, next-open fills, exits (+8% / -4%, half at +5%, 15 days), costs and limits.",
        ),
        (
            "errors",
            _PIT,
            "Run note: the rules-only runs dropped M02 on 1 day and M14 on 1 day (slow machine; their fallbacks answered). The brain runs dropped nothing.",
        ),
        (
            "limitations",
            _PITP,
            "The local .env of the main checkout overrides some settings (for example the buy level); by the secrets rule it was not read, so this run uses the code defaults.",
        ),
    ],
    "module-switch": [
        ("rule", _MODP, "liked ideas' result after costs (strict rule)."),
        (
            "errors",
            _MODP,
            'The rule then read M08 as "adds nothing", which is wrong. The reading now also looks at the liked ideas (added / dropped).',
        ),
    ],
    "wait-check": [
        (
            "rule",
            _WAIT,
            "Every stock-day scored as if it had been bought: next-day open, +8% / -4%, half out at +5%, 15 days, after costs.",
        ),
        ("costs", _WAIT, "half out at +5%, 15 days, after costs."),
        ("data", _WAIT, "Whole-brain replay 2026-07-13 to 2026-08-14 (the ps1 'all modules' run)."),
        ("missing", _WAIT, "AVOID: never said in this replay, nothing to judge."),
    ],
    "bad-market": [
        ("period", _LEDGER, "| 2024-08 to 2026-05 (5 bad-market windows) |"),
        (
            "model",
            _BAD,
            "One model per window, trained before the report period starts, so it is older by the end.",
        ),
        ("rule", _BAD, "account, model's best 5 a day: with the banner vs always NORMAL"),
        (
            "missing",
            _BAD,
            "FII flows have no local history before 28 Sep 2026, so the FII rule (which only adds caution) is off",
        ),
    ],
    "cost-stress": [
        ("period", _LEDGER, "| 2023-07-01 to 2025-01-31; 2026-07-13 to 2026-08-14 |"),
    ],
    "pause-check": [
        (
            "rule",
            _PAUSE,
            "Every idea is scored with the settled rule (next-day open, +8% / -4%, half out at +5%, 15 trading days, real costs).",
        ),
        ("costs", _PAUSE, "half out at +5%, 15 trading days, real costs)."),
        ("model", _PAUSE, "both windows reused the stored wf_h15_* models (21 and 12 folds, none trained)"),
    ],
    "retrain": [
        ("period", _RETRAIN, "chronological 80/20 final split (test = roughly Oct 2025 to Aug 2026)."),
        (
            "model",
            _RETRAIN,
            "Saved as NEW names real15d_raw_20261008:v1 and real15d_cal_20261008:v1, status TRAINED.",
        ),
        ("data", _RETRAIN, "watchlisted symbols (49), 47,606 rows."),
        ("rule", _RETRAIN, 'Question trained: "does the stock touch +8% before -4% within 15 trading days?"'),
        ("missing", _RETRAIN, "tier models (mid/small cap) were not retrained here."),
    ],
    "calibrated": [
        ("period", _CAL, "Test window for all tables: 2025-11-02 to 2026-08-16."),
        (
            "model",
            _CAL,
            "swing_classifier_barrier_cal, swing_classifier_midcap_barrier_cal, swing_classifier_smallcap_barrier_cal (local model ids 33, 34, 35).",
        ),
        ("data", _CAL, "Same stock lists as the earlier raw barrier models (51 / 150 / 104 stocks)."),
        (
            "rule",
            _CAL,
            "Label: +8% reached before -4%, within 15 trading days (same-day touch of both counts as the stop; no result by day 15 counts as a miss).",
        ),
        ("costs", _CAL, "costs, slippage and the half-out at +5% are not part of these hit rates."),
        (
            "missing",
            _CAL,
            "The old artifacts are not on the local disk, so this comparison uses the numbers stored in each model's record, not a fresh re-score.",
        ),
    ],
    "weakness": [
        ("period", _WEAK, "the same five test periods (Aug 2024 to Aug 2026, 438 trading days)."),
        ("model", _WEAK, "Models trained only on outcomes known by each period's cutoff."),
        ("rule", _WEAK, "15 trading days, +8% target, -4% stop, entry at the next open"),
        ("data", _WEAK, "Same for every strategy: 49 watchlist stocks"),
        ("costs", _WEAK, "real costs and slippage, no half-out"),
        (
            "limitations",
            _WEAK,
            "The 30% line came from the earlier look at the same data, so it is NOT out-of-sample.",
        ),
        (
            "limitations",
            _WEAK,
            "Nothing is proven. B and B5 are above the baseline in most periods that had weak days, but every gap is smaller than its error, there are only 62 weak days, and the first period goes the other way.",
        ),
        ("limitations", _WEAK, "The limit is days, not stocks: weak-market days are the sample."),
    ],
    "extra-inputs": [
        (
            "period",
            _LEDGER,
            "| 2024-08 to 2026-08 (five periods) | Extra inputs (delivery %, ranks) and market-mood tests |",
        ),
        ("model", _INPUT, "Models trained only on outcomes known by each cutoff."),
        ("rule", _INPUT, "15 trading days, +8% target, -4% stop, entry at the next open"),
        ("data", _INPUT, "Throwaway scripts, local database, 49 watchlist stocks"),
        ("costs", _INPUT, "real costs and slippage, no half-out."),
        ("limitations", _INPUT, "Throwaway scripts, local database, 49 watchlist stocks"),
        (
            "limitations",
            _INPUT,
            "Treat as direction, not proof: five test periods, overlapping 15-day outcomes, one model per period.",
        ),
        (
            "limitations",
            _INPUT,
            "Cautions: 69 days in the best bucket, overlapping outcomes, and one market cycle.",
        ),
    ],
    "large-cap-219": [
        (
            "period",
            _R219,
            "W_FULL: secondary, walk-forward from 2024-01-01 (signals 2024-01-01 to 2026-08-27, 11 runs of 60)",
        ),
        ("rule", _R219, "per trade under the +2% / −4% / 5-session rule after costs"),
        ("protocol", _R219, "Pre-registration: 2026-11-25-219-preregistration.md;"),
        (
            "data",
            _R219,
            "W_M2: primary, model 2's held-out period (signals 2025-10-28 to 2026-07-21, 3 runs of 60)",
        ),
        ("data", _R219, "fixed list of 52 of today's large caps, survivors by construction"),
        (
            "costs",
            _R219,
            "10 bps per side, taxes, Rs 15.93 per sell (~44 bps round trip); stress (+30 bps per side, charges x2) reported only",
        ),
        (
            "commit",
            _R219,
            "from commit 4ca29e55 (pre-registration pushed in that commit, before any training).",
        ),
    ],
    "mid-small-d1a": [
        (
            "period",
            _D1A,
            "walk-forward from 2024-01-01, signals 2024-01-01 to 2026-08-27, 11 runs; 97,422 pool trades",
        ),
        ("rule", _D1A, "the +2% / -4% rule needs a hit rate of roughly 77% / 79% to break even"),
        ("protocol", _D1A, "the pre-registration 2026-12-03-d1a-preregistration.md"),
        ("data", _D1A, "fixed lists of 148 mid and 102 small caps from today's local strategy lists"),
        ("costs", _D1A, "slippage 10 / 20 / 25 bps per side large / mid / small, taxes, Rs 15.93 per sell"),
        ("commit", _D1A, "(read-only session, SELECT only) from commit 04359a8d"),
    ],
    "patterns-220": [
        ("period", _R220, "(primary: 3 runs, 180 signal days, signals 2025-10-28 to 2026-07-21)"),
        ("model", _R220, "C1 = model 2 as served (W_M2 only; in-sample in W_FULL, not used there)."),
        ("rule", _R220, "reference trade rule (+2% / -4% / 5 sessions, h05_rules.simulate_trade)"),
        ("data", _R220, "the fixed 52 large caps, survivors by construction"),
        ("costs", _R220, "Same 52 large caps, calendar, costs (~44 bps)"),
        (
            "missing",
            _R220,
            "Breakout, base and breakdown: 0 to 8 days and 0 to 12 picks in A, and 0 to 2 days in B.",
        ),
        (
            "limitations",
            _R220,
            'W_M2 has only 180 signal days (3 runs); C1 is "held out, not blind" (as in #219).',
        ),
    ],
    "early-inputs": [
        (
            "rule",
            _EARLY,
            'scored on the old "was the close higher at the horizon" question, not "+X% before −Y%".',
        ),
        ("data", _EARLY, "same 47-symbol large-cap universe, same label (5-day horizon, +2% threshold)"),
        ("missing", _EARLY, "Three of the seven .joblib files are no longer on disk;"),
        ("missing", _EARLY, "no marketonly-alone variant for mid-cap"),
        (
            "limitations",
            _EARLY,
            "Whether the same features help under the barrier label — untested; the ablation was never re-run after 1.2.",
        ),
    ],
    "first-barrier-model": [
        (
            "model",
            _BARRIER,
            "swing_classifier_barrier, swing_classifier_midcap_barrier, swing_classifier_smallcap_barrier",
        ),
        ("rule", _BARRIER, "(+8% before −4%, within 15 trading days)"),
        ("data", _BARRIER, "399,321 daily candles, 324 instruments, Aug 2021–Sep 2026"),
        ("limitations", _BARRIER, "Does not answer: whether it beats the endpoint models it shadows."),
    ],
    "delivery-inputs": [
        ("period", _DELIV, "Rows restricted to those with delivery history (Sep 2022 - Aug 2026)"),
        ("rule", _DELIV, "barrier-label model (+8% before -4%, 15 trading days)"),
        ("data", _DELIV, "Universe: each tier's production symbol list."),
        (
            "missing",
            _DELIV,
            "Bulk/block deals and FII/DII: no history yet (NSE publishes only the latest day)",
        ),
    ],
    "strategy-replay": [
        (
            "period",
            _SYSTEM,
            "5 expanding walk-forward windows (about 8 months each, May 2023 - Aug 2026)",
        ),
        ("model", _SYSTEM, "train LightGBM only on data that ended before the window (label-purged)"),
        ("rule", _SYSTEM, "+8% / -4% levels, exit on confidence <= 0.35, account-size limits"),
        ("costs", _SYSTEM, "Stress case: 35 bps slippage instead of 5 (standing in for next-open gaps)."),
        ("limitations", _SYSTEM, "Survivorship: the symbol lists are today's production watchlists."),
        (
            "limitations",
            _SYSTEM,
            "Sector cap, cash floor and regime-based deployable percentage are not replayed. 5 windows only.",
        ),
    ],
    "volatility-stops": [
        ("rule", _VOL, "Target is always 2 x stop."),
        ("costs", _VOL, "estimated round-trip costs (~0.32% incl. slippage and the flat depository fee)"),
        (
            "limitations",
            _VOL,
            '"Top 5% of the fold" uses the fold\'s own score distribution; live trading uses a fixed confidence threshold. Mild look-ahead in the cut-off choice.',
        ),
        (
            "limitations",
            _VOL,
            "Only 5 folds over ~4 years; fold results vary a lot (individual folds are negative).",
        ),
    ],
    "market-labels": [
        ("period", _NOTES, "by market label (Aug 2021–Sep 2026)"),
        ("rule", _NOTES, "Watch-list stocks, +8% before −4% in 15 trading days, by market label"),
    ],
    "similar-cases": [
        ("data", _NOTES, "46 months, 46,109 stock-days, walk-forward (only cases known before each month)"),
        ("limitations", _NOTES, "the keys are too coarse to tell stocks apart."),
    ],
    "chart-setups": [
        ("rule", _NOTES, "5 years of watch-list stocks, +8% before −4% in 15 trading days"),
    ],
    "delivery-rule": [
        ("rule", _NOTES, "5 years of watch-list stocks, +8% before −4% in 15 trading days"),
    ],
}
