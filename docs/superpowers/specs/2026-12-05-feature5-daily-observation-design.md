# Feature 5: daily forward observation and Paper Observatory redesign

**Status:** DRAFT, waiting for owner approval. Nothing in this document is built.
**Date:** 5 Dec 2026 (IST). **Code read:** `origin/main` `2310bc45`.
**Builds on:** `2026-12-04-feature5-paper-portfolios-requirements.md` (approved; its rules stay in force)
and the owner's Feature 5 brief of 5 Dec 2026.

## 1. Intent

One place the owner can open every day to see whether the model, the Brain, the risk controls and the
portfolio accounting behave correctly. Results are visible from the first day. Past-data replay and
day-by-day observation are never mixed. Nothing can place a real order.

**Not goals:** proving a strategy is profitable, changing any rule or percentage, new models, promoting a
model, new services or infrastructure.
**Failure even if it "works":** a past decision silently changes; a missing input is filled in; a screen
number cannot be traced to a stored row.

## 2. Constraints

- Runs on the production server (owner choice, 5 Dec), built and proved locally first, shipped switched off.
- Deploy, database migration, switching the job on: each needs the owner's approval.
- No edit to files in `backend/tests/trial_freeze.json` (includes M07, M08, market mode).
- No change to trading, order, sizing, stop or limit code. Writes only `sim_*` tables.
- The server has 4 GB and has run out of memory before.

## 3. Approaches for carrying a portfolio from one day to the next

| Approach | Trade-off |
|---|---|
| A. Re-run the whole window every evening | No new storage. Brain time grows every day; a corrected price changes the past and the store then refuses the run |
| B. Store each day's picks and the prices used; each evening rebuild the ledger from them and run the Brain for the new day only | Reuses the one engine unchanged. Needs two new tables |
| C. Save the engine's internal state and resume it | Fastest rebuild. A second copy of the truth that can drift from the rows |

**Chosen (builder's proposal): B.** Rebuilding the ledger is cheap; the Brain is the slow part and runs once
per portfolio per day. Because inputs are stored, a later price correction cannot rewrite a past day.

## 4. Daily job

Weekdays, 23:00 IST, after candles, predictions, the Brain's nightly run and the evening feeds. Registered
only when `PAPER_FORWARD_ENABLED` is true (default false). Holds its own advisory lock; never raises.

1. Is today a trading session? If not, do nothing.
2. Check inputs: candles for the session, stored predictions of the named model, recorded market mode.
3. Missing candles or no model scores on the day itself: record the day as **incomplete** with the reason and
   try again next evening. When processed later, it goes ahead without scores, or without a few prices (under a
   tenth) of stocks nobody holds or picked.
   Still no model scores then: no Model or Brain picks. Brain failure: no Brain picks. Missing market mode: no new
   buys (as in the approved requirements). Nothing is invented.
4. Store the session's prices used and every candidate with its decision and reason (all groups).
5. Rebuild each ledger from stored inputs. Yesterday's picks fill at today's open.
6. Run checks (section 7), store results, store the day's snapshot.

Missed sessions are processed oldest first. A session processed late is labelled **late**, with provenance
`reconstructed`; only same-evening decisions are `forward_paper`. Running the job twice adds nothing.

**Held stock with a split or bonus:** flagged on that portfolio and day; its figures are marked affected.
No silent price adjustment.

## 5. The observation

- Nine virtual portfolios: Momentum, Model-only, Brain-filtered at ₹1 lakh, ₹5 lakh, ₹10 lakh (setups 10,
  16, 19), plus the existing validation account, shown separately. All start the same day.
- Policy `brain-plan` (+8% / −4% / half at +5% / 15 sessions), as approved. The 5D research run stays
  separate and is not part of the first release.
- Model: one named model version for the whole observation (proposal: `swing_classifier` v2). A new model
  version means a new observation. The screen states that it predicts +2% in 5 sessions while the plan
  aims for +8% in 15.
- Universe: fixed list, stored when the observation starts.
- Length (proposal): 60 trading sessions; viewable every day; "provisional" until then.
- Benchmark: NIFTY 50 bought at the start day's open, same starting money, from stored candles. Shown before
  and after an assumed one-time cost.

## 6. Storage (one migration)

| Table | Holds |
|---|---|
| `sim_inputs` | Run, session, stock: the prices used |
| `sim_decisions` | Run, session, group or portfolio, stock: score, prediction id, decision, reason, order, time recorded |
| `sim_job_days` | Run, session: status (complete / incomplete / failed / late), reason, runtime, data freshness |
| `sim_checks` | Run, session: check name, component, expected, actual, pass/fail, error |
| `sim_reviews` | Run, session: review status, comment, issue link. The only rows the owner can edit |

`sim_runs.run_kind = 'forward'`. Existing `sim_*` tables keep their meaning.

## 7. Checks stored every day

Cash plus holdings equals equity; cash never negative; no duplicate rows; every fill traces to a decision;
portfolios do not affect each other; customer tables unchanged (checksum); data fresh; model scores present;
Brain modules that fell back; stored history matches the rebuild. A loss is never a failed check.

## 8. Screen (`/trademind/paper-observatory`, owner only)

First release:
- **Today** (default): last session, observation day, job status, data/model/Brain availability, three groups
  and benchmark (daily and since start), open and completed trades, failed checks, unreviewed days.
- **Portfolios:** comparison table, then the existing detail and trace views. Stock names link to the existing
  Stock Detail page by `security_id`.
- **Journal:** pick a date; scores, decisions, rejections with reasons, opens, closes, changes, problems;
  review status and comment.
- **Checks:** the stored check results.

Later, in this order: **Model vs Brain** (including what happened afterwards to rejected stocks, and "not
enough evidence" until there is), **Experiments** (list, then create), **Settings** (read-only while an
observation is running).

The only write from the screen is the review row.

## 9. Order of work

1. Local: tables, stored-input rebuild, daily job, checks. Prove on made-up data.
2. Local: Today, Portfolios, Journal, Checks.
3. Local: replay recent sessions end to end; measure time and peak memory.
4. Owner approves: migration, deploy, switch on.
5. Benchmark detail, Model vs Brain, speed work, Experiments, Settings.

## 10. Acceptance

- Running a day twice adds nothing; a holiday creates no row.
- Stopped half way, the next run finishes with the same result as an uninterrupted one.
- Day-by-day processing gives the same ledger as one historical run over the same stored inputs.
- A corrected candle does not change a stored day.
- Missing candles, scores or Brain each produce the stated status and no invented decision.
- Every number on the four tabs traces to stored rows; non-owners are refused.
- No order, position, signal or model row changes.
- Measured time and memory on a local run are reported before the owner is asked to switch it on.

Focused tests only; one full regression before release.

## 11. Left to the builder

Column names, lock id, API shapes, the assumed benchmark cost, exact screen layout.

## 12. Open points to check during the build

- Where the Brain's time goes (not yet profiled). Measured 5 Dec on a local test copy: 21 s per Brain
  portfolio-day (100 portfolio-days, 36 minutes in total, no repeat check). The 4 Dec dry run measured 71 s.
  Memory was not measured.
- Momentum and Model-only run without market modes (treated as NORMAL), as the approved requirements say.
  Today and Model vs Brain must state this beside the comparison.
- Whether production has the stock identity links the engine needs (the backfill tool crashed on index rows
  in the local dry run).
- Merging `main` and deploying also applies `simulation03` in production (already recorded on #713).
