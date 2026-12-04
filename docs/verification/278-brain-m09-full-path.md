# #278 Verification: outcome learning (M09) and the full Brain path

Baseline: `origin/main` at `cbfa4eab` (4 Dec 2026 IST). Tests and this note only. No production code, frozen file, model, proposal or the sealed trial was touched. Parent: Feature 4 (#229). Criteria: AC-20, AC-25. Linked: #263 (5-day outcome ledger), #261.

## In plain English

- A Brain run stores one row per stock (`brain_decisions`). Every run also stores a trace: one line per module with a status (used, shadow, fallback, skipped, rejected). On a replayed day with synthetic data I saw 17 trace lines: M01 used, M02 fallback, M03/M10/M11/M14/M15 used, M04 used, M12 shadow, M13 used, M05 shadow plus a fallback line, M06 shadow plus a fallback line, M07 used, M08 used, M09 used. The stock's own record held one plain reason ("No opinion about this stock today"). So stage statuses exist per run, not per stock.
- Learning (M09) grades an idea only if it came from a live nightly run, is still the newest run of its day, and has 15 later daily bars (or hits +8% or -4% sooner). The result is written once onto the same row (outcome, return, days, resolved day). Running the grader again changes nothing, even if the candles are revised later.
- Replayed runs are stored but never graded. Two replays of one day never hide each other.
- Learning can only draft a "change the buy level" proposal. It never switches a module or a model. A proposal does nothing until the owner accepts it. I proved this by running the weekly learning twice with evidence that produces a proposal: buy level, module modes and model status stayed as they were, and no duplicate piled up.
- AC-20 is only partly met. One idea can be followed from the quality check to its final word and to a matured 15-bar outcome. It cannot be followed to the 5-day matured outcome: the 5-day ledger (#263) is built on the h05 lane's own records and has no link to a Brain decision.
- Three small gaps found: a failed run keeps no stage trace; reject and "go back to the default buy level" take the actor name from the request body (accept uses the credential); a decision has no prediction id or model version (already known, #261).
- `SEALED = False` in `services/trial_seal.py:33`. The test suite forces it to True for every test (`tests/conftest.py:88-93`), so production shows outcomes.

## Results

| # | Check | File:line (baseline) | Observed | Result |
|---|---|---|---|---|
| 1 | Every run stores per-module trace with a status from the five allowed | `brain/service.py:285`, `brain/contracts.py:83` | 17 lines on a synthetic replay; all statuses allowed | pass |
| 2 | Stock record holds reasons only, not a status per check | `brain/service.py:297-317` | one reason string list | gap (#261 G-C) |
| 3 | Replay runs are not graded, same row as a live run is | `m09_learn/scoring.py:62-80` (kind nightly, live, status done, kind idea, outcome null) | replay 0 graded; same row flagged live graded: target on bar 7, +8%, resolved day = bar 7 | pass |
| 4 | Grader twice changes nothing; later candle revision cannot rewrite | `scoring.py:82-115` (only `outcome IS NULL`) | second call 0; values unchanged after revising bar 2 to a crash | pass |
| 5 | Not final yet stays open, then matures once | `outcomes.py:50-51` | 4 bars no hit: open; 15 bars: graded once | pass |
| 6 | Superseded run is never graded | `service.py:332-350`, `scoring.py:75` | older run unscored, newest graded | pass |
| 7 | Replays never supersede | `service.py:335-337` | both stay "done" | pass |
| 8 | Grader ignores the idea's own horizon (always +8/-4, 15 bars) | `scoring.py:104`, `outcomes.py:25-31` | idea with `horizon_days=5` and 5 bars still waits | pinned behaviour (plan horizon is 15, owner decision A6); a 5-day maturity for a Brain idea does not exist |
| 9 | h05 ledger links to a Brain decision? | `db/models/lanes.py` H05Signal columns, `shadow_lanes/outcome_ledger.py:1-5` ("imports nothing from the brain") | no brain run or decision column; `service.py` does not import the ledger | gap (AC-20 5-day half) |
| 10 | Failed run keeps stage trace | `service.py:201-211` writes status and error only | trace empty, no decisions; retry is a new run id with nothing linking it | gap, strict xfail |
| 11 | Unique key on (run, stock, kind) | `db/models/brain.py:68-100` | none; idempotency rests on a new run id each time | observation |
| 12 | Decision carries prediction id and model version | `db/models/brain.py:68-107` | neither column | gap (#261), strict xfail |
| 13 | Weekly learning changes no buy level, mode or model; no duplicate proposals | `m09_learn/learn.py:172-197`, `store.py:22-35` | unchanged; second run adds none | pass (AC-25) |
| 14 | Only the owner's accept makes the buy level count | `store.py:74-94,103-114`, `brain/reader.py:492-497`, `api/v1/endpoints/brain.py:659-685` | `accepted_buy_level` None until accept, then the proposed value | pass (AC-25) |
| 15 | Learning package cannot reach order placement, model promotion; only `store.accept` calls `set_mode` | `m09_learn/*.py` (AST check) | one `set_mode` call, in `store.py` | pass |
| 16 | Learning drafts only buy-level proposals | `m09_learn/proposals.py:150` | `module_mode` is never drafted by code (it exists in `store.accept`, `models/brain.py:117`) | pass |
| 17 | M06 on cannot be switched on by a proposal | `api/v1/endpoints/brain.py:669-675` | 409 (existing tests, `test_brain_m09_learning.py:1305`) | pass |
| 18 | Actor name comes from the credential | accept `brain.py:659-685` (`actor_name`); reject `:688-698` and revert `:701-708` use `payload.by` | accept ignores body; reject records the body name; revert has no principal | defect (low), strict xfail x2 |
| 19 | Trial seal off in production code | `services/trial_seal.py:33` | `SEALED = False`; tests force it True | noted |

## What #261 needs from M09 and the replay path

- M09 itself needs nothing for a per-stock check record: it runs after the decision and writes only outcome columns. #261's record belongs in `service._store` (frozen) and the trace.
- To grade by prediction, M09 reads `brain_decisions` by run and symbol. A prediction id on the decision would let the grader (and the 5-day ledger) join without matching on stock + day.
- Idempotency on retry: `queue.py` turns a restart into a failed run with a fresh run id on retry (`queue.py:56-62`). A check record keyed by (run_id, symbol, check) is safe; nothing today prevents a second insert, so #261 should add a unique key.
- Replay path: `pit_replay.py` and `replay_week.py` store runs with `live=False` through the same `run_brain`, so any new columns land on replays too. M09 skips them by the `live` flag, which stays correct.
- A failed run's trace is lost (finding 10); the check record should be written even for stages that ran before a failure, or the retry cannot show which checks were skipped.

## Limits

- Production module modes and data were not read (no production access). Module modes in the traces are the code defaults of the test database.
- Synthetic data has no NIFTY history, so the banner is NO_NEW_TRADES and no idea reaches TRADE. The path to a TRADE word is covered by other tests (Feature 4 notes, #242).
- A live nightly run for a past day cannot be created, so "the same row as a live run" is the replay's row with `live` set by an UPDATE. The grading code path is the one production uses.
- The 5-day matured outcome was checked only for its link to the Brain (none); the lane's own maturing is tested in `test_h05_*` and `test_outcome_ledger*`.
- `test_brain_run_queue.py::test_starting_a_run_answers_at_once_and_does_not_run_the_brain` failed once on this machine (3.7 s against a 2 s limit); it is timing-based and unrelated to this change.

## Tests

- New: `backend/tests/test_verify_278_m09_full_path.py` (16 pass, 4 strict xfail).
- Existing, re-run and green: `test_brain_m09_learning.py`, `test_outcome_ledger*.py`, `test_brain_service.py`, `test_m09_scored_rows_parity.py`, `test_brain_pit_replay.py`, `test_brain_replay_week.py`, `test_model_activation_guard.py`.

## Proposals (no issue created)

1. Record a stage trace on a failed run (needs `brain/service.py`, frozen; owner approval).
2. Take the actor from the credential in reject and revert (`api/v1/endpoints/brain.py`; small, not frozen).
3. Add a brain decision id (or run id plus symbol) to the h05 ledger view, or a read-only join, so a 5-day outcome can be shown on a Brain idea.
4. Add a unique key on `brain_decisions (run_id, symbol, kind)` with #261's migration.
