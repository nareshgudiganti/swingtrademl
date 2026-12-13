# 5-day, 10-day and 15-day models: what exists, what it was built to predict, and what has been proved (#536, item 1)

Written 9 Dec 2026 (IST) from `origin/main`. It describes what the code and the saved evidence say, and nothing more.
**No model is validated.** Where something is not recorded, this document says "not recorded" instead of guessing.
Production was not checked. Every statement has a source in the last section.

## In one page

| | 5-day | 10-day | 15-day |
|---|---|---|---|
| What the model is asked | "Will the close 5 trading days from now be at least 2% higher?" (an end-of-window question, no stop) | "Will the price reach +6% before -3.5% within 10 sessions?" | "Will the price reach +8% before -4% within 15 sessions?" |
| Trade rule used to judge a record | +2% target, -4% stop, within 5 sessions | +6% / -3.5%, within 10 sessions | +8% / -4%, half sold at +5%, within 15 sessions |
| Models that exist | Models 2, 16, 17 (large, mid, small caps), running in the 5-day research lane | 21 research files, never activated | 20 research files (plus registry rows whose files are gone), never activated |
| Evidence | Protocol run 1 is in progress (2 Nov 2026 to 28 Jan 2027). Earlier research runs failed. | Failed, deferred | Failed. The planned lab was never started |
| Research-only under today's rules? | No (it may feed a Brain decision) | Yes | Yes |
| Validated? | **No** | **No** | **No** |

The list of validated models in the code is empty (`core/research_config.py`, `VALIDATED_MODELS_V1 = ()`). Because of that,
every stored Brain idea is a research experiment and none is a recommendation (`services/recommendation_status.py`).
Adding a model to that list needs a code change and the owner's explicit approval, with the evidence file named in the entry.

## The rules each horizon is judged by

One versioned table, `hz-rules-v1` (`core/research_config.py`), says what counts as a win for each horizon and which horizons
are research-only. A version never changes once written; a new rule is a new version approved by the owner. Every horizon record
stores the version name and a fingerprint (sha256) of the rules it was made under, so an old record never changes meaning.
The Brain's per-horizon policy table (`brain/horizons/policy.py`) holds the same numbers, and a test checks the two agree.

| Horizon | Target | Stop | Half out | Window | Research-only |
|---|---|---|---|---|---|
| 5 sessions | +2% | -4% | none | 5 | no |
| 10 sessions | +6% | -3.5% | none | 10 | yes |
| 15 sessions | +8% | -4% | +5% | 15 | yes |

Score words are the same for every horizon (owner decision 2026-11-20): at least 0.80 reads TRADE, at least 0.60 WATCH, else WAIT.
Only a model frozen with the registry role `final` may decide for any horizon; letting the 5-day horizon also take a model marked
`prod` is an owner decision that is still pending.

## 5-day models (2, 16 and 17)

The three saved models were opened and checked in the 24 Nov 2026 audit (`docs/model-audit/2026-11-24-as-built-models-2-16-17.md`).

| | Model 2 (large caps) | Model 16 (mid caps) | Model 17 (small caps) |
|---|---|---|---|
| Type | LightGBM classifier, 400 trees, not calibrated | same | same |
| Inputs | 37 | 46 (model 2's 37 plus 9) | 46 |
| Trained on | 49 large-cap stocks | 24 mid-cap stocks | 30 small-cap stocks |
| Training rows (train / test) | 38,516 / 9,629 | 18,152 / 4,539 | 22,734 / 5,684 |
| Area under the curve on its single test split | 0.528 | 0.544 | 0.525 |
| Hit rate among bars it scored 0.60 or higher | 0.284 | 0.358 | 0.316 |

In plain words: an area of 0.50 is a coin flip, and these sit at 0.52 to 0.54. Model 2's precision (0.284) is barely above the rate at
which the target happened anyway in its test data (0.261). These are single-split numbers with no confidence range.

What the audit found about how they were built, all still true:
- Today's training code cannot reproduce them. They were trained in August 2026 with a different label code, a split by row count, and no gap between
  training and test rows. Today's code builds the 15-day barrier label with a date split and a purge.
- The training commit and command are not stored; the saved files do not hold training dates or library versions; the registry's
  `hyperparameters` is empty for all three (the values are code defaults); `label_kind = endpoint` was filled in by a migration default on 15 Sep 2026,
  not recorded when the models were trained.
- Model 16 version 2 is a byte-identical copy of its version 1.
- The mid and small models were trained on 24 and 30 stocks but score many more (150 and 104 stocks in the local strategy lists), so most stocks they score
  were never in their training data.
- Since early October 2026 production serves the `obv_slope` input with a different formula than the models were trained on (tracked as #272).

**What the 5-day evidence says so far**
- fd-protocol-v1 (21 research models, 2023-07 to 2025-01): **failed** on predictive skill (10 of 21 folds) and on economics (3 of 17); the best five picks averaged
  -0.37% a trade over 1,980 trades. Owner decision 2026-10-26: the models stay inactive.
- The 25 Nov 2026 large-cap run (#219, exploratory, 52 of today's large caps, so survivors by construction): none of the three candidates made money after costs
  (picks lost about 0.5% to 0.7% a trade); none beat the average stock out of sample; the average scored stock itself lost about 0.45% a trade under the +2% / -4% / 5-session rule.
- The 5-day research lane (h05) runs models 2, 16 and 17 under a signed protocol. Run 1 is in progress, 2 Nov 2026 to 28 Jan 2027, and stays INCONCLUSIVE until about 40 matured days.
  The first 5-day verdict that could say more is therefore expected after late January 2027. Runs 2 and 3 are started by hand after 28 Jan 2027.

## 10-day

The 10-day model was a research gate on the same 49 large caps (21 files, label +6% before -3.5% within 10 sessions, 53 inputs). It **failed**
(td-protocol-v1: the picks beat every stock in 8 of 21 folds and lost about 0.34% a trade over 1,980 ideas) and is **deferred**: no retrain and no 10-day slot
without a new hypothesis and an owner-approved protocol. It is research-only, so no Brain decision may use it.

## 15-day

- **The rule.** The Brain's locked trade rule is +8% / -4%, half sold at +5%, within 15 sessions. It is the plan printed on an idea.
- **The research models.** 20 saved walk-forward files (label: +8% before -4% within 15 sessions, 53 inputs) and, in the **local development copy** of the registry, 150 rows, 130 of them pointing to files that no longer exist there.
  Production is different: it has 20 registry rows in all (3 active: models 2, 16, 17; 13 trained; 4 archived), and the model backup copied all 20 files on
  4 Dec 2026 (owner-approved read-only check, #705, 8 Dec).
  None was ever activated. The protocol run **failed** (wf-protocol-v1): the model beat every stock in 7 of 21 folds and was profitable after costs in 9 of 21; the model's
  ideas averaged -0.20% a trade against -0.02% for every stock.
- **The planned lab** (six candidates, S0/S1/S2 for large caps and S0M/S1M/S2M for mid caps) was **never built or started**. The amendment that would allow it lapsed on
  5 Dec 2026 unsigned, and the start guard still refuses. A future 15-day lab needs a new amendment the owner approves. Two of its tickets (#224, #225) are closed as not planned.
- It is research-only, so no Brain decision may use a 15-day model today.

## The score-and-plan mismatch

On the live Brain path, as the 24 Nov audit read it, the score for a stock comes from model 2 (`brain/reader.py`: the model name is `swing_classifier`), which was trained for the **5-day, +2%** question. (The per-horizon records added since then name the model each one used, so check the record, not this paragraph, for a given idea.)
The plan printed on an idea is the Brain's **15-day, +8% / -4%** rule. They are different questions, and a high score is not a chance of reaching the plan.
The code says so in words: `plan_score_note` (`brain/score_wording.py`) adds "the score is the 5-day model's ranking, a separate reading from this 15-day plan: it is not the chance of reaching the plan",
and says the score's horizon "is not recorded" when it is unknown. The daily check has a row for exactly this, named **"Score matches the trade plan"** (`services/brain_daily_check.py`, the check at line 359, listed at line 411; tested in `tests/test_brain_daily_check.py`). It compares the live scoring model's own question (the 5-day, +2% score model) with the plan's (+8% before -4% within 15 days) and reports "NOT matched" when they differ. That "NOT matched" reading for production is **as the daily check reports it; this document did not verify it**. Making the live decision engine pair a score with a plan of the same horizon is the open item G9
(`brain/modules/m08_decide/engine.py`), blocked on approval to change a trial-frozen file (#281 and #238). The per-horizon records (#697) already keep each horizon's score and plan apart.

## How a record links back to its model (provenance)

| Row | What it names |
|---|---|
| Horizon record (`horizon_records`) | the model (id, name, version), the research-rules version and its fingerprint, the scan key, the run reference, the input cut-off time, the session the score is for, the session its window ends, and when it was scored |
| Score-ledger row (`score_ledger`) | the model (id, name, version), the scan key, the run reference, the recipe, the input cut-off, and when it was scored |
| Brain per-horizon decision (`brain_horizon_decisions`) | the model (id, name, version), the policy code, the plan and the evidence record, with the run it belongs to |
| Stock intelligence read | the same fields on each item (the model's registry role and the rules' fingerprint were added by #818), plus `stale` and its age from #815 |
| Admin "Models" tab | marks a model "used" when a decided Brain per-horizon decision names it (#818) |

**Still not recorded anywhere**, and each needs a database change and the owner's approval (and may touch trial-frozen files):
a model id on the Brain's idea table (`brain_decisions`), a code version on any score, signal or decision row, who approved a model, and a link from a model to its evaluation report.

## What this document does not say

- It does not say any model is good, validated, safe or ready. The evidence above is the whole of it.
- It does not describe production. The audit read local copies; the saved model files are not in the repository; the hashes in the 5-day protocol were taken from a production backup on 30 Oct 2026, and this
  document did not re-check them.
- It does not predict the 5-day verdict; it only says when more evidence becomes possible.

## Sources

- `docs/model-audit/2026-11-24-as-built-models-2-16-17.md` (models 2, 16, 17), `docs/model-audit/2026-11-24-research-candidates-10d-15d.md` (10-day, 15-day, lab candidates), `docs/model-audit/2026-11-25-219-results.md` (large-cap research run).
- `docs/brain/evidence/fd_v1/`, `td_v1/`, `wf_v1/` (the failed protocol runs), `docs/brain/EXPOSURE-LEDGER.md`, `docs/architecture/CURRENT-STATE.md` (status table, 10-day and 15-day decisions, 5-day run dates).
- `docs/design/536-delay-trace.md` (item 2: why a 5-day result can wait for the weekly grading job).
- Code: `core/research_config.py`, `brain/horizons/policy.py`, `services/recommendation_status.py`, `brain/score_wording.py`, `brain/reader.py`, `brain/modules/m08_decide/engine.py`,
  `db/models/horizon.py`, `db/models/identity.py`, `db/models/brain.py`, `services/stock_intelligence.py`, `services/admin_model_overview.py`.
