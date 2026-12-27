# CLAUDE.md — Swing Trade Bot / TradeMind

Read this first in every session. Then read the authoritative roadmap **`docs/ROADMAP.md`** (milestones,
delivery workflow, owner decisions), then `docs/ai/DEV-QUEUE.md` and `docs/ai/HANDOFF.md`, and check them against
GitHub (see "Choosing work": GitHub wins when they disagree). The queue and handoff are local files in the main checkout
(`D:/machine learning/swing-trade-bot`): never push them. When the owner says "Resume TradeMind development",
follow the resume steps at the top of the queue. Resuming approves no merge, deploy or production change.

@AGENTS.md

## What this repo is

- **Production** (swingtrademl.com, DigitalOcean droplet) runs the last manual "Deploy to production" run
  from `main`. A merge or push does not deploy (PR #439). `main` is protected and takes pull requests
  only. Each deploy needs the owner's approval; merges follow **Merging** below (each change by its own PR to
  `main`). Git tag `v1` = `64fcb05` is a **frozen
  rollback reference only** — prod does not run from that tag.
- **Version 1 (v1)**: the swing-trading app stack (FastAPI + Postgres/TimescaleDB + Redis +
  APScheduler, React/Vite frontend). Still the core runtime; brain modules plug into it.
- **TradeMind Brain**: decision layer under `backend/src/swing_trade_ml/brain/`. The full stack
  (including `753e3e7`) is on `main` and **live in production since 2026-10-04 in practice mode**
  (M18 shadow / practice stage — no auto brain-driven orders yet). Use local `brain/*` branches
  (e.g. worktree `.claude/worktrees/brain-m00`) for brain work that has **not** shipped to `main`.
  `BRAIN_ENABLED` can still gate scheduling/API exposure in some environments; in prod the brain
  code is present and runs in practice mode — it is not “off by default” there.

## TradeMind architecture principles (settled — do not change without the owner)

1. **One backend, logical modules — no new microservices or infrastructure.** No Kafka, Airflow,
   S3, vector DB, alt-data. Reuse Postgres/TimescaleDB, Redis, APScheduler.
2. **"Service 1" (Market Data & Input Processing) is a logical layer, not a deployed service.**
   It is v1 ingestion + side feeds + the brain's `DatedReader` + M01 quality + M02 snapshots.
   See `docs/architecture/service-01-market-data.md`.
3. **Service 1 prepares trustworthy, point-in-time data. The Brain makes every decision.**
   No ranking, selection, risk or decision logic in the data layer.
4. **Modules are pure**: `run(view) -> Contribution`; no DB writes, no orders. Storage happens in
   `brain/service._store`. All brain DB reads go through `brain/reader.py` (`DatedReader`),
   bounded by the run's `as_of` (no look-ahead).
5. **Decisions only move toward caution.** Bad/stale data never makes a decision more aggressive.
   Missing M07 risk gate → NO NEW TRADES. Every module has a safe fallback.
6. **Vocabulary (Option A)**: ideas TRADE/WATCH/WAIT/AVOID; holdings HOLD/MONITOR/REDUCE/EXIT;
   banner NORMAL/DEFENSIVE/NO_NEW_TRADES.
7. **Trading rules**: horizon ≤ 15 trading days, +8% target / −4% stop, half out at +5%.
8. **v1 data and v1 trading path stay untouched.** New data layers (e.g. adjusted prices) sit
   *next to* v1 tables and are read only by the brain.
9. **Keep it understandable for a single developer.**

## Current implementation status

- **Live status is not kept here.** Read `docs/ROADMAP.md` ("Current state", milestones, M1 exit criteria, owner decisions
  log), then the [V1](docs/ai/v1-tracker/RELEASE-TRACKER.md) and [V2](docs/ai/v2-tracker/RELEASE-TRACKER.md) trackers and
  GitHub. `docs/architecture/CURRENT-STATE.md` is a short dated summary of the same.
- Stable facts: Brain modules M00–M18 are on `main`; production runs the Brain in M18 practice (shadow) mode, which records
  ideas and places no orders; the stage advances only per `docs/brain/GO_LIVE.md` and the owner's approvals.
- **Service 1 gaps:** the P0 build (owner-approved 5 Oct 2026) shipped gaps #4, #5/#8 (lite), #7, #10, #11 (provisional
  2027 calendar) and #13; the rest are partial, pending or deferred, and V2-M01 now carries most follow-ups. Status per gap:
  `docs/architecture/architecture-gaps.md`. No further gap is built without the owner's approval.

## Risk rules (settled 2026-09-14 — never loosen without the owner)

- **Paper first.** `TRADING_MODE=paper`. Never set `TRADING_MODE=live` or
  `ALLOW_LIVE_TRADING=true`, locally or in prod. Going live is the owner's call only, after a
  manual-approval trial (M18).
- Per trade: +8% target / −4% stop, sell half at +5%, exit within 15 trading days. The 30-day
  time stop in v1 is *calendar* days and already agrees with this — do not "fix" it to 15.
- **15% portfolio drawdown from peak → halt all new entries** (`MAX_PORTFOLIO_DRAWDOWN_PCT`).
- **25% max of the account in one sector** (smallest account tier: one stock per sector) —
  `services/limits.py`. Limits scale with account size (₹10K → ₹1Cr ladder).
- Any change that touches order placement, sizing, stops or limits needs a test and the
  owner's approval before it reaches `main` (= prod).

## Core platform standards (see ADR-002 to ADR-005; items marked *planned* are proposed, not built)

Source: `docs/architecture/TARGET-ARCHITECTURE-PROPOSAL.md` (its header table says what is built). Follow *planned*
items for new code; never claim they exist.

- **Where a feature goes and how it is switched on**: one module declared in `REGISTRY` (`core/modules.py`), its
  router mounted with `optional("<module id>")` in `api/v1/router.py`. The owner switches the module in Admin ("Parts
  of the app"); plan access comes from the plan features the module names (`core/plans.py`, `core/capabilities.py`).
- **Module boundaries** (tested by `tests/test_module_boundaries.py`): `core`, `db`, `services`, `brain`, `workers`
  and `ml` never import `api`; product modules do not import each other's internals; the brain reads only through
  `DatedReader`. External systems (broker, holdings, billing, notifier, feeds) are reached only through their port.
- **Capability registration**: the backend enforces access, the frontend only hides. One registry with stable
  capability IDs, `require_capability` and `/me/capabilities` is *planned* (ADR-003); until it exists, do not add a
  sixth ad-hoc switch beside plan FEATURES, `ROUTE_RULES`, release switches, environment flags and role checks.
  Risk, sizing, exits, live-trading guards and the trial freeze are protected: never admin-editable.
- **Identity rules**: a stock in a new table is one `security_id` (`services/identity`, #389), never a symbol string.
  Resolve with a date (`on_date`) for anything historical. Score history is append-only (`score_ledger`); a new
  score, signal or decision row records its model, research-config version and code version.
- **No business numbers in the frontend**: target, stop, horizon, limits, P&L and totals come from the backend
  (`GET /config/trading-rules`). The frontend formats; it does not decide or calculate rules.
- **Change-impact checklist** (answer in the PR before coding): can an existing module or shared service be reused?
  Which module owns it? Which switch or plan feature gates it? Is there a migration? Does it touch a trial-frozen
  file or a protected safeguard? Which tests prove it, and what is the rollback (revert or switch off)?
- **Migrations** (*proposed* rule, ADR-004): the lead owns ordering and numbering; developers do not create or
  renumber Alembic migrations. Each needs the owner's approval, nullable columns first, a downgrade and a
  clean-upgrade drill. A PR that touches `backend/alembic/**` runs the full test suite
  (`.github/scripts/sensitive_paths.py`); its merge follows **Merge approval** below.

## Secrets and API keys — never read, print, log or commit

- `.env` (root) holds real credentials; it is gitignored. Do not `cat` it or echo its values.
  If you need to know which settings exist, read `.env.example` or print names only.
- Never commit, paste into docs/chat, or send anywhere: `KITE_API_KEY`, `KITE_API_SECRET`,
  `KITE_PASSWORD`, `KITE_TOTP_SECRET`, `KITE_USER_ID`, Kite access tokens, `API_KEY`,
  `JWT_SECRET_KEY`, `GOOGLE_CLIENT_SECRET`, `POSTGRES_PASSWORD`, `DATABASE_URL`,
  `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.
- Using `API_KEY` from `.env` in a header to query the prod REST API is allowed (read-only
  checks); never write it into a file or command output.
- Never place real orders through Kite from a session, and never trigger a Kite login against
  local — Kite logins go to prod.

## Important constraints

- **`brain/*` branches** are for in-progress brain work not yet on `main`. Ship brain changes via
  `main` by pull request (a deploy is a separate manual run). Do not push experimental `brain/*` branches or open brain PRs without
  the owner’s go-ahead; trading-sensitive merges still need owner approval before `main`.
- Never `ruff format` the whole package (rewrites ~50 v1 files) — format only files you touched.
  No prettier on existing frontend files; check with `npx tsc --noEmit -p .`.
- Run tests with `backend/.venv/Scripts/python.exe` and
  `env -u API_KEY -u DATABASE_URL -u JWT_SECRET_KEY -u TRADING_MODE`. DB tests need Docker
  Postgres up (they hang silently otherwise).
- Daily candles are stamped IST midnight (18:30 UTC previous day) → always `.astimezone(IST).date()`.
- Never use bare `git stash` (stack is shared across worktrees).
- **Pull requests (owner, 10 Dec 2026)**: open every PR **ready for review, never as a draft**, so CI runs at
  once and the PR can be merged when it is green. There is no owner-tick check any more (the `owner-gate`
  workflow was removed). Merging needs the owner's explicit approval of that PR (see **Merge approval** below).
- Owner is not a finance/ML expert: plain English in UI and summaries.

## Development operating model (owner, 23 Dec 2026; supersedes older lines below where they disagree)

- **Team:** Feature Manager (planning, assignments, dependencies, tracker), DEV-01 backend/market data/data engineering,
  DEV-02 Brain/ML/Central Intelligence, DEV-03 application/frontend, an on-demand reviewer, and the owner (approvals and
  every merge). Prefer independent task-focused sessions; never run the same developer twice (old background agent and a
  new session). The FM works on demand, does not poll, and closes idle agents with no approved work.
- **Per developer:** own worktree and feature branch, one active task plus up to two dependency-ready next tasks, tracker
  task IDs, acceptance criteria, permitted files and expected tests agreed before starting, no overlapping file ownership.
  Blocked: record it and move to the next approved task. No scope expansion; new scope needs the owner's named approval,
  grouped into one decision list.
- **Priority:** (1) critical production, security and data-correctness defects; (2) Brain and Central Intelligence
  (V2-M01-T06 -> V2-M02-T02 -> V2-M02-T03/T04 -> V2-M02-T05 -> V2-M02-T06; a dependent task starts only after its
  prerequisite is accepted); (3) finishing existing user features; (4) remaining P0; (5) P1/P2.
- **Lifecycle:** task -> scoped change -> focused local tests + lint/type -> self-review -> commit -> push -> PR -> required
  CI -> review by risk -> owner merge -> tracker update. Read only relevant files; reuse what exists; never rerun the same
  tests on unchanged code; investigate failures from evidence. After two failed attempts at one problem, write the root
  cause down and escalate.
- **Reviews by risk:** routine changes (docs, display-only UI, small isolated fixes, read-only reports, non-sensitive tests)
  get self-review + CI + ONE consolidated review round before merge. A specialist review is mandatory for trading and order
  execution, risk, ML predictions and scoring, data correctness and point-in-time integrity, authentication and
  authorisation, security and privacy, migrations and frozen files. Re-review only Critical/Major fixes; Critical and Major
  must be resolved before a merge is recommended. Integration regression and Playwright run after an approved batch merges.
- **Merges:** the owner merges every PR manually. No auto-merge, no deploy, no force-push, no rebasing just because main moved,
  no frozen-file change, migration or activation without the owner's explicit approval. The FM keeps one merge-ready list:
  PR, task ID, head SHA, CI, review, dependencies.
- **Records:** update DEV-QUEUE/HANDOFF/tracker only on events (assigned, started, blocked, done, PR opened, CI/review done,
  merged, accepted, usage checkpoint). The tracker is authoritative; track engineering, merge, deploy and acceptance
  separately; never count an open PR or an audit as a finished feature; keep the existing percentage method.
- **Usage checkpoints:** ~80%: finish the current change, start nothing large. ~90%: checkpoint the tracker, DEV-QUEUE and
  HANDOFF (task IDs, branches, worktrees, commits, PRs, uncommitted files, tests run, failures, exact next step) and save work
  safely (a local WIP commit, never a bare `git stash`). ~95%: start nothing; close safely. No usage figure: checkpoint at each
  task end and before closing or compaction. A new session resumes from the checkpoint and never redoes finished work.

## Checks and merging (owner rules, updated 9 Dec 2026; full text in `docs/ROADMAP.md` "Delivery workflow")

- A PR runs only what its files need (`.github/scripts/ci_scope.py`); `ci-gate` and `gitleaks` must
  pass. Full regression runs nightly on `main` and once per release candidate before a production deploy.
- **Enforced by GitHub on `main` (owner, 27 Dec 2026):** `gitleaks` and `ci-gate` are required, every review conversation must be resolved, administrators are included, auto-merge is off. Never change these settings
  without the owner's named approval. Record every Critical or Major finding on the PR as an unresolved review conversation.
- **Merge gate:** green checks + the review its risk class needs (see "Development operating model") with no Critical or
  Major finding open. Minor findings become follow-ups and never block. A re-check covers only the Critical/Major fixes.
- Sensitive PRs (the list in `.github/scripts/sensitive_paths.py`: migrations, trading-sensitive code, frozen files,
  CI safety checks) always run the full test suite; their merge follows **Merge approval** below, and the owner approves every production deploy.
- **Merge approval:** the owner merges every PR manually (23 Dec 2026), after required CI is green (`ci-gate`, gitleaks) and the review its risk class needs has no Critical or Major finding open. Agents never merge, auto-merge or deploy. Merges are squash merges. PRs touching migrations, authentication or
  access control, trading-sensitive code or data integrity also need a Codex audit (`docs/ROADMAP.md` "Codex audit
  batch"). No stacked PRs; update branches by merging `main` in, never force-push.
- A failure that also happens on `main` gets ONE fix there, in its own PR. Never patch it
  inside feature branches. Rerun a suspected flaky test on the same commit before calling it a product defect.
- Never disable or weaken a check to get a PR through.

## Choosing work (owner rules, 4 Dec 2026)

- **GitHub is the source of truth.** Read the current issue, PR and board 2 status before selecting or reporting a task.
  `docs/ai/HANDOFF.md` and `docs/ai/DEV-QUEUE.md` are history: an older entry never overrides a newer GitHub comment,
  board status or owner decision.
- **Do not ask the owner again for a decision already recorded** on the issue, PR or in `docs/requirements/`.
- **Claim before work:** `bash scripts/gh-claim-issue.sh <n> "<who>"`; exit 3 means someone else has it or it may not be
  picked. Create issues only with `bash scripts/gh-new-issue.sh`.
- **Never select a "Not now" issue**, and never move one out of Not now without the owner's explicit approval.
- **Never select a dependency-blocked or gated issue** while its dependency is unresolved (an open "blocked by" link, or
  "Gated" in the title, such as the issues that wait for h05 run 1 to complete), unless the owner says so; the claim
  script then takes `CLAIM_GATED_OK=1`.
- **Several sessions run at once.** Before starting a parent feature's work, check who is active on it (latest issue
  comments, the claim on the board, other sessions) and coordinate; do not edit another feature's owned files or status.

## Merging (owner rules, 9 Dec 2026; replaces the 4 Dec `dev-integration` batch flow, which is retired)

Every change goes to `main` by its own PR, branched from `main`. It merges under the merge gate above (the owner merges it manually, see
**Merge approval** above; critical PRs need a Codex audit first). A merge never deploys: production deploys come only from `main`, each with the
owner's approval.

**The owner's explicit approval is required, by name,** for any PR that touches trading decisions, sizing, stops,
limits, orders or the Brain; removes, skips or weakens a safety, risk, money or data test; changes `.github/`, `.claude/`
settings or hooks, migrations, dependencies, `tests/trial_freeze.json` or a signed or frozen document; or activates a
model. `review-risk` still applies to sizing/stop/limit/order changes. Approvals are recorded in `docs/ROADMAP.md`
("Owner decisions log") and on the PR. Never merge another session's claimed work.

## Which skill when

| Situation | Skill |
|---|---|
| Touching sizing, stops, limits, drawdown, order placement, brain sizing | `review-risk` (required before it reaches `main`) |
| Before saying anything is done/fixed/passing | `superpowers:verification-before-completion` |
| New feature or bug fix | `superpowers:test-driven-development` |
| Bug, failing test, odd prod behaviour | `superpowers:systematic-debugging` |
| New feature or behaviour change (SaaS, new look, Service 1 gaps) | `superpowers:brainstorming`, then `superpowers:writing-plans` |
| Parallel or in-progress branch work | `superpowers:using-git-worktrees` |
| Reviewing a diff/PR before merge | `code-review`; `security-review` for auth, billing, public-repo exposure |
| Cleanup of code you touched | `simplify` |
| Confirming a change works in the real app / UI renders | `run`, `browser-automation` |
| Charts (scoreboard, observatory, portfolio rings) | `dataviz` |
| Tracker/atlas/workbook pages | `artifact-design`, `artifact-capabilities` |
| Recurring checks (post-deploy health, h05 run) | `schedule`, `loop` |

## Where things are

| What | Where |
|---|---|
| **Roadmap (authoritative): milestones, delivery workflow, owner decisions, evidence** | `docs/ROADMAP.md` |
| Current state (older summary) | `docs/architecture/CURRENT-STATE.md` |
| TradeMind solution (vision vs shipped) | `docs/architecture/TRADEMIND-SOLUTION-OVERVIEW.md` |
| Service 1 architecture | `docs/architecture/service-01-market-data.md` |
| Gap list + status | `docs/architecture/architecture-gaps.md` |
| Why Service 1 gaps / Brain split | `docs/decisions/ADR-001-service-01-gaps.md` |
| Target architecture, ADR index (ADR-002 to ADR-005) | `docs/architecture/TARGET-ARCHITECTURE-PROPOSAL.md`, `docs/decisions/README.md` |
| Brain build notes, lessons | `docs/brain/BUILD_NOTES.md` (brain worktree) |
| M18 go-live guide | `docs/brain/GO_LIVE.md` (brain worktree) |
| Brain build book (spec) | `docs/superpowers/specs/2026-09-29-trademind-brain-build-book.html` |
| v1 status | `docs/brain/PROJECT_COMPLETION_MATRIX.md` (old tracker archived), deploy: `docs/DEPLOY.md`; doc map: `docs/README.md` |
