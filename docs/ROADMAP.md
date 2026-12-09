# TradeMind master roadmap (authoritative)

The single roadmap for Claude, Codex and the owner. It replaces the local-only roadmap file used until 9 Dec 2026 (that
file is now history). Kept current by the Claude Feature Manager at each milestone event. This repository is public:
no secrets, addresses, credentials, backup locations or security details go here. Those stay in owner-held notes.

- **Product:** TradeMind, a swing-trading research and paper-trading app (FastAPI + Postgres/TimescaleDB + Redis +
  APScheduler, React/Vite). The Brain (`backend/src/swing_trade_ml/brain/`) makes every decision; the data layer only
  prepares point-in-time data (CLAUDE.md "TradeMind architecture principles").
- **Trading:** paper only. Live trading is the owner's call only and is not on this roadmap's critical path.
- **Sources of truth:** GitHub issues, PRs and project board 2 for task state; this file for milestones and the
  delivery workflow; `CLAUDE.md` and `AGENTS.md` for rules.

## Milestones

| # | Milestone | Exit criterion | State (9 Dec 2026) |
|---|---|---|---|
| M0 | Application foundation | nightly regression green, single alembic head, router-protection test | mostly done; the nightly fix merged (#803), first green run pending |
| **M1** | **Baseline and stabilization (ACTIVE)** | exit criteria E1–E9 below | 2 of 9 met; engineering done, the rest is owner production steps |
| M2 | Unified stock intelligence | one `security_id` across Discover, Watchlist, Portfolio and Reports | engineering nearly complete (#390 S1–S6, #476, #798, #802); stale-record flag and Reports link in progress; not deployed |
| M3 | Central Brain integration | each switch turned on with a dated owner approval and a first stored day | built, partly dark; one "why not" source (#242) in progress |
| M4 | Complete application experience | one implementation per screen; verification issues closed with evidence | screens live; "why no ideas" line (#804) and the performance fix (#337) in progress |
| M5 | Paper simulation and research validation | a written verdict per horizon vs baselines after costs | simulation deployed, forward run off; 5-day verdict expected late Jan 2027 |
| M6 | Research expansion | provider and terms decision before any new data | not started (owner provider decision first) |
| M7 | Product hardening | entitlement matrix, tenant isolation, load and journey tests | capability registry (#335: #800, #789), load test (#796), journeys (#794), isolation tests (#795) merged or in merge |

### Milestone completion (9 Dec 2026, 20:15 IST)

"Complete" = implemented, integrated, tested and reachable in the app. Merged but not deployed counts as integrated, not
complete. Production runs `b6596f2b`; nothing below is deployed unless stated.

| Milestone | Required functionality | Completed | Remaining | Integration | Test evidence | Genuine blockers | Agent |
|---|---|---|---|---|---|---|---|
| M0 Foundation | nightly green; single alembic head; router protection | single head; router-protection tests (#760, #763, #797) | first green nightly on main | #803 merged; nightly triggered 9 Dec | per-PR CI | none | qa-f1 (watch) |
| M1 Stabilization | E1–E9 | E4, E5; engineering for E2/E3/E8 (#766, #783, #801, #790, #782) | E1 deploy, E2 regression on the deployed commit, E3 fact sheet, E6 prod security check, E7 split prices, E8 off-server copy, E9 docs | merged, not deployed | per-PR CI; restore-drill tests (#801) | **owner:** free disk → deploy; E6/E7/E8 decisions or sign-offs | dev-f1-fixes (release.sh counts); qa-f1 (E2); Feature Manager (E9) |
| M2 Stock intelligence | one `security_id` in every view; profile; provenance | identity S1–S6, watchlist IDs (#780), portfolio line by ID (#798), views agree (#802), isolation (#795) | stale-record flag + Reports link; #536 provenance remainder | merged, not deployed | #795/#798/#802 tests; S4 suite | owner: #390 visual spec, Phase 1b migrations (deferred) | dev-openapi |
| M3 Central Brain | switches on with dated approval; one explanation source | modules M01–M15 live in practice mode; M3 verification set (#774) | one "why not" source (#805, in fix); switches on; sizing so ideas can pass | #805 open | 244 backend + 171 frontend (#805) | **owner:** POSITION_SIZING_MODE (#776), evidence flag, validated models, WHY-integrity schedule | dev-f1-fixes |
| M4 Experience | one implementation per screen; verification closed | "why no ideas" line (#804, merged); banner reason (#807, CI fix); alerts UI (#757, #762) | #807 merge; #808 positions batch; #337 load fix; consistent blocked wording (t70); classic stock line (C1); position state from stored stop (C4) | #804 merged; others open | 18 + 15 new frontend tests; load test before/after (#337) | owner: C4 server-state decision | qa-feedback-loop, sizing-analysis |
| M5 Paper simulation | a verdict per horizon vs baselines after costs | simulation deployed; h05 lane runs; grading fix (#788) | forward paper run; 5D verdict | forward off | h05 daily runs | time (5D verdict ~late Jan 2027); owner: PAPER_FORWARD switch | — (time-gated) |
| M6 Research expansion | provider decision before new data | — | everything | — | — | owner: provider and terms | — |
| M7 Hardening | entitlement matrix, tenant isolation, load and journey tests | journeys (#794), load test (#796), isolation (#795), route guards | capability registry #800 → #789 (CI fix; Codex audit); OpenAPI snapshot #775 | #800/#789/#775 open | 207 capability tests; 27 admin-tab tests | Codex audit of #800 (owner starts a Codex session) | sizing-analysis, dev-openapi |

### M1 exit criteria

| # | Criterion | Status | Owner of the next step |
|---|---|---|---|
| E1 | Production runs current main | open: production is behind main; deploy waiting on an owner production step | owner: production preparation, then deploy |
| E2 | One green full regression on the deployed commit | open, after E1 | QA (one run on the release candidate) |
| E3 | Dated production fact sheet (#699) | open | owner confirms the release switches stay off |
| E4 | Model registry matches files (#705) | **met** | — |
| E5 | Market data fresh on a trading day (#246) | **met** | — |
| E6 | Security closed with production evidence (#426, #414) | open | owner: production role check + access-log review |
| E7 | Split prices fixed, or the gap signed off with a dated plan (#464) | open | owner: decision or sign-off (frozen files stay unchanged) |
| E8 | Off-server backup proven, or the gap signed off (#256) | open; restore drill now checks row totals (#801) | owner: off-server copy + one recovery, or sign-off |
| E9 | Board matches code; status names the deployed commit (#217) | open, after E1 | Feature Manager |

## Roles

- **Owner:** decisions, approvals (migrations, trading-sensitive changes, model activation, deploys, production).
- **Claude Feature Manager:** plans features against this roadmap, assigns the Claude development agents, keeps the
  team on dependency-ready milestone work, records progress here and on board 2, and is the integration agent (merges routine gate-passing PRs).
- **Claude development and QA agents:** implementation with targeted tests; one QA regression per release candidate.
- **Codex:** independent read-only technical auditor for architecture, milestone completion, critical changes, security,
  data integrity and end-to-end verification (owner, 9 Dec 2026). Codex runs when the owner starts a session; it has no
  unattended automation. Codex never edits
  feature code, never deploys and never touches production.

## Delivery workflow (owner, 9 Dec 2026; permanent)

The goal is the application and its milestones. PRs, CI and reviews support it.

1. **Merge gate (all three):** required CI green (`ci-gate`, gitleaks, and owner-gate where it applies); ONE review with
   no Critical or Major finding open; and the owner's explicit approval for every PR on the `CLAUDE.md` "Merging" list
   (trading decisions, sizing, stops, limits, orders or the Brain; weakened safety, risk, money or data tests;
   `.github/`, `.claude/` settings or hooks; migrations; dependencies; frozen files; model activation) or flagged by
   owner-gate.
2. **Severity:** Critical = safety, security, data integrity, look-ahead, migration safety. Major = wrong behaviour in
   the PR's own scope or an untested core path. Minor = cosmetic, optional hardening, docs, out-of-scope edge cases:
   recorded as a follow-up and never blocking.
3. **Integration:** the Claude Feature Manager is the integration agent. It merges a routine PR (squash) as soon as it
   meets the gate. A PR that changes a migration, authentication or access control, trading-sensitive code (orders,
   sizing, stops, limits, drawdown, Brain decisions) or data integrity also needs a **Codex audit**: it carries the
   label `codex-integration-queue`, is listed under "Codex audit batch" below, and merges only after Codex reports no
   Critical/Major finding (plus the owner's approval where item 1 requires it). Branch protection and security gates
   are never bypassed.
4. **One review per PR.** A re-check covers only the fixes for Critical/Major findings.
5. **No stacked PRs.** Each PR branches from `main`. Branches are updated by merging `main` in (no force-push).
6. **Finish features before testing.** Developers run the targeted tests for their own change; the full regression runs
   once per release candidate.
7. **CI, test frameworks and approval mechanics** change only for a demonstrated failure.
8. **Safety stays:** paper only; risk rules, frozen research (`backend/tests/trial_freeze.json`), migration approval and
   secret scanning are never bypassed to merge faster.

## Owner decisions log (newest first)

| Date | Decision | Scope |
|---|---|---|
| 9 Dec 2026 | Owner-gate CI check re-enabled (it had been disabled since 5 Dec) | gated PRs (migrations, infra, auth, orders, limits, model files, frozen files) fail until the owner ticks "Owner approval" |
| 9 Dec 2026 | Approved by name: #801 and #798 (retroactive, merged while owner-gate was off), #809 (infra counts), #800 access-control files | in addition to the capreg01 migration approval |
| 9 Dec 2026 | **Migration `capreg01` (#335, PR #800) approved** | exactly two new, empty tables: `capability_overrides` (capability_id key; state limited to `'off'` by a database CHECK; reason, updated_by, updated_at) and `plan_capabilities` (plan_key + capability_id key; allowed; reason, updated_by, updated_at). No change to any existing table or data; downgrade drops only these two. Admin overrides can only switch a capability off; protected capabilities ignore them. Ships in the same deploy as its code; a migration rollback must go with a code rollback. |
| 9 Dec 2026 | Integration and Codex roles (above) | Feature Manager merges routine gate-passing PRs; Codex audits critical PRs in batches; no unattended Codex automation |
| 9 Dec 2026 | Nightly regression runs on `main` (#803, merged) | one line in `nightly.yml` |
| 9 Dec 2026 | #794 browser-journey failure traces stay OFF | public repository; the #350 trace item is waived |
| 7 Dec 2026 | Milestones M0–M7 approved; M1 active | every session works the active milestone first |

## Codex audit batch

Critical PRs waiting for a Codex audit (read-only). To run: start a Codex session and ask it to "audit the Codex audit
batch in docs/ROADMAP.md", reading each PR's diff, its handoff comment (head SHA, review verdict, exact tests) and
`CLAUDE.md`/`AGENTS.md`. Codex writes findings with file:line, labelled Critical/Major/Minor, as a PR comment or in
`docs/ai/REVIEW.md`.

| PR | Why Codex | State |
|---|---|---|
| #800 | migration `capreg01` + access control (`require_auth`, capability registry); owner approved the migration | internal review MERGEABLE; CI fix in progress |
| #789 | admin screen for #800 (owner-only, step-up) | internal review MERGEABLE; merges after #800 |
| #337 (PR to come) | authentication dependencies (event-loop fix) | in development |

## Verification evidence for Codex

- **Deployed:** production runs `b6596f2b` (6 Dec). Everything merged after that is on `main` only. Production health
  (read-only check, 9 Dec): healthy, paper mode, live trading off, Brain in practice (shadow) mode, data fresh. The
  deploy is waiting on an owner production step.
- **Merged since production (main):** 9 Dec: #794, #796, #798, #801, #802, #803 (Feature Manager fallback merges, each
  with its review and CI on the PR). 8 Dec: #756–#797 range (see each PR's handoff comment for review result, head SHA
  and exact test counts).
- **Per-PR evidence:** every PR carries a handoff comment (head SHA, review verdict, tests with exact counts, merge
  order). Codex review findings and outcomes: `docs/ai/REVIEW.md` in the main checkout and each PR's comments.
- **Migrations since production:** none merged. `capreg01` (#800) is approved and pending merge.
- **Not yet done:** the full regression on a release candidate (planned once the current features are merged) and the
  deploy (owner).
