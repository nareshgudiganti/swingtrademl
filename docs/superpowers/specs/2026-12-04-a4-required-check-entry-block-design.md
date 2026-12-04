# A4 design: no new paper entry when a required check did not answer (#261, AC-23)

Date: 4 Dec 2026 (IST). Status: **DESIGN FOR OWNER APPROVAL.** No code has been written.
Baseline: `origin/main` `3d7d2238`; evidence builder from PR #641 (`feat/261-s1-evidence-builder`).
Parent: #261 (Feature 4). Requirement: AC-23 in `docs/requirements/feature-4-brain-decisions-explanations.md`, with owner
decisions D2 (which checks are required) and D3 (a required check that is unavailable blocks new entries for that stock).
Plan: item A4 of the owner-approved three-horizon plan (4 Dec 2026).

## 1. What this changes, in one paragraph

The Brain already refuses a new trade when the most important checks are missing: no risk gate, no data check, stale
data, no model score. This design closes the three remaining cases where a required check did not answer and the Brain
can still say TRADE: (1) the decision rules did not run, so a simpler backup turned a high score straight into TRADE;
(2) the score cannot be tied to a known model and version; (3) the market judge did not answer and the backup let
trades through at half size. In each case the stock's TRADE becomes WATCH, and the reason names the missing check. Nothing
ever becomes bolder. Holdings (HOLD / MONITOR / REDUCE / EXIT) are not affected. No number changes.

## 2. Which required checks already block, and which do not

Required checks are the D2 list in the #261 design (section 2). "Already blocks" means a test-backed rule exists today.

| Required check | Did not answer when | Today's behaviour | Gap? |
|---|---|---|---|
| `risk_gate` (M07) | M07 failed, absent or gave no verdict | Constitution C1/C2: NO NEW TRADES or TRADE → WATCH (`constitution.py:62-63,76-80`) | No |
| `data_quality`, `data_freshness` (M01) | No quality record for the stock | Constitution C5: TRADE → WATCH (`constitution.py:81-83`); stale → WATCH (`:84-86`) | No |
| `model_opinion` | No score for the stock | Engine draft → WAIT (`engine.py:143`); fallback → WAIT (`fallbacks.py:190-198`) | No |
| `sector` (while the sector gate is on) | No sector rank | Rule holds the idea back (`rules.py:97-103`) | No |
| `setups` (while the playbook gate is on) | No candles / no match | Rule → WAIT (`rules.py:114-119`) | No |
| **`decision_rules` (M08)** | M08 failed, too slow, in shadow or off | The DECIDE fallback (`fallbacks.py:172-…`) turns score ≥ buy level into TRADE with the locked levels, **without any M08 idea rule** (event window, weak signals, sector gate, playbook gate, similar cases). Only the constitution still applies | **Yes: G1** |
| **`prediction_identity`** | The scoring model's record cannot be read, or has no version | The REASON fallback still hands out the score; the horizon defaults to 15 days (`fallbacks.py:157`). A TRADE can rest on a score whose model is unknown | **Yes: G2** |
| **`market_state` (M10)** | M10 failed, absent, in shadow | The STATE fallback answers DEFENSIVE when breadth is known (`fallbacks.py:86-118`), so new trades go through at half size. NO NEW TRADES only when breadth is missing too | **Yes: G3** |

The evidence builder (PR #641) already marks G1, G2 and G3 as `UNAVAILABLE` (`evidence.py` `decision_rules`,
`prediction_identity`, `_market_check`). This design makes the decision match what the record already says.

## 3. Where the change goes

**Recommended: a new constitution rule C13 in `brain/constitution.py`, not `m08_decide/engine.py`.**

- The constitution runs last on every run and cannot be switched off. It only lowers words, through `contracts.downgrade`.
- G1 is the case where the engine **did not run**, so a check inside `engine.py` would never see it. The fallback's TRADE
  reaches only the constitution.
- C1, C2 and C5 already live there, so all "missing required check" rules sit in one place.
- Both files are trial-frozen (`backend/tests/trial_freeze.json`), so the approval step is the same either way.

The plan named `engine.py`; this is the one deliberate departure, and it is decision Q2 below.

## 4. The rule

```
C13  a required check that did not answer → TRADE capped at WATCH, reason names the check
     G1  decision rules (M08) did not answer for this run
     G2  the score's model identity (id and version) is unknown for this run
     G3  the market judge (M10) did not answer: handled in C2 as NO NEW TRADES (decision Q1)
```

- **Inputs, all already in the context:** the run trace (`ctx.trace`: module status `used` / `fallback` / `shadow` /
  `skipped` per step, written by `brain/runner.py:35-68`) for G1 and G3, and the run's score-model record (the same
  `score_model` dict the data manifest and the evidence builder use) for G2.
- **Order:** C13 runs inside `_cap_trade`, after C2 and before C12 (plan check). The first reason shown stays the
  most important one: risk gate, then data, then C13, then plan.
- **Words:** TRADE → WATCH only. WATCH, WAIT and AVOID are untouched. Holdings are untouched (`_cap_trade` returns
  early for anything that is not TRADE).
- **Reasons, plain English:**
  - G1: "The decision rules did not run today, so this idea is held at WATCH."
  - G2: "The score cannot be tied to a known model version today, so this idea is held at WATCH."
  - G3 (in C2): "The market judge did not answer today, so the brain suggests no new trades."
- **No circular import:** `evidence.py` imports `constitution.py`, so `constitution.py` must not import `evidence.py`.
  C13 reads the context directly. A parity test (T6) proves C13 and the evidence builder agree on every fixture, so they
  cannot drift apart.
- **No setting, no switch.** A switch would let the rule be turned off, which D3 does not allow.

## 5. Decisions for the owner

| # | Question | Options | Recommendation |
|---|---|---|---|
| Q1 | When the market judge (M10) does not answer, but breadth is known, may new trades still go through at half size? | **A.** No: NO NEW TRADES for the day, as D3 says for a required check. **B.** Yes: keep today's DEFENSIVE backup and record the check as "answered by backup". | **A.** It follows D3 and the rule that missing data only makes the Brain more careful. Cost: on a day M10 fails, no new paper trades. |
| Q2 | Put the rule in the constitution or in the engine? | **A.** Constitution C13. **B.** Engine, as the plan said. | **A.** The engine cannot see G1, because G1 is the case where the engine did not run. |
| Q3 | Cap at WATCH or WAIT? | **A.** WATCH, same as C2 and C5 and AC-23 ("at most WATCH"). **B.** WAIT. | **A.** It keeps one meaning: "good idea, but a safety check is missing". |

## 6. Effect on today's behaviour

- When M08 and M10 run normally and the model record is readable (the normal case), nothing changes. T5 proves this
  with a replay of stored runs: identical words.
- Before the code PR, a read-only count on the local database copy: how many stored Brain runs had M08 or M10 on a
  fallback, or a score with no model version. A production count needs the owner's OK for one read-only query; it is
  optional.
- The practice-mode trial: the change can only remove TRADE words on days a required check failed. It never adds a
  trade. It touches trial-frozen files, so it goes through the owner's approval script.

## 7. Risk review (review-risk checklist, design stage)

- **Limits checked:** target +8%, stop −4%, half out +5%, 15 trading days, 15% drawdown halt, 25% sector cap, ladder
  limits, `TRADING_MODE=paper`. None is read, changed or bypassed. No sizing code is touched. C12 (size never above the
  risk gate's approval) still runs after C13.
- **Missing data never makes sizing larger:** the rule can only remove a TRADE. It cannot raise a size or change a word
  toward TRADE.
- **Hardcoded values:** none added. The rule has no thresholds.
- **Verdict:** needs owner approval before `main` (trial-frozen files; decision path). The code PR gets a second
  review-risk pass on the actual diff.

## 8. Tests (written first)

| ID | Fixture | Expected |
|---|---|---|
| T1 | M08 raises; fallback gives TRADE for a score ≥ buy level | WATCH, reason G1; risk-gate size not used |
| T2 | M08 in shadow mode | Same as T1 |
| T3 | Model opinion ≥ buy level, `score_model` is None or has no version | WATCH, reason G2 |
| T4 | M10 absent, breadth known (fallback DEFENSIVE) | Banner NO NEW TRADES, every TRADE → WATCH, headline G3 (Q1 = A) |
| T5 | Stored-run replay where all required checks answered | Every word identical to before |
| T6 | Parity: the same fixtures through `evidence.decision_checks` | A stock is capped by C13 if and only if a required check is UNAVAILABLE |
| T7 | Holdings in every fixture | HOLD / MONITOR / REDUCE / EXIT unchanged |
| T8 | All words × all gap combinations | Never bolder (`downgrade` order) |
| T9 | Existing gates (risk gate, data, opinion, sector, setups) | Existing tests still pass; no second gate added |

Focused tests per change, then one full backend regression at the end of the slice. Synthetic fixtures only.

## 9. Delivery

- **Depends on:** PR #641 merged (the parity test imports the builder); this design approved (Q1–Q3); the owner's
  trial-freeze approval script for `brain/constitution.py` (and `fallbacks.py` only if Q1 = A needs a reason constant
  there; the preferred implementation keeps it in `constitution.py`).
- **Not dependent on** #261 S2/S3 (storage) by swing-trade-bot-3d: the rule reads the live context, not stored rows.
- **Effort:** about 2 developer-days including tests and the risk review.
- **Out of scope:** recording rule ids in the engine (the #261 design's own S4, deferred by the owner); any change to
  M07, M08 rules, sizing, stops or limits.
