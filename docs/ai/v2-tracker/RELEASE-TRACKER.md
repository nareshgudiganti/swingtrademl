# TradeMind V2 — Release and architecture tracker

**16 Dec 2026 | Expanded proposed scope | Existing 10 milestones | No new version**

V1 release candidate remains `bb62bb55`; V1 acceptance is a separate track. The [machine-readable tracker](tracker.json) is the source of this inventory. [Architecture](APPLICATION-ARCHITECTURE.md) and [DevCenter preview](devcenter-preview.html) accompany it. The authoritative roadmap and repository governance remain unchanged until approved updates.

## Status

| Measure | Value |
|---|---:|
| Candidate tasks | 58 |
| Existing milestones | 10 |
| Ready read-only audits | 0 |
| Ready (approved, dependencies met) | 0 |
| In progress (work merged or under way, or waiting for owner acceptance) | 8 |
| Dependency-blocked candidates | 3 |
| Of those, dependencies met, not started | 0 |
| Folded into other work (D4) | 2 (V2-M03-T05, V2-M08-T06) |
| Accepted, held until deploy | 0 |
| Confirmed completed V2 tasks | 45 |
| Overall percentage | 90.0% (27 Dec 2026 20:11 IST; confirmed gates only, folded tasks excluded, deploy credit only for production bd3632de or tests-only PRs) |

### 28 Dec 2026 19:42 IST: TM-102 fixed, speed work merged (main 778d8d18)

- **TM-102 (#1252) fixed** in #1257 (display only; the owner approved it), not deployed, so production still shows the old wording.
- **V2-M05-T04:** PERF-02 (#1249), PERF-03 step 1 (#1251), PERF-04 (#1258) and PERF-06 (#1250) merged, after PERF-05 (#1230). As reported by its
  session: the evidence pack limit is now 15 s (owner, 28 Dec) and PERF-03 step 2 is deferred. PERF-07 and PERF-08 are not approved; the task stays open until PERF-08 passes.
- **TM-100 (#1233):** PR #1255 open, not merged. As reported on the PR, its findings are fixed and the final Codex check has none; required checks were still running.
- **TM-101 (#1234):** approved, starts after #1255 is merged. **Deployment stays not ready.**
- **Tests:** The last green full run is on e0e58812. The 28 Dec nightly run on 39f1e02a failed on four date-dependent tests, fixed in #1256; there is no full run on the current main yet.
- **Merged, not deployed** (production `bd3632de`): #1225 (stop-loss fix), #1230, #1249, #1250, #1251 and #1258 (speed), #1237 and #1257 (display fixes), #1232, #1236 and #1256 (tests only) and ten package updates (#1239 to #1248).

Progress unchanged at 90.0%.

### 27 Dec 2026 22:09 IST: TM-102 recorded, #1237 merged

- **TM-102 (#1252), Minor (P3), fix not approved:** on the Research history tab of V2-M06-T02, the checks can say no 5-day score is on file while the
  list on the same tab shows an older one. Wording only; it does not block acceptance. Severity, cause and acceptance criteria are on the issue.
- **#1237 merged** (82fe5800), not deployed: the display fixes F1, F3 and F4 of V2-M06-T04.
- **TM-101 (#1234):** the owner approved the fix; it starts after the TM-100 (#1233) PR is merged. Deployment stays not ready.
- **V2-M06-T02:** the owner is doing the production screen check; still pending.

Progress unchanged at 90.0%.

### 27 Dec 2026 20:11 IST: V2-M06-T04 accepted, deployment not ready (main 8f18c752)

- **V2-M06-T04 (TM-074) accepted** by the owner. #1236: the main screens show the server's figures; 8 findings, 3 of them Major. The fix of the three
  (F1, F3, F4, display only) is #1237: open with green checks, not merged. The five Minor findings are follow-ups, not approved.
- **Tests on main:** The [full run](https://github.com/nareshgudiganti/swingtrademl/actions/runs/52108744798) passed on e0e58812.
- **Deployment is not ready: the Codex audit of #1225 found two P0 defects in selling, #1233 (fix in progress) and #1234.** Production stays `bd3632de`, which runs #1210 without its fix #1225: a job running during a worker stop can keep stop-loss checks off.
- **V2-M05-T04:** PERF-01 (measurement only) finished, as reported by its session; PERF-02, 03, 04, 06, 07 and 08 are not approved.
- **Still waiting for the owner's production check:** V2-M06-T02 and the assistant (V2-M04-T02 to T04).
- **Merged, not deployed:** #1225 (stop-loss fix), #1230 (faster forward pages), #1232 and #1236 (tests only).

Progress 90.0% (was 88.2%).

### 27 Dec 2026 18:02 IST: V2-M02-T06 accepted, production bd3632de (main e0e58812)

- **Production** moved from `5f0f0716` to `bd3632de`: [deploy run 52104773849](https://github.com/nareshgudiganti/swingtrademl/actions/runs/52104773849), 27 Dec 17:25-17:43 IST, started from the owner's account; tests, deploy and
  smoke passed; running version not read back. It contains #1204 to #1231 except #1225 and #1230.
- **Merged, not deployed:** #1225 (stop-loss fix), #1230 (faster forward pages) and #1232 (tests only).
- **Open risk:** #1210 is live without its fix #1225. Until the next deploy, a job running during a worker stop can keep stop-loss checks off.
- **Tests on main:** The [full run](https://github.com/nareshgudiganti/swingtrademl/actions/runs/52103997818) passed on 08cf06e9; the [run](https://github.com/nareshgudiganti/swingtrademl/actions/runs/52108744798) on e0e58812 was still going when this was written.

| Task | Now | Evidence |
|---|---|---|
| V2-M02-T06 | **accepted** | #1232: the explainer and the screens give the same figures; no mismatch found; tests only, self-reviewed |
| V2-M06-T03, V2-M05-T05 | **accepted**, now deployed | accepted earlier, waited only for this deploy |
| V2-M04-T02, V2-M04-T03, V2-M04-T04 | deployed, off by default (setting not read back) | engineering accepted; production acceptance pending |
| V2-M06-T02 | deployed | engineering accepted; the owner's screen check in production is pending |
| V2-M05-T04 | in progress | PERF-05 merged (#1230), PERF-01 not measured yet; performance criteria not passed |
| V2-M08-T07 | in progress | partially accepted, as reported by its session: the 30-second recovery target was achieved in only 5 of 9 runs; Codex audit not done |

New P0 defects, outside the 58 tasks and the percentage (`reported_defects` in `tracker.json`); their fixes are not approved:

| ID | Issue | What |
|---|---|---|
| TM-100 | #1233 | A manual close or scan exit during a stop-loss sale sells the position twice |
| TM-101 | #1234 | A sale cut off half way leaves the position unprotected or sold again; after TM-100 (same file) |

Progress 88.2% (was 84.8%).

### 27 Dec 2026 17:18 IST: assistant evaluation and assistant screen accepted (main 08cf06e9)

Production is still `5f0f0716`. #1204 to #1229 are merged and not deployed, except #1225, which is open; deploy is on hold.

| Task | PR | Merged | Independent review | Accepted |
|---|---|---|---|---|
| V2-M04-T03 | #1222, #1224, #1228 (measures after the fixes) | yes | #1224 passed; the others are tests and docs, self-reviewed | engineering yes, production pending |
| V2-M04-T04 | #1229 | yes | passed, 4 Minor as follow-ups | engineering yes, production pending |
| V2-M05-T04 | #1227 | yes | not recorded | report accepted as testing evidence; **performance criteria not passed** |

- **Evaluation after the fixes:** 24 of 24 supported questions right, 40 of 40 refusals right, 27 of 27 answers match their source, nothing private
  shown, cost 0. Known limit: 3 of 12 reworded questions understood.
- **Improvement tasks** are kept in `improvement_tasks` of `tracker.json`. They are not candidate tasks and do not change the percentage or the 58.

| ID | From | What | State |
|---|---|---|---|
| IMP-01 | V2-M04-T03 | The explainer understands more reworded questions (3 of 12 today) | proposed, not approved to start |

- **V2-M05-T04:** 24 of 33 request types within budget; the evidence pack took 20 to 49 s against 5 s; 30 of 826 answers under load came without
  figures. Its session reports that the owner approved PERF-01 (measurement) and PERF-05 (forward pages); the other six are proposals.

Progress 84.8% (was 82.4%).

### 27 Dec 2026 14:16 IST: assistant evaluation and fixes, DevCenter accepted (main 4b446c28)

Production is still `5f0f0716`. #1204 to #1224 are merged and not deployed; deploy is on hold.

| Task | PR | Merged | Independent review | Accepted |
|---|---|---|---|---|
| V2-M00-T05 | #1144, #1223 | yes | waived by the owner | yes, 27 Dec, checked live |
| V2-M04-T03 | #1222 (evaluation), #1224 (fixes) | yes | #1224 passed; #1222 is tests only, self-reviewed | no |
| V2-M06-T02 | #1220 (wording on the stock page) | yes | passed | engineering yes, production pending |
| V2-M08-T07 | #1225 (fix for #1210) | **no, open** | **1 Major, confirmed in a container** | no |

- **Evaluation, before the fixes:** 22 of 23 supported questions right, 21 of 29 refusals right, 27 of 27 answers match their source, nothing
  private shown, cost 0. Seven faults were found and fixed in #1224. The figures after the fixes are not measured yet.
- **V2-M08-T07:** stopping the app in market hours waits for the running job, so stop-loss checks can stay off. This is why the deploy is on hold.

Progress 82.4% (was 80.3%).

### 27 Dec 2026 13:04 IST: incident #1216, main repaired, merge protection tightened (main 4e9347e7)

Merged, reviewed, accepted and deployed are separate facts. Production is still `5f0f0716`; of the PRs below only #1134 (and the audit #1119) is part of it.

| Task | PR | Merged | Checks at merge | Independent review | Accepted |
|---|---|---|---|---|---|
| V2-M08-T04 | #1206, #1209 | yes | #1206 red (repaired by #1207), #1209 green after merge | no | yes, 26 Dec |
| V2-M06-T02 | #1215, #1219 (fix) | yes | green | passed, the Major resolved in #1219 | engineering yes, production pending |
| V2-M06-T03 | #1217 | yes | green | passed | yes, 27 Dec |
| V2-M04-T05 | #1119, #1134 | yes | green | passed | yes, 27 Dec |
| V2-M08-T07 | #1210 | yes | green | **1 Major open** | no |
| V2-M04-T02 | #1216 | yes | **red** | 3 Major open at merge | no |
| V2-M04-T02 | #1218 (repair) | yes | green | passed, the 3 Major resolved | engineering yes, production pending |

**Incident, 27 Dec 2026**

- **What happened:** #1216 was merged at 11:43 IST. Its `ci-gate` had failed at 11:40 and a security review had just reported three Major
  findings: a question about a past day could be answered about the wrong company when a symbol was reused; the stock identity
  guard was red; 10-day and 15-day answers did not say they are unproven. No access gap or private-data leak was found.
- **Effect:** `main` was red from 11:43 until the repair at 12:47 IST. Production is not affected: nothing was deployed and the feature is off by default.
- **Why it was possible:** GitHub required only `gitleaks` on `main` (seen 12:06 IST), although the documents said `ci-gate` was required.
  All required checks had been removed on 5 Dec 2026. The review findings were in the PR description and chat, which block nothing.
  14 of the 40 PRs merged up to #1217 had a red `ci-gate`.
- **Changed on the owner's approval (two sessions, read back 12:23 IST):** `gitleaks` and `ci-gate` are required, every review conversation must be resolved, administrators are included, auto-merge is off.
- **New rule:** every Critical or Major review finding is recorded on the PR as an unresolved conversation.
- **Repair:** Repaired by #1218 (0512f44d, merged 27 Dec 2026 12:47 IST): green checks, all three Major findings re-checked as resolved. The [full run on main](https://github.com/nareshgudiganti/swingtrademl/actions/runs/52074064096) passed on 0512f44d; #1219 came after it with green PR checks.

Deploy is on hold until the open Major of #1210 is resolved and verified in a container. V2-M04-T03 may start (owner, 27 Dec). V2-M04-T04, V2-M06-T04 and the rest of V2-M02-T06 each need the owner's explicit approval.
Progress 80.3% (was 74.5%).

### 26 Dec 2026 ~23:13 IST: owner acceptances confirmed, review Majors closed (main ddad349b)

- **Accepted by the owner, 26 Dec:** V2-M05-T02, V2-M05-T03, V2-M08-T03, V2-M08-T09. V2-M05-T05 is accepted and **held** until the
  next deploy. V2-M08-T09 has no recorded independent review of its audit or #1211, so that gate gets no credit.
- **Merged since the last update, not deployed:** #1209 (lock-up fix), #1210 (graceful worker stop, catch-up of missed daily jobs),
  #1211 (support file rules), #1212 (V2-M05-T05 fix), #1213 (V2-M01-T07 fix). Production is still `5f0f0716`.
- **Review Majors:** V2-M05-T05 (1) and V2-M01-T07 (2) are fixed and re-checked. #1209, #1210 and #1211 were not independently reviewed.
- **[Full regression on ddad349b](https://github.com/nareshgudiganti/swingtrademl/actions/runs/51983138522):** passed (all six backend groups, frontend, e2e, ci-gate).
- **Development started on the owner's approval:** V2-M06-T02 and V2-M04-T02. V2-M06-T03 is ready and follows V2-M06-T02.
- **Decisions confirmed by the owner:** D1, D3, D5 and D7 (text in V2-M00-T04).
- **Next deploy:** the "stop worker" step can take up to 9 minutes (#1210).
- Progress 74.5% (was 70.9%).

### 26 Dec 2026 ~22:15 IST: #1195 to #1207 reconciled, production 5f0f0716 (main 2e5ba54a)

- **Production:** [deploy run 51639353145](https://github.com/nareshgudiganti/swingtrademl/actions/runs/51639353145) succeeded on `5f0f0716`, 24 Dec 23:29-23:45 IST. #1195 to #1203 are live, including
  migration featsnaphist01. The run record is the evidence; the running version was not read back.
- **Merged, not deployed:** #1204 (past-test label), #1205 (past test runs), #1206 (load tests), #1207 (repair and badge wording).
- **Main was red from #1204 to #1207:** a new test file used an import that GitHub's plain `pytest` cannot find, so no backend test
  ran. #1204 and #1205 were merged with a red ci-gate. [Full regression on 2e5ba54a](https://github.com/nareshgudiganti/swingtrademl/actions/runs/51975648144): passed (all six backend groups, frontend, e2e, ci-gate).
- **Independent reviews (26 Dec):**
  - V2-M05-T02: 0 Critical, 0 Major. Ready for the owner's acceptance.
  - V2-M05-T05: **1 Major, not ready.** The screen says "Not recorded" for facts the reports do record. The fix is in development.
  - V2-M01-T07: **not ready.** 0 Critical, 2 Major, 6 Minor. (1) A report can say 'Validated research' although its stocks were hand-picked or taken from today's watchlist, not from the recorded list. (2) The S2 scoreboard counts diagnostic ideas under a 'validated days' heading (counts only, no hit rate or return). No live score, size, stop or order is affected. Fixes not started.
- **V2-M02-T05: held -> accepted** (accepted 24 Dec; it waited only for the deploy). V2-M05-T04 started.
- **Reported by the Scalability and DevCenter session, for the owner to confirm:** V2-M05-T03 approved; D1, D5 and D7 decided. No
  acceptance credit is given for V2-M05-T03 until then.
- DevCenter reads this data from `main`, but its live site is still the 16 Dec build until the owner publishes it.
- Progress 70.9% (was 69.2%).

### 24 Dec 2026 ~23:15 IST: ten tasks accepted, production c4086efd (main 046b4047)

Merged, deployed and accepted are three separate facts:

| State | Tasks |
|---|---|
| Accepted, and everything it needs is deployed | V2-M01-T03, V2-M01-T09, V2-M02-T02, V2-M02-T03, V2-M02-T04, V2-M03-T02, V2-M03-T04, V2-M06-T06, V2-M07-T02, V2-M07-T03 |
| Accepted, **not deployed** (held) | V2-M02-T05 (card and cutoff fix #1195) |
| Partly merged or deployed, **not accepted** | V2-M01-T04 (#1198, #1199 not deployed), V2-M01-T07 (#1196 not deployed), V2-M02-T06 (screen portion accepted; assistant portion not built), V2-M05-T02 (#1200 not deployed) |
| In development, nothing merged | V2-M05-T05, V2-M08-T04 |

- Production: [deploy run 51595122162](https://github.com/nareshgudiganti/swingtrademl/actions/runs/51595122162), started by the owner, 24 Dec 19:00-19:16 IST. The running version was read back as
  c4086efd. Merged after it and **not deployed**: #1195 to #1200, including migration featsnaphist01 (#1198).
- Before the next deploy: main must be green. #1200 was merged while its CI was running and the run then failed (backend-tests 2 and
  e2e, run 51633670899). #1196 and #1198 were also merged with a red ci-gate (#1198 is fixed by #1199); #1196, #1197 and #1200 have
  no review verdict.
- Runtime follow-up: the first scan_attempts rows are expected on Mon 28 Dec (25 Dec is a market holiday).
- Progress 69.2% (was 54.8%): M01 93, M02 81, M03 100, M04 34, M05 41, M06 50, M07 100, M08 68; M00 89 and M09 0 unchanged.

### 23 Dec 2026 ~21:00 IST: production now 9bab1049 (deploy run 51363551572); deploy gates reconciled

- Evidence: [deploy run 51363551572](https://github.com/nareshgudiganti/swingtrademl/actions/runs/51363551572) ("Deploy to production",
  started by the owner) deployed main commit `9bab1049` on 23 Dec 2026, 20:33-20:50 IST. Audit (frontend, backend), validate (all 6
  backend shards, frontend, e2e, ci-gate), deploy and smoke all succeeded. The previous production commit was `96dfca22`. The run
  record is the evidence; production itself was not queried.
- Deploy gate now confirmed (merge commit is in 9bab1049 and not in 96dfca22): **V2-M01-T06** (#1143, #1148), **V2-M02-T02**
  slice E1 (#1155, #1156) and **V2-M02-T03** slice C1 (#1151). No other gate changed.
- **V2-M01-T06: held -> accepted** (accepted by the owner 23 Dec 19:43 IST; it waited only for the deploy). V2-M02-T02 stays
  in progress (E1 accepted, task not; E2 and follow-ups m1-m3 open). V2-M02-T03 stays in progress (ledger score point open).
- Not changed: V2-M00-T05 (DevCenter goes to Cloudflare Pages, not the production droplet; its deploy gate stays pending).
  Tasks on audit or verification profiles have no deploy gate.
- Progress 54.8% (was 54.0%): M01 83 (was 82), M02 33 (was 28); other milestones unchanged. Counts: in progress 14, blocked 19,
  held 0 (was 1), accepted 23 (was 22), folded 2. Production now 9bab1049.

### 23 Dec 2026 ~20:35 IST: owner accepted V2-M02-T02 slice E1 (main 9bab1049)

- Owner accepted E1 (TM-050-E1) on its passing independent review, tests and merged #1155 + #1156. V2-M02-T02 (TM-050) stays in
  progress: its acceptance (role and cross-account isolation tests) belongs to E2. Remaining work (m1-m3 follow-ups, E2) is
  proposed for approval; TM-050 finishes before TM-052. Progress unchanged at 54.0% (the task's acceptance gate stays pending).

### 23 Dec 2026 ~20:30 IST: V2-M02-T02 E1 merged and reviewed, waiting for owner acceptance (main 50bfcb7c)

- #1155 (E1 written-at cutoffs, e6111d9b) merged 19:52 IST at a red CI head (one inventory test); #1156 (50bfcb7c) fixed the
  inventory, so main is green on the E1 test scope (767 passed, 1 skipped, run locally on 50bfcb7c).
- Independent post-merge [data integrity] review: 0 Critical, 1 Major (CI only, fixed by #1156 and verified by the reviewer),
  3 Minor follow-ups (m1 known_by uses the run start, not its finish; m2 book keeps only runs "done" now; m3 known_by without
  book). **E1 is ready for owner acceptance.** Follow-ups m1-m3 not started (own PR, needs the owner's go-ahead in the DEV-02
  session). E2 needs its own approval.
- Open, not V2 progress: #1157 (pip-audit exceptions in dependency-audit.yml, production deploy unblock).
- Progress 54.0% (was 52.9%): M02 28 (E1 artifact, tests, review and merge confirmed; deploy and acceptance pending).
  Ready 1 -> 0, in progress 13 -> 14.

### 23 Dec 2026 19:44 IST: owner acceptances (main 802a894e; production 96dfca22)

- **V2-M01-T06 accepted** (owner, 19:43 IST) after the post-merge [data integrity] review PASS (0 Critical/Major; Minor m1-m6
  stay as follow-ups, main one: on a rename day the owner's `in_universe` uses today's symbols). Status **held**: waits only for
  a production deploy, which is blocked at pip-audit (lightgbm 4.7.0, pillow 13.0.0).
- **V2-M02-T02 E1 ready** and re-issued to DEV-02 (19:43 IST). Not started.
- **V2-M02-T03 slice C1 accepted** (owner, 19:44 IST) with the 92-day inclusive cap and owner-only access, as merged in #1151.
  Review PASS, Minor n1-n4 follow-ups. The task stays in progress: the ledger-backed score point needs E1. Its gates stay
  "reported" (slice evidence only), so it adds no credit yet.
- Progress 52.9% (was 52.3%): M01 82 (was 78). Counts: in progress 13, blocked 19, held 1, ready 1, accepted 22, folded 2.

### 23 Dec 2026 ~19:15 IST: audit notes (main b2a630ac)

- The h05 lane missed the 21 and 22 Dec sessions (separate research register; not V2 progress); see docs/ROADMAP.md "Current state".
- V2-M02-T03 C1 compares stored past Brain runs: until D4 merges, a stored nightly replay can overwrite a past day's snapshots.
  Owner to choose: wait for D4, or detect overwritten days before comparing.
- V2-M00-T05 copied the live DevCenter site into `devcenter/site/`; owner to confirm which copy is the master.
- D1 was restated by the owner on 26 Dec 2026: V2 may merge after green CI and owner approval; V1 acceptance and deploys are separate.

### 23 Dec 2026 ~18:45 IST (main a57a825d; production 96dfca22)

- Merged, **not reviewed, not deployed, not accepted**: #1143 + #1148 (V2-M01-T06 research context; #1143 merged with one red
  guard test, fixed by #1148) and #1144 (V2-M00-T05 DevCenter V2 tab; owner deploys to Cloudflare Pages). #1142 recorded the
  owner decisions. T06 needs the [data integrity] specialist review, then owner acceptance (which makes V2-M02-T02 E1 ready).
- Production deploys of 22 Dec (d9ff065f) and 23 Dec 13:46 IST (a4340e66) stopped at the pip-audit gate (lightgbm 4.7.0,
  pillow 13.0.0); production stays on 96dfca22.
- Progress 52.3% (was 50.7%): M00 89, M01 78. Status counts unchanged (both tasks stay in progress until accepted).

### 23 Dec 2026 ~17:45 IST: owner decisions

- #1141 merged (operating model). Approved: V2-M02-T03 C1 as a limited dependency override (DEV-02); V2-M02-T04 D1 conditional on
  V2-M02-T02 E1 being merged and accepted; V2-M00-T05 with D5 = reuse the existing DevCenter (trademind-devcenter.pages.dev) (DEV-03).
  V2-M01-T09 S3 (#1140) deferred, not cancelled. V2-M01-T06 continues with DEV-01. Progress unchanged (50.7%).

### 23 Dec 2026 ~12:30 IST (main a4340e66; production 96dfca22)

- Merged 23 Dec, not deployed: #1130 (T05 reuse map), #1131 (M08-T09 sanitizer, security review), #1133 (M01-T03 S2, trading-path
  review), #1134 (M04-T05 S1 limits + scrubbing, security review), #1135 (G11 notice), #1136 and #1138 (M01-T09 audit and S1;
  tolerance D1 kept at 0.1%), #1137 (M01-T07 S1 minors), #1139 (M08-T07 G5 test).
- Progress 50.7% (was 50.0%). Central Intelligence: V2-M01-T06 in development; M02-T02, T03 and T04 proposals ready.
- Status words in this tracker: blocked = dependency blocked; dependency-ready = owner approval required; in_progress = in
  development, PR open, merged or acceptance pending (the "next" text says which); accepted = accepted/completed; folded =
  folded into other work. A merge or an audit is never counted as an accepted feature.

### 23 Dec 2026 (main 4eff8294; production 96dfca22)

- Owner accepted V2-M01-T05 (~11:00 IST, owner-only scope; follow-ups: member version, cross-source conflicts, O-m1). V2-M01-T06
  is now in progress (DEV-01).
- Merged 22 Dec, not deployed: #1112, #1113 (V2-M01-T07 S2), #1116 (V2-M01-T03 G11), #1118 (V2-M08-T09 audit, merged without a
  review), #1119 (V2-M04-T05 audit), #1121 (V2-M01-T03 S1), #1128 (guard tests fixed); main e2e fixes #1115, #1117, #1124;
  #1120, #1122 (temporary diagnostic, removed by #1124), #1123, #1125-#1127 (browser tests).
- Progress 50.0% (was 45.2%): the T05 acceptance plus the map and review gates of independently reviewed audits
  (V2-M01-T07, V2-M01-T03, V2-M04-T05) and the map gate of V2-M08-T09.
- Frozen-file chain: re-baseline ready for the owner (worktree on main, exactly the 18 expected files drifted).

### 22 Dec 2026, round 3 (main fdd17e00; production 96dfca22)

- Merged ~16:11 IST, not deployed: #1108 (c35abb0f, V2-M03-T04 S-B card from a file beside the model), #1109 (896a0eef,
  V2-M01-T07 S1 read-only universe coverage), #1110 (fdd17e00, V2-M01-T03 audit; G11 strategy-delete cascade found, Major).
  Nothing newly accepted: 45.2% unchanged.
- Owner approved by name (~16:20 IST): V2-M01-T07 S2 and V2-M04-T05 audit (DEV-01), V2-M01-T03 G11 and S1 (DEV-02),
  main e2e regression after #1103 and V2-M08-T09 audit (DEV-03). V2-M04-T05 and V2-M08-T09 move to in progress.
- Main e2e red since #1103 (Today visual screenshots ~25 px shorter); DEV-03 is diagnosing. V2-M00-T05: no DevCenter
  source found; owner decision D5 needed.

### 22 Dec 2026, round 2 update 2 (main d95e9de5; production 96dfca22)

- Merged ~15:19-15:23 IST, not deployed: #1104 (4143715c, e2e fix for the Evidence index menu entry), #1017 (a0dacd39,
  V2-M03-T04 S-A model role on the Model Registry page; review MERGEABLE), #1105 (1b56b4cd, V2-M01-T07 audit; owner acceptance
  and decisions D1-D6 pending), #1106 (0dc65b55, tracker). Nothing newly accepted: 45.2% unchanged.
- Owner approved by name (AskUserQuestion): V2-M01-T07 S1 read-only universe coverage service (DEV-01). Asked and not selected,
  so still pending: V2-M01-T07 S2, V2-M04-T05 audit, V2-M08-T09 audit.

### 22 Dec 2026, round 2 (main 7d8e2bce; production 96dfca22)

- #1099 (54561627), #1100 (93f31a20), #1101 (144863ff) and #1102 (ac48fff0) merged ~15:03 IST, not deployed. The Evidence
  index read-only mount (#1099) takes effect only at the next owner-approved deploy. Nothing newly accepted: 45.2% unchanged.
- Owner approved by name (message "Resume Parallel Development"): V2-M01-T07 audit (DEV-01), V2-M01-T03 audit (DEV-02),
  V2-M03-T04 S-A (reconcile G5 #1017) and S-B (sidecar `.card.json` cards) (DEV-03). The two audits move to in progress.

### 22 Dec 2026 (main 0cbf615b; production 96dfca22)

- Production deployed 96dfca22 on 21 Dec 2026 20:18-20:36 IST (run 50826173464, all run validate jobs, deploy and smoke passed): includes D7 (#1088), V2-M03-T04 S-C (#1066), V2-M08-T03 slices (#1031, #1050, #1053), V2-M01-T05
  slices 1-2 (#1076, #1087) and the s4 date-independent test (#1089).
- Merged 22 Dec 13:07-13:08 IST, not deployed: V2-M08-T07 audit (#1091), shared test clock helper (#1092), V2-M01-T02 N2
  (#1093) and N1 (#1097), V2-M05-T01 Evidence index (#1094), V2-M05-T03 scale-test design (#1095), V2-M01-T08 calendar status
  (#1096).
- #1090 (another session: e2e flow 8 Forward Journal, c9e65655, 22 Dec 12:44 IST) merged, not deployed; not a V2 task.
- Owner decisions 22 Dec (given in the FM session): VIX freshness fix approved, relaxing a NO NEW TRADES trigger (floor 8, max 100, fall 40% vs 5-day
  median; ~13:02 IST); V2-M08-T07 G1 label, V2-M03-T02 live record (20 days), Evidence index prod mount (option A) and #464
  step 3 approved (~13:20 IST). Frozen-file chain waits for the owner's re-baseline script.
- Gate-weighted progress (confirmed gates only): 45.2%.

### 21 Dec 2026 evening (main 407a59c5)

- Owner accepted ten audits (~15:40 IST, written approval): V2-M04-T01, V2-M06-T05, V2-M08-T02, V2-M08-T05, V2-M05-T01,
  V2-M01-T08, V2-M01-T02, V2-M01-T01, V2-M08-T08, V2-M07-T01. Acceptance approves no implementation, migration,
  frozen-file change, provider contract or model activation.
- Merged 21 Dec, not deployed: #1073/#1074 (test follow-ups), #1076 (V2-M01-T05 slice 1, owner-only no-score reason),
  #1077 (Evidence seal wording), #1078 (V2-M07-T01), #1079 + #1084 (V2-M01-T04 audit, accept pending), #1080/#1081/#1083/
  #1085 (V2-M08-T08 cleanup), #1082 (tracker).
- P0 owner decisions: D4 (replays overwrite live feature_snapshots; no stored nightly replays on production meanwhile),
  D7 (intraday replay look-ahead), #464 steps 1-3, official NSE 2027 calendar check.
- Milestones (confirmed gates): M00 83%, M01 48%, M02 17%, M03 79%, M04 20%, M05 20%, M06 33%, M07 33%, M08 52%, M09 0%.

### 21 Dec 2026 afternoon (main bf4cc8e4)

- Merged by the owner 14:11-14:24 IST, not deployed: audits V2-M05-T01 (#1065), V2-M01-T08 (#1068), V2-M01-T02 (#1069),
  V2-M01-T01 (#1070), V2-M08-T08 (#1071); V2-M03-T04 S-C plain-English input descriptions (#1066); e2e fix #1072.
  Each audit waits for owner acceptance.
- Owner approved V2-M01-T05 slice 1 (no-score reason, owner only) on 21 Dec ~14:15 IST; in review.
- Look-ahead items for the owner: frozen reader.py `action_days` has no stored-at bound (V2-M01-T01; narrow today,
  fix = #464 step 1 freeze approval); an intraday replay reads the day's final bar (V2-M01-T02 D7).
- Gate-weighted progress (confirmed gates only, folded tasks excluded): 32.9% overall.

### 21 Dec 2026 (main e2303771)

- Owner accepted V2-M00-T01..T04 (~13:40 IST) and approved four read-only audits, now in progress: V2-M01-T08 (calendar
  and sessions), V2-M08-T08 (legacy cleanup), V2-M01-T02 (data provenance design), V2-M05-T01 (historical outcome evidence).
- Merged by the owner 21 Dec 13:47-13:48 IST, not deployed: #1047 (V2-M03-T02 slice 2 minors), #1048 (V2-M04-T01 F11, brain
  why reuses today's recent run), #1049 (V2-M06-T05 N2-N4), #1050 and #1053 (V2-M08-T03 slice 1 minors, slice 2 ops digest),
  #1052 (V2-M08-T02 G5 follow-up: job_runs race). #1045 (V2-M08-T02 G2-a) merged 20 Dec.
- Dependencies met, waiting for their own owner approval: V2-M00-T05, V2-M01-T01, V2-M01-T03, V2-M01-T04, V2-M01-T05,
  V2-M07-T01. V2-M08-T03 slice 3 (billing_events reader) is held for the owner (billing parked).

The original 44 candidates were extended where possible; 14 distinct candidate records were added. A candidate is not proof of a missing implementation. The audit must confirm reuse, extension, genuine gaps or duplicate work before final scope approval.

### Kickoff audits (17 Dec 2026)

V2-M00-T01..T03 have reported. Of 58 tasks, 21 reuse existing code, 26 extend it, 6 are genuine gaps (the AI assistant and the provider decision), 4 are process and 1 is deferred. Findings that remove work are marked resolved so that existing functionality is not scheduled again. The details and isolation rules are in [KICKOFF-AUDITS.md](KICKOFF-AUDITS.md), with each task's `audit` field in [tracker.json](tracker.json). The audit gates stay `reported` until the independent review confirms them. The owner approved the scope on 17 Dec 2026 (see below).

### Scope approval (17 Dec 2026)

The owner approved the V2 scope with the D4 changes (V2-M00-T04). The decisions are recorded in `scope_approval` in [tracker.json](tracker.json):

- **D1 Release boundary:** Settled 26 Dec 2026: V2 may merge after green CI and owner approval; V1 acceptance and deploys are separate.
- **D2:** #618 is not linked to V2-M01-T05. **D4:** approved scope changes, recorded in each task's `audit` field; requirement texts not yet rewritten.
- **D3:** Settled 26 Dec 2026: #616 is Backlog, blocked until 29 Jan 2027; #322 stays Not now. **D5:** Settled 26 Dec 2026: devcenter/site/ on main is the master copy of DevCenter. **D7:** Settled 26 Dec 2026: board 2 is the official Not now list. **D6:** new GitHub issues deferred.
- **Wave 1 (read-only audits):** V2-M02-T01, V2-M03-T01, V2-M06-T01, V2-M08-T01, V2-M00-T06, all accepted 17 Dec (audit files in [audits/](audits/)). V2-M01-T03 is not approved.

### End of 17 Dec 2026

- Wave 1 is complete: five audits accepted (#1019, #1024).
- Merged by the owner, not deployed: V2-M03-T04 slice G1, the stored model card on the Model Registry (#1023); V2-M03-T03 slice 1, train/serve checks on the admin Models screen (#1025). G5 (#1017) is closed, branch kept.
- Dependencies met, waiting for owner approval: P0 V2-M03-T02, V2-M03-T03 and V2-M03-T04 (next slices), V2-M03-T06 (audit); P1 V2-M08-T03, and audits V2-M04-T01, V2-M06-T05, V2-M08-T02, V2-M08-T05.
- Still blocked: V2-M02-T02 (needs V2-M01-T06 and the score-history cutoff from the V2-M02-T01 audit).
- D1 restated by the owner on 26 Dec 2026 (V2 code was already on main: #1023, #1025).

Scope approval authorizes no coding, merge, deployment, migration, production access, model activation or freeze exception. Each coding slice needs its own owner approval.

### 20 Dec 2026 reconciliation (main 408aca49)

- Recorded merged PRs: V2-M03-T02 slices 1-2 (#1028, #1032); V2-M08-T03 slice 1 (#1031); audits V2-M08-T05 (#1033),
  V2-M08-T02 (#1034), V2-M06-T05 (#1035), V2-M04-T01 (#1036); V2-M08-T02 follow-ups #1037, #1038, #1040, #1043.
- Production 63d0eae2 (deployed 18 Dec 2026 21:48 IST) contains #1023, #1025, #1028, #1031-#1035. V2-M03-T03 is now
  accepted (its only open gate was deploy). #1036-#1043 are not deployed.
- Audit acceptance is still the owner's for V2-M04-T01, V2-M06-T05, V2-M08-T02, V2-M08-T05 and the kickoff audits
  V2-M00-T01..T03 (independent review confirmed 20 Dec 2026).
- V2-M00-T04 review (20 Dec 2026): one Major fixed here (V2-M02-T02 now records D4 "extend stock_intelligence.py, no new
  service"; the V2-M02-T01 evidence_read.py facade needs owner reconciliation with D4) and Minors m1-m5 applied.
- Once V2-M00-T01..T04 are accepted, ten tasks become dependency-ready (ready is not approved; V2-M03-T05 and V2-M08-T06 are folded); see `next_action`.

## Milestones and task map

| Milestone | Scope | Priority | Tasks |
|---|---|---|---:|
| V2-M00 | Architecture and foundation | P0 | 6 |
| V2-M01 | Data intelligence and quality | P0 | 9 |
| V2-M02 | Central intelligence evidence | P0 | 6 |
| V2-M03 | ML observability and diagnostics | P0 | 6 |
| V2-M04 | AI research assistant | P1 | 5 |
| V2-M05 | Research learning and evidence | P1 | 5 |
| V2-M06 | Application experience | P1 | 6 |
| V2-M07 | External educational research data | P2 | 3 |
| V2-M08 | Platform reliability and scale | P1 | 9 |
| V2-M09 | V2 integration and acceptance | P0 | 3 |

### V2-M00 — Architecture and foundation

| ID | Task | Priority | Layer(s) | Dependencies | Existing issues |
|---|---|---|---|---|---|
| V2-M00-T01 | Audit current capability inventory | P0 | LX, L6 | None | [#217](https://github.com/nareshgudiganti/swingtrademl/issues/217), [#258](https://github.com/nareshgudiganti/swingtrademl/issues/258), [#340](https://github.com/nareshgudiganti/swingtrademl/issues/340) |
| V2-M00-T02 | Audit V1 deferred requirements | P0 | LX, L6 | None | [#464](https://github.com/nareshgudiganti/swingtrademl/issues/464), [#536](https://github.com/nareshgudiganti/swingtrademl/issues/536), [#354](https://github.com/nareshgudiganti/swingtrademl/issues/354), [#355](https://github.com/nareshgudiganti/swingtrademl/issues/355) |
| V2-M00-T03 | Audit boundaries and V1 isolation | P0 | LX, L6 | None | [#413](https://github.com/nareshgudiganti/swingtrademl/issues/413), [#418](https://github.com/nareshgudiganti/swingtrademl/issues/418) |
| V2-M00-T04 | Approve V2 scope and dependencies | P0 | LX, L6 | V2-M00-T01, V2-M00-T02, V2-M00-T03 | Audit to map |
| V2-M00-T05 | DevCenter V2 tracker integration | P0 | LX, L6 | V2-M00-T04 | Audit to map |
| V2-M00-T06 | Architecture and API documentation reconciliation | P0 | LX, L6 | V2-M00-T03, V2-M00-T04 | [#418](https://github.com/nareshgudiganti/swingtrademl/issues/418), [#397](https://github.com/nareshgudiganti/swingtrademl/issues/397) |

### V2-M01 — Data intelligence and quality

| ID | Task | Priority | Layer(s) | Dependencies | Existing issues |
|---|---|---|---|---|---|
| V2-M01-T01 | Corporate action quality follow-up | P0 | L1, L2 | V2-M00-T04 | [#464](https://github.com/nareshgudiganti/swingtrademl/issues/464), [#770](https://github.com/nareshgudiganti/swingtrademl/issues/770) |
| V2-M01-T02 | Data provenance design | P0 | L1, L2 | V2-M00-T04 | [#536](https://github.com/nareshgudiganti/swingtrademl/issues/536) |
| V2-M01-T03 | Permanent scan history design | P0 | L1, L2 | V2-M00-T04 | Audit to map |
| V2-M01-T04 | Immutable snapshot design | P0 | L1, L2 | V2-M00-T04 | [#355](https://github.com/nareshgudiganti/swingtrademl/issues/355) |
| V2-M01-T05 | Data quality diagnostics | P0 | L1, L2 | V2-M00-T04 | [#259](https://github.com/nareshgudiganti/swingtrademl/issues/259) |
| V2-M01-T06 | Unified research context | P0 | L1, L2 | V2-M01-T05, V2-M01-T02 | Audit to map |
| V2-M01-T07 | Historical universe and point-in-time coverage | P0 | L1, L2 | V2-M00-T04, V2-M01-T02 | [#770](https://github.com/nareshgudiganti/swingtrademl/issues/770) |
| V2-M01-T08 | Calendar and session integrity | P0 | L1, L2 | V2-M00-T04 | [#315](https://github.com/nareshgudiganti/swingtrademl/issues/315) |
| V2-M01-T09 | Source reconciliation assessment | P1 | L1, L2 | V2-M01-T05, V2-M07-T01 | Audit to map |

### V2-M02 — Central intelligence evidence

| ID | Task | Priority | Layer(s) | Dependencies | Existing issues |
|---|---|---|---|---|---|
| V2-M02-T01 | Evidence contract audit | P0 | L4, L5, L6 | V2-M00-T04 | [#229](https://github.com/nareshgudiganti/swingtrademl/issues/229), [#616](https://github.com/nareshgudiganti/swingtrademl/issues/616) |
| V2-M02-T02 | Authorized evidence retrieval | P0 | L4, L5, L6 | V2-M02-T01, V2-M01-T06 | Audit to map |
| V2-M02-T03 | Historical explanation comparison | P0 | L4, L5, L6 | V2-M02-T02 | Audit to map |
| V2-M02-T04 | Evidence completeness and contradictions | P0 | L4, L5, L6 | V2-M02-T02 | Audit to map |
| V2-M02-T05 | Research evidence timeline | P0 | L4, L5, L6 | V2-M02-T03, V2-M02-T04 | Audit to map |
| V2-M02-T06 | Cross-screen consistency | P0 | L4, L5, L6 | V2-M02-T05 | Audit to map |

### V2-M03 — ML observability and diagnostics

| ID | Task | Priority | Layer(s) | Dependencies | Existing issues |
|---|---|---|---|---|---|
| V2-M03-T01 | Model registry and lineage audit | P0 | L3 | V2-M00-T04 | [#218](https://github.com/nareshgudiganti/swingtrademl/issues/218), [#526](https://github.com/nareshgudiganti/swingtrademl/issues/526) |
| V2-M03-T02 | Historical evaluation diagnostics | P0 | L3 | V2-M03-T01 | Audit to map |
| V2-M03-T03 | Train/serve and drift visibility | P0 | L3 | V2-M03-T01 | Audit to map |
| V2-M03-T04 | Model version and feature metadata | P0 | L3 | V2-M03-T01 | Audit to map |
| V2-M03-T05 | Frozen research gap register | P0 | L3 | V2-M00-T04 | [#354](https://github.com/nareshgudiganti/swingtrademl/issues/354), [#355](https://github.com/nareshgudiganti/swingtrademl/issues/355), [#342](https://github.com/nareshgudiganti/swingtrademl/issues/342) |
| V2-M03-T06 | Model environment reproducibility | P0 | L3 | V2-M03-T01 | [#525](https://github.com/nareshgudiganti/swingtrademl/issues/525), [#383](https://github.com/nareshgudiganti/swingtrademl/issues/383) |

### V2-M04 — AI research assistant

| ID | Task | Priority | Layer(s) | Dependencies | Existing issues |
|---|---|---|---|---|---|
| V2-M04-T01 | Assistant safety and contract | P1 | L4, L5, L6, L7, LX | V2-M02-T01 | Audit to map |
| V2-M04-T02 | Evidence-grounded question answering | P1 | L4, L5, L6, L7, LX | V2-M04-T01, V2-M02-T02 | Audit to map |
| V2-M04-T03 | Assistant evaluation suite | P1 | L4, L5, L6, L7, LX | V2-M04-T02 | Audit to map |
| V2-M04-T04 | Assistant UI and feedback | P1 | L4, L5, L6, L7, LX | V2-M04-T03 | Audit to map |
| V2-M04-T05 | AI usage, resource and privacy controls | P1 | L4, L5, L6, L7, LX | V2-M04-T01 | Audit to map |

### V2-M05 — Research learning and evidence

| ID | Task | Priority | Layer(s) | Dependencies | Existing issues |
|---|---|---|---|---|---|
| V2-M05-T01 | Historical outcome evidence audit | P1 | L3, L4, L5, L7 | V2-M00-T04, V2-M03-T01 | [#266](https://github.com/nareshgudiganti/swingtrademl/issues/266), [#351](https://github.com/nareshgudiganti/swingtrademl/issues/351) |
| V2-M05-T02 | Research journal and limitations | P1 | L3, L4, L5, L7 | V2-M05-T01, V2-M02-T02 | Audit to map |
| V2-M05-T03 | Observatory scale test design | P1 | L3, L4, L5, L7 | V2-M05-T01 | Audit to map |
| V2-M05-T04 | Synthetic observatory scale verification | P1 | L3, L4, L5, L7 | V2-M05-T03 | Audit to map |
| V2-M05-T05 | Unified historical validation view | P1 | L3, L4, L5, L7 | V2-M05-T01, V2-M02-T02, V2-M03-T02 | [#351](https://github.com/nareshgudiganti/swingtrademl/issues/351), [#266](https://github.com/nareshgudiganti/swingtrademl/issues/266) |

### V2-M06 — Application experience

| ID | Task | Priority | Layer(s) | Dependencies | Existing issues |
|---|---|---|---|---|---|
| V2-M06-T01 | Screen and UX reuse audit | P1 | L5, L6, L7 | V2-M00-T04 | [#248](https://github.com/nareshgudiganti/swingtrademl/issues/248), [#320](https://github.com/nareshgudiganti/swingtrademl/issues/320), [#334](https://github.com/nareshgudiganti/swingtrademl/issues/334) |
| V2-M06-T02 | Research overview and profile | P1 | L5, L6, L7 | V2-M06-T01, V2-M02-T05 | Audit to map |
| V2-M06-T03 | Research and diagnostics navigation | P1 | L5, L6, L7 | V2-M06-T01, V2-M03-T03, V2-M05-T02 | Audit to map |
| V2-M06-T04 | Consistent screen evidence | P1 | L5, L6, L7 | V2-M06-T02, V2-M06-T03, V2-M02-T06 | Audit to map |
| V2-M06-T05 | Notification preferences and delivery diagnostics | P1 | L5, L6, L7 | V2-M06-T01, V2-M08-T01 | [#251](https://github.com/nareshgudiganti/swingtrademl/issues/251) |
| V2-M06-T06 | Company research and fundamentals placeholders | P2 | L5, L6, L7 | V2-M06-T01, V2-M07-T03 | [#334](https://github.com/nareshgudiganti/swingtrademl/issues/334) |

### V2-M07 — External educational research data

| ID | Task | Priority | Layer(s) | Dependencies | Existing issues |
|---|---|---|---|---|---|
| V2-M07-T01 | Provider and licensing assessment | P2 | L1, L2, L5 | V2-M00-T04 | Audit to map |
| V2-M07-T02 | Source adapter design | P2 | L1, L2, L5 | V2-M07-T01, V2-M01-T06 | Audit to map |
| V2-M07-T03 | Synthetic source integration prototype | P2 | L1, L2, L5 | V2-M07-T02 | Audit to map |

### V2-M08 — Platform reliability and scale

| ID | Task | Priority | Layer(s) | Dependencies | Existing issues |
|---|---|---|---|---|---|
| V2-M08-T01 | Reliability and performance baseline | P1 | LX, L1, L6 | V2-M00-T04 | [#337](https://github.com/nareshgudiganti/swingtrademl/issues/337), [#344](https://github.com/nareshgudiganti/swingtrademl/issues/344), [#404](https://github.com/nareshgudiganti/swingtrademl/issues/404) |
| V2-M08-T02 | Capability and rollback follow-ups | P1 | LX, L1, L6 | V2-M08-T01 | [#335](https://github.com/nareshgudiganti/swingtrademl/issues/335), [#414](https://github.com/nareshgudiganti/swingtrademl/issues/414) |
| V2-M08-T03 | Observability improvements | P1 | LX, L1, L6 | V2-M08-T01 | Audit to map |
| V2-M08-T04 | Performance and isolation tests | P1 | LX, L1, L6 | V2-M08-T01, V2-M02-T02 | Audit to map |
| V2-M08-T05 | Recovery verification design | P1 | LX, L1, L6 | V2-M08-T01 | Audit to map |
| V2-M08-T06 | Database schema and migration debt reconciliation | P0 | LX, L1, L6 | V2-M00-T04 | [#422](https://github.com/nareshgudiganti/swingtrademl/issues/422), [#423](https://github.com/nareshgudiganti/swingtrademl/issues/423) |
| V2-M08-T07 | Job restart, retries and record integrity | P0 | LX, L1, L6 | V2-M08-T01, V2-M01-T08 | [#315](https://github.com/nareshgudiganti/swingtrademl/issues/315), [#404](https://github.com/nareshgudiganti/swingtrademl/issues/404) |
| V2-M08-T08 | Legacy cleanup and consolidation audit | P1 | LX, L1, L6 | V2-M00-T04, V2-M08-T01 | [#392](https://github.com/nareshgudiganti/swingtrademl/issues/392), [#393](https://github.com/nareshgudiganti/swingtrademl/issues/393), [#394](https://github.com/nareshgudiganti/swingtrademl/issues/394), [#395](https://github.com/nareshgudiganti/swingtrademl/issues/395), [#396](https://github.com/nareshgudiganti/swingtrademl/issues/396), [#397](https://github.com/nareshgudiganti/swingtrademl/issues/397), [#398](https://github.com/nareshgudiganti/swingtrademl/issues/398), [#399](https://github.com/nareshgudiganti/swingtrademl/issues/399), [#400](https://github.com/nareshgudiganti/swingtrademl/issues/400), [#401](https://github.com/nareshgudiganti/swingtrademl/issues/401), [#402](https://github.com/nareshgudiganti/swingtrademl/issues/402), [#403](https://github.com/nareshgudiganti/swingtrademl/issues/403), [#405](https://github.com/nareshgudiganti/swingtrademl/issues/405) |
| V2-M08-T09 | Sanitized support diagnostics | P1 | LX, L1, L6 | V2-M08-T01, V2-M04-T01 | [#376](https://github.com/nareshgudiganti/swingtrademl/issues/376) |

### V2-M09 — V2 integration and acceptance

| ID | Task | Priority | Layer(s) | Dependencies | Existing issues |
|---|---|---|---|---|---|
| V2-M09-T01 | Integrated QA and regression | P0 | L1, L2, L3, L4, L5, L6, L7, LX | V2-M01-T06, V2-M02-T06, V2-M03-T04, V2-M04-T04, V2-M05-T04, V2-M06-T04, V2-M07-T03, V2-M08-T03, V2-M08-T04, V2-M08-T05, V2-M00-T05, V2-M01-T01, V2-M01-T03, V2-M01-T04, V2-M03-T05, V2-M08-T02, V2-M00-T06, V2-M01-T07, V2-M01-T09, V2-M03-T06, V2-M04-T05, V2-M05-T05, V2-M06-T05, V2-M06-T06, V2-M08-T06, V2-M08-T07, V2-M08-T08, V2-M08-T09 | [#346](https://github.com/nareshgudiganti/swingtrademl/issues/346), [#348](https://github.com/nareshgudiganti/swingtrademl/issues/348), [#356](https://github.com/nareshgudiganti/swingtrademl/issues/356) |
| V2-M09-T02 | Release readiness and acceptance | P0 | L1, L2, L3, L4, L5, L6, L7, LX | V2-M09-T03 | Audit to map |
| V2-M09-T03 | Cross-layer architecture and traceability acceptance | P0 | L1, L2, L3, L4, L5, L6, L7, LX | V2-M00-T06, V2-M09-T01 | Audit to map |

## Deferred product backlog

- **Groww totals and reconciliation:** parked; not V2 implementation.
- **Finance and Mutual Funds:** parked; owner scope decision.
- **Customer onboarding expansion, commercial plans and real billing:** parked; separate product and compliance decision.
- **Additional broker integrations and any financial execution:** excluded; no implementation or activation.
- **M19 personalized user Brain, extra data feeds and new infrastructure:** deferred; separate scope/architecture decision.

## Separate research register

- **h05 trial verdict, missing-session evidence and protocol continuity:** time-gated; not V2 progress.
- **D7/D13/D8 and model activation:** separate research policy; not authorized.
- **#464/#770 frozen wiring, obv_slope, finished bars, #342/#354/#355 and D18:** individual freeze/approval boundaries retained; V2 audit only.

## Acceptance

Each approved task must have dated, applicable evidence before receiving gate credit. V2-M09-T01 depends on terminal tasks across all candidate milestones; before implementation, reconcile the approved scope and explicit exclusions and recompute dependencies. V2-M09-T03 checks architecture traceability before final acceptance T02. V1 acceptance, production operations, migrations and research freeze exceptions are never authorized by this tracker. No model activation or financial execution.
