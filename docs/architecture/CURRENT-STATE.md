> The authoritative milestone status, delivery workflow and owner decisions are in [`docs/ROADMAP.md`](../ROADMAP.md);
> task state is on GitHub (issues, PRs, board 2). Where they disagree, the roadmap and GitHub win.

# Current state: 2026-12-28 (19:42 IST)

- **Production:** `bd3632de` ([run 52104773849](https://github.com/nareshgudiganti/swingtrademl/actions/runs/52104773849), 27 Dec 17:25-17:43 IST; running version not read back). Paper mode, live trading off as last read on 24 Dec.
- **Merged, not deployed:** #1225 (stop-loss fix), #1230, #1249, #1250, #1251 and #1258 (speed), #1237 and #1257 (display fixes), #1232, #1236 and #1256 (tests only) and ten package updates (#1239 to #1248) (`main` 778d8d18). The last green full run is on e0e58812. The 28 Dec nightly run on 39f1e02a failed on four date-dependent tests, fixed in #1256; there is no full run on the current main yet. Deployment is **not ready**: #1233 (TM-100) is in PR #1255, not merged, and #1234 (TM-101) starts after it.
- **V1:** all 24 code rows deployed; all nine verification rows accepted; R01 not accepted. E7 was signed off for `5f0f0716` and is not re-confirmed for this build; E3 (#699) and E6 (#426) wait for the owner's production checks.
- **V2:** 90.0%; 45 of 58 tasks accepted, 0 accepted and waiting for a deploy, 8 in progress, 0 ready, 3 blocked, 2 folded. V2-M04-T02, V2-M04-T03, V2-M04-T04 and V2-M06-T02 are deployed and wait for the owner's production acceptance. #1210 (V2-M08-T07) is live without its fix #1225.
- **Fixed since 23 Dec:** the h05 trial records again (31 sessions; 21 to 23 Dec stay missed); a replay no longer overwrites live saved inputs (#1187, deployed); full regression and restore drill passed.
- **Still open:** split and bonus prices are not adjusted (#464, accepted limitation for this build); VIX freshness fix; obv_slope train/serve mismatch.

# History: state on 2026-12-23 (~19:00 IST)

## Deployed and merged

- **Production:** `9bab1049`, deployed by the owner on 23 Dec 2026 ([run 51363551572](https://github.com/nareshgudiganti/swingtrademl/actions/runs/51363551572), 20:33-20:50 IST; audit, validate, deploy and smoke passed; from the run record, production not queried). Previous production `96dfca22` (21 Dec). Paper only; Brain in practice (shadow) stage; live trading and real-holdings orders off by code default (production values not re-read for this refresh).
- **`main`:** `61f00b9c`. Only #1159 (a tracker update) is merged and not deployed.
- **Deploy blocker cleared:** the 22 Dec and 23 Dec 13:46 IST attempts stopped at the dependency audit (lightgbm 4.7.0, pillow 13.0.0); #1157 (owner-approved audit exceptions, merged 23 Dec 20:30 IST) unblocked it and the 20:33 IST run deployed.
- **Merges:** the owner merges every PR manually (CLAUDE.md "Development operating model", 23 Dec 2026). A merge never deploys.

## Releases

- **V1:** all 24 code rows merged and deployed; none of the 33 rows accepted yet (65.0%). R01 acceptance waits on owner checks: running-SHA read-back (E1), ten-flow walk (E2), production role check (E6), #464 re-sign for the running build (E7), test logins, P4b checks. See [V1 tracker](../ai/v1-tracker/RELEASE-TRACKER.md).
- **V2:** 54.8%; 23 of 58 tasks accepted, 14 in progress, 19 blocked, 2 folded. V2-M01-T06 is accepted and deployed (23 Dec); V2-M02-T02 slice E1 and V2-M02-T03 slice C1 are accepted and deployed; V2-M00-T05 (#1144, DevCenter) waits for its own deploy and acceptance. See [V2 tracker](../ai/v2-tracker/RELEASE-TRACKER.md).
- **M1 stabilization:** 4 of 9 exit criteria met (E2 for `9bab1049`, E4, E5, E8); see `docs/ROADMAP.md`.

## Known issues (23 Dec 2026)

- **h05 trial missed two sessions:** no record for 21 and 22 Dec (30 of 36 recorded). Cause unknown; needs an authorized read of the production h05 report.
- **Nightly regression** failed 19, 20 and 23 Dec on earlier `main` commits (fixed by #1052, #1128, #1145); no full run yet on current `main`.
- **Stored nightly replays overwrite live feature snapshots** (frozen `brain/service.py`; V2-M01-T04 D4). Interim rule: never run stored nightly replays on production. The fix waits for the freeze re-baseline (owner-run script), followed by #464 steps 1 and 3 (split prices) and the VIX freshness fix.
- **Split and bonus prices** are not adjusted (#464); accepted only as a limitation for release `a4536ef3`, so the running build needs a new owner sign-off.
- **Earlier known issues** below (obv_slope train/serve mismatch, M06 below break-even, gap #3) still apply.

---

# History: state on 2026-11-21

Refreshed 2026-11-21 from `origin/main` `40bf4b0` (merge of PR #384, dated 2026-11-20); the previous version was written
at `9deb26a` (2026-11-10). The authoritative project status is `docs/brain/PROJECT_COMPLETION_MATRIX.md`; its latest
status update is dated 2026-11-10, so the matrix has **not** been updated for the changes listed under "Since 2026-11-10"
below. This file is a short summary that points at the matrix; if the two disagree, the matrix wins. Anything not
confirmed from a document or git history is marked **unverified**. Nothing here was checked on production
(**not verified on production**).

## What is on `main` and deployed

- **Production** runs from `main` on the DigitalOcean droplet (swingtrademl.com). Merging to `main` does not deploy: the owner starts
  Deploy to production by hand (since 2026-11-22). It releases only if the tests pass and refuses weekdays 09:00-16:30 IST unless
  forced (see `docs/DEPLOY.md` and `docs/OPERATIONS-AND-LAUNCH.md`).
  Rollback tag `v1` = `64fcb05` is a frozen reference only.
- **Paper only.** Matrix, read-only prod checks 2026-11-07 and owner check on the droplet 2026-11-09: `TRADING_MODE=paper`,
  `ALLOW_LIVE_TRADING=false`, `ALLOW_REAL_HOLDINGS_ORDERS=false`, `BRAIN_ENABLED=true`; `TESTING_NO_LIMITS` and
  `LANE_SHADOW_ENABLED` unset (code defaults are off). The model registry was not checked by that step.
- **Brain** modules M00-M18 are live in practice (shadow) stage since 2026-10-04: it records ideas and their outcomes and
  places no orders. Stage is `shadow` (matrix, 2026-11-07 read-only check).
- **November release merged and deployed** (PR #151 and the smaller PRs): Phase B finish tool and protocol, Amendment 3
  tooling, 15D lab runner guard, SX5 preparation (no training), December runbook, activation-readiness audit, protocol
  wording fixes. Deploys of `c4a79ba` and `47350a9` succeeded (matrix 2026-11-09).
- **After that, on `main` up to `9deb26a`:** matrix status updates (#173, #174), off-machine model backup and restore
  verifier (code merged; the model copy stays OFF until the owner creates `/root/.backup-models-enabled`, see
  `docs/BACKUP-OFFSITE.md`), Dependabot holding back frontend major bumps, h05 watch workflow (daily Telegram check of the
  5-day report), daily-check watch with a simulate input, the December readiness check
  (`docs/brain/DECEMBER-READINESS-CHECK.md`), a tv27 proposal marked NOT FOR MERGE, and small frontend dependency bumps.
  Whether each of these has finished deploying to the droplet is **unverified** (check Actions, "Deploy to production").
- **Since 2026-11-10** (from `git log 9deb26a..40bf4b0` and file checks; whether each one has deployed to the droplet is
  **not verified on production**):
  - Customer account work, all behind owner switches: release-switch registry, verified-email sign-in and password rules,
    email service and one-time tokens, sandbox billing code (Razorpay and a fake provider, migration `billing01`),
    Free/Pro plan table, account deletion with a grace period, admin two-step sign-in, scoped read-only service keys,
    invite-only sign-up, and an isolated staging environment (`docs/STAGING-SETUP.md`).
  - Screens: Open positions (with progress bars), Idea reports, Groww Tracker (sortable, side panel, Sold records,
    real model score), one word per stock everywhere, New look is the only look unless switched back on.
  - Safety fixes: brain approvals get an entry lock and manual `POST /orders` was removed (`4961507`), Google sign-in is
    bound to the starting browser (#373), private position counts are protected in status replies (#374), score evidence
    is tied to the model that made the score (#377), model files are published atomically (#383), replay import cycle fixed
    (#359), daily backup tolerates no release folder (#362), safe test environment and a migration check in CI (`1ca0aa3`).
  - Owner decision recorded in git: the blind trial's results were unsealed on 2026-11-11 (`41c1efa`), so "sealed"
    wording elsewhere in this file describes the earlier state.
  - Read-only ops digest endpoint (`GET /api/v1/ops/digest`) merged (`57adb81`); AI roles and review loop in `AGENTS.md`.
- **Also on `main`** (matrix P3 list): Open positions screen, Stock Compare, Company tab, manual real-holdings orders
  (switch off), Plans manager (owner switch off), New-look switch, tv22 reserved slot, 20% stressed cap, explanation layer,
  Observatory, Groww Tracker with edit, beginner features.

## Trial seal and freeze

- Frozen files (list in `backend/tests/trial_freeze.json`) change only through `scripts/approve_trial_change.py`. The
  blind-trial results were unsealed on 2026-11-11 (`41c1efa`); the sentence below predates that. Reports keep the
  brain slot out of the "Bot results" while sealed (`pr/brain-seal-weekly-report`; its merge status is **unverified**).
- Development freeze: feature development ends 2026-11-30 (matrix objective), testing-first after. Held until after the
  freeze: Telegram SELL-log changes, the m09 speed fix, 10D, unapproved lanes, worktree cleanup.

## Experiments and signatures

| Item | State on 2026-11-10 (source: matrix; not re-checked 2026-11-21) |
|---|---|
| Phase B protocol | **Signed 2026-11-09** (merge `fee8d98`, PR #172); annotated tag `phase-b-completion-v1` points at it. Gates G1-G14 passed on branch `phase-b-run`. |
| Phase B runs B1, B2, B3 | **Expired unrun (2026-12-04 IST).** 0 of 3 candidates ran; the deadline (`PHASE_B_DEADLINE`, 23:59:59 IST) was not met. See the 2026-12-04 row in `docs/brain/EXPOSURE-LEDGER.md`. |
| Amendment 3 (`sl-protocol-v1.1`, ranking only) | **Not signed; lapsed.** Its 2026-12-05 date passed with the Phase B expiry. A future 15D lab needs a new amendment the owner approves. |
| SX5 sector challenger protocol | **Unsigned**, due by 2026-11-30. Built and tested on synthetic data only, never trained; training needs a separate written owner authorisation and cannot start before 2026-12-04. |
| 5D (h05 lane, models 2, 16, 17) | Run 1 **in progress** (2 Nov to 28 Jan 2027); INCONCLUSIVE until about 40 matured days. Runs 2 and 3 are started by hand after 2027-01-28. |
| 10D | **Failed** (td-protocol-v1, about -0.34% per trade) and **deferred**; no v2, no retrain, no 10D slot without a new hypothesis and an owner-approved protocol. The owner decision is recorded in the 2026-12-04 row of `docs/brain/EXPOSURE-LEDGER.md`. |
| 15D selection lab (S0/S1/S2, S0M/S1M/S2M) | **Not started.** The Phase B record it needed never existed, so the start guard still refuses and was not bypassed. Any future 15D lab needs a separately approved amendment. Tooling stays built; shadow lanes off. Tickets #224 and #225 are parked by the owner. See the 2026-12-04 row in `docs/brain/EXPOSURE-LEDGER.md`. |
| Activation guard (design steps 4-7) | Not approved, nothing built. Passing tests never authorises activation. |
| HINDUNILVR / BAJAJELEC | Excluded from Phase B (owner decision 2026-11-07, final). |

## Release controls (all off, per code defaults)

`ALLOW_SIGNUP`, `ALLOW_REAL_HOLDINGS_ORDERS`, `ALLOW_LIVE_TRADING`, `ALLOW_CUSTOMER_SCREENS` and `ALLOW_MODEL_PROMOTION`
default to false in `core/config.py` (verified at `40bf4b0`; the last two now exist, registry in
`core/release_switches.py`). Plans manager is an owner switch (off by default). The New look is on for everyone and the Classic look is hidden (`CLASSIC_LOOK_IN_CODE=false` in `frontend/src/trademind/look.ts`; owner, 2026-11-11). Billing code exists for a
sandbox only (`docs/BILLING-SANDBOX.md`); no real payments. Values on the droplet are **not verified on production**.
See `docs/OPERATIONS-AND-LAUNCH.md`.

## Known issues (still true, verified against matrix unless noted)

- **`obv_slope` train/serve mismatch** for 5D models 2/16/17 (prod serves it differently from training since 2026-10-05).
  Inside the sealed trial, NOT fixed; decision after the trial. Note: the older entry in this file that said an `obv_slope`
  train/serve fix shipped in `fcaef35` conflicts with the matrix; the matrix is the later source.
- **Seal-leak test fix `783c3dd`** is now on `main` (verified: it is an ancestor of `40bf4b0`).
- **`/brain/learning` page can time out** (m09 speed fix is blocked by the trial freeze; trading and evidence unaffected).
- **Telegram SELL alert log** not merged (on hold; touches order path).
- **Off-site (Google Drive) database backup not set up**, droplet disk filling, Telegram token a single point of failure,
  GitHub may switch off scheduled workflows after 60 days without commits, restore drill not re-run since its fix: all from
  `docs/brain/DECEMBER-READINESS-CHECK.md` (2026-11-10; the 60-day date is its own calculation and unverified).
- **M06 meta-model** below break-even; ideas often WAIT (expected). **Gap #3** adjusted price layer deferred (split-check
  clean 2026-10-05; not re-verified since). Service 1 gap list: `docs/architecture/architecture-gaps.md`.
- **Removed as no longer current:** the 2026-10-09 "brain recorded no ideas" bug. Its fix (`blocked_by_risk_limit`) is in
  `strategies/brain.py` and `brain_golive/compare.py` on `main`, but whether it behaves correctly on prod today is
  **unverified**; the matrix does not list it as open.

## Next exact tasks (owner; from the matrix)

1. ~~Run B1, B2, B3 by 2026-12-04.~~ Expired unrun on 2026-12-04 (see the ledger). Nothing to run now.
2. ~~Decide and sign Amendment 3 (`sl-protocol-v1.1`) before 2026-12-05.~~ Not signed: no signed marker file and no tag exist, and its date passed with the Phase B expiry. Any future 15D lab needs a new amendment the owner approves (see the 2026-12-04 row in `docs/brain/EXPOSURE-LEDGER.md`, PR #656).
3. Sign the SX5 protocol by 2026-11-30 (training separately authorised, 2026-12-04 or later).
4. Set up the off-site backup (`docs/BACKUP-OFFSITE.md`).
5. Daily and weekly checks: `docs/OPERATIONS-AND-LAUNCH.md`.

## Doc pointers

- Doc map and precedence rule: `docs/README.md`; archived old docs: `docs/archive/README.md`
- Matrix (authoritative): `docs/brain/PROJECT_COMPLETION_MATRIX.md`; December: `docs/brain/DECEMBER-RUNBOOK.md`,
  `docs/brain/DECEMBER-READINESS-CHECK.md`
- Operations and launch: `docs/OPERATIONS-AND-LAUNCH.md`
- Solution vision: `docs/architecture/TRADEMIND-SOLUTION-OVERVIEW.md`; gaps: `docs/architecture/architecture-gaps.md`
- Roadmap: `docs/brain/ROADMAP.md` (old `ROADMAP_TRACKER.md` is archived in `docs/archive/`); testing: `docs/brain/TESTING.md`
