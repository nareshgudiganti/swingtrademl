# Test results: one run from a signed form

**No test has run yet.** `TEST-RUNS.jsonl` appears with the first one. It is written and checked by
`backend/src/swing_trade_ml/ml/signed_run.py`; never edit it by hand.

1. Write and sign the form (`docs/brain/test-forms/README.md`). For a final test, also reserve the days and have this test approved
   (`docs/brain/reserved-dates/README.md`) with `TEST-RUNS.jsonl`, full path, as its result file.
2. Write the test as three plain functions in committed files, run `git fetch`, and bring `main` into the branch:
   - `load(form, until)` gives the tables as they stood at the end of the day `until`. Each is a `Table(rows, known_on=...)`, naming the
     column with the day on which a row became known. One is `prices`. Rows that hold an outcome, such as training rows, also name `decided_on`.
     Load raw rows up to `until` and work every number out from them, each time again: a stored number may already hold later prices, and nobody can see that.
     Training rows are known after the whole horizon, also when a target or stop was hit sooner. History may not reach into days that
     are reserved for another test. `load` is called about ten times with a shorter `until`; only those days are checked.
   - `pick(tables, day, form)` gives the stocks of that day, in order or with a score. It gets only what was known then. Set every
     seed, sort by something in the rows, and keep nothing from one day to the next, not even a monthly model.
   - `measure(form, picks, tables)` gives one number per measure of the pass mark and the number of finished cases, never a verdict.
3. First try `future_check.make_picks` and `measure` on made-up data: **the run is used up as soon as it starts**, also when it crashes
   or when it uses information from the future. Then `run("<test id>", Program(load, pick, measure))`.
4. Commit the new lines of this record (and of the record of reserved dates), and add a row to `docs/brain/EXPOSURE-LEDGER.md`.

| Verdict | Meaning |
|---|---|
| `pass`, `fail` | Only on reserved days, with the signed pass mark |
| `development only: conditions met` or `not met` | The days were used, or nobody knows. Not evidence, whatever the numbers |
| `inconclusive` | Too few finished cases, or a reason named in the form. Never a pass |

Merge conflict in this record or the one of reserved dates: take the version of `main`, then call `save_runs()`. It saves both, and
also repairs a crash after the result was written. "Already ran": write a new form with a new test id.
The full test suite works out every stored verdict again from the signed form.
