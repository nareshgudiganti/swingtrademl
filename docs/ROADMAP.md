# TradeMind master roadmap (authoritative)

The single roadmap for Claude, Codex and the owner. It replaces the local-only roadmap file used until 9 Dec 2026 (that
file is now history). Kept current by the Claude Feature Manager; the owner merges every PR manually (owner, 23 Dec 2026), deploys and starts Codex audits. This repository is public:
no secrets, addresses, credentials, backup locations or security details go here. Those stay in owner-held notes.

- **Product:** TradeMind, a swing-trading research and paper-trading app (FastAPI + Postgres/TimescaleDB + Redis +
  APScheduler, React/Vite). The Brain (`backend/src/swing_trade_ml/brain/`) makes every decision; the data layer only
  prepares point-in-time data (CLAUDE.md "TradeMind architecture principles").
- **Trading:** paper only. Live trading is the owner's call only and is not on this roadmap's critical path.
- **Sources of truth:** GitHub issues, PRs and project board 2 for task state; this file for milestones and the
  delivery workflow; `CLAUDE.md` and `AGENTS.md` for rules.

## Milestones

| # | Milestone | Exit criterion | State (9 Dec 2026; history, see "Current state" below) |
|---|---|---|---|
| M0 | Application foundation | nightly regression green, single alembic head, router-protection test | mostly done; the nightly fix merged (#803), first green run pending |
| **M1** | **Baseline and stabilization (ACTIVE)** | exit criteria E1–E9 below | 24 Dec: 4 of 9 met (E2 for `c4086efd`, E4, E5, E8); see "M1 exit criteria" |
| M2 | Unified stock intelligence | one `security_id` across Discover, Watchlist, Portfolio and Reports | engineering nearly complete (#390 S1–S6, #476, #798, #802, #815 stale flag and Reports link, #822 current symbol in lists, #818 provenance without a migration merged); not deployed |
| M3 | Central Brain integration | each switch turned on with a dated owner approval and a first stored day | built, partly dark; one "why not" source (#805) and the WHY-integrity daily check (#814) merged; the WHY-check refinement (#821) and weekly drift for every live model (#817) merged |
| M4 | Complete application experience | one implementation per screen; verification issues closed with evidence | screens live; "why no ideas" line (#804), banner reason (#807) and positions batch (#808) merged; blocked-idea wording (#820) merged; the authentication performance fix (#824) merged 10 Dec |
| M5 | Paper simulation and research validation | a written verdict per horizon vs baselines after costs | simulation deployed, forward run off; 5-day verdict expected late Jan 2027 |
| M6 | Research expansion | provider and terms decision before any new data | not started (owner provider decision first) |
| M7 | Product hardening | entitlement matrix, tenant isolation, load and journey tests | capability registry (#335: #800, #789) merged and deployed in `a4536ef3` (14 Dec check); load test (#796), journeys (#794), isolation tests (#795) and the OpenAPI snapshot test (#775) merged |

## Current state (28 Dec 2026 19:42 IST)

- **Production:** `bd3632de`, deployed 27 Dec 2026 ([run 52104773849](https://github.com/nareshgudiganti/swingtrademl/actions/runs/52104773849), 17:25-17:43 IST); running version not read back. The previous production was `5f0f0716` (24 Dec, 23:29 IST).
- **`main`:** `778d8d18`. Merged and **not deployed**: #1225 (stop-loss fix), #1230, #1249, #1250, #1251 and #1258 (speed), #1237 and #1257 (display fixes), #1232, #1236 and #1256 (tests only) and ten package updates (#1239 to #1248). The last green full run is on e0e58812. The 28 Dec nightly run on 39f1e02a failed on four date-dependent tests, fixed in #1256; there is no full run on the current main yet. Deployment is **not ready**: #1233 (TM-100) is in PR #1255, not merged, and #1234 (TM-101) starts after it. The next deploy needs the owner's approval.
- **Regression and recovery:** full regression green on `4f06035f` (run 51589780168) and in the deploy run; restore drill passed 24 Dec (run 51591317397).
- **h05 trial:** recording again since the 24 Dec deploy (31 sessions). 21, 22 and 23 Dec stay missed; nothing was replayed.
- **Data chain:** freeze re-baseline (#1194) and D4 (#1187) are deployed. #464 steps 1 and 3 and the VIX freshness fix are still open.
- **Releases:** V1 gate credit 80.0% (all nine verification rows accepted; R01 not accepted; E7 was signed off for `5f0f0716` and is not re-confirmed for this build; E3 and E6 lack evidence, [V1 tracker](ai/v1-tracker/RELEASE-TRACKER.md)); V2 90.0%; 45 of 58 tasks accepted, 0 accepted and waiting for a deploy, 8 in progress, 0 ready, 3 blocked, 2 folded ([V2 tracker](ai/v2-tracker/RELEASE-TRACKER.md)).

### History: state on 23 Dec 2026, ~19:00 IST

- **Production:** `9bab1049`, deployed by the owner on 23 Dec 2026 ([deploy run 51363551572](https://github.com/nareshgudiganti/swingtrademl/actions/runs/51363551572), 20:33-20:50 IST; audit, full regression in validate, deploy and smoke passed; read from the run record, production not queried). The previous production was `96dfca22` (21 Dec, [run 50826173464](https://github.com/nareshgudiganti/swingtrademl/actions/runs/50826173464)).
- **`main`:** `61f00b9c`. Merged after production and not deployed: #1159 only (a tracker update). No open pull requests were recorded in this refresh.
- **Deploy blocker cleared:** the 22 Dec and 23 Dec 13:46 IST attempts stopped at the dependency audit (lightgbm 4.7.0, pillow 13.0.0). #1157 (owner-approved audit exceptions, merged 23 Dec 20:30 IST) unblocked it, and the audit passed in the 23 Dec 20:33 IST run.
- **h05 trial:** the h05 watch found no record for the 21 and 22 Dec sessions (30 of 36 recorded). Cause not investigated yet; it needs an authorized read of the production h05 report.
- **Nightly regression:** failed 19, 20 and 23 Dec on earlier `main` commits (fixed by #1052, #1128 and #1145). No full regression has run on current `main` yet.
- **Releases:** V1 R01 acceptance pending (65.0%, [V1 tracker](ai/v1-tracker/RELEASE-TRACKER.md)); V2 54.8%, 23 of 58 tasks accepted ([V2 tracker](ai/v2-tracker/RELEASE-TRACKER.md)). Development merges and release acceptance run on separate tracks (owner, 12 Dec 2026).
- **Data-correctness chain waiting on one owner step:** freeze re-baseline (owner-run script; its worktree must first be fast-forwarded to `main`) → D4 (stored replays must not overwrite live snapshots) → #464 step 1 → #464 step 3 → VIX freshness fix. Interim rule: no stored nightly replays on production.

**History: production, 18 Dec 2026:** `63d0eae2` deployed with the owner's approval ([deploy run 50332910216](https://github.com/nareshgudiganti/swingtrademl/actions/runs/50332910216)). It contains every pull request merged up to #1035. #1036, #1037 and #1038 merged after it and are not deployed. Post-deploy checks: [V1 release tracker](ai/v1-tracker/RELEASE-TRACKER.md). The dated sections below are history.

### Milestone completion (9 Dec 2026, evening IST)

"Complete" = implemented, integrated, tested and reachable in the app. Merged but not deployed counts as integrated, not
complete. **Deployed: none since 6 Dec.** Production runs `b6596f2b`; nothing below is deployed unless stated.

| Milestone | Required functionality | Completed | Remaining | Integration | Test evidence | Genuine blockers | Agent |
|---|---|---|---|---|---|---|---|
| M0 Foundation | nightly green; single alembic head; router protection | single head; router-protection tests (#760, #763, #797) | first green nightly on main | #803 merged; nightly triggered 9 Dec | per-PR CI | none | qa-f1 (watch) |
| M1 Stabilization | E1–E9 | E4, E5; engineering for E2/E3/E8 (#766, #783, #801, #790, #782); disk warning also in the daily check (#811); nightly on main (#803) | E1 deploy, E2 regression on the deployed commit, E3 fact sheet, E6 production security check, E7 split prices, E8 off-server copy, E9 docs | merged, not deployed; #809 (row counts for deploy dumps) merged 10 Dec | per-PR CI; restore-drill tests (#801) | **owner:** production preparation, then deploy; E6/E7/E8 decisions or sign-offs | dev-f1-fixes (#809); qa-f1 (E2); Feature Manager (E9) |
| M2 Stock intelligence | one `security_id` in every view; profile; provenance | identity S1–S6, watchlist IDs (#780), portfolio line by ID (#798), views agree (#802), stale flag and Reports link (#815), isolation (#795), positions batch (#808) | #536 migration part (owner decision); the design document is #823 (merged) | merged, not deployed | #795/#798/#802/#815 tests; S4 suite | owner: #390 visual spec, Phase 1b migrations (deferred), #536 migration | dev-openapi |
| M3 Central Brain | switches on with dated approval; one explanation source | modules M01–M15 live in practice mode; M3 verification set (#774); one "why not" source (#805); WHY answers checked against the nightly in the daily check (#814); privacy of the owner's pause reason (#810); score line rule (#812); WHY-check refinement (#821) | switches on; sizing so ideas can pass | #805, #810, #812, #814, #817, #821 merged | per-PR CI (for example #805: 244 backend + 171 frontend tests) | **owner:** POSITION_SIZING_MODE (#776), evidence flag, validated models, WHY-integrity schedule | dev-f1-fixes |
| M4 Experience | one implementation per screen; verification closed | "why no ideas" line (#804), banner reason (#807), alerts UI (#757, #762), positions batch (#808), disk warning (#811), blocked-idea wording (#820) | position state from the stored stop (C4) | #804, #807, #808, #811, #820, #824 merged | per-PR CI; load test before/after (#337, #796) | owner: C4 server-state decision | qa-feedback-loop, sizing-analysis |
| M5 Paper simulation | a verdict per horizon vs baselines after costs | simulation deployed; h05 lane runs; grading fix (#788) | forward paper run; 5D verdict | forward off | h05 daily runs | time (5D verdict ~late Jan 2027); owner: PAPER_FORWARD switch | — (time-gated) |
| M6 Research expansion | provider decision before new data | — | everything | — | — | owner: provider and terms | — |
| M7 Hardening | entitlement matrix, tenant isolation, load and journey tests | journeys (#794), load test (#796), isolation (#795), route guards, OpenAPI snapshot test (#775) | capability registry #800, then #789 (Codex audit) | #800, #789 open | 207 capability tests; 27 admin-tab tests | Codex audit of #800 (owner starts a Codex session) | sizing-analysis, dev-openapi |

### Milestone counts (10 Dec 2026, qa-f1 count)

Counting rule (the only one used in this table): each tracked work item counts once, under its milestone, by GitHub
issue. **Merged** = the issue is closed or Done. A pull request on `main` does not count by itself: many open issues are
already part-merged (for example M3 #805 #810 #812 #814 #817 #821, M4 #804 #807 #808 #811 #820, M2 #815 #818 #822 #828),
so these counts understate merged work. Per-PR state is listed by pull request number below, not here.
**Implemented** = built and tested (its pull request is open or merged); **Verified-prod** = seen working in
production; **Pending** = Total minus Merged; **Blocked** = waiting for an owner decision, the deploy, or time.
Counts are from the qa-f1 count on 10 Dec and were not recomputed after later merges.

| Milestone | Total | Implemented | Merged | Verified-prod | Pending | Blocked |
|---|---|---|---|---|---|---|
| M0 Foundation | 18 | 9 | 1 | 1 | 17 | 12 |
| M1 Stabilization | 23 | 21 | 8 | 5 | 15 | 9 |
| M2 Stock intelligence | 9 | 9 | 4 | 0 | 5 | 4 |
| M3 Central Brain | 9 | 7 | 0 | 0 | 9 | 3 |
| M4 Experience | 26 | 14 | 1 | 0 | 25 | 3 |
| M5 Paper simulation | 25 | 7 | 0 | 0 | 25 | 12 |
| M6 Research expansion | 8 | 0 | 0 | 0 | 8 | 8 |
| M7 Hardening | 40 | 9 | 4 | 0 | 36 | 7 |

### Four layers of "done" (kept separate)

A merged pull request is only the first layer. Nothing below is claimed done on the strength of an earlier layer.

| Layer | What it means | State (10 Dec 2026) |
|---|---|---|
| 1. Software | The code is written, reviewed and merged to `main` | most M0 to M4 engineering is merged; the open pull requests below are implemented but not merged |
| 2. Integrated verification | One full regression passes on the release candidate (main after the current merges) | not run yet; planned once the current features are merged |
| 3. Production readiness | Deployed, with the post-deploy smoke list passing and the owner's production steps done | **none since 6 Dec**; production runs `b6596f2b`; waiting on the owner's production preparation |
| 4. Research validation | A written verdict per horizon against baselines, after costs | no model is validated (`VALIDATED_MODELS_V1` is empty, so the go-live gate reads 0); the 5-day verdict is expected late Jan 2027 |

### Implemented, not merged (open pull requests, 10 Dec 2026, checked against GitHub at 15:00 IST)

**Update 14 Dec 2026 (IST), checked against GitHub and git:** every pull request in this table is now merged and in
the deployed commit `a4536ef3`, except #758 (closed unmerged). The other pull requests named below (#842 to #855)
are merged and deployed too. The table keeps its 10 Dec rows for history, with the state column corrected.

None of these is a draft on GitHub. "Open" means not merged; the last column says what stops it. Merged on 10 Dec and
removed from this list: #830, #847, #839, #832, #827, #840, #836, #824, #817, #818, #828, #829, #826, #809. `main` was
`38ff50ac` at that time.

| PR | What it does | Open, and what stops it |
|---|---|---|
| #800 | capability registry: `require_capability`, `/me/capabilities`, admin endpoints, audit (migration `capreg01` approved) | merged `1d354072`; in the deployed commit `a4536ef3` |
| #789 | admin screen "Who can use what" for #800 | merged `41499faa`; in the deployed commit `a4536ef3` |
| #831 | WHY page says when a live answer was made and what last night said (INT-06) | merged `562dd80d`; in the deployed commit `a4536ef3` |
| #833 | centralization C8: `/brain/why` finds the stock through the identity resolver | merged `f88134ce`; in the deployed commit `a4536ef3` |
| #834 | score lines read the score ledger as the single history per stock (C2) | merged `e740117e`; in the deployed commit `a4536ef3` |
| #835 | test: DEFENSIVE sizing in the paper simulation agrees with the live risk gate | merged `7f6a387b`; in the deployed commit `a4536ef3` |
| #837 | positions: state from the position's own stored stop and target, on the server (C4) | merged `b2bb4c8a`; in the deployed commit `a4536ef3`; owner approved C4 Option 1 on 10 Dec |
| #838 | one market-context record per run: mode, reason and key inputs (#702) | merged `41ccb798`; in the deployed commit `a4536ef3` |
| #841 | forward paper journal: one position, day by day (E-c) | merged `83797a62`; in the deployed commit `a4536ef3` |
| #758 | design note: M3 DEFENSIVE sizing and M2 integration plan | closed unmerged 13 Dec 2026 (superseded by #969, option C) |

Other open pull requests not described above (#842 this note, #843, #844, #845, #846, #848, #849, #850, #851, #852,
#853, #854, #855) are tracked on their own pages and the board.

**Order for the owner when merging:** #833 before #831 (#831's nightly lookup uses #833's resolved stock); #800 before
#789. A pull request with a red check or a conflict is not ready until the check is fixed or `main` is merged in.

### M1 exit criteria

| # | Criterion | Status | Owner of the next step |
|---|---|---|---|
| E1 | Production runs current main | open (28 Dec): production `bd3632de` by its deploy run, not read back; `main` is ahead: #1225 (stop-loss fix), #1230, #1249, #1250, #1251 and #1258 (speed), #1237 and #1257 (display fixes), #1232, #1236 and #1256 (tests only) and ten package updates (#1239 to #1248) | owner: next deploy |
| E2 | One green full regression on the deployed commit | **met for `bd3632de`** (validate jobs of deploy run 52104773849); re-check after the next deploy | QA |
| E3 | Dated production fact sheet (#699) | open | owner confirms the release switches stay off |
| E4 | Model registry matches files (#705) | **met** | — |
| E5 | Market data fresh on a trading day (#246) | **met** | — |
| E6 | Security closed with production evidence (#426, #414) | open | owner: production role check + access-log review |
| E7 | Split prices fixed, or the gap signed off with a dated plan (#464) | **accepted limitation**: owner sign-off 11 Dec 2026 with a dated plan in #464, valid only for release candidate a4536ef3 (a new candidate needs a fresh sign-off; recorded 14 Dec 2026); not a fix, #464 stays open. 23 Dec: no re-sign yet for `63d0eae2`, `96dfca22` or `9bab1049`; 24 Dec: none recorded for `c4086efd`; **26 Dec: confirmed by the owner for `5f0f0716`** (#464); 27 Dec: not re-confirmed yet for the running `bd3632de`; the planned dates for steps 1 to 3 have passed and their status was not re-checked | owner: each remaining #464 step (1 on 16 Dec, 2 on 18 Dec, 3 on 22 Dec with a risk review) needs its own freeze approval |
| E8 | Off-server backup proven, or the gap signed off (#256) | **met 14 Dec 2026** (owner-run, sanitized: Daily backup run 49287324238 `DAILY BACKUP OK (off-server: ok)`; restore drill from the Drive copy `RESTORE DRILL PASSED`, https://github.com/nareshgudiganti/swingtrademl/issues/256#issuecomment-7699238370); restore drill checks row totals (#801) | owner: check the first scheduled backup with the off-server alarm (P4b-morning) |
| E9 | Board matches code; status names the deployed commit (#217) | partly (24 Dec): this file, the V1/V2 trackers and CURRENT-STATE name `c4086efd`; board 2 not reconciled (owner rulings pending on the Not now list, the Groww items and the items in Review) | Feature Manager, owner |

## Roles

- **Owner:** decisions, approvals (migrations, trading-sensitive changes, model activation, deploys, production).
- **Claude Feature Manager:** plans features against this roadmap, assigns the Claude development agents, keeps the
  team on dependency-ready milestone work, records progress here and on board 2. The owner merges every PR manually (owner, 23 Dec 2026).
- **Claude development and QA agents:** implementation with targeted tests; one QA regression per release candidate.
- **Codex:** independent read-only technical auditor for architecture, milestone completion, critical changes, security,
  data integrity and end-to-end verification (owner, 9 Dec 2026). Codex runs when the owner starts a session; it has no
  unattended automation. Codex never edits
  feature code, never deploys and never touches production.

## Delivery workflow (owner, 9 Dec 2026; permanent; merge and review rules updated 23 Dec 2026)

**23 Dec 2026 (owner; full text in CLAUDE.md "Development operating model"), replaces items 1 and 3 where they disagree:** reviews
follow risk. Routine PRs get self-review, CI and one consolidated review round; trading and order paths, risk and sizing, scoring,
data integrity and point-in-time reads, authentication and authorisation, security and privacy, migrations and frozen files always
get a specialist review. The owner merges every PR manually after required CI (`ci-gate`, gitleaks) is green and that review has
no Critical or Major finding open. Agents never merge and never deploy.

The goal is the application and its milestones. PRs, CI and reviews support it.

1. **Merge gate:** required CI green (`ci-gate`, gitleaks) and ONE review with no Critical or Major finding open.
   GitHub enforces it since 27 Dec 2026: `gitleaks` and `ci-gate` are required, every review conversation must be resolved, administrators are included, auto-merge is off.
   PRs open ready for review, never as drafts. The owner-tick check (`owner-gate`) was removed on 10 Dec 2026.
2. **Severity:** Critical = safety, security, data integrity, look-ahead, migration safety. Major = wrong behaviour in
   the PR's own scope or an untested core path. Minor = cosmetic, optional hardening, docs, out-of-scope edge cases:
   recorded as a follow-up and never blocking. Every Critical or Major finding is recorded on the PR as an unresolved
   review conversation, not only in chat; it is resolved only after the fix is re-checked (owner, 27 Dec 2026).
3. **Integration:** a PR merges only after required CI is green (`ci-gate`, gitleaks), one independent review has no Critical or Major finding open, and the owner explicitly approves merging that PR at a stated head SHA (in chat or on the PR). The approval names one session that executes the merge (by default the Integration Manager session); no other session merges it, and a push after the approval needs a new approval. There is no standing authorisation for routine PRs (owner, 14 Dec 2026). A PR that changes a migration, authentication or access control, trading-sensitive code (orders,
   sizing, stops, limits, drawdown, Brain decisions) or data integrity also needs a **Codex audit**: it carries the
   label `codex-integration-queue`, is listed under "Codex audit batch" below, and merges only after Codex reports no
   Critical/Major finding, and then needs the owner's approval like every PR. Branch protection and security gates
   are never bypassed.
4. **One review per PR.** A re-check covers only the fixes for Critical/Major findings.
5. **No stacked PRs.** Each PR branches from `main`. Branches are updated by merging `main` in (no force-push).
6. **Finish features before testing.** Developers run the targeted tests for their own change; the full regression runs
   once per release candidate.
7. **CI, test frameworks and approval mechanics** change only for a demonstrated failure.
8. **Safety stays:** paper only; risk rules, frozen research (`backend/tests/trial_freeze.json`), migration approval and
   secret scanning are never bypassed to merge faster.

## Deferred (visible, not dropped)

Work that is known, parked on purpose and waiting for an owner decision, a freeze approval or a date. Nothing here is
forgotten; each item says what it waits for.

| Item | Waits for |
|---|---|
| C4: position state on the positions screen | **done:** the owner approved Option 1 on 10 Dec 2026 ([#837 comment](https://github.com/nareshgudiganti/swingtrademl/pull/837#issuecomment-7586357497)); merged `b2bb4c8a`, in the deployed commit `a4536ef3` |
| #536 migration part (provenance stored on records) | **owner approval** of a schema change; the design document is #823 and the no-migration part is #818 |
| Stale-bar fix: an outcome can be scored from partial price data (found in #773 / #779); the scoring file is frozen | **fixed on main, not deployed:** #948 by #972 (`28685f01`, 14 Dec 2026) under an owner-approved freeze exception; an idea with missing horizon bars stays ungraded |
| #464 split/bonus-adjusted prices and #770 universe eligibility: wiring them in touches frozen files | **freeze approval**; the helpers are merged but not wired (#756, #784) |
| M5 forward paper run (`PAPER_FORWARD` switch) and the 5-day verdict | owner switch, then time (verdict expected late Jan 2027) |
| M6 research expansion | **owner decision** on a data provider and its terms |
| #390 visual spec and Phase 1b migrations | owner |
| Single-process CPU limit after #824: the threadpool fix removes the blocking in authentication, but the app still runs as one process, and the load test (#796) showed slow answers at 100 synthetic users | a later capacity decision (more processes), after the #824 before/after numbers |
| Deploy of anything merged after `bd3632de` | **not ready** (28 Dec): two P0 defects in selling, #1233 (fix in PR #1255, not merged) and #1234 (approved, starts after it). Then a full run on the release candidate and the owner's explicit approval. Until a deploy, production runs #1210 without its fix #1225 |
| D4, #464 steps 1 and 3, VIX freshness fix (frozen files) | the owner's freeze re-baseline script, then each change's own freeze approval |
| V2-M01-T09 S3 (detect revised NSE rows) | deferred by the owner 23 Dec 2026; branch kept, PR #1140 closed unmerged |
| V2 release boundary rule D1 | settled 26 Dec 2026: V2 may merge after green CI and owner approval; V1 acceptance and deploys are separate |

## Owner decisions log (newest first)

| Date | Decision | Scope |
|---|---|---|
| 1 Jan 2027 | V3-A-10 started: India VIX gets its own data check (completes the decision of 22 Dec 2026) | a rise of more than 20% on the newest day stops new trades that day; a gap in the history alone does not; the range 8 to 100 is checked over the last 21 closes; a fall of more than 40% is remembered over the same 21 closes (stricter than first planned, accepted by the owner the same day); changes to `m01_quality/quality.py` and `module.py` approved, their freeze entry is the owner's own step; no merge or deploy |
| 27 Dec 2026 | V2-M06-T04 approved, then accepted | started before the production screen check of V2-M06-T02, which stays open; the display fixes F1, F3 and F4 approved (#1237); the five Minor findings are not approved |
| 27 Dec 2026 | V2-M02-T06 accepted | on the merged #1232 and its evidence; V2-M06-T04 is to be prepared and needs the owner's approval before it starts |
| 27 Dec 2026 | Merge protection after incident #1216 | `gitleaks` and `ci-gate` are required, every review conversation must be resolved, administrators are included, auto-merge is off; every Critical or Major finding is recorded on GitHub |
| 27 Dec 2026 | Priorities | `main` restored first (#1218); the V2-M06-T02 score message fix (#1219) and the same wording on the stock page (#1220) approved; deploy on hold; V2-M04-T03 may start; V2-M04-T04, V2-M06-T04 and the rest of V2-M02-T06 need the owner's explicit approval; the security review is enough for #1216 (no Codex audit) |
| 24 Dec 2026 | Label lines in a protected file (A1) | three label lines of `brain/pit_replay.py` in #1196, approved 22:32 IST |
| 27 Dec 2026 | V2-M04-T03 and V2-M04-T04 | engineering of V2-M04-T03 accepted with the documented reworded-question limit, production acceptance pending; that gap recorded as improvement task IMP-01; V2-M04-T04 approved to start (owner only, off by default, evidence citations, no trading controls, no question storage), built in #1229 and its engineering accepted the same day, production acceptance pending; next the rest of V2-M02-T06 is put up for approval, then V2-M06-T04; deploy stays on hold |
| 27 Dec 2026 | V2-M00-T05 accepted | DevCenter published by the owner and checked live |
| 27 Dec 2026 | Fixes approved | the seven assistant faults found by V2-M04-T03 (#1224); the V2-M08-T07 time-limit fix (#1225) |
| 27 Dec 2026 | V2 acceptances | engineering of V2-M04-T02 (first stage) and V2-M06-T02 (minor points as follow-ups), production acceptance pending for both; V2-M06-T03 (phone tabs as a follow-up); V2-M04-T05 with D4, D6 and D7 carried forward (D1 and D5 approved as built); accepted-audit conditions closed; the missing review of #1144 (V2-M00-T05) waived |
| 26 Dec 2026 | V2-M08-T04 accepted | load tests #1206 and the lock-up fix #1209 |
| 26 Dec 2026 | V2 acceptances | V2-M05-T02, M05-T03, M05-T05, M08-T03, M08-T09; development approved for V2-M06-T02, M06-T03 and the first assistant stage (V2-M04-T02 to T04); M06-T02 and M04-T02 started |
| 26 Dec 2026 | V2 scope decisions D1, D3, D5, D7 | V2 may merge after green CI and owner approval; #616 is Backlog, blocked until 29 Jan 2027, #322 stays Not now; `devcenter/site/` on `main` is the master copy; board 2 is the official Not now list |
| 26 Dec 2026 | E7 confirmed for `5f0f0716` | the 11 Dec sign-off for #464 applies to the running version; steps 1 to 3 still need their own freeze approval |
| 24 Dec 2026 | V2 acceptances | V2-M01-T03, M01-T09, M02-T02, M02-T03, M02-T04, M02-T05, M03-T02, M03-T04, M06-T06, M07-T02, M07-T03; first assistant stage approved without a provider |
| 24 Dec 2026 | V1 verification rows accepted | TM-012, 013, 015, 016, 018, 020, 026, 029, 033; MS-01 stays open until TM-095 is closed |
| 24 Dec 2026 | Deploy `c4086efd` | the owner ran the production deploy (run 51595122162); migrations scanatt01 and stratsym01 approved |
| 23 Dec 2026 | Development operating model | independent DEV-01/02/03 sessions; risk-based reviews; the owner merges every PR manually; agents never merge or deploy (CLAUDE.md, #1141) |
| 23 Dec 2026 | V2 task decisions | V2-M01-T05 accepted (owner-only scope); V2-M01-T06 continues; V2-M02-T03 C1 approved as a limited dependency override; V2-M02-T04 D1 conditional on V2-M02-T02 E1 merged and accepted; V2-M00-T05 reuses the existing DevCenter site; V2-M01-T09 S3 deferred; Kite vs NSE close tolerance stays 0.1% |
| 22 Dec 2026 | VIX freshness fix approved | relaxes the NO NEW TRADES trigger for implausible VIX values (plausible range 8–100; a fall of more than 40% against the median of the previous 5 closes is treated as suspect); coding after the freeze re-baseline, with review-risk and the owner's freeze approval |
| 21 Dec 2026 | Freeze drift and audits | accepted the recorded drifts of frozen files and the retrospective ratification of #714; accepted 10 V2 audits; interim rule: no stored nightly replays on production until D4; ask before starting any task not approved by name |
| 23 Dec 2026 | Deploy `9bab1049` | the owner ran the production deploy (run 51363551572, 20:33-20:50 IST; smoke passed) |
| 21 Dec 2026 | Deploy `96dfca22` | the owner ran the production deploy (run 50826173464) |
| 18 Dec 2026 | Deploy `63d0eae2` | owner-approved production deploy (run 50332910216) |
| 17 Dec 2026 | V2 scope approved (V2-M00-T04) | decisions D1–D7 recorded in `docs/ai/v2-tracker/tracker.json`; D1, D3, D5 and D7 still open or due for restatement |
| 15 Dec 2026 | V1 scope approved | 33 rows (24 code, 9 verification); decision A for #464, #536, the 15:45 scan history, the post-h05 frozen changes, D18 and R06-T01 criterion 16 (V1 tracker) |
| 12 Dec 2026 | Release acceptance separated from development | R01 acceptance no longer blocks development merges |
| 11 Dec 2026 | Two tracks | a release track (only the release candidate is frozen) and a development track |
| 9 Dec 2026 | **C4 position state (decided 10 Dec 2026: Option 1, #837 merged `b2bb4c8a`, deployed in `a4536ef3`)** | the positions screen follows the plan percentages and ignores the position's stored stop. Option 1: a server-computed state (one answer for both looks; touches the positions endpoint, a new service, the API types, the screen and the OpenAPI snapshot). Option 2: the screen reads the stored stop and target (smaller, but the rule stays in the browser). Sub-questions: what to show when no stop is stored; whether "stop reached" follows a trailing stop; what "near" means. Recommended: Option 1. |
| 9 Dec 2026 | **PENDING owner decision (not approved): stale-bar scoring** | an outcome can be scored from partial price data and then counts toward the go-live gate; the gate reads 0 today because no model is validated. A: leave frozen and document. B: guard outside the frozen file (count only outcomes with enough bars). C: a freeze-approved fix (leave a signal open until enough bars exist), for new outcomes only. Recommended: A now, C approved before the first model is validated. |
| 9 Dec 2026 | **PENDING owner decision (not approved): #536 migration part** | storing provenance on records needs a schema change; nothing is built until approved. |
| 9 Dec 2026 | Owner-gate CI check re-enabled (it had been disabled since 5 Dec) | gated PRs (migrations, infra, auth, orders, limits, model files, frozen files) fail until the owner ticks "Owner approval" |
| 9 Dec 2026 | Approved by name: #809 (infra counts), #800 access-control files (done: #801 and #798, retroactive, both merged) | in addition to the capreg01 migration approval |
| 9 Dec 2026 | **Migration `capreg01` (#335, PR #800) approved** | exactly two new, empty tables: `capability_overrides` (capability_id key; state limited to `'off'` by a database CHECK; reason, updated_by, updated_at) and `plan_capabilities` (plan_key + capability_id key; allowed; reason, updated_by, updated_at). No change to any existing table or data; downgrade drops only these two. Admin overrides can only switch a capability off; protected capabilities ignore them. Ships in the same deploy as its code; a migration rollback must go with a code rollback. |
| 14 Dec 2026 | Merge approval | a PR merges only after required CI is green (`ci-gate`, gitleaks), one independent review has no Critical or Major finding open, and the owner explicitly approves merging that PR at a stated head SHA (in chat or on the PR). The approval names one session that executes the merge (by default the Integration Manager session); no other session merges it, and a push after the approval needs a new approval. There is no standing authorisation for routine PRs (owner, 14 Dec 2026); replaces the 10 Dec standing authorisation |
| 10 Dec 2026 | Roles updated | routine PRs merge by the Integration Manager under the owner's standing authorisation; owner-gated PRs need the owner; the owner starts the Codex audits and deploys |
| 9 Dec 2026 | Codex audits critical PRs in batches | no unattended Codex automation |
| 9 Dec 2026 | Nightly regression runs on `main` (#803, merged) | one line in `nightly.yml` |
| 9 Dec 2026 | #794 browser-journey failure traces stay OFF | public repository; the #350 trace item is waived |
| 7 Dec 2026 | Milestones M0–M7 approved; M1 active | every session works the active milestone first |

## Codex audit batch

23 Dec 2026: no Codex audit has run since the 21 Dec attempt (the Codex sandbox did not start on the development machine); the owner decides whether to fix it, run Codex directly, or rely on Claude specialist reviews. Critical PRs waiting for a Codex audit (read-only). To run: start a Codex session and ask it to "audit the Codex audit
batch in docs/ROADMAP.md", reading each PR's diff, its handoff comment (head SHA, review verdict, exact tests) and
`CLAUDE.md`/`AGENTS.md`. Codex writes findings with file:line, labelled Critical/Major/Minor, as a PR comment or in
`docs/ai/REVIEW.md`.

| PR | Why Codex | State |
|---|---|---|
| #800 | migration `capreg01` + access control (`require_auth`, capability registry); owner approved the migration | merged `1d354072`, in the deployed commit `a4536ef3`; no Codex audit result is linked here |
| #833 | `/brain/why` resolves the stock through identity | merged `f88134ce`, in the deployed commit `a4536ef3`; no Codex audit result is linked here |
| #834 | score history read from the ledger (C2) | merged `e740117e`, in the deployed commit `a4536ef3`; no Codex audit result is linked here |

#789 (admin screen for #800) is not in the audit set; it merges right after #800.

## Verification evidence for Codex

- **Deployed (23 Dec 2026):** production runs `9bab1049` (23 Dec; was `96dfca22`); see "Current state". The rest of this section is history from 9–10 Dec. **History:** production ran `b6596f2b` (6 Dec). Everything merged after that was on `main` only. Production health
  (read-only check, 9 Dec): healthy, paper mode, live trading off, Brain in practice (shadow) mode, data fresh. The
  deploy is waiting on an owner production step.
- **Merged since production (main):** nothing is deployed since 6 Dec. 9 Dec (IST): #775, #794, #796, #798,
  #801–#808, #810–#816, #819–#821 (each with its review and CI on the PR); 10 Dec: #809, #817, #818, #824, #825, #826, #827, #828, #829, #830, #832, #836, #839, #840, #847. 8 Dec evening
  (IST): #792, #793, #795, #797. 8 Dec and earlier since production: #737–#766, #774, #776–#791 (dependency bumps,
  ingest and alert work, #390 intelligence, drills). See each PR's handoff comment for review result, head SHA and
  exact test counts. Also merged since: #822, #823. Open, not merged: see "Implemented, not merged" (each with its blocker).
- **Side feeds lag prices by a day and still pass:** in the 9 Dec production read the latest price day was Tue 8 Dec,
  while the delivery, bulk and block deals, and FII/DII feeds ended on Mon 7 Dec. Their checks read "ok" because a feed
  only counts as stale after 3 trading days. News and fundamentals have no feed at all.
- **Per-PR evidence:** every PR carries a handoff comment (head SHA, review verdict, tests with exact counts, merge
  order). Codex review findings and outcomes: `docs/ai/REVIEW.md` in the main checkout and each PR's comments.
- **Migrations since production:** none merged. `capreg01` (#800) is approved and pending merge.
- **Not yet done:** the full regression on a release candidate (planned once the current features are merged) and the
  deploy (owner).
