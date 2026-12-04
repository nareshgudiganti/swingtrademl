# Feature 4 requirements: Brain decisions and explanations (#283)

Status: **DRAFT for owner approval, written 4 Dec 2026 (IST).** Source: the code on `origin/main` at `28669c89`, the verification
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
- **G-A (#341)** When the calibrated 15-day opinion (M06) is not active, the fallback words the 5-day model's score as a percentage
  ("scores this stock 84%") next to a 15-day plan (`brain/fallbacks.py:140-141,198,211`). Fix is ready in PR #598 (wording only).
  Frozen file; needs the owner's approval script.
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
| AC-10 | The fallback never words an uncalibrated 5-day score as a "%" chance, and says the 15-day plan is a separate reading | #341 | test on PR #598 | fails on main; PR #598 open, awaiting the owner's frozen-file approval |
| AC-11 | A 5-session score is labelled with its own horizon; the plan horizon (15 days, owner decision 3 Dec) is shown separately | #238 G9, #385 | `test_brain_evidence_verification.py:516,528`; `test_horizon_385_mixup.py:44` | fails (strict xfail); frozen files |
| AC-12 | A held-back idea keeps its would-be levels but has zero size | #242 | `test_brain_evidence_verification.py:172` | passes (backend). No test that screens avoid showing those levels as an instruction |
| AC-13 | A member gets the stock verdict only (no size, room, limit or overrule text); the trace and Observatory are owner-only | #242 | `test_brain_public_verdict.py`; `test_brain_member_owner_routes.py:54,65` | passes |
| AC-14 | The stock page marks the deciding step "Stopped here", shows "Not recorded" for later steps and never a guessed pass | #242 | frontend tests importing `brainSteps.ts` (`newLook.test.tsx`, `whyNoTradeCard.test.tsx`, `oneWord.test.ts`) | not confirmed: no test found that asserts "Not recorded" by name; verify before sign-off |
| AC-15 | Market, sector and similar-case context use nothing after the run date | #243 | Feature 2 AC-8 and AC-11 (`test_market_context_verify.py:98,144,257,374,387,402`) | passes |
| AC-16 | When several causes apply at once, the first reason is the most cautious, deciding one | #242 (G-E) | none | no test yet |
| AC-17 | Data quality, inputs and market state (M01 to M03) are traced for a normal case and a missing or stale case, with timestamps and unavailable states | #275 | none specific | not started |
| AC-18 | Pattern tags, the no-similar-case state, the model version and the forecast horizon reach the decision correctly (M04 to M06) | #276 | partly: `test_brain_m12_stock.py`, AC-11 | not started; model version not stored (G-D) |
| AC-19 | A strong score cannot override a risk block or blocked capacity, and the screen shows the recorded reason (M07, M08) | #277 | partly: AC-3, AC-4, AC-6 | not started as a traced check; also depends on #244 and #253 |
| AC-20 | One 5-day idea replays from the quality check to its final decision and matured outcome, with skipped stages, reasons and retries | #278 | none | not started; #263 ledger available |
| AC-21 | Each stored decision carries a prediction id and model version | #261 (G-D) | none | not built; needs a migration |
| AC-22 | Each stored decision records every required check as pass, block or unavailable, with the inputs time | #261 (G-C) | none | not built; needs frozen `brain/service.py` and a migration |
| AC-23 | When a required check is unavailable for a stock, that stock gets no new paper entry and the reason names the missing check | #261 | partly: AC-6 (risk gate, whole run), AC-7 (stale prices) | partly tested; no general per-check rule |
| AC-24 | The admin sees, per run, the pass, block and unavailable count for each check | #261 | none | not built |
| AC-25 | Learning from outcomes cannot change a model or buy level without the owner accepting a proposal | #278 | proposals flow (`api/v1/endpoints/brain.py:622-671`) | not confirmed: verify the test in #278 |

Totals: 25 criteria.
- Test passes today: 12 (AC-1 to AC-9, AC-12, AC-13, AC-15; AC-12 for the backend only).
- Test written and failing on purpose, or waiting on a PR: 2 (AC-10, AC-11).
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

- **D1 PR #598 stays gated** until the sealed trial ends. AC-10 stays "blocked by trial".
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
| B1 | #341 wording fix | `brain/fallbacks.py`, `m08_decide/engine.py` (PR #598) | Frozen; owner approval script and merge approval |
| B2 | G9 label: 5-session score shows 5D, plan horizon separately | `m08_decide/engine.py:179`; AC-11 | Frozen; owned by #238 |
| B3 | Per-stock check record (pass / block / unavailable, inputs time) | `brain/service.py:269` (`_store`), `db/models/brain.py` | Frozen `service.py`; migration; decisions 2, 3, 5 |
| B4 | Prediction id and model version on each decision | `db/models/brain.py:68-106` | Migration; shared with Feature 2 B6 |
| B5 | Admin per-check counts | `services/brain_daily_check.py`, Observatory | B3 |
| B6 | Multi-cause test (AC-16) and real-gate tests for LIQUIDITY and CASH (G-F) | tests only | none (test-only) |
| B7 | Screen test: a held-back idea's levels are not shown as an instruction (AC-12); "Not recorded" test (AC-14) | frontend tests only | none (test-only) |
