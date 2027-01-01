# Exposure ledger — which dates have been looked at

**Why this exists (audit F-18).** A test period only proves something if nobody looked at its results
before the test. Once results from a period have been seen, or used to choose a model, input, rule or
threshold, that period is **development data** for good. This file records every such use, so a clean
("held-out") period can be named honestly.

**Rule for adding to it.** Before an experiment, add one row: the dates, what was looked at, and what it
decided. Add the row even if the result was "no change". Never delete a row.

Dates are IST trading days. "Outcomes" means trade results (did a pick hit target or stop).

## Local data (development database)

Local daily candles: 2021-08 to **2026-09-07** for the 49 watchlist stocks (306 stocks in all).
INDIA VIX and 16 NIFTY sector indices run to 2026-09-09 (context only, no stock outcomes).

| Dates | Looked at | Used for / decided | Date of use | Source |
|---|---|---|---|---|
| 2021-08 to 2026-09 (all history) | Model training, features, M04 situation labels, M05 memory, M12 setups and delivery rules | Built the models and rules; M12 "breakdown" kept out of avoid rules | Sept – Oct 2026 | `ml/train.py`, `docs/brain/evidence/m04_*.py`, `m05_*.py`, `m12_*.py` |
| 2023-05 to 2025-04 | 5-fold walk-forward of the barrier label (hit rate, AUC per fold) | Chose the +8% / -4% / 15-day label (already the settled rule) | 2026-10-08 | `retrain_real_question_20261008.md` |
| **2023-07-01 to 2025-01-31** | **Frozen walk-forward confirmation (wf-protocol-v1), run once** | **Verdict: fail on skill and on profit.** Period is now spent. | 2026-10-12 | `wf_v1/` |
| 2024-08 to 2026-08 (five periods) | Extra inputs (delivery %, ranks) and market-mood tests | Decided **not** to add those inputs | 2026-10-12 | `input_and_regime_spike_2026-10-12.md` |
| 2024-08 to 2026-08 (five periods) | Buying after weakness (Experiment A) | Nothing adopted (inside the error) | 2026-10-12 | `weakness_experiment_2026-10-12.md` |
| 2025-02-03 to 2025-06-30 | Horizon grid (15 target/stop/holding settings) | Confirmed +8 / -4 / 15 days as least bad; nothing changed | 2026-10-12 | `horizon_grid_2025-02-03_*` |
| 2025-08-01 to 2025-12-31 | Horizon grid | Same | 2026-10-12 | `horizon_grid_2025-08-01_*` |
| 2026-05-01 to 2026-08-14 | Horizon grid | Same | 2026-10-12 | `horizon_grid_2026-05-01_*` |
| 2025-02-01 to 2026-08-15 | Ranking diagnostics (does the score rank stocks) | Found no ranking; the 0.8+ score band looked positive (after looking, so not evidence) | 2026-10-12 | `ranking_diag/` |
| 2025-10-01 to 2026-08-15 | First walk-forward; score reliability | Display of "what a score really meant" on idea cards | 2026-10-11 / 12 | `walk_forward_2025-10-01_*`, `score_reliability*` |
| 2025-10-01 to 2026-09-17 | Portfolio replay of walk-forward picks | Drawdown policy comparison; 15% halt kept | 2026-10-12 | `portfolio_replay_*` |
| 2025-11-02 to 2026-08-16 | Calibrated model reliability (held-out window of that training run) | Calibration shown for mid and small caps | 2026-10-09 | `real_question_calibrated_models_20261009.md` |
| 2026-07-13 to 2026-08-14 | As-of brain replay; trial-journal replay demo | Model picks no better than random; tool demo only | 2026-10-11 / 13 | `asof_replay_*`; audit session |
| 2021-08 to 2026-08-14 (49 stocks) | Label vs next-open entry agreement (F-06) | No change; effect small | 2026-10-13 | `AUDIT-2026-10-13.md` F-06 |
| 2021-08 to 2026-09 (306 stocks) | Large one-day moves (F-07) | Classification only; no rule changed | 2026-10-13 | `AUDIT-2026-10-13.md` F-07 |
| 2023-07-01 to 2025-01-31; 2026-07-13 to 2026-08-14 | ps3 cost stress: walk-forward picks and stored replay ideas re-scored at 2x charges and fills 0.3% worse (both periods already spent) | Diagnostic only; nothing changed (protocol ps3-cost-stress-v1) | 2026-10-20 | `cost_stress/` |
| 2024-08 to 2026-05 (5 bad-market windows) | ps2 bad-market test: replayed banner timing and one account with vs without the banner, model picks per window | Diagnostic only; nothing changed (protocol ps2-bad-market-v1) | 2026-10-20 | `bad_market/` |
| 2026-07-13 to 2026-08-14 | ps1 module on/off: whole-brain replays with one module left out at a time, liked ideas scored | Diagnostic only; nothing changed (protocol ps1-module-ablation-v1). Result 2026-10-21: only M08 changed which ideas were wanted; M07 off safe; others changed nothing (replay cannot see the day's account, needs ps12) | 2026-10-20 | `module_ablation/` |
| 2026-07-13 to 2026-08-14 | ps11 WAIT / AVOID check: every stock-day of the ps1 whole-brain replay scored as if bought, grouped by the brain's word | Diagnostic only; nothing changed (protocol ps11-wait-check-v1) | 2026-10-21 | `wait_check/` |
| 2026-07-13 to 2026-09-04 (decisions to 08-14, then 15 settle days) | ps12 point-in-time replay: one account each for the brain, rules only, model only, 200 random accounts, NIFTY and cash, on identical rules; plus a 2-day smoke check of ps1 on this replay (base and M14) | Diagnostic only; nothing changed (protocol ps12-pit-replay-v1) | 2026-10-21 | `pit_replay/` |
| 2022-01-03 to 2026-09-07 (decisions to 2026-08-14; walk-forward picks 2023-07-01 to 2025-01-31 and 2025-10-01 to 2026-08-15) | A8 pause-number check: random and edge-weighted picks on real days, every-stock monthly averages, walk-forward model picks, accounts with the 15% halt | Diagnostic only; the provisional pause numbers are not changed here, owner decides (protocol pause-check-v1) | 2026-10-22 | `pause_check/` |
| 2023-07-01 to 2025-01-31 (49 stocks) | fd-protocol-v1 layer 1, 2023-07-01 to 2025-01-31: 5-day model (endpoint label) and prod trade rule, best 5 and prod buy rule, benchmarks; run once | FAIL — fd-protocol-v1 Layer 1 did not pass its predictive-skill or economic-value gates. No 5D forward-shadow lane is authorized. Results preserved; no tuning or rerun. | 2026-10-26 | `fd_v1/five_day_2023-07-01_2025-01-31.md` |
| 2023-07-01 to 2025-01-31 (49 stocks) | td-protocol-v1 history gate, 2023-07-01 to 2025-01-31: 10-day model, barrier label +6% / -3.5%, best 5 a day, benchmarks; run once | Owner's decision: to be written after reading | 2026-11-02 | `td_v1/ten_day_2023-07-01_2025-01-31.md` |
| 2022-06-24 to 2023-06-30 (49 large + 14 mid stocks) | 15-day baselines before the lab window: every eligible stock, random 5, strongest risers, label share, by market type, at +8% / -4% / 15 days with costs. No model trained or scored. Lab window 2023-07-01 onward: counts of qualifying stocks per day only, no returns | Readiness note for the 15-day lab; nothing decided or changed | 2026-11-03 | `docs/superpowers/specs/2026-11-03-15d-baseline-and-readiness.md` |
| 2023-07-01 to 2025-01-31 (49 stocks) | Owner decision on the td-protocol-v1 10-day history gate (the row dated 2026-11-02 above, which still says "to be written after reading"; that row is left as it was). Result recorded in `td_v1/`: the gate FAILED, about -0.34% per trade over 1,980 ideas, and the picks beat every-stock in only 8 of 21 folds | Decision: 10D is deferred. No retrain, no td-protocol-v2, and no 10D slot unless there is a new hypothesis and an owner-approved protocol. Nothing was looked at beyond what the 2026-11-02 row already covers; no new period was opened. Owner approval 2026-12-04 (IST) | 2026-12-04 | `td_v1/` (`docs/brain/evidence/td_v1/`); `ten_day_2023-07-01_2025-01-31.md` |
| 15-day Phase B (candidates B1-B3); no data period looked at | The Phase B record (`PHASE_B_RESULT.json` plus the annotated tag `phase-b-result`) had to exist by 2026-12-04 23:59:59 IST (`PHASE_B_DEADLINE` in `brain/selection_lab_start.py`). Phase B ran 0 of its 3 candidates. The deadline expires at 23:59 IST today (2026-12-04) and will not be met | Result: the 15-day selection lab (S0-S2 and S0M-S2M) is NOT started. The start guard is unchanged and was not bypassed. Any future 15-day lab needs a separately approved amendment. #224 and #225 are parked by the owner. No outcomes were seen, so no period became development data from this row | 2026-12-04 | `brain/selection_lab_start.py`; `docs/architecture/CURRENT-STATE.md` |
| 2024-01-01 to 2026-08-27 (52 large stocks; main window 2025-10-28 to 2026-07-21; training from 2021-08) | **Added late, 31 Dec 2026.** #219: three 5-day large-cap candidates and momentum five, against every stock and after costs | Profit FAIL for all three, selection INCONCLUSIVE. No candidate went further. All dates were already development data, so no clean period was lost | 2026-11-25 | `docs/model-audit/2026-11-25-219-results.md` |
| 2024-01-01 to 2026-08-27 (148 mid and 102 small stocks; main windows 2025-11-14 to 2026-08-06 and 2025-11-21 to 2026-08-13; training from 2021-08) | **Added late, 31 Dec 2026.** D1-A (#272): one mid-cap and one small-cap 5-day candidate with one consistent `obv_slope` | Profit FAIL for both, selection INCONCLUSIVE. No candidate went further. All dates were already development data, so no clean period was lost | 2026-12-03 | `docs/model-audit/2026-12-03-d1a-results.md` |
| 2024-01-01 to 2026-08-27 (52 large stocks; main window 2025-10-28 to 2026-07-21) | **Added late, 31 Dec 2026.** #220: the #219 picks and every stock, split by chart pattern | No pattern shows a usable edge; one shared scorer is kept. All dates were already development data, so no clean period was lost | 2026-12-04 | `docs/model-audit/2026-12-04-220-per-pattern-breakdown.md` |
| 2025-02-01 to 2026-08-15; 2026-07-13 to 2026-10-31 | **Added late, 2027-01-01.** Scoreboards. S1: results of the best 5, ranks 6 to 10, 11 to 15 and 16 to 20, and every eligible stock (49 stocks, 20 folds). S2: 561 stored Brain ideas its checks had blocked; none was approved. Days from 2026-10-14 showed counts only | Descriptive only; no rule, threshold or model changed. Every day is development data by other rows too, except 2026-10-10 to 2026-10-13, which no row covered: read those as used from here | 2026-10-26 (day committed) | `scoreboard/` |

**Conclusion for local data:** every period up to 2026-09-07 is development data. There is no untouched
local period.

## Production data (only on the server)

Prod candles continue to the latest trading day (2026-10-12 when this was written).

| Dates | Looked at | Used for / decided | Date of use | Source |
|---|---|---|---|---|
| 2026-09-25 to 2026-10-09 | Brain decisions and their outcomes (519 scored); v1 ideas since 09-28 (121) | Found the zero-ideas bug and the tester-book bug; owner decisions on top 5 a day and sectors | 2026-10-09 | memory: two-week review; `EXPERT-TRADER-PLAN.md` |
| 2026-10-13 | Prod configuration only: active models, risk limits, account counts | Audit findings F-02, F-11, F-17; no outcomes seen | 2026-10-13 | `AUDIT-2026-10-13.md` |
| 2026-10-14 onward (prod, forward trial) | Trial-period results were DISPLAYED from ~2026-10-15/16: Observatory 'Results this month' (`/brain/observatory/outcomes`) and the daily check record's trial section (hit rate, average result, edge). Whether anyone looked: UNKNOWN | Nothing decided. Recorded so the trial is not assumed fully blind; results to be sealed (amendment 1, A4) | 2026-10-21 | amendment 1; owner decision 2026-10-21 |
| 2026-10-14 to 2026-11-11 (prod, forward trial) | Seal turned OFF (`trial_seal.SEALED = False`): trial results (Shadow Test finished ideas, hit rates, comparisons) become visible. Owner asked to see them | Owner's own decision, 2026-11-11 (IST), before the planned evaluation; no rule or model changed. From here this stretch is development data, not a clean blind test | 2026-11-11 | owner request in session; branch `change/unseal-trial` |
| 2026-10-14 to 2026-11-11 (prod), correction | **Correction, no new look.** The table "What is still clean" still says "Clean today" and "Nothing looked at yet" for 2026-10-14 onward. The two rows above show otherwise: results were on screen from about 15-16 Oct 2026, and the seal was turned off on 2026-11-11 | Read 2026-10-14 to 2026-11-11 as used. Nothing is recorded from 2026-11-12, so read it as not known, never as clean. No old row is changed | 2027-01-01 | owner approval 2027-01-01; V3-B-02 slice 1 |

## What is still clean

| Period | Status | Why |
|---|---|---|
| 2026-09-09 to 2026-09-24 (prod) | **Probably clean for stock outcomes**, not certain | No recorded look at outcomes. But ideas made on these days finish inside 09-25 to 10-09, which was reviewed, so some of their results were seen indirectly. Treat as **not clean**. |
| 2026-09-25 to 2026-10-09 (prod) | **Not clean** | Outcomes reviewed on 2026-10-09. |
| **2026-10-14 onward (prod)** | **Clean today** | Nothing looked at yet. This is where the forward practice trial and any hold-out should start. |

2026-10-21: exposure of the trial period since ~15–16 Oct is UNKNOWN (see Production data); treat as
possibly seen until the owner says otherwise.

**Decided (owner, 2026-10-13):** the forward trial and "Hold-out A" (layer-2 draft, section 4) start on
**2026-10-14**, not 2026-09-09. The trial journal is run as
`python -m swing_trade_ml.brain.trial_journal --from 2026-10-14`. Anyone who looks at results from that period before the planned evaluation must add a row
here, and that stretch then becomes development data.
