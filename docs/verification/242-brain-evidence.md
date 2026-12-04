# #242 Verification: Brain decisions carry evidence, WATCH explains itself

Baseline: main at 5de3b9c (23-24 Nov 2026 IST). Tests and this note only. No change to Brain decision code, frozen files, models or the sealed trial.

## In plain English

- Every decision word the Brain can give has a rule behind it, and the first reason on the card names that rule's real cause. Ideas: TRADE, WATCH, WAIT, AVOID. Holdings: HOLD, MONITOR, REDUCE, EXIT. Each rule's first reason is checked for the text that names its cause; the tests do not prove no generic line exists anywhere.
- When a rule holds an idea back, the card keeps the first reason as the reason it was held back, and the size goes to zero. The word only ever moves toward caution.
- WATCH from the risk check quotes the risk gate's own words. I produced 16 of its refusals through the REAL risk gate (not copied text). Every one maps to a specific "what would change it" line, not the catch-all "account limits" line.
- The "what would change it" numbers match the numbers the rules use (sector top N, 15% drawdown, minimum position, half-size in a defensive market).
- The banner explains itself: missing risk gate, owner pause, stale market data, a module's own headline, a defensive suggestion, and "Market state is unknown".
- One thing is shown but not fixed: the "15 trading days" label on 5-day scores (#385), pinned as two strict expected failures that state the intended behaviour.

## Results

| # | Check | File:line (baseline) | Expected | Observed | Result |
|---|---|---|---|---|---|
| 1 | Each idea rule: word, first reason names cause, evidence line, downgrade reason = first reason | `brain/modules/m08_decide/rules.py` IDEA_RULES, `engine.py` `_draft_idea` | 8 rules, 8 scenarios, specific line each | as expected; a new rule without a scenario fails the test | pass |
| 2 | Each holding rule | `rules.py` HOLDING_RULES | EXIT/REDUCE/MONITOR/HOLD with cause first | as expected; stop and first target fire exactly at their levels, lagging at -10% | pass |
| 3 | WATCH from risk check quotes the real reason | `rules.py` risk_check, `services/what_would_change.py` `_risk_line` | specific line per refusal | 16 real gate refusals all mapped to specific keys | pass |
| 4 | Thresholds in "what would change" equal rule thresholds | `what_would_change.py:104-245` | same numbers | sector top N, 15%, minimum, half size agree | pass |
| 5 | Banner explains NO_NEW_TRADES / DEFENSIVE | `brain/constitution.py` `enforce` | headline names the cause | as expected | pass |
| 6 | 15-day label on 5-day scores | `engine.py` plan line, `contracts.py` `Opinion.horizon_days` | label matches the score's horizon | label is always "15 trading days"; no Brain opinion sets its own horizon | gap #385, strict xfail x2, not fixed |

## Limits

- Two risk refusals (LIQUIDITY needs 20 days of stored traded value; CASH is believed to be shadowed by the cash-sized ceiling (not tested)) are not produced through the real gate. They are covered by copied text in `test_what_would_change.py`.
- Trace access is covered by a separate access-control change; not re-verified here.
- A held-back idea keeps its entry zone, target and stop (only size goes to 0). Pinned by a test; screens must not show those levels as an instruction.

## Not tested

- Order of reasons when several causes apply at once: only single-cause scenarios are run, so "the first reason is the deciding one" is shown per rule, not for combinations.

## Tests

New: `backend/tests/test_brain_evidence_verification.py` (55 pass, 2 strict xfail). Existing suites cited: `test_brain_m08_engine.py`, `test_what_would_change.py`, `test_brain_caution_only.py`, `test_brain_what_would_change_api.py`, `test_brain_api.py`.

## Final review 4 Dec 2026

Baseline: main at cbfa4eab (after #598 score wording, #603 M01 freshness wording, #628 trial-freeze test retired). Tests and this note only; no production code changed.

### Re-run results (IST 4 Dec 2026)

- Backend, one process: `test_brain_evidence_verification.py test_brain_m08_engine.py test_what_would_change.py test_brain_what_would_change_api.py test_brain_caution_only.py test_brain_api.py test_brain_public_verdict.py test_brain_member_owner_routes.py` gave **266 passed, 0 failed, 0 xfail**. The evidence file alone: 66 passed.
- Frontend (vitest from the worktree, `node_modules` linked to the main checkout's, nothing installed): `brainStepsHonesty.test.ts WhatWouldChange.test.tsx whyNoTradeCard.test.tsx whyNotTrade.test.ts oneWord.test.ts newLook.test.tsx` gave **122 passed (6 files)**. `npx tsc --noEmit -p .` clean.

### Stale items in the 24 Nov note

- "55 pass, 2 strict xfail": now 66 pass, no xfail. The two #385 xfails became passing tests (`test_385_*`, `test_brain_evidence_verification.py:508-602`) through PR #598.
- Finding 6 and the last bullet of "In plain English" (the "15 trading days" label on 5-day scores, #385): superseded. The plan line now says the score is the 5-day model's ranking and the plan is the Brain's 15-day one (`brain/score_wording.py`, used at `m08_decide/engine.py:22`). `Opinion.horizon_days` is still a label (stays 15).
- Baseline file:line refs have moved (M08 and `what_would_change.py` changed in #558 and #598). Now: `_risk_line` `services/what_would_change.py:108`, `IDEA_RULES` `rules.py:131`, `HOLDING_RULES` `rules.py:220`. Names are unchanged.
- "Trace access is covered by a separate change": `test_brain_member_owner_routes.py` passes now (in the 266).
- The "Limits" bullet (LIQUIDITY and CASH refusals only covered by copied text) is unchanged here; #277 covered the LIQUIDITY/CASH limit.

### AC status for #242's criteria

Status means what this review re-ran; screens were not run in a browser.

- AC-1, AC-2 (each idea and holding word has a rule and a cause-first reason), AC-4 (WATCH quotes the real risk reason), AC-5 (what-would-change numbers match rule thresholds): re-run, pass.
- AC-8, AC-9 (banner explains itself; decisions only move toward caution): re-run, pass in `test_brain_caution_only.py` and evidence row 5, but see the public-verdict defect below.
- AC-12, AC-13 (member and owner views, no account figures to customers): `test_brain_public_verdict.py` and `test_brain_member_owner_routes.py` pass; `stepDetails.test.ts` pins that no account figure shows in a customer's step detail.
- AC-14 ("Stopped here" at the deciding step, "Not recorded" and never a guessed pass after it): before this review only partly pinned (`newLook.test.tsx:240-262`, stops at steps 5 and 6). New `frontend/src/trademind/brainStepsHonesty.test.ts` covers a stop at each of steps 1-7, that only the stopping step is tagged, that later non-run-wide steps are "Not recorded", that no PASSED follows an earlier stop, and that a TRADE or a decision with no stored reason gets no invented stop. Pass. Pinned behaviour worth knowing: a stop at step 7 shows on the Decide step (tag is the word), not as "Stopped here"; steps 1, 2 and 5 are run-wide facts and show even after an earlier stop.

### Defects in scope (from siblings, not re-described)

- Public verdict restores TRADE while the banner is NO NEW TRADES (`services/public_verdict.py:114-128`): breaks AC-8 and AC-9 for customers. See `docs/verification/277-brain-m07-m08.md` (verify-277 worktree).
- "No similar-case record yet" misleads when M05 is shadow or under 30 cases: touches the AC-14 step 4 line. See `276-brain-m04-m06.md`.
- M01 findings: `275-brain-m01-m03.md`.
- New here (wording, low): `NOT_RECORDED` in `frontend/src/trademind/brainSteps.ts` says "the brain saves every step from 7 Nov". That date is past and this review did not check whether every step is now saved. If it is, the line is untrue for new runs; if not, the date is wrong.

### Close recommendation

Not yet: see the PR description for exactly what remains.
