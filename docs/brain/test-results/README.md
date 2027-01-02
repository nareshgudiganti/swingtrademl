# Test results: one run from a signed form

**No test has run yet.** `TEST-RUNS.jsonl` appears with the first one. It is written and checked by
`backend/src/swing_trade_ml/ml/signed_run.py`; never edit it by hand.

1. Write and sign the form (`docs/brain/test-forms/README.md`). For a final test, also reserve the days and have this test approved
   (`docs/brain/reserved-dates/README.md`) with `TEST-RUNS.jsonl`, full path, as its result file.
2. Commit the code of the test (`measure` must be a plain function in a committed file), run `git fetch`, and bring `main` into the branch.
3. `run("<test id>", measure)`. `measure` gets the form, takes days, horizon, costs and stocks from it, and returns one number per
   measure of the pass mark and the number of finished cases. It never returns a verdict. Try it on made-up data first: **the run is
   used up as soon as it starts**, also when it crashes.
4. Commit the new lines of this record (and of the record of reserved dates), and add a row to `docs/brain/EXPOSURE-LEDGER.md`.

| Verdict | Meaning |
|---|---|
| `pass`, `fail` | Only on reserved days, with the signed pass mark |
| `development only: conditions met` or `not met` | The days were used, or nobody knows. Not evidence, whatever the numbers |
| `inconclusive` | Too few finished cases, or a reason named in the form. Never a pass |

Merge conflict in this record or the one of reserved dates: take the version of `main`, then call `save_runs()`. It saves both, and
also repairs a crash after the result was written. "Already ran": write a new form with a new test id.
The full test suite works out every stored verdict again from the signed form.
