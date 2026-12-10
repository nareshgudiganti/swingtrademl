# #697 L1-L5: what the disabled path still writes

Plain-English statement for anyone about to say "with `BRAIN_MULTI_HORIZON` off, nothing changed". It is
checked by `backend/tests/test_l1_l5_disabled_path_writes.py` and `backend/tests/test_l5_disabled_path_verification.py`.
With the switch off (the default) the Brain experiment, every decision, order, size, stop and exit are the
same as before. Two things are **not** the same, and both are additive.

## 1. The complete list of writes that still happen with the switch off

| # | Write | When | Reads it |
|---|---|---|---|
| 1 | One row in `position_policies` | Each time a **new** position is opened (a buy into an existing position writes nothing) | Nothing |
| 2 | Four new empty tables and two empty columns | When the database is migrated on deploy | Nothing |

The migrations (all additive; nothing is copied, backfilled, altered or dropped; each downgrade drops only what it added):

| Revision | Creates |
|---|---|
| `brainhz01` | table `brain_horizon_decisions` |
| `brainhzout01` | table `brain_horizon_outcomes` |
| `pospolicy01` | table `position_policies` |
| `brainhzmem01` | table `brain_horizon_experience`, and columns `memory` and `score_evidence` on `brain_horizon_decisions` (its own L1 table) |

Everything else L1-L5 added (per-horizon records, per-horizon scores, per-horizon memory rebuild, grading) is
guarded by the switch and writes nothing while it is off. No existing table changes: not `brain_decisions`,
`positions`, `orders`, `signals`, `trades`. No alert or trading module reads any of the new tables. Two screens read
them, read-only and never writing: the stock intelligence read (`services/identity/*`, #390) and the idea cards'
similar past cases (`services/similar_case_evidence.py`, feature 3). While the switch is off the tables stay empty,
so those screens say the evidence was not recorded.

## 2. The L5 exception: the position record

**What is written.** A single row in `position_policies`, keyed by the position's id: which strategy opened it,
whether exits are sold by the bot or only alert the owner, the signal, and, where the signal recorded them, the
model name and version, the score horizon, and (for a Brain idea) the plan horizon and policy code. It also copies,
for later explanation, the stop, target, part-sale level and time limit in force at entry.

**When.** Once, in the same commit that books a new position (`services/execution.py`, `_finalize_open_position`),
through `services/position_policy.py`. Buying more of a position you already hold writes nothing and never edits the
record. Positions opened before L5 get no record and are never backfilled. Exits, part-sales and closing never touch it.

**What reads it.** Nothing. Exits read the position's own stop and target and the strategy's current settings. Sizing,
limits, the drawdown halt and the sector cap do not look at it. A test fails if any other file names it.

**If it fails.** The row is written in a savepoint. If the write fails for any reason, including a missing table (an
older database), a warning is logged and the position, its order and its signal are booked exactly as before. The outer
transaction stays usable. The test suite compares position, order, signal, part-sale and close values with the record
written, skipped, raising, refused by the database and with the table absent: they are identical.

**Deleting a position** deletes its record (database cascade).

**Rollback.** Deploy the previous code and leave the table; the old code does not know it exists. To remove it,
`alembic downgrade brainhzout01` drops `position_policies` and the records in it (they cannot be rebuilt); nothing
else is affected. The migrations for the other three tables can be left in place or downgraded in reverse order.

## 3. What this does not claim

No before/after comparison was run on production. This is a statement about the code and a synthetic test database.
