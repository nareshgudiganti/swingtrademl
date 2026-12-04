# #272 Verify model inputs: models 2, 16 and 17 (2026-12-03, IST)

Issue: #272 (Feature 1 #218, lane L1). Related: #247, #226, #325, #341, #464.
**Baseline SHA: `c8f984bd0b7207edc84b1cf67d5a007fceee457a` (`origin/main`, branch `docs/272-input-verification`).** All file:line references are to that SHA unless a commit is named.
Status: **read-only verification plus pinning tests.** No model code, feature code, artifact, registry row, scoring path or frozen file was changed. Nothing was trained, activated or deployed. No production access, no `.env`, no database read (all tests are pure).
New test file: `backend/tests/test_model_input_verification_272.py` (24 passing tests, 2 strict xfails).
Earlier evidence reused (not re-run): `2026-11-24-score-trace-and-obv-slope.md` (**ST**, with addendum **ST-add**), `2026-11-24-as-built-models-2-16-17.md` (**AB**), `2026-11-25-280-requirements-vs-as-built.md`, `2026-11-25-219-results.md`. Re-verified here with fresh code runs: the formula comparison (section 4) and the warm-up lengths (section 3).

## Plain-English summary

1. **Passed.** Training and scoring use the same formula for every input except one, the same missing-value rule (a missing input means "no score", nothing is filled in either place), and the same look-ahead-safe construction (past data only; the market join looks backward only). Model 2 uses only the stock's own candles. Models 16 and 17 add four inputs that read NIFTY only. None of the three reads sector, VIX or breadth data, so those side feeds cannot skew these models.
2. **Failed, known.** `obv_slope` differs between training and scoring. Training: 10-day OBV change divided by the 20-day average OBV level, on the stock's full history. Scoring today: divided by the 20-day average volume, on the newest 400 bars (`ml/features.py:296-300`). On the fixed test series the two numbers are 0.076 (training recipe) and 4.88 (scoring recipe). This is now pinned by a strict xfail test. It is the only drift: every other input matches the training-era code exactly (re-run on the code of `abc9c0b` for model 2 and `7da460c` for models 16/17).
3. **Failed, newly pinned.** Scoring does not check that the newest bar is a finished day. `ml/predict.py` scores whatever bar is newest in the database, even a forming one (tests show it). The new freshness contract (`core/bar_freshness.py`) already knows how to call such a bar "incomplete", but it is deliberately not wired into scoring (sealed trial). Earlier audit evidence: 539 of 637 saved model-2 predictions were scored on a bar that was later completed.
4. **Unknown, with what would settle it.** (a) Whether a partial bar entered training (at most about one label per stock; model 2 was trained at 15:02 IST, before the day's close). (b) Whether NIFTY history was later revised (affects the four NIFTY inputs of models 16/17 only). (c) Split and bonus effects: both sides use unadjusted prices (known gap, #464), and no corporate-action records exist locally.
5. **Smaller finds.** The "at least 220 bars" rule in `ml/predict.py:78` is too low: model 2 needs 252 bars and models 16/17 need 272 before every input exists. Between those lengths the stock is correctly not scored (the missing-value guard catches it), so this is safe but misleading. The fix options for `obv_slope` are in section 7; neither is implemented.

## 1. Scope and how each check was done

| Check | Method |
|---|---|
| C1 Completed candles only | Read the scoring path (`predict.py`, `strategies/ml_swing.py`, `brain/reader.py`, `brain/lanes/h05_service.py`), the ingest and scan schedule, and `core/bar_freshness.py`. Tests: scoring with a forming last bar; strict xfail for refusing it. |
| C2 Point in time | Read every rolling window, shift and join in `ml/features.py`; read training-era code with `git show abc9c0b` / `7da460c`. Tests: remove or wreck every later bar and check each model's inputs at earlier bars do not move; the market join with a later market row. |
| C3 Missing values | Read training (`ml/dataset.py`, training-era `dataset.py`) and scoring (`ml/predict.py`). Tests: warm-up lengths per model, refusal on short history and on a missing input, zero-volume window gives missing not infinite. |
| C4 Parity per input | Ran the training-era builders (`abc9c0b`, `7da460c`, and the stored `fcaef35~1` snapshot) against today's builder on one seeded series, over the exact saved input lists; 400-bar window versus full history. Tests pin both. |

The saved input lists come from the repo copy of the saved artifact metadata `docs/brain/evidence/sector_prep/model2_saved_features_v1.json` (37 / 46 / 46 names, saved order equals builder order; also asserted by `tests/test_sector_c56_r37.py:129-137`). The artifact files themselves were not opened in this task; ST did (names and count verified there).

Result legend: **PASS** verified by code and a test or run; **FAIL** verified not to hold; **UNKNOWN** cannot be settled from the repo, with the evidence that would settle it.

## 2. Facts shared by the three models

| Fact | Evidence |
|---|---|
| Training reads the full stored history of each stock; scoring reads the newest 400 bars and needs at least 220 | `ml/dataset.py:112` (`load_candles(db, inst.id, interval)`, no limit); `ml/predict.py:77-80` |
| Training drops any row with a missing input or label; nothing is filled | `ml/dataset.py:122` today; `abc9c0b` `dataset.py:84`; `7da460c` `dataset.py:90` (same `dropna(subset=[*FEATURE_COLUMNS, "target"])`, the list then equal to the model's own inputs) |
| Scoring: any missing input means no score, nothing is filled | `ml/predict.py:92-96`; same rule in the v1 strategy `strategies/ml_swing.py:119-121` (guard on the model's own names) |
| Infinite values become missing in both eras | `ml/features.py:369`; same last line in `abc9c0b` and `7da460c` builders |
| Scaler fitted on the training rows only; scoring applies the saved scaler | `ml/train.py:152` (`StandardScaler().fit(x_train)`, same at `abc9c0b` and `7da460c`); `ml/predict.py:98` |
| Label (5-day, +2%) is not an input and the last 5 rows are dropped | `abc9c0b` `features.py` `build_label` (`out.iloc[:-horizon_days]`); today's `build_label` is a different (barrier) label and cannot reproduce the old one (AB D1), `ml/features.py:372-448` |
| Daily candles are stored once per day; 15:40 ingest, 15:42 prediction job, 15:45 scan | `workers/scheduler.py` (cron lines for `daily_ingest`, `predict_watchlist`, `signal_scan`); `core/market_session.py:26` (`SESSION_FINAL = 15:40`) |
| Prices are used as stored, unadjusted, in training and in scoring | no adjustment code in `ml/dataset.py`, `ml/predict.py`, `ml/features.py` (grep for corporate/adjust/split finds none); open gap #464 |

## 3. Model 2: `swing_classifier` v2 (37 inputs, own candles only)

| Input (group) | Check | Result | Evidence |
|---|---|---|---|
| All 37 | C1 completed candles, **scoring** | **FAIL** | `ml/predict.py:77` reads the newest stored bar with no finished-session check; test `test_current_behaviour_scores_the_newest_stored_bar_even_if_it_is_a_forming_one`; ST-add: 539 of 637 saved rows scored on a bar later completed. Strict xfail `test_scoring_refuses_a_bar_from_a_session_that_is_still_trading` records the wished-for behaviour |
| All 37 | C1, **training** | **UNKNOWN** | Model 2 trained 2026-08-05 09:32 UTC = 15:02 IST (AB / ST 2.2), before the 15:30 close and the 15:40 ingest. The newest bar in the training data may have been final (08-04) or not. Effect bounded: a forming last bar feeds only the label of one row per stock (row n-6, `iloc[:-5]`), about 49 of 38,516 rows. Settled by: the stored candle for 2026-08-05 in a backup from before 2026-08-06, or `candle_arrivals` (table added later) |
| Trend (`sma_*_ratio`, `ema_*_ratio`, `sma_10_50_cross`, `sma_50_200_cross`) | C2 point in time | **PASS** | Trailing `rolling`/`ewm` only, `ml/features.py:251-260`; test `test_model_inputs_at_a_bar_do_not_change_when_every_later_bar_is_removed_or_wrecked[model 2]` |
| Momentum (`rsi_14`, `macd*`, `stoch_*`, `williams_r`, `roc_*`) | C2 | **PASS** | `ml/features.py:263-279` (trailing windows, Wilder smoothing `:68-74`); same test |
| Volatility (`atr_14_pct`, `bb_*`, `volatility_20`) | C2 | **PASS** | `ml/features.py:282-292`; same test |
| Volume (`volume_ratio_20`, `mfi_14`) | C2 | **PASS** | `ml/features.py:295, 301`; same test |
| Structure (`return_*`, `high_20_dist`, `low_20_dist`, `high_52w_dist`, `gap_pct`, candle shape) | C2 | **PASS** | `ml/features.py:305-320` (`shift(1)` and trailing windows only); same test |
| Regime (`adx_14`, `trend_strength`) | C2 | **PASS** | `ml/features.py:333-334`; same test |
| `obv_slope` | C2 | **PASS** (no look-ahead) | `ml/features.py:296-300` trailing `diff(10)` and `rolling(20)` |
| All 37 | C2, corporate actions | **UNKNOWN** | Prices are unadjusted on both sides, so a split makes a fake one-day move in both training and scoring (parity holds) but the model learned from or scores distorted rows. No `corporate_actions` rows exist locally (ST-add); #464 open. Settled by: prod `corporate_actions` and a scan of the 49 training stocks for one-day moves above 20% |
| All 37 | C3 missing values | **PASS** | Training drops the row (`dataset.py:122`), scoring returns no score (`predict.py:92-96`), neither fills. Tests: `test_scoring_refuses_when_history_is_too_short_or_an_input_is_still_warming_up[model 2]`, `test_scoring_refuses_one_missing_input_and_never_fills_it[model 2]`, `test_a_zero_volume_window_gives_missing_inputs_not_infinities` |
| `high_52w_dist` (needs 252 bars) | C3 warm-up | **PASS, note** | First complete row at 252 bars (verified by run; test `test_inputs_need_252_bars_for_model_2_and_272_for_models_16_and_17`). `predict.py:78` only requires 220, so 220-251 bars end in "no score" through the guard, never a guess |
| 36 inputs other than `obv_slope` | C4 parity of formula | **PASS** | Run: `abc9c0b` builder versus today's on one seeded series, differing columns of the 37 = `['obv_slope']` only. Test `test_only_obv_slope_of_the_46_differs_between_the_last_old_formula_builder_and_today` (model 2 case, against the stored `fcaef35~1` snapshot) and `tests/test_sector_c56_r37.py:149-163` |
| 36 inputs other than `obv_slope` | C4 parity of window (full history versus 400 bars) | **PASS** | Largest relative difference over all 53 builder columns: 1.1e-11 (`adx_14`); test `test_serving_with_400_bars_changes_no_other_input_versus_full_history` (tolerance 1e-6); ST 2.4 measured at most 3.3e-9 on 320 real stocks |
| **`obv_slope`** | C4 parity | **FAIL** | Training: `obv.diff(10) / obv.rolling(20).mean().abs()` on full history (`abc9c0b` `features.py:182`-equivalent line, unchanged until `fcaef35`). Serving: `obv.diff(10) / volume.rolling(20).mean()` on 400 bars (`ml/features.py:296-300`). Fixed series: serving 4.876, training recipe 0.076. Strict xfail `test_serving_obv_slope_equals_the_training_obv_slope_on_a_fixed_series`; also pinned: the serving value does not depend on history length, the training-era OBV level did (`test_serving_obv_slope_window_does_not_depend_on_history_length_but_the_training_one_did`). Size on real data: ST 2.3 |

## 4. Models 16 and 17 (`swing_classifier_midcap` v2, `swing_classifier_smallcap` v1; 46 inputs each, identical list)

The 46 = model 2's 37 plus nine: `days_since_52w_high`, `days_since_52w_low`, `streak`, `volatility_percentile_rank`, `cmf_20`, `relative_strength_5d`, `relative_strength_20d`, `nifty_volatility_20`, `nifty_trend_regime`. Trained 2026-08-12 / 2026-08-20, with the builder of `7da460c` (stock candles plus NIFTY only). Rows for the shared 37 are the same as for model 2 above, with the same results; only the differences are listed.

| Input (group) | Check | Result | Evidence |
|---|---|---|---|
| All 46 | C1 scoring | **FAIL** | Same path as model 2 (`ml/predict.py:77`). Models 16/17 are scored by the v1 strategy path `strategies/ml_swing.py:102-121` (bounded to the stock's own newest bar, no finished-session check) and by the h05 lane diagnostic (`brain/lanes/h05_service.py:169`) |
| All 46 | C1 training | **UNKNOWN** | Trained 2026-08-12 15:12 UTC (20:42 IST, after the close) and 2026-08-20 18:34 UTC (00:04 IST next day): the newest bar was probably final, but whether the 15:40 ingest had corrected it is not recorded. Same settling evidence as model 2 |
| NIFTY inputs (`nifty_volatility_20`, `nifty_trend_regime`, `relative_strength_5d/20d`) | C1 | **FAIL (scoring) / UNKNOWN (training)** | NIFTY comes from the same stored candle table, same missing check (`ml/market_context.py:56-90`, `core/bar_freshness.py` docstring: not used by the v1 scan) |
| NIFTY inputs | C2 point in time | **PASS** | `pd.merge_asof(..., direction="backward")` (`ml/features.py:346-350`): a stock bar never takes a later market row. Tests `test_the_market_join_is_backward_so_a_stock_bar_never_sees_a_later_market_bar` and the wreck-the-future test for models 16/17; `tests/test_lookahead_audit.py:48-98` |
| NIFTY inputs | C2/C4 data parity | **UNKNOWN** | Formula is identical (run: `7da460c` builder, differing columns of the 46 = `['obv_slope']` only). Data: training read NIFTY as stored in Aug 2026, scoring reads it now; later revisions would show in `candle_corrections` (written by `services/ingestion.py` `_upsert_candles`, local table empty). The benchmark symbol is `settings.BENCHMARK_INDEX_SYMBOL = "NIFTY 50"` (`core/config.py:218`, default since `7da460c`); the value in force at training is not recorded. Settled by: prod `candle_corrections` for NIFTY 50 since 2026-08-12 and the prod setting |
| Nine added inputs | C2 | **PASS** | Trailing windows only: `ml/features.py:302` (`cmf_20`), `:322-330` (`days_since_*`, `streak`), `:338` (`volatility_percentile_rank`); `_days_since_extreme` uses a trailing strided window (`:156-177`) |
| `volatility_percentile_rank`, `days_since_52w_*` | C3 warm-up | **PASS, note** | First complete row of the 46 at 272 bars (`volatility_percentile_rank` is the last to arrive; `days_since_52w_*` need 252). Verified by run and test. The v1 strategy minimum is 260 bars (`ml_swing.py:min_bars_required`), so 260-271 bars are also correctly not scored |
| Nine added inputs | C4 formula parity | **PASS** | Run and test as above (only `obv_slope` differs) |
| Nine added inputs | C4 window parity | **PASS** | Tested (all 53 columns, 400 bars versus 1000); `days_since_*`, `high_52w_dist`, `volatility_percentile_rank` use 252-bar windows, exactly inside the 400-bar window (ST 2.4) |
| **`obv_slope`** | C4 parity | **FAIL** | As model 2. Scaler spread saved with the artifact is 2.664 (model 16) and 46.48 (model 17), unlike model 2's 7.169, so the mismatch moves each model differently (ST 2.2, 2.3) |
| Universe | C4 scope note | **FAIL (not an input check)** | Model 16 trained on 24 stocks, scored on 150; model 17 on 30, scored on 104 (AB D7). Inputs are valid for any stock, but the scaler and trees have not seen most of them |

## 5. Interaction with the freshness contract (`core/bar_freshness.py`)

* The contract classifies a bar: `current`, `awaiting`, `stale`, `missing`, or `incomplete` (newest bar from a session still trading, or broken prices). `assess` marks the 11:00 IST bar of a trading day `incomplete` and the same bar at 15:45 IST `current` (pinned by `test_the_freshness_contract_calls_a_bar_from_a_session_still_trading_incomplete`).
* It is deliberately **not** wired into the scoring paths: its own docstring says the v1 scan, Brain M01 and the `last_closed_trading_day` users are sealed-trial paths. `ml/predict.py` does not import it (also pinned by that test).
* What does gate today: the daily scan waits until the session's candles exist (`services/scan_readiness.py`, #316) using `last_closed_trading_day` (final from 15:40 IST, `core/market_session.py:109-117`); the h05 lane uses the same rule (`brain/lanes/h05_job.py:138`) and refuses a stock whose newest bar is not the signal day (`h05_service.py:152-160`). "The bar exists" is not "the bar is final": the 15:42 prediction job (`workers/jobs.py`, `job_predict_watchlist`) and the brain's live score (`brain/reader.py:462-498`) take whatever is stored. `predict_watchlist` does not ask `scan_readiness` at all.
* Evidence of the effect: ST-add found 539 of 637 saved model-2 rows were scored on a bar whose close and volume were later different (bucket d). Why the bar was not final at 15:42 is not established; whether the day's bar is still provisional at 15:40-15:42 or the scan read an earlier stored version cannot be told from local data (no ingestion timestamps then). `candle_arrivals` and `candle_corrections` now record this; reading prod copies of those two tables for 2026-08 to 2026-12 would settle it.
* Consequence for any fix: a "refuse an incomplete bar" rule in scoring would change which stocks are scored at 15:42, so it needs the owner's approval as a change to a sealed-trial path. The strict xfail test names exactly what to flip.

## 6. Tests added (all pure, no database; `backend/tests/test_model_input_verification_272.py`)

* Pinned behaviour (pass today): saved input lists (sizes, order, subset of builder columns, no sector/VIX/breadth input); only `obv_slope` differs from the last old-formula builder over the exact 37 and 46; serving `obv_slope` is history-length independent and the training formula was not; size of the `obv_slope` gap on a seeded series; 400 bars versus full history changes no input; later bars (stock and market) never move earlier inputs for each of the three models; the NIFTY join is backward; warm-up lengths 252 and 272; refusal on 219 / 251 / 271 bars; refusal on a missing input with the model never called; inputs returned equal the saved names in saved order; zero volume gives missing not infinite; a forming last bar IS scored (current behaviour); the freshness contract's classification; the 15:40 final-bar clock.
* Strict xfail (state a property that is false today; an unexpected pass fails the run):
  1. `test_serving_obv_slope_equals_the_training_obv_slope_on_a_fixed_series` (fails: 4.876 vs 0.076).
  2. `test_scoring_refuses_a_bar_from_a_session_that_is_still_trading` (fails: a result with probability is returned).
* No test imports or edits a frozen file's content; reading `ml/features.py` and `ml/predict.py` through their public functions only. `tests/trial_freeze.json` is untouched.

## 7. Fix plan for `obv_slope` (owner decision D1; neither option is implemented)

Facts both options share: models 2, 16 and 17 stay frozen benchmarks and are never retrained or replaced in place; the h05 lane already scores the old (training) formula as its primary score and keeps today's serving score as a labelled diagnostic (`brain/lanes/h05_features.py`); the corrected formula was already tested as research candidate C2 in #219 (feature set `r4-fs53-obvvol-v1`) and gave no edge (SELECTION INCONCLUSIVE, ECONOMIC FAIL, `2026-11-25-219-results.md`).

### Option A: new model versions trained with one consistent formula, as research candidates

* **What it changes.** Adds new, separately fingerprinted candidate models (for example 37-input and 46-input sets) whose training and scoring both use the volume-denominator formula on the 400-bar window, so train and serve agree by construction. Models 2/16/17, the serving code and the trial are untouched. Candidates are compared with models 2/16/17 under the signed protocol before anyone is asked about promotion.
* **Risk.** Low for the trial (nothing live changes). Research risk: #219 C2 already used this formula and showed no edge, so the expected gain is small; it would also repeat training that is not reproducible for the old models (their code, data and library versions were never recorded), so any comparison is "new recipe versus old model as served", not "same data, one formula fixed". Needs owner approval for training evidence and for any later activation (AGENTS.md).
* **Effort.** Medium: reuse the #219 runner and pre-registration (about 1 to 2 days to adapt, local machine, one run per model); writing the comparison read-out is the larger part. Mid/small-cap versions (#221/#222) need their own universes.

### Option B: document only

* **What it changes.** Nothing in code or models. The mismatch stays documented (ST, this file) and pinned by the strict xfail so any later change is noticed; every explanation of a score must say it is the "as served" recipe. The permanent parity check proposed in ST (R5) can be added later as a test-only change.
* **Risk.** Scores keep disagreeing with what the models learned (model 2: mean 0.057 probability change, 42 stocks cross the 0.60 line; model 16: 0.079, 69 stocks; model 17: 0.039, 3 stocks; ST 2.3). The trial then measures "the system as deployed", which is the current agreed position, but it cannot say whether fixing the input would help.
* **Effort.** Near zero (this file plus the tests, already done). No approval needed beyond accepting the record.

A third path that stays outside both options (restoring the old formula in serving, ST R1) touches frozen files and changes every score during the trial; it is listed here only so it is not forgotten.

## 8. What #325 (score and label mismatches across API, UI, reports) must know

1. A displayed score is `round(100 x model-2 probability)` of the recipe "as served" (400 bars, volume-denominator `obv_slope`). The same stock under the training recipe gives a different number (KEC: 76 served versus 81 training basis; ST 1.3). Any reconciliation must name which recipe produced a number.
2. A saved prediction row is not immutable: `_upsert_prediction` overwrites inputs and probability when the same bar is re-scored (`ml/predict.py:192-198`); 49 rows were rewritten under the new `obv_slope` code (ST-add bucket c). The write-once `score_ledger` stores scores, not inputs.
3. A saved score may come from a bar that was not final (539 of 637 rows). Two displays of "the same day's score" can differ only because one was computed before the bar settled.
4. Model 2 scores every stock for the brain; models 16/17 feed the v1 strategies and the h05 lane. The 5-day +2% score is shown against a 15-day plan (#341). The score is an uncalibrated ranking signal, not a probability.
5. The warm-up rules differ by path: `predict.py` asks for 220 bars, `ml_swing.py` for 260, and the models themselves need 252 (model 2) or 272 (16/17). A stock with 220-271 bars is "not scored" without a reason code; a UI that says "no score" cannot currently tell "too little history" from "missing input".

## 9. Gaps and not verified

1. Artifact files and prod registry were not opened or compared in this task; artifact facts rely on AB/ST and the saved metadata JSON in the repo.
2. Training data cannot be rebuilt (candles re-ingested, no snapshot), so C1/C2 for the training side rest on code and dates, not on the data itself.
3. NIFTY data skew between Aug 2026 and now, split/bonus effects, and the cause of the non-final bars (live intraday read versus earlier stored version) stay UNKNOWN; the settling evidence is listed per row.
4. The 7da460c builder comparison was run in a throwaway script on one seeded series (not committed); the committed test compares against the `fcaef35~1` snapshot, which equals `7da460c` for the 46 inputs per that run and per ST 2.4.
5. Training-era evaluation split had no purge (AB): this affects the recorded test metrics, not the inputs, and is outside this issue.
6. Only the focused new file and the neighbouring existing files named in the report were run; no full suite.
