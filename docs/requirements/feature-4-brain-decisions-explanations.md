# Feature 4 requirements: Brain decisions and explanations (#283)

Status: **Direction approved by owner 4 Dec 2026 (section 9); amended with the Phase 1 review (section 11) for final merge.**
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
| AC-1 | Each idea rule gives its word, a first reason naming its cause, an evidence line and a matching "what would change" line. A new rule without a scenario fails the test | #242 | `test_brain_evidence_verification.py:95,100` | passes |
| AC-2 | Each holding rule gives its word with the cause first; the stop and first target fire exactly at their levels | #242 | `test_brain_evidence_verification.py:214,219,237` | passes |
| AC-3 | No input makes a word or the banner bolder | #242, #253 | `test_brain_caution_only.py:118,162` | passes |
| AC-4 | A risk-gate refusal is a WATCH that names its cause and maps to a specific "what would change" line; every refusal the gate can give is mapped | #242, #277 | `test_brain_evidence_verification.py:387,395` | passes (LIQUIDITY and CASH by copied text only, G-F) |
| AC-5 | The numbers in "what would change" equal the numbers the rules use (sector top N, 15% drawdown, minimum position, defensive half size) | #242 | `test_brain_evidence_verification.py:118,133,411,419,427` | passes |
| AC-6 | A missing or failing risk gate gives NO NEW TRADES, no TRADE and no size; the gate cannot be switched off | #253, #277 | `test_bad_data_drills.py:312,325`; `test_brain_evidence_verification.py:459` | passes |
| AC-7 | Stale or missing prices or a missing NIFTY never make a decision bolder; a stale stock gets no new trade | #253, #275 | `test_bad_data_drills.py:571-668` | passes |
| AC-8 | The banner names its own cause (missing gate, owner pause, stale data, module headline, defensive suggestion, unknown) | #242 | `test_brain_evidence_verification.py:459,469,482,496` | passes |
| AC-9 | A TRADE states its plan and a score not called a probability | #242 | `test_brain_evidence_verification.py:165` | passes |
| AC-10 | The fallback never words an uncalibrated 5-day score as a "%" chance, and says the 15-day plan is a separate reading | #341 | `test_brain_evidence_verification.py:527,534,572,583,591` | passes on `cbfa4eab` (PR #598 merged 4 Dec 2026; #341 closed) |
| AC-11 | The screen says the score is the 5-day model's ranking and the plan is the Brain's 15-day plan (owner decision A6: decision horizon stays 15); the score's own horizon is stored with the decision | #238 G9, #385, #261 | wording: `test_brain_evidence_verification.py:511,541`; stored horizon: `test_horizon_385_mixup.py:44` (strict xfail) | wording passes (PR #598); the stored score horizon is not built and moves to #261 (B3/B4) |
| AC-12 | A held-back idea keeps its would-be levels but has zero size | #242 | `test_brain_evidence_verification.py:172` | passes (backend). No test that screens avoid showing those levels as an instruction |
| AC-13 | A member gets the stock verdict only (no size, room, limit or overrule text); the trace and Observatory are owner-only | #242 | `test_brain_public_verdict.py`; `test_brain_member_owner_routes.py:54,65` | passes |
| AC-14 | The stock page marks the deciding step "Stopped here", shows "Not recorded" for later steps and never a guessed pass | #242 | frontend tests importing `brainSteps.ts` (`newLook.test.tsx`, `whyNoTradeCard.test.tsx`, `oneWord.test.ts`) | passes: `frontend/src/trademind/brainStepsHonesty.test.ts` (11 tests, PR #635). The "saves every step from 7 Nov" text is untrue (X7) |
| AC-15 | Market, sector and similar-case context use nothing after the run date | #243 | Feature 2 AC-8 and AC-11 (`test_market_context_verify.py:98,144,257,374,387,402`) | passes |
| AC-16 | When several causes apply at once, the first reason is the most cautious, deciding one | #242 (G-E) | none | passes: all 247 mixes of 2 to 8 idea rules, `test_verify_277_m07_m08.py` (PR #633). Limit: a cause no more cautious than the word is not stored (#261 S4) |
| AC-17 | Data quality, inputs and market state (M01 to M03) are traced for a normal case and a missing or stale case, with timestamps and unavailable states | #275 | none specific | passes with 3 strict xfails (X1-X3): `test_verify_275_m01_m03.py` (PR #632) |
| AC-18 | Pattern tags, the no-similar-case state, the model version and the forecast horizon reach the decision correctly (M04 to M06) | #276 | partly: `test_brain_m12_stock.py`, AC-11 | partly: tags, no-similar-case state and score source verified (`test_verify_276_m04_m06.py`, PR #631); model version and score horizon not stored (#261) |
| AC-19 | A strong score cannot override a risk block or blocked capacity, and the screen shows the recorded reason (M07, M08) | #277 | partly: AC-3, AC-4, AC-6 | passes: 7 refusal types x 4 scores and the real allocator, `test_verify_277_m07_m08.py` (PR #633). The customer screen breaks it under NO NEW TRADES (X4) |
| AC-20 | One 5-day idea replays from the quality check to its final decision and matured outcome, with skipped stages, reasons and retries | #278 | none | partly: a Brain idea traces to its 15-day graded outcome (`test_verify_278_m09_full_path.py`, PR #634); no 5-day outcome link; failed runs keep no trace (X5) |
| AC-21 | Each stored decision carries a prediction id and model version | #261 (G-D) | none | not built; needs a migration |
| AC-22 | Each stored decision records every required check as pass, block or unavailable, with the inputs time | #261 (G-C) | none | not built; needs frozen `brain/service.py` and a migration |
| AC-23 | When a required check is unavailable for a stock, that stock gets no new paper entry and the reason names the missing check | #261 | partly: AC-6 (risk gate, whole run), AC-7 (stale prices) | partly: data check and missing market judge block per stock (PR #632, #633); no general per-check rule (#261) |
| AC-24 | The admin sees, per run, the pass, block and unavailable count for each check | #261 | none | not built |
| AC-25 | Learning from outcomes cannot change a model or buy level without the owner accepting a proposal | #278 | proposals flow (`api/v1/endpoints/brain.py:622-671`) | passes: `test_verify_278_m09_full_path.py` (PR #634); reject and revert take the actor from the request body (X6) |

Totals: 25 criteria.
- Test passes today: 13 (AC-1 to AC-10, AC-12, AC-13, AC-15; AC-12 for the backend only). Re-run 4 Dec on `cbfa4eab`:
  `test_brain_evidence_verification.py` + `test_brain_m08_engine.py`, 99 passed.
- Partly passing, rest failing on purpose: 1 (AC-11).
- Partly tested or unconfirmed: 5 (AC-14, AC-18, AC-19, AC-23, AC-25).
- No test yet: 6 (AC-16, AC-17, AC-20, and the not-built AC-21, AC-22, AC-24).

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

### Still open

1. Final merge of this file after the amendments, and closure of #229 when the criteria pass.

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

### Confirmed defects

| # | Defect | Where | Effect | Fix size | Needs |
|---|---|---|---|---|---|
| X1 | A NaN close on the newest bar scores 1.0 and "fresh" | `m01_quality/quality.py:96-123` | the data check passes a broken bar (other code still stops the stock) | small | owner approval (decision file) |
| X2 | A NaN NIFTY close on a crash day is dropped, so the crash is hidden | `m10_market/judge.py:42-51` | **bolder**: DEFENSIVE instead of NO NEW TRADES | small | owner approval (decision file) |
| X3 | A week-old India VIX is not noticed | `m01_quality/module.py:59-73`, `brain/reader.py:335` | the market mode uses an old VIX without saying so | small to medium | owner approval (decision files) |
| X4 | The customer stock verdict is restored to TRADE while the banner says NO NEW TRADES (capacity-only refusal) | `services/public_verdict.py:114-128` | a customer sees TRADE under a no-new-trades banner | one line | owner approval (customer-facing rule; not a decision file) |
| X5 | A failed run keeps no stage trace; a retry has no link to it | `brain/service.py:201-211` | cannot audit what ran | small | owner approval (decision file), part of #261 S3 |
| X6 | Reject and revert record the actor from the request body; accept uses the login | `api/v1/endpoints/brain.py` reject and revert-buy-level | the audit name can be spoofed (owner-only routes) | small | engineering-ready |
| X7 | The stock page says "the brain saves every step from 7 Nov"; it does not (#261 is not built) | `frontend/src/trademind/brainSteps.ts:55` | untrue text on screen | one line | engineering-ready |
| X8 | "No similar-case record yet" shows when M05 is in shadow or has under 30 cases | `m08_decide/engine.py` `_evidence` | hides that cases exist | small | owner approval (decision file) |

Known and already tracked (not new): no prediction id or model version on a decision (#261); the stale v1 bar (#353, PR #601).

### What passed

AC-1 to AC-10, AC-12, AC-13, AC-14, AC-15, AC-16, AC-19 (Brain side) and AC-25. Re-runs on `cbfa4eab`: #242 suites 266 passed; #275
existing files 152 passed; #276 existing files 208 passed (1 strict xfail, the #385 run request); #277 existing files 316 passed
(2 strict xfails, #253); #278 related files 141 passed. A strong score never overrides a risk block (7 refusals x 4 scores, all 247
rule mixes). Learning never changes a model, module mode or buy level without the owner's accept. Grading is idempotent and never
grades replays.

### Minimum to finish Feature 4

1. **Merge the test-and-notes PRs** #631, #632, #633, #634, #635 and this file (#621). Engineering-ready; needs the owner's merge approval.
2. **Engineering-ready fixes:** X6 and X7.
3. **Owner-approved fixes (decision files):** X2 first (it breaks the caution rule), then X1, X3, X8; and X4 (customer-facing). Each fix
   removes its strict xfail on purpose.
4. **#261:** S1 now (pure builder, engineering-ready); S2 migration, S3 store (with X5) and S4 engine after the owner's approval;
   S5 to S7 after S3. This closes AC-11 (stored score horizon), AC-18 and AC-21 to AC-24.
5. **Owner decisions still open:** should a missing M01 stop the whole market (today it blocks every stock but leaves the banner as
   is; #275 Q2)? Should a 5-day outcome be linked to Brain ideas (#278)? What are the module modes on production (not read in this
   session)?

Not in the minimum: tag display on cards (#276: tags are display-only by design), keeping shadow outputs (optional), and reason codes
in `what_would_change` (a later benefit of #261).
