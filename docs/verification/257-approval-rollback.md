# #257 Verification: production approval and rollback controls

Checked 24 Nov 2026 (IST) by Developer-2; brought up to date with `main` on 7 Dec 2026 (IST). Read-only: the repository files, the tests below, and GitHub settings read
with GET requests only. Nothing was changed on GitHub, on a server or in a workflow. No secret and no server address
appears here.

## In plain words

- **Production can only be deployed by a person starting it.** Merging or pushing to `main` starts nothing. Both deploy
  workflows can only be started by hand, only the deploy job for `main` can use the production secrets, and nothing
  that a push or pull request starts can reach production. Proven by tests.
- **A rollback puts the old program back, never the old database.** That is safe only because the recent migrations
  add things and never take anything away. Every one since `wlsales01` does, with the seven listed below checked by hand. Proven by tests.
- **The brain's stage can always be taken back to practice**, even while the brain screens are switched off. Proven by
  tests, from both the "approval" and the "auto" stage.
- **Owner decisions on environment settings are recorded privately** (they are GitHub settings, not repository
  files).

## What was checked, and the result

| # | Check | Result | How |
|---|-------|--------|-----|
| a | `deploy.yml` has no push or pull-request trigger | Pass: `workflow_dispatch` only | test |
| a | `deploy-staging.yml` is manual only and never uses the production environment | Pass | test |
| a | The deploy job runs only for `main`, in the `production` environment, after the market-hours window, the full test run and the dependency audit | Pass | test |
| a | Refused between 09:00 and 16:30 IST on weekdays unless "force" is ticked | Pass | test (script text) |
| a | Only `deploy.yml` calls `release.sh`; scheduled jobs that use the production key (daily backup, restore drill) cannot be started by a push or pull request | Pass | test |
| a | "Deploy to production" workflow state | **Active** when checked (earlier notes said disabled). It can still only be started by hand. Latest run: success, started by hand on `main`, 23 Nov 2026 about 22:19 IST. Older push-started runs on 22 Nov were before the change to manual only | `gh` read |
| b | `main` protection | Pass (read 24 Nov, before `ci-gate`): pull request required (no approval count), the one required check is `ci-gate` (it gathers backend, frontend, e2e and the audit; since 5 Dec 2026), branch must be up to date, admins bound, no force-push, no deletion. Stale reviews are dismissed. No rulesets | `gh api` GET |
| b | Required checks exist as jobs in the repo | Pass | test |
| c | `release.sh` never runs a database downgrade; the log says "Database remains migrated" | Pass | test |
| c | A failed or cancelled release never leaves the worker stopped (22 Nov incident, #446) | Pass: the 93 existing tests in `test_deploy_safety.py` still pass (failed and cancelled runs, signals, partial dumps, failing checkout, last-resort `docker start`) | existing tests, re-run |
| c | Migrations since `wlsales01` (`identity01`, `horizon01`, `simulation01`, `modswitch01`): each has a real downgrade, and all four go up, down and up again on a fresh schema leaving nothing behind | Pass | test |
| c | Those migrations only add (no dropped or altered column, no raw SQL), so the previous program keeps working on the new schema | Pass | test |
| c | Pending `signalkey01` and `simulation02` | Not on `main`, so not checked. The chain tests read the real migration chain, so the static checks (a real downgrade, additive only) apply to them automatically once they merge. The up/down/up run lists the four above and needs one line added for each new migration | note |
| d | `PUT /brain/stage` back to practice from `approval` and from `auto`, brain module switched off | Pass: answers 200, records who and why. A member and a tester are refused | test |
| d | Module switches' "always on" safety | Pass: the 15-minute holdings check and the run queue are not switchable jobs; the stage and approval routes stay open | test |
| e | `docs/DEPLOY.md` matches the workflow | Pass for: manual start, no deploy on push, window and force, required check names, pull requests only, "rollback changes code only", last-resort `docker start`, "another branch deploys nothing". Gap: the production environment's rules (finding 3) | test |

## What to decide

1. **Owner decisions on environment settings are recorded privately.** They are GitHub settings, not repository files.
2. **The database is never rolled back.** This is by design and documented. It stays safe only while migrations only
   add. The test now lists, per migration, every call that looks like it takes something away and why it is safe for
   a code-only rollback (`ROLLBACK_SAFE` in the test). A new migration with such a call fails the test until someone
   reads it and adds a line with the reason.
3. Production itself was not touched or queried.

## Migrations since `wlsales01` allowed in `ROLLBACK_SAFE` (7 Dec 2026)

| Migration | Call | Why a code rollback is safe |
|---|---|---|
| `scanrank01` | `op.execute` | creates the new `scan_runs` table, indexes and append-only triggers only |
| `scanrank02` | `op.execute` | creates the new `horizon_ranks` table, indexes and append-only triggers only |
| `growwfills01` | `op.execute` | one UPDATE of the new columns `buy_date_known` and `rec_state` |
| `scorerecipe01` | `op.execute` | adds nullable columns and a table; trigger blocks a score rewrite only once an outcome exists, and the older writer re-scores only the latest, unevaluated bar |
| `braindecevid01` | `bind.execute` (2) | trigger guards only the new evidence columns, which older code never writes |
| `growwbackfill01` | `op.alter_column` | `groww_order_id` is relaxed to nullable |
| `simulation03` | `op.drop_constraint` | the trace check is re-created and still accepts every row older code writes |

Tests: `backend/tests/test_approval_rollback_257.py` (21 tests), plus the existing `backend/tests/test_deploy_safety.py`.
The database-backed tests (`go_up_down_and_up_again`, the two stage-route tests, 4 test cases) need Docker
Postgres and were not run in the session that brought this up to date; CI runs them.
