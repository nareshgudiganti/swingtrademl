# TradeMind V1 — release tracker (initial baseline, 11 Dec 2026)

**Start here:** [structured tracker](tracker.json) · [architecture and flows](ARCHITECTURE-FLOWS.md) · [progress history](progress-history.json) · [session instructions](EXECUTION.md).

**V1 scope approved by the owner on 15 Dec 2026 (IST); release order stays a proposal.** 33 rows: **24 code rows and 9 verification or acceptance rows (including R08-T01)**. This approval does not authorize a freeze change, deployment, or final release acceptance.

| Decision (owner, 15 Dec) | Choice |
|---|---|
| #464 corporate actions | **A**: V1 ships with the recorded limitation; steps 1–3 continue outside the V1 gate, each behind its own freeze approval (step 3 also a risk review); step 4 after V1. E7 needs a fresh sign-off for the next release candidate. |
| #536 provenance columns | **A**: after V1 (needs a migration). Feature recipes = code + golden tests + the 12 Dec inputs table; no per-input catalogue. |
| Permanent scan history (15:45 legacy scan) | **A**: stays "later"; known V1 limitation. |
| Frozen changes (obv_slope, finished-bar check, #354/#355) | **A**: after the h05 trial, each with its own freeze approval. |
| D18 (`feature_snapshots` overwrite on a same-day rerun) | **A**: known V1 limitation; no freeze exception. |
| R06-T01 criterion 16 (100-portfolio run) | **A**: stays at the four-account sample approved 14 Dec; limits recorded on R06-T01. |

Independent reviews approved 15 Dec, all done: R01-T07 ([verdict](https://github.com/nareshgudiganti/swingtrademl/pull/906#issuecomment-7727427358)), R01-T01 ([verdict](https://github.com/nareshgudiganti/swingtrademl/pull/800#issuecomment-7727923984)), R01-T09 ([verdict](https://github.com/nareshgudiganti/swingtrademl/pull/875#issuecomment-7727924573)) and R01-T11 ([verdict](https://github.com/nareshgudiganti/swingtrademl/pull/924#issuecomment-7727925168)). Each one APPROVE, no Critical or Major findings.

This view is generated from tracker.json; do not maintain independent task statuses here. [docs/ROADMAP.md](../../ROADMAP.md), GitHub issues, PRs and project board 2 remain authoritative. Existing CLAUDE.md and AGENTS.md rules take precedence. No changes to production, model behavior, frozen research, deployment or existing approval rules are authorized by this tracker.

## Snapshot

- 14 application registry entries (6 core, 8 optional); 15 explicit Brain module imports.
- 11 of the selected current-release PRs independently confirmed merged; #758 design-only.
- **12 Dec 2026, owner process change:** R01 acceptance no longer blocks development merges (release gates stay a separate track). 17 PRs squash-merged to `main` 13:03–16:50 IST, each owner-approved after CI and one independent review; none deployed. `main` = `d4c85f88`; production stays `a4536ef3`. Queue of record: [#936 queue comment](https://github.com/nareshgudiganti/swingtrademl/pull/936#issuecomment-7645552247).
- Overall V1: **not yet measurable** (scope approved 15 Dec 2026; no row is accepted yet).
- **15 Dec 2026 (evening):** [#1008](https://github.com/nareshgudiganti/swingtrademl/pull/1008) squash-merged (owner-approved) as `673bdb08`. R04-T01 full verification credited: nightly full regression [run 49536382392](https://github.com/nareshgudiganti/swingtrademl/actions/runs/49536382392), started by hand on main `673bdb08` (contains `e0000520`): backend 11,937 passed, 0 failed; e2e 327 passed; frontend passed. Review minors from #800 (m1, m2) and #875 (m1) recorded as follow-ups under Deferred. Runtime acceptance for R04 is still pending. Gate credit is unchanged (the R04 test gate was already confirmed).
- **15 Dec 2026 (afternoon), V1 review closeout:** independent reviews of R01-T01 ([#800](https://github.com/nareshgudiganti/swingtrademl/pull/800#issuecomment-7727923984), range `d6f607cb..740f3ff9`, squash `1d354072`), R01-T09 ([#875](https://github.com/nareshgudiganti/swingtrademl/pull/875#issuecomment-7727924573), `1d354072..5e1c3f2a`, squash `71fd8ccc`) and R01-T11 ([#924](https://github.com/nareshgudiganti/swingtrademl/pull/924#issuecomment-7727925168), `df42ec10..e4e3464b`, squash `079a2386`): all APPROVE, no Critical or Major findings; 3 Minor follow-ups (#800 m1, m2; #875 m1). Local re-runs on main `c5d2c6ef`: backend 816 passed, 1 skipped; frontend 16 passed, tsc clean. Review gates confirmed (+30): gate credit **65.0%** (1,560 / 24). R04-T01: [run 49378346659](https://github.com/nareshgudiganti/swingtrademl/actions/runs/49378346659) on `86b734cc` passed but is the weekly **dependency-audit** workflow, not the nightly full regression; linked as supporting evidence only, so verification stays pending. Runtime acceptance pending. `main` = `c5d2c6ef`; production stays `a4536ef3`.
- **15 Dec 2026 (morning):** V1 scope approved (see top). R01-T07 review confirmed ([verdict](https://github.com/nareshgudiganti/swingtrademl/pull/906#issuecomment-7727427358)): known PR task gate-credit **63.8%** (1,530 / 24). E8 confirmed with the owner's 14 Dec backup and restore evidence ([#256](https://github.com/nareshgudiganti/swingtrademl/issues/256#issuecomment-7699238370)). E6 stays pending until the exact result and tested build are linked. [#1006](https://github.com/nareshgudiganti/swingtrademl/pull/1006) (`86b734cc`) added to R07-T04. R04-T01: no nightly yet on a main commit containing `e0000520`. `main` = `86b734cc`; production stays `a4536ef3`.
- **R01 deployed. Acceptance pending.** Production reported at `a4536ef3` (was `1712199d`): [deploy run 48808988791](https://github.com/nareshgudiganti/swingtrademl/actions/runs/48808988791), 11 Dec 2026 20:32–20:39 IST, deploy and smoke passed. `main` = `122c8d8d` (fetched 14 Dec 2026 ~23:35 IST, after #997, #1000, #998, #1001, #1002, #1003 and #1004; not deployed). No independent read-back of the running SHA is linked yet (E1 stays reported).
- Known PR task gate-credit: **65.0%** (24 code rows = 1,560 / 24, recomputed from tracker.json; not V1 progress; 63.8% on 15 Dec morning before the R01-T01, T09 and T11 reviews; 63.3% on 14 Dec night before the R01-T07 review; 63.2% earlier on 14 Dec with 22 tasks, 63.1% earlier on 14 Dec with 21 tasks, 63.0% on 14 Dec morning with 20 tasks, 62.4% on 13 Dec evening with 19 tasks, 57.6% earlier on 13 Dec, 45.0% on 12 Dec, 28.7% on 11 Dec). 13 Dec: R07-T03 (#926, `ec815cdb`) and R06-T02 (#934, `a5b0ae58`) merged with confirmed tests and review. R01-T01–T08 and R01-T10 gained confirmed tests (CI runs on each merged head); R01-T02, T03, T04 gained confirmed independent review, and R01-T06, T08, T10 confirmed through owner-requested reviews after merge; R01-T01 and R01-T07 review was reported only until the owner-approved reviews of 15 Dec; R01-T05's review after merge found a Major, fixed in #964 (`10619056`, independently reviewed, merged 13 Dec 17:18 IST), so its review is credited from 14 Dec. 14 Dec night: R07-T04 (#997 `c3e5af2e` owner-merged, M1 fix #1000 `9cfcd7ab`) and R03-T03 (#998 `7a28861d`) added as owner-approved tasks with tests, review and merge confirmed; not deployed. 14 Dec: R02-T04 joins the selected tasks with tests, review and merge confirmed (#971, `e0b78c82`). 14 Dec: R06-T03 (#941, `bef796d1`, #526 R2 drift row) added to the tracker, where it was missing, with artifact, tests, review and merge confirmed. Six tasks gained tests, review and merge (R04-T02, R05-T02–T05, R07-T02) and R01-T09/R01-T11 gained tests; deploy and accept wait for the next release candidate. Missing evidence is not proof of missing implementation.
- **14 Dec 2026:** new task R05-T06 (Brain history view), owner-approved 14 Dec as frontend only, with an exception to start before R04 final acceptance (this task only). [#988](https://github.com/nareshgudiganti/swingtrademl/pull/988) squash-merged 20:54 IST as `771e70bc` from reviewed head `7a8133d7` ([CI run 49319578337](https://github.com/nareshgudiganti/swingtrademl/actions/runs/49319578337); [review](https://github.com/nareshgudiganti/swingtrademl/pull/988#issuecomment-7699921107), [re-check](https://github.com/nareshgudiganti/swingtrademl/pull/988#issuecomment-7703981290)). Its CI was unblocked by [#989](https://github.com/nareshgudiganti/swingtrademl/pull/989) (`88ca887a`, psycopg-binary pin). Not deployed; deploy and accept pending.
- **13 Dec 2026:** verification task R06-T01 map and test confirmed (70%): #284 criteria re-run on `a5b0ae58` ([criteria map](https://github.com/nareshgudiganti/swingtrademl/issues/284#issuecomment-7666999348)). Accept stays with the owner; criterion 16 (#677) and #948 are open. Not counted in the PR-task gate credit above.
- **14 Dec 2026:** R06-T01: #948 fixed by [#972](https://github.com/nareshgudiganti/swingtrademl/pull/972) (`28685f01`, not deployed). Criterion 16 met for the owner-approved sample: Run P and Run R on ₹10K, ₹1L, ₹10L and ₹1Cr at start day 0 on `28685f01`, repeat identical, money checks and isolation passed ([result](https://github.com/nareshgudiganti/swingtrademl/issues/284#issuecomment-7691982855)); 100-portfolio scale and start days 2 and 4 unverified. Accept stays with the owner (production switch check, deploy). Not counted in the PR-task gate credit above.
- **14 Dec 2026:** verification tasks R02-T01, R02-T02, R03-T01, R03-T02 and R04-T01 map and test confirmed (70% each; evidence linked in their rows; R02 inputs from the R02 session, re-run on `3dad3cf6`: 205 passed, 3 xfailed). Engineering for these audits is complete; accept stays with the owner. Not counted in the PR-task gate credit above.
- **13 Dec 2026:** verification task R07-T01 map and test confirmed (70%) from the QA run on `3d95014f` (1,248 passed, 0 failed; [evidence](https://github.com/nareshgudiganti/swingtrademl/issues/256#issuecomment-7665833232)). Accept stays with the owner: E6 production role check, E8 off-server backup and restore, P4b checks. Not counted in the PR-task gate credit above.
- **Next release candidate inventory (14 Dec 2026, night):** 65 PRs on main `12c05c25` since the deployed `a4536ef3`, listed in tracker.json `next_action.next_rc_inventory`. Includes [#969](https://github.com/nareshgudiganti/swingtrademl/pull/969) `e3153517` (M07 DEFENSIVE sizing, option C; sizing change, no task row). No migration and no `trial_freeze.json` change. [#997](https://github.com/nareshgudiganti/swingtrademl/pull/997): ci-gate and backend-tests 1–6 passed ([run 49333735602](https://github.com/nareshgudiganti/swingtrademl/actions/runs/49333735602); shards 1–5 finished after the merge). [#995](https://github.com/nareshgudiganti/swingtrademl/pull/995) merged `e0000520`. [#999](https://github.com/nareshgudiganti/swingtrademl/pull/999) closed unmerged (duplicate of #998). Also merged: #1001 `0550fdfe` (tracker), #1002 `12c05c25` (owner approves every merge, 14 Dec).
- Next: release track — finish R01 verification and owner release safety evidence (E6, E8, P4b, Mon 14 to Tue 15 Dec). Development (14 Dec 18:30 IST) — merged 13–14 Dec, all owner-approved, none deployed: #964 `10619056`, #966 `c9edf844`, #969 `e3153517` (M07 DEFENSIVE option C), #967 `601dc4f0`, #971 `e0b78c82` (R02-T04), #968 `b07ceb88`; #758 closed unmerged (superseded by option C). Also merged 14 Dec: #972 `28685f01` (#948 fix, owner-approved freeze exception and re-pin), #983 `b2f65d49`, #985 `000f611c`, #981 `0ee0635c`, #984 `20aec139`, #986 `3dad3cf6`. Dependabot bumps #973–#979 merged 14 Dec 17:55 IST (`305de8db`…`b36c9302`: pyotp, react-query, psycopg, idna, eslint-plugin, uvicorn, cryptography 50→51); #980 closed unmerged. They ship in the next release candidate. Merged work ships only in one release candidate with separate deployment approval. Do not rebuild merged functionality.

## Proposed release order

| Release | Focus | Dependency proposals | Milestones |
|---|---|---|---|
| R01 | Current release stabilization | — | M1; supporting M0/M2/M3/M4/M7 |
| R02 | Data foundation and stock identity | R01 | M1/M2 |
| R03 | Scanning and ML engineering | R02 | M2/M5 |
| R04 | Central Intelligence and evidence | R02, R03 | M2/M3 |
| R05 | Application experience | R04 | M4/M2 |
| R06 | Research observatory and learning | R04, R05 | M5 |
| R07 | Operational reliability | R01 | M0/M7 |
| R08 | Final V1 engineering acceptance | R02, R03, R04, R05, R06, R07 | M0–M7 |

R07 may proceed independently after R01 where approved; safety required for this release is not deferred. No version tags invented. Scope/order reconciliation is required before using this as an execution plan.

## Task checks

Code gate weights: artifact 20, tests 20, independent review 10, merged 15, deployed 15, accepted 20. `✓` = directly confirmed; `?` = evidence not checked; `○` = pending; `r` = reported (evidence seen but not confirmable; earns no credit). A PR artifact is not proof of complete functionality. Scores below are **documented gate credit**, not estimated effort or model performance.

| Task | Functionality | PR | Artifact | Tests | Review | Merge | Deploy | Accept | Credit |
|---|---|---|---|---|---|---|---|---|---:|
| R01-T01 | Capability registry | [#800](https://github.com/nareshgudiganti/swingtrademl/pull/800) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |
| R01-T02 | Admin capability screen | [#789](https://github.com/nareshgudiganti/swingtrademl/pull/789) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |
| R01-T03 | Stock page capability checks | [#910](https://github.com/nareshgudiganti/swingtrademl/pull/910) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |
| R01-T04 | Data freshness and coverage evidence | [#845](https://github.com/nareshgudiganti/swingtrademl/pull/845) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |
| R01-T05 | Quiet-feed status | [#917](https://github.com/nareshgudiganti/swingtrademl/pull/917), [#964](https://github.com/nareshgudiganti/swingtrademl/pull/964) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |
| R01-T06 | Admin model coverage and freshness view | [#885](https://github.com/nareshgudiganti/swingtrademl/pull/885) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |
| R01-T07 | Member permanent stock lookup | [#906](https://github.com/nareshgudiganti/swingtrademl/pull/906) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |
| R01-T08 | Member candles and score trail | [#911](https://github.com/nareshgudiganti/swingtrademl/pull/911) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |
| R01-T09 | Rollback image retention | [#875](https://github.com/nareshgudiganti/swingtrademl/pull/875) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |
| R01-T10 | Admin history rendering correction | [#930](https://github.com/nareshgudiganti/swingtrademl/pull/930) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |
| R01-T11 | Finished paper report card and export | [#924](https://github.com/nareshgudiganti/swingtrademl/pull/924) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |
| R04-T02 | Brain run evidence and run age | [#927](https://github.com/nareshgudiganti/swingtrademl/pull/927) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |
| R05-T02 | Server-owned score change and stored level display contract | [#933](https://github.com/nareshgudiganti/swingtrademl/pull/933), [#942](https://github.com/nareshgudiganti/swingtrademl/pull/942) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |
| R05-T03 | Reports consume score ledger | [#935](https://github.com/nareshgudiganti/swingtrademl/pull/935) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |
| R05-T04 | Common closed-record metric service | [#928](https://github.com/nareshgudiganti/swingtrademl/pull/928) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |
| R05-T05 | Reports and Portfolio use common metrics | [#929](https://github.com/nareshgudiganti/swingtrademl/pull/929) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |
| R05-T06 | Brain history view: one stock's stored answer for a past day (owner-approved new task, 14 Dec) | [#988](https://github.com/nareshgudiganti/swingtrademl/pull/988) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |
| R07-T02 | Daily pipeline and lane run-health rows | [#925](https://github.com/nareshgudiganti/swingtrademl/pull/925) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |
| R07-T03 | Backup freshness monitoring | [#926](https://github.com/nareshgudiganti/swingtrademl/pull/926) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |
| R06-T02 | Weekly train/serve parity visibility | [#934](https://github.com/nareshgudiganti/swingtrademl/pull/934) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |
| R06-T03 | Weekly training-basis drift row (every active model) | [#941](https://github.com/nareshgudiganti/swingtrademl/pull/941) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |
| R07-T04 | Price download marked failed in Admin → Jobs when no stock downloads (owner-approved new task, 14 Dec; #992) | [#997](https://github.com/nareshgudiganti/swingtrademl/pull/997), [#1000](https://github.com/nareshgudiganti/swingtrademl/pull/1000), [#1006](https://github.com/nareshgudiganti/swingtrademl/pull/1006) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |
| R03-T03 | 15:45 scan summary on Admin → Jobs, scheduled vs retry/recovery/manual (owner-approved new task, 14 Dec) | [#998](https://github.com/nareshgudiganti/swingtrademl/pull/998) | ✓ | ✓ | ✓ | ✓ | ? | ? | 65% |

## Verification and acceptance rows (9, including R08-T01; no new implementation)

| Task | Functionality | Existing issues | Credit |
|---|---|---|---:|
| R02-T01 | Permanent identity continuity across views | [#389](https://github.com/nareshgudiganti/swingtrademl/issues/389), [#390](https://github.com/nareshgudiganti/swingtrademl/issues/390), [#476](https://github.com/nareshgudiganti/swingtrademl/issues/476) | 70% (map ✓, test ✓ [#983](https://github.com/nareshgudiganti/swingtrademl/pull/983) `b2f65d49`; accept pending: #982 fix choice (R02 session), runtime check after deploy) |
| R02-T02 | Data freshness and data-quality integration | [#246](https://github.com/nareshgudiganti/swingtrademl/issues/246), [#259](https://github.com/nareshgudiganti/swingtrademl/issues/259), [#464](https://github.com/nareshgudiganti/swingtrademl/issues/464), [#771](https://github.com/nareshgudiganti/swingtrademl/issues/771) | 70% (map ✓, test ✓ [R02 audit](https://github.com/nareshgudiganti/swingtrademl/pull/981#issuecomment-7688552752), re-run on `3dad3cf6`; accept pending; E7 is a signed-off limitation) |
| R03-T01 | Daily scan lifecycle trace | [#357](https://github.com/nareshgudiganti/swingtrademl/issues/357), [#266](https://github.com/nareshgudiganti/swingtrademl/issues/266) | 70% (map ✓, test ✓ [#986](https://github.com/nareshgudiganti/swingtrademl/pull/986) `3dad3cf6`, [evidence](https://github.com/nareshgudiganti/swingtrademl/issues/357#issuecomment-7698803746); accept pending) |
| R03-T02 | Model and feature inventory and provenance | [#218](https://github.com/nareshgudiganti/swingtrademl/issues/218), [#536](https://github.com/nareshgudiganti/swingtrademl/issues/536), [#705](https://github.com/nareshgudiganti/swingtrademl/issues/705) | 70% (map ✓, test ✓ [evidence](https://github.com/nareshgudiganti/swingtrademl/issues/536#issuecomment-7698198526); accept pending; provenance columns and frozen fixes owner-gated) |
| R04-T01 | Brain and stored evidence integration | [#229](https://github.com/nareshgudiganti/swingtrademl/issues/229), [#242](https://github.com/nareshgudiganti/swingtrademl/issues/242), [#244](https://github.com/nareshgudiganti/swingtrademl/issues/244), [#261](https://github.com/nareshgudiganti/swingtrademl/issues/261), [#390](https://github.com/nareshgudiganti/swingtrademl/issues/390), [#616](https://github.com/nareshgudiganti/swingtrademl/issues/616) | 70% (map ✓, test ✓ [#985](https://github.com/nareshgudiganti/swingtrademl/pull/985) `000f611c`, [trace](https://github.com/nareshgudiganti/swingtrademl/issues/229#issuecomment-7690333559); accept pending R02 and R03; security_id merged [#993](https://github.com/nareshgudiganti/swingtrademl/pull/993) `1274986a`, main CI fix [#995](https://github.com/nareshgudiganti/swingtrademl/pull/995) merged `e0000520`; full verification pending the first passing nightly on main at or after `e0000520`; none yet as of 15 Dec 13:30 IST, latest nightly on `0ee0635c`; [run 49378346659](https://github.com/nareshgudiganti/swingtrademl/actions/runs/49378346659) on `86b734cc` is the dependency-audit workflow, supporting only; runtime acceptance pending) |
| R05-T01 | Required application screen acceptance | [#227](https://github.com/nareshgudiganti/swingtrademl/issues/227), [#248](https://github.com/nareshgudiganti/swingtrademl/issues/248), [#251](https://github.com/nareshgudiganti/swingtrademl/issues/251), [#252](https://github.com/nareshgudiganti/swingtrademl/issues/252), [#255](https://github.com/nareshgudiganti/swingtrademl/issues/255), [#258](https://github.com/nareshgudiganti/swingtrademl/issues/258), [#259](https://github.com/nareshgudiganti/swingtrademl/issues/259) | 70% (map ✓, test ✓, accept pending; phone real-size coverage gap found [13 Dec](https://github.com/nareshgudiganti/swingtrademl/issues/227#issuecomment-7667005533) and closed by [#970](https://github.com/nareshgudiganti/swingtrademl/pull/970) `6052280a` after the hold lift (13 Dec); not deployed) |
| R06-T01 | Isolated research observatory and learning acceptance | [#230](https://github.com/nareshgudiganti/swingtrademl/issues/230), [#284](https://github.com/nareshgudiganti/swingtrademl/issues/284), [#773](https://github.com/nareshgudiganti/swingtrademl/issues/773) | 70% (map ✓, test ✓, re-run on `b07ceb88` [14 Dec](https://github.com/nareshgudiganti/swingtrademl/issues/284#issuecomment-7688580509); criterion 16 met for the owner-approved sample (₹10K/₹1L/₹10L/₹1Cr at start day 0, both runs, `28685f01`, [14 Dec](https://github.com/nareshgudiganti/swingtrademl/issues/284#issuecomment-7691982855); 100-portfolio scale and start days 2 and 4 unverified); **owner 15 Dec: criterion 16 stays at this four-account sample.** Limits: four balances only (other 7 not run), start day 0 only, no 100-portfolio run, one 26-session window (5 Aug–9 Sep 2026), 49 stocks, one model (`swing_classifier` v2), unverified scores, local throwaway clone (not production), diagnostics only, ₹10K refuses every buy; accept pending: production switch check, deploy; #948 fixed in [#972](https://github.com/nareshgudiganti/swingtrademl/pull/972) `28685f01`, not deployed) |
| R07-T01 | Operational safeguards and integration acceptance | [#256](https://github.com/nareshgudiganti/swingtrademl/issues/256), [#414](https://github.com/nareshgudiganti/swingtrademl/issues/414), [#426](https://github.com/nareshgudiganti/swingtrademl/issues/426), [#768](https://github.com/nareshgudiganti/swingtrademl/issues/768), [#769](https://github.com/nareshgudiganti/swingtrademl/issues/769) | 70% (map ✓, test ✓ on `3d95014f`, [QA run](https://github.com/nareshgudiganti/swingtrademl/issues/256#issuecomment-7665833232); accept pending: E6, P4b; E8 confirmed 15 Dec from the [owner's evidence](https://github.com/nareshgudiganti/swingtrademl/issues/256#issuecomment-7699238370)) |
| R08-T01 | Final approved V1 engineering acceptance | [#217](https://github.com/nareshgudiganti/swingtrademl/issues/217) | 0% (evidence not mapped; scope approved 15 Dec; maps last and lists the decision-A items as known limitations) |

## Code row listed separately (one of the 24 code rows)

| Task | Functionality | Issue | Credit |
|---|---|---|---:|
| R02-T04 | Link a rename that arrives with a new Kite token (owner-approved 13 Dec; code profile; hold lifted 13 Dec) | [#960](https://github.com/nareshgudiganti/swingtrademl/issues/960), [#971](https://github.com/nareshgudiganti/swingtrademl/pull/971) | 65% (artifact ✓, tests ✓, review ✓, merge ✓ `e0b78c82` 13 Dec 20:17 IST; deploy ?, accept ?) |

## R01 release gates

- [ ] **E1 — Exact RC deployed** (reported): [Deploy run 48808988791](https://github.com/nareshgudiganti/swingtrademl/actions/runs/48808988791) passed for `a4536ef3` (deploy and smoke green; the release script stops unless the server checkout equals the release SHA). To confirm: link a sanitized read-back of the running SHA.
- [ ] **E2 — Full regression and 10-flow acceptance** (reported): Regression linked: [CI run 48764122876](https://github.com/nareshgudiganti/swingtrademl/actions/runs/48764122876) on `a4536ef3`, 11,705 passed, 0 failed. Reported from the local QA record (not yet on GitHub): frontend vitest 1,982/0, browser suite 292/0, 10-flow walk all PASS at 375 and 1280 px (walked twice, no Critical or Major). To confirm: post and link a sanitized 10-flow summary.
- [ ] **E3 — Production fact sheet and switches** (unknown): Dated #699 evidence and owner confirmation.
- [ ] **E4 — Model registry matches artifacts** (reported): Roadmap and 11 Dec board reported met; attach dated authorized evidence.
- [ ] **E5 — Market data fresh** (reported): Roadmap and 11 Dec board reported met; attach dated authorized evidence.
- [ ] **E6 — Production role/security check** (pending): Owner-run sanitized result; no public access-log details. Stays pending until the exact result lines (`Summary: 88 pass, 0 fail`, `RESULT: PASS.`) and the build they were tested against are both linked on #426 (owner, 15 Dec). No owner evidence on GitHub as of 15 Dec 07:37 IST.
- [x] **E7 — Corporate-action gap decision** (confirmed): Owner decision dated 11 Dec 2026 for RC `a4536ef3` only, accepting the unadjusted split/bonus price limitation with a dated fix plan ([#464 comment](https://github.com/nareshgudiganti/swingtrademl/issues/464#issuecomment-7621349439)). Fix pending; #464 stays open. Steps 1–3 need separate owner freeze approval (step 3 also a risk review). Re-sign if the RC SHA changes.
- [x] **E8 — Off-server backup plus recovery** (confirmed 15 Dec): owner-run, sanitized, 14 Dec ([#256](https://github.com/nareshgudiganti/swingtrademl/issues/256#issuecomment-7699238370)). Backup: [Daily backup run 49287324238](https://github.com/nareshgudiganti/swingtrademl/actions/runs/49287324238) logs `DAILY BACKUP OK (off-server: ok)`. Restore: the Drive copy restored by `restore-drill.sh` into a throwaway container, 11/11 key tables equal, `RESTORE DRILL PASSED`. The off-server alarm is on; its first scheduled night (14 Dec 23:00 IST) is checked under P4b-morning.
- [ ] **E9 — Deployed state and board reconcile** (unknown): Update canonical roadmap/board after deployment.

## R01 post-deployment checks (packet P4b)

- [ ] **Evening checks** (pending): nightly brain run, daily check, job health, Daily check watch. Due Monday 14 Dec after 17:20 IST (11 Dec evening jobs ran before the deploy; 12–13 Dec are not trading days).
- [ ] **Morning checks** (pending): Daily backup, backup freshness, digest all-clear, alerts. A manual Daily backup ran after the deploy (14 Dec, E8); the first scheduled run with the off-server alarm is still to be checked.
- [ ] **Morning Kite auto-login** (unverified): no evidence yet that an auto-login succeeded after the deploy restart.

## Continue development

**R01 deployed. Acceptance pending (release track). Development merges proceed separately (owner, 12 Dec 2026).**

- Merged 12 Dec, not deployed: #925, #927, #928, #929, #933, #935, #937, #939, #940, #942, #943, #944, #945 (plus #946, #947, #949, #950).
- No open PRs (15 Dec 07:37 IST). #926, #934 and #941 merged; #758 closed unmerged (superseded by #969 option C).
- Each merge needs CI, one independent review and the owner's explicit approval of that PR.
- Not authorized: deploying, or marking R01 accepted. Production stays `a4536ef3` until one release candidate gets separate deployment approval.

## Deferred / decisions (owner V1 scope approval, 15 Dec 2026)

- #464 steps 1–4 (#770 frozen wiring): outside the V1 gate (A); each step keeps its own freeze approval; E7 re-signed per release candidate.
- #536 provenance columns: after V1 (A); needs a migration approval.
- Permanent scan history (15:45 legacy scan): stays "later" (A); known V1 limitation.
- obv_slope skew, finished-bar check, #354/#355: after the h05 trial (A), each with its own freeze approval.
- D18 (`feature_snapshots` overwrite on a same-day rerun): known V1 limitation (A); no freeze exception.
- R06-T01 criterion 16 at 100-portfolio scale, start days 2 and 4, other 7 balances: after V1 (A).
- D7/D13/D8; forward observation; model activation: research and policy decisions stay separate; no activation, real execution or freeze change.
- M5 predictive validation / 5D future verdict: time-gated research, reported separately in R08-T01.
- M6 news/fundamentals/macro: excluded from engineering V1.
- Groww totals, Finance, Mutual Funds, SaaS/billing and broker expansion: parked or out of V1; no new integrations or financial execution.

See [execution instructions](EXECUTION.md) for the short continuation prompt. Refresh evidence before each task; only approved scope and eligible work may proceed.
