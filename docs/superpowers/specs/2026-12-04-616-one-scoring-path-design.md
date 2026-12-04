# #616 Technical design: one scoring path, a stored input recipe, no silent overwrites (2026-12-04, IST)

Issue: #616 (split from #325 P5; mismatches M4, M7, M8). Parent: Feature 1 #218. Related: #272, #316, #325, #353.
Baseline: `origin/main` `197482a3`, branch `docs/616-scoring-path-design`. File:line references are to that SHA and were checked against the worktree.
**Design only. No code, no migration file, no application file changed.** Nothing here is approved. Every migration, every change to a decision file and every wording choice is an owner decision (section 7).
This builds on the plan merged earlier today (`docs/superpowers/specs/2026-12-04-616-scoring-path-plan.md`, PR #624, which also measured M8 with `backend/scripts/research/m8_window_check.py`). Section 0 lists what is new here.

## Plain-English summary

1. **The same stock is scored in three code paths.** The classic scan (Path A, 310 days of prices), the model-prediction code (Path B, 400 days, also used by the h05 test lane) and the Brain (Path C, which calls Path B). They should give the same number. M8 asked whether the different price history lengths change the number; the measurement merged today says no (300 score pairs, largest difference 0.0). So unifying them is a cleanup, not a change of any score.
2. **A saved score can be quietly replaced** when the same day is scored again, and the saved result ("was the model right?") stays attached to the new number. A different table, the score ledger, already keeps every revision and refuses edits; the `predictions` table does not.
3. **A saved score does not say how it was made.** Production has scored with a different `obv_slope` formula than the models were trained on since 5 Oct 2026 (#272). Nothing stored says which one made a number.
4. **The classic Dashboard has its own copy of the buy and exit numbers** (0.60, 0.35 and a +0.10 rule) and can drift from the bot.
5. **What can start now and what must wait.** The h05 test lane fingerprints `ml/predict.py` and the feature files, so those cannot change until 28 Jan 2027. But almost everything useful can be built *around* them first: a new scoring file, the recipe record, the revision log (the one place production writes predictions is an unpinned file), and the Dashboard fix. Only the final "make `predict_instrument` a thin wrapper" step waits for 28 Jan 2027.

## 0. What is new compared with the #624 plan

- **The "trial freeze" is no longer a test.** `backend/tests/trial_freeze.py:1-5` says the fingerprint test was retired on 2026-12-04 (#627). What remains of the freeze: the list of decision files in `trial_freeze.json`, read by the owner gate (`.github/scripts/owner_gate.py:172`): a PR that touches a listed file waits for the owner. So "owner gate" in the table below means "PR touches a decision file, owner gate waits, plus a test and the owner's approval per CLAUDE.md". It no longer means "approval script, or tests fail".
- **The h05 pin is narrower than the issue text says.** It fingerprints exactly four files: `ml/features.py`, `ml/market_context.py`, `ml/sector_map.py`, `ml/predict.py` (`brain/lanes/h05_protocol.py:68-73`, checked at `brain/lanes/h05_models.py:97-99`). It does **not** pin `strategies/ml_swing.py`, `services/engine.py` or `brain/reader.py`. Those three are decision files (owner gate) but not pinned.
- **`predict._upsert_prediction` has one production caller, and it is not pinned.** `services/watchlist_prediction.py:75` (`predict_watchlist_fresh`, used by the scheduled scan `workers/jobs.py:1018` and by `POST /ml/predict`, `api/v1/endpoints/ml.py:309`). The pinned `predict_watchlist` (`ml/predict.py:121`) is only re-exported in `ml/__init__.py` and has no other caller (grep of `src/`). So the M4 fix can be made in `watchlist_prediction.py` before 28 Jan, leaving the pinned file byte-identical.
- **The M8 task is a re-check, not a first check.** The measurement exists (20 stocks x 5 bars x 3 models); section 4 widens it, and also verifies M7.

## 1. The problem, with verified references

| Item | What happens | Where |
|---|---|---|
| Path A | The scan loads `min_bars_required() + 50` = 310 candles, gate 260, then scores in the strategy. | `services/engine.py:160`; `strategies/ml_swing.py:87-88` (gate), `:90` (`evaluate`), `:114` (`build_features`) |
| Path B | Loads the newest 400 candles, gate 220, builds the same inputs, scores. | `ml/predict.py:68-120` (`:77` 400 bars, `:78` gate 220, `:89` `build_features`) |
| Path C | The Brain asks Path B for the live score of each stock and uses a buy level of `ML_MIN_CONFIDENCE` (0.60, `core/config.py:358`) or the accepted level from M09. | `brain/reader.py:462-498` (`:478` call, `:498` return) |
| Copy-paste | "scale, predict, probability" is written twice. | `strategies/ml_swing.py:123-128` and `ml/predict.py:98-104` |
| M4 | `ON CONFLICT (model, stock, bar) DO UPDATE` replaces class, probability, price, inputs and label kind. The outcome columns (`actual_return`, `was_correct`, `evaluated_at`) are not in the update list, so an already-evaluated row keeps its result while its score changes. | `ml/predict.py:169-198` (`:192` start of the conflict clause); outcome columns `db/models/ml.py:133-135`; outcome job `ml/predict.py:272` (`evaluate_pending_predictions`) |
| Same pattern | `stock_score_history` keeps one row per stock, model and IST day; a second scan replaces it. | `db/models/trading.py:463` (`uq_stock_score_day_model`); writer `services/score_history.py:174` (`record_stock_scores`), called from `services/engine.py:218` |
| Good pattern already there | `score_ledger` never updates. Same value is a no-op (`_SAME = 1e-12`, `services/identity/ledger.py:32`); a different value is a new revision pointing at the old one (`supersedes_id`); the database refuses UPDATE, DELETE and TRUNCATE (trigger function `score_ledger_append_only`, `alembic/versions/20261123_1200_identity_phase1.py:25-29`). It has **no field for the input recipe** (`db/models/identity.py:97-128`). | |
| M7 | The classic Dashboard hard-codes `EXIT = 0.35` and the two 0.10 gaps, and builds the buy bar as `0.6 + 0.1 if the regime endpoint says bearish`. The strategy reads its bar from the strategy row or settings, adds `bear_market_confidence_boost` when `nifty_trend_regime < 0`, and exits at `exit_confidence_for(strategy)`. | `frontend/src/pages/Dashboard.tsx:35-37` (constants), `:39-48` (`actionFor`), `:51` (progress bar uses `EXIT`), `:248-249` (`bearMarket`, `buyBar`); strategy `ml_swing.py:136-142`; `services/exit_policy.py:55-72` |
| Existing server hook | The score-trail endpoint already returns `exit_confidence_for(None)`. | `api/v1/endpoints/ml.py:352` |
| M8 | Measured, not assumed: max score difference 0.0 on 300 pairs; inputs differ by at most 3.1e-7 (`adx_14`, `rsi_14` warm-up tails). | #624 plan section 3 |

M7 files are **not** decision files: neither `Dashboard.tsx` nor `api/v1/endpoints/ml.py` is in `backend/tests/trial_freeze.py` `FROZEN_FILES`. The word is advisory only (`Dashboard.tsx:28-33` comment: real BUY/SELL come from the engines). `services/exit_policy.py` (where `exit_confidence_for` lives) *is* a decision file; this design only **reads** it, so no change.

## 2. Target design

### 2.1 One scoring function, one window

New file `backend/src/swing_trade_ml/ml/scoring.py` (not pinned, not on the decision-file list; it imports the pinned feature files and never edits them).

- `score_frame(candles, context_frames, model_bundle) -> (probability, inputs_row)`: pure, no database. This is the only place that calls `build_features`, takes the last row, rejects any missing input, applies the scaler and the estimator.
- `score_stock(db, instrument, model, *, as_of=None, bars=400) -> ScoreResult | NoScore`: loads exactly the newest 400 candles up to `as_of`, loads the four context frames bounded at `as_of` (Path A already does this, `ml_swing.py:108-113` area; Path B loads them unbounded, which is the same at the newest bar), calls `score_frame`, returns the number, the scored bar's time and the recipe (2.2).
- `NoScore` carries a reason (`too_little_history`, `missing_input`, `no_model`) instead of a bare `None` (#272 section 8 item 5; #325 P6).
- **One window: 400 bars.** It already serves Path B, Path C and h05, covers the 252-bar 52-week high, and M8 shows no score change from moving Path A to it. Cost: a slightly larger candle read per stock per scan.
- **One history gate: 260** (Path A's). Path B's 220 would let the trading scan score stocks it skips today. The gate is a *which stocks get a score* choice, separate from M8. Choosing 260 only ever removes scores from Path B/C callers, never adds, which is the cautious direction (CLAUDE.md principle 5). A count of how many stocks sit in the 220-259 band is in the section 4 plan.
- Callers keep their own post-processing: Path A turns the probability into BUY / HOLD / EXIT (`ml_swing.py:136-217`, EXIT confidence = `1 - p`, 4 dp), Path C returns `(p, buy level, label)`. Their output shape does not change.

### 2.2 The input recipe, stored with every score

| Field | Meaning |
|---|---|
| `scorer` | function and version, e.g. `scoring.score_stock/v1`; caller `A`, `B` or `C` |
| `obv_basis` | `served_volume_denominator` (production since 2026-10-05) or `training_basis` (h05 primary) |
| `bar_window` | bars requested and bars actually used, e.g. `400/400` |
| `min_bars_gate` | the gate in force (260) |
| `model` | id, name, version, first 16 hex of the artifact sha256 |
| `feature_code_sha` | line-ending-normalised sha256 of `ml/features.py`, `ml/market_context.py`, `ml/sector_map.py` (same method as `h05_protocol.FEATURE_CODE_SHA256`). `predict.py` is left out because after the last step it only wraps `scoring.py`. Computed once per process. |
| `scored_bar_ts`, `bar_final` | the candle scored and whether it was a settled end-of-day bar (the hook for #316; stored, never used to change a score) |
| `recipe_id` | first 16 hex of sha256 of the canonical JSON of the fields above except the two bar fields. One short value: "same recipe" is an equality test. |

Any reconciliation or report must print `recipe_id` next to each number. Rows written before this exists keep NULL, which reads "recipe not recorded", never an inferred guess (decision D6).

### 2.3 No silent overwrite: compare the options

| | Option W: write-once | Option R: revision log + guarded current row (recommended) | Option S: frozen first row + revision log |
|---|---|---|---|
| What happens on a re-score of the same bar | Nothing is stored (`DO NOTHING`) | A different value appends a revision (never edited); the `predictions` row is refreshed in place **only while it has no outcome** (`evaluated_at IS NULL`); an identical value writes nothing | Revision appended; `predictions` row never changes |
| Corrections kept? | No. Yet the same bar is often re-scored *because* the first read was not final (539 of 637 rows, #272), so the better number is thrown away | Yes, all of them, with recipe | Yes |
| What readers (UI, calibration, Recommendations) see as "the score" | The first, possibly non-final score | The newest score, as today | The first score; readers that want the newest must change |
| Result stays attached to the score it was judged on | Yes | Yes (a row with an outcome is frozen; later revisions are logged but do not touch it) | Yes |
| Existing readers change? | No | **No** | Yes (several) |
| New table / migration | No (the recipe migration is still needed) | Yes: one append-only table | Yes: same table |
| Risk | Loses information; worse displayed numbers | Low | Medium: readers must be edited |

**Recommendation: Option R.** It is the only one that keeps every existing reader unchanged, loses nothing, and makes the overwrite non-silent (a changed value always leaves a revision with its recipe). The "frozen once evaluated" rule is exactly the guard parked in `docs/ai/deferred/finding9-predict-guard.md` (`where=Prediction.evaluated_at.is_(None)`), now delivered outside the pinned file. The outcome job (`ml/predict.py:272`) only writes the outcome columns, so it is unaffected. Optional hardening (decision D2b): a database trigger that rejects a change to `probability`, `predicted_class`, `features` or `price_at_prediction` on a row whose `evaluated_at` is not null, the same belt-and-braces as the ledger trigger.

One thing to be honest about: the number of already-evaluated rows that were rewritten in the past cannot be counted, because no history was kept. #272 counts 49 rows rewritten under the new `obv_slope` code; the outcome pairing for those is unknown.

### 2.4 M7: the Dashboard reads the server's numbers

Add `GET /ml/thresholds` in `api/v1/endpoints/ml.py` returning `buy_bar` (strategy `min_confidence` or `real_question.min_confidence()`), `downtrend_boost` (strategy `bear_market_confidence_boost`), `exit_confidence` (`exit_confidence_for(strategy)`), plus `watch_gap` and `strong_gap` (kept as presentation choices, returned so they live in one place). `Dashboard.tsx` passes these into `actionFor`. **If the call is loading or fails, the page shows the score and no action word.** No fallback to the old constants (that would bring the silent drift back). Whether the page's "bearish" regime answer and `nifty_trend_regime < 0` always agree has not been verified; the endpoint removes the question for the word, and section 4 checks it for the record. No order, size, stop or limit changes.

### 2.5 M10 (one copy line)

The Brain buy level (M09 accepted level, falling back to 0.60) and the v1 bar (+0.10 in a downtrend) can disagree at the same score by design (`brain/reader.py:497-498` versus `ml_swing.py:136-142`). Add one plain sentence on the stock page that says the Brain and the classic bot use different buy levels. Copy only; the file is chosen in that slice (not verified here).

## 3. The "now vs later" table (the key deliverable)

Locks: **none** = no pinned file, no decision file, no migration. **h05 pin** = file fingerprinted by the h05 lane; no change before 28 Jan 2027, full stop. **owner gate** = decision file on the freeze list (PR waits for the owner; needs a test and the owner's approval; the fingerprint test is retired). **migration** = needs the owner's approval, the round-trip rehearsal (`scripts/rehearse_p0_migration.py`) and the `check_migrations` CI step; a deploy is a separate manual step. **owner decision** = see section 7. "On approval" means the day the owner approves this design (earliest working day after 4 Dec 2026 is 7 Dec). Effort is in developer-days, including tests.

| # | Change | File(s) | Lock | Earliest | Effort |
|---|---|---|---|---|---|
| 1 | New `scoring.py`: `score_frame`, `score_stock`, `NoScore` reasons, `InputRecipe`, `recipe_id`. Imported by nothing yet. | `ml/scoring.py` (new) | none | on approval (D3, D4 fix the constants) | 3.0 |
| 2 | Parity tests: `score_frame` equals the logic copied out of `predict_instrument` and `ml_swing.evaluate` to 1e-12 on a seeded frame; 310 vs 400 bars equal on synthetic data; `recipe_id` stable. A test reads the literals `400` and `220` from `predict.py` source so the new constants cannot drift from the live code while both exist. | `backend/tests/test_scoring_parity_616.py` (new) | none | with row 1 | 1.5 |
| 3 | M7: `GET /ml/thresholds`; Dashboard reads it; no word when unavailable; remove literals `0.35`, `0.6`, `0.1` from the page. | `api/v1/endpoints/ml.py`, `frontend/src/pages/Dashboard.tsx`, api client | none (neither file is a decision file; merge still needs the owner's approval as for any app change) | on approval (D5) | 1.5 |
| 4 | M10 copy line on the stock page | one frontend file (to choose) | none | on approval | 0.25 |
| 5 | Migration: nullable `recipe_id`, `recipe` on `score_ledger`; new append-only `prediction_revisions` with refuse-update-and-delete trigger; optional trigger freezing evaluated `predictions` rows. Migration file written only after approval. | `alembic/versions/`, `db/models/identity.py`, `db/models/ml.py` | migration + owner decision (D1, D2) | on approval, then rehearsal; deploy separate | 2.5 |
| 6 | Stamp the recipe on the ledger writes that do not touch decision files: Path A scan (`services/score_history.py:270` `append_to_ledger`; static Path A recipe: 310 bars, gate 260) and Brain run import (`services/identity/ledger.py:266` `append_from_brain_run`; static Path C recipe: 400 bars). Both are honest about the window in force at the time. | `services/score_history.py`, `services/identity/ledger.py` | none once row 5 is deployed | after row 5 | 1.5 |
| 7 | M4: a new writer (revision log + guarded current row, Option R) in a new file; `predict_watchlist_fresh` calls it instead of `predict._upsert_prediction`. The pinned `predict.py` is not edited. A test fails if any production module still calls `_upsert_prediction`. | `ml/prediction_store.py` (new), `services/watchlist_prediction.py:75` | migration + owner decision (D2); not pinned, not on the decision list | after row 5 is deployed | 2.0 |
| 8 | Show the recipe where a score is explained (stock trail tooltip, reconciliation reports); "recipe not recorded" for old rows. | new-look frontend, report code | none | after rows 5-7 | 1.5 |
| 9 | Brain live re-score calls `score_stock` instead of `predict_instrument` (Path C joins the one function). | `brain/reader.py:462-498` | owner gate. Not h05-pinned. | after rows 1-2 are merged and the owner approves; **recommended with row 11, after 28 Jan** (D7) | 1.0 |
| 10 | Path A: `evaluate` and the 310-bar load call `score_stock` (400 bars, one gate). Signal fields unchanged. | `strategies/ml_swing.py`, `services/engine.py:160` | owner gate. Not h05-pinned. | after rows 1-2 and the owner's approval; **recommended after row 11** | 2.5 |
| 11 | Path B: `predict_instrument` becomes a thin wrapper over `score_stock`; the overwrite code in `_upsert_prediction` is deleted. Re-pin h05 (`h05_protocol.py:72` hash) in the same PR. | `ml/predict.py`, `brain/lanes/h05_protocol.py` | **h05 pin** + owner gate + owner decision to re-pin (D10) | **29 Jan 2027**, after the h05 run 1 verdict (run 1 ends 28 Jan 2027) | 2.0 |
| 12 | Re-run the section 4 check on a fresh copy at the time of rows 10 and 11; attach the result to the PR. | script (exists) | none | with rows 10-11 | 0.5 |
| 13 | Optional: derive the `stock_score_history` display trail from the ledger's latest revision. | `services/score_history.py`, `db/models/trading.py` | owner decision (D8) | after row 8 | 2.0 |

Total: about 22.25 developer-days. About 14.25 days (rows 1-8) can run before 28 Jan 2027; rows 9-12 (about 6 days) move the live scorers, and only row 11 is held by the h05 pin. Rows 1-3 can run in parallel.

Rule that holds throughout: **nothing in rows 1-8 edits a pinned file or a decision file.** Until row 11 lands, the system has two implementations of "score a stock" (`predict.py` and `scoring.py`); the parity test in row 2 is what stops them drifting apart.

## 4. M8 and M7 verification plan (local database copy, read-only; not run here)

**Setup.** The local dev database copy (previously `swing_trade_ml` on port 5433, newest candle 2026-09-07 IST), session set to `default_transaction_read_only=on`, SELECT only, database URL taken from the environment and never printed, no `.env` read. Model files copied from the local Docker stack and sha256-checked against `h05_protocol.EXPECTED_MODELS` (`h05_protocol.py:38`) before use. Script: extend `backend/scripts/research/m8_window_check.py` (no change to application code).

**M8: what to compare.** For each pair, build the inputs once from the newest 310 candles and once from the newest 400 (same stored data, context frames bounded at the scored bar), score both with the model's own scaler and estimator, and record the score difference and the largest input difference.

**How much.**
- Models 2, 16, 17.
- Per model: 60 stocks, stratified: 20 large, 20 mid, 20 small by the model's own strategy list; of them at least 10 with 260-404 stored bars (there the two windows should coincide) and at least 5 with a split, gap or long halt in the last 400 bars (flagged from the candle data).
- Per stock: 60 scored days, spread over the newest 250 trading days (every 4th day), not only the newest five, so other market regimes are included.
- About 10,800 pairs. Also count, per model, the stocks with 220-259 bars (the gate band) and with 260-404 bars.

**Pass rule (all must hold; otherwise the "no score change" claim is withdrawn and decision D3 is reopened):**
1. Largest absolute score difference below 1e-6.
2. Zero pairs where the rounded 0-100 score differs.
3. Zero pairs that cross the buy bar (0.60, or 0.70 in a downtrend) or the exit bar (0.35).
4. Largest input difference below 1e-5, and only in `adx_14` and `rsi_14` (any other input that differs is reported as a finding even if the score does not move).
5. For stocks with 260-404 bars: input difference exactly 0.

Any pair above 1e-4 is reported individually with stock, day and inputs. A pair between 1e-6 and 1e-4 does not fail the claim but is listed.

**M7: what to compare.** For every stock/day pair in the same set, compute (a) the word the strategy would give (buy bar from `min_confidence` or settings, plus the boost when `nifty_trend_regime < 0`, exit from `exit_confidence_for`), and (b) the Dashboard word using the page's constants and the regime endpoint's "bearish" rule on the same day. Pass rule: zero disagreements with today's settings; every disagreement is listed with its cause (regime rule or a constant). Also count days where `regime == 'bearish'` and `nifty_trend_regime < 0` disagree. The result is informational: row 3 removes the constants either way.

## 5. Schema change (migration draft in prose; no file)

Reference style: `alembic/versions/20261123_1200_identity_phase1.py` (the ledger trigger) and the current head `growwfills01` (`alembic/versions/20261204_1200_groww_fills.py:18`). Reversible, nullable only, no backfill, no data rewrite.

**`score_ledger` (two new nullable columns):**
- `recipe_id` text, indexed (null means "recipe not recorded").
- `recipe` jsonb (the full record from 2.2).

The existing append-only trigger stays as is; new rows carry the columns, old rows stay null. Same value and same recipe is a no-op; same value with a different recipe is a new revision (a recipe change is itself worth keeping).

**`prediction_revisions` (new table, append-only):**
- `id` bigint primary key.
- `model_id` (foreign key `ml_models.id`, on delete restrict), `instrument_id` (foreign key `instruments.id`, on delete restrict), `ts` (the scored bar) and `revision` integer: together unique.
- `predicted_class`, `probability`, `price_at_prediction`, `features` (json), `label_kind`: copies of what `predictions` holds.
- `recipe_id` text, `recipe` jsonb.
- `scored_at` timestamptz (default now), `supersedes_id` (self reference, restrict), `bar_final` boolean, null allowed.
- Triggers refusing UPDATE, DELETE and TRUNCATE, reusing the ledger's function pattern.
- Seed rule: the first revision for a key is written when the key is first scored after the migration (revision 1 is the current `predictions` row if one exists); created lazily, no bulk backfill.

**`predictions` (no column change).** Optional trigger (D2b): refuse a change of the four score columns when `evaluated_at` is not null.

**Rollback:** drop the new table and the two columns; nothing reads them until rows 6-8, so the code is reverted first.
**Rehearsal:** the P0 migration rehearsal script and the `check_migrations` CI step; DB tests need Docker Postgres up.

## 6. Tests, rollout order, risks, effects, acceptance

### Tests per change (numbers refer to section 3)
- **1-2:** pure tests, no database: seeded bundle, `score_frame` against copied-out old logic (1e-12); 310 vs 400 bars on synthetic candles; `NoScore` reasons for short history and for a missing input; `recipe_id` stable under key order and different for each field; `scoring.py` imports neither `predict.py` nor `ml_swing.py`; constants equal the literals in the live files.
- **3:** backend: the endpoint returns the strategy's `min_confidence`, the boost and `exit_confidence_for` (monkeypatch a strategy override and the real-question switch); frontend: `actionFor` fed server numbers, no word on error or while loading, no `0.35` or `0.6` literal left; `npx tsc --noEmit -p .` (no prettier on existing frontend files).
- **5:** migration up/down round trip; the trigger refuses update and delete; a legacy row stays null.
- **6:** ledger append with a recipe; same value and recipe is a no-op; a different recipe is a revision.
- **7:** re-score with an unchanged value writes nothing; a changed value writes revision 2 and refreshes the current row while unevaluated; after an outcome is attached the current row does not change but revision 2 is still written; concurrent callers (the scan and a manual refresh) end with one row and consistent revisions (the race described in the `_upsert_prediction` docstring, `ml/predict.py:170-185`); the outcome job judges the score stored on the row.
- **8:** "recipe not recorded" shown for old rows, equality display for new ones.
- **9-11:** existing predict and strategy tests unchanged and green; golden signal fixtures byte-identical (probability to 4 dp, EXIT = `1 - p`, thresholds, +0.10 downtrend); the section 4 check re-run; for row 11 the h05 lane's own hardening tests pass after the re-pin.

### Rollout order
1 and 2 (together) -> 3 and 4 (independent) -> 5 (approval, rehearsal, separate deploy) -> 6, 7 -> 8 -> [wait for 28 Jan 2027 and the h05 verdict] -> 11 (Path B and the overwrite code) -> 10 (the scan, the file that decides trades) -> 9 (Brain) -> 12 on each -> 13 if wanted. One review and one full regression per feature, not per PR (the owner's risk-based testing rule). The scan moves last because it decides trades; Path B first because it decides nothing.

### Risks
1. **A behaviour change hidden in a refactor.** Mitigation: golden fixtures, the parity test, the section 4 re-run, owner gate on every decision file.
2. **M8 evidence is thin until section 4 is run** (one local copy, newest bars of one regime, first 20 stocks A-Z). The design claims "no score change" only as far as the pass rule allows.
3. **Two scorers coexist until 29 Jan 2027.** Mitigation: the row 2 test and the "no production caller of `_upsert_prediction`" test.
4. **Migration in the evidence path.** Nullable columns and a new table only; no backfill; rehearsal; separate deploy and approval.
5. **The gate change (220 to 260) reduces which stocks Path B/C score.** Cautious direction, but visible: show `NoScore` reasons and count the band (section 4). The h05 lane's `MIN_BARS = 220` (`h05_protocol.py:91`, "the scorer's own requirement") belongs to row 11.
6. **`recipe_id` churn:** a feature-file edit changes the hash. That is exactly the event to record, and those files are pinned anyway.
7. **Dashboard blank words during an API outage.** Intended (cautious); the score still shows.
8. **Revision volume** is bounded by corrections (49 rewritten rows in #272's data), not by scans.
9. **Past rewrites cannot be audited** (section 2.3).

### What it means for each system
- **h05 lane:** nothing before 29 Jan 2027. Rows 1-8 add files and tables only, and do not touch `ml/features.py`, `market_context.py`, `sector_map.py` or `predict.py`. h05 calls `predict_instrument` only as a labelled diagnostic (`brain/lanes/h05_service.py:169`) and scores its primary number with its own code, so row 11 can change the diagnostic's gate (220 to 260) without moving the primary score; the h05 protocol must say so when re-pinned.
- **Brain:** modules stay pure and unchanged. Path C keeps its output shape; only the reader's call changes (row 9). Brain decision rows keep the score as today; the recipe lands in the ledger copy of the run (row 6), not inside a module.
- **v1 bot:** no order, size, stop or limit logic is touched. Path A's output is identical by test; only where the window is loaded changes (row 10), after 29 Jan 2027 by recommendation. Paper mode unchanged.
- **#616 acceptance (the issue has no numbered list; its Proposal bullets):**
  - One function and one window for A, B, C: rows 1, 9, 10, 11 (complete only after row 11).
  - Every stored score records its recipe: rows 5, 6, 7 (ledger and revisions; old rows say "not recorded").
  - No silent overwrite: rows 5 and 7 (the overwrite code itself is deleted in row 11).
  - M8 verified on a copy before changing anything: section 4.
  - M7: row 3. M10: row 4.

## 7. Open owner decisions

- **D1 Where the recipe is stored.** (a) Two nullable columns on `score_ledger` and on the revision table (recommended); (b) text in `score_ledger.note`, no migration, no index, weak.
- **D2 How corrections are kept (M4).** Option R revision log + guarded current row (recommended); Option W write-once, corrections dropped; Option S frozen first row + revision log. **D2b:** add the database trigger that freezes evaluated rows (recommended: yes).
- **D3 The one window.** 400 (recommended) or 310.
- **D4 The one history gate.** 260 (recommended, cautious) or 220.
- **D5 Dashboard when the server numbers are unavailable.** Show the score and no word (recommended) or fall back to the old constants.
- **D6 Old rows.** Leave `recipe_id` null (recommended) or label by date range as "inferred" (served formula from 5 Oct 2026).
- **D7 When Paths A and C move to the one function.** After 29 Jan 2027, in the order B, A, C (recommended); or earlier for A and C only (owner gate; the h05 pin does not cover them). Not recommended: it means two scorers for about eight weeks for no customer benefit.
- **D8 `stock_score_history`.** Leave as the display trail (recommended) or derive it from the ledger.
- **D9 Owner gate per slice.** Confirm that approval for decision-file PRs (rows 9, 10, 11) is given per PR (recommended), not once for the whole feature.
- **D10 h05 re-pin.** Row 11 edits `predict.py` and must re-pin the h05 hash. Confirm the owner will approve that on or after 29 Jan 2027, once the run 1 verdict is recorded.

## 8. Not verified

- No database was read, nothing in section 4 was run, no test was run (design only).
- The old `predictions` rows rewritten in the past, and their pairing with outcomes, cannot be counted.
- Whether the Dashboard's "bearish" regime equals `nifty_trend_regime < 0` is not verified (section 4 covers it).
- The file for the M10 copy line is not chosen.
- "28 Jan 2027" for the end of h05 run 1 is taken from the issue; the code in `brain/lanes/` contains no such date.
- `ml_swing.py:108-113` (context frames bounded at the scored bar) is cited from reading the code around `:108-114`, not a single exact statement.
