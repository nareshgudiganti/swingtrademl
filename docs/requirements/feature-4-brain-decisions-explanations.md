# Feature 4 requirements: Brain decisions and explanations (#283)

Status: **Approved direction (4 Dec); final for merge.** State at 4 Dec 2026 evening IST: defects X1 to X3 are fixed on `main` (PR #645,
merged 14:57 IST, `5dbc5e7b`, not deployed); X4, X6, X7, X8 each have an open fix PR; X5 is not built (owner deferred it to #261 S3). The
verification PRs #631 to #635 and the #261 S1 builder (PR #641) are ready for review. The last section (13) is the close-out checklist.
Source: the code on `origin/main` at `28669c89`, re-checked at `cbfa4eab` (4 Dec, after PR #598, #603 and #627), the verification
notes for #242 (`docs/verification/242-brain-evidence.md`), #243 (`docs/verification/243-market-context.md`) and #253
(`docs/verification/253-no-trade-missing-risk.md`), the issue text of #261 and #275 to #278, and #341 with the owner's decision of 3 Dec.
Parent feature: #229. Child issues: #242, #243, #261 (with #275, #276, #277, #278), #283, #341.
Shared dependencies owned by other features: #238 (G9 and A2), #244, #253, #263, #325, #326, #385.

This file proposes no new trading rule, threshold, target, stop or limit. Every number named here already exists in the app.
Approval covers the requirements and the decisions in section 9. It does not approve any merge, deploy, frozen-file change or
migration: each build item in section 10 still needs its own approval.

Words used: **decision** = one stored row in `brain_decisions` for one stock in one run (an idea or a holding). **Word** = the one-word
answer: TRADE, WATCH, WAIT or AVOID for an idea; HOLD, MONITOR, REDUCE or EXIT for a holding. **Banner** = the market mode for the
whole run: NORMAL, DEFENSIVE or NO NEW TRADES. **Check** = one step of the Brain's path for one stock (data quality, market state,
setup, memory, model opinion, risk gate, decision rules). **Explanation** = the reasons, the "what would have to change" lines and the
step-by-step view on the stock page. Backend paths are under `backend/src/swing_trade_ml/`.

## 1. What the user sees and does

**On every idea and holding** (Today, Discover, the ideas table, AI Decision, Stock Analysis)
- One word, and one first reason that names the real cause of that word. If a rule held the idea back, the card says so: the word it
  would have had, and why it was lowered (`downgraded_from`, `downgrade_reason`).
- For anything that is not a TRADE: "What would have to change" lines, each tied to the reason that stopped it, with the same numbers
  the rule used (`services/what_would_change.py`, `frontend/src/trademind/WhatWouldChange.tsx`).
- For a TRADE: the plan (buy zone, target, stop, horizon) and the score. A model score reads as a ranking, never as a chance of
  profit (`frontend/src/trademind/scoreText.ts`, `honest.tsx`).
- A held-back idea keeps its would-be levels in the record, but its size is zero. Screens must not present those levels as an
  instruction to buy.
- The banner with its headline, which names its own cause (missing risk gate, owner pause, stale market data, a module's warning).

**On the stock page: "How the brain thought about it"** (`frontend/src/trademind/brainSteps.ts`)
- The Brain's steps for that stock, built only from what the Brain stored. The step that stopped the idea is marked "Stopped here"
  with the stored reason. Facts stored for the whole run (data check, market mode, score) show for every stock. Any later step says
  "Not recorded", never a guessed pass. The learning step only appears after an idea has ended.
- Similar past cases and the market and sector context (verified in #243).

**What a member sees versus the owner**
- A member sees the stock's verdict and nothing about the owner's account: no size, no room, no limit text, no overrule notes
  (`api/v1/endpoints/brain.py:146-183`, `services/public_verdict.py`).
- The raw run trace and the Observatory are owner-only (`api/deps.py:229`; Observatory router `brain_observatory.py:57-60`).

**Nothing a user does here places an order.** The Brain runs in practice mode. Explanations are read-only.

## 2. Missing, stale or failing data (decisions only move toward caution)

Held today, verified against the code and tests:

| Rule | Code | Test |
|---|---|---|
| No input can make a word or the banner bolder (7,776-situation grid) | `brain/contracts.py:300` (`downgrade` is a no-op unless more cautious) | `test_brain_caution_only.py:118,162` |
| Risk gate (M07) missing, crashed, too slow or returning rubbish: banner NO NEW TRADES, every TRADE lowered, no size | `brain/constitution.py:25,63,107` | `test_bad_data_drills.py:312` |
| The risk gate cannot be switched off | `brain/module.py` (only M07 is mandatory) | `test_bad_data_drills.py:325` |
| Stale, missing, NaN or zero prices, missing NIFTY, a week with no data: never bolder; stale stocks get no new trade | M01 into `constitution.py` | `test_bad_data_drills.py:571-668` (10 drills) |
| A risk-gate refusal becomes WATCH and quotes the gate's own reason | `brain/modules/m08_decide/rules.py:65` (`_risk_check`) | `test_brain_evidence_verification.py:387` (16 real refusals) |
| No banner written by any module: "Market state is unknown" | `constitution.py` `enforce` | `test_brain_evidence_verification.py:482` |
| No similar past cases: no rate shown and the "lost money" rule is silent | M05; see Feature 2 AC-11 | `test_market_context_verify.py:402` |

Open gaps:
- **G-A (#341) FIXED 4 Dec 2026.** The fallback used to word the 5-day score as a percentage next to a 15-day plan. PR #598 merged
  (`0b2ea43d`): the score now reads as a ranking (`brain/score_wording.py`). AC-10 passes.
- **G-B (G9, owned by #238/#385)** A score from a 5-session model carries the 15-day plan horizon as its only horizon
  (`m08_decide/engine.py:179`). The owner decided on 3 Dec 2026 to keep the decision horizon at 15 days; the fix is a label only.
  Pinned by strict expected failures `test_brain_evidence_verification.py:516,528` and `test_horizon_385_mixup.py:44`.
- **G-C (#261)** A stock's record holds the reasons only up to the step that stopped it. There is no per-stock record of each check as
  pass, block or unavailable, so the stock page has to say "Not recorded" for later steps (`brainSteps.ts:4-8`). The run trace
  (`brain_runs.trace`, `contracts.py:83` `TraceEvent`) records each step's module and status for the whole run, not per stock.
- **G-D (#261, shared with Feature 2 A2)** A stored decision has no prediction id and no model version. The link to the model's record
  is stock + date + score (`db/models/brain.py:68-106`).
- **G-E (#242 limit)** Only single-cause scenarios are tested. When several causes apply at once, nothing proves the first reason is
  the deciding one.
- **G-F (#242 limit)** Two risk refusals (LIQUIDITY, CASH) are covered by copied text only, not produced by the real gate.

## 3. What the admin (owner) sees

Built:
- The daily Brain check, one stored record per trading day: run id, time taken, banner, counts of each word, modules dropped
  (`services/brain_daily_check.py:35-40`; `GET /brain/daily-checks`).
- The run trace: each step, which module answered, and whether it was used, shadow, fallback, skipped or rejected
  (`GET /brain/runs/{run_id}/trace`, owner-only).
- Run data quality: overall score, issues, and the list of stale stocks (`brain_runs.quality`).
- The Observatory, per stock: the decision, its reasons, the feature snapshot ("not observed" when none was stored), any owner
  overrule, and the outcome (counts only while the trial is sealed) (`brain_observatory.py:241`).

Not built (#261):
- Per-check counts for a run: how many stocks passed, were blocked, or had the check unavailable, for each check.
- Per-stock check rows with their inputs time and model version.

## 4. Dependencies

- **Modules:** M01 quality, M02 snapshots, M03 market state, M04 situations, M05 memory, M06 calibrated opinion (shadow in prod),
  M07 risk gate, M08 decision rules, M09 learning, M10 market judge, M11 sector, M12 stock setups.
- **Data:** daily candles, NIFTY 50, India VIX, sector indices, foreign-investor flows, NSE holidays, the watch list (see Feature 2).
- **Models:** the active 5-day model behind the fallback score (`brain/reader.py`), M06 (calibrated, shadow).
- **Jobs:** the nightly Brain run, the daily Brain check, the weekly health and learning jobs.
- **Other issues:** #244 and #253 (risk blocks stop paper buys; no trades without risk evidence) feed #277. #263 (5-day outcome ledger,
  closed) feeds #278. #325 (score and label mismatches), #326 (horizon flags, closed), #385 and #238 G9 (score horizon label).
- **Trial freeze:** almost every Brain file is on `backend/tests/trial_freeze.json`, including `brain/service.py`, `brain/runner.py`,
  `brain/contracts.py`, `brain/fallbacks.py`, `brain/constitution.py` and all of M01 to M10. `services/what_would_change.py`,
  `services/public_verdict.py` and `db/models/brain.py` are not on it.

## 5. Out of scope

- New decision rules, thresholds, targets, stops or limits.
- Orders, sizing, and the paper/live switch. Moving the Brain past practice mode.
- Model changes, retraining or activation, including turning M06 on.
- Frozen-file changes without the approval script.
- Unsealing the trial or showing sealed outcomes.
- Explanations written by a language model. Every explanation comes from a stored reason.
- A chance-of-profit figure for an uncalibrated score.
- 10-day or 15-day research horizons as product picks.

## 6. Acceptance criteria

Each is pass or fail. "Today" says what the check does on `origin/main` (`28669c89`) now. Backend tests are under `backend/tests/`.

| # | Criterion | Issue | Proving test | Today |
|---|---|---|---|---|
| AC-1 | Each idea rule gives its word, a first reason naming its cause, an evidence line and a matching "what would change" line. A new rule without a scenario fails the test | #242 | `test_brain_evidence_verification.py:95,100` | Passes on `main`: `test_brain_evidence_verification.py::test_every_idea_rule_has_a_scenario_so_a_new_rule_cannot_ship_unexplained`, `::test_each_idea_rule_gives_a_word_a_named_reason_evidence_and_a_what_would_change_line` (one case per rule). Re-run in PR #635: pass |
| AC-2 | Each holding rule gives its word with the cause first; the stop and first target fire exactly at their levels | #242 | `test_brain_evidence_verification.py:214,219,237` | Passes on `main`: `::test_each_holding_rule_gives_a_word_and_a_first_reason_that_names_the_cause`, `::test_the_first_target_and_the_stop_fire_exactly_at_their_levels`. Re-run in PR #635: pass |
| AC-3 | No input makes a word or the banner bolder | #242, #253 | `test_brain_caution_only.py:118,162` | Passes on `main`: `test_brain_caution_only.py` (7,776-situation grid). Re-run in PR #635 (266 backend tests): pass |
| AC-4 | A risk-gate refusal is a WATCH that names its cause and maps to a specific "what would change" line; every refusal the gate can give is mapped | #242, #277 | `test_brain_evidence_verification.py:387,395` | Passes on `main`: `::test_a_real_risk_gate_refusal_is_a_watch_that_names_its_cause_and_maps_to_a_specific_line` (16 real refusals), `::test_every_risk_rule_the_gate_can_return_has_a_mapped_line_or_is_listed_here_as_untested_by_construction`. LIQUIDITY now also goes through the real gate and CASH is shown unreachable: `test_verify_277_m07_m08.py::test_liquidity_refusal_through_the_real_gate_is_a_watch_that_maps_to_a_specific_line`, `::test_cash_refusal_cannot_be_reached_the_size_is_taken_from_the_cash_after_costs` (passes once PR #633 merges; G-F closed) |
| AC-5 | The numbers in "what would change" equal the numbers the rules use (sector top N, 15% drawdown, minimum position, defensive half size) | #242 | `test_brain_evidence_verification.py:118,133,411,419,427` | Passes on `main`: `::test_the_sector_line_quotes_the_same_top_n_the_rule_used`, `::test_the_drawdown_and_minimum_position_lines_quote_the_numbers_the_real_gate_uses`, `::test_the_minimum_position_line_quotes_the_minimum_the_real_gate_uses`, `::test_the_defensive_half_size_line_needs_the_minimum_divided_by_the_size_factor`. Re-run in PR #635: pass |
| AC-6 | A missing or failing risk gate gives NO NEW TRADES, no TRADE and no size; the gate cannot be switched off | #253, #277 | `test_bad_data_drills.py:312,325`; `test_brain_evidence_verification.py:459` | Passes on `main`: `test_bad_data_drills.py:312,325`; `test_brain_evidence_verification.py::test_no_risk_gate_gives_a_no_new_trades_banner_that_says_why_and_a_watch_that_maps_to_it`. Re-run in PR #635: pass. Also `test_verify_277_m07_m08.py::test_a_denied_verdict_is_caught_by_the_constitution_even_if_a_module_wrote_a_trade` (PR #633) |
| AC-7 | Stale or missing prices or a missing NIFTY never make a decision bolder; a stale stock gets no new trade | #253, #275 | `test_bad_data_drills.py:571-668` | Passes on `main`: `test_bad_data_drills.py:571-668`. Also `test_verify_275_m01_m03.py::test_without_the_data_gateway_no_stock_can_be_a_trade_and_the_reason_says_so` (PR #632). The old holes (NaN close, NaN NIFTY, week-old VIX) are X1 to X3, fixed by PR #645 (`test_f4_x1_x3_data_checks.py`) |
| AC-8 | The banner names its own cause (missing gate, owner pause, stale data, module headline, defensive suggestion, unknown) | #242 | `test_brain_evidence_verification.py:459,469,482,496` | Passes on `main`: `::test_an_owner_pause_and_stale_market_data_each_name_themselves_in_the_banner`, `::test_a_banner_a_module_wrote_keeps_its_own_headline_and_a_missing_one_says_the_state_is_unknown`, `::test_a_defensive_suggestion_from_a_market_situation_becomes_the_banner_headline`. Customer screen under NO NEW TRADES: fixed by open PR #643 (X4) |
| AC-9 | A TRADE states its plan and a score not called a probability | #242 | `test_brain_evidence_verification.py:165` | Passes on `main`: `::test_a_trade_states_its_plan_and_a_score_that_is_not_called_a_probability`. Customer screen: no TRADE can show under a NO NEW TRADES banner once PR #643 (X4) merges |
| AC-10 | The fallback never words an uncalibrated 5-day score as a "%" chance, and says the 15-day plan is a separate reading | #341 | `test_brain_evidence_verification.py:527,534,572,583,591` | Passes on `main` (PR #598, `0b2ea43d`; #341 closed): `::test_341_the_no_record_line_gives_the_raw_score_as_a_ranking_number_never_a_percent`, `::test_341_the_fallback_names_the_5_day_model_and_shows_the_score_as_a_ranking_not_a_percent` and the other `test_341_*` tests |
| AC-11 | The screen says the score is the 5-day model's ranking and the plan is the Brain's 15-day plan (owner decision A6: decision horizon stays 15); the score's own horizon is stored with the decision | #238 G9, #385, #261 | wording: `test_brain_evidence_verification.py:511,541`; stored horizon: `test_horizon_385_mixup.py:44` (strict xfail) | Passes once PRs #641 and #661 merge. Wording on `main` (PR #598). Stored score horizon: `brain_decisions.prediction_horizon_days` (#261 S2/S3, PR #661), `test_verify_276_m04_m06.py::test_the_stored_decision_row_carries_prediction_id_model_identity_and_score_horizon`. `horizon_days` stays the 15-day plan (A6) |
| AC-12 | A held-back idea keeps its would-be levels but has zero size | #242 | `test_brain_evidence_verification.py:172` | Passes on `main` for the backend: `::test_a_held_back_idea_keeps_its_levels_as_the_would_be_plan_but_has_no_size`. No test yet that screens avoid showing those levels as an instruction (not required for this release) |
| AC-13 | A member gets the stock verdict only (no size, room, limit or overrule text); the trace and Observatory are owner-only | #242 | `test_brain_public_verdict.py`; `test_brain_member_owner_routes.py:54,65` | Passes on `main`: `test_brain_public_verdict.py`, `test_brain_member_owner_routes.py:54,65` (re-run in PR #635: pass). Same word on every screen holds per audience: owner screens show the stored word; members get `public_fields` (`services/public_verdict.py`), which may restore TRADE for a capacity-only refusal under a NORMAL banner (by design, owner decision G11 / Feature 2). After PR #643 no customer screen shows TRADE under NO NEW TRADES |
| AC-14 | The stock page marks the deciding step "Stopped here", shows "Not recorded" for later steps and never a guessed pass | #242 | frontend tests importing `brainSteps.ts` (`newLook.test.tsx`, `whyNoTradeCard.test.tsx`, `oneWord.test.ts`) | Passes once PR #635 merges: `frontend/src/trademind/brainStepsHonesty.test.ts` (11 tests; stop at each of steps 1-7, later steps "Not recorded", no guessed pass). Untrue "saves every step from 7 Nov" text fixed by PR #640 (X7, `newLook.test.tsx`) |
| AC-15 | Market, sector and similar-case context use nothing after the run date | #243 | Feature 2 AC-8 and AC-11 (`test_market_context_verify.py:98,144,257,374,387,402`) | Passes on `main`: `test_market_context_verify.py:98,144,257,374,387,402` (Feature 2 AC-8 and AC-11) |
| AC-16 | When several causes apply at once, the first reason is the most cautious, deciding one | #242 (G-E) | none | Passes once PR #633 merges: `test_verify_277_m07_m08.py::test_any_mix_of_causes_gives_the_most_cautious_word_and_that_causes_reason_first` (all 247 mixes of 2 to 8 idea rules), `::test_the_most_cautious_cause_wins_even_when_the_risk_rule_ran_first`. Limit pinned by `::test_limit_a_cause_no_more_cautious_than_the_current_word_leaves_no_trace_in_the_record` (a cause no more cautious than the word is not stored: #261 S4) |
| AC-17 | Data quality, inputs and market state (M01 to M03) are traced for a normal case and a missing or stale case, with timestamps and unavailable states | #275 | none specific | Passes once PR #632 merges: `test_verify_275_m01_m03.py` (control tests plus the X1 to X3 pins). X1 to X3 are fixed on `main` by PR #645, tests `test_f4_x1_x3_data_checks.py`. Per-stock reason and bar date are not stored (pinned: `::test_a_stale_stock_is_listed_by_name_but_its_reason_and_bar_date_are_not_stored`, #261) |
| AC-18 | Pattern tags, the no-similar-case state, the model version and the forecast horizon reach the decision correctly (M04 to M06) | #276 | partly: `test_brain_m12_stock.py`, AC-11 | Passes once PRs #631 (merged), #644 and #661 merge: tags and score source verified (`test_verify_276_m04_m06.py`); model version and score horizon stored per decision (#261 S2/S3, PR #661, `test_brain_decision_evidence_store.py`) |
| AC-19 | A strong score cannot override a risk block or blocked capacity, and the screen shows the recorded reason (M07, M08) | #277 | partly: AC-3, AC-4, AC-6 | Passes once PR #633 and PR #643 merge: `test_verify_277_m07_m08.py::test_a_top_score_with_a_risk_refusal_is_a_watch_with_no_size_and_the_refusal_first` (7 refusals x 4 scores), `::test_a_blocked_capacity_run_end_to_end_a_top_score_is_still_watch_with_the_recorded_reason`, `::test_the_strategy_never_places_a_buy_for_a_risk_refused_top_score_and_tags_the_practice_copy`. Customer screen fix: X4, PR #643, `test_f4_x4_public_verdict_halt.py` |
| AC-20 | One 5-day idea replays from the quality check to its final decision and matured outcome, with skipped stages, reasons and retries | #278 | none | Passes once PR #661 merges (part not required stays out): a Brain idea traces to its 15-day graded outcome (`test_verify_278_m09_full_path.py`); a failed run keeps the steps that ran and a retry names the run it follows (X5, PR #661: `::test_a_failed_run_should_keep_the_stage_trace`, `test_brain_decision_evidence_store.py::test_a_failed_run_keeps_the_steps_that_ran`, `::test_a_live_retry_names_the_failed_run_it_follows_and_a_replay_does_not`). No 5-day outcome link (not required, section 13) |
| AC-21 | Each stored decision carries a prediction id and model version | #261 (G-D) | none | Passes once PRs #641 and #661 merge: `prediction_id`, `model_id`, `model_name`, `model_version` on each decision (`test_brain_decision_evidence_store.py::test_with_the_switch_on_each_decision_stores_its_checks_once`; switch `BRAIN_DECISION_EVIDENCE`, off by default) |
| AC-22 | Each stored decision records every required check as pass, block or unavailable, with the inputs time | #261 (G-C) | none | Passes once PRs #641 and #661 merge: every check as PASS / BLOCK / UNAVAILABLE / SKIPPED with its inputs date, written once; a database trigger refuses later edits (`test_brain_evidence_builder.py`, `test_brain_decision_evidence_store.py::test_the_trigger_refuses_changing_stored_evidence_but_allows_outcomes`) |
| AC-23 | When a required check is unavailable for a stock, that stock gets no new paper entry and the reason names the missing check | #261 | partly: AC-6 (risk gate, whole run), AC-7 (stale prices) | Partly. Run-wide and per-stock blocks hold (AC-6, AC-7, PR #632, #633); the record names an unavailable required check (PR #661). A general per-check block is the separate owner-approved A4 work (swing-trade-bot-bf, constitution rule C13), building on #661 |
| AC-24 | The admin sees, per run, the pass, block and unavailable count for each check | #261 | none | Passes once PRs #641 and #661 merge: owner-only counts on the daily Brain check and the Observatory (#261 S5, `test_brain_evidence_admin_counts.py`); members get none |
| AC-25 | Learning from outcomes cannot change a model or buy level without the owner accepting a proposal | #278 | proposals flow (`api/v1/endpoints/brain.py:622-671`) | Passes once PR #634 merges and PR #640 merges: `test_verify_278_m09_full_path.py::test_only_the_owners_accept_makes_the_proposed_buy_level_count`, `::test_the_weekly_learning_run_proposes_but_changes_no_buy_level_module_mode_or_model`. Reject, revert and overrule record the login, not a name from the body (X6, PR #640, `test_brain_m09_learning.py`) |

Totals: 25 criteria (4 Dec 2026 evening, counting the open PRs below).
- Pass on `main` today: 13 (AC-1 to AC-10, AC-12, AC-13, AC-15; AC-12 for the backend only). Re-run 4 Dec on `cbfa4eab`:
  `test_brain_evidence_verification.py` + `test_brain_m08_engine.py`, 99 passed; the #242 final review re-ran 266 backend and 122 frontend
  tests, all passing (PR #635).
- Pass once a tests-and-notes PR merges (and, where named, a fix PR): 5 (AC-14 #635 and #640; AC-16 #633; AC-17 #632, X1 to X3 already on
  `main`; AC-19 #633 and #643; AC-25 #634 and #640).
- Pass once #261 PRs merge (#641 S1, #661 S2/S3/S5; owner-approved 4 Dec): 6 (AC-11, AC-18 with #644, AC-20, AC-21, AC-22, AC-24).
- Partly: 1 (AC-23: the general per-check block is the separate owner-approved A4 work, building on #661).
- Not built: 0.
- No criterion is failing without a plan: every gap is either a merge listed in section 13 or a #261 slice waiting for the owner.

## 7. How this is checked

- Steps #275 to #278 are re-pointed to check against sections 2 and 6 of this file, in order. Each step records its baseline commit,
  the code it read, the results and the gaps, and files any confirmed bug as its own issue.
- Each strict expected failure stays until its gap is fixed; the fixing change removes the marker on purpose.
- Frozen-file changes (AC-10, AC-11, AC-22) go through the approval script and the owner's decision, not through this document.

## 8. Things the code shows that the issues do not say

1. #261 asks to "block new paper entries" when required evidence is missing. For the whole run this already holds: no risk gate gives
   NO NEW TRADES (`constitution.py:63`), and stale stocks get no new trade. What is missing is the per-stock, per-check record and a
   general rule for a check that is unavailable for one stock.
2. The run trace exists and is stored on every run (`brain_runs.trace`), but it is per run, not per stock. #261 can build on it.
3. `brain_decisions.score_source` already says whether a score is a raw model ranking or a calibrated chance
   (`db/models/brain.py:101-106`). AC-10 can use it.
4. The whole Brain path is on the trial freeze list, so #261's recording work cannot start without the owner's approval script.

## 9. Owner decisions

### Already decided

- **3 Dec 2026 (#341, A6):** keep the decision horizon at 15 days. The 5-day score's label is fixed in wording only. Pinned by a test
  on PR #598.
- **2 Dec 2026:** #341 is independent of the other post-trial work.

### Decided by the owner on 4 Dec 2026 (IST)

- **D1 PR #598 stays gated** until the sealed trial ends. Overtaken: the trial ended 3 Dec (owner-confirmed, #627) and PR #598 merged
  on 4 Dec 2026 (`0b2ea43d`). AC-10 passes. Decision files stay owner-gated by the owner-gate check.
- **D2 Required checks for #261 approved**, subject to verifying the real policy dependencies in the code. Required: data quality
  (M01), **data freshness**, market state (M03/M10), model opinion (score), **prediction and model identity**, risk gate (M07),
  decision rules (M08). Optional: setups (M04/M12), similar cases (M05), sector (M11), news (M13), unless the active policy needs one.
- **D3 Optional information may be unavailable** without blocking the decision, provided the active policy does not require it. Its
  absence is recorded and explained in plain words. A required check that is unavailable blocks new entries for that stock (AC-23).
- **D4 Admin-only** detailed check counts and internal evidence. Members see the plain reason only.
- **D5 #261 technical design approved now.** Implementation that affects the trial (frozen files) and database migrations are deferred.
- **D6 Direction of this file approved.** It is amended with the Phase 1 architecture review (section 11) before the final merge.

### Decided by the owner later on 4 Dec 2026 (IST)

- **X8 wording kept.** The extra line "Similar-case record is incomplete, so it is not used." stays (owner, 4 Dec).
- **PR #645 (X1 to X3) approved and merged** 4 Dec 14:57 IST as `5dbc5e7b`. Not deployed.
- **X6, X7 and #261 S1 approved to build.** Built as PR #640 (X6 and X7) and PR #641 (S1).
- **X5 deferred.** It is part of #261 slice S3, which still needs the owner's approval.

### Still open

1. Final merge of this file after the amendments, and closure of #229 when the criteria pass.
2. Approval of #261 S2 (migration), S3 (store, with X5) and S4 (engine rule ids).
3. Approval of the open customer-facing and decision-file fixes: X4 (PR #643) and X8 (PR #644).

## 10. Remaining build items (nothing below is built)

| # | Item | Where | Blocked by |
|---|---|---|---|
| B1 | #341 wording fix | `brain/fallbacks.py`, `m08_decide/engine.py`, `brain/score_wording.py` | **Done**: PR #598 merged 4 Dec 2026 (`0b2ea43d`) |
| B2 | G9 label: the screen says the score is the 5-day model's and the plan is 15 days | `m08_decide/engine.py`; AC-11 | **Wording done** (PR #598). Storing the score's own horizon is part of B4 |
| B3 | Per-stock check record (pass / block / unavailable, inputs time) | `brain/service.py:269` (`_store`), `db/models/brain.py` | Frozen `service.py`; migration; decisions 2, 3, 5 |
| B4 | Prediction id and model version on each decision | `db/models/brain.py:68-106` | Migration; shared with Feature 2 B6 |
| B5 | Admin per-check counts | `services/brain_daily_check.py`, Observatory | B3 |
| B6 | Multi-cause test (AC-16) and real-gate tests for LIQUIDITY and CASH (G-F) | tests only | none (test-only) |
| B7 | Screen test: a held-back idea's levels are not shown as an instruction (AC-12); "Not recorded" test (AC-14) | frontend tests only | none (test-only) |

## 11. Phase 1 architecture review (4 Dec 2026, `origin/main` `cbfa4eab`)

Read-only review of the code; no application file changed. Production module settings were not read in this session (production
access was not granted), so module modes below are the code defaults (`default_mode` in each manifest). The owner can change a mode in
`brain_modules`; each run stores the modes it used in `brain_runs.modules`.

### 11.1 Modules, order and dependencies

Steps run in this order (`brain/contracts.py` `Step`): PERCEIVE, STATE, RECOGNISE, REMEMBER, REASON, RISK, DECIDE, LEARN. Each step
has a fallback that answers when its module is off, fails or runs out of time (`brain/fallbacks.py:286-294`). The constitution runs
last and can only lower words (`brain/constitution.py:107`).

| Module | Step | Default mode | Reads | Fallback when absent | Required for a new TRADE (D2) |
|---|---|---|---|---|---|
| M01 data quality | PERCEIVE | ON | candles via `DatedReader` | `perceive` (price-only) | Yes (quality and freshness) |
| M02 perception (feature snapshots) | PERCEIVE | ON | candles | `perceive` price-only snapshot | Yes, as the model's input |
| M03 stock state | STATE | ON | snapshots | `state` | Yes |
| M10 market judge | STATE | ON | NIFTY, VIX, breadth, flows | `state` from trend alone (`fallbacks.py:86`) | Yes (banner) |
| M11 sector | STATE | ON | sector indices | none | Optional, unless the sector gate is on (`BRAIN_SECTOR_GATE_TOP_N > 0`) |
| M04 situations | RECOGNISE | ON | MarketState, StockState, Snapshot | `nothing` | Optional |
| M12 stock setups | RECOGNISE | SHADOW | candles | `nothing` | Optional, unless the playbook gate is on (`rules.py:114`) |
| M13 news / events | RECOGNISE | ON | events | `nothing` | Optional, but a known event window gives AVOID (`rules.py:48`) |
| M05 memory (similar cases) | REMEMBER | SHADOW | Situation, StockState, MarketState | `nothing` | Optional (under 30 cases: silent, `policy.min_similar_cases`) |
| M06 calibrated opinion | REASON | SHADOW | Snapshot | `reason`: the active 5-day model's score (`fallbacks.py:134`) | The model opinion is required; M06 itself is not |
| M07 risk gate | RISK | ON, **mandatory** (`m07_risk/module.py:154`) | Opinion, Snapshot, MarketState, DataQuality, Situation, PortfolioState | none: absence gives NO NEW TRADES (`fallbacks.py:292`, `constitution.py:25,63`) | Yes |
| M08 decision rules | DECIDE | ON | everything above | `decide` | Yes |
| M09 learning | LEARN | ON | stored outcomes | `nothing` | No (after the decision) |

"Required" here follows decision D2 and what the rules read. The verification steps #275, #276 and #277 confirm it against the code
paths. A check that the active policy switches on (sector gate, playbook gate) becomes required while it is on.

### 11.2 Canonical decision and explanation contracts

- `Decision@1` (`contracts.py:268`): symbol, kind, word, reasons (first = deciding cause), plan levels, qty, `horizon_days`,
  `confidence`, `confidence_source`, `evidence_text`, `downgraded_from`, `downgrade_reason`. Stored one-to-one in `brain_decisions`
  (`service.py:297-317`).
- `downgrade()` (`contracts.py:300`) is the only way to change a word and can only move it toward caution.
- `Banner@1`: mode, headline, reasons; stored on `brain_runs`.
- `TraceEvent@1` (`contracts.py:83`): step, module, status (used, shadow, fallback, skipped, rejected), reason, ms, version. Stored per
  run in `brain_runs.trace`, not per stock.
- Explanations are derived from the stored row at read time, never stored: `what_would_change` (`services/what_would_change.py`), the
  member view (`services/public_verdict.py`), the stock-page steps (`frontend/src/trademind/brainSteps.ts`), score wording
  (`brain/score_wording.py`). A stored decision therefore always explains itself the same way as long as these readers do not change.

### 11.3 Prediction horizon and decision horizon

| Term | Meaning | Where |
|---|---|---|
| Prediction horizon | Sessions ahead the score looks (5 for the active models) | `MLModel.prediction_horizon_days`; `h05_protocol.HORIZON = 5` |
| Decision (plan) horizon | Days the Brain's plan allows; owner decision A6 keeps it at 15 | `DecidePolicy.horizon_days = 15` (`m08_decide/policy.py:18`), stored in `brain_decisions.horizon_days` |
| Evaluation maturity | When an outcome may be judged | `m09_learn/outcomes.py`, `shadow_lanes/outcome_ledger.py` |

Since PR #598 the screen wording keeps the first two apart. The stored decision still carries only the decision horizon; the run
request never names the prediction horizon (`test_horizon_385_mixup.py:44`, strict xfail), and `score_ledger` rows from Brain runs
leave `horizon_days` empty on purpose (`services/identity/ledger.py`, `append_from_brain_run`). Storing the prediction horizon is part of #261.

### 11.4 Decision identity, model provenance and policy version

| What | Recorded today | Where | Gap |
|---|---|---|---|
| Decision id | `brain_decisions.id` + `run_id` | `db/models/brain.py:71-72` | none |
| Run identity and data recipe | run id, `as_of`, book, live, feature set version, universe snapshot date and count, connector status | `brain_runs.context["data_manifest"]` (`brain/data_manifest.py:35-47`) | none |
| Scoring model | model identity of the run's scoring model, per run (since #377) | `data_manifest["score_model"]`; read back by `score_evidence.run_model_identity` | per run only, not per decision; M06 decisions not separated |
| Module versions and modes | mode per module; version per trace step | `brain_runs.modules`, `brain_runs.trace[].version` | none for the run |
| Policy version | **not recorded** | `DecidePolicy` values live in code (`policy.py:13-39`) | a run cannot say which policy numbers decided it |
| Prediction id | **not recorded** on the decision | link is stock + date + score | Brain runs write `score_ledger` with model name/version empty ("never guessed", `ledger.py` `append_from_brain_run`) |
| Score kind | `score_source` | `db/models/brain.py:101-106` | none |

Reusable for #261: `score_ledger` (`db/models/identity.py`) is already write-once with numbered revisions and stores model id, name,
version, score, status (`missing`, `stale`), `input_cutoff`, `run_ref`. The v1 `signals` table has `model_id`, `model_version`,
`run_id` and a unique `signal_key` (#387, #360). #261 should fill these existing fields from the Brain, not add a parallel store.

### 11.5 Missing, stale, unavailable and skipped evidence

- Run level: held. No risk gate gives NO NEW TRADES; stale stocks get no new trade; missing NIFTY history gives DEFENSIVE; a module
  that fails or times out is replaced by its fallback and the trace says `fallback`; a module switched off says `skipped`.
- Stock level: the stored record holds reasons only up to the deciding step, so "unavailable" and "skipped" for one stock are not
  recorded. M01 wording now follows the freshness contract while decisions stay strict (PR #603, `core/bar_freshness.py`).
- The four states the owner asked for map onto what exists: PASS and BLOCK from the rules' outcome; UNAVAILABLE from a fallback or
  missing input; SKIPPED from a module that is off or a rule the policy disables (`DecidePolicy.disabled`).

### 11.6 Historical reproducibility

- All Brain reads go through `DatedReader` bounded by `as_of` (`brain/reader.py`); replays of past dates run the same path with
  `live = False` and never supersede live runs (`service.py:332`).
- A stored run keeps its decisions, banner, trace, quality and data manifest. Its model identity is read from what the run stored,
  never from what is active now (`score_evidence.run_model_identity`).
- Limits: no policy version (11.4); explanations are computed at read time, so a later change to `what_would_change` changes the
  explanation of an old decision; the v1 `predictions` table can overwrite a score (#616 plan, Feature 1).

### 11.7 Cross-feature dependencies

| Feature | Shared item | Owner | Effect on Feature 4 |
|---|---|---|---|
| 1 Model creation (#218) | #616 one scoring path and stored input recipe; #272 obv_slope recipe; model identity | Feature 1 | #261's prediction identity should point at the same model and recipe record. `ml/features.py`, `ml/market_context.py`, `ml/sector_map.py`, `ml/predict.py` are hash-pinned by the h05 lane until 28 Jan 2027 |
| 2 Today, Discover, Scanner (#227) | G9 label (#238), A2 decision id (B6), #260 scan record, #325 score/label | Feature 2 | Feature 4's B4 and Feature 2's B6 are the same build item; do it once |
| 3 Stock detail and trade plan (#228, closed) | stock page steps and plan card | done | `brainSteps.ts` shows "Not recorded" until #261 ships |
| 6 Market data (#231) | #316 freshness (part A merged, PR #603; part B PR #602 open), #353 stale candles (PR #601 open) | Feature 6 | M01 freshness is a required check under D2 |
| 9 Strategy, allocation, risk (#234) | #244, #253 | Feature 9 | feed #277 and AC-19 |
| 10 Outcomes (#235) | #263 outcome ledger (closed) | Feature 10 | feeds #278 |

### 11.8 Acceptance criteria reconciled

Section 6 holds the 25 criteria with their proving tests. Changes from this review: AC-10 now passes (PR #598); AC-11's wording half
passes and its stored-horizon half moves to #261. Criteria the verification steps will settle: AC-14, AC-16, AC-17, AC-18, AC-19,
AC-20, AC-23, AC-25.

## 12. Verification results and what is left (4 Dec 2026, IST)

The steps ran in parallel on `cbfa4eab`. Each is a draft PR with tests and a findings note (tests only, no production code): #275
PR #632, #276 PR #631, #277 PR #633, #278 PR #634, #242 final review PR #635. Every confirmed defect below is pinned by a strict
expected-failure test with a passing control, and the lead re-checked each one (read the code, re-ran the test).

### Confirmed defects (X1 to X8) and where each stands

Each was pinned by a strict expected-failure test with a passing control, and the lead re-checked each one. Where a fix PR is open, the
pin in the verification PR was made non-strict ("remove after both merge").

| Defect | Effect | Status | PR | Test evidence | Approval | Remaining action |
|---|---|---|---|---|---|---|
| X1 A NaN close on the newest bar scores 1.0 and "fresh" (`m01_quality/quality.py:96-123`) | the data check passes a broken bar (other code still stops the stock) | Fixed on `main`, not deployed | #645 (`5dbc5e7b`) | `backend/tests/test_f4_x1_x3_data_checks.py` | Given 4 Dec | Deploy (owner); remove the pin in #632 |
| X2 A NaN NIFTY close on a crash day is dropped (`m10_market/judge.py:42-51`) | was bolder: DEFENSIVE instead of NO NEW TRADES | Fixed on `main`, not deployed | #645 | same file | Given 4 Dec | Deploy (owner); remove the pin in #632 |
| X3 A week-old India VIX is not noticed (`m01_quality/module.py:59-73`, `brain/reader.py:335`) | the market mode used an old VIX without saying so | Fixed on `main`, not deployed | #645 | same file | Given 4 Dec | Deploy (owner); remove the pin in #632 |
| X4 The customer verdict is restored to TRADE under a NO NEW TRADES banner (`services/public_verdict.py:114-128`) | a customer could see TRADE under a no-new-trades banner | Fix open | #643 | `test_f4_x4_public_verdict_halt.py` | Owner (customer-facing rule) | Owner approves and merges; remove the pin in #633 |
| X5 A failed run keeps no stage trace; a retry has no link to it (`brain/service.py` `_record_failure`, about lines 201-211) | cannot audit what ran before a failure | Not built; owner deferred | none | strict xfail `test_verify_278_m09_full_path.py::test_a_failed_run_should_keep_the_stage_trace` (PR #634) | Owner (frozen `service.py`) | Built with #261 S3 once the owner approves S3 |
| X6 Reject and revert record the actor from the request body (accept uses the login); the same fix covers `POST /brain/decisions/{id}/overrule` (actor from the body) | the audit name can be spoofed (owner-only routes) | Fix open, engineering-ready | #640 | `test_brain_m09_learning.py` | none beyond normal review | Merge; remove the two pins in #634 |
| X7 The stock page says "the brain saves every step from 7 Nov"; it does not | untrue text on screen | Fix open, engineering-ready | #640 | `frontend/src/trademind/newLook.test.tsx` | none beyond normal review | Merge |
| X8 "No similar-case record yet" shows when M05 is in shadow or has under 30 cases (`m08_decide/engine.py` `_evidence`) | hid that cases exist; now says "Similar-case record is incomplete, so it is not used." (wording kept by the owner, 4 Dec) | Fix open | #644 | `test_f4_x8_similar_case_wording.py` | Owner (decision file) | Owner approves and merges; remove the pin in #631 |

**X5 in plain words.** When a nightly run crashes halfway, the steps that did finish are not saved, so nobody can see how far it got. A
decision is never made bolder by this, and the retry runs normally. It is an audit gap, not a trading risk. It is fixed together with the
per-check store (#261 S3), which the owner has not yet approved.

**Screen check (after #643).** No customer screen can show TRADE under a NO NEW TRADES banner. Owner screens show the stored word.
Members and other non-owners get `public_fields` (`services/public_verdict.py`), which may restore TRADE for a capacity-only refusal
under a NORMAL banner. That is by design (owner decision G11, Feature 2), so "every screen shows the same word" holds per audience.

Known and already tracked (not new): no prediction id or model version on a decision (#261); the stale v1 bar (#353, PR #601).

#261 S1 (PR #641) adds a pure builder, `brain/evidence.py`, that turns one stock's facts into PASS, BLOCK, UNAVAILABLE or SKIPPED per
check, with reason codes and counts, and puts a `policy` record in each run's data manifest. A run does not call it yet and nothing is
stored per decision. S2 (migration), S3 (store, X5) and S4 (engine rule ids) need the owner's approval; S5 to S7 follow S3.

### Verification status

#242 final review is in PR #635 (66 evidence tests; 266 backend and 122 frontend tests pass). It cannot be closed until X4 and X8
merge (X7 is in #640). #275 (PR #632), #276 (PR #631), #277 (PR #633) and #278 (PR #634) are verified, on the board in Review, with
tests and notes only and CI green.

### What passed

AC-1 to AC-10, AC-12, AC-13, AC-14, AC-15, AC-16, AC-19 (Brain side) and AC-25. Re-runs on `cbfa4eab`: #242 suites 266 passed; #275
existing files 152 passed; #276 existing files 208 passed (1 strict xfail, the #385 run request); #277 existing files 316 passed
(2 strict xfails, #253); #278 related files 141 passed. A strong score never overrides a risk block (7 refusals x 4 scores, all 247
rule mixes). Learning never changes a model, module mode or buy level without the owner's accept. Grading is idempotent and never
grades replays.

### Minimum to finish Feature 4

1. **Merge the test-and-notes PRs** #631, #632, #633, #634, #635 and this file (#621). Engineering-ready; needs the owner's merge approval.
2. **Engineering-ready fixes:** PR #640 (X6 with overrule, and X7) and PR #641 (#261 S1).
3. **Owner-approved fixes:** X4 (PR #643, customer-facing) and X8 (PR #644, decision file). X1 to X3 are done (PR #645).
4. **Deploy** PR #645 and the merged fixes, then a smoke check (owner).
5. **#261 S2 to S4:** the owner decides whether to approve the migration, the store (with X5) and the engine rule ids. This is what
   closes AC-11 (stored score horizon), AC-18, AC-20 and AC-21 to AC-24. If the owner does not approve them, those rows stay "not
   built" and #229 closes with that list written down.
6. **Owner decisions still open:** should a missing M01 stop the whole market (today it blocks every stock but leaves the banner as is;
   #275 Q2)? What are the module modes on production (not read in this session)?

## 13. Close-out checklist (4 Dec 2026, IST)

Everything needed to close #229, in order. Nothing here is done by a document.

**A. Merges (each needs the owner's approval; merging does not deploy)**
- [ ] #631, #632, #633, #634, #635: tests and notes only (normal merge approval).
- [ ] #640: X6 (reject, revert, overrule) and X7 (engineering-ready).
- [ ] #641: #261 S1 pure builder (engineering-ready).
- [ ] #643: X4 customer verdict (owner approval, customer-facing).
- [ ] #644: X8 wording (owner approval, decision file).
- [ ] #621: this file.
- [x] #645: X1 to X3, merged 4 Dec 14:57 IST (`5dbc5e7b`).

**B. Owner decision**
- [ ] #261 S2 (migration), S3 (store, includes X5) and S4 (engine rule ids): approve, or decide to close #229 with AC-11 (stored part),
  AC-18, AC-20 (failed-run trace), AC-21, AC-22, AC-23 (general rule) and AC-24 written as "not built".

**C. Deploy**
- [ ] Owner runs "Deploy to production" from `main` after the merges above, then does a smoke check: Today and a stock page show one word
  per stock; under a NO NEW TRADES banner no TRADE shows for a customer; the stock page no longer says "saves every step from 7 Nov".

**D. Clean-up after the merges**
- [ ] Remove the non-strict defect pins, each after both its fix and its verification PR have merged: X1 to X3 and the NaN, VIX pins
  (#632); X4 (#633); X8 (#631); X6 reject and revert (#634). Keep the strict pin for X5 and the prediction id and model version until
  #261 S3 is built.
- [ ] Re-run the Feature 4 backend and frontend suites on the merged `main` and put the result in the #242 note.

**E. Close issues** (only after the matching rows above are ticked)
- [ ] #275, #276, #277, #278: after their PRs merge.
- [ ] #242: after #635, X4 and X8 merge (X7 in #640).
- [ ] #283: after this file merges.
- [ ] #261 S1: after #641 merges. The #261 parent stays open until S2 to S4 are done or the owner closes them out.
- [ ] #229: when A to E are ticked and the AC totals in section 6 match what the owner accepts.

**Not required for this release**
- #261 S5 to S7 (admin counts, screens built on the per-check store) unless the owner wants them; they follow S3.
- A 5-day outcome link from #278 (a Brain idea links to its 15-day graded outcome today).
- Keeping shadow outputs, showing pattern tags on cards (tags are display-only by design), reason codes in `what_would_change`.
- A policy version stored with each decision (the run's data manifest gets a `policy` record from S1; per decision is later work).
- A screen test that held-back levels are not shown as an instruction (AC-12 screens).
