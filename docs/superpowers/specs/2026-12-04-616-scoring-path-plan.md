# #616 Plan: one scoring path, a stored input recipe, no silent overwrites (2026-12-04, IST)

Issue: #616 (split from #325 P5; mismatches M4, M7, M8). Parent: Feature 1 #218. Related: #272, #316, #325, #353.
Baseline: `origin/main` `f40bb194`, branch `docs/616-scoring-path-plan`. File:line references are to that SHA.
**Plan only.** No application file was changed. One read-only measurement (M8) was run on the local dev database and is reported in section 3. No production access, no `.env` read, no push, no PR. Nothing here is approved: every migration, every frozen-file change and every wording choice below is an owner decision (section 8).

## Plain-English summary

1. **The same stock is scored in three places.** The classic scan (Path A), the "Refresh now" / model-prediction code (Path B) and the Brain (Path C, which calls Path B). They use different amounts of price history (310 bars versus 400) and different "enough history" gates (260 versus 220 bars). People worried the two history lengths could give slightly different scores.
2. **We measured it (M8). They do not.** On a copy of the local data, 20 stocks per model, 5 days each, 300 score pairs in all: the 310-bar and 400-bar scores were **identical to the last decimal** (largest difference 0.0). The inputs themselves differed by at most 0.0000003 (the smoothing "warm-up tail" of two indicators), too small to move any model output. No score crossed a buy or sell line. So choosing one window is a **no-score-change** cleanup. The remaining risk is duplicated code, not a different number.
3. **A saved score can be silently replaced.** `predictions` rows are overwritten when the same bar is scored again (`ml/predict.py:192-198`), while the outcome fields (`actual_return`, `was_correct`) stay on the row. So a result can end up attached to a score it was not made from. The `score_ledger` table already does this correctly (write-once, numbered revisions); `predictions` and `stock_score_history` do not.
4. **A stored score does not say how it was made.** Since 5 Oct 2026 production scores with a different `obv_slope` formula than the models were trained on (#272). A number saved today cannot say which recipe made it.
5. **The classic Dashboard hard-codes its words.** Its BUY/WATCH/SELL words use fixed 0.60 and 0.35 in the page (`Dashboard.tsx:34-45, 248-249`), while the strategy reads its bars from settings and the strategy row. Today the numbers agree; the day a setting or a strategy override changes, the page and the bot disagree and nothing fails.
6. **Plan:** one scoring function in a new file, one 400-bar window, a recipe tag saved with every score, no overwriting (new revision instead), and the Dashboard reading the server's real bars. Slices 1-3 touch no frozen file and can start any time after owner approval. Anything that edits `ml/predict.py`, `strategies/ml_swing.py`, `services/engine.py` or `brain/reader.py` waits until **28 Jan 2027** (h05 run 1 ends) and needs the owner's approval script.

## 1. The three paths today

| Path | Where | History window | "Enough history" gate | What it does with the score | Frozen? |
|---|---|---|---|---|---|
| A: v1 scan | `strategies/ml_swing.py:88-134` (`evaluate`), called from `services/engine.py:136,146` (loads `min_bars_required() + 50` = **310** bars) | 310 | `min_bars_required()` = 260 (`ml_swing.py:88-92`) | Scores, applies buy bar (`min_confidence` or 0.60, +0.10 in a NIFTY downtrend, `:136-142`) and exit; writes `signals`, `stock_score_history`, `score_ledger` (`services/score_history.py`) | `strategies/` dir and `services/engine.py` are in the trial freeze (`tests/trial_freeze.py:13,34`) |
| B: prediction | `ml/predict.py:68-120` (`predict_instrument`), `:123+` (`predict_watchlist`), `POST /ml/predict` | newest **400** (`predict.py:77`) | 220 (`:78`), then any NaN input = no score (`:92`) | Upserts `predictions` (`:169-198`) | Trial freeze AND h05 hash-pin (`brain/lanes/h05_protocol.py:72`, until 28 Jan 2027) |
| C: Brain live re-score | `brain/reader.py:462-498` (`model_probability`) calls Path B | 400 (via B) | 220 (via B) | Returns `(p, buy level, model label)` to the Brain; stores only in `brain_decisions` (`brain/service.py:310`), never in `predictions` | `brain/reader.py` in the trial freeze (`:22`) |

Same inputs builder in all three: `ml/features.py` `build_features` (hash-pinned by h05, `h05_protocol.py:69`), with the context frames from `ml/market_context.py`. Path A bounds the context frames at the scored bar (`upto=as_of`, `ml_swing.py:108-114`); Path B loads them unbounded, which is the same at the newest bar. Paths A and B contain the same ten lines of "scale, predict, probability" copied twice (`ml_swing.py:127-133`, `predict.py:98-103`).

Storage of the result today:

| Table | Written by | Overwrite behaviour |
|---|---|---|
| `predictions` | Path B (`predict.py:169-198`) | `ON CONFLICT (model, instrument, ts) DO UPDATE` replaces class, probability, price, inputs, label kind. The update list does not touch `actual_return`, `was_correct`, `evaluated_at`, so an evaluated row keeps its outcome while its score changes (read from the code; not measured) |
| `stock_score_history` (`db/models/trading.py:453`) | Path A via `score_history.record_stock_scores`; held-read | One row per stock, model and IST day; a second scan replaces it ("`uq_stock_score_day_model`") |
| `score_ledger` (`db/models/identity.py:97`) | Path A (same call), Brain runs (`services/identity/ledger.py:263`), backfill | **Write-once.** Same key and same value = no-op; same key and a different value = a new numbered revision with `supersedes_id`; the database refuses update and delete. It stores model id, name, version, score, status, `input_cutoff`, `scan_key`, `note`. **It has no field for the input recipe** |

## 2. What #272 and #325 already established

- A displayed score is `round(100 x probability)` of the recipe "as served": newest 400 bars, volume-denominator `obv_slope` (#272 section 8 item 1). Under the training recipe the same stock scores differently (KEC 76 served versus 81 training basis).
- 49 saved `predictions` rows were rewritten under the new `obv_slope` code; 539 of 637 saved rows were scored on a bar that was not final and later corrected (#272 section 8 items 2-3). Bar freshness itself is #316.
- Warm-up gates differ: `predict.py` 220, `ml_swing.py` 260, the models themselves need 252 (model 2) or 272 (16/17) (#272 section 8 item 5). A stock with 220-271 bars is "not scored" with no reason code.

## 3. M8 result (measured, read-only)

**Question.** Does the 310-bar window (Path A) give a different score from the 400-bar window (Paths B/C)?

**Method.** Script `backend/scripts/research/m8_window_check.py` (research only, not wired anywhere). Local dev database `swing_trade_ml` on port 5433, newest candle 2026-09-08 18:30 UTC (the same copy the #272 D1-A run used, reached with the committed test credentials from the environment, never printed; session `default_transaction_read_only=on`; SELECT only; the `instruments.security_id` SELECT shim of `r4_d1a_run.py`). Models 2, 16, 17 were copied out of the local Docker stack (`swingtrademl-main-local-api-1`, `/app/data/models/`) and **sha256-verified against the frozen hashes** in `h05_protocol.EXPECTED_MODELS` (all three matched). For the first 20 stocks (A-Z) of each model's own active paper strategy list (mid and small: symbols in both lists excluded, the h05 rule), and for each of the newest 5 bars of each stock (100 score pairs per model), the inputs were built twice from the same stored candles with the serving feature code as-is (`ml.features.build_features`): once on the newest 310 bars, once on the newest 400 bars, both with the market, sector, VIX and breadth frames bounded at the scored bar. Scores use each artifact's own scaler and estimator. Only stocks with at least 405 stored bars were used, so the two windows are genuinely different.

**Result.**

| Model | Stocks x bars | Pairs scored | Max abs score difference | Mean abs score difference | Crossings of buy bar 0.60 / 0.70 or exit 0.35 | Largest input difference (worst input) |
|---|---|---|---|---|---|---|
| 2 `swing_classifier` | 20 x 5 | 100 | 0.0 | 0.0 | 0 | 1.2e-7 (`adx_14`) |
| 16 `swing_classifier_midcap` | 20 x 5 | 100 | 0.0 | 0.0 | 0 | 1.2e-7 (`adx_14`, `rsi_14`) |
| 17 `swing_classifier_smallcap` | 20 x 5 | 100 | 0.0 | 0.0 | 0 | 3.1e-7 (`adx_14`) |

The scores were not trivially equal: the 300 pairs span 0.03 to 0.91, 81 of them are at or above 0.60 and 120 at or below 0.35, so crossings were possible and none happened. The only inputs that differ at all are the two smoothed indicators `adx_14` and `rsi_14` (EMA warm-up tails), by 3e-7 at most; a tree model's output did not move.

**Reading.** M8 is **not a real mismatch for the stocks and days tested**: moving every path to one 400-bar window should leave scores unchanged. **Limits, stated plainly:** one local copy with a newest bar of 2026-09-07 IST; 5 bars per stock (the newest ones), so one market regime; the first 20 stocks A-Z, not a random sample; only stocks with 405+ bars (stocks with 260-404 bars have the same window in both paths because both take all they have, so the two windows coincide by construction, but this was not measured); the 220 versus 260 gate difference is a different question (which stocks are scored at all) and is **not** answered by this measurement. Raw rows are in the scratchpad JSON of this run; they are not committed (the script regenerates them).

## 4. Design: one scoring function, one window, a recipe tag

### 4.1 One function

New module `backend/src/swing_trade_ml/ml/scoring.py` (a new file, so not in the freeze list and not hash-pinned by h05; it is imported by nothing until slices 4-5):

- `score_stock(db, instrument, model, *, as_of=None, bars=SCORING_BARS) -> ScoreResult | None`. One place that loads the newest `SCORING_BARS` (= 400) candles up to `as_of`, loads the four context frames bounded at `as_of`, calls `build_features`, takes the last row, applies the model bundle's scaler and estimator, and returns the probability, the inputs row, the scored bar's timestamp and an `InputRecipe`.
- A pure inner function `score_frame(df, ctx, bundle) -> (p, row)` with no database access, so tests need no Postgres.
- A single reason for "no score" (`too_little_history`, `missing_input`, `no_model`) instead of a bare `None` (#272 section 8 item 5, #325 P6).
- Later (slices 4-5) `predict_instrument` and `ml_swing.evaluate` become thin wrappers over it. Their behaviour, signal shape (4 dp probability, EXIT confidence = 1 - p) and thresholds stay exactly as today. The Brain (`reader.py:462`) needs no edit: it already calls `predict_instrument`.

### 4.2 One window

**400 bars** (recommended, owner decision D3). It already serves paths B and C and h05, covers the 252-bar 52-week high with headroom, and M8 shows no score change from moving Path A to it. The extra bars cost one slightly larger candle read per stock per scan.

The "enough history" gate is a separate decision (D4): `scoring.py` will have exactly one minimum-bars constant. Choosing 260 (Path A) is the cautious choice (fewer stocks scored, never more aggressive); 220 (Path B) would let Path A score stocks it skips today (between 252 and 259 bars) and so is not recommended for the trading path.

### 4.3 The input recipe tag

Every stored score carries a small, comparable record of how it was made:

| Field | Meaning | Example |
|---|---|---|
| `scorer` | which function and path | `scoring.score_stock/v1`, caller `A` / `B` / `C` |
| `obv_basis` | served versus training formula for `obv_slope` | `served_volume_denominator` or `training_basis` |
| `bar_window` | bars requested and bars actually used | `400 / 400` |
| `min_bars_gate` | the history gate in force | `260` |
| `model` | id, name, version, artifact sha256 (first 16) | `2 swing_classifier v2 d3a73b09a7b658e9` |
| `feature_code_sha` | line-ending-normalised sha256 of `ml/features.py`, `market_context.py`, `sector_map.py` (same method as `h05_protocol.FEATURE_CODE_SHA256`; `predict.py` is excluded because after slice 5 it only wraps) | `96250895...` |
| `scored_bar_ts`, `bar_final` | the candle scored, and whether it was a settled end-of-day bar (hook for #316) | |
| `recipe_id` | first 16 hex of sha256 of the canonical JSON of the fields above except the bar fields | one short string to compare |

`recipe_id` lets any reconciliation say "these two numbers came from the same recipe" with a single equality test. The full record is kept next to it (JSON) so a mismatch can be explained, not only detected.

Storage (decision D1):

- **Recommended (migration):** add `recipe_id text` and `recipe jsonb` (both nullable) to `score_ledger` and to the new revision table in 4.4. Old rows stay NULL, meaning "recipe not recorded", never guessed (D7).
- **No-migration fallback:** write `recipe_id` into the existing `score_ledger.note` text. Searchable only by text; no index; fine for a first step but weak.
- Interim without any frozen file: Path A's ledger write goes through `services/score_history.py` (not frozen), which can stamp the static Path A recipe (310 bars, served basis, current feature code sha) at that single call site.

### 4.4 No silent overwrite (M4)

`score_ledger` already implements the rule (write-once, numbered revisions with `supersedes_id`, refused update/delete). The gap is that `predictions` and `stock_score_history` still overwrite. Options (decision D2):

- **A (recommended).** New append-only table `prediction_revisions` (prediction key, revision number, probability, class, price, inputs JSON, `recipe_id`, `recipe`, `scored_at`, `supersedes_id`), with the same database rule as the ledger (no update, no delete). `_upsert_prediction` stops using `DO UPDATE`: the first score creates the `predictions` row and revision 1; a re-score with a different value writes revision N+1 and leaves the `predictions` row (and its attached `actual_return`, `was_correct`) as first scored. Readers that want "latest" use the newest revision; evaluation jobs use the revision that existed at the time. Identical re-scores (same value within the ledger's 1e-12 tolerance) write nothing.
- **B.** Keep one `predictions` row and add `ON CONFLICT DO NOTHING`, dropping corrections. Simplest, but then a settled-bar correction is lost (the same bar is often re-scored precisely because the first read was not final), so a later number can no longer be shown. Not recommended.
- **C.** Keep overwriting but append the old value to `predictions.features` history. No new table but mixes inputs with history and cannot be made database-immutable. Not recommended.
- `stock_score_history` (display trail, one row per IST day): leave as is for now; derive it from the ledger's latest revision in a later cleanup (D8). The ledger is the record of truth.

### 4.5 Dashboard word reads the server's bars (M7)

Verified from code: `Dashboard.tsx:34-45` hard-codes `EXIT = 0.35`, `WATCH_GAP`/`STRONG_GAP = 0.1`, and `:248-249` computes `buyBar = 0.6 + (bearMarket ? 0.1 : 0)` with `bearMarket = regime.data?.regime === 'bearish'`. The strategy instead uses `params.min_confidence or real_question.min_confidence()` (`ml_swing.py:136`), adds 0.10 when `nifty_trend_regime < 0` (`:140-142`), and exits at `exit_confidence_for(strategy)` (`services/exit_policy.py:55-72`: `ML_EXIT_CONFIDENCE` 0.35, the real-question value when that switch is on, or the strategy row's own `exit_confidence`). With today's settings the numbers match; they diverge as soon as the real-question switch, a strategy override or a changed setting is used. Whether the "bearish" regime endpoint and `nifty_trend_regime < 0` always agree (both a 50/200-day average cross: `market_context.py:208` and the features) was **not** verified; the fix removes the question.

Fix (not frozen files, so it can ship before 28 Jan; decision D5): add `GET /ml/thresholds` in `api/v1/endpoints/ml.py` returning `{buy_bar, buy_bar_downtrend_boost, exit_confidence, watch_gap, strong_gap}` computed from `real_question.min_confidence()`, `exit_confidence_for(strategy)` and the strategy's own `bear_market_confidence_boost` (the existing `score-trail` endpoint already returns `exit_confidence` from `exit_confidence_for(None)`, `ml.py:351`, so the pattern exists). `Dashboard.tsx` reads it and passes the values into `actionFor`. If the call fails or is loading, **the page shows the score and no action word** (the cautious choice; no fallback to the old constants, which would reintroduce silent drift). The `STRONG`/`WATCH` gaps stay a presentation choice of the page but are returned by the server so they can be changed in one place. The classic page word is advisory only (`Dashboard.tsx:30-31` says real BUY/SELL come from the strategy and portfolio engines); no order, size, stop or limit changes.

## 5. Constraints

- **`ml/predict.py`** is hash-pinned by the h05 lane (`h05_protocol.py:72`, sha `4c1c53e8...`) and is in the trial freeze. It cannot change before **28 Jan 2027** (h05 run 1 end). Editing it earlier would stop the lane. The new `scoring.py` and everything that only adds files avoids this.
- **`strategies/ml_swing.py`, `services/engine.py`, `services/exit_policy.py`, `brain/reader.py`** are in the trial freeze (`tests/trial_freeze.py`). Any change needs the owner to run `scripts/approve_trial_change.py` (never hand-edit `tests/trial_freeze.json`) and each needs a "behaviour changed: none, proven by the parity test" note.
- **`ml/features.py`, `market_context.py`, `sector_map.py`** are hash-pinned by h05 and frozen: `scoring.py` imports them and never edits them. `scoring.py` is a new file and is not in h05's `FEATURE_CODE_SHA256`, so adding it does not trip the lane.
- Schema migrations and model activation need owner approval (AGENTS.md). Migration needs the existing round-trip rehearsal (`scripts/rehearse_p0_migration.py`) and the `check_migrations` CI step.
- Paper trading only; no order, size, stop or limit logic is touched by any slice. Decisions only move toward caution: the unified gate keeps 260.
- Brain modules stay pure; the recipe is built in the caller (`brain/service._store` / ledger writer), not inside a module.

## 6. Slicing plan

Each slice is one PR, one purpose, focused tests; one full regression and one review per feature, per the owner's risk-based testing rule (not per PR).

| # | Slice | Touches | Needs | Tests |
|---|---|---|---|---|
| S1 | `ml/scoring.py`: `score_frame`, `score_stock`, `InputRecipe`, `recipe_id`, reason codes. Not imported by anything. | new file only | owner approves plan | Golden parity on a synthetic frame: `score_frame` output equals the existing copied-out logic of `predict_instrument` and `ml_swing.evaluate` to 1e-12 for a fixed seeded bundle; 310 versus 400 window equal (the M8 claim, on synthetic data, pure); recipe_id stable under key order and changes with each field; reason codes; no import of `predict.py`/`ml_swing.py` |
| S2 | M7: `GET /ml/thresholds` plus Dashboard reads it; no word when unavailable | `api/v1/endpoints/ml.py`, `Dashboard.tsx`, api client | D5 | Backend: endpoint returns the strategy's `min_confidence`, the downtrend boost, `exit_confidence_for` (monkeypatch a strategy override and the real-question switch); frontend: `actionFor` given server numbers, no word on error; `npx tsc --noEmit -p .`; a test that the page has no `0.35` / `0.6` literal left |
| S3 | Migration: `recipe_id`, `recipe` on `score_ledger`; `prediction_revisions` table with immutability rule | `alembic/versions`, `db/models`, `services/identity/ledger.py` (not frozen), `services/score_history.py` (stamp the static Path A recipe) | **D1, D2, D7**; migration rehearsal | Migration up/down round trip; ledger append with recipe; same value is a no-op; different value is a revision; update/delete refused; legacy rows stay NULL; DB tests need Docker Postgres up |
| S4 | `predict.py`: `_upsert_prediction` writes revisions, `predict_instrument` calls `score_stock` | `ml/predict.py` (frozen + h05 pin) | **after 28 Jan 2027**, owner approval script, h05 re-pin by owner, D2/D3/D4 | Existing predict tests unchanged and green; new: re-score of the same bar with a changed input creates revision 2 and leaves `actual_return` on the first row; identical re-score writes nothing; evaluation job reads the revision at the time |
| S5 | `ml_swing.evaluate` and the Path A bar load call `score_stock` (400 bars, one gate) | `strategies/ml_swing.py`, `services/engine.py` (frozen) | **after 28 Jan 2027**, approval script, D3/D4 | Signal output byte-identical for the golden fixtures (probability 4 dp, EXIT = 1 - p, thresholds, +0.10 downtrend); engine passes the same test suite; the M8 script rerun on the copy at that time shows max difference 0.0 or states otherwise |
| S6 | Show the recipe where a score is explained (stock trail tooltip, reconciliation reports); `recipe_id` equality check in score reports | frontend (new look), report code | after S3 | Equality-of-recipe display; "recipe not recorded" shown for legacy rows, never a guess |
| S7 (optional) | `stock_score_history` derived from ledger (D8) | `services/score_history.py` | owner call | Trail unchanged for existing data |

S1, S2 and S3 can proceed in parallel; S4 and S5 are blocked by the date and the freeze, not by each other. Order after the date: S4 first (storage), S5 second (the trading scan), because S5 changes the file that decides trades.

## 7. Risks

1. **A behaviour change hidden in "just a refactor".** Mitigation: golden parity tests (S1), byte-identical signal fixtures (S5), the M8 script as a rerunnable check, and the owner's approval script for every frozen file.
2. **M8 covers 20 stocks x 5 recent bars per model on one local copy.** Stocks with unusual histories (splits, gaps, short history), other regimes, or the 220-259 gate band are not covered. Mitigation: S5 reruns M8 on a fresh copy and reports any pair that differs; do not claim "identical" beyond that sample.
3. **Migration on production.** New nullable columns and a new table are low-risk, but the ledger/identity tables are in the sealed-trial data path. Mitigation: nullable only, no backfill of old rows, round-trip rehearsal, deploy separately with its own approval.
4. **Volume.** Revisions only on changed values, so growth is bounded by corrections (49 rewrites in a month of data), not by scans.
5. **`recipe_id` churn.** A comment-only edit to `features.py` changes its sha. Mitigation: the same line-ending normalisation as the freeze, and those files are frozen anyway; a changed sha is exactly the event the tag should record.
6. **Gate change (D4) silently changes which stocks are scored.** Mitigation: choose 260 (cautious) and show "too little history" with a reason code (P6).
7. **Dashboard shows no word when the server call fails.** Intended (cautious), but users may see more blank words during an outage; the score itself still shows.
8. **Hash pin on `predict.py` makes S4 late.** Until then M4 stays open for `predictions`; the ledger already protects the record. A temporary reader rule (prefer the ledger over `predictions` for reports) is a no-code option.
9. **Evaluation drift.** The `predictions` outcome backfill job must read the revision that existed when the horizon began, not the newest; this is a test in S4.

## 8. Owner decisions (numbered; none taken)

- **D1 Where the recipe is stored.** (a) New nullable `recipe_id` + `recipe` columns on `score_ledger` and the revision table (migration; recommended); (b) text in `score_ledger.note`, no migration.
- **D2 How corrections are kept (M4).** (A) new append-only `prediction_revisions` table (migration; recommended); (B) keep the first score only, drop corrections; (C) keep overwriting with a history blob.
- **D3 The one bar window.** 400 (recommended; no score change per M8) or 310.
- **D4 The one "enough history" gate.** 260 (cautious, recommended) or 220.
- **D5 Classic Dashboard when the server bars are unavailable.** Show the score and no word (recommended) or fall back to the old fixed numbers.
- **D6 Timing of the frozen-file slices.** After 28 Jan 2027 and after the h05 run 1 verdict (recommended), or earlier only with an owner re-pin that ends the sealed lane (not recommended).
- **D7 Old rows.** Leave `recipe_id` NULL ("recipe not recorded", recommended), or add an inferred tag by date range (served formula from 5/6 Oct 2026; training formula before), clearly labelled "inferred".
- **D8 `stock_score_history`.** Leave as the display trail (recommended for now) or derive it from the ledger in S7.
- **D9 Approval script runs.** Each of S4 and S5 needs the owner to run `scripts/approve_trial_change.py` with a recorded reason; confirm that is accepted per slice rather than once.

## 9. Not done / gaps

- No score, stored row, threshold, setting or frozen file was changed. The M8 script reads the database and does not write.
- The model artifacts used by M8 are the copies in the local Docker stack, sha256-matched to the frozen hashes; the production artifacts were not touched or compared.
- M7: the equivalence of the "bearish" regime endpoint and `nifty_trend_regime < 0` was not tested; the proposed endpoint makes it unnecessary.
- The 220 versus 260 gate effect on how many stocks are scored was not counted.
- No test was added or run in this task (plan only); the M8 script was run once and its numbers are in section 3.
