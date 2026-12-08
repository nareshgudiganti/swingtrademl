# #536 item 2: does a 5-day result wait on a 15-day workflow?

Written 8 Dec 2026 (IST) by DEV-02 from `origin/main`. Traced on fictional test data only; production not checked.
Pinned by `backend/tests/test_536_delay_trace.py`. The defect found (step 5) is fixed in the same PR (#788).

## Answer

**Yes, for the Brain's per-horizon records, and the cause is the evaluation schedule.** The source record, the
grading rule and the display are not the cause.

- A 5-day Brain record can be graded on the evening its 5th session closes. Its 15-day sibling from the same run
  stays open, because each record has its own window.
- But the only scheduled grading runs inside the **15-day experiment's weekly learning job**, on Saturdays at
  10:00 IST. A finished 5-day result therefore waits up to about 5 days.
- **Defect, fixed in this PR:** that job returned *before* grading when M09 (the 15-day learning) was switched
  off, and skipped grading when the 15-day learning raised an error. In either case, 5-day results were never
  graded. Grading now runs in its own session and its own `try` after the learning, whatever the learning did.
  A grading failure logs a plain warning. The weekly timing is unchanged (an owner option, below).

The v1 paths (model predictions and v1 signals) are graded **every weekday** over each record's own horizon. They
don't wait.

## The trace: one Brain record

Fictional stock TRCA. The run decides on Tue 1 Sep 2026 and writes a 5-day and a 15-day record.

| Step | Where | What happens to the 5-day record |
|---|---|---|
| 1. Scoring and decision | `brain/service.py:429` `_store_horizon_decisions` | The nightly brain run (`workers/scheduler.py:448`, weekdays 15:50) stores one `brain_horizon_decisions` row per horizon (`db/models/brain.py:131`), with its own `horizon_days`, target and stop. The record exists the same evening. |
| 2. Its window | `brain/horizon_outcomes.py:54` `entry_session`, `:63` `_sessions` | Entry is the first open after the decision (Wed 2 Sep). The 5th session is Tue 8 Sep. |
| 3. Gradable | `brain/horizon_outcomes.py:166` `grade_pending(db, upto)` | Called with `upto` = Tue 8 Sep, it writes the 5-day outcome and leaves the 15-day record open. Test: `test_a_5_day_record_is_gradable_the_evening_its_window_closes...`. |
| 4. When it is actually graded | `brain/horizon_outcomes.py:190` `grade_if_enabled` ← `workers/jobs.py` `_grade_horizon_records`, called by `job_brain_learn` (`workers/jobs.py:1669`), scheduled `workers/scheduler.py:478`: Saturday 10:00 IST | The first scheduled grading is **Sat 12 Sep 10:00 IST**: 3 days 18.5 hours after the result was known. A result known at Monday's close waits about 4 days 18.5 hours. Tests: `test_the_only_scheduled_grading...`, `test_a_5_day_result_known_on_tuesday_is_first_graded_on_saturday`. |
| 5. The 15-day coupling (fixed) | before: `workers/jobs.py:1678` (`if _m09_is_off(db): return`), `:1681` (`run_learning(db)`); now: `job_brain_learn` calls `_grade_horizon_records()` after its own `try` | Before, grading ran only after the 15-day experiment's learning (`brain/modules/m09_learn/learn.py:172`) had run and been committed: with M09 off the job returned first, and if `run_learning` raised, the `except` skipped grading. Now grading runs either way. The owner's M09 switch still stops the learning itself. Tests: `test_5_day_results_are_graded_whatever_the_15_day_learning_does` (m09-off, learning-fails), `test_when_the_15_day_learning_raises...`, `test_with_m09_off...`, `test_a_grading_failure_logs_a_plain_warning...`. |
| 6. Display meanwhile | `brain/horizon_outcomes.py:234` `open_trades` | While a record is unfinished, `open_trades` shows "Day n of up to 5" live from the candles. Once the window has ended it drops out (it lists pending records only). The stored result appears only after step 4. So the gap a user sees is between the window ending and Saturday. |

The only other caller is the owner's CLI (`cli.py:587` `_grade_horizons`, via `swingtrade brain learn`), which
grades on demand.

## The other paths (no wait)

| Path | Storage | Evaluator and schedule | Horizon used |
|---|---|---|---|
| Model predictions | `predictions` | `ml/predict.py:272` `evaluate_pending_predictions`, `workers/scheduler.py:247`, weekdays 16:15 | `model.prediction_horizon_days` (`ml/predict.py:302`, `:312`): a 5-day model is graded after 5 days |
| v1 signals | `signals.horizon_days` | `ml/predict.py:346` `evaluate_pending_signals`, `workers/scheduler.py:253`, weekdays 16:17; window end `ml/predict.py:333` | `ml_swing` stores the model's horizon (`strategies/ml_swing.py:221`) |
| Brain strategy signals | `signals.horizon_days` | same daily evaluator | the Brain decision's horizon (`strategies/brain.py:144`, `:159`). That is the 15-day experiment, which is the known G9 label issue (#281 / #238), not a delay |
| 5D research lane (h05) | `horizon_records` (`services/horizon_nightly.py:50`, weekdays 17:30 / 19:30 / 21:30) | none stored: the state is derived on every read (`services/research_lifecycle.py:96` `lifecycle_of`) from the last closed session | its own horizon |

## Options for the owner (none built; each is its own change)

1. Grade the per-horizon records in their own daily job, after the evening candles (for example with the 16:15
   evaluators). It would not depend on M09 or on the 15-day learning. `workers/jobs.py` and
   `workers/scheduler.py` are not trial-frozen. `grade_pending` writes each result once and never rewrites it, so
   a daily run is safe to repeat.
2. Smaller: keep the weekly job, but take the per-horizon grading out from under the M09-off return and give it
   its own `try`. **Done in this PR**: it fixes the defect (step 5) but not the weekly wait (step 4).

Option 1 changes when evidence appears, so it is the owner's call.

## Not covered

Item 1 (the design doc, paused by the owner) and item 3 (provenance columns: a migration, the owner's approval and
possibly frozen files) are out of scope. Production timing was not observed.
