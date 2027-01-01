# Reserved dates: days kept for one final test

**Nothing is reserved today.** The record `RESERVED-DATES.jsonl` appears with the first reservation. It is written and checked
by `backend/src/swing_trade_ml/ml/reserved_dates.py`; never edit it by hand.

1. **Reserve** days that have not happened yet: `propose_reservation(...)` on a branch. The owner's merge makes it count, and
   it must be merged before the first reserved day. All days must read "unused" in `ml/used_dates.py`.
2. **Approve** one exact test: `propose_approval(...)` with the fingerprint of its rules, its decision days, its horizon and its
   result file. The decision days and the days of their outcomes must fit inside the period. **The owner's merge is the approval.**
3. **Look once.** The test calls `start_look(...)` before it reads any data, `mark_seen` before the first result is shown, then
   `mark_finished`. A crash counts as a look; note it with `mark_stopped`.
4. Commit the new lines of the record, and add a row to `docs/brain/EXPOSURE-LEDGER.md`.

A reservation made by mistake is given up with `propose_release(...)`, merged by the owner, and only while nobody has looked.
Days still to come may then be reserved again under a new id.

Several tests may share a period only if all were approved on `main` before the first look. The days open again when every one of
them has finished or stopped.

| Problem | What to do |
|---|---|
| "bring main into this branch first" | Merge `main` into the branch |
| Merge conflict in the record | Take the version of `main`, then call `save_looks()`: it adds this clone's looks again |
| "a test looks once" after a crash | It stays that way. A new test needs a new approval, and days nobody has looked at |
| A warning `reserved_dates_look_not_copied` during a run | The look is written down. Merge `main`, then call `save_looks()` |
| "the looks file ... is damaged" | A write was cut off. Copy the file aside, remove only the unfinished last line, then call `mark_stopped` for the test that was running: it has used its look |
| "there is no holiday list" | Add the year to `core/holidays.py` first |

Other programs that read results call `require_not_reserved(...)`. `backend/tests/test_outcome_programs.py` lists which do, and
fails if a real day is reserved while one of them still does not ask.

Limits: it stops programs that ask, not a person reading the database. A look in another clone is known here only once it is
merged and fetched: run `git fetch` before a test. `HOLDOUT-REGISTRY.jsonl` (SX5, SX10) is separate and unchanged.
