# #325 Score and label reconciliation: one prediction, every surface (2026-12-03, IST)

Issue: #325 (Feature 1 #218, Wave 2). Related: #272 (inputs), #341 (wording), #464.
**Baseline SHA: `c8f984bd` (`origin/main`, branch `fix/325-score-reconcile`).** File:line references are to that SHA unless marked "(after #325)".
**Input recipe for every number here: "as served"** (`ml/predict.py:77`, newest 400 bars, volume-denominator `obv_slope`; see #272). A score from the training recipe is a different number (KEC 76 served vs 81 training basis, #272 section 8) and is never compared here.
Read-only trace plus pure tests; no stored value, score, decision, threshold or frozen file was changed. No production access, no database read, no `.env`.
Tests: `backend/tests/test_score_reconciliation_325.py` (8 pass, 1 strict xfail); frontend `StrategySignals.test.tsx` (+3) and `scoreText.test.ts` (+2, one `it.fails`).
The #341 wording files (`brain/fallbacks.py`, `m08_decide/engine.py`, `brain/score_wording.py`, `services/what_would_change.py`) are referenced only.

## Plain-English summary

1. **Three different things are all called "confidence".** (a) The **model score**: `round(100 x probability)` of the 5-day model, an uncalibrated ranking, not a chance. (b) The **Brain decision's `confidence`**: equal to the model score when `score_source` is "model", but another opinion's own conviction (a different number) when the source is empty. (c) The **decision word** (v1 BUY/HOLD/EXIT, Brain TRADE/WATCH/WAIT/AVOID, classic page STRONG BUY/BUY/WATCH): words, not numbers, decided with different bars.
2. **The same stored probability gives the same number almost everywhere.** For a BUY, the signal (3 decimals), the stock trail and the score ledger (4 decimals), the `predictions` row (full precision) and the Brain decision all round to the same whole number, except at an exact .5 tie (point 4). This is now pinned.
3. **One real mismatch of meaning, fixed.** On a v1 EXIT signal the stored `confidence` is `1 - score` (conviction in getting out). The Discover "Version 1 strategy signals" list printed it under "Model score": a stock the model scores 30 showed "Model score 70". It now shows the model's own score (`features.probability`). Display only; nothing stored changed.
4. **One cosmetic mismatch, confirmed, not fixed.** On 46 of 10,001 possible four-decimal scores (0.46%), e.g. 0.845, Python text says 84% and the browser draws 85 (Python rounds a tie to even, `Math.round` rounds up). Pinned by a strict xfail; proposal below.
5. **Several surfaces still disagree in form, not in value.** Classic pages print the score with a % sign and 0 or 1 decimals ("83.7%" vs "84%" vs "Model score 84"), the horizon picks page prints 0.842; the v1 reason text says "predicts 84.3% chance". These contradict the #341 rule (a ranking, not a chance). They are listed, not changed (classic look, strategy text is a frozen file).
6. **Three separate scoring computations exist for the same stock and day** (below). They agree in the served recipe, but they are three code paths, so a scan, a Brain run and a "Refresh now" can differ if the newest bar changed between them (539 of 637 saved rows were scored on a bar later completed, #272).

## 1. Calculation and storage: where each number is made

| # | Path | Where | Bars | Stored as | Notes |
|---|---|---|---|---|---|
| A | v1 strategy scan (`ml_swing.evaluate`) | `strategies/ml_swing.py:112-134`; rows via `services/engine.py:136,146` | `min_bars_required()+50` = 310 (`ml_swing.py:88`, `engine.py:136`) | `signals.features.probability` 4 dp (`ml_swing.py:147`); `signals.confidence` 3 dp (`:162,177,201,217`); same 4 dp copy into `stock_scores` and `score_ledger` (`score_history.py:174-230`) | EXIT confidence = `1 - p` (`:162`). Buy bar = strategy `min_confidence` or `ML_MIN_CONFIDENCE` (0.60), plus 0.10 in a NIFTY downtrend (`:136-142`). |
| B | `predict_watchlist` / `POST /ml/predict` | `ml/predict.py:77,132-166`; `api/v1/endpoints/ml.py:318` | newest 400 (`predict.py:77`) | `predictions.probability` full precision; `_upsert_prediction` OVERWRITES the same (model, stock, bar) row (`predict.py:169-198`) | Default model `swing_classifier` (model 2). |
| C | Brain live re-score | `brain/reader.py:462-498` calls `predict_instrument` | newest 400 | `brain_decisions.confidence` full precision + `score_source` (`brain/service.py:310`); NOT written to `predictions` | Buy level = M09 accepted level or `ML_MIN_CONFIDENCE` (`reader.py:497`). Opinion `confidence` = conviction `abs(2p-1)`, `stance` = `2p-1` (`fallbacks.py:135-136`); the decision stores `p` itself (`m08_decide/engine.py:180`; WAIT with a score: `:150-156`). |
| D | Position read | `services/execution.py:1291-1296` | from A | `last_confidence` = `round(1 - round(1-p,3),3)` on an EXIT (undoes the inversion, double 3 dp) | Comment at `:1280-1290` documents the inversion trap. |
| E | Scoreboard S1 | `brain/scoreboard.py:240-285` (`ml/asof.score_series`) | as-of model retrained to a cutoff | in-memory frame | A DIFFERENT model recipe (cutoff-trained). Not the served model-2 score. S2 uses stored Brain `confidence` (`:432`). |
| F | h05 lane, models 16/17 | `brain/lanes/h05_*` (not touched) | | h05 tables | Different models (46 inputs); not comparable to model 2. |

## 2. Same prediction, every surface

Worked example: the model gives probability p. Model 2 as served. "-" means that surface never shows the number.

| Surface | Evidence | What it shows for p=0.845 (4 dp) / p=0.30 EXIT | Matches? |
|---|---|---|---|
| `predictions` row / `GET /ml/predictions` | `ml.py:384`, `predict.py:196` | 0.84496 full precision (raw 0-1) | Raw; UI rounds to 84 |
| `POST /ml/predict` | `ml.py:318` | raw 0-1 | yes |
| Signal API `confidence` | `signals.py:62,117,195`; `ml_swing.py:162-217` | BUY/HOLD: 0.845; EXIT: **0.70** for score 0.30 | **EXIT inverted** (Mismatch M1, fixed in Discover list) |
| Signal `features.probability` | `ml_swing.py:147` | 0.845 / 0.30 | yes (this is the score) |
| Stock trail / score ledger | `score_history.py:174-230`, `ml.py:340-360` | 0.845 (4 dp) | yes; UI tie rounds up (M2) |
| Brain decision API `confidence` | `brain.py:133`, `fallbacks.py:181-222` | p (score) when `score_source` set, other conviction when not | **source not in payload** (M3) |
| Brain `honest_score` | `brain.py:89-101` | uncalibrated model -> no honest chance; "combined" -> calibrated chance | yes, kept apart |
| Brain text lines | `fallbacks.py:179-222`, `engine.py:150-156` | "Model score 84% is below the buy level 60%" (#341 re-words to "84 ... a ranking, not a chance") | text uses banker-style tie rounding (M2) |
| Idea report | `idea_report.py:227-231` | 84 only when `score_source` set | yes (pinned) |
| Position badge text | `execution.py:1079,1096` | "Still bullish (72% today)" with % sign | UI strips the % (`scoreText.ts` `actionLabelText`); classic page keeps it (M5) |
| New-look UI score | `scoreText.ts:17-19`, `StrategySignals.tsx:37-41,139` (after #325), `SwingPicks.tsx:57` | "Model score 84" / rank "Rank 3 of 12 today" | yes (EXIT fixed) |
| New-look trail charts | `stockParts.tsx:401,569,590` | `Math.round(score*100)` (same JS rule) | yes |
| Classic Dashboard ranking | `Dashboard.tsx:737,780` | "83.7%" (1 dp, % sign) | form only (M5) |
| Classic Dashboard picks / Models / PlanHome | `Dashboard.tsx:650`, `Models.tsx:346`, `PlanHome.tsx:85` | "84%" / "83.7%" | form only (M5) |
| Classic Scan results modal | `ScanResults.tsx:112` | "Confidence: 84%"; EXIT row would show 70% | form + EXIT meaning (M1b, M5) |
| Horizon picks page | `HorizonPicks.tsx:217,372` | "0.845" (3 dp, 0-1 scale) | form only (M6) |
| Classic action word | `Dashboard.tsx:34-45` | STRONG BUY >= bar+0.10; BUY >= bar; WATCH >= bar-0.10; hard-coded exit 0.35 | server bar is per strategy (+0.10 in a downtrend), so words can differ (M7, suspected) |
| Weekly report / scoreboard | `scoreboard.py:240-285,432`; `weekly_paper_report.py` | S1 = as-of model score; S2 = Brain `confidence` | S1 is a different recipe (stated in its header); no stored-score copy to compare |
| `shadow_test` / `replay_score` | `shadow_test.py:288`, `replay_score.py:93` | `round(x*100)` (Python half-even) | yes |

## 3. Confirmed mismatches (with reproduction)

| ID | What | Evidence / reproduction | Status |
|---|---|---|---|
| M1 | v1 EXIT signal: `confidence = 1 - score`; the Discover list printed it under "Model score" (stock scored 30 shown as 70) | `ml_swing.py:162`; test `test_v1_exit_signal_confidence_is_the_inverse_of_the_score`; frontend test "shows the own model score of the stock on an exit signal" (red before, green after) | **FIXED** in `StrategySignals.tsx` (`signalScore`) |
| M1b | Same inversion in the classic Scan results modal and `GET /signals` consumers that print `confidence` as the score (`ScanResults.tsx:112`; `Records.tsx` rows are BUY only) | code read; the modal reads `confidence` with no `features` | Not fixed (classic look): proposal P3 |
| M2 | Tie rounding: Python half-even, browser half-up; 46 of 10,001 four-decimal scores (0.845 -> "84%" in the Brain line, 85 on the trail) | `test_python_wording_rounds_ties_to_even_and_the_browser_rounds_them_up` (counts 46) and `it.fails('0.845 is 84 on screen')` | Not fixed: proposal P2 (about 10 call sites use `Math.round(x*100)`) |
| M3 | `GET /brain` decision payload sends `confidence` without `score_source`; a client cannot tell a score from another opinion's conviction. `engine.py:157,180` stores conviction with source None. `SwingPicks.tsx:57` rounds any `confidence` | strict xfail `test_api_decision_payload_names_what_the_confidence_is` | Not fixed: proposal P1 (additive field) |
| M4 | A saved `predictions` row is rewritten when the same bar is re-scored (`predict.py:192-198`); a scan, a Brain run and a refresh can show different numbers for "the same day" if the bar changed between them. Row count in #272: 49 rewritten, 539 of 637 scored on a not-yet-final bar | #272 section 8 items 2-3 | Known, sealed trial (bar freshness is #316) |
| M5 | Form differs by page: "84%", "83.7%", "Model score 84", "Rank 3 of 12", 0.845. Backend position text carries a % sign (`execution.py:1079,1096`) | grep of the files in section 2 | Not fixed: classic look and trial-frozen text: proposal P3 |
| M6 | Horizon picks page shows the score on a 0-1 scale with 3 decimals while the rest of the app uses 0-100 | `HorizonPicks.tsx:217,372` | Not fixed (research-only page): proposal P3 |

## 4. Suspected (not proven)

| ID | What | What would settle it |
|---|---|---|
| M7 | Classic Dashboard action word uses a hard-coded exit 0.35 and a `buyBar` passed from the server; v1 uses `exit_confidence_for(config)` and +0.10 in a NIFTY downtrend (`ml_swing.py:136-142`). A word on the classic page can differ from the signal word for the same score. | Compare the Dashboard word and signal word for one stock in a downtrend on a copy of the data. |
| M8 | Path A scores a 310-bar window, paths B/C a 400-bar window. With served-recipe inputs (10-day OBV change, rolling windows up to 252) they should agree; EMA warm-up tails could differ in the last decimals. | Score 20 stocks with both windows on a database copy (this task did not read any database). |
| M9 | The v1 reason text says "predicts 84.3% chance of +8% before -4%" (`ml_swing.py:50-56`); #341 says the score is a ranking, not a chance. | Owner decision; `strategies/**` is a frozen file. |
| M10 | Brain buy level (M09 accepted level) and the v1 buy bar (+0.10 in a downtrend) differ, so TRADE and BUY can disagree at the same score. By design, but shown in different words. | Document in UI copy; no code check needed. |

## 5. Tests added

- `backend/tests/test_score_reconciliation_325.py` (pure, no database): v1 BUY confidence vs `features.probability`; v1 EXIT inversion; 4 dp vs full precision; tie rounding census (46); Brain decision keeps the score and names the source; unsourced confidence; `idea_report._score_of`; API payload carries the score and no honest chance for an uncalibrated model; strict xfail for the missing `score_source`.
- `frontend/src/trademind/StrategySignals.test.tsx`: exit signal shows the stock's own score; fallback without `features.probability`; BUY reconciles.
- `frontend/src/trademind/scoreText.test.ts`: `it.fails` for tie rounding and a pin that non-tie values agree.

## 6. Proposed fixes for the owner (none applied)

- **P1 (additive, display only):** add `score_source` to `_decision_out` (`api/v1/endpoints/brain.py:133`) and have `SwingPicks.tsx` / `IdeaCard` show "no score" when it is empty. Removes the xfail.
- **P2:** one shared `scorePoints` with a half-even tie rule used by every `Math.round(x*100)` site (`stockParts.tsx`, `HeldRead.tsx`, `StockAnalysis.tsx`, `SwingPicks.tsx`), so the screen matches the server text. Cosmetic (0.46%).
- **P3:** on the classic pages, drop the % sign and the decimals ("84", "Model score 84"), show `features.probability` for EXIT rows in `ScanResults.tsx`, and show `HorizonPicks` on the 0-100 scale. Needs the owner's call on whether classic pages still matter.
- **P4:** rewrite the v1 reason text ("predicts 84.3% chance") and the position text (`execution.py:1079,1096`) as "ranking" wording. Touches frozen strategy text; after the trial.
- **P5:** unify the three scoring paths (A, B, C) behind one function and one bar window, and store the input recipe tag with every score. Sealed trial; part of #316 / #272 follow-up.
- **P6:** make the "no score" reason visible ("too little history" vs "missing input", #272 section 8 item 5) on every surface.

## 7. Gaps

No database or production data was read, so M4 counts come from #272 and M8 is untested. The Brain text lines in section 2 are quoted from the pre-#341 code; #341 re-words them (not merged at this SHA). Models 16/17 and the h05 lane were not traced beyond noting they are a different recipe.
