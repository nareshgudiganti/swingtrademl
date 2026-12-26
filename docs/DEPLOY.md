# Deploying to production

Written for: whoever is releasing this bot — including Claude in a future session.

Production is the DigitalOcean droplet behind <https://swingtrademl.com>. **Pushing
or merging to `main` does not deploy.** The owner starts every release by hand:
Actions, Deploy to production, Run workflow, branch `main`.
`.github/workflows/deploy.yml` re-runs the whole test suite (`test.yml`: backend,
frontend and browser tests) and only releases to the droplet if it passes, so a red
commit cannot reach production. It releases the tip of `main` at the moment the run
starts. Started from any other branch it runs the tests and deploys nothing.

If the "Run workflow" button is missing or `gh workflow run` is refused, the workflow
is switched off in GitHub (Actions, Deploy to production, Enable workflow); only the
owner decides that. While it is off, nothing deploys, and merging still changes nothing
on the server.

Prod configuration (`.env`) lives on the droplet at `/root/app/.env` and is *not*
in this repo. Nothing here can change it, and SSH from a dev machine is blocked —
so any fix that has to change prod behaviour must be a **code** change.

## The routine

1. **Branch off the current `origin/main`.** Never off a stale local `main`.

   ```bash
   git fetch origin
   git worktree add -b fix/<short-name> <tmp-dir> origin/main
   ```

   A worktree keeps whatever is half-finished in the main checkout untouched.
   More than one person (or session) edits this repo, so assume the working tree
   is not yours alone.

2. **Make the change, tests first.** See `CLAUDE.md` for the TDD expectation.

   **Branch adds or changes a migration?** Before deploying it, push the branch (not to `main`)
   and run Actions, **Restore drill**, Run workflow with `upgrade_check` ticked and the branch name
   in `ref`. It runs the branch's `alembic upgrade head` on a restored copy of the prod backup (a
   throwaway container, never the live database) and reports the revision before and after.
   Do not deploy if it fails. Details: `docs/QUALITY-CHECKS.md`, "Database upgrade test (qa5)".

3. **Verify — all three, every time.** A green run of the one file you touched is
   not a green suite.

   ```bash
   backend/.venv/Scripts/python.exe -m pytest -q          # needs Docker Postgres up
   cd frontend && npm run typecheck && npm run build
   backend/.venv/Scripts/python.exe -m ruff check <changed files>
   ```

   The deploy's own gate (`test.yml`) is wider than these three: it also runs
   `npm test`, the browser tests (`npm run e2e:typecheck`, `npm run e2e`), the
   migrations-from-empty check (`backend/scripts/check_migrations.py`) and the
   money-code coverage floor. Ruff and `npm run lint` are advisory there. A branch
   can pass the three above and still fail the deploy.

   - The backend suite needs the Docker Postgres on port 5433. If it is down,
     DB tests hang for ~264s and then fail confusingly. A port check is not a
     liveness check — actually connect.
   - If the test DB schema is stale (errors like `column ... does not exist`),
     drop and recreate the schema of **`swing_trade_ml_test` only**.
   - `npm run lint` currently fails for lack of an eslint config. That is
     pre-existing; `typecheck` and `build` are the real gates.
   - Ruff has known pre-existing findings. Compare against `origin/main` (run the same
     command in a clean worktree of it, never a bare `git stash`) and only fix the ones you added.

4. **Rebase onto `origin/main` again before pushing.** It moves often.

   ```bash
   git fetch origin && git rebase origin/main
   ```

   Then re-run the suite — a clean rebase is not a passing one.

5. **Get it onto `main`, then the owner starts the deploy.**

   ```bash
   git push origin fix/<short-name>          # then a PR the owner merges
   ```

   `main` takes pull requests only (required check: **ci-gate**, which passes only when every part the change needed
   (backend, frontend, e2e) has passed, plus gitleaks; admins are bound by the rule), so a direct `git push origin HEAD:main` is refused:
   use a pull request. The owner merges (there is no owner-tick check since 10 Dec 2026). An agent
   never merges with `--admin`. An agent may turn on auto-merge (`gh pr merge <n> --auto --squash`)
   when the owner asks for a merge; the PR then merges by itself once the box is ticked and the
   checks are green. These settings live in GitHub, not in the repo, so the owner confirms them.
   A merged commit has passed those checks, but the deploy tests the tip of `main` again, so it can
   still fail there.

   When the owner is ready to release, the owner runs Deploy to production on
   `main` (Actions page, or `gh workflow run deploy.yml --ref main`). An agent starts that run
   only when the owner has asked for that deploy; approval of a merge is not approval to deploy.
   It releases everything merged since the last deploy, and every merged commit must
   pass the tests together, so someone else's red commit blocks your deploy.

   **Before that run, check rollback safety for everything it releases.** Each PR's migrations were
   already checked in CI. Check them again from the commit production runs, and read every
   `Rollback:` line it prints:

   ```bash
   gh run list --workflow deploy.yml --branch main --status success --limit 1 --json headSha   # production
   git fetch origin
   python backend/scripts/check_rollback_safe.py --base <that sha> --head origin/main
   ```

   Exit 0: no migration since that commit could stop the previous release from running, or each one
   carries a `Rollback:` line you have read. Exit 1: do not deploy; the migration needs a fix or a
   `Rollback:` line through a PR. Exit 2: the commit is missing locally; fetch and run it again.

6. **Watch the release, don't assume it.**

   ```bash
   curl -s "https://api.github.com/repos/nareshgudiganti/swingtrademl/actions/runs?per_page=5"
   ```

   After the owner starts Deploy to production on `main` (a new run), wait for that run to reach
   `completed / success`. Merging alone starts no run, so if none appears, nothing was deployed.

   A red run does **not** always mean "nothing changed". `infra/deploy/release.sh` builds the
   new images, stops the worker, saves a database dump, runs the migrations, then starts the
   api, frontend and worker and waits up to 3 minutes for a fresh worker heartbeat. If a step
   fails after the worker was stopped, the script tries to put the previous images back and
   start them, but it cannot undo migrations ("Database remains migrated"), and if putting the
   old images back also fails, `release.sh` makes a last attempt with `docker start stml-worker`
   and says so in the run log if even that fails. A failure before the worker was stopped
   (tests, window, disk check, build) leaves the running site as it was, and the script puts
   `/root/app` back on the commit that is running, so the next deploy records the right previous
   commit. A failed or cancelled deploy job sends a Telegram message (the `deploy-failed` job).

   **Expect an uptime alert during a deploy.** The worker is stopped for the database dump and the
   migration, a few minutes, and `uptime.yml` now reads `scheduler_running` from the public
   `/ready` answer without needing the API key. If an uptime check happens to run in that window it
   messages Telegram that the scheduler is not running, and messages again when it is back. That is
   the deploy, not a fault: confirm the deploy run finished green and the next uptime run says all good.

7. **Confirm prod is actually serving it.**

   ```bash
   KEY=$(grep '^API_KEY=' .env | cut -d= -f2-)
   curl -s -H "X-API-Key: $KEY" https://swingtrademl.com/api/v1/status
   curl -s https://swingtrademl.com/api/v1/health
   ```

   `/status` does not expose the released commit, so a green deploy run plus a
   healthy `/health` is the available evidence. The deploy's `smoke` job does
   these checks automatically from outside, but it runs only after the deploy job
   succeeded and messages Telegram when its checks fail. A failed or cancelled deploy job is
   announced by the separate `deploy-failed` job; if that message cannot be delivered its step
   goes red, so open the run either way. The backstop is `uptime.yml`,
   which is scheduled every 10 minutes (GitHub can run it much later), checks the site and the scheduler, and messages Telegram
   (see `docs/QUALITY-CHECKS.md`, "After-deploy smoke test (qa2)"). Where the change is
   behavioural, name the observation that will confirm it and when it happens —
   for a scan change, that is the next 15:45 IST run.

8. **Clean up.** `git worktree remove <tmp-dir> --force && git worktree prune`.
   Leave the main checkout as you found it.

## Post-deploy smoke list

Read-only checks, after every deploy and before saying it went well. Use the same `KEY` and `curl` form
as step 7 above (`https://swingtrademl.com/api/v1/...`). `DIGEST` below means
`GET /api/v1/ops/digest` (owner key or ops key). The checks change no settings, trades or data you care about; the app may record routine housekeeping (an expired broker session marked inactive, a key's last-used time).

1. **Commit.** The deploy run (Actions, "Deploy to production") is green and its commit is the `main`
   head you meant to deploy. No endpoint shows the released commit: `GET /health` returns only
   `status`, `app`, `environment` and `version` (the package version, not a commit), and `/status` does not
   expose it either. Good: run green, commit matches, `/health` says `"status":"ok"`.
2. **Paper mode.** `GET /status`: `trading_mode` is `paper` and `live_trading_enabled` is `false`
   (`GET /ready` shows the same two fields). Anything else: stop and tell the owner.
3. **Scheduler and worker up.** `GET /status`: `scheduler_running` is `true`; `DIGEST`:
   `scheduler.worker_alive` is `true`. Right after a deploy the worker can take a minute to report.
4. **Brain module modes.** `GET /brain/modules` (list `modules`, field `mode`): M08 and M10 are `on`; the
   others are as expected (as of 8 Dec M05, M06 and M12 are `shadow`). A module that moved on its own
   is a finding.
5. **Release switches off.** `GET /status`, list `scheduled_jobs` (field `id`): none of
   `horizon10_nightly`, `horizon15_nightly`, `scan_rank_final` or `paper_forward_daily` appears, unless the
   owner turned that one on (each job exists only when its switch is on). The multi-horizon switch
   (`BRAIN_MULTI_HORIZON`) has no read-only endpoint: the owner confirms it from the server settings.
6. **Latest candle is the last trading day.** `DIGEST`: `data_freshness.stale` is `false` and
   `data_freshness.latest_daily_candle` is on or after `expected_latest_candle`.
7. **Server disk below the warning level** (85% by default, `OPS_DISK_WARN_PCT`) (from #404 disk digest).
   `DIGEST`: the `server_disk` section has status `ok`. `warn` or `unknown`: free space (or find out why it cannot be read) before the next deploy.
8. **No jobs needing a look.** `DIGEST`: `scheduler.jobs_needing_a_look` is empty and `all_clear` is `true`.
   If `all_clear` is `false`, `needs_attention` says why in plain words.

## Timing

The scan that trades runs at **15:45 IST, Mon–Fri**. A deploy restarts the worker,
so `deploy.yml` **refuses** to deploy on weekdays between **09:00 and 16:30 IST**
unless the run is started with "force" ticked (emergency fixes only). Start the
deploy as a NEW run after 16:30 IST, never by re-running an old run: a re-run
redeploys that run's old commit, not the current `main`.

**Stopping the worker can take a few minutes.** It starts no new job and lets the running ones finish: up to 8
minutes, or 30 seconds in market hours (09:00-15:30), because the stop-loss check pauses while it stops. After it
starts again, a model backup, company filings or fund price download that was missed runs once, two to six minutes
later. The scan and the Brain are never repeated this way (`workers/restart.py`).

## When the push is blocked

A push or merge to `main` no longer deploys, but Claude Code's auto mode still
classifies a push to `main` as a production change and blocks it unless the operator has granted permission. Claude **cannot grant
itself that permission** — writing the permission file is itself blocked as
self-modification, by design.

So either the operator merges/pushes (and then starts the deploy by hand), or they add the rules in
`.claude/settings.local.json` themselves (gitignored — never commit deploy
permissions to this public repo). See the "Letting Claude deploy" section of
whatever onboarding note the operator keeps; the rules needed are
`Bash(git push origin *)`, `Bash(git fetch *)` and `Bash(git rebase *)`, with
`Bash(git push --force*)` denied.

## Rollback

Revert the commit on a branch, merge the revert by pull request, then the owner starts a
NEW Deploy to production run on `main`. It is the same pipeline, and it re-runs the tests
on the way back, so a red test also blocks a rollback:

```bash
git fetch origin
git switch -c revert/<short-name> origin/main
git revert <bad-sha>                  # for a merge commit: git revert -m 1 <merge-sha>
git push origin revert/<short-name>   # then a pull request; main is protected
gh workflow run deploy.yml --ref main # the owner, after the revert is merged
```

- Never start the rollback by re-running the old good run: a re-run redeploys that run's
  own commit, which silently drops everything merged since.
- Weekdays 09:00 to 16:30 IST the run is refused unless "force" is ticked; tick it for an
  emergency rollback.
- A revert changes code only. Migrations that already ran stay applied (`release.sh` never
  downgrades), so check that the older code works on the newer schema first. CI's rollback check
  (`backend/scripts/check_rollback_safe.py`) already rejects a migration that drops, renames or tightens
  something, or lets an existing column hold empty values, unless its docstring says `Rollback: safe - ...`
  or `Rollback: NOT safe, owner approved ...`: look for those lines in the migrations the bad release added.
- Do not roll back past the capability registry (#335, merged as #800, `1d354072`). Older code reads a plan's
  features from `subscription_plans.features`, and a grant changed on the Admin capabilities tab is saved only in
  `plan_capabilities`, so it would be lost. Production and the release before it both include the registry, so a
  normal one-release rollback is not affected (V2-M08-T02 G2).
- Merging the revert does not change production. Until the new run succeeds, production is
  still running the bad commit.

Do not force-push `main`. It would skip the tested path and can silently drop
whatever else landed since.

### Emergency: put the previous images back by hand

The revert above is the normal way back. Use this by-hand path only when waiting for a revert pull
request and a full test run would do more harm than skipping them:

- **The automatic rollback failed.** A failed deploy normally undoes itself: `release.sh`'s `rollback()`
  starts the previous images and says so in the deploy log ("restoring previous application images").
  Use this path when that log shows one of its `WARNING`/`ERROR` lines, or the site or worker is still
  down afterwards.
- **The deploy succeeded but production is badly broken.** For example, smoke check 2 (paper mode)
  fails, or the worker keeps crashing.

It runs the same commands as `rollback()`, on the droplet, from the console (SSH from a dev machine is
blocked). Only the owner runs it.

1. **Find the release to undo.** Each release that got past the disk check has a folder
   `/root/backups/release-<time>-<sha12>`. `<sha12>` is the release being deployed, and the folder holds
   `previous-sha` (the commit that was running before) and `rollback.json` (the images to go back to).

   ```bash
   cd /root/app
   ls -1dt /root/backups/release-* | head -3        # newest first
   REL=/root/backups/release-<time>-<sha12>          # the folder of the BAD release
   cat "$REL/previous-sha"; cat "$REL/rollback.json"
   ```

   Check before going on:
   - the folder name ends in the bad release's first 12 characters;
   - `previous-sha` is the last good commit;
   - `rollback.json` names `stml-rollback-api`, `-worker` and `-frontend`, all tagged `:<sha12>`.

   The tag carries the **bad** release's sha, but it holds the **previous** (good) images. Don't just take
   the newest folder: a later attempt that failed before stopping the worker also leaves a folder, and its
   `rollback.json` holds the images that are running now. If `rollback.json` is missing, that attempt
   stopped before it tagged anything; use the folder of the release that actually went live.
2. **Check the saved images really are the older version.** Each deploy tags the images that are
   running *at that moment* as `stml-rollback-*:<sha12>`. Deploying the **same** commit again (a re-run,
   or a forced redeploy, even one that failed at the build) re-tags them with the broken images that were
   running by then. Both folders' `rollback.json` then point at the broken version, and every check in
   step 1 still passes. Compare each saved image with what is running:

   ```bash
   for s in api worker frontend; do
     echo "$s saved:   $(docker image inspect --format '{{.Id}}' "stml-rollback-$s:<sha12>")"
     echo "$s running: $(docker inspect --format '{{.Image}}' "stml-$s")"
   done
   ```

   If a saved ID **equals** the running one, going "back" would start the same broken version. **Stop
   here** and take the revert path above (revert pull request, then a new deploy run).

   Only the newest three sets of rollback images are on the server (`ROLLBACK_KEEP`, default 3). After a
   **verified** deploy, `release.sh` removes older sets with a plain `docker rmi`, always keeping the set
   that deploy just saved. A failed or rolled-back deploy removes nothing. To go back further than three
   deploys, take the revert path above. Before this (10 Dec 2026) no set was ever removed: 66 had built up
   and the disk was 95% full.
3. **Make room if the disk is nearly full.** A full disk is the most likely reason the automatic
   rollback failed (22 Nov), and starting containers on a full disk fails. Check first:

   ```bash
   df -h /
   ```

   If it is nearly full, free space only in these two ways:
   - remove the failed attempt's **cut-short** dump, `rm -f "$REL/database.sql"`. This is what
     `rollback()` does itself. Only do it when the deploy log shows the attempt failed at or before the
     dump step; a finished dump from a later failure is kept;
   - clear the build cache: `docker builder prune -f`.

   Never free space by touching the rollback images, `rollback.json`, `previous-sha` or a `release-*`
   folder (see "Never" below).
4. **Put the previous images back.** These are the commands `rollback()` runs:

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.prod.yml stop worker
   git checkout --detach "$(cat "$REL/previous-sha")"
   docker compose -f docker-compose.yml -f docker-compose.prod.yml -f "$REL/rollback.json" \
     up -d --no-build api worker frontend
   docker inspect -f '{{.State.Running}}' stml-worker   # must print true
   ```

   If the last line doesn't print `true`, run `docker start stml-worker` now: the worker runs the exits,
   the scans and the brain. `--no-build` matters: it starts the saved images and builds nothing.
5. **The database stays migrated.** This puts images back, nothing else. There is no downgrade:
   `release.sh` never runs one, and you shouldn't either. The older code runs on the newer schema. If the
   bad release added a migration the older code can't work with, stop and tell the owner; don't improvise
   a downgrade. A migration marked `Rollback: NOT safe, owner approved ...` in its docstring is one of
   those: its line says what breaks and the plan.
6. **Check.** Run the [post-deploy smoke list](#post-deploy-smoke-list). At least checks 2 (paper mode),
   3 (scheduler and worker up), 4 (brain modes), 7 (server disk) and 8 (no jobs needing a look) must
   pass. Check 1 doesn't apply, because no deploy run released this version.
7. **Then the revert, before anyone deploys again.** `main` still holds the bad commit. Until the revert
   above is merged, the next deploy brings it straight back.

**Never, in a rollback:**

- Re-run an old successful deploy run. It deploys that run's own commit and drops everything merged
  since.
- Restore `database.sql`. A rollback is images only; a restore is a separate, planned job (below).
- Prune or remove images or volumes: `docker system prune`, `docker volume prune`,
  `docker image prune -a` or `docker rmi -f`. The same goes for deleting under `/var/lib/docker`, or
  removing a `release-*` folder, its `rollback.json` or its `previous-sha`. The rollback images and
  those files are the way back.
- Remove containers: `docker container prune`, `docker rm` or `docker compose down`. They delete a stopped
  worker container, and with it the last-resort `docker start stml-worker` (the 22 Nov warning).
- Deploy again on a disk that just failed the preflight check, or lower `MIN_FREE_GB` to get past it.
- Force-push `main`, tick "force" for a routine deploy, or change `TRADING_MODE`, `ALLOW_LIVE_TRADING` or
  any risk limit.

## Database backups and restoring

Every deploy that gets as far as stopping the worker saves `pg_dumpall` output to
`/root/backups/release-<time>-<first 12 characters of the sha>/database.sql` on the droplet
(`release.sh` writes it after the build and before the migrations; same server, so it does
not survive losing the droplet). The nightly backup job keeps that dump for only the 5
newest releases; older release folders keep `rollback.json` and `previous-sha` only.

**A plain replay of that file is not a correct restore.** Found in the first restore drill
(2026-10-14): the rows all come back, but `candles` comes back as a plain table instead of a
TimescaleDB hypertable. Restore with Timescale's procedure instead:

1. Create the database and run `create extension timescaledb version '<X>'; select timescaledb_pre_restore();`
   in it, where `<X>` is the TimescaleDB version of the database the dump came from (prod is 2.29.0 as of
   2026-10-14; `select extversion from pg_extension where extname = 'timescaledb'`). A newer Timescale
   fails at step 3 with "catalog version mismatch" (found by the first prod drill, 2026-10-14). The
   `latest-pg17` image tag moves, so a rebuilt server may pull a newer Timescale than the backup's.
2. Replay the dump (`psql -d postgres -f database.sql`). "role / database / extension already exists"
   errors are expected.
3. Run `select timescaledb_post_restore();` in the database.

`infra/deploy/restore-drill.sh` does exactly this in a throwaway container and compares row counts
with the live database (read-only), then removes the container. Run it on the droplet outside market
hours: `bash /root/app/infra/deploy/restore-drill.sh`. It needs free disk space of about twice the
database size. The last result is written to `/root/backups/restore-drill-last.txt`.
